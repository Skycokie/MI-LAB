"""
Capital.com CFD market data (read-only).

Uses the Capital.com public API *market data* endpoints only — session,
market info and historical prices. No trading endpoints are touched.

Why: Capital CFDs quote live during European hours (indices, gold, oil,
FX), where Yahoo is delayed ~15 min and Alpaca ETFs are asleep. Prices
are broker CFD quotes (bid/ask); SMC works on the mid price.

Auth: POST /api/v1/session with X-CAP-API-KEY + identifier (account
email) + API-key password. Sessions live ~10 minutes; we re-authenticate
transparently and retry once on HTTP 401.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd
import requests

logger = logging.getLogger(__name__)

_TIMEOUT = 15
_SESSION_TTL_SEC = 9 * 60  # Capital sessions expire after ~10 min idle.

# Lab display symbol -> Capital.com epic.
EPIC_MAP: dict[str, str] = {
    "US100": "US100",
    "NAS100": "US100",
    "USTECH": "US100",
    "USA500": "US500",
    "US500": "US500",
    "SPX500": "US500",
    "US30": "US30",
    "DJ30": "US30",
    "WALLSTREET": "US30",
    "GER40": "DE40",
    "DE40": "DE40",
    "DAX40": "DE40",
    "DAX": "DE40",
    "UK100": "UK100",
    "FTSE100": "UK100",
    "FRA40": "FR40",
    "CAC40": "FR40",
    # Euro Stoxx 50 — Capital epic is EU50 ("EU Stocks 50").
    "EU50": "EU50",
    "EUSTX50": "EU50",
    "STOXX50": "EU50",
    "SPA35": "ES35",
    "IBEX35": "ES35",
    "ITA40": "IT40",
    "SWI20": "SWI20",
    "SMI20": "SWI20",
    "JPN225": "JAPAN225",
    "JP225": "JAPAN225",
    "NI225": "JAPAN225",
    "AUS200": "AUS200",
    "AU200": "AUS200",
    "HK50": "HK50",
    "HKCHINA50": "HK50",
    "GOLD": "GOLD",
    "XAUUSD": "GOLD",
    "OIL": "OIL_CRUDE",
    "USOIL": "OIL_CRUDE",
    "BRENT": "OIL_BRENT",
    # XTB "GASOLINE" — NYMEX RBOB; Capital epic is also GASOLINE.
    "GASOLINE": "GASOLINE",
    "RBOB": "GASOLINE",
    # DAX 40 share CFDs (Xetra tickers) — live during Xetra hours,
    # where Yahoo is delayed ~15 min. Epics verified via markets search.
    "ADS.DE": "ADSGN",
    "AIR.DE": "AIRFR",
    "ALV.DE": "ALVD",
    "BAS.DE": "BASD",
    "BAYN.DE": "BAYN",
    "BEI.DE": "BEI",
    "BMW.DE": "BMW",
    "BNR.DE": "BNR",
    "CBK.DE": "CBK",
    "CON.DE": "COND",
    "DB1.DE": "DB1",
    "DBK.DE": "DBK",
    "DHL.DE": "DHL",
    "DTE.DE": "DTED",
    "DTG.DE": "DTG",
    "ENR.DE": "ENRUS",
    "EOAN.DE": "EOAN",
    "FME.DE": "FME",
    "FRE.DE": "FRE",
    "G1A.DE": "G1A",
    "G24.DE": "G24",
    "HEI.DE": "HEID",
    "HEN3.DE": "HEN3",
    "HNR1.DE": "HNR1",
    "IFX.DE": "IFX",
    "MBG.DE": "MBGN",
    "MRK.DE": "MRKD",
    "MTX.DE": "MTXDE",
    "MUV2.DE": "MUV2",
    "PAH3.DE": "PAH3",
    "QIA.DE": "QIA0",
    "RHM.DE": "RHM",
    "RWE.DE": "RWE",
    "SAP.DE": "SAPD",
    "SHL.DE": "SHL",
    "SIE.DE": "SIE",
    "SY1.DE": "SY1",
    "VNA.DE": "VNA",
    "VOW3.DE": "VOW3",
    "ZAL.DE": "ZAL",
}

_RESOLUTION: dict[str, str] = {
    "1m": "MINUTE",
    "5m": "MINUTE_5",
    "15m": "MINUTE_15",
    "1h": "HOUR",
}

# Capital allows max=1000 per prices request; plenty for SMC windows.
_MAX_BARS: dict[str, int] = {"1m": 1000, "5m": 1000, "15m": 1000, "1h": 750}


def capital_configured() -> bool:
    return bool(
        os.getenv("CAPITAL_API_KEY", "").strip()
        and os.getenv("CAPITAL_IDENTIFIER", "").strip()
        and os.getenv("CAPITAL_API_PASSWORD", "").strip()
    )


def capital_epic(display: str) -> str | None:
    raw = display.upper().strip()
    if raw in EPIC_MAP:
        return EPIC_MAP[raw]
    # Plain FX pairs (EURUSD, GBPJPY, ...) trade under their own epic.
    compact = raw.replace("/", "").replace("=X", "")
    if len(compact) == 6 and compact.isalpha():
        return compact
    return None


def _base_url() -> str:
    env = os.getenv("CAPITAL_ENV", "demo").strip().lower()
    return (
        "https://api-capital.backend-capital.com"
        if env == "live"
        else "https://demo-api-capital.backend-capital.com"
    )


class _CapitalSession:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._http = requests.Session()
        self._expires_at = 0.0

    def _authenticate(self) -> None:
        resp = self._http.post(
            f"{_base_url()}/api/v1/session",
            json={
                "identifier": os.getenv("CAPITAL_IDENTIFIER", "").strip(),
                "password": os.getenv("CAPITAL_API_PASSWORD", "").strip(),
                "encryptedPassword": False,
            },
            headers={
                "X-CAP-API-KEY": os.getenv("CAPITAL_API_KEY", "").strip(),
                "Content-Type": "application/json",
            },
            timeout=_TIMEOUT,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"Capital session failed: HTTP {resp.status_code} {resp.text[:200]}")
        self._http.headers.update(
            {
                "CST": resp.headers.get("CST", ""),
                "X-SECURITY-TOKEN": resp.headers.get("X-SECURITY-TOKEN", ""),
                "X-CAP-API-KEY": os.getenv("CAPITAL_API_KEY", "").strip(),
            }
        )
        self._expires_at = time.time() + _SESSION_TTL_SEC

    def get(self, path: str, params: dict[str, Any] | None = None) -> requests.Response:
        with self._lock:
            if time.time() >= self._expires_at:
                self._authenticate()
            resp = self._http.get(f"{_base_url()}{path}", params=params, timeout=_TIMEOUT)
            if resp.status_code == 401:  # expired early -> re-auth once
                self._authenticate()
                resp = self._http.get(f"{_base_url()}{path}", params=params, timeout=_TIMEOUT)
            return resp


_SESSION = _CapitalSession()


def _mid(price: dict[str, Any] | None) -> float:
    if not price:
        return float("nan")
    bid = float(price.get("bid") or 0)
    ask = float(price.get("ask") or 0)
    if bid > 0 and ask > 0:
        return (bid + ask) / 2.0
    return bid or ask


def _bid_ask(price: dict[str, Any] | None) -> tuple[float, float]:
    if not price:
        return float("nan"), float("nan")
    bid = float(price.get("bid") or 0) or float("nan")
    ask = float(price.get("ask") or 0) or float("nan")
    return bid, ask


def fetch_capital_history(
    display: str,
    interval: str,
    start: datetime | None = None,
    end: datetime | None = None,
    *,
    window_days: int = 3,
) -> tuple[pd.DataFrame, dict[str, Any]] | None:
    """
    Paginated Capital.com OHLCV with separate bid/ask columns.

    Windows of `window_days` (default 3) keep each request under the
    1000-bar cap. Columns: Open/High/Low/Close (mid), BidOpen/AskOpen/
    BidHigh/AskHigh/BidLow/AskLow/BidClose/AskClose, Volume.
    """
    epic = capital_epic(display)
    resolution = _RESOLUTION.get(interval)
    if not epic or not resolution or not capital_configured():
        return None

    now = datetime.now(timezone.utc)
    end_ts = end.astimezone(timezone.utc) if end else now
    start_ts = (
        start.astimezone(timezone.utc)
        if start
        else end_ts - timedelta(days=120)
    )
    if start_ts >= end_ts:
        return None

    records: list[dict[str, Any]] = []
    index: list[pd.Timestamp] = []
    cursor = start_ts
    windows = 0
    while cursor < end_ts and windows < 80:
        windows += 1
        chunk_end = min(cursor + timedelta(days=window_days), end_ts)
        params: dict[str, Any] = {
            "resolution": resolution,
            "max": _MAX_BARS.get(interval, 1000),
            "from": cursor.strftime("%Y-%m-%dT%H:%M:%S"),
            "to": chunk_end.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        try:
            resp = _SESSION.get(f"/api/v1/prices/{epic}", params=params)
            if resp.status_code != 200:
                logger.warning(
                    "Capital history %s %s→%s HTTP %s",
                    epic, params["from"], params["to"], resp.status_code,
                )
                cursor = chunk_end
                continue
            rows = resp.json().get("prices") or []
        except Exception as exc:  # noqa: BLE001
            logger.warning("Capital history failed for %s: %s", epic, exc)
            return None

        for row in rows:
            try:
                ts = pd.Timestamp(row["snapshotTimeUTC"])
                if ts.tzinfo is None:
                    ts = ts.tz_localize("UTC")
                o_b, o_a = _bid_ask(row.get("openPrice"))
                h_b, h_a = _bid_ask(row.get("highPrice"))
                l_b, l_a = _bid_ask(row.get("lowPrice"))
                c_b, c_a = _bid_ask(row.get("closePrice"))
                o, h = _mid(row.get("openPrice")), _mid(row.get("highPrice"))
                lo, c = _mid(row.get("lowPrice")), _mid(row.get("closePrice"))
                if not all(pd.notna(v) and v > 0 for v in (o, h, lo, c)):
                    continue
                index.append(ts)
                records.append(
                    {
                        "Open": o, "High": h, "Low": lo, "Close": c,
                        "BidOpen": o_b, "AskOpen": o_a,
                        "BidHigh": h_b, "AskHigh": h_a,
                        "BidLow": l_b, "AskLow": l_a,
                        "BidClose": c_b, "AskClose": c_a,
                        "Volume": float(row.get("lastTradedVolume") or 0),
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
        cursor = chunk_end
        time.sleep(0.12)

    if len(records) < 32:
        return None
    df = pd.DataFrame(records, index=pd.DatetimeIndex(index))
    df = df[~df.index.duplicated(keep="last")].sort_index()
    meta: dict[str, Any] = {
        "epic": epic,
        "source": "capital",
        "start": str(df.index[0]),
        "end": str(df.index[-1]),
        "bars": len(df),
        "note": (
            f"Capital.com CFD history {display.upper().strip()}->{epic} "
            f"(bid/ask, {len(df)} bars)"
        ),
    }
    return df, meta


def fetch_capital_bars(
    display: str, interval: str
) -> tuple[pd.DataFrame, dict[str, Any]] | None:
    """
    Live CFD OHLCV bars (mid price) for SMC, Yahoo-style capitalized
    columns. Returns None on any failure so callers fall back to the
    previous feed (Alpaca / Yahoo).
    """
    epic = capital_epic(display)
    resolution = _RESOLUTION.get(interval)
    if not epic or not resolution or not capital_configured():
        return None
    try:
        resp = _SESSION.get(
            f"/api/v1/prices/{epic}",
            params={"resolution": resolution, "max": _MAX_BARS.get(interval, 1000)},
        )
        if resp.status_code != 200:
            logger.warning("Capital prices %s -> HTTP %s", epic, resp.status_code)
            return None
        rows = resp.json().get("prices") or []
    except Exception as exc:  # noqa: BLE001 - feed must never break SMC
        logger.warning("Capital fetch failed for %s: %s", epic, exc)
        return None

    records: list[dict[str, Any]] = []
    index: list[pd.Timestamp] = []
    for row in rows:
        try:
            ts = pd.Timestamp(row["snapshotTimeUTC"])
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            o, h = _mid(row.get("openPrice")), _mid(row.get("highPrice"))
            lo, c = _mid(row.get("lowPrice")), _mid(row.get("closePrice"))
            if not all(pd.notna(v) and v > 0 for v in (o, h, lo, c)):
                continue
            o_b, o_a = _bid_ask(row.get("openPrice"))
            h_b, h_a = _bid_ask(row.get("highPrice"))
            l_b, l_a = _bid_ask(row.get("lowPrice"))
            c_b, c_a = _bid_ask(row.get("closePrice"))
            index.append(ts)
            records.append(
                {
                    "Open": o,
                    "High": h,
                    "Low": lo,
                    "Close": c,
                    "BidOpen": o_b,
                    "AskOpen": o_a,
                    "BidHigh": h_b,
                    "AskHigh": h_a,
                    "BidLow": l_b,
                    "AskLow": l_a,
                    "BidClose": c_b,
                    "AskClose": c_a,
                    "Volume": float(row.get("lastTradedVolume") or 0),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    if len(records) < 32:
        return None
    df = pd.DataFrame(records, index=pd.DatetimeIndex(index))
    df = df[~df.index.duplicated(keep="last")].sort_index()
    meta: dict[str, Any] = {
        "epic": epic,
        "note": (
            f"Capital.com CFD live {display.upper().strip()}->{epic} "
            "(mid + bid/ask, read-only)"
        ),
    }
    return df, meta


def fetch_capital_quote(display: str) -> dict[str, Any] | None:
    """
    Live CFD quote (mid) for watchlist rows: latest 1m bar close plus
    the previous completed daily close for the day-change. Returns
    {price, prev_close, as_of, epic} or None on any failure.
    """
    epic = capital_epic(display)
    if not epic or not capital_configured():
        return None
    try:
        resp = _SESSION.get(
            f"/api/v1/prices/{epic}",
            params={"resolution": "MINUTE", "max": 3},
        )
        if resp.status_code != 200:
            return None
        rows = resp.json().get("prices") or []
        if not rows:
            return None
        last = rows[-1]
        price = _mid(last.get("closePrice"))
        if not price or price != price:  # NaN guard
            return None
        as_of = str(last.get("snapshotTimeUTC") or "")

        prev_close: float | None = None
        day = _SESSION.get(
            f"/api/v1/prices/{epic}",
            params={"resolution": "DAY", "max": 3},
        )
        if day.status_code == 200:
            drows = day.json().get("prices") or []
            closes = [
                _mid(r.get("closePrice")) for r in drows
            ]
            closes = [c for c in closes if c and c == c]
            if len(closes) >= 2:
                # Last DAY row is the session the price belongs to
                # (partial while open), so the prior row is prev close.
                prev_close = float(closes[-2])
            elif closes:
                prev_close = float(closes[-1])
        return {
            "price": float(price),
            "prev_close": prev_close,
            "as_of": as_of,
            "epic": epic,
        }
    except Exception as exc:  # noqa: BLE001 - feed must never break quotes
        logger.warning("Capital quote failed for %s: %s", epic, exc)
        return None


def fetch_client_sentiment(
    displays: list[str] | None = None,
) -> list[dict[str, Any]]:
    """
    Read-only Capital.com client positioning (long/short %).

    GET /api/v1/clientsentiment?marketIds=EPIC1,EPIC2
    Returns one row per known display symbol. Empty list on any failure.
    """
    if not capital_configured():
        return []

    wanted = displays or list(
        {
            "US100",
            "USA500",
            "US30",
            "GER40",
            "UK100",
            "GOLD",
            "OIL",
            "EURUSD",
            "GBPUSD",
            "USDJPY",
        }
    )
    epic_to_display: dict[str, str] = {}
    for display in wanted:
        epic = capital_epic(display)
        if epic:
            epic_to_display[epic] = display.upper().strip()
    if not epic_to_display:
        return []

    try:
        resp = _SESSION.get(
            "/api/v1/clientsentiment",
            params={"marketIds": ",".join(epic_to_display.keys())},
        )
        if resp.status_code != 200:
            logger.warning("Capital clientsentiment -> HTTP %s", resp.status_code)
            return []
        rows = resp.json().get("clientSentiments") or []
    except Exception as exc:  # noqa: BLE001 - poller must never break the app
        logger.warning("Capital clientsentiment failed: %s", exc)
        return []

    out: list[dict[str, Any]] = []
    for row in rows:
        market_id = str(row.get("marketId") or "").strip()
        display = epic_to_display.get(market_id)
        if not display:
            continue
        try:
            long_pct = float(row["longPositionPercentage"])
            short_pct = float(row["shortPositionPercentage"])
        except (KeyError, TypeError, ValueError):
            continue
        out.append(
            {
                "symbol": display,
                "epic": market_id,
                "long_pct": round(long_pct, 2),
                "short_pct": round(short_pct, 2),
            }
        )
    return out


def status() -> dict[str, Any]:
    out: dict[str, Any] = {
        "configured": capital_configured(),
        "env": os.getenv("CAPITAL_ENV", "demo").strip().lower(),
        "session_ok": False,
        "error": None,
    }
    if not out["configured"]:
        out["error"] = "CAPITAL_* not set in backend/.env"
        return out
    try:
        resp = _SESSION.get("/api/v1/session")
        out["session_ok"] = resp.status_code == 200
        if resp.status_code != 200:
            out["error"] = f"HTTP {resp.status_code}"
    except Exception as exc:  # noqa: BLE001
        out["error"] = str(exc)[:200]
    return out
