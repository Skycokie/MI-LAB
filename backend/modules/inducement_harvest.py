"""
Inducement → Harvest detector for US equities (Alpaca OHLCV).

Hypothesis (research, not assumed true):
  1. An inducement leg runs >1.5 ATR on thin volume through LVN zones
     and pierces a liquidity pool (PDH/PDL, premarket H/L, swing).
  2. A harvest climax bar (high volume, weak progress / long wick,
     close back toward the pool) collects stops.
  3. A CHoCH / micro-swing break triggers the fade.
  4. Targets: session VWAP, leg origin, prior-session POC.

Caveat: inducement_legs picks the leg end as the extreme of the next
18 bars, which is hindsight. Harvest / trigger / outcome only look at
bars after that end, but results built on these legs (including the
baseline fade in scripts/eval_inducement.py) are optimistic. A strictly
causal fade (entry on the bar that completes a ≥1.5 ATR run into a
pool) tested at -0.13R OOS on 30 US names.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from modules.sweep_reclaim import _compute_atr, collect_swings
from modules.volume_profile import _value_area

# Defaults (IS may calibrate ±20%; OOS must use frozen values).
DEFAULTS: dict[str, float] = {
    "min_run_atr": 1.5,
    "harvest_vol_z": 2.0,
    "harvest_range_ratio": 0.85,
    "harvest_wick_frac": 0.55,
    "trigger_look": 12,
    "outcome_horizon": 48,
    "stop_beyond_wick_atr": 0.30,
    "min_stop_atr": 0.75,
    "cost_pct": 0.0003,  # 0.03% per side
    "art_score_min": 0.55,
}


def _norm_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Accept Yahoo-style or lowercase columns; return lowercase OHLCV."""
    rename = {
        "Open": "open",
        "High": "high",
        "Low": "low",
        "Close": "close",
        "Volume": "volume",
    }
    out = df.rename(columns={k: v for k, v in rename.items() if k in df.columns}).copy()
    need = {"open", "high", "low", "close", "volume"}
    missing = need - set(out.columns)
    if missing:
        raise ValueError(f"DataFrame missing columns: {sorted(missing)}")
    out = out[list(need)].astype(float)
    if not isinstance(out.index, pd.DatetimeIndex):
        raise ValueError("Index must be DatetimeIndex")
    if out.index.tz is None:
        out.index = out.index.tz_localize("UTC")
    out.index = out.index.tz_convert("America/New_York")
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out


def _rth_mask(index: pd.DatetimeIndex) -> np.ndarray:
    """Regular trading hours 09:30–16:00 America/New_York."""
    minutes = index.hour * 60 + index.minute
    return (minutes >= 9 * 60 + 30) & (minutes < 16 * 60)


