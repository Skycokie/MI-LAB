"""
Sweep & Reclaim engine.

Trades what the market is doing now: protected-level liquidity sweeps.
Entry only after sweep + reclaim + displacement. Stop is anchored to the
sweep wick. Historical Capital bars label each sweep WIN / FAIL / TIMEOUT
without lookahead for category stats that grade the live signal.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from modules import capital_data, disk_cache, market_data, smc
from modules.volume_profile import fetch_intraday, is_fx_pair, resolve_symbol

_CACHE_TTL_SEC = 30
_MAX_LOOKAHEAD = 24
_DISPLACEMENT_BARS = 3
_STOP_ATR_PAD = 0.25
_MIN_SAMPLE = 10

_INTERVAL_PERIOD: dict[str, str] = {
    "1m": "5d",
    "5m": "10d",
    "15m": "20d",
    "1h": "60d",
}


def _compute_atr(
    highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 14
) -> np.ndarray:
    return smc._compute_atr(highs, lows, closes, period=period)


def _chart_ts(ts_ro: pd.Timestamp) -> int:
    return smc._chart_ts(ts_ro)


def _ro_index(df: pd.DataFrame) -> pd.DatetimeIndex:
    return smc._to_ro_index(df)


def _depth_bucket(depth_atr: float) -> str:
    return "deep" if depth_atr >= 0.5 else "shallow"


def _grade(win_rate: float | None, n: int, avg_r: float | None) -> str:
    if n < _MIN_SAMPLE or win_rate is None:
        return "C"
    if win_rate >= 0.55 and (avg_r or 0) >= 0.5:
        return "A"
    if win_rate >= 0.45:
        return "B"
    return "C"


def _category_key(
    depth: str,
    with_disp: bool,
    aligned: bool | None,
    in_kz: bool | None,
) -> str:
    parts = [
        depth,
        "disp" if with_disp else "no_disp",
        "aligned" if aligned else ("against" if aligned is False else "htf_na"),
        "kz" if in_kz else ("out_kz" if in_kz is False else "kz_na"),
    ]
    return "|".join(parts)


def detect_structure_and_sweeps(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    swing_len: int = 3,
    vis_start: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str | None]:
    """
    Same sweep / BOS / CHoCH rules as smc.py (wick beyond swing, close back).
    Returns (sweeps, structure_events, final_trend). Indices are bar indexes.
    """
    n = len(closes)
    L = max(2, int(swing_len))
    swing_highs: list[dict[str, Any]] = []
    swing_lows: list[dict[str, Any]] = []

    for k in range(L, n - L):
        win_h = highs[k - L : k + L + 1]
        if highs[k] >= np.max(win_h) and np.sum(win_h == highs[k]) == 1:
            swing_highs.append(
                {"idx": k, "price": float(highs[k]), "broken": False, "swept": False}
            )
        win_l = lows[k - L : k + L + 1]
        if lows[k] <= np.min(win_l) and np.sum(win_l == lows[k]) == 1:
            swing_lows.append(
                {"idx": k, "price": float(lows[k]), "broken": False, "swept": False}
            )

    sweeps: list[dict[str, Any]] = []
    structure_events: list[dict[str, Any]] = []
    sh_ptr = 0
    sl_ptr = 0
    active_sh: dict[str, Any] | None = None
    active_sl: dict[str, Any] | None = None
    trend: str | None = None

    for b in range(L * 2, n):
        while sh_ptr < len(swing_highs) and swing_highs[sh_ptr]["idx"] + L <= b:
            active_sh = swing_highs[sh_ptr]
            sh_ptr += 1
        while sl_ptr < len(swing_lows) and swing_lows[sl_ptr]["idx"] + L <= b:
            active_sl = swing_lows[sl_ptr]
            sl_ptr += 1

        if active_sh and not active_sh["broken"]:
            lvl = float(active_sh["price"])
            if closes[b] > lvl:
                ev_type = "CHOCH_BULL" if trend == "BEARISH" else "BOS_BULL"
                trend = "BULLISH"
                active_sh["broken"] = True
                if b >= vis_start:
                    structure_events.append(
                        {
                            "idx": b,
                            "type": ev_type,
                            "direction": "BULLISH",
                            "price": lvl,
                        }
                    )
            elif highs[b] > lvl and closes[b] < lvl and not active_sh["swept"]:
                active_sh["swept"] = True
                if b >= vis_start:
                    atr_b = float(atr[b]) if atr[b] > 0 else 1e-9
                    wick = float(highs[b])
                    sweeps.append(
                        {
                            "idx": b,
                            "type": "BEARISH_SWEEP",
                            "label": "BSL Sweep",
                            "side": "SHORT",  # trade direction after reclaim
                            "level": lvl,
                            "wick": wick,
                            "depth_atr": (wick - lvl) / atr_b,
                            "atr": atr_b,
                        }
                    )

        if active_sl and not active_sl["broken"]:
            lvl = float(active_sl["price"])
            if closes[b] < lvl:
                ev_type = "CHOCH_BEAR" if trend == "BULLISH" else "BOS_BEAR"
                trend = "BEARISH"
                active_sl["broken"] = True
                if b >= vis_start:
                    structure_events.append(
                        {
                            "idx": b,
                            "type": ev_type,
                            "direction": "BEARISH",
                            "price": lvl,
                        }
                    )
            elif lows[b] < lvl and closes[b] > lvl and not active_sl["swept"]:
                active_sl["swept"] = True
                if b >= vis_start:
                    atr_b = float(atr[b]) if atr[b] > 0 else 1e-9
                    wick = float(lows[b])
                    sweeps.append(
                        {
                            "idx": b,
                            "type": "BULLISH_SWEEP",
                            "label": "SSL Sweep",
                            "side": "LONG",
                            "level": lvl,
                            "wick": wick,
                            "depth_atr": (lvl - wick) / atr_b,
                            "atr": atr_b,
                        }
                    )

    return sweeps, structure_events, trend


def detect_fvg_impulses(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    min_atr_mult: float = 0.15,
) -> list[dict[str, Any]]:
    """3-candle FVG impulses used as displacement confirmation."""
    n = len(closes)
    out: list[dict[str, Any]] = []
    for i in range(2, n):
        # Bullish FVG: candle0 high < candle2 low
        if lows[i] > highs[i - 2]:
            size = float(lows[i] - highs[i - 2])
            if size >= min_atr_mult * float(atr[i]):
                out.append({"idx": i, "direction": "BULLISH", "size": size})
        # Bearish FVG: candle0 low > candle2 high
        if highs[i] < lows[i - 2]:
            size = float(lows[i - 2] - highs[i])
            if size >= min_atr_mult * float(atr[i]):
                out.append({"idx": i, "direction": "BEARISH", "size": size})
    return out


def opposite_liquidity_at(
    sweep: dict[str, Any],
    swing_highs: list[dict[str, Any]],
    swing_lows: list[dict[str, Any]],
    highs: np.ndarray,
    lows: np.ndarray,
) -> float | None:
    """
    Nearest opposite liquidity pool that existed at sweep time (no lookahead).
    LONG after SSL sweep → nearest unbroken swing high above level.
    SHORT after BSL sweep → nearest unbroken swing low below level.
    """
    b = int(sweep["idx"])
    level = float(sweep["level"])
    if sweep["side"] == "LONG":
        cands = [
            float(s["price"])
            for s in swing_highs
            if s["idx"] < b and float(s["price"]) > level
            and float(np.max(highs[s["idx"] + 1 : b + 1])) <= float(s["price"]) + 1e-12
        ]
        return min(cands) if cands else None
    cands = [
        float(s["price"])
        for s in swing_lows
        if s["idx"] < b and float(s["price"]) < level
        and float(np.min(lows[s["idx"] + 1 : b + 1])) >= float(s["price"]) - 1e-12
    ]
    return max(cands) if cands else None


def collect_swings(
    highs: np.ndarray, lows: np.ndarray, swing_len: int = 3
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    n = len(highs)
    L = max(2, int(swing_len))
    sh: list[dict[str, Any]] = []
    sl: list[dict[str, Any]] = []
    for k in range(L, n - L):
        win_h = highs[k - L : k + L + 1]
        if highs[k] >= np.max(win_h) and np.sum(win_h == highs[k]) == 1:
            sh.append({"idx": k, "price": float(highs[k])})
        win_l = lows[k - L : k + L + 1]
        if lows[k] <= np.min(win_l) and np.sum(win_l == lows[k]) == 1:
            sl.append({"idx": k, "price": float(lows[k])})
    return sh, sl


def analyze_reclaim_displacement(
    sweep: dict[str, Any],
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    structure_events: list[dict[str, Any]],
    fvg_impulses: list[dict[str, Any]],
    horizon: int = _MAX_LOOKAHEAD,
) -> dict[str, Any]:
    """Find reclaim bar and displacement within _DISPLACEMENT_BARS after reclaim."""
    b = int(sweep["idx"])
    n = len(closes)
    level = float(sweep["level"])
    side = sweep["side"]
    reclaim_idx: int | None = None
    for j in range(b + 1, min(n, b + 1 + horizon)):
        if side == "LONG" and closes[j] > level:
            reclaim_idx = j
            break
        if side == "SHORT" and closes[j] < level:
            reclaim_idx = j
            break

    displacement = False
    displacement_bar: int | None = None
    displacement_kind: str | None = None
    if reclaim_idx is not None:
        end = min(n, reclaim_idx + 1 + _DISPLACEMENT_BARS)
        want = "BULLISH" if side == "LONG" else "BEARISH"
        for ev in structure_events:
            if reclaim_idx <= ev["idx"] < end and ev["direction"] == want:
                if "CHOCH" in ev["type"] or "BOS" in ev["type"]:
                    displacement = True
                    displacement_bar = int(ev["idx"])
                    displacement_kind = ev["type"]
                    break
        if not displacement:
            for fvg in fvg_impulses:
                if reclaim_idx <= fvg["idx"] < end and fvg["direction"] == want:
                    displacement = True
                    displacement_bar = int(fvg["idx"])
                    displacement_kind = "FVG_" + fvg["direction"]
                    break

    return {
        "reclaim_idx": reclaim_idx,
        "reclaim_bars": (reclaim_idx - b) if reclaim_idx is not None else None,
        "displacement": displacement,
        "displacement_bar": displacement_bar,
        "displacement_kind": displacement_kind,
    }


def label_outcome(
    sweep: dict[str, Any],
    highs: np.ndarray,
    lows: np.ndarray,
    target: float | None,
    horizon: int = _MAX_LOOKAHEAD,
) -> dict[str, Any]:
    """
    Label without lookahead beyond the horizon window.
    FAIL if sweep wick is re-broken before target.
    WIN if opposite liquidity is touched first.
    TIMEOUT otherwise.
    """
    b = int(sweep["idx"])
    n = len(highs)
    wick = float(sweep["wick"])
    side = sweep["side"]
    entry = float(sweep["level"])
    stop = wick
    risk = abs(entry - stop)
    if risk <= 0:
        risk = float(sweep.get("atr") or 1e-9)

    end = min(n, b + 1 + horizon)
    for j in range(b + 1, end):
        if side == "LONG":
            if lows[j] < wick:
                return {
                    "result": "FAIL",
                    "bars_to_result": j - b,
                    "r_multiple": -1.0,
                    "hit_target": False,
                }
            if target is not None and highs[j] >= target:
                r_mult = (target - entry) / risk
                return {
                    "result": "WIN",
                    "bars_to_result": j - b,
                    "r_multiple": round(r_mult, 3),
                    "hit_target": True,
                }
        else:
            if highs[j] > wick:
                return {
                    "result": "FAIL",
                    "bars_to_result": j - b,
                    "r_multiple": -1.0,
                    "hit_target": False,
                }
            if target is not None and lows[j] <= target:
                r_mult = (entry - target) / risk
                return {
                    "result": "WIN",
                    "bars_to_result": j - b,
                    "r_multiple": round(r_mult, 3),
                    "hit_target": True,
                }

    return {
        "result": "TIMEOUT",
        "bars_to_result": None,
        "r_multiple": None,
        "hit_target": False,
    }


def build_events(
    opens: np.ndarray,
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    atr: np.ndarray,
    chart_times: list[int] | None = None,
    ro_labels: list[str] | None = None,
    swing_len: int = 3,
    htf_trend: str | None = None,
    killzone_flags: list[bool] | None = None,
    horizon: int = _MAX_LOOKAHEAD,
    dp: int = 2,
) -> list[dict[str, Any]]:
    """Full event study over OHLC arrays (synthetic or live)."""
    n = len(closes)
    vis_start = 0
    sweeps, structure_events, _trend = detect_structure_and_sweeps(
        opens, highs, lows, closes, atr, swing_len=swing_len, vis_start=vis_start
    )
    fvg_impulses = detect_fvg_impulses(opens, highs, lows, closes, atr)
    swing_highs, swing_lows = collect_swings(highs, lows, swing_len=swing_len)

    events: list[dict[str, Any]] = []
    for sw in sweeps:
        # Skip unfinished horizon at the end (would be lookahead-ish for live labeling).
        if int(sw["idx"]) + 1 >= n:
            continue
        target = opposite_liquidity_at(sw, swing_highs, swing_lows, highs, lows)
        reclaim = analyze_reclaim_displacement(
            sw, opens, highs, lows, closes, structure_events, fvg_impulses, horizon
        )
        # Only label outcome after reclaim exists OR wick broken first —
        # label_outcome is independent and valid either way.
        outcome = label_outcome(sw, highs, lows, target, horizon=horizon)

        aligned: bool | None = None
        if htf_trend in ("BULLISH", "BEARISH"):
            aligned = (htf_trend == "BULLISH" and sw["side"] == "LONG") or (
                htf_trend == "BEARISH" and sw["side"] == "SHORT"
            )
        in_kz: bool | None = None
        if killzone_flags is not None and 0 <= sw["idx"] < len(killzone_flags):
            in_kz = bool(killzone_flags[sw["idx"]])

        depth = _depth_bucket(float(sw["depth_atr"]))
        with_disp = bool(reclaim["displacement"])
        # Stats for "with displacement" filter: only count cases that reclaimed;
        # displacement-gated category uses with_disp flag.
        cat = _category_key(depth, with_disp, aligned, in_kz)

        idx = int(sw["idx"])
        events.append(
            {
                "idx": idx,
                "time": chart_times[idx] if chart_times else idx,
                "ro_time": ro_labels[idx] if ro_labels else None,
                "type": sw["type"],
                "label": sw["label"],
                "side": sw["side"],
                "level": round(float(sw["level"]), dp),
                "wick": round(float(sw["wick"]), dp),
                "depth_atr": round(float(sw["depth_atr"]), 3),
                "depth_bucket": depth,
                "target": round(float(target), dp) if target is not None else None,
                "reclaim_idx": reclaim["reclaim_idx"],
                "reclaim_bars": reclaim["reclaim_bars"],
                "displacement": with_disp,
                "displacement_kind": reclaim["displacement_kind"],
                "aligned_htf": aligned,
                "in_killzone": in_kz,
                "category": cat,
                "result": outcome["result"],
                "bars_to_result": outcome["bars_to_result"],
                "r_multiple": outcome["r_multiple"],
            }
        )
    return events


def aggregate_stats(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Win-rate / avg R per category. Small samples marked."""
    buckets: dict[str, list[dict[str, Any]]] = {}
    for ev in events:
        # Prefer fully formed reclaim+displacement setups for grading,
        # but keep all for overall.
        buckets.setdefault(ev["category"], []).append(ev)
        buckets.setdefault("_all", []).append(ev)
        if ev.get("displacement") and ev.get("reclaim_idx") is not None:
            buckets.setdefault("_disp_setups", []).append(ev)

    categories: list[dict[str, Any]] = []
    for key, rows in sorted(buckets.items()):
        decided = [r for r in rows if r["result"] in ("WIN", "FAIL")]
        wins = [r for r in decided if r["result"] == "WIN"]
        n = len(decided)
        win_rate = (len(wins) / n) if n else None
        rs = [float(r["r_multiple"]) for r in decided if r.get("r_multiple") is not None]
        avg_r = (sum(rs) / len(rs)) if rs else None
        categories.append(
            {
                "key": key,
                "label": key.replace("|", " · ").replace("_", " "),
                "n": n,
                "wins": len(wins),
                "fails": sum(1 for r in decided if r["result"] == "FAIL"),
                "timeouts": sum(1 for r in rows if r["result"] == "TIMEOUT"),
                "win_rate": round(win_rate, 3) if win_rate is not None else None,
                "avg_r": round(avg_r, 3) if avg_r is not None else None,
                "small_sample": n < _MIN_SAMPLE,
                "grade": _grade(win_rate, n, avg_r),
            }
        )
    return {
        "min_sample": _MIN_SAMPLE,
        "horizon_bars": _MAX_LOOKAHEAD,
        "total_events": len(events),
        "categories": categories,
    }


