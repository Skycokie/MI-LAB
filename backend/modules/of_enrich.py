"""
Order-flow enrichment for Scanner / Manual — Capital CFD hits only.

Builds a compact stacked-imbalance + delta snapshot from footprint without
running Yahoo estimated flow for HTX/Alpaca badges.
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from modules import footprint

logger = logging.getLogger("mil.of")

OF_STACK_MIN = footprint.OF_STACK_MIN


class OfCycleCache:
    """Thread-safe footprint snapshot cache for one entry-scan cycle."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._packs: dict[tuple[str, str], dict[str, Any] | None] = {}

    def get(self, symbol: str, interval: str) -> dict[str, Any] | None:
        sym = symbol.upper().strip()
        key = (sym, interval.strip().lower())
        with self._lock:
            if key in self._packs:
                return self._packs[key]
        pack = _snapshot(sym, key[1])
        with self._lock:
            self._packs[key] = pack
        return pack


def _snapshot(symbol: str, interval: str) -> dict[str, Any] | None:
    """Footprint summary; None when not Capital or feed unavailable."""
    from modules import capital_data

    if not capital_data.capital_epic(symbol) or not capital_data.capital_configured():
        return None
    # Map scanner TF to footprint TF (FP supports 1m/5m/15m).
    fp_interval = interval if interval in ("1m", "5m", "15m") else "15m"
    try:
        pack = footprint.build_footprint(
            symbol, interval=fp_interval, candles=8, force=False
        )
    except Exception as exc:  # noqa: BLE001
        logger.info("OF snapshot %s %s: %s", symbol, interval, exc)
        return None
    if pack.get("data_source") != "capital_cfd" or pack.get("estimated"):
        return None
    return {
        "of_stacked_side": pack.get("stacked_side"),
        "of_stacked_count": int(pack.get("stacked_count") or 0),
        "of_delta": float(pack.get("cvd_delta") or 0),
        "of_cvd": float(pack.get("cvd") or 0),
        "of_data_source": "capital_cfd",
        "of_estimated": False,
    }


def of_aligned(side: str | None, stacked_side: str | None) -> bool | None:
    """True when stack confirms trade side; None when no stack."""
    if not stacked_side:
        return None
    s = (side or "").upper()
    if s in {"LONG", "BUY"}:
        return stacked_side == "BUY"
    if s in {"SHORT", "SELL"}:
        return stacked_side == "SELL"
    return None


def enrich_hit_with_of(
    hit: dict[str, Any],
    cache: OfCycleCache,
) -> dict[str, Any]:
    """Attach OF fields only for capital_cfd live hits."""
    out = dict(hit)
    if str(hit.get("data_source") or "").lower() != "capital_cfd":
        return out
    symbol = str(hit.get("symbol") or "")
    interval = str(hit.get("interval") or "5m")
    snap = cache.get(symbol, interval)
    if not snap:
        return out
    out.update(snap)
    out["of_aligned"] = of_aligned(hit.get("side"), snap.get("of_stacked_side"))
    return out
