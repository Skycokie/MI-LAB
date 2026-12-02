"""
Forward-test signal journal (SQLite).

Every Sweep & Reclaim ENTRY_ZONE of grade A/B on the scan universe is
recorded once (dedupe by symbol/interval/side/sweep time) with the
honest stop (min 0.75 ATR from entry, 0.3 ATR beyond the wick).
Open signals are then tracked bar-by-bar: stop first -> FAIL (-1R),
target first -> WIN (honest RR), 48 bars without either -> TIMEOUT
(marked to market). No hindsight: outcomes only use bars after the
detection timestamp.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pandas as pd

logger = logging.getLogger("mil.journal")

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "signal_journal.db"

SCAN_SYMBOLS: list[str] = [
    "US100", "USA500", "US30", "GER40", "UK100", "FRA40",
    "EU50", "SPA35", "ITA40", "SWI20", "JPN225", "AUS200", "HK50",
    "EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "AUDUSD", "XAUUSD",
    "BTC.US", "ETH.US", "SOL.US", "XRP.US", "TRUMP.US",
    "NVDA.US", "MU", "SNDK", "INTC", "CRWV", "HUT", "SPCX", "RKLB",
    "TSLA.US", "SOFI", "ADSK.US", "XP",
]
SCAN_INTERVALS = ["5m", "15m", "1h"]
OUTCOME_HORIZON_BARS = 48
_RECORD_GRADES = {"A", "B"}

_lock = threading.Lock()
_running = False

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key TEXT UNIQUE NOT NULL,
    symbol TEXT NOT NULL,
    interval TEXT NOT NULL,
    side TEXT NOT NULL,
    grade TEXT NOT NULL,
    htf_trend TEXT,
    entry REAL NOT NULL,
    stop REAL NOT NULL,
    wick_stop REAL,
    target REAL,
    target_rr REAL,
    atr REAL,
    sweep_level REAL,
    sweep_wick REAL,
    sweep_time TEXT,
    detected_at REAL NOT NULL,
    detected_ro TEXT,
    data_source TEXT,
    outcome TEXT NOT NULL DEFAULT 'OPEN',
    outcome_r REAL,
    outcome_at REAL,
    outcome_ro TEXT
);
CREATE INDEX IF NOT EXISTS idx_signals_outcome ON signals(outcome);
CREATE INDEX IF NOT EXISTS idx_signals_detected ON signals(detected_at);
"""


def _conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA)
    return conn


def _pick_target(plan: dict[str, Any]) -> tuple[float | None, float | None]:
    """First target with a positive honest RR."""
    for t_key, rr_key in (("t1", "honest_rr1"), ("t2", "honest_rr2")):
        t, rr = plan.get(t_key), plan.get(rr_key)
        if t is not None and rr is not None and rr > 0:
            return float(t), float(rr)
    return None, None


def _record_from_payload(symbol: str, interval: str, payload: dict[str, Any]) -> int:
    live = payload.get("live") or {}
    plan = live.get("plan")
    if live.get("state") != "ENTRY_ZONE" or not plan:
        return 0
    grade = str(live.get("grade") or "C")
    if grade not in _RECORD_GRADES:
        return 0
    sweep = live.get("sweep") or {}
    sweep_time = str(sweep.get("ro_time") or "")
    side = str(plan.get("side") or "")
    dedupe = f"{symbol}|{interval}|{side}|{sweep_time}|{plan.get('entry')}"
    target, target_rr = _pick_target(plan)
    now = time.time()
    try:
        detected_ro = pd.Timestamp.now(tz="Europe/Bucharest").strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        detected_ro = ""
    with _conn() as conn:
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO signals
            (dedupe_key, symbol, interval, side, grade, htf_trend, entry, stop,
             wick_stop, target, target_rr, atr, sweep_level, sweep_wick,
             sweep_time, detected_at, detected_ro, data_source)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                dedupe, symbol, interval, side, grade, payload.get("htf_trend"),
                float(plan["entry"]), float(plan.get("honest_stop") or plan["stop"]),
                float(plan["stop"]), target, target_rr,
                float(payload.get("atr") or 0) or None,
                float(sweep["level"]) if sweep.get("level") is not None else None,
                float(sweep["wick"]) if sweep.get("wick") is not None else None,
                sweep_time, now, detected_ro, payload.get("data_source"),
            ),
        )
        return cur.rowcount


def _update_outcomes() -> int:
    from modules import sweep_reclaim

    with _conn() as conn:
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM signals WHERE outcome='OPEN'"
        )]
    if not rows:
        return 0
    closed = 0
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_symbol.setdefault(r["symbol"], []).append(r)

    for symbol, sigs in by_symbol.items():
        intervals = {s["interval"] for s in sigs}
        for interval in intervals:
            group = [s for s in sigs if s["interval"] == interval]
            try:
                df, _meta = sweep_reclaim._load_bars(symbol, interval, max_bars=1000)
            except Exception as exc:  # noqa: BLE001
                logger.warning("journal bars %s %s: %s", symbol, interval, exc)
                continue
            for sig in group:
                res = _resolve(sig, df)
                if res is None:
                    continue
                outcome, r_mult, when_ro = res
                with _conn() as conn:
                    conn.execute(
                        "UPDATE signals SET outcome=?, outcome_r=?, outcome_at=?, outcome_ro=? WHERE id=?",
                        (outcome, r_mult, time.time(), when_ro, sig["id"]),
                    )
                closed += 1
    return closed