def live_state_from_events(
    events: list[dict[str, Any]],
    current_price: float,
    atr: float,
    dealing_eq: float | None,
    nearest_opposite: float | None,
    dp: int = 2,
) -> dict[str, Any]:
    """State machine on the most recent sweep."""
    if not events:
        return {
            "state": "WAIT",
            "label": "Așteaptă măturare",
            "sweep": None,
            "plan": None,
            "grade": "C",
            "grade_category": None,
        }

    last = events[-1]
    side = last["side"]
    level = float(last["level"])
    wick = float(last["wick"])
    pad = _STOP_ATR_PAD * atr

    if last.get("reclaim_idx") is None:
        state = "SWEPT"
        label = "Măturat — așteaptă reclaim"
    elif not last.get("displacement"):
        state = "RECLAIMED"
        label = "Reclamat — așteaptă displacement"
    else:
        # Entry zone once displacement confirmed
        state = "ENTRY_ZONE"
        label = "Zonă de intrare — retest nivel măturat"

    stop = wick - pad if side == "LONG" else wick + pad
    entry = level
    t1 = nearest_opposite if nearest_opposite is not None else last.get("target")
    t2 = dealing_eq

    risk = abs(entry - stop)
    rr1 = None
    rr2 = None
    if risk > 0 and t1 is not None:
        rr1 = ((t1 - entry) / risk) if side == "LONG" else ((entry - t1) / risk)
    if risk > 0 and t2 is not None:
        rr2 = ((t2 - entry) / risk) if side == "LONG" else ((entry - t2) / risk)

    # Honest stop: at least 0.75 ATR from entry AND 0.3 ATR beyond the wick.
    if side == "LONG":
        honest_stop = min(wick - 0.30 * atr, entry - 0.75 * atr)
    else:
        honest_stop = max(wick + 0.30 * atr, entry + 0.75 * atr)
    h_risk = abs(entry - honest_stop)
    h_rr1 = h_rr2 = None
    if h_risk > 0 and t1 is not None:
        h_rr1 = ((t1 - entry) / h_risk) if side == "LONG" else ((entry - t1) / h_risk)
    if h_risk > 0 and t2 is not None:
        h_rr2 = ((t2 - entry) / h_risk) if side == "LONG" else ((entry - t2) / h_risk)
    stop_atr = (risk / atr) if atr > 0 else None

    plan = None
    if state == "ENTRY_ZONE":
        plan = {
            "side": side,
            "entry": round(entry, dp),
            "stop": round(stop, dp),
            "t1": round(float(t1), dp) if t1 is not None else None,
            "t2": round(float(t2), dp) if t2 is not None else None,
            "rr1": round(rr1, 2) if rr1 is not None else None,
            "rr2": round(rr2, 2) if rr2 is not None else None,
            "honest_stop": round(float(honest_stop), dp),
            "honest_rr1": round(h_rr1, 2) if h_rr1 is not None else None,
            "honest_rr2": round(h_rr2, 2) if h_rr2 is not None else None,
            "stop_atr": round(stop_atr, 2) if stop_atr is not None else None,
            "sub_atr_stop": bool(stop_atr is not None and stop_atr < 0.75),
            "invalidation": (
                f"închidere dincolo de wick-ul sweep-ului ({wick:.{dp}f})"
            ),
        }

    return {
        "state": state,
        "label": label,
        "sweep": last,
        "plan": plan,
        "current_price": round(current_price, dp),
        "distance_to_entry": round(abs(current_price - entry), dp),
    }


