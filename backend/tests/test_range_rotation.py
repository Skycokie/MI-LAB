"""Unit tests for Initial-Balance range rotation (synthetic, no network)."""

from __future__ import annotations

import unittest

import numpy as np
import pandas as pd

from modules import range_rotation as rr


def _day(
    bars: list[tuple[float, float, float, float]],
    *,
    date: str = "2024-06-03",
    start: str = "09:00",
    spread: float = 2.0,
    tz: str = "Europe/Berlin",
) -> pd.DataFrame:
    idx = pd.date_range(
        f"{date} {start}", periods=len(bars), freq="5min", tz=tz
    )
    o, h, l, c = zip(*bars)
    df = pd.DataFrame(
        {"Open": o, "High": h, "Low": l, "Close": c}, index=idx
    )
    half = spread / 2
    for mid, bid, ask in (
        ("Open", "BidOpen", "AskOpen"),
        ("High", "BidHigh", "AskHigh"),
        ("Low", "BidLow", "AskLow"),
        ("Close", "BidClose", "AskClose"),
    ):
        df[bid] = df[mid] - half
        df[ask] = df[mid] + half
    df["Volume"] = 100.0
    return df


def _flat(n: int, px: float, wiggle: float = 5.0) -> list[tuple]:
    out = []
    for i in range(n):
        o = px + (1 if i % 2 == 0 else -1) * wiggle * 0.2
        c = px + (1 if i % 2 else -1) * wiggle * 0.2
        out.append((o, max(o, c) + wiggle * 0.3, min(o, c) - wiggle * 0.3, c))
    return out


class RangeRotationTests(unittest.TestCase):
    def test_equilibrium_day_takes_edge_trades(self) -> None:
        # IB 100m = 20 bars: high 100, low 70 → width 30. ATR ~10 → 3 ATR.
        atr = 10.0
        ib = []
        # climb to 100 then down to 70 within IB
        for i in range(10):
            px = 85 + i * 1.5
            ib.append((px, px + 2, px - 1, px + 1))
        ib[-1] = (98, 100, 97, 99)  # IB high 100
        for i in range(10):
            px = 95 - i * 2.5
            ib.append((px, px + 1, px - 2, px - 1))
        ib[-1] = (72, 73, 70, 71)  # IB low 70

        post = []
        # first top touch at IB high (test 1)
        post.append((95, 100.2, 93, 96))
        post += _flat(3, 90, 4)
        # second top touch with rejection wick (test 2 → SHORT)
        post.append((94, 100.8, 88, 91))  # long upper wick, close mid/low
        # move to bottom for target
        for i in range(8):
            px = 91 - i * 2.5
            post.append((px, px + 1, px - 2, px - 1.5))
        # should hit 70

        day = _day(ib + post)
        atr_s = np.full(len(day), atr)
        trades = rr.simulate_day(
            day, atr_s, symbol="GER40",
            params={**rr.DEFAULTS, "ib_minutes": 100, "min_width_atr": 2.5,
                    "reject_wick_frac": 0.4},
            include_us_sweep=False, target_mode="opposite",
        )
        shorts = [t for t in trades if t["side"] == "SHORT"]
        self.assertTrue(shorts, f"expected SHORT edge trade, got {trades}")
        self.assertEqual(shorts[0]["setup"], "EDGE_TOP")
        self.assertGreater(shorts[0]["r"], 0)

    def test_trend_day_invalidates_and_skips_fade(self) -> None:
        atr = 10.0
        # IB width 30
        ib = [(80, 85, 79, 84)] * 10 + [(84, 100, 83, 99)] + [(99, 100, 70, 71)] + [(71, 72, 70, 71)] * 8
        # strong breakout up and stay up — top invalidated, no short fade
        post = []
        for i in range(20):
            px = 100 + i * 3
            post.append((px, px + 2, px - 1, px + 1.5))
        day = _day(ib + post)
        atr_s = np.full(len(day), atr)
        trades = rr.simulate_day(
            day, atr_s, symbol="GER40",
            params={**rr.DEFAULTS, "ib_minutes": 100, "min_width_atr": 2.5},
            include_us_sweep=False,
        )
        shorts = [t for t in trades if t["side"] == "SHORT"]
        self.assertFalse(shorts, f"trend day should not short-fade, got {shorts}")

    def test_ib_does_not_use_future_bars(self) -> None:
        bars = [(100, 101, 99, 100)] * 40
        day = _day(bars)
        # Spike far above after IB window — must not raise IB high
        day.iloc[25, day.columns.get_loc("High")] = 200
        ib = rr.initial_balance(day, 100, (9, 0))
        assert ib is not None
        self.assertLess(ib["high"], 110)
        self.assertEqual(ib["end_idx"], 19)  # 100min / 5min - 1

    def test_bid_ask_costs_widen_entry(self) -> None:
        atr = 10.0
        ib = [(85, 86, 84, 85)] * 9 + [(98, 100, 97, 99)] + [(72, 73, 70, 71)] * 10
        post = [(95, 100.2, 93, 96), (90, 91, 89, 90), (90, 91, 89, 90),
                (94, 100.8, 88, 91)]
        # path to target
        for i in range(10):
            px = 91 - i * 2.2
            post.append((px, px + 1, px - 2, px - 1))
        day = _day(ib + post, spread=4.0)
        atr_s = np.full(len(day), atr)
        trades = rr.simulate_day(
            day, atr_s, symbol="GER40",
            params={**rr.DEFAULTS, "ib_minutes": 100, "min_width_atr": 2.5,
                    "reject_wick_frac": 0.4},
            include_us_sweep=False,
        )
        self.assertTrue(trades)
        t = trades[0]
        # SHORT entry must be BidClose of signal bar, not mid Close
        sig = day.iloc[t["entry_idx"]]
        self.assertAlmostEqual(t["entry"], float(sig["BidClose"]), places=5)

    def test_narrow_ib_skipped(self) -> None:
        atr = 10.0
        # width only 15 = 1.5 ATR
        ib = [(90, 95, 89, 94)] * 10 + [(85, 86, 80, 81)] * 10
        post = _flat(30, 88, 3)
        day = _day(ib + post)
        atr_s = np.full(len(day), atr)
        trades = rr.simulate_day(
            day, atr_s, symbol="GER40",
            params={**rr.DEFAULTS, "ib_minutes": 100, "min_width_atr": 3.0},
            require_width=True,
        )
        self.assertEqual(trades, [])


if __name__ == "__main__":
    unittest.main()
