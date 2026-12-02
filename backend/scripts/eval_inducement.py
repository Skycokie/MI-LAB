"""
Offline gate: Inducement→Harvest vs Baseline A (fade without harvest)
and Baseline B (Sweep & Reclaim) on US equities, Alpaca 5m bars.

Go criteria (all on out-of-sample, last 30% of time):
  - ≥150 events
  - expectancy ≥ +0.25R after costs
  - ≥ +0.15R over both baselines
  - positive expectancy on ≥60% of symbols
  - does not collapse when thresholds move ±20%

Usage (from backend/ with venv + .env):
  python scripts/eval_inducement.py
  python scripts/eval_inducement.py --months 6 --max-symbols 25
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
load_dotenv(ROOT / ".env")

from modules import inducement_harvest as ih  # noqa: E402
from modules import sweep_reclaim as sr  # noqa: E402

CACHE_DIR = ROOT / "data" / "eval" / "inducement"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

WATCHLIST = [
    "NVDA", "MU", "SNDK", "INTC", "CRWV", "HUT", "SPCX", "RKLB",
    "TSLA", "SOFI", "ADSK", "XP",
]


def _normalize_symbol(raw: str) -> str:
    s = raw.strip().upper()
    if s.endswith(".US"):
        s = s[:-3]
    return s.replace("BRK-B", "BRK.B")


def load_universe(max_extra: int = 25) -> list[str]:
    symbols = [_normalize_symbol(s) for s in WATCHLIST]
    uni = ROOT / "data" / "scanner_universe_us.txt"
    if uni.exists():
        extras: list[str] = []
        for line in uni.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            t = _normalize_symbol(line)
            # Prefer liquid single-name equities / skip most ETFs for signal diversity
            if t in symbols:
                continue
            if t in {"SPY", "QQQ", "IWM", "DIA", "TLT", "HYG", "LQD", "EEM", "EFA",
                     "XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU", "XLB",
                     "XLRE", "SMH", "SOXX", "ARKK", "ARKG", "GLD", "SLV", "GOOG"}:
                continue
            extras.append(t)
            if len(extras) >= max_extra:
                break
        symbols.extend(extras)
    # unique preserve order
    seen: set[str] = set()
    out: list[str] = []
    for s in symbols:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def fetch_alpaca_5m(symbol: str, months: int = 9) -> pd.DataFrame | None:
    """Paginated IEX 5m bars with disk cache (parquet or pickle fallback)."""
    cache = CACHE_DIR / f"{symbol}_5m_{months}m.pkl"
    if cache.exists() and cache.stat().st_mtime > time.time() - 7 * 86400:
        try:
            return pd.read_pickle(cache)
        except Exception:
            pass

    key = os.getenv("ALPACA_API_KEY_ID", "").strip()
    secret = os.getenv("ALPACA_API_SECRET_KEY", "").strip()
    if not key or not secret:
        raise RuntimeError("ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY missing")

    start = (datetime.now(timezone.utc) - timedelta(days=int(months * 30.5))).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    url = f"https://data.alpaca.markets/v2/stocks/{symbol}/bars"
    headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}
    params: dict[str, Any] = {
        "timeframe": "5Min",
        "start": start,
        "limit": 10000,
        "adjustment": "split",
        "feed": "iex",
        "sort": "asc",
    }
    all_bars: list[dict[str, Any]] = []
    page_token: str | None = None
    for _ in range(40):
        if page_token:
            params["page_token"] = page_token
        elif "page_token" in params:
            del params["page_token"]
        resp = requests.get(url, headers=headers, params=params, timeout=30)
        if resp.status_code != 200:
            print(f"  {symbol}: HTTP {resp.status_code} {resp.text[:120]}")
            return None
        payload = resp.json()
        bars = payload.get("bars") or []
        all_bars.extend(bars)
        page_token = payload.get("next_page_token")
        if not page_token:
            break
        time.sleep(0.15)

    if len(all_bars) < 200:
        print(f"  {symbol}: only {len(all_bars)} bars")
        return None

    rows = []
    index = []
    for b in all_bars:
        try:
            index.append(pd.Timestamp(b["t"]))
            rows.append(
                {
                    "open": float(b["o"]),
                    "high": float(b["h"]),
                    "low": float(b["l"]),
                    "close": float(b["c"]),
                    "volume": float(b.get("v") or 0),
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    df = pd.DataFrame(rows, index=pd.DatetimeIndex(index))
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    df.to_pickle(cache)
    return df


def expectancy(events: list[dict[str, Any]]) -> dict[str, Any]:
    rs = [e["r_multiple"] for e in events if e.get("r_multiple") is not None]
    if not rs:
        return {"n": len(events), "n_resolved": 0, "win_rate": None, "avg_r": None, "exp_r": None}
    wins = [r for r in rs if r > 0]
    return {
        "n": len(events),
        "n_resolved": len(rs),
        "win_rate": round(len(wins) / len(rs), 4),
        "avg_r": round(float(np.mean(rs)), 4),
        "exp_r": round(float(np.mean(rs)), 4),
        "median_r": round(float(np.median(rs)), 4),
        "avg_bars": round(
            float(np.mean([e["bars_to_result"] for e in events if e.get("bars_to_result")])),
            2,
        )
        if any(e.get("bars_to_result") for e in events)
        else None,
    }


def split_time(
    events: list[dict[str, Any]], frac_is: float = 0.70
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not events:
        return [], []
    times = sorted(e["time"] for e in events if e.get("time"))
    if not times:
        cut = int(len(events) * frac_is)
        return events[:cut], events[cut:]
    cut_t = times[int(len(times) * frac_is)]
    is_, oos = [], []
    for e in events:
        (is_ if e.get("time", "") <= cut_t else oos).append(e)
    return is_, oos


def baseline_b_sweep(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Sweep & Reclaim events on same bars, mapped to R outcomes."""
    data = ih._norm_ohlcv(df)
    data = data.loc[ih._rth_mask(data.index)]
    if len(data) < 100:
        return []
    opens = data["open"].to_numpy()
    highs = data["high"].to_numpy()
    lows = data["low"].to_numpy()
    closes = data["close"].to_numpy()
    atr = sr._compute_atr(highs, lows, closes, period=14)
    events = sr.build_events(
        opens, highs, lows, closes, atr, swing_len=3, horizon=48, dp=4
    )
    out = []
    for e in events:
        if e.get("result") is None:
            continue
        # Apply same cost model roughly: subtract ~0.06R equivalent via price costs
        r = e.get("r_multiple")
        if r is not None:
            # approximate 2*0.03% on a 0.75 ATR stop ~ small haircut
            atr_e = float(e.get("atr") or atr[int(e["idx"])] or 1)
            entry = float(e["level"])
            risk = abs(entry - float(e["wick"]))
            if risk <= 0:
                risk = 0.75 * atr_e
            cost_r = (2 * 0.0003 * entry) / risk
            r = float(r) - cost_r
        out.append(
            {
                "time": e.get("ro_time") or str(e.get("idx")),
                "result": e["result"],
                "r_multiple": None if r is None else round(float(r), 3),
                "bars_to_result": e.get("bars_to_result"),
                "artificial_score": None,
                "pool_type": "SWEEP",
                "strategy": "baseline_sweep",
                "symbol": None,
                "session": None,
            }
        )
    return out


