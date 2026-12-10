"""
ICT-conditioned Kronos forecast (inference-time, no fine-tuning).

Samples N autoregressive trajectories (kept separate — unlike the vendored
mean-pool), scores each against ICT magnets/invalidation from ict_features,
and returns a softmax-weighted median path as the conditioned forecast.
"""

from __future__ import annotations

from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Any

import numpy as np
import pandas as pd

try:
    import torch
except ImportError:  # optional Kronos deps; endpoints fail at call time
    torch = None  # type: ignore[assignment]

from modules import disk_cache, ict_features, kronos_forecast, kronos_tokens, market_data
from modules.volume_profile import resolve_symbol

_CACHE_TTL_SEC = 90
_DEFAULT_N = 16
# Tuned after the first eval gate: flatter weights + cap + 50/50 blend with
# the baseline mean kept the magnet hit-rate lift while cutting the MAE
# penalty from aggressive weighted-median pulling.
_SOFTMAX_TEMP = 2.5
_WEIGHT_CAP = 0.25
_BLEND_COND = 0.5
_CLIP = 5.0


def _cap_weights(weights: np.ndarray, cap: float = _WEIGHT_CAP) -> np.ndarray:
    """Cap any single trajectory's weight, renormalize (two passes)."""
    w = weights.astype(np.float64).copy()
    for _ in range(2):
        w = np.minimum(w, cap)
        s = w.sum()
        if s <= 0:
            return np.full_like(w, 1.0 / len(w))
        w = w / s
    return w


def _sample_from_logits(logits, temperature=1.0, top_k=0, top_p=0.9):
    """Vendor sampling helper (path ensured by caller via _get_predictor)."""
    kronos_forecast._ensure_kronos_on_path()
    from model.kronos import sample_from_logits  # type: ignore

    return sample_from_logits(
        logits, temperature=temperature, top_k=top_k, top_p=top_p, sample_logits=True
    )


def _sample_trajectories(
    predictor: Any,
    x_norm: np.ndarray,
    x_stamp: np.ndarray,
    y_stamp: np.ndarray,
    pred_len: int,
    n: int,
    T: float = 1.0,
    top_p: float = 0.9,
) -> np.ndarray:
    """
    Autoregressive sampling returning shape [n, pred_len, 6] in *normalized* space.
    Caller denormalizes. Must hold the inference lock.
    """
    device = predictor.device
    tokenizer = predictor.tokenizer
    model = predictor.model
    max_context = predictor.max_context

    x = torch.from_numpy(x_norm.astype(np.float32)).unsqueeze(0).to(device)  # [1,T,6]
    x = torch.clip(x, -_CLIP, _CLIP)
    x = x.repeat(n, 1, 1)  # [n,T,6]
    x_stamp_t = torch.from_numpy(x_stamp.astype(np.float32)).unsqueeze(0).repeat(n, 1, 1).to(device)
    y_stamp_t = torch.from_numpy(y_stamp.astype(np.float32)).unsqueeze(0).repeat(n, 1, 1).to(device)

    with torch.no_grad():
        x_token = tokenizer.encode(x, half=True)
        initial_seq_len = x.size(1)
        batch_size = x_token[0].size(0)
        total_seq_len = initial_seq_len + pred_len
        full_stamp = torch.cat([x_stamp_t, y_stamp_t], dim=1)

        generated_pre = x_token[0].new_empty(batch_size, pred_len)
        generated_post = x_token[1].new_empty(batch_size, pred_len)

        pre_buffer = x_token[0].new_zeros(batch_size, max_context)
        post_buffer = x_token[1].new_zeros(batch_size, max_context)
        buffer_len = min(initial_seq_len, max_context)
        if buffer_len > 0:
            start_idx = max(0, initial_seq_len - max_context)
            pre_buffer[:, :buffer_len] = x_token[0][:, start_idx : start_idx + buffer_len]
            post_buffer[:, :buffer_len] = x_token[1][:, start_idx : start_idx + buffer_len]

        for i in range(pred_len):
            current_seq_len = initial_seq_len + i
            window_len = min(current_seq_len, max_context)
            if current_seq_len <= max_context:
                input_tokens = [pre_buffer[:, :window_len], post_buffer[:, :window_len]]
            else:
                input_tokens = [pre_buffer, post_buffer]

            context_end = current_seq_len
            context_start = max(0, context_end - max_context)
            current_stamp = full_stamp[:, context_start:context_end, :].contiguous()

            s1_logits, context = model.decode_s1(input_tokens[0], input_tokens[1], current_stamp)
            s1_logits = s1_logits[:, -1, :]
            sample_pre = _sample_from_logits(s1_logits, temperature=T, top_k=0, top_p=top_p)

            s2_logits = model.decode_s2(context, sample_pre)
            s2_logits = s2_logits[:, -1, :]
            sample_post = _sample_from_logits(s2_logits, temperature=T, top_k=0, top_p=top_p)

            generated_pre[:, i] = sample_pre.squeeze(-1)
            generated_post[:, i] = sample_post.squeeze(-1)

            if current_seq_len < max_context:
                pre_buffer[:, current_seq_len] = sample_pre.squeeze(-1)
                post_buffer[:, current_seq_len] = sample_post.squeeze(-1)
            else:
                pre_buffer.copy_(torch.roll(pre_buffer, shifts=-1, dims=1))
                post_buffer.copy_(torch.roll(post_buffer, shifts=-1, dims=1))
                pre_buffer[:, -1] = sample_pre.squeeze(-1)
                post_buffer[:, -1] = sample_post.squeeze(-1)

        full_pre = torch.cat([x_token[0], generated_pre], dim=1)
        full_post = torch.cat([x_token[1], generated_post], dim=1)
        context_start = max(0, total_seq_len - max_context)
        input_tokens = [
            full_pre[:, context_start:total_seq_len].contiguous(),
            full_post[:, context_start:total_seq_len].contiguous(),
        ]
        z = tokenizer.decode(input_tokens, half=True)  # [n, total, 6]
        preds = z[:, -pred_len:, :].detach().cpu().numpy()
    return preds


