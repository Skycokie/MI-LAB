"""
OHLCV history shared by Kronos Forecast and Volume Profile.

Routing (first success wins):
  1. HTX     — crypto pairs (public klines, no key required)
  2. Capital — CFD indices / FX / gold / oil when Capital keys + epic exist
  3. Alpaca  — plain US equity / ETF symbols when Alpaca keys are set
  4. Yahoo   — delayed fallback (~15m)

Volume Profile uses this chain first and falls back to its own
yfinance path (FX CME-future volume, non-US indices) when the chain
cannot supply at least two sessions.
"""

from __future__ import annotations

import logging
import math
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd
import requests
import yfinance as yf

from modules.volume_profile import is_fx_pair

logger = logging.getLogger(__name__)

_HTTP_TIMEOUT = 10

# Base crypto tickers → HTX USDT spot pair.
_HTX_BASES: dict[str, str] = {
    "BTC": "btcusdt",
    "XBT": "btcusdt",
    "ETH": "ethusdt",
    "SOL": "solusdt",
    "XRP": "xrpusdt",
    "DOGE": "dogeusdt",
    "ADA": "adausdt",
    "BNB": "bnbusdt",
    "AVAX": "avaxusdt",
    "LINK": "linkusdt",
    "DOT": "dotusdt",
    "LTC": "ltcusdt",
    "BCH": "bchusdt",
    "TRX": "trxusdt",
    "TON": "tonusdt",
    "SUI": "suiusdt",
    "PEPE": "pepeusdt",
    "TRUMP": "trumpusdt",
}

# Display aliases → HTX spot symbols (lowercase, quote USDT).
# Includes Yahoo (BTC-USD), pairs (BTCUSDT), and broker CFDs (BTC.US).
_HTX_ALIASES: dict[str, str] = {}
for _base, _htx in _HTX_BASES.items():
    _HTX_ALIASES[_base] = _htx
    _HTX_ALIASES[f"{_base}USD"] = _htx
    _HTX_ALIASES[f"{_base}USDT"] = _htx
    _HTX_ALIASES[f"{_base}-USD"] = _htx
    _HTX_ALIASES[f"{_base}.US"] = _htx  # Trading212 / CFD-style crypto
    _HTX_ALIASES[f"{_base}.USD"] = _htx

# Forex / index aliases that must not go to Alpaca or HTX.
_FOREX_ALIASES: set[str] = {
    "EUR",
    "EURUSD",
    "EURUSD=X",
    "GBP",
    "GBPUSD",
    "GBPUSD=X",
    "JPY",
    "USDJPY",
    "USDJPY=X",
    "AUD",
    "AUDUSD",
    "AUDUSD=X",
    "CAD",
    "USDCAD",
    "USDCAD=X",
    "CHF",
    "USDCHF",
    "USDCHF=X",
    "SPX",
    "SP500",
    # Index / commodity CFDs — Yahoo proxies, not Alpaca equities
    "USA500",
    "US500",
    "SPX500",
    "US100",
    "NAS100",
    "USTECH",
    "US30",
    "DJ30",
    "WALLSTREET",
    "GER40",
    "DE40",
    "DAX40",
    "DAX",
    "UK100",
    "FTSE100",
    "FRA40",
    "CAC40",
    "JPN225",
    "JP225",
    "NI225",
    "EU50",
    "EUSTX50",
    "AUS200",
    "AU200",
    "HK50",
    "HKCHINA50",
    "SPA35",
    "IBEX35",
    "SWI20",
    "SMI20",
    "ITA40",
    "GOLD",
    "XAUUSD",
    "OIL",
    "USOIL",
    "BRENT",
    "GASOLINE",
    "RBOB",
    "VIX",
    "US10Y",
    "TNX",
}

