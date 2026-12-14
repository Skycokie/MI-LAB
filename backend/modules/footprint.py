"""
Footprint imbalances (diagonal Ask@P vs Bid@P-1 tick).

Buying imbalance  → aggressive buyers dominate at the higher level.
Selling imbalance → aggressive sellers dominate at the lower level.
Stacked = ≥ OF_STACK_MIN consecutive diagonal flags of the same side.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from modules import disk_cache, orderflow

# 60s: the frontend live-sync polls every 30s without forcing a recompute.
_CACHE_TTL_SEC = 60
OF_STACK_MIN = 3


def calculate_footprint_imbalances(
    tick_data: pd.DataFrame,
    imbalance_ratio: float = 3.0,
    tick_size: float | None = None,
    min_volume: float = 1.0,
) -> pd.DataFrame:
    """
    Compute buying / selling imbalances from tick-level bid/ask flow.

    `tick_data` must contain columns ['price', 'volume', 'side'] with
    side in {'BID', 'ASK'}. Returns a DataFrame indexed by price with
    columns bid, ask, buying_imbalance, selling_imbalance.
    """
    if tick_data is None or tick_data.empty:
        return pd.DataFrame(
            columns=["bid", "ask", "buying_imbalance", "selling_imbalance"]
        )

    required = {"price", "volume", "side"}
    missing = required - set(tick_data.columns)
    if missing:
        raise ValueError(f"tick_data missing columns: {sorted(missing)}")

    working = tick_data.copy()
    working["side"] = working["side"].str.upper()
    bid_vol = (
        working[working["side"] == "BID"].groupby("price")["volume"].sum()
    )
    ask_vol = (
        working[working["side"] == "ASK"].groupby("price")["volume"].sum()
    )
    fp = pd.DataFrame({"bid": bid_vol, "ask": ask_vol}).fillna(0.0)

    if fp.empty:
        return fp.assign(buying_imbalance=False, selling_imbalance=False)

    prices = np.sort(fp.index.to_numpy(dtype=float))
    if tick_size is None:
        diffs = np.diff(prices)
        positive = diffs[diffs > 0]
        tick_size = float(np.min(positive)) if len(positive) else 0.01

    grid = np.round(
        np.arange(prices[0], prices[-1] + tick_size * 0.5, tick_size),
        decimals=10,
    )
    fp = fp.reindex(grid, fill_value=0.0).sort_index()

    bid = fp["bid"].to_numpy(dtype=float)
    ask = fp["ask"].to_numpy(dtype=float)
    buying = np.zeros(len(fp), dtype=bool)
    selling = np.zeros(len(fp), dtype=bool)

    bid_curr = bid[:-1]
    ask_next = ask[1:]

    buy_mask = (bid_curr >= min_volume) & (
        ask_next / np.maximum(bid_curr, 1e-12) >= imbalance_ratio
    )
    sell_mask = (ask_next >= min_volume) & (
        bid_curr / np.maximum(ask_next, 1e-12) >= imbalance_ratio
    )

    buying[1:] = buy_mask
    selling[:-1] = sell_mask

    fp["buying_imbalance"] = buying
    fp["selling_imbalance"] = selling
    return fp


def max_stack_run(flags: list[bool]) -> int:
    """Longest consecutive True run in price-sorted (low→high) order."""
    best = 0
    cur = 0
    for flag in flags:
        if flag:
            cur += 1
            if cur > best:
                best = cur
        else:
            cur = 0
    return best


def stacked_imbalance(
    levels: list[dict[str, Any]],
    *,
    min_stack: int = OF_STACK_MIN,
) -> tuple[str | None, int]:
    """
    Max consecutive diagonal imbalances on a candle.

    Levels may be highest-first (API order); we sort low→high for runs.
    Returns (side, count) where side is BUY / SELL / None.
    """
    if not levels:
        return None, 0
    ordered = sorted(levels, key=lambda r: float(r["price"]))
    buy_run = max_stack_run([bool(r.get("buying_imbalance")) for r in ordered])
    sell_run = max_stack_run([bool(r.get("selling_imbalance")) for r in ordered])
    if buy_run >= min_stack and buy_run >= sell_run:
        return "BUY", buy_run
    if sell_run >= min_stack and sell_run > buy_run:
        return "SELL", sell_run
    if sell_run >= min_stack:
        return "SELL", sell_run
    return None, max(buy_run, sell_run)


def mark_stacked_levels(
    levels: list[dict[str, Any]],
    side: str | None,
    count: int,
    *,
    min_stack: int = OF_STACK_MIN,
) -> list[dict[str, Any]]:
    """Flag levels that belong to the winning consecutive stack run."""
    if not levels or side not in {"BUY", "SELL"} or count < min_stack:
        return [
            {**lvl, "stacked": False}
            for lvl in levels
        ]
    key = "buying_imbalance" if side == "BUY" else "selling_imbalance"
    ordered = sorted(enumerate(levels), key=lambda pair: float(pair[1]["price"]))
    flags = [bool(lvl.get(key)) for _, lvl in ordered]
    # Find the first run of length == count (prefer the highest prices on ties).
    best_start = -1
    cur_start = -1
    cur = 0
    for i, flag in enumerate(flags):
        if flag:
            if cur == 0:
                cur_start = i
            cur += 1
            if cur == count:
                best_start = cur_start
        else:
            cur = 0
            cur_start = -1
    stacked_idx: set[int] = set()
    if best_start >= 0:
        for j in range(best_start, best_start + count):
            stacked_idx.add(ordered[j][0])
    out: list[dict[str, Any]] = []
    for i, lvl in enumerate(levels):
        row = dict(lvl)
        row["stacked"] = i in stacked_idx
        out.append(row)
    return out


def _levels_to_tick_df(levels: list[dict[str, Any]]) -> pd.DataFrame:
    """Convert [{price, bid, ask}, ...] into the tick_data shape."""
    rows: list[dict[str, Any]] = []
    for lvl in levels:
        price = float(lvl["price"])
        bid = float(lvl.get("bid", 0) or 0)
        ask = float(lvl.get("ask", 0) or 0)
        if bid > 0:
            rows.append({"price": price, "volume": bid, "side": "BID"})
        if ask > 0:
            rows.append({"price": price, "volume": ask, "side": "ASK"})
    if not rows:
        return pd.DataFrame(columns=["price", "volume", "side"])
    return pd.DataFrame(rows)


def _footprint_rows(
    levels: list[dict[str, Any]],
    imbalance_ratio: float,
    tick_size: float,
) -> list[dict[str, Any]]:
    tick_df = _levels_to_tick_df(levels)
    fp = calculate_footprint_imbalances(
        tick_df,
        imbalance_ratio=imbalance_ratio,
        tick_size=tick_size,
        min_volume=1.0,
    )
    if not fp.empty:
        fp = fp[(fp["bid"] > 0) | (fp["ask"] > 0)]

    out: list[dict[str, Any]] = []
    for price, row in fp.iterrows():
        out.append(
            {
                "price": round(float(price), 10),
                "bid": round(float(row["bid"]), 2),
                "ask": round(float(row["ask"]), 2),
                "buying_imbalance": bool(row["buying_imbalance"]),
                "selling_imbalance": bool(row["selling_imbalance"]),
            }
        )
    out.sort(key=lambda r: r["price"], reverse=True)
    return out


def build_footprint(
    symbol: str,
    interval: str = "15m",
    candles: int = 12,
    imbalance_ratio: float = 3.0,
    tick_size: float | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """
    Build footprint candles with diagonal imbalances, stacked runs, and CVD.
    """
    n = max(1, min(int(candles), 48))
    cache_key = (
        f"footprint:v2:{symbol.upper()}:{interval}:{n}:{imbalance_ratio}:{tick_size}"
    )
    if not force:
        cached = disk_cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

    of = orderflow.build_orderflow(
        symbol, interval=interval, tick_size=tick_size
    )
    all_candles = of["candles"]
    selected = all_candles[-n:]
    used_tick = float(of["tick_size"])

    # Session CVD = sum of deltas on the full orderflow series (all 1m buckets
    # already aggregated to `interval`); delta of last selected candle separate.
    cvd = 0.0
    for candle in all_candles:
        cvd += float(candle.get("delta") or 0)
    last_delta = float(selected[-1]["delta"]) if selected else 0.0

    footprint_candles: list[dict[str, Any]] = []
    for candle in selected:
        levels = _footprint_rows(
            candle["levels"],
            imbalance_ratio=imbalance_ratio,
            tick_size=used_tick,
        )
        side, stack_count = stacked_imbalance(levels)
        levels = mark_stacked_levels(levels, side, stack_count)
        poc = None
        if levels:
            poc = max(levels, key=lambda r: r["bid"] + r["ask"])["price"]

        buy_count = sum(1 for r in levels if r["buying_imbalance"])
        sell_count = sum(1 for r in levels if r["selling_imbalance"])

        footprint_candles.append(
            {
                "time": int(candle["time"]),
                "open": round(float(candle["open"]), 6),
                "high": round(float(candle["high"]), 6),
                "low": round(float(candle["low"]), 6),
                "close": round(float(candle["close"]), 6),
                "volume": round(float(candle["volume"]), 2),
                "delta": round(float(candle["delta"]), 2),
                "poc": poc,
                "buying_imbalances": buy_count,
                "selling_imbalances": sell_count,
                "stacked_side": side,
                "stacked_count": int(stack_count) if side else 0,
                "levels": levels,
            }
        )

    last = footprint_candles[-1] if footprint_candles else None
    payload: dict[str, Any] = {
        "symbol": of["symbol"],
        "yahoo_symbol": of["yahoo_symbol"],
        "feed_symbol": of.get("feed_symbol") or of["yahoo_symbol"],
        "proxy_note": of["proxy_note"],
        "interval": interval,
        "tick_size": used_tick,
        "imbalance_ratio": imbalance_ratio,
        "estimated": bool(of.get("estimated", True)),
        "data_source": of.get("data_source") or "yahoo",
        "cvd": round(cvd, 2),
        "cvd_delta": round(last_delta, 2),
        "stacked_side": last.get("stacked_side") if last else None,
        "stacked_count": int(last.get("stacked_count") or 0) if last else 0,
        "candles": footprint_candles,
    }
    disk_cache.set(cache_key, payload, _CACHE_TTL_SEC)
    return payload