def hour_bucket(iso_time: str) -> str:
    try:
        ts = pd.Timestamp(iso_time)
        if ts.tzinfo is None:
            ts = ts.tz_localize("America/New_York")
        else:
            ts = ts.tz_convert("America/New_York")
        h = ts.hour + ts.minute / 60
        if h < 11:
            return "open"
        if h < 14:
            return "midday"
        return "power"
    except Exception:
        return "unknown"


def report_slices(events: list[dict[str, Any]]) -> dict[str, Any]:
    by_pool: dict[str, list] = {}
    by_hour: dict[str, list] = {}
    scores = [e["artificial_score"] for e in events if e.get("artificial_score") is not None]
    tertile_edges = None
    if len(scores) >= 9:
        tertile_edges = (
            float(np.quantile(scores, 1 / 3)),
            float(np.quantile(scores, 2 / 3)),
        )
    by_tert: dict[str, list] = {"low": [], "mid": [], "high": []}
    for e in events:
        by_pool.setdefault(e.get("pool_type") or "NA", []).append(e)
        by_hour.setdefault(hour_bucket(e.get("time") or ""), []).append(e)
        sc = e.get("artificial_score")
        if tertile_edges and sc is not None:
            if sc < tertile_edges[0]:
                by_tert["low"].append(e)
            elif sc < tertile_edges[1]:
                by_tert["mid"].append(e)
            else:
                by_tert["high"].append(e)
    return {
        "by_pool": {k: expectancy(v) for k, v in by_pool.items()},
        "by_hour": {k: expectancy(v) for k, v in by_hour.items()},
        "by_score_tertile": {k: expectancy(v) for k, v in by_tert.items()} if tertile_edges else {},
    }


def scale_params(base: dict[str, float], factor: float) -> dict[str, float]:
    keys = ("min_run_atr", "harvest_vol_z", "art_score_min", "harvest_range_ratio")
    out = dict(base)
    for k in keys:
        out[k] = base[k] * factor
    return out


def run_symbol(symbol: str, df: pd.DataFrame, params: dict[str, float]) -> dict[str, Any]:
    harvest = ih.analyze_symbol(df, params=params, require_harvest=True)
    fade = ih.analyze_symbol(df, params=params, require_harvest=False, min_score=0.0)
    sweep = baseline_b_sweep(df)
    for e in harvest + fade:
        e["symbol"] = symbol
    for e in sweep:
        e["symbol"] = symbol
    return {"harvest": harvest, "fade": fade, "sweep": sweep}


