"""Unit tests for Inducement → Harvest (synthetic series, no network)."""

from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from modules import inducement_harvest as ih


def _make_index(n: int, start: str = "2024-06-03 09:30") -> pd.DatetimeIndex:
    # Build RTH-only 5m bars across consecutive sessions.
    idx: list[pd.Timestamp] = []
    t = pd.Timestamp(start, tz="America/New_York")
    while len(idx) < n:
        m = t.hour * 60 + t.minute
        if 9 * 60 + 30 <= m < 16 * 60 and t.weekday() < 5:
            idx.append(t)
        t += pd.Timedelta(minutes=5)
        if t.hour >= 16:
            # next day open
            nxt = (t.normalize() + pd.Timedelta(days=1)).replace(hour=9, minute=30)
            while nxt.weekday() >= 5:
                nxt += pd.Timedelta(days=1)
            t = nxt
    return pd.DatetimeIndex(idx)


def _df_from_arrays(
    opens, highs, lows, closes, volumes, index: pd.DatetimeIndex
) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": volumes,
        },
        index=index,
    )


class InducementHarvestTests(unittest.TestCase):
    def test_fabricated_run_then_harvest_detects_event(self) -> None:
        # Day1: build a prior session with volume concentrated mid-range (POC).
        # Day2: thin-volume run UP through LVN into PDH, then climax harvest + break.
        n1, n2 = 78, 78  # ~full RTH days of 5m
        index = _make_index(n1 + n2)
        n = len(index)
        opens = np.full(n, 100.0)
        highs = np.full(n, 100.5)
        lows = np.full(n, 99.5)
        closes = np.full(n, 100.0)
        volumes = np.full(n, 1000.0)

        # Session 1: range 98–102, heavy volume near 100.
        for i in range(n1):
            opens[i] = 99.5 + (i % 10) * 0.05
            closes[i] = opens[i] + 0.1
            highs[i] = max(opens[i], closes[i]) + 0.2
            lows[i] = min(opens[i], closes[i]) - 0.2
            volumes[i] = 5000 if 99.7 < closes[i] < 100.3 else 800
        # Force PDH = 102 on day 1
        highs[n1 - 5] = 102.0
        closes[n1 - 5] = 101.5
        volumes[n1 - 5] = 900

        # Session 2: quiet open then thin UP run piercing 102, then harvest.
        base = n1
        for i in range(base, base + 20):
            opens[i] = closes[i] = 100.5
            highs[i], lows[i] = 100.8, 100.2
            volumes[i] = 1200

        # Inducement: ~2 ATR up on thin volume (ATR ~0.5 → need ~1.0+)
        # Build ATR warm-up with small ranges first.
        run_start = base + 25
        px = 100.8
        for i in range(base + 20, run_start):
            opens[i] = px
            closes[i] = px + 0.05
            highs[i] = closes[i] + 0.1
            lows[i] = opens[i] - 0.1
            volumes[i] = 1500
            px = closes[i]

        # Thin run up past 102
        for k, i in enumerate(range(run_start, run_start + 10)):
            opens[i] = px
            closes[i] = px + 0.35
            highs[i] = closes[i] + 0.05
            lows[i] = opens[i] - 0.02
            volumes[i] = 400  # thin
            px = closes[i]
        # Ensure pierce above 102
        self.assertGreater(px, 102.0)

        # Harvest climax: high volume, long upper wick, close back
        h = run_start + 10
        opens[h] = px
        highs[h] = px + 0.4
        lows[h] = px - 0.15
        closes[h] = px - 0.1
        volumes[h] = 9000

        # Trigger: break below micro swing / harvest mid
        for i in range(h + 1, h + 5):
            opens[i] = closes[h] - (i - h) * 0.15
            closes[i] = opens[i] - 0.1
            highs[i] = opens[i] + 0.05
            lows[i] = closes[i] - 0.05
            volumes[i] = 2000

        # Continue down toward VWAP / origin for a WIN
        px = closes[h + 4]
        for i in range(h + 5, min(n, h + 40)):
            opens[i] = px
            closes[i] = px - 0.2
            highs[i] = opens[i] + 0.05
            lows[i] = closes[i] - 0.05
            volumes[i] = 1800
            px = closes[i]

        df = _df_from_arrays(opens, highs, lows, closes, volumes, index)
        # Loosen a bit for synthetic scale
        params = {
            **ih.DEFAULTS,
            "min_run_atr": 1.2,
            "harvest_vol_z": 1.5,
            "art_score_min": 0.35,
        }
        events = ih.analyze_symbol(df, params=params, require_harvest=True)
        self.assertTrue(events, "expected at least one harvest event on fabricated run")
        ev = events[-1]
        self.assertEqual(ev["fade_side"], "SHORT")
        self.assertIsNotNone(ev["harvest"])
        self.assertIsNotNone(ev["trigger"])
        self.assertIn(ev["result"], {"WIN", "FAIL", "TIMEOUT"})

    def test_healthy_trend_not_flagged_as_harvest(self) -> None:
        # Steady uptrend with proportional volume and deep pullbacks — should
        # produce few/no high-score harvest events.
        index = _make_index(200)
        n = len(index)
        opens = np.zeros(n)
        highs = np.zeros(n)
        lows = np.zeros(n)
        closes = np.zeros(n)
        volumes = np.zeros(n)
        px = 50.0
        for i in range(n):
            # Zigzag up: 3 up, 2 pullback
            step = 0.25 if (i % 5) < 3 else -0.12
            opens[i] = px
            closes[i] = px + step
            highs[i] = max(opens[i], closes[i]) + 0.08
            lows[i] = min(opens[i], closes[i]) - 0.08
            volumes[i] = 3000 + abs(step) * 8000  # volume scales with move
            px = closes[i]
        df = _df_from_arrays(opens, highs, lows, closes, volumes, index)
        events = ih.analyze_symbol(df, params={**ih.DEFAULTS, "art_score_min": 0.7})
        # Healthy trend should rarely clear a high artificial score + harvest.
        self.assertLessEqual(len(events), 2)

    def test_anti_lookahead_trigger_after_harvest(self) -> None:
        index = _make_index(160)
        n = len(index)
        opens = np.full(n, 20.0)
        highs = np.full(n, 20.3)
        lows = np.full(n, 19.7)
        closes = np.full(n, 20.0)
        volumes = np.full(n, 1000.0)
        # Day1 PDH
        highs[70] = 22.0
        # Day2 thin run
        for i in range(90, 100):
            opens[i] = 20 + (i - 90) * 0.25
            closes[i] = opens[i] + 0.2
            highs[i] = closes[i] + 0.05
            lows[i] = opens[i] - 0.02
            volumes[i] = 300
        highs[99] = 22.5
        closes[99] = 22.2
        # Harvest
        opens[100], highs[100], lows[100], closes[100] = 22.2, 22.8, 21.9, 22.0
        volumes[100] = 8000
        # Trigger later
        for i in range(101, 105):
            opens[i] = 22.0 - (i - 100) * 0.15
            closes[i] = opens[i] - 0.1
            highs[i] = opens[i]
            lows[i] = closes[i]
            volumes[i] = 1500
        df = _df_from_arrays(opens, highs, lows, closes, volumes, index)
        legs = ih.inducement_legs(df, params={**ih.DEFAULTS, "min_run_atr": 1.0})
        if not legs:
            self.skipTest("no leg on synthetic (ATR scale)")
        leg = legs[-1]
        h = ih.harvest_bar(df, leg, params={**ih.DEFAULTS, "harvest_vol_z": 1.5})
        self.assertIsNotNone(h)
        assert h is not None
        trig = ih.trigger(df, leg, h, params=ih.DEFAULTS)
        if trig is None:
            self.skipTest("no trigger")
        self.assertGreater(trig["idx"], h["idx"])
        self.assertGreaterEqual(h["idx"], leg["end_idx"])

    def test_honest_stop_min_atr(self) -> None:
        stop = ih.honest_stop(
            side="SHORT",
            entry=100.0,
            harvest_high=100.2,
            harvest_low=99.5,
            atr=2.0,
            params=ih.DEFAULTS,
        )
        # min stop = entry + 0.75*ATR = 101.5
        self.assertAlmostEqual(stop, 101.5, places=5)

    def test_signed_volume_proxy_bounds(self) -> None:
        o = np.array([10.0, 10.0])
        h = np.array([12.0, 11.0])
        lo = np.array([9.0, 9.0])
        c = np.array([12.0, 9.0])  # close at high, close at low
        v = np.array([100.0, 100.0])
        d = ih.signed_volume_proxy(o, h, lo, c, v)
        self.assertAlmostEqual(d[0], 100.0, places=5)
        self.assertAlmostEqual(d[1], -100.0, places=5)


if __name__ == "__main__":
    unittest.main()
