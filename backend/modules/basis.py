"""
XTB price calibration ("basis").

XTB has no data API (xAPI was closed on 2025-03-14), and our feeds are not the
CFD price: gold / indices / oil come from futures (GC=F, NQ=F, ...) which sit a
few points away from the broker's spot-like CFD quote.

The user enters the XTB price at the time of the last app bar; we store the
additive offset (xtb - app) per Yahoo symbol and shift every price field in
API responses so VP / VWAP / levels line up with the XTB chart.
Offsets drift (roll, carry), so each one keeps a timestamp and the UI flags
stale ones.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from modules import market_data
from modules.volume_profile import resolve_symbol

logger = logging.getLogger("mil.basis")

_FILE = Path(__file__).resolve().parent.parent / "data" / "basis.json"
_LOCK = threading.Lock()
_RO = ZoneInfo("Europe/Bucharest")

STALE_HOURS = float(os.getenv("BASIS_STALE_HOURS", "24"))
DRIFT_ATR = float(os.getenv("BASIS_DRIFT_ATR", "0.5"))

# Numeric fields that are prices in VP / footprint / absorption / quotes /
# forecast payloads. Volumes, deltas, tick sizes and timestamps are untouched.
_PRICE_KEYS = frozenset(
    {
        "open",
        "high",
        "low",
        "close",
        "poc",
        "vah",
        "val",
        "vwap",
        "current_price",
        "price",
        "prev_close",
        # SMC / ICT / FVG levels
        "top",
        "bottom",
        "ce",
        "equilibrium",
        "range_high",
        "range_low",
        "ote_low",
        "ote_high",
        "ote_sweet",
        "pdh",
        "pdl",
        # Sweep / Scanner plan (must move with the same offset as current_price)
        "entry",
        "stop",
        "honest_stop",
        "target",
        "t1",
        "t2",
    }
)


def _key(display: str) -> str:
    yahoo, _ = resolve_symbol(display)
    return yahoo


def _load() -> dict[str, Any]:
    try:
        return json.loads(_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}


def _save(data: dict[str, Any]) -> None:
    _FILE.parent.mkdir(parents=True, exist_ok=True)
    _FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _age_hours(updated_at: float | None, now: float | None = None) -> float:
    when = now if now is not None else time.time()
    if updated_at is None:
        return 0.0
    return round((when - float(updated_at)) / 3600.0, 1)


def evaluate_flags(
    *,
    age_hours: float,
    app_price_at_cal: float | None,
    raw_app_now: float | None,
    atr: float | None,
    stale_hours: float = STALE_HOURS,
    drift_atr: float = DRIFT_ATR,
) -> dict[str, Any]:
    """
    Pure stale / possible_drift flags (unit-testable, no I/O).

    possible_drift: |raw_mid_now − app_price_at_cal| ≥ drift_atr × ATR
    (fallback 0.15% of price when ATR missing).
    """
    stale = age_hours >= float(stale_hours)
    possible_drift = False
    move = None
    threshold = None
    if (
        app_price_at_cal is not None
        and raw_app_now is not None
        and float(app_price_at_cal) > 0
        and float(raw_app_now) > 0
    ):
        move = abs(float(raw_app_now) - float(app_price_at_cal))
        if atr is not None and float(atr) > 0:
            threshold = float(drift_atr) * float(atr)
        else:
            threshold = 0.0015 * float(app_price_at_cal)
        possible_drift = move >= threshold
    return {
        "stale": stale,
        "possible_drift": possible_drift,
        "needs_attention": stale or possible_drift,
        "move": round(move, 6) if move is not None else None,
        "drift_threshold": round(threshold, 6) if threshold is not None else None,
    }


def _atr_from_df(df: Any, period: int = 14) -> float | None:
    try:
        import pandas as pd

        if df is None or len(df) < period + 1:
            return None
        cols = {c.lower(): c for c in df.columns}
        h_col = cols.get("high")
        l_col = cols.get("low")
        c_col = cols.get("close")
        if not h_col or not l_col or not c_col:
            return None
        high = df[h_col].astype(float)
        low = df[l_col].astype(float)
        close = df[c_col].astype(float)
        prev = close.shift(1)
        tr = pd.concat(
            [high - low, (high - prev).abs(), (low - prev).abs()],
            axis=1,
        ).max(axis=1)
        atr = float(tr.tail(period).mean())
        return atr if atr > 0 else None
    except Exception:  # noqa: BLE001
        return None


def list_all() -> list[dict[str, Any]]:
    with _LOCK:
        data = _load()
    now = time.time()
    rows = []
    for yahoo, row in data.items():
        age = _age_hours(row.get("updated_at"), now)
        flags = evaluate_flags(
            age_hours=age,
            app_price_at_cal=row.get("app_price"),
            raw_app_now=None,
            atr=None,
        )
        rows.append(
            {
                "yahoo_symbol": yahoo,
                "label": row.get("label"),
                "offset": row.get("offset", 0.0),
                "app_price": row.get("app_price"),
                "xtb_price": row.get("xtb_price"),
                "bar_time": row.get("bar_time"),
                "updated_at": row.get("updated_at"),
                "age_hours": age,
                "stale": flags["stale"],
                "possible_drift": False,
                "needs_attention": flags["stale"],
            }
        )
    rows.sort(key=lambda r: r["label"] or r["yahoo_symbol"])
    return rows


def health(*, fetch_live: bool = True) -> dict[str, Any]:
    """
    Stale / possible-drift report for all saved offsets.

    When fetch_live=True, re-reads raw 5m mid (+ ATR) per symbol for drift.
    """
    with _LOCK:
        data = dict(_load())
    now = time.time()
    items: list[dict[str, Any]] = []
    for yahoo, row in data.items():
        label = str(row.get("label") or yahoo)
        age = _age_hours(row.get("updated_at"), now)
        raw_now: float | None = None
        atr: float | None = None
        if fetch_live:
            try:
                info = read_app_price(label)
                raw_now = float(info["app_price"])
                yahoo_sym, _ = resolve_symbol(label)
                df, _ = market_data.fetch_history(label, yahoo_sym, "5m", 120)
                # history columns may be Open/High/... — normalize
                if df is not None and not df.empty:
                    working = df.rename(
                        columns={
                            "Open": "open",
                            "High": "high",
                            "Low": "low",
                            "Close": "close",
                        }
                    )
                    atr = _atr_from_df(working)
            except Exception as exc:  # noqa: BLE001
                logger.info("basis health %s: %s", label, exc)
        flags = evaluate_flags(
            age_hours=age,
            app_price_at_cal=row.get("app_price"),
            raw_app_now=raw_now,
            atr=atr,
        )
        items.append(
            {
                "yahoo_symbol": yahoo,
                "label": label,
                "offset": row.get("offset", 0.0),
                "app_price": row.get("app_price"),
                "xtb_price": row.get("xtb_price"),
                "bar_time": row.get("bar_time"),
                "updated_at": row.get("updated_at"),
                "age_hours": age,
                "raw_app_now": raw_now,
                "atr": round(atr, 6) if atr is not None else None,
                **flags,
            }
        )
    items.sort(key=lambda r: r["label"] or r["yahoo_symbol"])
    needs = [r for r in items if r.get("needs_attention")]
    return {
        "stale_hours": STALE_HOURS,
        "drift_atr": DRIFT_ATR,
        "count": len(items),
        "attention_count": len(needs),
        "items": items,
        "needs_attention": needs,
    }


def symbol_needs_attention(display: str) -> dict[str, Any] | None:
    """Single-symbol health row if it needs recalibration; else None."""
    pack = health(fetch_live=True)
    want = display.upper().strip()
    yahoo = _key(want)
    for row in pack.get("needs_attention") or []:
        if str(row.get("label") or "").upper() == want:
            return row
        if str(row.get("yahoo_symbol") or "") == yahoo:
            return row
    return None


def get_offset(display: str) -> float:
    with _LOCK:
        row = _load().get(_key(display))
    return float(row["offset"]) if row else 0.0


def read_app_price(display: str) -> dict[str, Any]:
    """Last raw (uncalibrated) 5m bar so the user can compare with XTB.

    Prefers Capital CFD mid via market_data.fetch_history; Yahoo only if
    Capital has no epic / is down.
    """
    display = display.upper().strip()
    yahoo, note = resolve_symbol(display)
    df, source = market_data.fetch_history(display, yahoo, "5m", 120)
    if df is None or df.empty:
        raise ValueError(f"No recent bars for '{display}'.")
    last = df.iloc[-1]
    ts = df.index[-1]
    try:
        local = ts.tz_convert(_RO) if ts.tzinfo else ts.tz_localize("UTC").tz_convert(_RO)
        bar_time = local.strftime("%Y-%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        bar_time = str(ts)
    close_col = "close" if "close" in df.columns else "Close"
    close_px = float(last[close_col])
    return {
        "symbol": display,
        "yahoo_symbol": yahoo,
        "proxy_note": note,
        "source": source,
        "bar_time": bar_time,
        "bar_tz": "Europe/Bucharest",
        "app_price": round(close_px, 3 if close_px >= 100 else 5),
        "current_offset": get_offset(display),
    }


def set_from_xtb(display: str, xtb_price: float) -> dict[str, Any]:
    info = read_app_price(display)
    offset = round(float(xtb_price) - info["app_price"], 5)
    with _LOCK:
        data = _load()
        data[info["yahoo_symbol"]] = {
            "label": info["symbol"],
            "offset": offset,
            "app_price": info["app_price"],
            "xtb_price": float(xtb_price),
            "bar_time": info["bar_time"],
            "updated_at": time.time(),
        }
        _save(data)
    return {**info, "xtb_price": float(xtb_price), "offset": offset}


def clear(display: str) -> bool:
    yahoo = _key(display)
    with _LOCK:
        data = _load()
        existed = data.pop(yahoo, None) is not None
        if existed:
            _save(data)
    return existed


def _shift(obj: Any, offset: float) -> Any:
    """Return a copy of obj with price fields shifted (never mutates input)."""
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k in _PRICE_KEYS and isinstance(v, (int, float)) and not isinstance(v, bool):
                out[k] = round(v + offset, 6)
            else:
                out[k] = _shift(v, offset)
        return out
    if isinstance(obj, list):
        return [_shift(v, offset) for v in obj]
    return obj


def apply(display: str, payload: Any) -> Any:
    """Shift prices in payload by the stored offset for this symbol."""
    off = get_offset(display)
    if not off:
        return payload
    shifted = _shift(payload, off)
    if isinstance(shifted, dict):
        shifted["basis_offset"] = off
    return shifted


def present(display: str, payload: Any, *, fetch_quotes: bool = True) -> Any:
    """Stamp the Watchlist/Capital mark, then apply any stored XTB offset."""
    from modules import quotes

    return apply(
        display,
        quotes.stamp_display_price(display, payload, allow_fetch=fetch_quotes),
    )


def apply_quote_row(row: dict[str, Any]) -> dict[str, Any]:
    """Quotes: shift price + prev_close, keep absolute change, redo change %."""
    off = get_offset(row.get("symbol") or "")
    if not off:
        return row
    out = dict(row)
    out["price"] = round(row["price"] + off, 6)
    out["prev_close"] = round(row["prev_close"] + off, 6)
    out["change_pct"] = (
        round(row["change"] / out["prev_close"] * 100.0, 2) if out["prev_close"] else 0.0
    )
    out["basis_offset"] = off
    return out
