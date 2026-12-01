"""Sweep & Reclaim unit tests on synthetic OHLC (no network)."""

from __future__ import annotations

import unittest

import numpy as np

from modules import sweep_reclaim as sr


def _atr_const(n: int, value: float = 10.0) -> np.ndarray:
    return np.full(n, value, dtype=float)


class SweepReclaimTests(unittest.TestCase):
    def test_bullish_sweep_win_after_reclaim_displacement(self) -> None:
        # Mechanical series (L=2):
        # - swing high 130 at bar 5
        # - swing low 100 at bar 12
        # - SSL sweep at bar 25 (wick 95, close > 100)
        # - reclaim + bullish FVG, then hit 130 before re-breaking wick
        n = 55
        opens = np.full(n, 110.0)
        highs = np.full(n, 112.0)
        lows = np.full(n, 108.0)
        closes = np.full(n, 110.0)

        path = [
            (110, 112, 109, 111),
            (111, 114, 110, 113),
            (113, 116, 112, 115),
            (115, 118, 114, 117),
            (117, 122, 116, 120),
            (120, 130, 119, 128),  # 5 swing high
            (128, 129, 124, 125),
            (125, 126, 121, 122),
            (122, 123, 118, 119),
            (119, 120, 114, 115),
            (115, 116, 110, 111),
            (111, 112, 106, 107),
            (107, 108, 100, 102),  # 12 swing low
            (102, 106, 101, 105),
            (105, 108, 103, 107),
            (107, 110, 105, 109),
        ]
        for i, (o, h, lo, c) in enumerate(path):
            opens[i], highs[i], lows[i], closes[i] = o, h, lo, c

        for i in range(16, 25):
            opens[i], highs[i], lows[i], closes[i] = 108, 111, 105, 109

        # Sweep SSL 100
        opens[25], highs[25], lows[25], closes[25] = 104, 106, 95, 101
        # Reclaim
        opens[26], highs[26], lows[26], closes[26] = 101, 109, 100.5, 108
        # Impulse / FVG (gap over bar 26 high)
        opens[27], highs[27], lows[27], closes[27] = 108, 114, 107, 113
        opens[28], highs[28], lows[28], closes[28] = 113, 120, 115, 119

        for i in range(29, 40):
            opens[i] = 119 + (i - 29) * 1.5
            closes[i] = opens[i] + 1
            highs[i] = closes[i] + 1
            lows[i] = opens[i] - 1
        highs[35] = 131
        closes[35] = 130

        for i in range(40, n):
            opens[i], highs[i], lows[i], closes[i] = 128, 129, 126, 127

        atr = _atr_const(n, 8.0)
        events = sr.build_events(
            opens, highs, lows, closes, atr, swing_len=2, horizon=24, dp=2
        )
        bull = [e for e in events if e["type"] == "BULLISH_SWEEP"]
        self.assertTrue(bull, "expected at least one SSL sweep")
        hit = next((e for e in bull if e["wick"] <= 96), bull[-1])
        self.assertEqual(hit["result"], "WIN")
        self.assertIsNotNone(hit["reclaim_idx"])

    def test_reclaim_and_label_helpers(self) -> None:
        """Direct helpers: reclaim+displacement and WIN labeling without swing detect."""
        n = 30
        opens = np.full(n, 100.0)
        highs = np.full(n, 102.0)
        lows = np.full(n, 98.0)
        closes = np.full(n, 100.0)
        atr = _atr_const(n, 5.0)
        sweep = {
            "idx": 5,
            "type": "BULLISH_SWEEP",
            "side": "LONG",
            "level": 100.0,
            "wick": 95.0,
            "atr": 5.0,
            "depth_atr": 1.0,
        }
        # reclaim at 6, bullish FVG impulse at 8
        closes[6] = 101
        highs[6] = 102
        lows[6] = 99
        opens[7], highs[7], lows[7], closes[7] = 102, 105, 101, 104
        opens[8], highs[8], lows[8], closes[8] = 104, 110, 106, 109  # gap vs bar6 high
        # hit target 115 at bar 12, never rebreak 95
        for i in range(9, 15):
            highs[i] = 112 + i
            lows[i] = 100
            closes[i] = 111
        highs[12] = 116

        fvgs = sr.detect_fvg_impulses(opens, highs, lows, closes, atr, min_atr_mult=0.1)
        reclaim = sr.analyze_reclaim_displacement(
            sweep, opens, highs, lows, closes, structure_events=[], fvg_impulses=fvgs
        )
        self.assertEqual(reclaim["reclaim_idx"], 6)
        self.assertTrue(reclaim["displacement"])
        out = sr.label_outcome(sweep, highs, lows, target=115.0, horizon=24)
        self.assertEqual(out["result"], "WIN")
        self.assertGreater(out["r_multiple"], 0)

    def test_bearish_sweep_fail_on_wick_rebreak(self) -> None:
        n = 50
        opens = np.full(n, 200.0)
        highs = np.full(n, 202.0)
        lows = np.full(n, 198.0)
        closes = np.full(n, 200.0)

        # Swing high at bar 10 = 220
        for i in range(0, 20):
            opens[i] = 210 + (i % 3)
            closes[i] = opens[i] - 1
            highs[i] = opens[i] + 2
            lows[i] = opens[i] - 2
        highs[10] = 220
        lows[10] = 215
        opens[10] = 216
        closes[10] = 217

        for i in range(20, 28):
            opens[i] = 210
            closes[i] = 209
            highs[i] = 212
            lows[i] = 208

        # BSL sweep at 30: wick 225, close back under 220
        opens[30] = 218
        highs[30] = 225
        lows[30] = 217
        closes[30] = 219

        # Continuation up — re-breaks wick → FAIL
        for i in range(31, 40):
            opens[i] = 220 + (i - 31)
            closes[i] = opens[i] + 1
            highs[i] = closes[i] + 2
            lows[i] = opens[i] - 1
        highs[33] = 228  # rebreak wick 225

        for i in range(40, n):
            opens[i] = 222
            closes[i] = 221
            highs[i] = 223
            lows[i] = 220

        atr = _atr_const(n, 5.0)
        events = sr.build_events(
            opens, highs, lows, closes, atr, swing_len=2, horizon=24, dp=2
        )
        bear = [e for e in events if e["type"] == "BEARISH_SWEEP"]
        self.assertTrue(bear, "expected BSL sweep")
        hit = next((e for e in bear if e["wick"] >= 224), bear[-1])
        self.assertEqual(hit["result"], "FAIL")
        self.assertEqual(hit["r_multiple"], -1.0)

    def test_label_outcome_no_lookahead_past_horizon(self) -> None:
        # Target only appears after horizon → TIMEOUT, not WIN
        n = 40
        highs = np.full(n, 110.0)
        lows = np.full(n, 100.0)
        sweep = {
            "idx": 10,
            "side": "LONG",
            "level": 105.0,
            "wick": 98.0,
            "atr": 5.0,
        }
        # Within horizon (11..34) never hit 120 and never break 98
        for i in range(11, 35):
            highs[i] = 112
            lows[i] = 100
        # After horizon would hit target — must not count
        highs[36] = 125
        out = sr.label_outcome(sweep, highs, lows, target=120.0, horizon=24)
        self.assertEqual(out["result"], "TIMEOUT")
        self.assertIsNone(out["r_multiple"])

    def test_aggregate_stats_marks_small_sample(self) -> None:
        events = [
            {
                "category": "shallow|disp|aligned|kz",
                "result": "WIN",
                "r_multiple": 1.5,
                "displacement": True,
                "reclaim_idx": 1,
            },
            {
                "category": "shallow|disp|aligned|kz",
                "result": "FAIL",
                "r_multiple": -1.0,
                "displacement": True,
                "reclaim_idx": 2,
            },
        ]
        stats = sr.aggregate_stats(events)
        cat = next(c for c in stats["categories"] if c["key"] == "shallow|disp|aligned|kz")
        self.assertTrue(cat["small_sample"])
        self.assertEqual(cat["grade"], "C")
        self.assertEqual(cat["n"], 2)


if __name__ == "__main__":
    unittest.main()
