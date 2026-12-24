"""Display prices stay on Capital / Watchlist mark (no Yahoo mix)."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import pandas as pd

from modules import basis, entry_scanner, quotes, volume_profile


def _capital_ohlcv(*, close: float = 26000.0, volume: float = 0.0, n: int = 80) -> pd.DataFrame:
    idx = pd.date_range("2026-12-21 08:00", periods=n, freq="5min", tz="UTC")
    return pd.DataFrame(
        {
            "Open": [close] * n,
            "High": [close + 2] * n,
            "Low": [close - 2] * n,
            "Close": [close] * n,
            "Volume": [volume] * n,
        },
        index=idx,
    )


class StampDisplayPriceTests(unittest.TestCase):
    def test_stamps_capital_mark_not_interval_close(self) -> None:
        payload = {
            "current_price": 50836.5,
            "price": 50836.5,
            "data_source": "capital_cfd",
            "live": {
                "current_price": 50836.5,
                "plan": {"entry": 50451.5, "distance_to_entry": 385.0},
            },
        }
        row = {"price": 50803.5, "source": "capital_cfd", "as_of": "2026-12-22T09:00:00Z"}
        with patch.object(quotes, "live_quote_row", return_value=row):
            out = quotes.stamp_display_price("ITA40", payload)
        self.assertEqual(out["current_price"], 50803.5)
        self.assertEqual(out["price"], 50803.5)
        self.assertEqual(out["live"]["current_price"], 50803.5)
        self.assertAlmostEqual(out["live"]["plan"]["distance_to_entry"], 352.0, places=4)

    def test_does_not_stamp_yahoo_over_capital(self) -> None:
        payload = {"current_price": 26035.0, "data_source": "capital_cfd"}
        row = {"price": 25900.0, "source": "yahoo", "as_of": "2026-12-22"}
        with patch.object(quotes, "live_quote_row", return_value=row):
            out = quotes.stamp_display_price("GER40", payload)
        self.assertEqual(out["current_price"], 26035.0)


class BasisPlanKeysTests(unittest.TestCase):
    def test_apply_shifts_entry_stop_target(self) -> None:
        payload = {
            "price": 100.0,
            "entry": 99.0,
            "stop": 98.0,
            "target": 103.0,
            "honest_stop": 97.5,
            "t1": 102.0,
            "t2": 104.0,
        }
        with patch.object(basis, "get_offset", return_value=1.5):
            out = basis.apply("US30", payload)
        self.assertEqual(out["price"], 101.5)
        self.assertEqual(out["entry"], 100.5)
        self.assertEqual(out["stop"], 99.5)
        self.assertEqual(out["target"], 104.5)
        self.assertEqual(out["honest_stop"], 99.0)
        self.assertEqual(out["t1"], 103.5)
        self.assertEqual(out["t2"], 105.5)
        self.assertEqual(out["basis_offset"], 1.5)


class VolumeProfileCapitalTests(unittest.TestCase):
    def test_keeps_capital_with_zero_tick_volume(self) -> None:
        df = _capital_ohlcv(volume=0.0)
        pack = (df, {"epic": "DE40", "note": "test"})
        with patch("modules.capital_data.fetch_capital_bars", return_value=pack):
            got = volume_profile._fetch_capital_chain("GER40", "5m")
        self.assertIsNotNone(got)
        bars, source, _note = got
        self.assertEqual(source, "capital_cfd")
        self.assertFalse(bars.empty)
        self.assertEqual(float(bars["Volume"].sum()), 0.0)

    def test_keeps_capital_with_one_session(self) -> None:
        df = _capital_ohlcv(n=40, volume=10.0)
        pack = (df, {"epic": "IT40", "note": "test"})
        with patch("modules.capital_data.fetch_capital_bars", return_value=pack):
            got = volume_profile._fetch_capital_chain("ITA40", "5m")
        self.assertIsNotNone(got)
        self.assertEqual(got[1], "capital_cfd")


class ScannerSnapshotSyncTests(unittest.TestCase):
    def test_snapshot_refreshes_hit_price_from_quote(self) -> None:
        hit = {
            "symbol": "US30",
            "interval": "15m",
            "price": 49875.3,
            "entry": 49847.8,
            "stop": 49700.0,
            "target": 50000.0,
            "serious": True,
            "data_source": "capital_cfd",
            "depth_atr": 1.0,
            "honest_rr": 2.0,
            "grade": "A",
        }
        row = {"price": 49869.8, "source": "capital_cfd", "as_of": "now"}
        with entry_scanner._lock:
            prev = dict(entry_scanner._snapshot)
            entry_scanner._snapshot["hits"] = [hit]
            entry_scanner._snapshot["hits_serious"] = [hit]
        try:
            with patch.object(quotes, "warm_quotes_async"):
                with patch.object(quotes, "peek_quote_row", return_value=row):
                    with patch.object(quotes, "live_quote_row") as live_mock:
                        with patch.object(basis, "get_offset", return_value=0.0):
                            snap = entry_scanner.get_snapshot()
            live_mock.assert_not_called()
            self.assertEqual(snap["hits"][0]["price"], 49869.8)
            self.assertEqual(snap["hits"][0]["entry"], 49847.8)
            self.assertEqual(snap["hits_serious"][0]["price"], 49869.8)
        finally:
            with entry_scanner._lock:
                entry_scanner._snapshot.clear()
                entry_scanner._snapshot.update(prev)

    def test_snapshot_keeps_scan_price_when_quote_cache_empty(self) -> None:
        hit = {
            "symbol": "US30",
            "interval": "15m",
            "price": 49875.3,
            "entry": 49847.8,
            "serious": True,
            "data_source": "capital_cfd",
        }
        with entry_scanner._lock:
            prev = dict(entry_scanner._snapshot)
            entry_scanner._snapshot["hits"] = [hit]
            entry_scanner._snapshot["hits_serious"] = [hit]
        try:
            with patch.object(quotes, "warm_quotes_async"):
                with patch.object(quotes, "peek_quote_row", return_value=None):
                    with patch.object(quotes, "live_quote_row") as live_mock:
                        with patch.object(basis, "get_offset", return_value=0.0):
                            snap = entry_scanner.get_snapshot()
            live_mock.assert_not_called()
            self.assertEqual(snap["hits"][0]["price"], 49875.3)
        finally:
            with entry_scanner._lock:
                entry_scanner._snapshot.clear()
                entry_scanner._snapshot.update(prev)


if __name__ == "__main__":
    unittest.main()
