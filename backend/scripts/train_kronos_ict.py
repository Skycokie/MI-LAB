"""
Phase 5 (optional): fine-tune Kronos with ICT feature channels.

Only run after scripts/eval_conditioned.py reports go_finetune=true.

Approach (tokenizer frozen):
  1. Build a dataset of (OHLCV window, ICT feature matrix, next-bar targets)
     from market_data.fetch_history + ict_features.compute_ict_features.
  2. Extend the Kronos embedding input from d_in=6 to d_in=6+k by adding a
     small Linear adapter in front of the frozen tokenizer embed, OR train a
     side conditioning embedding added next to time_emb.
  3. Save checkpoints under backend/data/kronos_ict/ — never overwrite HF weights.

This script ships a dry-run dataset builder + a training skeleton. Full GPU
training is expected to be slow/impractical on CPU; use --dry-run to validate
the pipeline without backprop.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from modules import ict_features, market_data  # noqa: E402
from modules.volume_profile import resolve_symbol  # noqa: E402

_OUT = ROOT / "data" / "kronos_ict"
_FEATURE_KEYS = [
    "dist_bsl_atr",
    "dist_ssl_atr",
    "dist_fvg_ce_atr",
]


def _ict_matrix(df: pd.DataFrame) -> np.ndarray:
    pack = ict_features.compute_ict_features(df)
    bars = pack["bars"]
    mat = np.zeros((len(bars), len(_FEATURE_KEYS) + 1), dtype=np.float32)
    bias_map = {"BULLISH": 1.0, "BEARISH": -1.0, "NEUTRAL": 0.0}
    for i, b in enumerate(bars):
        for j, k in enumerate(_FEATURE_KEYS):
            v = b.get(k)
            mat[i, j] = float(v) if v is not None else 0.0
        mat[i, -1] = bias_map.get(str(b.get("trend") or "NEUTRAL"), 0.0)
    # Clip extreme ATR distances.
    mat[:, :3] = np.clip(mat[:, :3], -10.0, 10.0)
    return mat


def build_dataset(
    symbols: list[str],
    interval: str,
    lookback: int,
    stride: int,
) -> dict:
    samples = []
    for sym in symbols:
        yahoo, _ = resolve_symbol(sym)
        hist, source = market_data.fetch_history(sym, yahoo, interval, lookback * 6)
        need = ["open", "high", "low", "close"]
        df = hist.dropna(subset=need).copy()
        df["volume"] = df["volume"].fillna(0.0)
        df["amount"] = df["volume"] * df[need].mean(axis=1)
        if len(df) < lookback + 2:
            continue
        try:
            ict_mat = _ict_matrix(df)
        except Exception as exc:  # noqa: BLE001
            print(f"skip {sym}: {exc}")
            continue
        ohlcv = df[["open", "high", "low", "close", "volume", "amount"]].to_numpy(
            dtype=np.float32
        )
        for start in range(0, len(df) - lookback - 1, stride):
            end = start + lookback
            x = ohlcv[start:end]
            ict = ict_mat[start:end]
            y = ohlcv[end]  # next bar target
            samples.append(
                {
                    "symbol": sym,
                    "source": source,
                    "x_ohlcv": x,
                    "x_ict": ict,
                    "y": y,
                }
            )
    return {
        "n_samples": len(samples),
        "lookback": lookback,
        "ict_dim": len(_FEATURE_KEYS) + 1,
        "symbols": symbols,
        "samples": samples,
    }


def train_adapter_dry_run(dataset: dict) -> dict:
    """
    Skeleton: would attach an nn.Linear(6+k → d_model) adapter and train with
    next-bar MSE while freezing KronosTokenizer + Kronos transformer.
    Dry-run only reports shapes and a naive baseline MSE.
    """
    if dataset["n_samples"] == 0:
        return {"ok": False, "reason": "empty dataset"}
    # Baseline: predict last close as next close.
    errors = []
    for s in dataset["samples"][:200]:
        pred = s["x_ohlcv"][-1, 3]
        errors.append(abs(float(s["y"][3]) - float(pred)))
    return {
        "ok": True,
        "mode": "dry-run",
        "n_samples": dataset["n_samples"],
        "ict_dim": dataset["ict_dim"],
        "naive_mae_close": round(float(np.mean(errors)), 6),
        "note": (
            "Real training requires GPU + custom forward that concatenates "
            "ICT channels into the tokenizer input or a side conditioning "
            "embedding. Checkpoint dir reserved at data/kronos_ict/."
        ),
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--symbols", default="US100,BTC.US,MU,GER40")
    p.add_argument("--interval", default="5m")
    p.add_argument("--lookback", type=int, default=64)
    p.add_argument("--stride", type=int, default=16)
    p.add_argument("--dry-run", action="store_true", default=True)
    p.add_argument("--train", action="store_true", help="Attempt real training (GPU)")
    args = p.parse_args()

    # Gate: prefer eval report if present.
    eval_path = ROOT / "data" / "eval_conditioned.json"
    if eval_path.exists():
        report = json.loads(eval_path.read_text(encoding="utf-8"))
        if not report.get("go_finetune") and args.train:
            print("eval_conditioned.go_finetune is false — refusing --train.")
            print("Re-run with --dry-run only, or improve conditioned inference first.")
            return 2

    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    print(f"Building dataset for {symbols}…")
    ds = build_dataset(symbols, args.interval, args.lookback, args.stride)
    _OUT.mkdir(parents=True, exist_ok=True)
    meta = {
        "n_samples": ds["n_samples"],
        "lookback": ds["lookback"],
        "ict_dim": ds["ict_dim"],
        "symbols": ds["symbols"],
    }
    ( _OUT / "dataset_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(json.dumps(meta, indent=2))

    if args.train:
        print(
            "Full adapter training is not enabled in this skeleton — "
            "implement GPU loop after go_finetune. Falling back to dry-run."
        )
    result = train_adapter_dry_run(ds)
    ( _OUT / "train_dry_run.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
