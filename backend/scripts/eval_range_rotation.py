"""
Offline gate: Initial-Balance range rotation on GER40 (primary) and US100.

Grid (selected on IS 70% only):
  ib_minutes ∈ {60, 100}
  min_width_atr ∈ {2.5, 3.0, 3.5}
  target_mode ∈ {mid, opposite}

Go criteria (OOS):
  ≥80 trades, exp≥+0.15R, t≥2, both OOS halves positive,
  neighbor configs positive, beats no-reject and no-width baselines.

Usage (from backend/ with venv + .env):
  python scripts/eval_range_rotation.py
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

from modules import capital_data as cd  # noqa: E402
from modules import range_rotation as rr  # noqa: E402

CACHE = ROOT / "data" / "eval" / "range_rotation"
CACHE.mkdir(parents=True, exist_ok=True)

GRID = [
    (ib, w, tgt)
    for ib in (60, 100)
    for w in (2.5, 3.0, 3.5)
    for tgt in ("mid", "opposite")
]


def load_symbol(symbol: str, days: int = 120) -> tuple[pd.DataFrame, dict]:
    cache = CACHE / f"{symbol}_5m.pkl"
    if cache.exists() and cache.stat().st_mtime > time.time() - 6 * 3600:
        df = pd.read_pickle(cache)
        return df, {"source": "cache", "bars": len(df), "start": str(df.index[0]), "end": str(df.index[-1])}
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    pack = cd.fetch_capital_history(symbol, "5m", start=start, end=end)
    if pack is None:
        raise RuntimeError(f"No Capital history for {symbol}")
    df, meta = pack
    df.to_pickle(cache)
    meta["cached"] = str(cache)
    return df, meta


def stats(trades: list[dict]) -> dict:
    rs = [t["r"] for t in trades]
    if not rs:
        return {"n": 0}
    return {
        "n": len(rs),
        "win": round(float(np.mean([r > 0 for r in rs])), 4),
        "exp_r": round(float(np.mean(rs)), 4),
        "med_r": round(float(np.median(rs)), 4),
        "t_stat": round(float(np.mean(rs) / (np.std(rs, ddof=1) / np.sqrt(len(rs)))), 2)
        if len(rs) > 2 else None,
    }


def split_time(trades: list[dict], frac: float = 0.7) -> tuple[list, list, str]:
    if not trades:
        return [], [], ""
    times = sorted(t["time"] for t in trades)
    cut = times[int(len(times) * frac)]
    return [t for t in trades if t["time"] <= cut], [t for t in trades if t["time"] > cut], cut


def run_cfg(
    df: pd.DataFrame, symbol: str, ib: float, width: float, tgt: str, **kw
) -> list[dict]:
    params = {**rr.DEFAULTS, "ib_minutes": ib, "min_width_atr": width}
    return rr.analyze(
        df, symbol=symbol, params=params, target_mode=tgt,
        include_us_sweep=symbol == "GER40", **kw,
    )


def slices(trades: list[dict]) -> dict:
    out: dict = {}
    for key, getter in (
        ("setup", lambda t: t["setup"]),
        ("side", lambda t: t["side"]),
        ("weekday", lambda t: pd.Timestamp(t["time"]).day_name()),
    ):
        buckets: dict[str, list] = {}
        for t in trades:
            buckets.setdefault(str(getter(t)), []).append(t)
        out[key] = {k: stats(v) for k, v in buckets.items()}
    # hour local
    hb: dict[str, list] = {"morning": [], "midday": [], "us_open": [], "late": []}
    for t in trades:
        h = pd.Timestamp(t["time"]).hour + pd.Timestamp(t["time"]).minute / 60
        if h < 12:
            hb["morning"].append(t)
        elif h < 15.5:
            hb["midday"].append(t)
        elif h < 16.5:
            hb["us_open"].append(t)
        else:
            hb["late"].append(t)
    out["hour"] = {k: stats(v) for k, v in hb.items()}
    # IB width tertiles
    widths = [t["ib_width_atr"] for t in trades]
    if len(widths) >= 9:
        q1, q2 = np.quantile(widths, [1 / 3, 2 / 3])
        tb = {"narrow": [], "mid": [], "wide": []}
        for t in trades:
            w = t["ib_width_atr"]
            tb["narrow" if w < q1 else "mid" if w < q2 else "wide"].append(t)
        out["ib_width"] = {k: stats(v) for k, v in tb.items()}
    return out


def oos_halves(trades: list[dict]) -> tuple[dict, dict]:
    if len(trades) < 4:
        return {"n": 0}, {"n": 0}
    times = sorted(t["time"] for t in trades)
    mid = times[len(times) // 2]
    a = [t for t in trades if t["time"] <= mid]
    b = [t for t in trades if t["time"] > mid]
    return stats(a), stats(b)


def evaluate_symbol(symbol: str) -> dict:
    print(f"\n=== {symbol} ===")
    df, meta = load_symbol(symbol)
    print(f"  bars={meta.get('bars')} {meta.get('start')} → {meta.get('end')} src={meta.get('source')}")
    spread = float((df["AskClose"] - df["BidClose"]).median())
    print(f"  median spread={spread}")

    grid = {}
    events = {}
    for ib, w, tgt in GRID:
        key = f"ib{int(ib)}_w{w}_{tgt}"
        trades = run_cfg(df, symbol, ib, w, tgt)
        is_, oos, cut = split_time(trades)
        grid[key] = {"is": stats(is_), "oos": stats(oos), "cut": cut}
        events[key] = (is_, oos)
        print(f"  {key:22} IS {grid[key]['is']}  OOS {grid[key]['oos']}")

    best = max(grid, key=lambda k: grid[k]["is"].get("exp_r", -9) if grid[k]["is"].get("n", 0) else -9)
    is_b, oos_b = events[best]

    # Baselines on same IB/width as best
    parts = best.split("_")
    ib_b = float(parts[0][2:])
    w_b = float(parts[1][1:])
    tgt_b = parts[2]
    base_no_reject = run_cfg(df, symbol, ib_b, w_b, tgt_b, require_reject=False)
    base_no_width = run_cfg(df, symbol, ib_b, 0.0, tgt_b, require_width=False)
    # force min_width ignored via require_width=False; still pass a width param
    _, oos_nr, _ = split_time(base_no_reject)
    _, oos_nw, _ = split_time(base_no_width)
    # US sweep alone
    us_only = [t for t in run_cfg(df, symbol, ib_b, w_b, tgt_b) if "US_SWEEP" in t["setup"]]
    edge_only = [t for t in oos_b if t["setup"].startswith("EDGE")]
    _, oos_us, _ = split_time(us_only) if us_only else ([], [], "")

    half_a, half_b = oos_halves(oos_b)
    # neighbors: same ib, adjacent width or same width other target
    neighbors = []
    for k, v in grid.items():
        if k == best:
            continue
        if k.startswith(f"ib{int(ib_b)}_") and (
            abs(float(k.split("_")[1][1:]) - w_b) <= 0.5 + 1e-9
            or k.split("_")[2] != tgt_b
        ):
            neighbors.append(k)

    oos_s = grid[best]["oos"]
    checks = {
        "min_trades_80": oos_s.get("n", 0) >= 80,
        "exp_ge_0_15": (oos_s.get("exp_r") or -9) >= 0.15,
        "t_stat_ge_2": (oos_s.get("t_stat") or 0) >= 2.0,
        "both_halves_positive": (half_a.get("exp_r") or -9) > 0 and (half_b.get("exp_r") or -9) > 0,
        "neighbors_positive": all(
            (grid[n]["oos"].get("exp_r") or -9) > 0 for n in neighbors if grid[n]["oos"].get("n", 0) >= 10
        ) if neighbors else False,
        "beats_no_reject": (oos_s.get("exp_r") or -9) > (stats(oos_nr).get("exp_r") or -9),
        "beats_no_width": (oos_s.get("exp_r") or -9) > (stats(oos_nw).get("exp_r") or -9),
    }
    return {
        "symbol": symbol,
        "meta": meta,
        "spread_median": spread,
        "grid": grid,
        "selected_on_is": best,
        "oos_selected": oos_s,
        "oos_halves": {"first": half_a, "second": half_b},
        "oos_slices": slices(oos_b),
        "baselines": {
            "no_reject": stats(oos_nr),
            "no_width": stats(oos_nw),
            "us_sweep_only": stats(oos_us) if oos_us else stats(us_only),
            "edge_only_oos": stats(edge_only),
        },
        "neighbors": {n: grid[n]["oos"] for n in neighbors},
        "verdict": {"go": all(checks.values()), "checks": checks},
    }


def sanity_dec1(df: pd.DataFrame) -> dict:
    """Replay 2026-12-01 with the plan's preferred params (ib=100, w=3, opposite)."""
    trades = run_cfg(df, "GER40", 100, 3.0, "opposite")
    day = [t for t in trades if t["session"] == "2026-12-01"]
    # Also without width filter in case IB was slightly under 3 ATR
    trades2 = run_cfg(df, "GER40", 100, 2.5, "opposite")
    day2 = [t for t in trades2 if t["session"] == "2026-12-01"]
    return {
        "w3": [{"setup": t["setup"], "side": t["side"], "time": t["time"],
                "entry": t["entry"], "stop": t["stop"], "target": t["target"],
                "r": t["r"], "reason": t["reason"]} for t in day],
        "w2_5": [{"setup": t["setup"], "side": t["side"], "time": t["time"],
                  "entry": t["entry"], "r": t["r"], "reason": t["reason"]} for t in day2],
    }


def main() -> int:
    ger = evaluate_symbol("GER40")
    us = evaluate_symbol("US100")
    df_g, _ = load_symbol("GER40")
    sanity = sanity_dec1(df_g)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "GER40": ger,
        "US100": us,
        "sanity_2026_12_01": sanity,
        "overall_go": ger["verdict"]["go"] and (
            (us["oos_selected"].get("exp_r") or -9) > 0 or us["oos_selected"].get("n", 0) < 20
        ),
    }
    out = CACHE / "report.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== SANITY 2026-12-01 ===")
    print(json.dumps(sanity, indent=2))
    print("\n=== VERDICT GER40 ===")
    print(json.dumps(ger["verdict"], indent=2))
    print("selected", ger["selected_on_is"], ger["oos_selected"])
    print("US100 OOS", us["oos_selected"])
    print(f"Wrote {out}")
    print("OVERALL:", "GO" if report["overall_go"] else "NO-GO")
    return 0 if report["overall_go"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
