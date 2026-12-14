"""
Order-flow from 1-minute bars.

Capital CFD: uses BidClose/AskClose to split lastTradedVolume (live quote
side, not aggressor tape). Yahoo: approximates ask_share from OHLC range.

Each 1m bar's volume is spread across the price levels between its
low and high. Bars are then aggregated into 5m / 15m candles so that
diagonal footprint imbalances stay meaningful.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from modules.volume_profile import (
    ensure_positive_volume,
    fetch_intraday,
    fx_pair,
    fx_pip,
)

INTERVAL_MINUTES: dict[str, int] = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
}


def exchange_local_unix(ts: pd.Timestamp) -> int:
    """Shift exchange-local wall-clock into a UTC unix stamp for charting."""
    offset = ts.utcoffset().total_seconds() if ts.utcoffset() else 0
    return int(ts.timestamp() + offset)


def nice_tick_size(price_range: float, target_levels: int = 60) -> float:
    """Pick a round tick size so a candle spans ~target_levels bins."""
    if price_range <= 0 or not np.isfinite(price_range):
        return 0.01
    raw = price_range / max(target_levels, 10)
    magnitude = 10 ** np.floor(np.log10(raw))
    residual = raw / magnitude
    if residual <= 1:
        nice = 1.0
    elif residual <= 2:
        nice = 2.0
    elif residual <= 5:
        nice = 5.0
    else:
        nice = 10.0
    return float(nice * magnitude)


def ask_share_ohlc(open_: float, high: float, low: float, close: float) -> float:
    """Yahoo-style share: where close sits in the bar range."""
    span = high - low
    if span <= 0 or not np.isfinite(span):
        return 0.5
    share = (close - low) / span
    return float(np.clip(share, 0.0, 1.0))


def ask_share_bid_ask(
    close: float,
    bid_close: float,
    ask_close: float,
    *,
    open_: float = 0.0,
    high: float = 0.0,
    low: float = 0.0,
) -> float:
    """
    Capital CFD volume share toward the ask.

    Preferred: (Close − BidClose) / spread when Close is a real last
    inside the quote. Capital history stores Close as mid, so that
    formula collapses to ~0.5 and kills delta/CVD — in that case use
    the mid OHLC range share (same as Yahoo estimate, but volume still
    comes from Capital lastTradedVolume).
    """
    spread = ask_close - bid_close
    if (
        np.isfinite(spread)
        and spread > 0
        and np.isfinite(close)
        and np.isfinite(bid_close)
        and np.isfinite(ask_close)
    ):
        mid = 0.5 * (bid_close + ask_close)
        # Mid-priced close (Capital default) → OHLC fallback.
        if abs(close - mid) <= spread * 0.05:
            return ask_share_ohlc(open_, high, low, close)
        return float(np.clip((close - bid_close) / spread, 0.0, 1.0))
    return ask_share_ohlc(open_, high, low, close)


# Back-compat alias used by older tests / callers.
_ask_share = ask_share_ohlc


def fetch_1m_bars(symbol: str, period: str = "7d") -> tuple[pd.DataFrame, str, str | None]:
    """Download Yahoo 1-minute bars; drop zero-volume rows."""
    df, yahoo_symbol, proxy_note = fetch_intraday(symbol, "1m", period)
    if "Volume" not in df.columns:
        raise ValueError(f"No Volume column for '{yahoo_symbol}'.")

    working, synthetic_vol = ensure_positive_volume(df)
    if synthetic_vol:
        note = f"Synthetic range-volume (Yahoo Volume=0 for {yahoo_symbol})"
        proxy_note = f"{proxy_note}; {note}" if proxy_note else note
    working = working.rename(
        columns={
            "Open": "open",
            "High": "high",
            "Low": "low",
            "Close": "close",
            "Volume": "volume",
        }
    )
    return working[["open", "high", "low", "close", "volume"]], yahoo_symbol, proxy_note


def fetch_capital_1m_bars(
    symbol: str,
) -> tuple[pd.DataFrame, str, str | None] | None:
    """
    Capital CFD 1m mid + BidClose/AskClose. Returns None so callers fall
    back to Yahoo when the epic is missing or the feed fails.
    """
    from modules import capital_data

    if not capital_data.capital_configured():
        return None
    if not capital_data.capital_epic(symbol):
        return None
    pack = capital_data.fetch_capital_bars(symbol, "1m")
    if pack is None:
        return None
    df, meta = pack
    if "Volume" not in df.columns or len(df) < 32:
        return None
    working, synthetic_vol = ensure_positive_volume(df)
    cols = {
        "Open": "open",
        "High": "high",
        "Low": "low",
        "Close": "close",
        "Volume": "volume",
    }
    out = working.rename(columns=cols)
    keep = ["open", "high", "low", "close", "volume"]
    for src, dst in (
        ("BidClose", "bid_close"),
        ("AskClose", "ask_close"),
    ):
        if src in working.columns:
            out[dst] = working[src].astype(float)
            keep.append(dst)
    note = str(meta.get("note") or "Capital.com CFD bid/ask")
    if synthetic_vol:
        note = f"{note}; synthetic range-volume"
    epic = str(meta.get("epic") or capital_data.capital_epic(symbol) or symbol)
    return out[keep], epic, note


def estimate_level_volumes(
    bars: pd.DataFrame, tick_size: float
) -> list[dict[str, Any]]:
    """
    Expand each 1m bar into per-level bid/ask volume contributions.

    Uses BidClose/AskClose when present (Capital); else OHLC range share.
    """
    if tick_size <= 0:
        raise ValueError("tick_size must be positive.")

    has_ba = "bid_close" in bars.columns and "ask_close" in bars.columns
    rows: list[dict[str, Any]] = []
    for ts, bar in bars.iterrows():
        o = float(bar["open"])
        h = float(bar["high"])
        l = float(bar["low"])
        c = float(bar["close"])
        vol = float(bar["volume"])
        if vol <= 0 or not np.isfinite(vol):
            continue

        if has_ba:
            share = ask_share_bid_ask(
                c,
                float(bar["bid_close"]),
                float(bar["ask_close"]),
                open_=o,
                high=h,
                low=l,
            )
        else:
            share = ask_share_ohlc(o, h, l, c)
        ask_vol = vol * share
        bid_vol = vol * (1.0 - share)

        low_tick = np.floor(l / tick_size) * tick_size
        high_tick = np.ceil(h / tick_size) * tick_size
        if high_tick < low_tick:
            high_tick = low_tick
        levels = np.round(
            np.arange(low_tick, high_tick + tick_size * 0.5, tick_size),
            decimals=10,
        )
        if len(levels) == 0:
            levels = np.array([round(c / tick_size) * tick_size])

        n = len(levels)
        bid_each = bid_vol / n
        ask_each = ask_vol / n
        local_time = exchange_local_unix(ts)

        for price in levels:
            rows.append(
                {
                    "time": local_time,
                    "ts": ts,
                    "price": float(price),
                    "bid": bid_each,
                    "ask": ask_each,
                    "open": o,
                    "high": h,
                    "low": l,
                    "close": c,
                    "volume": vol,
                }
            )
    return rows


def aggregate_candles(
    level_rows: list[dict[str, Any]],
    interval: str = "5m",
) -> pd.DataFrame:
    """
    Bucket 1m contributions into interval candles with OHLC, volume,
    delta and per-level bid/ask stored as nested dicts.
    """
    if interval not in INTERVAL_MINUTES:
        raise ValueError(f"Unsupported interval '{interval}'. Use 1m, 5m or 15m.")
    if not level_rows:
        raise ValueError("No order-flow rows to aggregate.")

    minutes = INTERVAL_MINUTES[interval]
    df = pd.DataFrame(level_rows)
    df["bucket"] = (df["time"] // (minutes * 60)) * (minutes * 60)

    candles: list[dict[str, Any]] = []
    for bucket, group in df.groupby("bucket", sort=True):
        bar_keys = group.drop_duplicates(subset=["ts"]).sort_values("ts")
        o = float(bar_keys["open"].iloc[0])
        h = float(bar_keys["high"].max())
        l = float(bar_keys["low"].min())
        c = float(bar_keys["close"].iloc[-1])
        vol = float(bar_keys["volume"].sum())

        by_price = (
            group.groupby("price", sort=True)[["bid", "ask"]].sum().reset_index()
        )
        levels = [
            {
                "price": round(float(r.price), 10),
                "bid": float(r.bid),
                "ask": float(r.ask),
            }
            for r in by_price.itertuples(index=False)
        ]
        total_ask = float(by_price["ask"].sum())
        total_bid = float(by_price["bid"].sum())
        candles.append(
            {
                "time": int(bucket),
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": vol,
                "delta": total_ask - total_bid,
                "ask_volume": total_ask,
                "bid_volume": total_bid,
                "levels": levels,
            }
        )

    return pd.DataFrame(candles)


def build_orderflow(
    symbol: str,
    interval: str = "5m",
    tick_size: float | None = None,
    period: str = "7d",
) -> dict[str, Any]:
    """
    Full pipeline: 1m download → estimate levels → aggregate candles.

    Capital CFD first (bid/ask quote split); Yahoo OHLC estimate otherwise.
    """
    display = symbol.upper().strip()
    capital_pack = fetch_capital_1m_bars(display)
    if capital_pack is not None:
        bars, feed_symbol, proxy_note = capital_pack
        estimated = False
        data_source = "capital_cfd"
        yahoo_symbol = feed_symbol
    else:
        bars, yahoo_symbol, proxy_note = fetch_1m_bars(display, period=period)
        estimated = True
        data_source = "yahoo"
        feed_symbol = yahoo_symbol

    if tick_size is None:
        pair = fx_pair(display)
        if pair:
            tick_size = fx_pip(pair)
        else:
            span = float(bars["high"].max() - bars["low"].min())
            tick_size = nice_tick_size(span, target_levels=80)

    level_rows = estimate_level_volumes(bars, tick_size=tick_size)
    candles_df = aggregate_candles(level_rows, interval=interval)

    return {
        "symbol": display,
        "yahoo_symbol": yahoo_symbol,
        "feed_symbol": feed_symbol,
        "proxy_note": proxy_note,
        "interval": interval,
        "tick_size": tick_size,
        "estimated": estimated,
        "data_source": data_source,
        "candles": candles_df.to_dict(orient="records"),
    }