def _killzone_flag_for_ts(ts_ro: pd.Timestamp) -> bool:
    """Approximate ICT killzones using NY local time derived from RO timestamp."""
    ts_ny = ts_ro.tz_convert(smc._NY_TZ) if ts_ro.tzinfo else ts_ro
    mins = ts_ny.hour * 60 + ts_ny.minute
    zones = [
        (20 * 60, 24 * 60),
        (2 * 60, 5 * 60),
        (8 * 60 + 30, 11 * 60),
        (13 * 60 + 30, 16 * 60),
    ]
    return any(a <= mins < b for a, b in zones)


def _alpaca_equity_bars(
    symbol: str,
    yahoo_symbol: str,
    interval: str,
    max_bars: int,
    meta: dict[str, Any],
) -> pd.DataFrame | None:
    """Plain US equities from Alpaca IEX (live) before the Yahoo fallback."""
    if market_data.is_crypto_symbol(symbol) or is_fx_pair(symbol):
        return None
    plain = symbol.upper().strip()
    if plain.endswith(".US"):
        plain = plain[:-3]
    if not plain.isalnum() or not market_data.alpaca_configured():
        return None
    try:
        hist, source = market_data.fetch_history(plain, yahoo_symbol, interval, max_bars)
    except Exception:  # noqa: BLE001
        return None
    if source != "alpaca" or hist is None or len(hist) < 40:
        return None
    df = hist.rename(columns={
        "open": "Open", "high": "High", "low": "Low",
        "close": "Close", "volume": "Volume",
    })
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    meta["data_source"] = "alpaca"
    meta["feed_symbol"] = plain
    meta["proxy_note"] = "Alpaca IEX live (US equity)"
    return df[["Open", "High", "Low", "Close", "Volume"]].copy()


