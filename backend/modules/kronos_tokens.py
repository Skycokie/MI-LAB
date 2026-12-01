"""
Kronos tokenizer diagnostics: per-bar s1/s2 token IDs + novelty/regime series.

Novelty combines reconstruction error (how poorly the BSQ codebook represents
the bar) with discrete token changes (regime flips). Used by the third
Forecast Board chart and as a diagnostic before conditioned inference.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

try:
    import torch
except ImportError:  # optional Kronos deps; endpoints fail at call time
    torch = None  # type: ignore[assignment]

from modules import capital_data, disk_cache, ict_features, kronos_forecast, market_data
from modules.volume_profile import resolve_symbol

_CACHE_TTL_SEC = 60
_CLIP = 5.0
_FEATURE_COLS = ["open", "high", "low", "close", "volume", "amount"]
# Weights for reconstruction error: close + range matter most for ICT.
_ERR_WEIGHTS = np.array([0.5, 0.8, 0.8, 1.5, 0.3, 0.2], dtype=np.float64)


def _fetch_live_bars(
    display: str, yahoo_symbol: str, interval: str, lookback: int
) -> tuple[pd.DataFrame, str, str | None]:
    """
    Bars from the same live chain as the ICT/SMC chart:
      1) Capital CFD (indices / FX / gold / oil — live mid)
      2) Alpaca IEX index proxy merged over Yahoo (US indices, WS live edge)
      3) Forecast chain (HTX crypto / Alpaca equities / Yahoo fallback)
    Returns (lowercase OHLCV df, source, note).
    """
    # 1) Capital
    try:
        if capital_data.capital_epic(display) and capital_data.capital_configured():
            pack = capital_data.fetch_capital_bars(display, interval)
            if pack is not None:
                raw, meta = pack
                df = raw.rename(
                    columns={
                        "Open": "open", "High": "high", "Low": "low",
                        "Close": "close", "Volume": "volume",
                    }
                )
                if "volume" not in df.columns:
                    df["volume"] = 0.0
                df = df[["open", "high", "low", "close", "volume"]].copy()
                if len(df) >= 32:
                    if df.index.tz is None:
                        df.index = df.index.tz_localize("UTC")
                    return df.tail(lookback), "capital", str(meta.get("note") or "")
    except Exception:  # noqa: BLE001 - live feed must never break tokens
        pass

    # 2) Alpaca index proxy
    try:
        if market_data.alpaca_index_proxy(display) and market_data.alpaca_configured():
            pack = market_data.fetch_alpaca_index_bars(display, yahoo_symbol, interval)
            if pack is not None:
                raw, meta = pack
                df = raw.rename(
                    columns={
                        "Open": "open", "High": "high", "Low": "low",
                        "Close": "close", "Volume": "volume",
                    }
                )
                if "volume" not in df.columns:
                    df["volume"] = 0.0
                df = df[["open", "high", "low", "close", "volume"]].copy()
                if len(df) >= 32:
                    if df.index.tz is None:
                        df.index = df.index.tz_localize("UTC")
                    src = "alpaca_iex" if meta.get("live_stream") else "alpaca_iex_rest"
                    return df.tail(lookback), src, str(meta.get("note") or "")
    except Exception:  # noqa: BLE001
        pass

    # 3) Forecast provider chain
    hist, source = market_data.fetch_history(display, yahoo_symbol, interval, lookback)
    return hist, source, None


def _prepare_features(df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (x_norm [T,6], mean[6], std[6]) matching KronosPredictor.predict."""
    work = df.copy()
    need = ["open", "high", "low", "close"]
    work = work.dropna(subset=need)
    work["volume"] = work["volume"].fillna(0.0) if "volume" in work.columns else 0.0
    if "amount" not in work.columns:
        work["amount"] = work["volume"] * work[need].mean(axis=1)
    work["amount"] = work["amount"].fillna(0.0)
    x = work[_FEATURE_COLS].to_numpy(dtype=np.float32)
    mean = np.mean(x, axis=0)
    std = np.std(x, axis=0)
    x_norm = (x - mean) / (std + 1e-5)
    x_norm = np.clip(x_norm, -_CLIP, _CLIP)
    return x_norm, mean, std