# Lab index CFDs → liquid US ETF proxies for Alpaca IEX real-time bars.
# Prices are rescaled onto the Yahoo futures scale (NQ=F / ES=F / YM=F)
# before they reach SMC, so levels stay comparable with the old Yahoo feed.
ALPACA_INDEX_PROXY: dict[str, str] = {
    "US100": "QQQ",
    "NAS100": "QQQ",
    "USTECH": "QQQ",
    "NDX": "QQQ",
    "^NDX": "QQQ",
    "USA500": "SPY",
    "US500": "SPY",
    "SPX500": "SPY",
    "SPX": "SPY",
    "US30": "DIA",
    "DJ30": "DIA",
    "WALLSTREET": "DIA",
}

# Enough bars for SMC's visible window + warm-up + previous-session PDH/PDL.
_ALPACA_INDEX_LOOKBACK: dict[str, int] = {
    "1m": 2600,
    "5m": 1400,
    "15m": 900,
    "1h": 600,
}


def alpaca_index_proxy(display: str) -> str | None:
    return ALPACA_INDEX_PROXY.get(display.upper().strip())


_ALPACA_TIMEFRAME: dict[str, str] = {
    "1m": "1Min",
    "5m": "5Min",
    "15m": "15Min",
    "30m": "30Min",
    "60m": "1Hour",
    "1h": "1Hour",
}

_HTX_PERIOD: dict[str, str] = {
    "1m": "1min",
    "5m": "5min",
    "15m": "15min",
    "30m": "30min",
    "60m": "60min",
    "1h": "60min",
}

_YF_PERIOD: dict[str, str] = {
    "1m": "7d",
    "2m": "60d",
    "5m": "60d",
    "15m": "60d",
    "30m": "60d",
    "60m": "730d",
    "1h": "730d",
}

_HTX_BASE = "https://api.huobi.pro"

# Extra bars to request so lookback is still met after dropna / session gaps.
_FETCH_PAD = 1.25


def alpaca_configured() -> bool:
    return bool(os.getenv("ALPACA_API_KEY_ID") and os.getenv("ALPACA_API_SECRET_KEY"))


def htx_configured() -> bool:
    """Public HTX klines need no key; always available."""
    return True


def feed_tag() -> str:
    """Cache-key fragment so Capital / Alpaca / HTX config changes bust Yahoo payloads."""
    try:
        from modules import capital_data

        cap = int(bool(capital_data.capital_configured()))
    except Exception:  # noqa: BLE001
        cap = 0
    return f"a{int(alpaca_configured())}h{int(htx_configured())}c{cap}"


def is_forex_symbol(display: str) -> bool:
    return display.upper().strip() in _FOREX_ALIASES or is_fx_pair(display)


def is_crypto_symbol(display: str) -> bool:
    return _resolve_htx_symbol(display) is not None


def _resolve_htx_symbol(display: str) -> str | None:
    """Map a Lab ticker to an HTX spot symbol, or None if not crypto."""
    raw = display.upper().strip()
    if raw in _FOREX_ALIASES:
        return None
    if raw in _HTX_ALIASES:
        return _HTX_ALIASES[raw]
    # Broker CFD with venue suffix: BTC.US → BTC
    if "." in raw:
        base, _suffix = raw.rsplit(".", 1)
        if base in _HTX_BASES:
            return _HTX_BASES[base]
    # Already an HTX-style pair: BTCUSDT, ethusdt, BTC/USDT
    compact = raw.replace("/", "").replace("-", "").replace("_", "").replace(".", "")
    if compact.endswith(("USDT", "USDC")) and len(compact) >= 6:
        return compact.lower()
    return None


def _normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame | None:
    """Ensure lowercase open/high/low/close/volume columns; return None if empty."""
    if df is None or df.empty:
        return None
    out = df.copy()
    out.columns = [str(c).lower() for c in out.columns]
    need = ["open", "high", "low", "close"]
    if not all(c in out.columns for c in need):
        return None
    if "volume" not in out.columns:
        out["volume"] = 0.0
    out = out.dropna(subset=need)
    if out.empty:
        return None
    out["volume"] = out["volume"].fillna(0.0)
    if not isinstance(out.index, pd.DatetimeIndex):
        out.index = pd.to_datetime(out.index, utc=True)
    return out[["open", "high", "low", "close", "volume"]]


