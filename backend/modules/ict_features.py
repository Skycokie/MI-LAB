"""
ICT / SMC feature extraction on an arbitrary OHLCV frame.

Used by conditioned Kronos inference so magnets / FVGs / sweeps live on the
*same* price basis as the forecast bars (market_data.fetch_history), not on
Capital/Alpaca-rescaled SMC feed prices.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd


def _atr(highs: np.ndarray, lows: np.ndarray, closes: np.ndarray, period: int = 14) -> np.ndarray:
    n = len(closes)
    tr = np.empty(n, dtype=float)
    tr[0] = highs[0] - lows[0]
    if n > 1:
        prev_c = closes[:-1]
        tr[1:] = np.maximum(
            highs[1:] - lows[1:],
            np.maximum(np.abs(highs[1:] - prev_c), np.abs(lows[1:] - prev_c)),
        )
    s = pd.Series(tr)
    atr = s.rolling(period, min_periods=1).mean().to_numpy(dtype=float)
    fallback = float(np.nanmedian(tr[tr > 0])) if np.any(tr > 0) else 1e-4
    return np.where(np.isfinite(atr) & (atr > 0), atr, fallback)


def _swing_points(
    highs: np.ndarray, lows: np.ndarray, swing_len: int = 3
) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    sh: list[tuple[int, float]] = []
    sl: list[tuple[int, float]] = []
    n = len(highs)
    for i in range(swing_len, n - swing_len):
        window_h = highs[i - swing_len : i + swing_len + 1]
        window_l = lows[i - swing_len : i + swing_len + 1]
        if highs[i] >= window_h.max():
            sh.append((i, float(highs[i])))
        if lows[i] <= window_l.min():
            sl.append((i, float(lows[i])))
    return sh, sl


def compute_ict_features(
    df: pd.DataFrame,
    *,
    swing_len: int = 3,
    min_atr_mult: float = 0.15,
    sweep_lookback: int = 12,
) -> dict[str, Any]:
    """
    Build per-bar ICT features + a current-state summary for trajectory scoring.

    `df` must have lowercase open/high/low/close (+ optional volume) and a
    DatetimeIndex. Returns:
      - bars: list of per-bar dicts aligned with df
      - state: summary used by kronos_conditioned (magnet, invalidation, trend)
    """
    need = ["open", "high", "low", "close"]
    work = df.dropna(subset=need).copy()
    if len(work) < 40:
        raise ValueError(f"Need ≥40 bars for ICT features, got {len(work)}")

    opens = work["open"].to_numpy(dtype=float)
    highs = work["high"].to_numpy(dtype=float)
    lows = work["low"].to_numpy(dtype=float)
    closes = work["close"].to_numpy(dtype=float)
    n = len(work)
    atr = _atr(highs, lows, closes)
    current = float(closes[-1])
    current_atr = float(atr[-1])

    # ── FVGs (3-candle BISI / SIBI) ──────────────────────────────────────────
    fvgs: list[dict[str, Any]] = []
    for i in range(1, n - 1):
        # Bullish FVG: high[i-1] < low[i+1]
        if highs[i - 1] < lows[i + 1]:
            bottom, top = float(highs[i - 1]), float(lows[i + 1])
            size = top - bottom
            if size < min_atr_mult * atr[i]:
                continue
            # Mitigation check on subsequent closes
            fill = 0.0
            status = "OPEN"
            for j in range(i + 2, n):
                if lows[j] <= top:
                    penetrated = min(top, max(bottom, top - (top - max(lows[j], bottom))))
                    fill = max(fill, (top - penetrated) / size if size else 0)
                if lows[j] <= bottom:
                    status = "MITIGATED"
                    fill = 1.0
                    break
            if status != "MITIGATED" and fill > 0:
                status = "PARTIAL"
            fvgs.append(
                {
                    "type": "BULLISH",
                    "label": "BISI",
                    "idx": i,
                    "top": top,
                    "bottom": bottom,
                    "ce": (top + bottom) / 2.0,
                    "size": size,
                    "status": status,
                    "fill_pct": round(fill * 100, 1),
                }
            )
        # Bearish FVG: low[i-1] > high[i+1]
        if lows[i - 1] > highs[i + 1]:
            top, bottom = float(lows[i - 1]), float(highs[i + 1])
            size = top - bottom
            if size < min_atr_mult * atr[i]:
                continue
            fill = 0.0
            status = "OPEN"
            for j in range(i + 2, n):
                if highs[j] >= bottom:
                    penetrated = max(bottom, min(top, bottom + (min(highs[j], top) - bottom)))
                    fill = max(fill, (penetrated - bottom) / size if size else 0)
                if highs[j] >= top:
                    status = "MITIGATED"
                    fill = 1.0
                    break
            if status != "MITIGATED" and fill > 0:
                status = "PARTIAL"
            fvgs.append(
                {
                    "type": "BEARISH",
                    "label": "SIBI",
                    "idx": i,
                    "top": top,
                    "bottom": bottom,
                    "ce": (top + bottom) / 2.0,
                    "size": size,
                    "status": status,
                    "fill_pct": round(fill * 100, 1),
                }
            )

    # ── Swings, structure, sweeps ────────────────────────────────────────────
    swing_highs, swing_lows = _swing_points(highs, lows, swing_len)
    trend = "NEUTRAL"
    structure: list[dict[str, Any]] = []
    sweeps: list[dict[str, Any]] = []
    last_sh: tuple[int, float] | None = None
    last_sl: tuple[int, float] | None = None

    # Walk chronologically through swings
    events: list[tuple[int, str, float]] = []
    for idx, px in swing_highs:
        events.append((idx, "SH", px))
    for idx, px in swing_lows:
        events.append((idx, "SL", px))
    events.sort(key=lambda e: e[0])

    for idx, kind, px in events:
        if kind == "SH":
            if last_sh is not None and px > last_sh[1]:
                ev = "CHOCH_BULL" if trend == "BEARISH" else "BOS_BULL"
                if trend != "BULLISH":
                    trend = "BULLISH"
                structure.append({"type": ev, "idx": idx, "level": px})
            # BSL sweep: wick above prior SH, close back below
            if last_sh is not None:
                for j in range(last_sh[0] + 1, min(idx + 1, n)):
                    if highs[j] > last_sh[1] and closes[j] < last_sh[1]:
                        sweeps.append(
                            {
                                "type": "BEARISH_SWEEP",
                                "label": "BSL Sweep",
                                "idx": j,
                                "level": last_sh[1],
                                "wick": float(highs[j]),
                            }
                        )
                        break
            last_sh = (idx, px)
        else:
            if last_sl is not None and px < last_sl[1]:
                ev = "CHOCH_BEAR" if trend == "BULLISH" else "BOS_BEAR"
                if trend != "BEARISH":
                    trend = "BEARISH"
                structure.append({"type": ev, "idx": idx, "level": px})
            if last_sl is not None:
                for j in range(last_sl[0] + 1, min(idx + 1, n)):
                    if lows[j] < last_sl[1] and closes[j] > last_sl[1]:
                        sweeps.append(
                            {
                                "type": "BULLISH_SWEEP",
                                "label": "SSL Sweep",
                                "idx": j,
                                "level": last_sl[1],
                                "wick": float(lows[j]),
                            }
                        )
                        break
            last_sl = (idx, px)

    # ── Liquidity magnets (nearest BSL / SSL) ────────────────────────────────
    bsl_levels = sorted(
        [px for _, px in swing_highs if px >= current],
        key=lambda p: p - current,
    )
    ssl_levels = sorted(
        [px for _, px in swing_lows if px <= current],
        key=lambda p: current - p,
    )
    magnet_bsl = bsl_levels[0] if bsl_levels else None
    magnet_ssl = ssl_levels[0] if ssl_levels else None

    # Active FVG nearest to price (CE)
    active = [f for f in fvgs if f["status"] in ("OPEN", "PARTIAL")]
    nearest_fvg: dict[str, Any] | None = None
    if active:
        nearest_fvg = min(active, key=lambda f: abs(f["ce"] - current))

    # Recent sweep in lookback window
    recent_sweep = None
    for sw in reversed(sweeps):
        if n - 1 - sw["idx"] <= sweep_lookback:
            recent_sweep = sw
            break

    # Per-bar feature frame
    bars: list[dict[str, Any]] = []
    for i in range(n):
        dist_bsl = (magnet_bsl - closes[i]) / atr[i] if magnet_bsl else None
        dist_ssl = (closes[i] - magnet_ssl) / atr[i] if magnet_ssl else None
        dist_fvg = (
            (nearest_fvg["ce"] - closes[i]) / atr[i] if nearest_fvg else None
        )
        bars.append(
            {
                "idx": i,
                "close": float(closes[i]),
                "atr": float(atr[i]),
                "dist_bsl_atr": round(dist_bsl, 4) if dist_bsl is not None else None,
                "dist_ssl_atr": round(dist_ssl, 4) if dist_ssl is not None else None,
                "dist_fvg_ce_atr": round(dist_fvg, 4) if dist_fvg is not None else None,
                "trend": trend,  # final trend applied to all for simplicity of scoring
            }
        )

    # Scoring state: choose a magnet the conditioned model should prefer.
    # Prefer recent sweep reclaim target; else nearest liquidity in trend direction.
    target: float | None = None
    invalidation: float | None = None
    bias = trend
    if recent_sweep:
        if recent_sweep["type"] == "BULLISH_SWEEP":
            # SSL swept → look for continuation up toward BSL / FVG CE above
            bias = "BULLISH"
            target = magnet_bsl or (nearest_fvg["ce"] if nearest_fvg and nearest_fvg["type"] == "BULLISH" else None)
            invalidation = float(recent_sweep["wick"])
        else:
            bias = "BEARISH"
            target = magnet_ssl or (nearest_fvg["ce"] if nearest_fvg and nearest_fvg["type"] == "BEARISH" else None)
            invalidation = float(recent_sweep["wick"])
    elif bias == "BULLISH":
        target = magnet_bsl or (nearest_fvg["ce"] if nearest_fvg else None)
        invalidation = magnet_ssl
    elif bias == "BEARISH":
        target = magnet_ssl or (nearest_fvg["ce"] if nearest_fvg else None)
        invalidation = magnet_bsl
    else:
        # Neutral: nearest magnet either side
        candidates = []
        if magnet_bsl is not None:
            candidates.append(("BULLISH", magnet_bsl, magnet_ssl))
        if magnet_ssl is not None:
            candidates.append(("BEARISH", magnet_ssl, magnet_bsl))
        if candidates:
            side, tgt, inv = min(candidates, key=lambda c: abs(c[1] - current))
            bias, target, invalidation = side, tgt, inv

    state: dict[str, Any] = {
        "trend": trend,
        "bias": bias,
        "current_price": current,
        "atr": current_atr,
        "target": target,
        "invalidation": invalidation,
        "magnet_bsl": magnet_bsl,
        "magnet_ssl": magnet_ssl,
        "nearest_fvg": (
            {
                "type": nearest_fvg["type"],
                "ce": nearest_fvg["ce"],
                "top": nearest_fvg["top"],
                "bottom": nearest_fvg["bottom"],
                "status": nearest_fvg["status"],
            }
            if nearest_fvg
            else None
        ),
        "recent_sweep": recent_sweep,
        "active_fvg_count": len(active),
        "structure_tail": structure[-5:],
        "markers": _markers_for_chart(fvgs, sweeps, swing_highs, swing_lows, n),
    }
    return {"bars": bars, "state": state, "fvgs": fvgs[-20:], "sweeps": sweeps[-10:]}


def _markers_for_chart(
    fvgs: list[dict[str, Any]],
    sweeps: list[dict[str, Any]],
    swing_highs: list[tuple[int, float]],
    swing_lows: list[tuple[int, float]],
    n: int,
) -> list[dict[str, Any]]:
    """Compact ICT markers keyed by bar index (frontend maps via time)."""
    out: list[dict[str, Any]] = []
    for sw in sweeps[-12:]:
        out.append(
            {
                "idx": sw["idx"],
                "kind": "sweep",
                "label": sw["label"],
                "side": "bear" if sw["type"] == "BEARISH_SWEEP" else "bull",
                "level": sw["level"],
            }
        )
    for f in fvgs:
        if f["status"] not in ("OPEN", "PARTIAL"):
            continue
        if n - 1 - f["idx"] > 80:
            continue
        out.append(
            {
                "idx": f["idx"],
                "kind": "fvg",
                "label": f["label"],
                "side": "bull" if f["type"] == "BULLISH" else "bear",
                "level": f["ce"],
                "top": f["top"],
                "bottom": f["bottom"],
            }
        )
    return out


def score_trajectory(
    closes: np.ndarray,
    state: dict[str, Any],
) -> dict[str, Any]:
    """
    Score one forecast close-path against the ICT state.

    Higher is better. Components:
      + hit target before invalidation
      + finish on the bias side of the start
      - close beyond invalidation
      - finish against HTF/bias
    """
    if closes is None or len(closes) == 0:
        return {"score": -10.0, "hit_target": False, "hit_invalidation": False}

    target = state.get("target")
    invalidation = state.get("invalidation")
    bias = state.get("bias") or "NEUTRAL"
    atr = float(state.get("atr") or 1.0) or 1.0
    start = float(state.get("current_price") or closes[0])

    hit_target = False
    hit_invalidation = False
    bars_to_target: int | None = None
    bars_to_inv: int | None = None

    for i, c in enumerate(closes):
        c = float(c)
        if target is not None and not hit_target:
            if bias == "BULLISH" and c >= float(target):
                hit_target = True
                bars_to_target = i + 1
            elif bias == "BEARISH" and c <= float(target):
                hit_target = True
                bars_to_target = i + 1
            elif bias == "NEUTRAL" and abs(c - float(target)) <= 0.15 * atr:
                hit_target = True
                bars_to_target = i + 1
        if invalidation is not None and not hit_invalidation:
            if bias == "BULLISH" and c <= float(invalidation):
                hit_invalidation = True
                bars_to_inv = i + 1
            elif bias == "BEARISH" and c >= float(invalidation):
                hit_invalidation = True
                bars_to_inv = i + 1

        # If both hit, order matters: target-first wins.
        if hit_target and hit_invalidation:
            break

    score = 0.0
    if hit_target and (bars_to_inv is None or (bars_to_target is not None and bars_to_target < bars_to_inv)):
        score += 3.0
        # Faster hits score slightly higher.
        if bars_to_target is not None:
            score += max(0.0, 1.0 - bars_to_target / max(len(closes), 1))
    if hit_invalidation and (bars_to_target is None or (bars_to_inv is not None and bars_to_inv <= (bars_to_target or 10**9))):
        score -= 3.0

    end = float(closes[-1])
    move = (end - start) / atr
    if bias == "BULLISH":
        score += float(np.clip(move, -2.0, 2.0))
    elif bias == "BEARISH":
        score += float(np.clip(-move, -2.0, 2.0))
    else:
        # Prefer smaller drift when no bias.
        score -= 0.25 * abs(move)

    return {
        "score": round(score, 4),
        "hit_target": hit_target,
        "hit_invalidation": hit_invalidation,
        "bars_to_target": bars_to_target,
        "bars_to_invalidation": bars_to_inv,
        "end_move_atr": round(move, 4),
    }