def _resolve(sig: dict[str, Any], df: pd.DataFrame) -> tuple[str, float, str] | None:
    """Walk bars after detection. Stop checked before target (conservative)."""
    entry, stop, target = sig["entry"], sig["stop"], sig["target"]
    side = sig["side"]
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    detected = pd.Timestamp(sig["detected_at"], unit="s", tz="UTC")
    try:
        detected_ro = detected.tz_convert("Europe/Bucharest").tz_localize(None)
    except Exception:  # noqa: BLE001
        return None
    idx = df.index
    if getattr(idx, "tz", None) is not None:
        idx = idx.tz_localize(None)
    mask = idx > detected_ro
    bars = df.loc[mask]
    if bars.empty:
        return None
    highs = bars["High"].to_numpy(dtype=float)
    lows = bars["Low"].to_numpy(dtype=float)
    closes = bars["Close"].to_numpy(dtype=float)
    times = bars.index
    horizon = min(len(bars), OUTCOME_HORIZON_BARS)
    for j in range(horizon):
        if side == "LONG":
            if lows[j] <= stop:
                return "FAIL", -1.0, str(times[j])
            if target is not None and highs[j] >= target:
                return "WIN", round(float(sig["target_rr"] or 0), 3), str(times[j])
        else:
            if highs[j] >= stop:
                return "FAIL", -1.0, str(times[j])
            if target is not None and lows[j] <= target:
                return "WIN", round(float(sig["target_rr"] or 0), 3), str(times[j])
    if len(bars) >= OUTCOME_HORIZON_BARS:
        last = float(closes[horizon - 1])
        mtm = (last - entry) / risk if side == "LONG" else (entry - last) / risk
        return "TIMEOUT", round(float(mtm), 3), str(times[horizon - 1])
    return None


def run_once() -> dict[str, Any]:
    """One scan + record + outcome-update cycle. Non-reentrant."""
    global _running
    with _lock:
        if _running:
            return {"skipped": True, "reason": "already running"}
        _running = True
    try:
        from modules import sweep_reclaim

        tasks = [(s, tf) for s in SCAN_SYMBOLS for tf in SCAN_INTERVALS]

        def one(task: tuple[str, str]) -> int:
            symbol, interval = task
            try:
                payload = sweep_reclaim.analyze(symbol, interval=interval, force=True)
            except Exception as exc:  # noqa: BLE001
                logger.warning("journal scan %s %s: %s", symbol, interval, exc)
                return 0
            return _record_from_payload(symbol, interval, payload)

        recorded = 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            for n in pool.map(one, tasks):
                recorded += n
        closed = _update_outcomes()
        summary = {"scanned": len(tasks), "recorded": recorded, "closed": closed}
        logger.info("journal cycle: %s", summary)
        return summary
    finally:
        with _lock:
            _running = False


def list_signals(limit: int = 100, outcome: str | None = None) -> list[dict[str, Any]]:
    q = "SELECT * FROM signals"
    args: list[Any] = []
    if outcome:
        q += " WHERE outcome=?"
        args.append(outcome.upper())
    q += " ORDER BY detected_at DESC LIMIT ?"
    args.append(max(1, min(int(limit), 500)))
    with _conn() as conn:
        return [dict(r) for r in conn.execute(q, args)]


def grade_a_alerts(hours: int = 24) -> list[dict[str, Any]]:
    since = time.time() - hours * 3600
    with _conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM signals WHERE grade='A' AND detected_at>=? ORDER BY detected_at DESC",
            (since,),
        )]


def stats() -> dict[str, Any]:
    with _conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM signals")]
    resolved = [r for r in rows if r["outcome"] in ("WIN", "FAIL", "TIMEOUT")]
    rs = [r["outcome_r"] for r in resolved if r["outcome_r"] is not None]
    by_grade: dict[str, Any] = {}
    for g in ("A", "B"):
        sub = [r for r in resolved if r["grade"] == g and r["outcome_r"] is not None]
        by_grade[g] = {
            "n": len(sub),
            "avg_r": round(sum(r["outcome_r"] for r in sub) / len(sub), 3) if sub else None,
        }
    by_symbol: dict[str, Any] = {}
    for r in resolved:
        if r["outcome_r"] is None:
            continue
        by_symbol.setdefault(r["symbol"], []).append(r["outcome_r"])
    return {
        "total": len(rows),
        "open": sum(1 for r in rows if r["outcome"] == "OPEN"),
        "resolved": len(resolved),
        "wins": sum(1 for r in resolved if r["outcome"] == "WIN"),
        "fails": sum(1 for r in resolved if r["outcome"] == "FAIL"),
        "timeouts": sum(1 for r in resolved if r["outcome"] == "TIMEOUT"),
        "win_rate": round(
            sum(1 for r in resolved if r["outcome"] == "WIN") / len(resolved), 3
        ) if resolved else None,
        "avg_r": round(sum(rs) / len(rs), 3) if rs else None,
        "by_grade": by_grade,
        "by_symbol": {
            s: {"n": len(v), "avg_r": round(sum(v) / len(v), 3)}
            for s, v in sorted(by_symbol.items())
        },
    }