def _lookback_start(interval: str, lookback: int) -> datetime:
    minutes = {
        "1m": 1,
        "5m": 5,
        "15m": 15,
        "30m": 30,
        "60m": 60,
        "1h": 60,
    }.get(interval, 5)
    # Equities trade ~6.5h/day and skip weekends. Use a wide calendar
    # window so Monday mornings / holidays still return enough bars.
    bars = int(lookback * _FETCH_PAD) + 50
    trading_minutes = bars * minutes
    # ~1 trading day ≈ 6.5h; pad 5× for nights/weekends, floor at 14 days.
    calendar_minutes = max(trading_minutes * 5, 14 * 24 * 60)
    return datetime.now(timezone.utc) - timedelta(minutes=calendar_minutes)


def _fetch_htx(display: str, interval: str, lookback: int) -> pd.DataFrame | None:
    symbol = _resolve_htx_symbol(display)
    period = _HTX_PERIOD.get(interval)
    if not symbol or not period:
        return None

    size = min(2000, max(32, int(lookback * _FETCH_PAD) + 50))
    url = f"{_HTX_BASE}/market/history/kline"
    params: dict[str, Any] = {
        "symbol": symbol,
        "period": period,
        "size": size,
    }
    try:
        resp = requests.get(url, params=params, timeout=_HTTP_TIMEOUT)
        if resp.status_code != 200:
            logger.warning("HTX %s → HTTP %s: %s", symbol, resp.status_code, resp.text[:200])
            return None
        payload = resp.json()
        if payload.get("status") != "ok":
            logger.warning("HTX %s → status=%s err=%s", symbol, payload.get("status"), payload.get("err-msg"))
            return None
        candles = payload.get("data") or []
    except Exception as exc:
        logger.warning("HTX fetch failed for %s: %s", symbol, exc)
        return None

    if not candles:
        return None

    # HTX returns newest-first; Kronos needs chronological ascending.
    rows: list[dict[str, Any]] = []
    index: list[pd.Timestamp] = []
    for c in reversed(candles):
        try:
            index.append(pd.to_datetime(int(c["id"]), unit="s", utc=True))
            rows.append(
                {
                    "open": float(c["open"]),
                    "high": float(c["high"]),
                    "low": float(c["low"]),
                    "close": float(c["close"]),
                    # `amount` = base-asset volume; `vol` = quote notional.
                    "volume": float(c.get("amount") or c.get("vol") or 0),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    if not rows:
        return None
    df = pd.DataFrame(rows, index=pd.DatetimeIndex(index))
    return _normalize_ohlcv(df)


def fetch_htx_bars(
    display: str, interval: str, lookback: int, min_bars: int = 40
) -> pd.DataFrame | None:
    """
    Live HTX spot candles with Yahoo-style columns (Open/High/Low/Close/Volume).

    None when the symbol is not crypto, HTX has no such pair, or fewer than
    `min_bars` candles came back — callers then fall back to another feed.
    """
    if not is_crypto_symbol(display):
        return None
    try:
        df = _fetch_htx(display, interval, lookback)
    except Exception:  # noqa: BLE001 - a live feed must never break analysis
        return None
    if df is None or len(df) < min_bars:
        return None
    return df.rename(
        columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "volume": "Volume",
        }
    )


def price_decimals(display: str, price: float) -> int:
    """
    Decimals to keep when rounding price levels for `display`.

    FX keeps 5 and everything else 2, as before. Crypto keeps five significant
    digits (never fewer than 2 decimals), because two decimals collapse entry,
    stop and target into one number on coins priced under 1 USD.
    """
    # is_fx_pair only: _FOREX_ALIASES also lists indices (GER40), which keep 2.
    if is_fx_pair(display):
        return 5
    if not is_crypto_symbol(display):
        return 2
    p = abs(float(price))
    if not math.isfinite(p) or p <= 0:
        return 2
    return max(2, min(12, 4 - math.floor(math.log10(p))))


def _fetch_alpaca(
    display: str,
    interval: str,
    lookback: int,
    proxy_symbol: str | None = None,
) -> pd.DataFrame | None:
    tf = _ALPACA_TIMEFRAME.get(interval)
    if not tf:
        return None
    key = os.getenv("ALPACA_API_KEY_ID", "").strip()
    secret = os.getenv("ALPACA_API_SECRET_KEY", "").strip()
    if not key or not secret:
        return None

    symbol = (proxy_symbol or display).upper().strip()
    if proxy_symbol is None:
        # Skip CFD / forex / crypto — Alpaca is US equities.
        if "." in symbol or "=" in symbol or "/" in symbol:
            return None
        if symbol in _FOREX_ALIASES or is_fx_pair(symbol) or _resolve_htx_symbol(symbol):
            return None

    start = _lookback_start(interval, lookback).strftime("%Y-%m-%dT%H:%M:%SZ")
    need_bars = min(10000, int(lookback * _FETCH_PAD) + 100)
    url = f"https://data.alpaca.markets/v2/stocks/{symbol}/bars"
    headers = {
        "APCA-API-KEY-ID": key,
        "APCA-API-SECRET-KEY": secret,
    }
    # Newest-first so early page cutoffs still give recent bars (weekends/holidays).
    params: dict[str, Any] = {
        "timeframe": tf,
        "start": start,
        "limit": need_bars,
        "adjustment": "split",
        "feed": "iex",
        "sort": "desc",
    }
    all_bars: list[dict[str, Any]] = []
    page_token: str | None = None
    try:
        while True:
            if page_token:
                params["page_token"] = page_token
            resp = requests.get(url, headers=headers, params=params, timeout=_HTTP_TIMEOUT)
            if resp.status_code != 200:
                logger.warning("Alpaca %s → HTTP %s: %s", symbol, resp.status_code, resp.text[:200])
                return None
            payload = resp.json()
            bars = payload.get("bars") or []
            all_bars.extend(bars)
            page_token = payload.get("next_page_token")
            if not page_token or len(all_bars) >= need_bars:
                break
    except Exception as exc:
        logger.warning("Alpaca fetch failed for %s: %s", symbol, exc)
        return None

    if not all_bars:
        return None

    # Restore chronological order for Kronos.
    all_bars = list(reversed(all_bars[:need_bars]))

    rows: list[dict[str, Any]] = []
    index: list[pd.Timestamp] = []
    for b in all_bars:
        try:
            index.append(pd.Timestamp(b["t"]))
            rows.append(
                {
                    "open": float(b["o"]),
                    "high": float(b["h"]),
                    "low": float(b["l"]),
                    "close": float(b["c"]),
                    "volume": float(b.get("v") or 0),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    if not rows:
        return None
    df = pd.DataFrame(rows, index=pd.DatetimeIndex(index))
    return _normalize_ohlcv(df)


def fetch_alpaca_equity_bars(
    display: str,
    interval: str,
    lookback: int | None = None,
    min_bars: int = 40,
) -> tuple[pd.DataFrame, dict[str, Any]] | None:
    """
    Live Alpaca IEX US equity/ETF bars with Yahoo-style OHLCV columns.

    Skips CFDs, FX and crypto (those belong to Capital / HTX). Returns
    None so callers can fall back to Yahoo when the symbol is not a
    plain US ticker or Alpaca has no bars.
    """
    if not alpaca_configured() or interval not in _ALPACA_TIMEFRAME:
        return None
    raw = display.upper().strip()
    # Broker-style crypto / FX / index aliases are not Alpaca equities.
    if (
        "." in raw
        or "=" in raw
        or "/" in raw
        or raw in _FOREX_ALIASES
        or is_fx_pair(raw)
        or _resolve_htx_symbol(raw)
        or alpaca_index_proxy(raw)
    ):
        return None
    # Alpaca uses BRK.B; our universe file keeps Yahoo's BRK-B.
    alpaca_sym = raw.replace("-", ".")
    need = int(lookback or _ALPACA_INDEX_LOOKBACK.get(interval, 900))
    try:
        df = _fetch_alpaca(display, interval, need, proxy_symbol=alpaca_sym)
    except Exception:  # noqa: BLE001 - live feed must never break analysis
        return None
    if df is None or len(df) < min_bars:
        return None
    out = df.rename(
        columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "volume": "Volume",
        }
    )[["Open", "High", "Low", "Close", "Volume"]]
    return out, {
        "proxy_symbol": alpaca_sym,
        "note": f"Alpaca IEX {alpaca_sym}",
        "live_stream": False,
    }


def fetch_alpaca_index_bars(
    display: str,
    yahoo_symbol: str,
    interval: str,
) -> tuple[pd.DataFrame, dict[str, Any]] | None:
    """
    Real-time index bars for SMC: Alpaca IEX ETF bars (QQQ/SPY/DIA)
    rescaled onto the Yahoo futures scale, merged over the Yahoo series.

    Yahoo seeds the history (and the futures/ETF scale ratio); Alpaca
    replaces overlapping bars and appends fresher ones, which removes
    Yahoo's ~10-15 min delay from the live edge. Returns Yahoo-style
    capitalized OHLCV plus metadata, or None to fall back to Yahoo.
    """
    proxy = alpaca_index_proxy(display)
    if not proxy or not alpaca_configured() or interval not in _ALPACA_TIMEFRAME:
        return None

    lookback = _ALPACA_INDEX_LOOKBACK.get(interval, 1200)
    alpaca = _fetch_alpaca(display, interval, lookback, proxy_symbol=proxy)
    if alpaca is None or len(alpaca) < 32:
        return None
    yahoo = _fetch_yahoo(yahoo_symbol, interval)
    if yahoo is None or yahoo.empty:
        return None

    # Stitch in the real-time WebSocket bars (REST Basic lags ~15 min).
    # The stream collects 1m bars; resample them to the requested interval.
    stream_bars = 0
    stream_last: str | None = None
    try:
        from modules import alpaca_stream

        live_1m = alpaca_stream.get_bars(proxy)
    except Exception:  # noqa: BLE001 - stream is best-effort
        live_1m = None
    if live_1m is not None and not live_1m.empty:
        live = live_1m.copy()
        live.index = pd.to_datetime(live.index, utc=True)
        if interval != "1m":
            minutes = {"5m": 5, "15m": 15, "1h": 60}.get(interval)
            if minutes:
                live = (
                    live.resample(f"{minutes}min")
                    .agg(
                        {
                            "open": "first",
                            "high": "max",
                            "low": "min",
                            "close": "last",
                            "volume": "sum",
                        }
                    )
                    .dropna(subset=["open", "high", "low", "close"])
                )
        if not live.empty:
            stream_bars = len(live)
            stream_last = live.index[-1].isoformat()
            alpaca = alpaca.copy()
            alpaca.index = pd.to_datetime(alpaca.index, utc=True)
            alpaca.update(live[["open", "high", "low", "close", "volume"]])
            extra = live.loc[~live.index.isin(alpaca.index)]
            if not extra.empty:
                alpaca = pd.concat([alpaca, extra]).sort_index()
            alpaca = alpaca[~alpaca.index.duplicated(keep="last")]

    a = alpaca.copy()
    y = yahoo.copy()
    a.index = pd.to_datetime(a.index, utc=True)
    y.index = pd.to_datetime(y.index, utc=True)
    a = a[~a.index.duplicated(keep="last")].sort_index()
    y = y[~y.index.duplicated(keep="last")].sort_index()

    common = a.index.intersection(y.index)
    if len(common) >= 20:
        ratios = (y.loc[common, "close"] / a.loc[common, "close"]).tail(300)
        ratio = float(ratios.median())
    else:
        ratio = float(y["close"].iloc[-1] / a["close"].iloc[-1])
    if not pd.notna(ratio) or not (0.5 < ratio < 500):
        logger.warning("Alpaca index scale ratio out of range for %s: %s", display, ratio)
        return None

    scaled = a.copy()
    for col in ("open", "high", "low", "close"):
        scaled[col] = scaled[col] * ratio

    merged = y.copy()
    merged.update(scaled[["open", "high", "low", "close", "volume"]])
    fresher = scaled.loc[~scaled.index.isin(merged.index)]
    if not fresher.empty:
        merged = pd.concat([merged, fresher]).sort_index()
    merged = merged[~merged.index.duplicated(keep="last")]

    out = merged.rename(
        columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "volume": "Volume",
        }
    )[["Open", "High", "Low", "Close", "Volume"]]
    meta: dict[str, Any] = {
        "proxy_symbol": proxy,
        "scale_ratio": round(ratio, 6),
        "alpaca_last_bar": a.index[-1].isoformat(),
        "yahoo_last_bar": y.index[-1].isoformat(),
        "stream_bars": stream_bars,
        "stream_last_bar": stream_last,
        "live_stream": bool(stream_bars),
        "note": (
            f"Alpaca IEX real-time {display.upper().strip()}→{proxy}, "
            f"rescaled ×{ratio:.4f} to {yahoo_symbol} (Yahoo = history seed"
            f"{f'; WebSocket live: {stream_bars} bars' if stream_bars else '; WebSocket warming up'})"
        ),
    }
    return out, meta


def _fetch_yahoo(yahoo_symbol: str, interval: str) -> pd.DataFrame | None:
    period = _YF_PERIOD.get(interval, "60d")
    try:
        tk = yf.Ticker(yahoo_symbol)
        hist = tk.history(period=period, interval=interval, auto_adjust=True)
    except Exception as exc:
        logger.warning("Yahoo fetch failed for %s: %s", yahoo_symbol, exc)
        return None
    if hist is None or hist.empty:
        return None
    hist = hist.rename(
        columns={
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
        }
    )
    return _normalize_ohlcv(hist)


def fetch_history(
    display_symbol: str,
    yahoo_symbol: str,
    interval: str,
    lookback: int,
) -> tuple[pd.DataFrame, str]:
    """
    Return (ohlcv_df, source) where source is
    'htx' | 'capital_cfd' | 'alpaca' | 'yahoo'.

    Raises ValueError only when every provider (including Yahoo) fails.
    """
    display = display_symbol.upper().strip()
    interval = interval.strip().lower()

    # 1) Crypto → HTX spot (public, no key)
    if _resolve_htx_symbol(display) and interval in _HTX_PERIOD:
        df = _fetch_htx(display, interval, lookback)
        if df is not None and len(df) >= 32:
            return df, "htx"

    # 2) Capital.com CFD mid bars (same feed as SMC / Sweep / quotes)
    try:
        from modules import capital_data

        if (
            capital_data.capital_configured()
            and capital_data.capital_epic(display)
        ):
            pack = capital_data.fetch_capital_bars(display, interval)
            if pack is not None:
                raw, _meta = pack
                cap = _normalize_ohlcv(raw)
                if cap is not None and len(cap) >= 32:
                    if lookback and len(cap) > lookback:
                        cap = cap.tail(lookback)
                    return cap, "capital_cfd"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Capital history failed for %s: %s", display, exc)

    # 3) US equity → Alpaca
    if (
        alpaca_configured()
        and display not in _FOREX_ALIASES
        and not is_fx_pair(display)
        and not _resolve_htx_symbol(display)
        and interval in _ALPACA_TIMEFRAME
    ):
        df = _fetch_alpaca(display, interval, lookback)
        if df is not None and len(df) >= 32:
            return df, "alpaca"

    # 4) Yahoo fallback
    df = _fetch_yahoo(yahoo_symbol, interval)
    if df is not None and not df.empty:
        return df, "yahoo"

    raise ValueError(
        f"No OHLCV history for '{display}' ({yahoo_symbol}) from any provider."
    )
