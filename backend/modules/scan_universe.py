"""
Live scan universe for Sweep ENTRY_ZONE (Scanner + journal).

Covers every Capital.com epic we map, every HTX spot base we know,
and the liquid US Alpaca equity list. Yahoo delayed feeds are still
excluded from hits / journal.
"""

from __future__ import annotations

from pathlib import Path

LIVE_SOURCES = frozenset(
    {
        "capital_cfd",
        "htx",
        "alpaca",
        "alpaca_iex",
        "alpaca_iex_rest",
    }
)

SCAN_INTERVALS: list[str] = ["1m", "5m", "15m", "1h"]

_ALPACA_UNIVERSE_PATH = (
    Path(__file__).resolve().parent.parent / "data" / "scanner_universe_us.txt"
)

# Preferred Lab display name per Capital epic (aliases collapse to these).
_CAPITAL_PREFERRED: list[str] = [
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
    "XAUUSD",
    "OIL",
    "BRENT",
    "GASOLINE",
]

# FX majors / crosses — Capital epic == 6-letter pair.
_FX_PAIRS: list[str] = [
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "USDCHF",
    "AUDUSD",
    "USDCAD",
    "NZDUSD",
    "EURGBP",
    "EURJPY",
    "GBPJPY",
    "AUDJPY",
    "EURCHF",
    "EURAUD",
    "GBPAUD",
    "EURNZD",
    "GBPCAD",
    "CADJPY",
    "CHFJPY",
    "NZDJPY",
    "AUDCAD",
    "AUDNZD",
    "EURCAD",
    "GBPNZD",
    "AUDCHF",
    "NZDCAD",
    "NZDCHF",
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


def _capital_universe() -> list[str]:
    from modules.capital_data import EPIC_MAP, capital_epic

    epic_to_display: dict[str, str] = {}

    def take(display: str) -> None:
        epic = capital_epic(display)
        if not epic:
            return
        prev = epic_to_display.get(epic)
        if prev is None:
            epic_to_display[epic] = display.upper().strip()
            return
        # Prefer Xetra share form (ADS.DE) over short aliases.
        if display.upper().endswith(".DE") and not prev.endswith(".DE"):
            epic_to_display[epic] = display.upper().strip()

    for sym in _CAPITAL_PREFERRED:
        take(sym)
    for sym in _FX_PAIRS:
        take(sym)
    # Remaining mapped epics (DAX share CFDs, extra aliases).
    for display in EPIC_MAP:
        take(display)

    return list(epic_to_display.values())


def _htx_universe() -> list[str]:
    from modules.market_data import _HTX_BASES

    out: list[str] = []
    for base in _HTX_BASES:
        if base == "XBT":  # alias of BTC
            continue
        out.append(f"{base}.US")
    return out


def _alpaca_universe() -> list[str]:
    if not _ALPACA_UNIVERSE_PATH.exists():
        return ["SPY", "QQQ", "AAPL", "NVDA", "TSLA", "MSFT", "AMZN", "META"]
    out: list[str] = []
    for line in _ALPACA_UNIVERSE_PATH.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        out.append(raw.upper())
    return out


def build_scan_symbols() -> list[str]:
    return _dedupe(_capital_universe() + _htx_universe() + _alpaca_universe())


SCAN_SYMBOLS: list[str] = build_scan_symbols()


def scan_symbols() -> list[str]:
    # Rebuild so EPIC_MAP / HTX / file edits pick up without process restart
    # in long-lived workers that reload modules; cheap (no network).
    return build_scan_symbols()


def is_live_feed(data_source: str | None) -> bool:
    return str(data_source or "").strip().lower() in LIVE_SOURCES
