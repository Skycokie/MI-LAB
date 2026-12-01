"""
Economic calendar (read-only).

Primary source: unofficial ForexFactory weekly JSON
(nfs.faireconomy.media/ff_calendar_thisweek.json). Cached for 30 minutes.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import requests

logger = logging.getLogger(__name__)

_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
_CACHE_TTL = 30 * 60
_TIMEOUT = 12
_RO = ZoneInfo("Europe/Bucharest")

_cache: dict[str, Any] = {"ts": 0.0, "events": []}

# Country code in the feed → currency tags we care about for a symbol.
_COUNTRY_CCY: dict[str, str] = {
    "USD": "USD",
    "EUR": "EUR",
    "GBP": "GBP",
    "JPY": "JPY",
    "AUD": "AUD",
    "NZD": "NZD",
    "CAD": "CAD",
    "CHF": "CHF",
    "CNY": "CNY",
}

# Symbol → currencies that matter for its news blackout.
_SYMBOL_CCY: dict[str, set[str]] = {
    "US100": {"USD"},
    "USA500": {"USD"},
    "US30": {"USD"},
    "GER40": {"EUR"},
    "UK100": {"GBP"},
    "GOLD": {"USD"},
    "OIL": {"USD"},
    "EURUSD": {"EUR", "USD"},
    "GBPUSD": {"GBP", "USD"},
    "USDJPY": {"USD", "JPY"},
}


def currencies_for_symbol(symbol: str) -> set[str]:
    sym = symbol.upper().strip()
    if sym in _SYMBOL_CCY:
        return set(_SYMBOL_CCY[sym])
    compact = sym.replace("/", "").replace("=X", "")
    if len(compact) == 6 and compact.isalpha():
        return {compact[:3], compact[3:]}
    return {"USD"}


def _parse_ff_date(raw: str) -> float | None:
    """ForexFactory dates look like 2026-11-20T10:00:00-05:00."""
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _fetch_ff() -> list[dict[str, Any]]:
    resp = requests.get(_URL, timeout=_TIMEOUT)
    resp.raise_for_status()
    rows = resp.json()
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        impact = str(row.get("impact") or "").strip().title()
        if impact not in ("Medium", "High"):
            continue
        ts = _parse_ff_date(str(row.get("date") or ""))
        if ts is None:
            continue
        country = str(row.get("country") or "").upper().strip()
        ccy = _COUNTRY_CCY.get(country)
        if not ccy:
            continue
        out.append(
            {
                "title": str(row.get("title") or "Event"),
                "country": country,
                "currency": ccy,
                "impact": impact,
                "ts": ts,
                "source": "forexfactory",
            }
        )
    return out


def list_events(force: bool = False) -> list[dict[str, Any]]:
    now = time.time()
    if not force and _cache["events"] and (now - float(_cache["ts"])) < _CACHE_TTL:
        return list(_cache["events"])
    try:
        events = _fetch_ff()
        _cache["events"] = events
        _cache["ts"] = now
        return list(events)
    except Exception as exc:  # noqa: BLE001
        logger.warning("econ calendar fetch failed: %s", exc)
        return list(_cache["events"])


def cash_open_events(now: float | None = None) -> list[dict[str, Any]]:
    """Synthetic US cash open at 16:30 Europe/Bucharest every weekday."""
    moment = now if now is not None else time.time()
    local = datetime.fromtimestamp(moment, _RO)
    # Build today's and tomorrow's 16:30 RO so the blackout window works near midnight.
    out: list[dict[str, Any]] = []
    for day_offset in (0, 1, -1):
        from datetime import timedelta

        day = (local + timedelta(days=day_offset)).replace(
            hour=16, minute=30, second=0, microsecond=0
        )
        if day.weekday() >= 5:
            continue
        out.append(
            {
                "title": "US cash open",
                "country": "USD",
                "currency": "USD",
                "impact": "High",
                "ts": day.timestamp(),
                "source": "synthetic",
            }
        )
    return out


def blackout_for_symbol(
    symbol: str,
    *,
    now: float | None = None,
    before_min: float = 5,
    after_min: float = 10,
    manual_events: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """
    Return the blocking event if `now` falls inside a news / cash-open window
    for the symbol's currencies; otherwise None.
    """
    moment = now if now is not None else time.time()
    ccys = currencies_for_symbol(symbol)
    events = list_events() + cash_open_events(moment)
    if manual_events:
        events.extend(manual_events)
    before = before_min * 60
    after = after_min * 60
    for ev in events:
        if ev.get("currency") not in ccys:
            continue
        ts = float(ev["ts"])
        if (ts - before) <= moment <= (ts + after):
            return {
                "title": ev["title"],
                "currency": ev["currency"],
                "impact": ev["impact"],
                "ts": ts,
                "source": ev.get("source"),
                "window": {
                    "before_min": before_min,
                    "after_min": after_min,
                },
            }
    return None