def _session_dates(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    return index.tz_localize(None).normalize()


def signed_volume_proxy(opens: np.ndarray, highs: np.ndarray, lows: np.ndarray,
                        closes: np.ndarray, volumes: np.ndarray) -> np.ndarray:
    """Close location in range × volume — bar-level delta proxy."""
    rng = np.maximum(highs - lows, 1e-12)
    loc = (closes - lows) / rng  # 0 at low, 1 at high
    return (2.0 * loc - 1.0) * volumes


def session_vwap(typical: np.ndarray, volume: np.ndarray, session: np.ndarray) -> np.ndarray:
    """Causal VWAP reset each session date."""
    n = len(typical)
    out = np.full(n, np.nan)
    pv = 0.0
    vv = 0.0
    prev = None
    for i in range(n):
        s = session[i]
        if prev is None or s != prev:
            pv = 0.0
            vv = 0.0
            prev = s
        pv += typical[i] * volume[i]
        vv += volume[i]
        out[i] = pv / vv if vv > 0 else typical[i]
    return out


def prior_session_profile(
    highs: np.ndarray,
    lows: np.ndarray,
    volumes: np.ndarray,
    session: np.ndarray,
    bins: int = 40,
) -> dict[Any, dict[str, Any]]:
    """
    For each session date S, build the volume profile of the previous
    completed session and store POC / VAH / VAL / LVN mask bins.
    """
    dates = list(dict.fromkeys(session.tolist()))
    by_date: dict[Any, np.ndarray] = {d: np.where(session == d)[0] for d in dates}
    profiles: dict[Any, dict[str, Any]] = {}
    for i, d in enumerate(dates):
        if i == 0:
            continue
        prev = dates[i - 1]
        idx = by_date[prev]
        if len(idx) < 10:
            continue
        mid = (highs[idx] + lows[idx]) / 2.0
        vol = volumes[idx]
        if float(vol.sum()) <= 0:
            continue
        n_bins = max(10, min(int(bins), 80))
        hist, edges = np.histogram(mid, bins=n_bins, weights=vol)
        centers = (edges[:-1] + edges[1:]) / 2.0
        try:
            poc, vah, val = _value_area(centers, hist.astype(float), pct=0.70)
        except ValueError:
            continue
        # LVN: bins below median volume inside the session range.
        med = float(np.median(hist[hist > 0])) if np.any(hist > 0) else 0.0
        lvn = hist < med
        profiles[d] = {
            "poc": float(poc),
            "vah": float(vah),
            "val": float(val),
            "pdh": float(np.max(highs[idx])),
            "pdl": float(np.min(lows[idx])),
            "centers": centers,
            "lvn": lvn,
            "edges": edges,
        }
    return profiles


def _lvn_travel_frac(
    start_price: float,
    end_price: float,
    profile: dict[str, Any] | None,
) -> float:
    if profile is None:
        return 0.0
    lo, hi = sorted((start_price, end_price))
    edges = profile["edges"]
    lvn = profile["lvn"]
    centers = profile["centers"]
    total = 0.0
    lvn_len = 0.0
    for i, c in enumerate(centers):
        if lo <= c <= hi:
            width = float(edges[i + 1] - edges[i])
            total += width
            if lvn[i]:
                lvn_len += width
    if total <= 0:
        return 0.0
    return float(lvn_len / total)


def _pullback_depth_ratio(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    start: int,
    end: int,
    side: str,
) -> float:
    """Max adverse excursion during the leg / leg progress. Low = little respiro."""
    if end <= start:
        return 1.0
    progress = abs(closes[end] - closes[start])
    if progress <= 1e-12:
        return 1.0
    if side == "UP":
        peak = closes[start]
        max_pb = 0.0
        for i in range(start, end + 1):
            peak = max(peak, highs[i])
            max_pb = max(max_pb, peak - lows[i])
    else:
        trough = closes[start]
        max_pb = 0.0
        for i in range(start, end + 1):
            trough = min(trough, lows[i])
            max_pb = max(max_pb, highs[i] - trough)
    return float(np.clip(max_pb / progress, 0.0, 2.0))


def artificial_score(
    *,
    efficiency_pctile: float,
    lvn_travel: float,
    pullback_ratio: float,
    vwap_stretch_atr: float,
) -> float:
    """
    0..1 score. Higher = more 'fabricated'.
    efficiency_pctile: fraction of recent legs with HIGHER vol/progress
      (thin volume → high percentile).
    """
    thin = float(np.clip(efficiency_pctile, 0.0, 1.0))
    lvn = float(np.clip(lvn_travel, 0.0, 1.0))
    # little pullback → score high
    no_pb = float(np.clip(1.0 - pullback_ratio, 0.0, 1.0))
    stretch = float(np.clip(vwap_stretch_atr / 3.0, 0.0, 1.0))
    return round(0.35 * thin + 0.25 * lvn + 0.20 * no_pb + 0.20 * stretch, 4)


def inducement_legs(
    df: pd.DataFrame,
    *,
    params: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    """
    Detect directional runs ≥ min_run_atr that pierce a liquidity pool.
    Returns leg dicts (no harvest / trigger yet).
    """
    p = {**DEFAULTS, **(params or {})}
    data = _norm_ohlcv(df)
    rth = _rth_mask(data.index)
    data = data.loc[rth]
    if len(data) < 80:
        return []

    opens = data["open"].to_numpy()
    highs = data["high"].to_numpy()
    lows = data["low"].to_numpy()
    closes = data["close"].to_numpy()
    volumes = data["volume"].to_numpy()
    index = data.index
    session = _session_dates(index).to_numpy()
    atr = _compute_atr(highs, lows, closes, period=14)
    typical = (highs + lows + closes) / 3.0
    vwap = session_vwap(typical, volumes, session)
    profiles = prior_session_profile(highs, lows, volumes, session)
    sh, sl = collect_swings(highs, lows, swing_len=3)

    # Premarket H/L per session from bars before 09:30 (if present in original).
    # We only kept RTH; use prior session PDH/PDL as primary pools + swings.
    legs: list[dict[str, Any]] = []
    dates = list(dict.fromkeys(session.tolist()))
    by_date = {d: np.where(session == d)[0] for d in dates}

    # Rolling efficiency samples for percentile (vol per ATR of progress).
    efficiency_hist: list[float] = []

    for d in dates:
        idx = by_date[d]
        if len(idx) < 20:
            continue
        profile = profiles.get(d)
        pdh = float(profile["pdh"]) if profile else None
        pdl = float(profile["pdl"]) if profile else None

        i0 = int(idx[0])
        i1 = int(idx[-1])
        # Walk potential leg starts every few bars.
        j = i0 + 5
        while j < i1 - 3:
            a = float(atr[j])
            if not np.isfinite(a) or a <= 0:
                j += 1
                continue
            # Look ahead up to 18 bars for a run ≥ min_run_atr without lookahead
            # into harvest — leg ends at first extreme before mean-reversion.
            max_look = min(18, i1 - j)
            best_end = None
            best_side = None
            best_prog = 0.0
            for k in range(1, max_look + 1):
                end = j + k
                up = highs[end] - closes[j]
                dn = closes[j] - lows[end]
                if up >= p["min_run_atr"] * a and up >= dn and up > best_prog:
                    best_prog, best_end, best_side = up, end, "UP"
                if dn >= p["min_run_atr"] * a and dn > up and dn > best_prog:
                    best_prog, best_end, best_side = dn, end, "DOWN"
            if best_end is None or best_side is None:
                j += 1
                continue

            end = best_end
            side = best_side
            # Require a pool pierce at the extreme of the leg.
            pool_type = None
            pool_level = None
            if side == "UP":
                extreme = float(np.max(highs[j : end + 1]))
                # PDH
                if pdh is not None and extreme > pdh >= float(np.min(lows[j : end + 1])):
                    pool_type, pool_level = "PDH", pdh
                # recent swing high before leg
                if pool_type is None:
                    cands = [s for s in sh if j - 40 <= s["idx"] < j]
                    if cands:
                        lvl = float(cands[-1]["price"])
                        if extreme > lvl:
                            pool_type, pool_level = "SWING", lvl
            else:
                extreme = float(np.min(lows[j : end + 1]))
                if pdl is not None and extreme < pdl <= float(np.max(highs[j : end + 1])):
                    pool_type, pool_level = "PDL", pdl
                if pool_type is None:
                    cands = [s for s in sl if j - 40 <= s["idx"] < j]
                    if cands:
                        lvl = float(cands[-1]["price"])
                        if extreme < lvl:
                            pool_type, pool_level = "SWING", lvl
            if pool_type is None:
                j += 1
                continue

            progress = abs(closes[end] - closes[j])
            vol_sum = float(np.sum(volumes[j : end + 1]))
            eff = vol_sum / max(progress, 1e-9)  # volume per price unit
            # Percentile among recent efficiencies (lower eff = thinner = higher artificial).
            if efficiency_hist:
                denser = sum(1 for e in efficiency_hist[-200:] if e > eff)
                eff_pct = denser / len(efficiency_hist[-200:])
            else:
                eff_pct = 0.5
            efficiency_hist.append(eff)

            lvn_frac = _lvn_travel_frac(float(closes[j]), float(closes[end]), profile)
            pb = _pullback_depth_ratio(highs, lows, closes, j, end, side)
            stretch = abs(closes[end] - vwap[end]) / a if np.isfinite(vwap[end]) else 0.0
            score = artificial_score(
                efficiency_pctile=eff_pct,
                lvn_travel=lvn_frac,
                pullback_ratio=pb,
                vwap_stretch_atr=stretch,
            )

            origin = float(closes[j])
            poc = float(profile["poc"]) if profile else None
            legs.append(
                {
                    "start_idx": j,
                    "end_idx": end,
                    "side": side,  # UP inducement → expect SHORT harvest
                    "fade_side": "SHORT" if side == "UP" else "LONG",
                    "atr": float(a),
                    "progress_atr": float(best_prog / a),
                    "pool_type": pool_type,
                    "pool_level": float(pool_level),
                    "extreme": extreme,
                    "origin": origin,
                    "vwap_at_end": float(vwap[end]) if np.isfinite(vwap[end]) else None,
                    "poc_prior": poc,
                    "efficiency": float(eff),
                    "efficiency_pctile": float(eff_pct),
                    "lvn_travel": float(lvn_frac),
                    "pullback_ratio": float(pb),
                    "vwap_stretch_atr": float(stretch),
                    "artificial_score": score,
                    "time": index[end].isoformat(),
                    "session": str(pd.Timestamp(d).date()),
                }
            )
            # Skip past this leg to avoid duplicates.
            j = end + 2
        # end while
    return legs


def harvest_bar(
    df: pd.DataFrame,
    leg: dict[str, Any],
    *,
    params: dict[str, float] | None = None,
) -> dict[str, Any] | None:
    """
    Find a climax harvest bar within a few bars after the leg extreme.
    Causal: only bars after leg.end_idx.
    """
    p = {**DEFAULTS, **(params or {})}
    data = _norm_ohlcv(df)
    data = data.loc[_rth_mask(data.index)]
    if len(data) == 0:
        return None
    highs = data["high"].to_numpy()
    lows = data["low"].to_numpy()
    opens = data["open"].to_numpy()
    closes = data["close"].to_numpy()
    volumes = data["volume"].to_numpy()
    end = int(leg["end_idx"])
    n = len(closes)
    if end >= n - 2:
        return None

    # Volume z-score vs prior 20 bars.
    look = min(20, end)
    window = volumes[max(0, end - look) : end]
    mu = float(np.mean(window)) if len(window) else 0.0
    sd = float(np.std(window)) if len(window) > 1 else 0.0
    range_sma = float(np.mean(highs[max(0, end - look) : end] - lows[max(0, end - look) : end]))

    fade = leg["fade_side"]
    search_end = min(n, end + 1 + 6)
    best = None
    for i in range(end + 1, search_end):
        vol_z = (volumes[i] - mu) / sd if sd > 1e-12 else 0.0
        rng = highs[i] - lows[i]
        weak_range = rng < p["harvest_range_ratio"] * range_sma if range_sma > 0 else False
        if fade == "SHORT":
            # Upper wick dominant, close back down (below mid or open).
            upper = highs[i] - max(opens[i], closes[i])
            wick_frac = upper / rng if rng > 0 else 0.0
            close_back = closes[i] <= opens[i] or closes[i] < (highs[i] + lows[i]) / 2
            toward_pool = closes[i] <= leg["extreme"]
        else:
            lower = min(opens[i], closes[i]) - lows[i]
            wick_frac = lower / rng if rng > 0 else 0.0
            close_back = closes[i] >= opens[i] or closes[i] > (highs[i] + lows[i]) / 2
            toward_pool = closes[i] >= leg["extreme"]

        climax = vol_z >= p["harvest_vol_z"] and (
            weak_range or wick_frac >= p["harvest_wick_frac"]
        )
        if climax and close_back and toward_pool:
            cand = {
                "idx": i,
                "vol_z": float(vol_z),
                "wick_frac": float(wick_frac),
                "range": float(rng),
                "high": float(highs[i]),
                "low": float(lows[i]),
                "close": float(closes[i]),
                "open": float(opens[i]),
            }
            if best is None or cand["vol_z"] > best["vol_z"]:
                best = cand
    return best


def trigger(
    df: pd.DataFrame,
    leg: dict[str, Any],
    harvest: dict[str, Any],
    *,
    params: dict[str, float] | None = None,
) -> dict[str, Any] | None:
    """
    CHoCH / break of the last micro-swing of the inducement run,
    after the harvest bar. Entry at close of trigger bar.
    """
    p = {**DEFAULTS, **(params or {})}
    data = _norm_ohlcv(df)
    data = data.loc[_rth_mask(data.index)]
    highs = data["high"].to_numpy()
    lows = data["low"].to_numpy()
    closes = data["close"].to_numpy()
    start = int(leg["start_idx"])
    h_idx = int(harvest["idx"])
    n = len(closes)
    look = int(p["trigger_look"])
    search_end = min(n, h_idx + 1 + look)

    # Last micro-swing inside the leg (L=2 for speed).
    sh, sl = collect_swings(highs[start : h_idx + 1], lows[start : h_idx + 1], swing_len=2)
    # Remap to absolute indices.
    sh = [{"idx": start + s["idx"], "price": s["price"]} for s in sh]
    sl = [{"idx": start + s["idx"], "price": s["price"]} for s in sl]

    fade = leg["fade_side"]
    if fade == "SHORT":
        if not sl:
            # fallback: break below harvest midpoint
            level = (harvest["high"] + harvest["low"]) / 2.0
        else:
            level = float(sl[-1]["price"])
        for i in range(h_idx + 1, search_end):
            if closes[i] < level:
                return {
                    "idx": i,
                    "level": level,
                    "entry": float(closes[i]),
                    "kind": "MICRO_SWING_BREAK",
                    "side": "SHORT",
                }
    else:
        if not sh:
            level = (harvest["high"] + harvest["low"]) / 2.0
        else:
            level = float(sh[-1]["price"])
        for i in range(h_idx + 1, search_end):
            if closes[i] > level:
                return {
                    "idx": i,
                    "level": level,
                    "entry": float(closes[i]),
                    "kind": "MICRO_SWING_BREAK",
                    "side": "LONG",
                }
    return None


def honest_stop(
    *,
    side: str,
    entry: float,
    harvest_high: float,
    harvest_low: float,
    atr: float,
    params: dict[str, float] | None = None,
) -> float:
    p = {**DEFAULTS, **(params or {})}
    if side == "SHORT":
        wick_stop = harvest_high + p["stop_beyond_wick_atr"] * atr
        min_stop = entry + p["min_stop_atr"] * atr
        return float(max(wick_stop, min_stop))
    wick_stop = harvest_low - p["stop_beyond_wick_atr"] * atr
    min_stop = entry - p["min_stop_atr"] * atr
    return float(min(wick_stop, min_stop))


def pick_target(
    leg: dict[str, Any],
    entry: float,
    side: str,
) -> float | None:
    """Nearest favorable of VWAP, origin, prior POC."""
    cands: list[float] = []
    for key in ("vwap_at_end", "origin", "poc_prior"):
        v = leg.get(key)
        if v is None or not np.isfinite(v):
            continue
        if side == "SHORT" and v < entry:
            cands.append(float(v))
        if side == "LONG" and v > entry:
            cands.append(float(v))
    if not cands:
        # Fallback: 1.5R toward origin direction using atr
        atr = float(leg.get("atr") or 0)
        if atr <= 0:
            return None
        return entry - 1.5 * atr if side == "SHORT" else entry + 1.5 * atr
    # Nearest first target
    return min(cands, key=lambda x: abs(entry - x))


def label_outcome(
    df: pd.DataFrame,
    *,
    side: str,
    entry_idx: int,
    entry: float,
    stop: float,
    target: float | None,
    params: dict[str, float] | None = None,
) -> dict[str, Any]:
    """WIN / FAIL / TIMEOUT with R after per-side costs."""
    p = {**DEFAULTS, **(params or {})}
    data = _norm_ohlcv(df)
    data = data.loc[_rth_mask(data.index)]
    highs = data["high"].to_numpy()
    lows = data["low"].to_numpy()
    n = len(highs)
    risk = abs(entry - stop)
    if risk <= 1e-12:
        return {"result": "FAIL", "bars_to_result": 0, "r_multiple": -1.0, "hit_target": False}

    cost = p["cost_pct"]
    # Effective entry/exit worse by cost.
    if side == "SHORT":
        eff_entry = entry * (1.0 - cost)  # sell lower
        stop_x = stop * (1.0 + cost)
        target_x = target * (1.0 + cost) if target is not None else None
    else:
        eff_entry = entry * (1.0 + cost)
        stop_x = stop * (1.0 - cost)
        target_x = target * (1.0 - cost) if target is not None else None
    eff_risk = abs(eff_entry - stop_x)

    end = min(n, entry_idx + 1 + int(p["outcome_horizon"]))
    for j in range(entry_idx + 1, end):
        if side == "SHORT":
            if highs[j] >= stop_x:
                return {
                    "result": "FAIL",
                    "bars_to_result": j - entry_idx,
                    "r_multiple": -1.0,
                    "hit_target": False,
                }
            if target_x is not None and lows[j] <= target_x:
                r = (eff_entry - target_x) / eff_risk
                return {
                    "result": "WIN",
                    "bars_to_result": j - entry_idx,
                    "r_multiple": round(float(r), 3),
                    "hit_target": True,
                }
        else:
            if lows[j] <= stop_x:
                return {
                    "result": "FAIL",
                    "bars_to_result": j - entry_idx,
                    "r_multiple": -1.0,
                    "hit_target": False,
                }
            if target_x is not None and highs[j] >= target_x:
                r = (target_x - eff_entry) / eff_risk
                return {
                    "result": "WIN",
                    "bars_to_result": j - entry_idx,
                    "r_multiple": round(float(r), 3),
                    "hit_target": True,
                }
    return {
        "result": "TIMEOUT",
        "bars_to_result": None,
        "r_multiple": None,
        "hit_target": False,
    }


def analyze_symbol(
    df: pd.DataFrame,
    *,
    params: dict[str, float] | None = None,
    require_harvest: bool = True,
    min_score: float | None = None,
) -> list[dict[str, Any]]:
    """
    Full pipeline. If require_harvest=False → Baseline A (fade any pool run).
    """
    p = {**DEFAULTS, **(params or {})}
    score_min = p["art_score_min"] if min_score is None else min_score
    legs = inducement_legs(df, params=p)
    events: list[dict[str, Any]] = []
    for leg in legs:
        if require_harvest and leg["artificial_score"] < score_min:
            continue
        if require_harvest:
            h = harvest_bar(df, leg, params=p)
            if h is None:
                continue
            trig = trigger(df, leg, h, params=p)
            if trig is None:
                continue
            entry = float(trig["entry"])
            entry_idx = int(trig["idx"])
            stop = honest_stop(
                side=trig["side"],
                entry=entry,
                harvest_high=h["high"],
                harvest_low=h["low"],
                atr=float(leg["atr"]),
                params=p,
            )
            target = pick_target(leg, entry, trig["side"])
            outcome = label_outcome(
                df,
                side=trig["side"],
                entry_idx=entry_idx,
                entry=entry,
                stop=stop,
                target=target,
                params=p,
            )
            events.append(
                {
                    **leg,
                    "harvest": h,
                    "trigger": trig,
                    "entry": entry,
                    "entry_idx": entry_idx,
                    "stop": stop,
                    "target": target,
                    **outcome,
                    "strategy": "inducement_harvest",
                }
            )
        else:
            # Baseline A: fade at leg end close, stop beyond extreme, no harvest filter.
            data = _norm_ohlcv(df)
            data = data.loc[_rth_mask(data.index)]
            closes = data["close"].to_numpy()
            highs = data["high"].to_numpy()
            lows = data["low"].to_numpy()
            end = int(leg["end_idx"])
            if end >= len(closes) - 2:
                continue
            side = leg["fade_side"]
            entry = float(closes[end])
            entry_idx = end
            atr = float(leg["atr"])
            if side == "SHORT":
                stop = honest_stop(
                    side=side, entry=entry,
                    harvest_high=float(leg["extreme"]),
                    harvest_low=entry - atr,
                    atr=atr, params=p,
                )
            else:
                stop = honest_stop(
                    side=side, entry=entry,
                    harvest_high=entry + atr,
                    harvest_low=float(leg["extreme"]),
                    atr=atr, params=p,
                )
            target = pick_target(leg, entry, side)
            outcome = label_outcome(
                df, side=side, entry_idx=entry_idx, entry=entry,
                stop=stop, target=target, params=p,
            )
            events.append(
                {
                    **leg,
                    "harvest": None,
                    "trigger": {"idx": entry_idx, "side": side, "kind": "LEG_END"},
                    "entry": entry,
                    "entry_idx": entry_idx,
                    "stop": stop,
                    "target": target,
                    **outcome,
                    "strategy": "baseline_fade",
                }
            )
    return events
