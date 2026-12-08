"""
Live scan universe for Sweep ENTRY_ZONE (Scanner + journal).

Only instruments with a live feed: Capital.com CFDs or HTX crypto.
Yahoo delayed and Alpaca IEX names are not included.
"""

from __future__ import annotations

LIVE_SOURCES = frozenset({"capital_cfd", "htx"})

SCAN_INTERVALS: list[str] = ["5m", "15m", "1h"]

# Display symbols (one per Capital epic / HTX pair). Global, not US-only.
_CORE: list[str] = [
    # Indices — Capital CFDs
    "US100",
    "USA500",
    "US30",
    "GER40",
    "UK100",
    "FRA40",
    "EU50",
    "SPA35",
    "ITA40",
    "SWI20",
    "JPN225",
    "AUS200",
    "HK50",
    # Forex — Capital 6-letter epics
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "GBPJPY",
    "AUDUSD",
    "EURJPY",
    "USDCAD",
    "NZDUSD",
    "USDCHF",
    # Metals / energy
    "XAUUSD",
    "OIL",
    "BRENT",
    "GASOLINE",
    # Crypto — HTX spot (broker-style tickers)
    "BTC.US",
    "ETH.US",
    "SOL.US",
    "XRP.US",
    "TRUMP.US",
]


def _dedupe(symbols: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in symbols:
        sym = raw.strip().upper()
        if not sym or sym in seen:
            continue
        seen.add(sym)
        out.append(sym)
    return out


SCAN_SYMBOLS: list[str] = _dedupe(_CORE)


def scan_symbols() -> list[str]:
    return list(SCAN_SYMBOLS)


def is_live_feed(data_source: str | None) -> bool:
    return str(data_source or "").strip().lower() in LIVE_SOURCES
