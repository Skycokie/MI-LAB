"""
Offline gate: baseline Kronos vs ICT-conditioned hit-rate / MAE.

Pass criterion (from plan):
  - conditioned hit-rate ≥ baseline + 5 pp
  - conditioned MAE ≤ baseline MAE × 1.10

Usage (from backend/ with venv active):
  python scripts/eval_conditioned.py --symbols US100,BTC.US,MU --windows 8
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

from modules import ict_features, kronos_conditioned, kronos_forecast, market_data  # noqa: E402
from modules.volume_profile import resolve_symbol  # noqa: E402


def _eval_symbol(
    symbol: str,
    interval: str,
    lookback: int,
    pred_len: int,
    windows: int,
    n_traj: int,
) -> dict:
    yahoo, _ = resolve_symbol(symbol)
    # Need lookback + pred_len * windows worth of bars.
    need = lookback + pred_len * (windows + 1) + 50
    hist, source = market_data.fetch_history(symbol, yahoo, interval, need)
    need_cols = ["open", "high", "low", "close"]
    df = hist.dropna(subset=need_cols).copy()
    df["volume"] = df["volume"].fillna(0.0)
    df["amount"] = df["volume"] * df[need_cols].mean(axis=1)
    if len(df) < lookback + pred_len + 10:
        return {"symbol": symbol, "error": f"not enough bars ({len(df)})", "source": source}

    results = []
    # Walk back windows from the end.
    end = len(df) - pred_len
    for w in range(windows):
        cut = end - w * pred_len
        if cut - lookback < 0:
            break
        hist_w = df.iloc[cut - lookback : cut]
        future = df.iloc[cut : cut + pred_len]
        if len(future) < pred_len:
            continue

        # ICT state at cut
        try:
            ict = ict_features.compute_ict_features(hist_w)
            state = ict["state"]
        except Exception as exc:  # noqa: BLE001
            results.append({"window": w, "error": str(exc)})
            continue

        # Feed this historical window into the conditioned run by patching
        # the live-bars provider (conditioned no longer reads fetch_history
        # directly when a live chain exists).
        captured = hist_w.copy()

        def _fake_bars(display, yahoo_symbol, iv, lb, _df=captured):
            return _df.tail(lb), source, None

        from modules import kronos_tokens

        original_bars = kronos_tokens._fetch_live_bars
        original_fetch = market_data.fetch_history
        kronos_tokens._fetch_live_bars = _fake_bars  # type: ignore
        market_data.fetch_history = lambda d, y, iv, lb: (captured.tail(lb), source)  # type: ignore
        try:
            payload = kronos_conditioned.forecast_conditioned(
                symbol,
                interval=interval,
                lookback=min(lookback, len(captured)),
                pred_len=pred_len,
                n_traj=n_traj,
                force=True,
            )
        finally:
            kronos_tokens._fetch_live_bars = original_bars  # type: ignore
            market_data.fetch_history = original_fetch  # type: ignore

        if not payload.get("available"):
            results.append({"window": w, "error": payload.get("reason")})
            continue

        base_closes = np.array([c["close"] for c in payload["forecast"]], dtype=float)
        cond_closes = np.array(
            [c["close"] for c in payload["forecast_conditioned"]], dtype=float
        )
        real_closes = future["close"].to_numpy(dtype=float)[:pred_len]
        n = min(len(base_closes), len(cond_closes), len(real_closes))
        base_closes, cond_closes, real_closes = base_closes[:n], cond_closes[:n], real_closes[:n]

        base_mae = float(np.mean(np.abs(base_closes - real_closes)))
        cond_mae = float(np.mean(np.abs(cond_closes - real_closes)))

        base_score = ict_features.score_trajectory(base_closes, state)
        cond_score = ict_features.score_trajectory(cond_closes, state)

        # Direction at horizon
        start = float(hist_w["close"].iloc[-1])
        real_dir = np.sign(real_closes[-1] - start)
        base_dir = np.sign(base_closes[-1] - start)
        cond_dir = np.sign(cond_closes[-1] - start)

        results.append(
            {
                "window": w,
                "base_mae": base_mae,
                "cond_mae": cond_mae,
                "base_hit": bool(base_score["hit_target"]),
                "cond_hit": bool(cond_score["hit_target"]),
                "base_dir_ok": bool(base_dir == real_dir),
                "cond_dir_ok": bool(cond_dir == real_dir),
                "bias": state.get("bias"),
                "target": state.get("target"),
            }
        )

    if not results or all("error" in r for r in results):
        return {"symbol": symbol, "error": "no valid windows", "windows": results, "source": source}

    ok = [r for r in results if "error" not in r]
    base_hit = float(np.mean([r["base_hit"] for r in ok]))
    cond_hit = float(np.mean([r["cond_hit"] for r in ok]))
    base_mae = float(np.mean([r["base_mae"] for r in ok]))
    cond_mae = float(np.mean([r["cond_mae"] for r in ok]))
    base_dir = float(np.mean([r["base_dir_ok"] for r in ok]))
    cond_dir = float(np.mean([r["cond_dir_ok"] for r in ok]))

    pass_hit = cond_hit >= base_hit + 0.05
    pass_mae = cond_mae <= base_mae * 1.10
    return {
        "symbol": symbol,
        "source": source,
        "n_windows": len(ok),
        "base_hit_rate": round(base_hit, 4),
        "cond_hit_rate": round(cond_hit, 4),
        "hit_lift_pp": round((cond_hit - base_hit) * 100, 2),
        "base_mae": round(base_mae, 6),
        "cond_mae": round(cond_mae, 6),
        "mae_ratio": round(cond_mae / base_mae, 4) if base_mae else None,
        "base_dir_acc": round(base_dir, 4),
        "cond_dir_acc": round(cond_dir, 4),
        "pass_hit": pass_hit,
        "pass_mae": pass_mae,
        "pass": pass_hit and pass_mae,
        "windows": ok,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--symbols", default="US100,BTC.US,MU,GER40")
    p.add_argument("--interval", default="5m")
    p.add_argument("--lookback", type=int, default=128)
    p.add_argument("--pred-len", type=int, default=12)
    p.add_argument("--windows", type=int, default=6)
    p.add_argument("--n-traj", type=int, default=8)
    args = p.parse_args()

    ok, err = kronos_forecast.kronos_available()
    if not ok:
        print(json.dumps({"error": err}))
        return 2

    # Ensure weights are loaded once.
    try:
        kronos_forecast._get_predictor()
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}))
        return 2

    symbols = [s.strip() for s in args.symbols.split(",") if s.strip()]
    report = []
    for sym in symbols:
        print(f"Evaluating {sym}…", flush=True)
        report.append(
            _eval_symbol(
                sym,
                args.interval,
                args.lookback,
                args.pred_len,
                args.windows,
                args.n_traj,
            )
        )

    passed = [r for r in report if r.get("pass")]
    summary = {
        "criterion": "cond_hit ≥ base_hit+5pp AND cond_mae ≤ 1.10×base_mae",
        "symbols_tested": len(report),
        "symbols_passed": len(passed),
        "go_finetune": len(passed) >= max(1, len(report) // 2),
        "results": report,
    }
    print(json.dumps(summary, indent=2, default=str))
    out = ROOT / "data" / "eval_conditioned.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    print(f"Wrote {out}")
    return 0 if summary["go_finetune"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
