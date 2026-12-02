"""
Initial-Balance range rotation for index CFDs (GER40 / US100).

Causal rules (no future bars):
  1. IB = high/low of the first `ib_minutes` of the cash session.
  2. Trade only if IB width ≥ min_width_atr × ATR at IB end.
  3. After IB: second touch of an edge (≤0.5 ATR beyond), close back
     inside with a rejection wick → enter at that bar's ask/bid.
  4. Stop beyond wick (+0.3 ATR, min 0.75 ATR). Target = mid IB or
     opposite edge. Flatten at session end.
  5. Close >0.5 ATR beyond an edge invalidates that edge for the day.
  6. Optional US-open sweep (Berlin 15:30–16:30): pierce ≥0.3 ATR
     beyond IB then reclaim within 3 bars.

Costs: long enters AskClose / exits Bid*; short enters BidClose / exits Ask*.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from modules.inducement_harvest import honest_stop
from modules.sweep_reclaim import _compute_atr

DEFAULTS: dict[str, float] = {
    "ib_minutes": 100.0,
    "min_width_atr": 3.0,
    "max_pierce_atr": 0.5,
    "breakout_atr": 0.5,
    "reject_wick_frac": 0.45,
    "us_sweep_atr": 0.3,
    "us_reclaim_bars": 3.0,
    "max_trades_day": 3.0,
    "stop_beyond_wick_atr": 0.30,
    "min_stop_atr": 0.75,
}

# Session calendars in local exchange time.
SESSIONS: dict[str, dict[str, Any]] = {
    "GER40": {
        "tz": "Europe/Berlin",
        "open": (9, 0),
        "close": (17, 30),
        "us_window": ((15, 30), (16, 30)),
        "has_us_sweep": True,
    },
    "US100": {
        "tz": "America/New_York",
        "open": (9, 30),
        "close": (16, 0),
        "us_window": None,
        "has_us_sweep": False,
    },
}


def _norm(df: pd.DataFrame, tz: str) -> pd.DataFrame:
    rename = {c: c if c[0].isupper() else c.capitalize() for c in df.columns}
    # Keep Bid*/Ask* as-is; force OHLCV capitalized.
    out = df.copy()
    for a, b in (("open", "Open"), ("high", "High"), ("low", "Low"),
                 ("close", "Close"), ("volume", "Volume")):
        if a in out.columns and b not in out.columns:
            out = out.rename(columns={a: b})
    need = {"Open", "High", "Low", "Close"}
    if missing := need - set(out.columns):
        raise ValueError(f"missing {sorted(missing)}")
    if out.index.tz is None:
        out.index = out.index.tz_localize("UTC")
    out.index = out.index.tz_convert(tz)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    # Ensure bid/ask (fallback: mid ± 0)
    for side, mid in (
        ("BidOpen", "Open"), ("AskOpen", "Open"),
        ("BidHigh", "High"), ("AskHigh", "High"),
        ("BidLow", "Low"), ("AskLow", "Low"),
        ("BidClose", "Close"), ("AskClose", "Close"),
    ):
        if side not in out.columns:
            out[side] = out[mid]
    return out


def _mins(ts: pd.Timestamp) -> int:
    return ts.hour * 60 + ts.minute


def cash_session_mask(index: pd.DatetimeIndex, cfg: dict[str, Any]) -> np.ndarray:
    o = cfg["open"][0] * 60 + cfg["open"][1]
    c = cfg["close"][0] * 60 + cfg["close"][1]
    m = index.hour * 60 + index.minute
    return (m >= o) & (m < c) & (index.weekday < 5)


def initial_balance(
    day: pd.DataFrame, ib_minutes: int, session_open: tuple[int, int]
) -> dict[str, Any] | None:
    """IB from first `ib_minutes` after session open. Causal on `day`."""
    if day.empty:
        return None
    open_m = session_open[0] * 60 + session_open[1]
    end_m = open_m + int(ib_minutes)
    mins = day.index.hour * 60 + day.index.minute
    ib = day.loc[(mins >= open_m) & (mins < end_m)]
    if len(ib) < max(4, ib_minutes // 10):
        return None
    return {
        "high": float(ib["High"].max()),
        "low": float(ib["Low"].min()),
        "mid": float((ib["High"].max() + ib["Low"].min()) / 2.0),
        "end_idx": int(day.index.get_loc(ib.index[-1])),
        "n_bars": len(ib),
        "width": float(ib["High"].max() - ib["Low"].min()),
    }


def _rejection(side: str, o: float, h: float, lo: float, c: float, wick_frac: float) -> bool:
    rng = h - lo
    if rng <= 0:
        return False
    if side == "SHORT":  # reject at top
        upper = h - max(o, c)
        return upper / rng >= wick_frac and c <= (h + lo) / 2
    lower = min(o, c) - lo
    return lower / rng >= wick_frac and c >= (h + lo) / 2


def simulate_day(
    day: pd.DataFrame,
    atr_series: np.ndarray,
    *,
    symbol: str = "GER40",
    params: dict[str, float] | None = None,
    require_reject: bool = True,
    require_width: bool = True,
    include_us_sweep: bool = True,
    target_mode: str = "opposite",  # opposite | mid
) -> list[dict[str, Any]]:
    """
    Simulate one cash session. `day` must be local-tz bars for one date.
    `atr_series` aligned to `day` (value at i known from bars ≤ i).
    """
    p = {**DEFAULTS, **(params or {})}
    cfg = SESSIONS[symbol]
    if day.empty:
        return []
    ib = initial_balance(day, int(p["ib_minutes"]), cfg["open"])
    if ib is None:
        return []
    atr_at_ib = float(atr_series[ib["end_idx"]])
    if not np.isfinite(atr_at_ib) or atr_at_ib <= 0:
        return []
    width_atr = ib["width"] / atr_at_ib
    if require_width and width_atr < p["min_width_atr"]:
        return []

    highs = day["High"].to_numpy()
    lows = day["Low"].to_numpy()
    opens = day["Open"].to_numpy()
    closes = day["Close"].to_numpy()
    bid_c = day["BidClose"].to_numpy()
    ask_c = day["AskClose"].to_numpy()
    bid_h = day["BidHigh"].to_numpy()
    ask_h = day["AskHigh"].to_numpy()
    bid_l = day["BidLow"].to_numpy()
    ask_l = day["AskLow"].to_numpy()
    index = day.index
    n = len(day)

    top_tests = 0
    bot_tests = 0
    top_alive = True
    bot_alive = True
    trades: list[dict[str, Any]] = []
    pos: dict[str, Any] | None = None
    us_done = False

    def flatten(j: int, reason: str, fill_price: float) -> None:
        nonlocal pos
        assert pos is not None
        side = pos["side"]
        entry = pos["entry"]
        stop = pos["stop"]
        risk = abs(entry - stop)
        if risk <= 1e-12:
            r = -1.0
        else:
            r = ((fill_price - entry) / risk) if side == "LONG" else ((entry - fill_price) / risk)
        if reason == "STOP":
            r = -1.0
        trades.append({
            **{k: pos[k] for k in ("side", "setup", "entry_idx", "entry", "stop", "target", "atr")},
            "exit_idx": j,
            "exit": float(fill_price),
            "reason": reason,
            "r": round(float(r), 4),
            "time": index[pos["entry_idx"]].isoformat(),
            "exit_time": index[j].isoformat(),
            "ib_width_atr": round(width_atr, 3),
            "session": str(index[0].date()),
            "symbol": symbol,
        })
        pos = None

    i = ib["end_idx"] + 1
    while i < n:
        a = float(atr_series[i]) if np.isfinite(atr_series[i]) else atr_at_ib
        # Manage open position first (intrabar: stop before target, conservative).
        if pos is not None:
            side = pos["side"]
            if side == "LONG":
                hit_stop = bid_l[i] <= pos["stop"]
                hit_tgt = bid_h[i] >= pos["target"]
                if hit_stop:
                    flatten(i, "STOP", pos["stop"])
                elif hit_tgt:
                    flatten(i, "TARGET", pos["target"])
            else:
                hit_stop = ask_h[i] >= pos["stop"]
                hit_tgt = ask_l[i] <= pos["target"]
                if hit_stop:
                    flatten(i, "STOP", pos["stop"])
                elif hit_tgt:
                    flatten(i, "TARGET", pos["target"])
            if pos is None:
                i += 1
                continue

        # Breakout invalidation (close beyond edge).
        if closes[i] > ib["high"] + p["breakout_atr"] * a:
            top_alive = False
        if closes[i] < ib["low"] - p["breakout_atr"] * a:
            bot_alive = False

        # Session end flatten on last bar.
        if i == n - 1 and pos is not None:
            fill = bid_c[i] if pos["side"] == "LONG" else ask_c[i]
            flatten(i, "EOD", float(fill))
            break

        if pos is not None or len(trades) >= int(p["max_trades_day"]):
            i += 1
            continue

        # --- US open sweep ---
        m = _mins(index[i])
        us_w = cfg.get("us_window")
        if (
            include_us_sweep and cfg["has_us_sweep"] and us_w and not us_done
            and us_w[0][0] * 60 + us_w[0][1] <= m < us_w[1][0] * 60 + us_w[1][1]
        ):
            # Look for pierce of low then reclaim
            pierce_low = lows[i] <= ib["low"] - p["us_sweep_atr"] * a
            pierce_hi = highs[i] >= ib["high"] + p["us_sweep_atr"] * a
            # US sweep ignores edge invalidation — the pierce IS the setup.
            if pierce_low:
                rj = None
                for k in range(i, min(n, i + 1 + int(p["us_reclaim_bars"]))):
                    if closes[k] >= ib["low"]:
                        rj = k
                        break
                if rj is not None:
                    entry = float(ask_c[rj])
                    stop = honest_stop(
                        side="LONG", entry=entry,
                        harvest_high=entry + a,
                        harvest_low=float(np.min(lows[i:rj + 1])),
                        atr=a, params=p,
                    )
                    tgt = ib["mid"] if target_mode == "mid" else ib["high"]
                    if tgt > entry:
                        pos = {
                            "side": "LONG", "setup": "US_SWEEP_LOW",
                            "entry_idx": rj, "entry": entry, "stop": stop,
                            "target": float(tgt), "atr": a,
                        }
                        us_done = True
                        i = rj + 1
                        continue
            if pierce_hi and pos is None:
                rj = None
                for k in range(i, min(n, i + 1 + int(p["us_reclaim_bars"]))):
                    if closes[k] <= ib["high"]:
                        rj = k
                        break
                if rj is not None:
                    entry = float(bid_c[rj])
                    stop = honest_stop(
                        side="SHORT", entry=entry,
                        harvest_high=float(np.max(highs[i:rj + 1])),
                        harvest_low=entry - a,
                        atr=a, params=p,
                    )
                    tgt = ib["mid"] if target_mode == "mid" else ib["low"]
                    if tgt < entry:
                        pos = {
                            "side": "SHORT", "setup": "US_SWEEP_HIGH",
                            "entry_idx": rj, "entry": entry, "stop": stop,
                            "target": float(tgt), "atr": a,
                        }
                        us_done = True
                        i = rj + 1
                        continue

        # --- Edge tests (post-IB) ---
        # Top touch
        if top_alive and highs[i] >= ib["high"] - 1e-9:
            pierce = highs[i] - ib["high"]
            if pierce <= p["max_pierce_atr"] * a:
                top_tests += 1
                reject = _rejection("SHORT", opens[i], highs[i], lows[i], closes[i],
                                    p["reject_wick_frac"])
                if top_tests >= 2 and (reject or not require_reject) and closes[i] <= ib["high"]:
                    entry = float(bid_c[i])
                    stop = honest_stop(
                        side="SHORT", entry=entry,
                        harvest_high=float(highs[i]), harvest_low=entry - a,
                        atr=a, params=p,
                    )
                    tgt = ib["mid"] if target_mode == "mid" else ib["low"]
                    if tgt < entry:
                        pos = {
                            "side": "SHORT", "setup": "EDGE_TOP",
                            "entry_idx": i, "entry": entry, "stop": stop,
                            "target": float(tgt), "atr": a,
                        }
                        i += 1
                        continue
            elif pierce > p["max_pierce_atr"] * a and closes[i] > ib["high"]:
                # deep pierce without reclaim → count as breakout pressure
                pass

        # Bottom touch
        if bot_alive and lows[i] <= ib["low"] + 1e-9:
            pierce = ib["low"] - lows[i]
            if pierce <= p["max_pierce_atr"] * a:
                bot_tests += 1
                reject = _rejection("LONG", opens[i], highs[i], lows[i], closes[i],
                                    p["reject_wick_frac"])
                if bot_tests >= 2 and (reject or not require_reject) and closes[i] >= ib["low"]:
                    entry = float(ask_c[i])
                    stop = honest_stop(
                        side="LONG", entry=entry,
                        harvest_high=entry + a, harvest_low=float(lows[i]),
                        atr=a, params=p,
                    )
                    tgt = ib["mid"] if target_mode == "mid" else ib["high"]
                    if tgt > entry:
                        pos = {
                            "side": "LONG", "setup": "EDGE_BOT",
                            "entry_idx": i, "entry": entry, "stop": stop,
                            "target": float(tgt), "atr": a,
                        }
                        i += 1
                        continue
        i += 1

    if pos is not None:
        fill = float(bid_c[-1] if pos["side"] == "LONG" else ask_c[-1])
        flatten(n - 1, "EOD", fill)
    return trades


def analyze(
    df: pd.DataFrame,
    *,
    symbol: str = "GER40",
    params: dict[str, float] | None = None,
    require_reject: bool = True,
    require_width: bool = True,
    include_us_sweep: bool = True,
    target_mode: str = "opposite",
) -> list[dict[str, Any]]:
    """Run day-by-day over a multi-session frame."""
    cfg = SESSIONS[symbol]
    data = _norm(df, cfg["tz"])
    mask = cash_session_mask(data.index, cfg)
    data = data.loc[mask]
    if len(data) < 50:
        return []
    atr = _compute_atr(
        data["High"].to_numpy(), data["Low"].to_numpy(), data["Close"].to_numpy(), 14
    )
    data = data.copy()
    data["_atr"] = atr
    data["_day"] = data.index.tz_localize(None).normalize()
    trades: list[dict[str, Any]] = []
    for day, chunk in data.groupby("_day"):
        chunk = chunk.drop(columns=["_day"])
        day_trades = simulate_day(
            chunk, chunk["_atr"].to_numpy(),
            symbol=symbol, params=params,
            require_reject=require_reject,
            require_width=require_width,
            include_us_sweep=include_us_sweep,
            target_mode=target_mode,
        )
        trades.extend(day_trades)
    return trades