def _weighted_median(paths: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """paths [N,T,F], weights [N] → [T,F] weighted median along N."""
    n, t, f = paths.shape
    out = np.empty((t, f), dtype=np.float64)
    order = np.argsort(paths, axis=0)  # [N,T,F]
    # Cumulative weights along sorted axis for each (t,f)
    for ti in range(t):
        for fi in range(f):
            idx = order[:, ti, fi]
            sorted_vals = paths[idx, ti, fi]
            sorted_w = weights[idx]
            cdf = np.cumsum(sorted_w)
            cutoff = 0.5 * sorted_w.sum()
            j = int(np.searchsorted(cdf, cutoff, side="left"))
            j = min(j, n - 1)
            out[ti, fi] = sorted_vals[j]
    return out


def forecast_conditioned(
    symbol: str,
    interval: str = "5m",
    lookback: int = 256,
    pred_len: int = 24,
    n_traj: int = _DEFAULT_N,
    force: bool = False,
) -> dict[str, Any]:
    """
    Baseline Kronos path + ICT-conditioned path from N scored trajectories.
    """
    display = symbol.upper().strip()
    interval = interval.strip().lower()
    if interval not in kronos_forecast._INTERVAL_MINUTES:
        raise ValueError(
            f"Unsupported interval '{interval}'. Use one of: "
            f"{sorted(kronos_forecast._INTERVAL_MINUTES)}"
        )
    lookback = max(32, min(int(lookback), kronos_forecast._MAX_LOOKBACK))
    pred_len = max(1, min(int(pred_len), 128))
    n_traj = max(4, min(int(n_traj), 32))
    minutes = kronos_forecast._INTERVAL_MINUTES[interval]

    ok, err = kronos_forecast.kronos_available()
    if not ok:
        return {
            "available": False,
            "reason": "KRONOS_NOT_INSTALLED",
            "ticker": display,
            "message": err,
            "model": kronos_forecast._MODEL_NAME,
        }

    yahoo_symbol, proxy_note = resolve_symbol(display)
    provider_tag = (
        f"a{int(market_data.alpaca_configured())}"
        f"h{int(market_data.htx_configured())}"
    )
    # v2: bars come from the live ICT chain (Capital → Alpaca IEX → forecast
    # chain), same basis as the SMC chart and the token novelty chart.
    # v3: softened weighting (temp 2.5, cap 0.25, 50/50 baseline blend).
    cache_key = (
        f"forecast:ict:v3:{provider_tag}:{yahoo_symbol}:"
        f"{interval}:{lookback}:{pred_len}:{n_traj}"
    )
    if not force:
        cached = disk_cache.get(cache_key)
        if isinstance(cached, dict) and cached.get("available") is True:
            return cached

    if kronos_forecast._predictor is None:
        if kronos_forecast._predictor_error is not None:
            return {
                "available": False,
                "reason": "KRONOS_LOAD_FAILED",
                "ticker": display,
                "yahoo_symbol": yahoo_symbol,
                "proxy_note": proxy_note,
                "message": kronos_forecast._predictor_error,
                "model": kronos_forecast._MODEL_NAME,
            }
        kronos_forecast.warmup_in_background()
        return kronos_forecast._model_loading_payload(display, yahoo_symbol, proxy_note)

    # Same live bars as the ICT chart + token chart (Capital first).
    hist, source, live_note = kronos_tokens._fetch_live_bars(
        display, yahoo_symbol, interval, lookback
    )
    if live_note:
        proxy_note = live_note
    need = ["open", "high", "low", "close"]
    working = hist.dropna(subset=need).copy()
    working["volume"] = working["volume"].fillna(0.0)
    working["amount"] = working["volume"] * working[need].mean(axis=1)
    if len(working) < lookback:
        lookback = len(working)
    if lookback < 32:
        raise ValueError(
            f"Not enough bars for conditioned forecast ({len(working)} < 32)."
        )
    x_df = working.iloc[-lookback:][
        ["open", "high", "low", "close", "volume", "amount"]
    ].copy()

    # ICT features on the same frame.
    ict = ict_features.compute_ict_features(x_df)
    state = ict["state"]

    kronos_forecast._ensure_kronos_on_path()
    from model.kronos import calc_time_stamps  # type: ignore

    x_timestamp = pd.Series(pd.to_datetime(x_df.index))
    last_ts = x_timestamp.iloc[-1]
    y_timestamp = pd.Series(kronos_forecast._future_index(last_ts, pred_len, minutes))
    x_stamp = calc_time_stamps(x_timestamp).values.astype(np.float32)
    y_stamp = calc_time_stamps(y_timestamp).values.astype(np.float32)

    x_raw = x_df.values.astype(np.float32)
    x_mean = np.mean(x_raw, axis=0)
    x_std = np.std(x_raw, axis=0)
    x_norm = np.clip((x_raw - x_mean) / (x_std + 1e-5), -_CLIP, _CLIP)

    if kronos_forecast._entry_scan_running():
        return kronos_forecast._scanner_busy_payload(
            display, yahoo_symbol, proxy_note
        )

    if not kronos_forecast._inference_lock.acquire(blocking=False):
        return kronos_forecast._busy_payload(display, yahoo_symbol, proxy_note)

    lock_gen = kronos_forecast._begin_inference()
    lock_held = True
    try:
        predictor = kronos_forecast._get_predictor()

        def _run():
            return _sample_trajectories(
                predictor, x_norm, x_stamp, y_stamp, pred_len, n_traj
            )

        fut = kronos_forecast._infer_pool.submit(_run)
        try:
            preds_norm = fut.result(timeout=kronos_forecast._INFERENCE_TIMEOUT_SEC)
        except FuturesTimeout:
            lock_held = False
            kronos_forecast._arm_timeout_release(fut, lock_gen)
            kronos_forecast._reset_infer_pool()
            with kronos_forecast._predictor_lock:
                kronos_forecast._predictor = None
            kronos_forecast._release_inference(lock_gen, reason="timeout-abandon")
            kronos_forecast.warmup_in_background()
            return {
                "available": False,
                "reason": "KRONOS_TIMEOUT",
                "ticker": display,
                "yahoo_symbol": yahoo_symbol,
                "proxy_note": proxy_note,
                "message": (
                    f"Predicția condiționată a depășit "
                    f"{kronos_forecast._INFERENCE_TIMEOUT_SEC:.0f}s."
                ),
                "model": kronos_forecast._MODEL_NAME,
            }
    except Exception as exc:
        return {
            "available": False,
            "reason": "KRONOS_INFERENCE_FAILED",
            "ticker": display,
            "yahoo_symbol": yahoo_symbol,
            "proxy_note": proxy_note,
            "message": str(exc),
            "model": kronos_forecast._MODEL_NAME,
        }
    finally:
        if lock_held:
            kronos_forecast._release_inference(lock_gen, reason="done")

    # Denormalize: [N, pred_len, 6]
    preds = preds_norm * (x_std + 1e-5) + x_mean
    closes = preds[:, :, 3]  # close channel

    scores = []
    for i in range(n_traj):
        sc = ict_features.score_trajectory(closes[i], state)
        scores.append(sc)

    raw_scores = np.array([s["score"] for s in scores], dtype=np.float64)
    # Softmax weights — flattened + capped so one lucky trajectory cannot
    # drag the whole path (first eval showed MAE blow-up from that).
    shifted = (raw_scores - raw_scores.max()) / _SOFTMAX_TEMP
    weights = np.exp(shifted)
    weights = weights / weights.sum()
    weights = _cap_weights(weights)

    weighted_path = _weighted_median(preds, weights)
    # Baseline = unweighted mean (matches vendor sample_count>1 behaviour roughly)
    baseline = preds.mean(axis=0)
    # Blend: keep part of the magnet pull, part of the model's own centre.
    conditioned = _BLEND_COND * weighted_path + (1.0 - _BLEND_COND) * baseline
    p25 = np.percentile(preds, 25, axis=0)
    p75 = np.percentile(preds, 75, axis=0)

    def _path_to_candles(arr: np.ndarray) -> list[dict[str, Any]]:
        out = []
        for i, ts in enumerate(y_timestamp):
            out.append(
                {
                    "time": kronos_forecast._bar_unix(pd.Timestamp(ts)),
                    "open": round(float(arr[i, 0]), 6),
                    "high": round(float(arr[i, 1]), 6),
                    "low": round(float(arr[i, 2]), 6),
                    "close": round(float(arr[i, 3]), 6),
                    "volume": round(float(max(0.0, arr[i, 4])), 2),
                }
            )
        return out

    hist_tail = min(120, lookback)
    hist_slice = x_df.iloc[-hist_tail:]
    delayed = source == "yahoo"
    label = {
        **kronos_forecast._SOURCE_LABEL,
        "capital": "Capital",
        "alpaca_iex": "Alpaca IEX",
        "alpaca_iex_rest": "Alpaca IEX (REST)",
    }.get(source, source)

    confluence = float(weights.max())  # concentration of best trajectory
    mean_score = float(raw_scores.mean())
    hit_rate = float(np.mean([1.0 if s["hit_target"] else 0.0 for s in scores]))

    payload: dict[str, Any] = {
        "available": True,
        "conditioned": True,
        "ticker": display,
        "yahoo_symbol": yahoo_symbol,
        "proxy_note": proxy_note if delayed else None,
        "interval": interval,
        "lookback": lookback,
        "pred_len": pred_len,
        "n_traj": n_traj,
        "model": kronos_forecast._MODEL_NAME,
        "tokenizer": kronos_forecast._TOKENIZER_NAME,
        "delayed": delayed,
        "source": f"{source}+kronos-mini+ict",
        "generated_at": __import__("time").time(),
        "disclaimer": (
            "Predicție condiționată ICT — experimentală, nu e sfat de investiții. "
            f"N={n_traj} traiectorii ponderate pe magneți SMC/FVG"
            + (f" · feed {label}." if not delayed else " · Yahoo delayed ~15m.")
        ),
        "history": kronos_forecast._candles_from_df(hist_slice),
        "forecast": _path_to_candles(baseline),  # baseline for compatibility
        "forecast_conditioned": _path_to_candles(conditioned),
        "band_p25": _path_to_candles(p25),
        "band_p75": _path_to_candles(p75),
        "ict_state": {
            "bias": state.get("bias"),
            "trend": state.get("trend"),
            "target": state.get("target"),
            "invalidation": state.get("invalidation"),
            "magnet_bsl": state.get("magnet_bsl"),
            "magnet_ssl": state.get("magnet_ssl"),
            "nearest_fvg": state.get("nearest_fvg"),
            "recent_sweep": state.get("recent_sweep"),
            "atr": state.get("atr"),
            "markers": state.get("markers"),
        },
        "confluence": {
            "score_mean": round(mean_score, 4),
            "score_max": round(float(raw_scores.max()), 4),
            "hit_rate": round(hit_rate, 4),
            "weight_concentration": round(confluence, 4),
            "traj_scores": [round(float(s), 4) for s in raw_scores.tolist()],
        },
    }
    disk_cache.set(cache_key, payload, _CACHE_TTL_SEC)
    return payload
