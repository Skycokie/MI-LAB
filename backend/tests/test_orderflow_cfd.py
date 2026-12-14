"""Capital bid/ask ask_share, stacked imbalance, OF enrich gate."""

from __future__ import annotations

import unittest

from modules import footprint, of_enrich, orderflow


class AskShareTests(unittest.TestCase):
    def test_bid_ask_mid_close_uses_ohlc(self) -> None:
        # Capital Close is mid → fall back to OHLC range share
        share = orderflow.ask_share_bid_ask(
            100.05, 100.0, 100.1, open_=99.5, high=100.5, low=99.5
        )
        # (100.05-99.5)/(100.5-99.5) = 0.55
        self.assertAlmostEqual(share, 0.55, places=5)

    def test_bid_ask_mid_without_ohlc_is_half(self) -> None:
        share = orderflow.ask_share_bid_ask(100.05, 100.0, 100.1)
        self.assertAlmostEqual(share, 0.5, places=5)

    def test_bid_ask_at_ask(self) -> None:
        # True last at ask (not mid) → full ask share
        share = orderflow.ask_share_bid_ask(100.1, 100.0, 100.1)
        self.assertAlmostEqual(share, 1.0, places=5)

    def test_bid_ask_invalid_falls_back_ohlc(self) -> None:
        share = orderflow.ask_share_bid_ask(
            10.0,
            float("nan"),
            float("nan"),
            open_=9.0,
            high=11.0,
            low=9.0,
        )
        # (10-9)/(11-9) = 0.5
        self.assertAlmostEqual(share, 0.5, places=5)


class StackTests(unittest.TestCase):
    def test_three_buying_stack(self) -> None:
        levels = [
            {"price": 3.0, "buying_imbalance": True, "selling_imbalance": False},
            {"price": 2.0, "buying_imbalance": True, "selling_imbalance": False},
            {"price": 1.0, "buying_imbalance": True, "selling_imbalance": False},
        ]
        side, count = footprint.stacked_imbalance(levels)
        self.assertEqual(side, "BUY")
        self.assertEqual(count, 3)

    def test_two_not_enough(self) -> None:
        levels = [
            {"price": 2.0, "buying_imbalance": True, "selling_imbalance": False},
            {"price": 1.0, "buying_imbalance": True, "selling_imbalance": False},
        ]
        side, count = footprint.stacked_imbalance(levels)
        self.assertIsNone(side)
        self.assertEqual(count, 2)

    def test_selling_stack(self) -> None:
        levels = [
            {"price": p, "buying_imbalance": False, "selling_imbalance": True}
            for p in (1.0, 2.0, 3.0, 4.0)
        ]
        side, count = footprint.stacked_imbalance(levels)
        self.assertEqual(side, "SELL")
        self.assertEqual(count, 4)

    def test_mark_stacked_levels(self) -> None:
        levels = [
            {"price": 3.0, "buying_imbalance": True, "selling_imbalance": False},
            {"price": 2.0, "buying_imbalance": True, "selling_imbalance": False},
            {"price": 1.0, "buying_imbalance": True, "selling_imbalance": False},
        ]
        marked = footprint.mark_stacked_levels(levels, "BUY", 3)
        self.assertTrue(all(m["stacked"] for m in marked))


class OfEnrichTests(unittest.TestCase):
    def test_aligned_long_buy(self) -> None:
        self.assertTrue(of_enrich.of_aligned("LONG", "BUY"))
        self.assertFalse(of_enrich.of_aligned("LONG", "SELL"))
        self.assertTrue(of_enrich.of_aligned("SHORT", "SELL"))
        self.assertIsNone(of_enrich.of_aligned("LONG", None))

    def test_htx_hit_unchanged(self) -> None:
        hit = {
            "symbol": "BTC.US",
            "interval": "5m",
            "side": "SHORT",
            "data_source": "htx",
            "grade": "A",
        }
        cache = of_enrich.OfCycleCache()
        out = of_enrich.enrich_hit_with_of(hit, cache)
        self.assertNotIn("of_stacked_side", out)
        self.assertEqual(out["data_source"], "htx")

    def test_capital_hit_enriched(self) -> None:
        hit = {
            "symbol": "GER40",
            "interval": "5m",
            "side": "LONG",
            "data_source": "capital_cfd",
            "grade": "A",
        }

        class FakeCache:
            def get(self, symbol: str, interval: str) -> dict:
                return {
                    "of_stacked_side": "BUY",
                    "of_stacked_count": 3,
                    "of_delta": 120.0,
                    "of_cvd": 500.0,
                    "of_data_source": "capital_cfd",
                    "of_estimated": False,
                }

        out = of_enrich.enrich_hit_with_of(hit, FakeCache())  # type: ignore[arg-type]
        self.assertEqual(out["of_stacked_side"], "BUY")
        self.assertEqual(out["of_stacked_count"], 3)
        self.assertTrue(out["of_aligned"])


if __name__ == "__main__":
    unittest.main()