def _load_bars(symbol: str, interval: str, max_bars: int = 1000) -> tuple[pd.DataFrame, dict[str, Any]]:
    yahoo_symbol, proxy_note = resolve_symbol(symbol)
    meta: dict[str, Any] = {
        "yahoo_symbol": yahoo_symbol,
        "proxy_note": proxy_note,
        "data_source": "yahoo",
        "feed_symbol": yahoo_symbol,
    }
    capital_pack = None
    if capital_data.capital_epic(symbol) and capital_data.capital_configured():
        try:
            capital_pack = capital_data.fetch_capital_bars(symbol, interval)
        except Exception:  # noqa: BLE001
            capital_pack = None
    if capital_pack is not None:
        raw_df, capital_meta = capital_pack
        meta["data_source"] = "capital_cfd"
        meta["feed_symbol"] = str(capital_meta["epic"])
        meta["proxy_note"] = str(capital_meta["note"])
    else:
        alpaca_pack = None
        if market_data.alpaca_index_proxy(symbol) and market_data.alpaca_configured():
            try:
                alpaca_pack = market_data.fetch_alpaca_index_bars(
                    symbol, yahoo_symbol, interval
                )
            except Exception:  # noqa: BLE001
                alpaca_pack = None
        if alpaca_pack is not None:
            raw_df, alpaca_meta = alpaca_pack
            meta["data_source"] = (
                "alpaca_iex" if alpaca_meta.get("live_stream") else "alpaca_iex_rest"
            )
            meta["feed_symbol"] = str(alpaca_meta["proxy_symbol"])
            meta["proxy_note"] = str(alpaca_meta["note"])
        elif (eq_df := _alpaca_equity_bars(
            symbol, yahoo_symbol, interval, max_bars, meta
        )) is not None:
            raw_df = eq_df
        else:
            try:
                period = _INTERVAL_PERIOD.get(interval, "10d")
                raw_df, yahoo_symbol, proxy_note = fetch_intraday(symbol, interval, period)
                meta["yahoo_symbol"] = yahoo_symbol
                meta["proxy_note"] = proxy_note
            except ValueError:
                # Yahoo has no intraday for some crypto (e.g. TRUMP) — use
                # the same live HTX spot feed as Quotes / Forecast.
                htx_df = None
                if market_data.is_crypto_symbol(symbol):
                    try:
                        htx_df = market_data._fetch_htx(symbol, interval, max_bars)
                    except Exception:  # noqa: BLE001
                        htx_df = None
                if htx_df is None or len(htx_df) < 40:
                    raise
                raw_df = htx_df.rename(columns={
                    "open": "Open", "high": "High", "low": "Low",
                    "close": "Close", "volume": "Volume",
                })
                meta["data_source"] = "htx"
                meta["feed_symbol"] = market_data._resolve_htx_symbol(symbol) or symbol
                meta["proxy_note"] = "HTX spot live (no Yahoo intraday)"

    df = (
        raw_df[["Open", "High", "Low", "Close", "Volume"]]
        .dropna(subset=["Open", "High", "Low", "Close"])
        .copy()
    )
    if len(df) < 40:
        raise ValueError(f"Not enough bars ({len(df)}) for sweep analysis on '{symbol}'.")
    df.index = _ro_index(df)
    df = df.tail(min(len(df), max_bars)).copy()
    return df, meta


