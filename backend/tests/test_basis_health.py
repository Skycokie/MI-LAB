"""Basis stale / drift flags (no network)."""

from __future__ import annotations

import unittest

from modules import basis


class EvaluateFlagsTests(unittest.TestCase):
    def test_stale_by_age(self) -> None:
        flags = basis.evaluate_flags(
            age_hours=30,
            app_price_at_cal=100.0,
            raw_app_now=100.1,
            atr=2.0,
            stale_hours=24,
            drift_atr=0.5,
        )
        self.assertTrue(flags["stale"])
        self.assertTrue(flags["needs_attention"])

    def test_fresh_no_drift(self) -> None:
        flags = basis.evaluate_flags(
            age_hours=2,
            app_price_at_cal=100.0,
            raw_app_now=100.2,
            atr=2.0,
            stale_hours=24,
            drift_atr=0.5,
        )
        self.assertFalse(flags["stale"])
        self.assertFalse(flags["possible_drift"])
        self.assertFalse(flags["needs_attention"])

    def test_drift_vs_atr(self) -> None:
        # move 1.2, threshold 0.5 * 2 = 1.0 → drift
        flags = basis.evaluate_flags(
            age_hours=1,
            app_price_at_cal=100.0,
            raw_app_now=101.2,
            atr=2.0,
            stale_hours=24,
            drift_atr=0.5,
        )
        self.assertFalse(flags["stale"])
        self.assertTrue(flags["possible_drift"])
        self.assertTrue(flags["needs_attention"])

    def test_fallback_pct_without_atr(self) -> None:
        # 0.15% of 1000 = 1.5; move 2.0 → drift
        flags = basis.evaluate_flags(
            age_hours=1,
            app_price_at_cal=1000.0,
            raw_app_now=1002.0,
            atr=None,
            stale_hours=24,
            drift_atr=0.5,
        )
        self.assertTrue(flags["possible_drift"])


if __name__ == "__main__":
    unittest.main()