def _rolling_z(series: np.ndarray, window: int = 48) -> np.ndarray:
    s = pd.Series(series)
    mu = s.rolling(window, min_periods=max(8, window // 4)).mean()
    sd = s.rolling(window, min_periods=max(8, window // 4)).std().replace(0, np.nan)
    z = ((s - mu) / sd).fillna(0.0).to_numpy(dtype=np.float64)
    return np.clip(z, -5.0, 5.0)


def _encode_decode(x_norm: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Run KronosTokenizer.encode/decode under the shared inference lock.
    Returns (s1_ids[T], s2_ids[T], recon_err[T]).
    """
    predictor = kronos_forecast._get_predictor()
    device = predictor.device
    tokenizer = predictor.tokenizer

    x_t = torch.from_numpy(x_norm.astype(np.float32)).unsqueeze(0).to(device)  # [1,T,6]

    if not kronos_forecast._inference_lock.acquire(blocking=False):
        raise RuntimeError("MODEL_BUSY")
    try:
        with torch.no_grad():
            z_indices = tokenizer.encode(x_t, half=True)
            # half=True → list/tuple of (s1, s2), each [B, T]
            s1 = z_indices[0].squeeze(0).detach().cpu().numpy().astype(np.int64)
            s2 = z_indices[1].squeeze(0).detach().cpu().numpy().astype(np.int64)
            recon = tokenizer.decode([z_indices[0], z_indices[1]], half=True)
            recon_np = recon.squeeze(0).detach().cpu().numpy().astype(np.float64)
    finally:
        kronos_forecast._inference_lock.release()

    diff = np.abs(x_norm.astype(np.float64) - recon_np)
    # Weighted mean absolute error across features.
    w = _ERR_WEIGHTS / _ERR_WEIGHTS.sum()
    recon_err = (diff * w).sum(axis=1)
    return s1, s2, recon_err


def compute_token_series(
    symbol: str,
    interval: str = "5m",
    lookback: int = 256,
    force: bool = False,
) -> dict[str, Any]:
    """
    Per-bar Kronos token IDs + novelty series for `symbol`.
    Uses the same OHLCV provider chain as Kronos Forecast.
    """
    display = symbol.upper().strip()
    interval = interval.strip().lower()
    if interval not in kronos_forecast._INTERVAL_MINUTES:
        raise ValueError(
            f"Unsupported interval '{interval}'. Use one of: "
            f"{sorted(kronos_forecast._INTERVAL_MINUTES)}"
        )
    lookback = max(32, min(int(lookback), kronos_forecast._MAX_LOOKBACK))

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
    cache_key = f"forecast_tokens:v2:{provider_tag}:{yahoo_symbol}:{interval}:{lookback}"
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

    hist, source, live_note = _fetch_live_bars(display, yahoo_symbol, interval, lookback)
    if live_note:
        proxy_note = live_note
    need = ["open", "high", "low", "close"]
    working = hist.dropna(subset=need).copy()
    working["volume"] = working["volume"].fillna(0.0)
    if len(working) < lookback:
        lookback = len(working)
    if lookback < 32:
        raise ValueError(
            f"Not enough bars for token series ({len(working)} < 32) on '{yahoo_symbol}'."
        )
    working = working.iloc[-lookback:]

    x_norm, _mean, _std = _prepare_features(working)
    try:
        s1, s2, recon_err = _encode_decode(x_norm)
    except RuntimeError as exc:
        if str(exc) == "MODEL_BUSY":
            return kronos_forecast._busy_payload(display, yahoo_symbol, proxy_note)
        raise

    # Token change flags (either codebook flips).
    change = np.zeros(len(s1), dtype=np.float64)
    if len(s1) > 1:
        change[1:] = ((s1[1:] != s1[:-1]) | (s2[1:] != s2[:-1])).astype(np.float64)

    z_err = _rolling_z(recon_err)
    # Rolling sum of flips → local regime-shift intensity.
    flip_intensity = (
        pd.Series(change).rolling(8, min_periods=1).sum().to_numpy(dtype=np.float64)
    )
    z_flip = _rolling_z(flip_intensity)
    novelty = 0.65 * z_err + 0.35 * z_flip

    bars: list[dict[str, Any]] = []
    times = list(working.index)
    bar_times = [kronos_forecast._bar_unix(pd.Timestamp(ts)) for ts in times]
    for i, ts in enumerate(times):
        bars.append(
            {
                "time": bar_times[i],
                "s1": int(s1[i]),
                "s2": int(s2[i]),
                "recon_err": round(float(recon_err[i]), 6),
                "token_changed": bool(change[i]),
                "novelty": round(float(novelty[i]), 4),
            }
        )

    # ICT markers on the same bars (for chart 3 overlays).
    markers: list[dict[str, Any]] = []
    ict_state: dict[str, Any] | None = None
    try:
        ict = ict_features.compute_ict_features(working)
        ict_state = {
            "bias": ict["state"].get("bias"),
            "trend": ict["state"].get("trend"),
            "target": ict["state"].get("target"),
            "invalidation": ict["state"].get("invalidation"),
            "atr": ict["state"].get("atr"),
        }
        for m in ict["state"].get("markers") or []:
            idx = int(m.get("idx", -1))
            if 0 <= idx < len(bar_times):
                markers.append({**m, "time": bar_times[idx]})
    except Exception:  # noqa: BLE001 - markers are best-effort
        markers = []

    delayed = source == "yahoo"
    payload: dict[str, Any] = {
        "available": True,
        "ticker": display,
        "yahoo_symbol": yahoo_symbol,
        "proxy_note": proxy_note if delayed else None,
        "interval": interval,
        "lookback": lookback,
        "source": source,
        "delayed": delayed,
        "model": kronos_forecast._MODEL_NAME,
        "tokenizer": kronos_forecast._TOKENIZER_NAME,
        "novelty_definition": (
            "0.65×z(recon_err) + 0.35×z(token_flip_intensity); "
            "peaks mark bars the codebook finds surprising / regime-shifting"
        ),
        "bars": bars,
        "markers": markers,
        "ict_state": ict_state,
        "stats": {
            "novelty_mean": round(float(np.mean(novelty)), 4),
            "novelty_p90": round(float(np.percentile(novelty, 90)), 4),
            "token_change_rate": round(float(np.mean(change)), 4),
            "unique_s1": int(len(np.unique(s1))),
            "unique_s2": int(len(np.unique(s2))),
        },
    }
    disk_cache.set(cache_key, payload, _CACHE_TTL_SEC)
    return payload