def analyze(
    symbol: str,
    interval: str = "5m",
    bars: int = 1000,
    swing_len: int = 3,
    force: bool = False,
) -> dict[str, Any]:
    """Live Sweep & Reclaim analysis + historical event study."""
    interval = interval.strip().lower()
    if interval not in ("1m", "5m", "15m", "1h"):
        raise ValueError(f"Unsupported interval '{interval}'.")
    bars = max(120, min(int(bars), 1000))
    swing_len = max(2, min(int(swing_len), 8))
    sym = symbol.upper().strip()
    fx = is_fx_pair(sym)
    dp = 5 if fx else 2

    cache_key = f"sweep:v1:{sym}:{interval}:{bars}:{swing_len}"
    if not force:
        cached = disk_cache.get(cache_key)
        if isinstance(cached, dict):
            return cached

    df, meta = _load_bars(sym, interval, max_bars=bars)
    opens = df["Open"].to_numpy(dtype=float)
    highs = df["High"].to_numpy(dtype=float)
    lows = df["Low"].to_numpy(dtype=float)
    closes = df["Close"].to_numpy(dtype=float)
    atr = _compute_atr(highs, lows, closes)
    ts_list = list(df.index)
    chart_times = [_chart_ts(t) for t in ts_list]
    ro_labels = [t.strftime("%Y-%m-%d %H:%M") for t in ts_list]
    kz_flags = [_killzone_flag_for_ts(t) for t in ts_list]

    # HTF trend from SMC 1h when analyzing lower TF.
    htf_trend: str | None = None
    try:
        htf = smc.compute_smc(sym, interval="1h", bars=200, force=force)
        htf_trend = htf.get("structure_trend")
    except Exception:  # noqa: BLE001
        htf_trend = None

    # Enrichment: dealing range + nearest opposite liquidity from SMC on same TF.
    dealing_eq: float | None = None
    nearest_opp: float | None = None
    killzone = smc._killzone_now()
    try:
        smc_pack = smc.compute_smc(
            sym, interval=interval, bars=min(bars, 500), force=force
        )
        dealing_eq = float(smc_pack["dealing_range"]["equilibrium"])
        killzone = smc_pack.get("killzone") or killzone
    except Exception:  # noqa: BLE001
        smc_pack = None

    events = build_events(
        opens,
        highs,
        lows,
        closes,
        atr,
        chart_times=chart_times,
        ro_labels=ro_labels,
        swing_len=swing_len,
        htf_trend=htf_trend,
        killzone_flags=kz_flags,
        horizon=_MAX_LOOKAHEAD,
        dp=dp,
    )
    stats = aggregate_stats(events)

    current_price = float(closes[-1])
    current_atr = float(atr[-1])

    # Prefer SMC live opposite liquidity based on last sweep side.
    last_side = events[-1]["side"] if events else None
    if smc_pack and last_side == "LONG":
        nearest_opp = (
            smc_pack["summary"]["nearest_bsl"]["price"]
            if smc_pack["summary"].get("nearest_bsl")
            else None
        )
    elif smc_pack and last_side == "SHORT":
        nearest_opp = (
            smc_pack["summary"]["nearest_ssl"]["price"]
            if smc_pack["summary"].get("nearest_ssl")
            else None
        )
    if dealing_eq is None and smc_pack:
        dealing_eq = float(smc_pack["dealing_range"]["equilibrium"])

    live = live_state_from_events(
        events,
        current_price=current_price,
        atr=current_atr,
        dealing_eq=dealing_eq,
        nearest_opposite=nearest_opp,
        dp=dp,
    )

    # Grade live signal from matching category (prefer displacement setups).
    grade = "C"
    grade_category = None
    if live.get("sweep"):
        cat_key = live["sweep"]["category"]
        match = next(
            (c for c in stats["categories"] if c["key"] == cat_key),
            None,
        )
        # Fallback to overall displacement setups.
        if match is None or match["small_sample"]:
            match = next(
                (c for c in stats["categories"] if c["key"] == "_disp_setups"),
                None,
            ) or next(
                (c for c in stats["categories"] if c["key"] == "_all"),
                None,
            )
        if match:
            grade = match["grade"]
            grade_category = match

    live["grade"] = grade
    live["grade_category"] = grade_category

    payload: dict[str, Any] = {
        "symbol": sym,
        "interval": interval,
        "timezone": "Europe/Bucharest",
        "data_source": meta["data_source"],
        "feed_symbol": meta["feed_symbol"],
        "yahoo_symbol": meta["yahoo_symbol"],
        "proxy_note": meta["proxy_note"],
        "last_bar_time_ro": ro_labels[-1] if ro_labels else None,
        "current_price": round(current_price, dp),
        "atr": round(current_atr, dp),
        "htf_trend": htf_trend,
        "killzone": killzone,
        "live": live,
        "stats": stats,
        "events": events[-40:],
        "disclaimer": (
            "Sweep & Reclaim: intrare doar după măturare + reclaim + displacement. "
            "Statisticile sunt pe barele disponibile (Capital ≤1000); eșantioanele mici "
            "nu dau notă A/B. Nu e sfat de tranzacționare."
        ),
    }
    disk_cache.set(cache_key, payload, _CACHE_TTL_SEC)
    return payload
