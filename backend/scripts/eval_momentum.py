"""
Offline gate: causal momentum continuation after a pool break (US equities).

Signal at bar i (RTH, same session, no future bars):
  - run: close[i] - min(low[i-W..i]) >= RUN·ATR and close[i] is the
    highest close of the window (mirror for shorts)
  - pool: high[i] above prior-session PDH or last confirmed swing high
    (swing confirmed L bars after its pivot)
Entry close[i], go WITH the run. Stop beyond bar i's opposite extreme
(+0.3 ATR, min 0.75 ATR). Exit at target = K·risk, stop, or
mark-to-market at horizon / session end. One position per symbol.
Cost 0.03% per side.

Model selection on the first 70% of time only; OOS reported for the
selected config plus the whole grid for transparency.

Usage (from backend/, after eval_inducement.py filled the cache):
  python scripts/eval_momentum.py
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from modules import inducement_harvest as ih  # noqa: E402
from modules.sweep_reclaim import collect_swings  # noqa: E402

CACHE = ROOT / "data" / "eval" / "inducement"
COST = 0.0003
WINDOW = 18
SWING_L = 3
HORIZON = 48
GRID = [(run, k) for run in (1.5, 2.0) for k in (1.0, 1.5, 2.0, 3.0)]


_TF_SETTINGS = {"5m": (18, 48), "15m": (8, 20), "1h": (3, 7)}


def _resample(d: pd.DataFrame, tf: str) -> pd.DataFrame:
    if tf == "5m":
        return d
    rule = {"15m": "15min", "1h": "60min"}[tf]
    out = d.resample(rule, origin="start_day", offset="30min").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}
    )
    return out.dropna(subset=["open", "close"])


def prepare(df: pd.DataFrame, tf: str = "5m") -> dict:
    d = ih._norm_ohlcv(df)
    d = _resample(d.loc[ih._rth_mask(d.index)], tf)
    h, l, c, v = (d[k].to_numpy() for k in ("high", "low", "close", "volume"))
    sess = ih._session_dates(d.index).to_numpy()
    sh, sl = collect_swings(h, l, swing_len=SWING_L)
    return {
        "index": d.index,
        "h": h, "l": l, "c": c,
        "sess": sess,
        "atr": ih._compute_atr(h, l, c, period=14),
        "prof": ih.prior_session_profile(h, l, v, sess),
        "sh": sh, "sl": sl,
    }


def _last_confirmed(swings: list[dict], i: int) -> float | None:
    best = None
    for s in swings:
        if s["idx"] + SWING_L <= i and s["idx"] >= i - 60:
            best = s["price"]
        elif s["idx"] + SWING_L > i:
            break
    return best


def simulate(p: dict, run_atr: float, k: float) -> list[dict]:
    h, l, c, sess, atr = p["h"], p["l"], p["c"], p["sess"], p["atr"]
    n = len(c)
    out: list[dict] = []
    i = 30
    while i < n - 2:
        a = atr[i]
        lo_w = i - WINDOW
        if not np.isfinite(a) or a <= 0 or lo_w < 0 or sess[lo_w] != sess[i]:
            i += 1
            continue
        side = None
        if c[i] - np.min(l[lo_w:i + 1]) >= run_atr * a and c[i] >= np.max(c[lo_w:i]):
            side = "LONG"
        elif np.max(h[lo_w:i + 1]) - c[i] >= run_atr * a and c[i] <= np.min(c[lo_w:i]):
            side = "SHORT"
        if side is None:
            i += 1
            continue
        pr = p["prof"].get(sess[i])
        pool = None
        if side == "LONG":
            if pr and h[i] > pr["pdh"]:
                pool = "PDH"
            else:
                lvl = _last_confirmed(p["sh"], i)
                if lvl is not None and h[i] > lvl:
                    pool = "SWING"
        else:
            if pr and l[i] < pr["pdl"]:
                pool = "PDL"
            else:
                lvl = _last_confirmed(p["sl"], i)
                if lvl is not None and l[i] < lvl:
                    pool = "SWING"
        if pool is None:
            i += 1
            continue

        entry = float(c[i])
        if side == "LONG":
            stop = min(l[i] - 0.3 * a, entry - 0.75 * a)
            eff_entry, stop_x = entry * (1 + COST), stop * (1 - COST)
        else:
            stop = max(h[i] + 0.3 * a, entry + 0.75 * a)
            eff_entry, stop_x = entry * (1 - COST), stop * (1 + COST)
        risk = abs(eff_entry - stop_x)
        sgn = 1 if side == "LONG" else -1
        target = eff_entry + sgn * k * risk

        r = None
        res = "TIME"
        j_exit = i
        end = min(n, i + 1 + HORIZON)
        for j in range(i + 1, end):
            if sess[j] != sess[i]:
                j_exit = j - 1
                break
            j_exit = j
            hit_stop = l[j] <= stop_x if side == "LONG" else h[j] >= stop_x
            hit_tgt = h[j] >= target if side == "LONG" else l[j] <= target
            if hit_stop:  # stop first if both in same bar (conservative)
                r, res = -1.0, "STOP"
                break
            if hit_tgt:
                r, res = k, "TARGET"
                break
        if r is None:
            px = c[j_exit] * (1 - COST if side == "LONG" else 1 + COST)
            r = sgn * (px - eff_entry) / risk
        out.append({
            "time": p["index"][i].isoformat(),
            "side": side, "pool": pool,
            "r": round(float(r), 4), "res": res,
            "hour": p["index"][i].hour + p["index"][i].minute / 60,
        })
        i = max(j_exit + 1, i + 1)
    return out


def stats(evs: list[dict]) -> dict:
    rs = [e["r"] for e in evs]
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


def split(evs: list[dict], cut: str) -> tuple[list[dict], list[dict]]:
    return [e for e in evs if e["time"] <= cut], [e for e in evs if e["time"] > cut]


def main() -> int:
    global COST, WINDOW, HORIZON
    ap = argparse.ArgumentParser()
    ap.add_argument("--tf", choices=sorted(_TF_SETTINGS), default="5m")
    ap.add_argument("--cost", type=float, default=COST)
    args = ap.parse_args()
    COST = args.cost
    WINDOW, HORIZON = _TF_SETTINGS[args.tf]

    files = sorted(CACHE.glob("*_5m_9m.pkl"))
    if not files:
        print("No cache; run scripts/eval_inducement.py first.")
        return 1
    prepared = {f.name.split("_")[0]: prepare(pd.read_pickle(f), args.tf) for f in files}
    print(f"tf={args.tf} window={WINDOW} horizon={HORIZON} cost={COST}")
    all_times = sorted(t.isoformat() for p in prepared.values() for t in p["index"])
    cut = all_times[int(len(all_times) * 0.7)]
    print(f"symbols={len(prepared)} IS/OOS cut={cut}")

    grid_res = {}
    by_cfg_events = {}
    for run_atr, k in GRID:
        evs = []
        for sym, p in prepared.items():
            for e in simulate(p, run_atr, k):
                e["sym"] = sym
                evs.append(e)
        is_, oos = split(evs, cut)
        key = f"run{run_atr}_k{k}"
        grid_res[key] = {"is": stats(is_), "oos": stats(oos)}
        by_cfg_events[key] = (is_, oos)
        print(f"{key:12} IS {grid_res[key]['is']}  OOS {grid_res[key]['oos']}")

    best = max(grid_res, key=lambda k_: grid_res[k_]["is"].get("exp_r", -9))
    is_b, oos_b = by_cfg_events[best]
    syms = {}
    for e in oos_b:
        syms.setdefault(e["sym"], []).append(e["r"])
    pos_share = sum(1 for v in syms.values() if np.mean(v) > 0) / max(1, len(syms))
    slices = {
        "side": {s: stats([e for e in oos_b if e["side"] == s]) for s in ("LONG", "SHORT")},
        "pool": {s: stats([e for e in oos_b if e["pool"] == s]) for s in ("PDH", "PDL", "SWING")},
        "hour": {
            "open": stats([e for e in oos_b if e["hour"] < 11]),
            "midday": stats([e for e in oos_b if 11 <= e["hour"] < 14]),
            "power": stats([e for e in oos_b if e["hour"] >= 14]),
        },
    }
    oos_stats = grid_res[best]["oos"]
    checks = {
        "min_events_150": oos_stats.get("n", 0) >= 150,
        "exp_ge_0_10": (oos_stats.get("exp_r") or -9) >= 0.10,
        "t_stat_ge_2": (oos_stats.get("t_stat") or 0) >= 2.0,
        "pos_symbols_60pct": pos_share >= 0.60,
        "neighbors_positive": all(
            (grid_res[k_]["oos"].get("exp_r") or -9) > 0
            for k_ in grid_res if k_.split("_")[0] == best.split("_")[0]
        ),
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "cut": cut,
        "grid": grid_res,
        "selected_on_is": best,
        "oos_selected": oos_stats,
        "oos_positive_symbol_share": round(pos_share, 4),
        "oos_slices": slices,
        "verdict": {"go": all(checks.values()), "checks": checks},
    }
    out = CACHE / f"report_momentum_{args.tf}_c{COST:g}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k_: report[k_] for k_ in
                      ("selected_on_is", "oos_selected", "oos_positive_symbol_share",
                       "oos_slices", "verdict")}, indent=2))
    print("VERDICT:", "GO" if report["verdict"]["go"] else "NO-GO")
    return 0 if report["verdict"]["go"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
