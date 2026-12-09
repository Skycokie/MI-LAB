"""
ICT scenario availability for scanner hits — mirror of frontend buildPositionScenarios.

Sync weights / rules with frontend/src/lib/positionScenarios.ts when changing logic.
"""

from __future__ import annotations

import os
import threading
from typing import Any

HORIZON = 24
MIN_SCENARIOS_FOR_GRADE_A = int(os.getenv("SCAN_ICT_MIN_SCENARIOS", "3"))

SCENARIO_META: dict[str, dict[str, str]] = {
    "continuation": {"title": "1. Continuare directă", "short": "Continuare"},
    "fvg_retest": {"title": "2. Retragere în FVG", "short": "FVG retest"},
    "liquidity_sweep": {"title": "3. Sweep lichiditate", "short": "Sweep"},
    "rejection": {"title": "4. Respingere", "short": "Respingere"},
    "invalidation": {"title": "5. Invalidare", "short": "Invalidare"},
}

_SCENARIO_ORDER = (
    "continuation",
    "fvg_retest",
    "liquidity_sweep",
    "rejection",
    "invalidation",
)


def _active_fvgs(data: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in data.get("fvgs") or []:
        st = str(f.get("status") or "").upper()
        if st in ("OPEN", "PARTIAL"):
            out.append(f)
    return out


def _nearest_bull_below(data: dict[str, Any], price: float) -> dict[str, Any] | None:
    cands = [
        f
        for f in _active_fvgs(data)
        if f.get("type") == "BULLISH" and float(f.get("bottom", 0)) <= price
    ]
    if not cands:
        return None
    return max(cands, key=lambda f: float(f["top"]))


def _nearest_bear_above(data: dict[str, Any], price: float) -> dict[str, Any] | None:
    cands = [
        f
        for f in _active_fvgs(data)
        if f.get("type") == "BEARISH" and float(f.get("top", 0)) >= price
    ]
    if not cands:
        return None
    return min(cands, key=lambda f: float(f["bottom"]))


def _levels_above(levels: list[dict[str, Any]], price: float) -> list[dict[str, Any]]:
    return sorted(
        [l for l in levels if float(l.get("price", 0)) > price],
        key=lambda l: float(l["price"]),
    )


def _levels_below(levels: list[dict[str, Any]], price: float) -> list[dict[str, Any]]:
    return sorted(
        [l for l in levels if float(l.get("price", 0)) < price],
        key=lambda l: float(l["price"]),
        reverse=True,
    )


def _structure_score(
    side: str,
    exec_trend: str,
    trend15m: str | None,
    trend1h: str | None,
    latest_sweep_type: str | None,
) -> tuple[float, str]:
    want_bull = side == "BUY"
    score = 0.0

    def _dir(trend: str | None, w: float) -> None:
        nonlocal score
        if not trend:
            return
        bullish = trend == "BULLISH"
        score += w if bullish == want_bull else -w

    _dir(trend1h, 2.0)
    _dir(trend15m, 1.5)
    _dir(exec_trend, 1.0)
    if latest_sweep_type:
        bull_sweep = latest_sweep_type == "BULLISH_SWEEP"
        score += 1.0 if bull_sweep == want_bull else -1.0

    if score >= 3:
        label = "aliniat cu structura"
    elif score <= -3:
        label = "contra structurii"
    else:
        label = "structură mixtă"
    return score, label


def _scenario_row(
    sid: str,
    *,
    available: bool,
    reason: str | None,
    structure: str,
    structure_score: float,
    path_summary: str | None = None,
) -> dict[str, Any]:
    meta = SCENARIO_META[sid]
    return {
        "id": sid,
        "title": meta["title"],
        "short": meta["short"],
        "available": available,
        "unavailable_reason": None if available else reason,
        "structure": structure,
        "structure_score": round(structure_score, 2),
        "path_summary": path_summary or reason,
    }


def build_position_scenarios(
    data: dict[str, Any],
    side: str,
    mark: float,
    entry_price: float,
    *,
    trend15m: str | None,
    trend1h: str | None,
) -> list[dict[str, Any]]:
    """Five ICT paths; returns scenario dicts with available flags only (no waypoints)."""
    side = side.upper()
    if side in ("LONG", "SHORT"):
        side = "BUY" if side == "LONG" else "SELL"
    if side not in ("BUY", "SELL"):
        side = "BUY"

    atr = max(float(data.get("atr") or 0), 1e-9)
    price = float(mark) if mark == mark else float(data.get("current_price") or 0)
    is_buy = side == "BUY"
    H = HORIZON

    liq = data.get("liquidity") or {}
    bsl = _levels_above(list(liq.get("bsl") or []), price)
    ssl = _levels_below(list(liq.get("ssl") or []), price)
    bull_fvg = _nearest_bull_below(data, price)
    bear_fvg = _nearest_bear_above(data, price)
    dr = data.get("dealing_range") or {}
    pdh = dr.get("pdh")
    pdl = dr.get("pdl")
    sweeps = data.get("sweeps") or []
    latest_sweep = sweeps[-1] if sweeps else None
    exec_trend = str(data.get("structure_trend") or "")
    score, label = _structure_score(
        side,
        exec_trend,
        trend15m,
        trend1h,
        str(latest_sweep.get("type")) if latest_sweep else None,
    )

    t1_level = bsl[0] if is_buy else (ssl[0] if ssl else None)
    t2_level = bsl[1] if is_buy and len(bsl) > 1 else (ssl[1] if not is_buy and len(ssl) > 1 else None)
    t2_alt = None
    if is_buy and pdh is not None and float(pdh) > price:
        t2_alt = float(pdh)
    elif not is_buy and pdl is not None and float(pdl) < price:
        t2_alt = float(pdl)
    t2_price = float(t2_level["price"]) if t2_level else t2_alt

    support_fvg = bull_fvg if is_buy else bear_fvg
    resistance_fvg = bear_fvg if is_buy else bull_fvg
    first_adverse = ssl[0] if is_buy else (bsl[0] if bsl else None)
    second_adverse = ssl[1] if is_buy and len(ssl) > 1 else (bsl[1] if not is_buy and len(bsl) > 1 else None)
    adverse_alt = None
    if is_buy and pdl is not None and float(pdl) < price:
        adverse_alt = float(pdl)
    elif not is_buy and pdh is not None and float(pdh) > price:
        adverse_alt = float(pdh)

    invalidation_price = None
    if support_fvg:
        invalidation_price = float(support_fvg["bottom"] if is_buy else support_fvg["top"])
    elif first_adverse:
        invalidation_price = float(first_adverse["price"])
    invalidation_label = None
    if support_fvg:
        invalidation_label = "sub BISI" if is_buy else "peste SIBI"
    elif first_adverse:
        kind = first_adverse.get("kind") or ""
        invalidation_label = (
            f"sub SSL ({kind})" if is_buy else f"peste BSL ({kind})"
        )

    out: list[dict[str, Any]] = []
    _ = entry_price  # reserved for P/L parity with TS

    # 1. Continuare
    if not t1_level:
        out.append(
            _scenario_row(
                "continuation",
                available=False,
                reason=(
                    "Lipsește BSL deasupra prețului"
                    if is_buy
                    else "Lipsește SSL sub preț"
                ),
                structure=label,
                structure_score=score,
            )
        )
    else:
        path = f"MARK → T1 {t1_level.get('kind', '')}"
        if t2_price is not None:
            path += f" → T2"
        out.append(
            _scenario_row(
                "continuation",
                available=True,
                reason=None,
                structure=label,
                structure_score=score,
                path_summary=path,
            )
        )

    # 2. FVG retest
    if not support_fvg:
        out.append(
            _scenario_row(
                "fvg_retest",
                available=False,
                reason=(
                    "Niciun BISI activ sub preț"
                    if is_buy
                    else "Niciun SIBI activ peste preț"
                ),
                structure=label,
                structure_score=score,
            )
        )
    elif not t1_level:
        out.append(
            _scenario_row(
                "fvg_retest",
                available=False,
                reason=(
                    "Există BISI, dar lipsește BSL ca țintă"
                    if is_buy
                    else "Există SIBI, dar lipsește SSL ca țintă"
                ),
                structure=label,
                structure_score=score,
            )
        )
    else:
        ce = float(support_fvg["ce"])
        out.append(
            _scenario_row(
                "fvg_retest",
                available=True,
                reason=None,
                structure=label,
                structure_score=score,
                path_summary=f"MARK → CE FVG → T1 {t1_level.get('kind', '')}",
            )
        )
        _ = ce
        _ = H

    # 3. Sweep lichiditate
    if not first_adverse:
        out.append(
            _scenario_row(
                "liquidity_sweep",
                available=False,
                reason=(
                    "Lipsește SSL de măturat" if is_buy else "Lipsește BSL de măturat"
                ),
                structure=label,
                structure_score=score,
            )
        )
    elif not t1_level:
        out.append(
            _scenario_row(
                "liquidity_sweep",
                available=False,
                reason="Există nivel de sweep, dar lipsește ținta de continuare",
                structure=label,
                structure_score=score,
            )
        )
    else:
        out.append(
            _scenario_row(
                "liquidity_sweep",
                available=True,
                reason=None,
                structure=label,
                structure_score=score,
                path_summary=f"MARK → sweep → T1 {t1_level.get('kind', '')}",
            )
        )

    # 4. Respingere
    obstacle = None
    if resistance_fvg:
        obstacle = float(resistance_fvg["ce"])
    elif is_buy and bsl:
        obstacle = float(bsl[0]["price"])
    elif not is_buy and ssl:
        obstacle = float(ssl[0]["price"])
    bounce = None
    if support_fvg:
        bounce = float(support_fvg["ce"])
    elif first_adverse:
        bounce = float(first_adverse["price"])

    if obstacle is None:
        out.append(
            _scenario_row(
                "rejection",
                available=False,
                reason=(
                    "Niciun SIBI / BSL deasupra ca obstacol"
                    if is_buy
                    else "Niciun BISI / SSL sub ca obstacol"
                ),
                structure=label,
                structure_score=score,
            )
        )
    elif bounce is None:
        out.append(
            _scenario_row(
                "rejection",
                available=False,
                reason="Există obstacol, dar lipsește nivelul de bounce (FVG / lichiditate)",
                structure=label,
                structure_score=score,
            )
        )
    else:
        out.append(
            _scenario_row(
                "rejection",
                available=True,
                reason=None,
                structure=label,
                structure_score=score,
                path_summary="MARK → obstacol → bounce",
            )
        )

    # 5. Invalidare
    if invalidation_price is None:
        out.append(
            _scenario_row(
                "invalidation",
                available=False,
                reason="Nu există nivel clar de invalidare (FVG sau lichiditate)",
                structure=label,
                structure_score=score,
            )
        )
    else:
        out.append(
            _scenario_row(
                "invalidation",
                available=True,
                reason=None,
                structure=label,
                structure_score=score,
                path_summary=invalidation_label or "invalidare",
            )
        )

    order = {sid: i for i, sid in enumerate(_SCENARIO_ORDER)}
    out.sort(key=lambda s: order.get(s["id"], 99))
    return out


def summarize_scenarios(scenarios: list[dict[str, Any]]) -> dict[str, Any]:
    available = [s for s in scenarios if s.get("available")]
    ids = [str(s["id"]) for s in available]
    return {
        "ict_scenarios": scenarios,
        "ict_scenario_count": len(available),
        "ict_scenario_ids": ids,
    }


class SmcCycleCache:
    """Thread-safe SMC fetch cache for one entry-scan cycle."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._packs: dict[tuple[str, str], dict[str, Any]] = {}

    def get(self, symbol: str, interval: str, *, force: bool = True) -> dict[str, Any]:
        sym = symbol.upper().strip()
        key = (sym, interval.strip().lower())
        with self._lock:
            if key in self._packs:
                return self._packs[key]
        from modules import smc

        pack = smc.compute_smc(sym, interval=key[1], bars=400, force=force)
        with self._lock:
            self._packs[key] = pack
        return pack

    def trends(self, symbol: str) -> tuple[str | None, str | None]:
        try:
            t15 = self.get(symbol, "15m").get("structure_trend")
            t1h = self.get(symbol, "1h").get("structure_trend")
            return (
                str(t15) if t15 else None,
                str(t1h) if t1h else None,
            )
        except Exception:  # noqa: BLE001
            return None, None


def enrich_hit_with_ict(
    hit: dict[str, Any],
    cache: SmcCycleCache,
) -> dict[str, Any]:
    """
  Attach ICT scenarios; downgrade sweep grade A → B when available_count < MIN.
    """
    symbol = str(hit.get("symbol") or "")
    interval = str(hit.get("interval") or "5m")
    out = dict(hit)
    mark = hit.get("entry")
    if mark is None:
        mark = hit.get("price")
    try:
        smc_exec = cache.get(symbol, interval)
        t15, t1h = cache.trends(symbol)
        side = str(hit.get("side") or "LONG")
        scenarios = build_position_scenarios(
            smc_exec,
            side,
            float(mark or smc_exec.get("current_price") or 0),
            float(mark or smc_exec.get("current_price") or 0),
            trend15m=t15,
            trend1h=t1h,
        )
        summary = summarize_scenarios(scenarios)
        out.update(summary)
        out["ict_structure"] = scenarios[0]["structure"] if scenarios else None

        count = int(summary["ict_scenario_count"])
        sweep_grade = str(hit.get("grade") or "B")
        if sweep_grade == "A" and count < MIN_SCENARIOS_FOR_GRADE_A:
            ids = summary.get("ict_scenario_ids") or []
            out["grade"] = "B"
            out["ict_downgraded"] = True
            out["ict_downgrade_reason"] = (
                f"doar {count} scenarii ICT ({', '.join(ids) or 'niciuna'}); "
                f"minim {MIN_SCENARIOS_FOR_GRADE_A} pentru Grade A"
            )
        else:
            out["ict_downgraded"] = False
            out["ict_downgrade_reason"] = None
    except Exception as exc:  # noqa: BLE001
        out["ict_scenarios"] = []
        out["ict_scenario_count"] = 0
        out["ict_scenario_ids"] = []
        out["ict_downgraded"] = False
        out["ict_downgrade_reason"] = f"ICT scenarios unavailable: {exc}"
    return out