def positive_symbol_share(events: list[dict[str, Any]]) -> float:
    by: dict[str, list] = {}
    for e in events:
        if e.get("r_multiple") is None:
            continue
        by.setdefault(e.get("symbol") or "?", []).append(e)
    if not by:
        return 0.0
    good = 0
    for rows in by.values():
        avg = float(np.mean([r["r_multiple"] for r in rows]))
        if avg > 0:
            good += 1
    return good / len(by)


def verdict(oos_h: dict, oos_a: dict, oos_b: dict, pos_share: float, sens: dict) -> dict:
    checks = {
        "min_events_150": (oos_h.get("n_resolved") or 0) >= 150,
        "exp_ge_0_25": (oos_h.get("exp_r") or -999) >= 0.25,
        "edge_vs_fade_0_15": (
            (oos_h.get("exp_r") or -999) - (oos_a.get("exp_r") or 0)
        )
        >= 0.15,
        "edge_vs_sweep_0_15": (
            (oos_h.get("exp_r") or -999) - (oos_b.get("exp_r") or 0)
        )
        >= 0.15,
        "pos_symbols_60pct": pos_share >= 0.60,
        "robust_pm20": all(
            (sens[k].get("exp_r") or -999) >= 0.05 for k in ("minus20", "plus20")
        ),
    }
    return {"go": all(checks.values()), "checks": checks}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--months", type=int, default=9)
    ap.add_argument("--max-symbols", type=int, default=30)
    ap.add_argument("--max-extra", type=int, default=20)
    args = ap.parse_args()

    symbols = load_universe(max_extra=args.max_extra)[: args.max_symbols]
    print(f"symbols ({len(symbols)}): {', '.join(symbols)}")
    print(f"months={args.months} cache={CACHE_DIR}")

    params = dict(ih.DEFAULTS)
    all_h: list[dict] = []
    all_a: list[dict] = []
    all_b: list[dict] = []

    for i, sym in enumerate(symbols, 1):
        print(f"[{i}/{len(symbols)}] {sym} …", flush=True)
        try:
            df = fetch_alpaca_5m(sym, months=args.months)
        except Exception as exc:
            print(f"  fetch error: {exc}")
            continue
        if df is None or len(df) < 500:
            print("  skip (insufficient bars)")
            continue
        print(f"  bars={len(df)} {df.index[0]} → {df.index[-1]}")
        pack = run_symbol(sym, df, params)
        print(
            f"  harvest={len(pack['harvest'])} fade={len(pack['fade'])} sweep={len(pack['sweep'])}"
        )
        all_h.extend(pack["harvest"])
        all_a.extend(pack["fade"])
        all_b.extend(pack["sweep"])

    is_h, oos_h = split_time(all_h)
    _, oos_a = split_time(all_a)
    _, oos_b = split_time(all_b)

    # Sensitivity ±20% on OOS window using same event filter via recompute is
    # expensive; approximate by re-scoring stored harvest events is wrong.
    # Re-run only OOS symbols with scaled params on cached frames.
    sens = {"minus20": {"exp_r": None}, "plus20": {"exp_r": None}}
    for label, factor in (("minus20", 0.8), ("plus20", 1.2)):
        scaled = scale_params(params, factor)
        evs: list[dict] = []
        for sym in symbols:
            cache = CACHE_DIR / f"{sym}_5m_{args.months}m.pkl"
            if not cache.exists():
                continue
            df = pd.read_pickle(cache)
            evs.extend(ih.analyze_symbol(df, params=scaled, require_harvest=True))
        _, oos_s = split_time(evs)
        sens[label] = expectancy(oos_s)

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "months": args.months,
        "symbols": symbols,
        "params": params,
        "in_sample_harvest": expectancy(is_h),
        "oos_harvest": expectancy(oos_h),
        "oos_baseline_fade": expectancy(oos_a),
        "oos_baseline_sweep": expectancy(oos_b),
        "oos_slices": report_slices(oos_h),
        "oos_positive_symbol_share": round(positive_symbol_share(oos_h), 4),
        "sensitivity": sens,
    }
    summary["verdict"] = verdict(
        summary["oos_harvest"],
        summary["oos_baseline_fade"],
        summary["oos_baseline_sweep"],
        summary["oos_positive_symbol_share"],
        sens,
    )

    out_path = CACHE_DIR / "report.json"
    out_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n=== REPORT ===")
    print(json.dumps(summary, indent=2))
    print(f"\nWrote {out_path}")
    print("VERDICT:", "GO" if summary["verdict"]["go"] else "NO-GO")
    return 0 if summary["verdict"]["go"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
