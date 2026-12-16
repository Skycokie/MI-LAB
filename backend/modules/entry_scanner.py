"""
Live ENTRY_ZONE snapshot for the Scanner tab.

Scans the full Capital + HTX + Alpaca US universe (force=True), keeps
only Sweep & Reclaim ENTRY_ZONE grade A/B on live feeds, and replaces
the in-memory snapshot each cycle. Journal recording is the same cycle.

Scope note: LLM / TradingAgents research is intentionally NOT part of
this cycle (latency + API cost on ~1000 tasks). Use on-demand
POST /api/research/brief from a selected hit instead.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from modules.scan_universe import (
    SCAN_INTERVALS,
    is_live_feed,
    scan_symbols,
)

logger = logging.getLogger("mil.entries")

POLL_SEC = int(float(os.getenv("JOURNAL_POLL_SEC", "600")))
_RECORD_GRADES = {"A", "B"}

_lock = threading.Lock()
_running = False
_snapshot: dict[str, Any] = {
    "as_of": None,
    "as_of_unix": None,
    "next_due": None,
    "scanned": 0,
    "scan_total": 0,
    "skipped_delayed": 0,
    "errors": 0,
    "universe": 0,
    "intervals": list(SCAN_INTERVALS),
    "hits": [],
    "running": False,
}

_PROGRESS_EVERY = 20


def _iso(ts: float | None = None) -> str:
    when = datetime.fromtimestamp(ts or time.time(), tz=timezone.utc)
    return when.isoformat()


def is_running() -> bool:
    with _lock:
        return _running


def hit_from_payload(symbol: str, interval: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    """ENTRY_ZONE A/B on a live feed, else None."""
    if not is_live_feed(payload.get("data_source")):
        return None
    live = payload.get("live") or {}
    plan = live.get("plan")
    if live.get("state") != "ENTRY_ZONE" or not plan:
        return None
    grade = str(live.get("grade") or "C")
    if grade not in _RECORD_GRADES:
        return None
    target = plan.get("t1")
    rr = plan.get("honest_rr1")
    if rr is None or float(rr) <= 0:
        target = plan.get("t2")
        rr = plan.get("honest_rr2")
    return {
        "symbol": symbol,
        "interval": interval,
        "side": str(plan.get("side") or ""),
        "grade": grade,
        "entry": plan.get("entry"),
        "stop": plan.get("honest_stop") or plan.get("stop"),
        "target": target,
        "target_rr": rr,
        "price": payload.get("current_price"),
        "htf_trend": payload.get("htf_trend"),
        "data_source": payload.get("data_source"),
        "feed_symbol": payload.get("feed_symbol"),
        "last_bar_time_ro": payload.get("last_bar_time_ro"),
        "label": live.get("label"),
        "killzone": payload.get("killzone"),
    }


def _sort_hits(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grade_rank = {"A": 0, "B": 1}

    def key(h: dict[str, Any]) -> tuple:
        return (
            grade_rank.get(str(h.get("grade")), 9),
            str(h.get("symbol") or ""),
            str(h.get("interval") or ""),
        )

    return sorted(hits, key=key)


def get_snapshot() -> dict[str, Any]:
    with _lock:
        out = deepcopy(_snapshot)
        out["running"] = _running
    return out


def _publish(
    *,
    hits: list[dict[str, Any]],
    scanned: int,
    scan_total: int,
    skipped_delayed: int,
    errors: int,
    universe: int,
) -> None:
    now = time.time()
    with _lock:
        _snapshot.update(
            {
                "as_of": _iso(now),
                "as_of_unix": now,
                "next_due": _iso(now + POLL_SEC),
                "scanned": scanned,
                "scan_total": scan_total,
                "skipped_delayed": skipped_delayed,
                "errors": errors,
                "universe": universe,
                "intervals": list(SCAN_INTERVALS),
                "hits": _sort_hits(hits),
            }
        )


def _begin_scan(*, universe: int, scan_total: int) -> None:
    """Keep prior hits visible while a long cycle runs; expose progress counters."""
    with _lock:
        _snapshot.update(
            {
                "scanned": 0,
                "scan_total": scan_total,
                "universe": universe,
                "skipped_delayed": 0,
                "errors": 0,
                "intervals": list(SCAN_INTERVALS),
            }
        )


def _progress(
    *,
    done: int,
    scan_total: int,
    universe: int,
    skipped_delayed: int,
    errors: int,
    hits: list[dict[str, Any]],
) -> None:
    if done % _PROGRESS_EVERY != 0 and done != scan_total:
        return
    with _lock:
        _snapshot.update(
            {
                "scanned": done,
                "scan_total": scan_total,
                "universe": universe,
                "skipped_delayed": skipped_delayed,
                "errors": errors,
                "hits": _sort_hits(hits),
            }
        )


def _run_body() -> dict[str, Any]:
    from modules import ict_scenarios, of_enrich, signal_journal, sweep_reclaim

    symbols = scan_symbols()
    tasks = [(s, tf) for s in symbols for tf in SCAN_INTERVALS]
    total = len(tasks)
    _begin_scan(universe=len(symbols), scan_total=total)
    hits: list[dict[str, Any]] = []
    skipped_delayed = 0
    errors = 0
    recorded = 0
    done = 0
    smc_cache = ict_scenarios.SmcCycleCache()
    of_cache = of_enrich.OfCycleCache()

    def one(task: tuple[str, str]) -> tuple[int, int, int, dict[str, Any] | None]:
        symbol, interval = task
        try:
            payload = sweep_reclaim.analyze(symbol, interval=interval, force=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("entry scan %s %s: %s", symbol, interval, exc)
            return 0, 0, 1, None
        if not is_live_feed(payload.get("data_source")):
            logger.info(
                "entry skip delayed %s %s source=%s",
                symbol,
                interval,
                payload.get("data_source"),
            )
            return 0, 1, 0, None
        rec = signal_journal.record_from_payload(symbol, interval, payload)
        hit = hit_from_payload(symbol, interval, payload)
        if hit:
            hit = ict_scenarios.enrich_hit_with_ict(hit, smc_cache)
            if hit.get("ict_downgraded"):
                logger.info(
                    "entry ict downgrade %s %s: %s",
                    symbol,
                    interval,
                    hit.get("ict_downgrade_reason"),
                )
            hit = of_enrich.enrich_hit_with_of(hit, of_cache)
        live = (payload.get("live") or {}).get("state")
        logger.info(
            "entry %s %s source=%s state=%s hit=%s",
            symbol,
            interval,
            payload.get("data_source"),
            live,
            bool(hit),
        )
        return rec, 0, 0, hit

    # Keep workers modest on Railway hobby — 10 starved Kronos into MODEL_BUSY.
    workers = max(2, min(int(os.getenv("ENTRY_SCAN_WORKERS", "6")), 10))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for rec, delayed, err, hit in pool.map(one, tasks):
            recorded += rec
            skipped_delayed += delayed
            errors += err
            if hit:
                hits.append(hit)
            done += 1
            _progress(
                done=done,
                scan_total=total,
                universe=len(symbols),
                skipped_delayed=skipped_delayed,
                errors=errors,
                hits=hits,
            )

    closed = signal_journal.update_outcomes()
    _publish(
        hits=hits,
        scanned=total,
        scan_total=total,
        skipped_delayed=skipped_delayed,
        errors=errors,
        universe=len(symbols),
    )
    summary = {
        "scanned": total,
        "universe": len(symbols),
        "hits": len(hits),
        "recorded": recorded,
        "closed": closed,
        "skipped_delayed": skipped_delayed,
        "errors": errors,
        "running": False,
    }
    logger.info("entry scan cycle: %s", summary)
    return summary


def run_cycle() -> dict[str, Any]:
    """One live scan + journal record + outcome update. Non-reentrant."""
    global _running
    with _lock:
        if _running:
            return {"skipped": True, "reason": "already running", "running": True}
        _running = True
    try:
        return _run_body()
    finally:
        with _lock:
            _running = False


def start_cycle() -> dict[str, Any]:
    """Kick a cycle on a daemon thread so HTTP returns immediately."""
    global _running
    with _lock:
        if _running:
            return {
                "ok": True,
                "started": False,
                "running": True,
                "reason": "already running",
            }
        _running = True

    def _bg() -> None:
        global _running
        try:
            _run_body()
        except Exception:
            logger.exception("entry scan background cycle failed")
        finally:
            with _lock:
                _running = False

    threading.Thread(target=_bg, name="mil-entry-scan", daemon=True).start()
    return {"ok": True, "started": True, "running": True}
