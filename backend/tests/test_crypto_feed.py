"""Crypto feed order (HTX first) and price rounding — no network."""

from __future__ import annotations

import unittest
from unittest import mock

import numpy as np
import pandas as pd

from modules import market_data, quotes
from modules import sweep_reclaim as sr


def _htx_frame(n: int = 60, price: float = 0.5337) -> pd.DataFrame:
    """Shape returned by market_data._fetch_htx: lowercase columns, UTC index."""
    idx = pd.date_range("2026-12-06 10:00", periods=n, freq="5min", tz="UTC")
    close = price + np.arange(n) * price * 1e-4
    return pd.DataFrame(
        {
            "open": close,
            "high": close * 1.001,
            "low": close * 0.999,
            "close": close,
            "volume": 1.0,
        },
        index=idx,
    )


def _yahoo_frame(n: int = 60, price: float = 0.53) -> pd.DataFrame:
    return _htx_frame(n, price).rename(
        columns={
            "open": "Open",
            "high": "High",
            "low": "Low",
            "close": "Close",
            "volume": "Volume",
        }
    )


class PriceDecimalsTests(unittest.TestCase):
    def test_crypto_keeps_five_significant_digits(self) -> None:
        cases = [
            ("BTC.US", 46337.53, 2),
            ("BNB.US", 456.07, 2),
            ("SOL.US", 61.73, 3),
            ("LINK.US", 7.6075, 4),
            ("DOT.US", 0.5337, 5),
            ("DOGE.US", 0.049, 6),
            ("PEPE.US", 3.573798e-06, 10),
        ]
        for symbol, price, expected in cases:
            with self.subTest(symbol=symbol):
                self.assertEqual(market_data.price_decimals(symbol, price), expected)

    def test_sub_dollar_levels_stay_distinct(self) -> None:
        dp = market_data.price_decimals("DOT.US", 0.5337)
        entry, stop = 0.5213, 0.5187
        self.assertNotEqual(round(entry, dp), round(stop, dp))
        # The old fixed two decimals collapsed both to 0.52.
        self.assertEqual(round(entry, 2), round(stop, 2))

    def test_non_crypto_unchanged(self) -> None:
        self.assertEqual(market_data.price_decimals("EURUSD", 1.0852), 5)
        self.assertEqual(market_data.price_decimals("GER40", 25828.2), 2)
        self.assertEqual(market_data.price_decimals("SOFI", 15.234), 2)

    def test_bad_price_falls_back_to_two(self) -> None:
        self.assertEqual(market_data.price_decimals("BTC.US", 0.0), 2)
        self.assertEqual(market_data.price_decimals("BTC.US", float("nan")), 2)

    def test_quotes_keep_sub_cent_crypto_prices(self) -> None:
        px_dp, chg_dp = quotes._dp_for("PEPE.US", 3.573798e-06, 1.2e-07)
        self.assertNotEqual(round(3.573798e-06, px_dp), 0.0)
        self.assertNotEqual(round(1.2e-07, chg_dp), 0.0)
        # Never fewer decimals than before; equities are untouched.
        self.assertEqual(quotes._dp_for("BTC.US", 46337.53, 120.0), (2, 2))
        self.assertEqual(quotes._dp_for("SOL.US", 61.73, 0.4), (3, 4))
        self.assertEqual(quotes._dp_for("LINK.US", 7.6075, 0.4), (4, 4))
        self.assertEqual(quotes._dp_for("SOFI", 15.2, 0.3), (4, 4))


class FetchHtxBarsTests(unittest.TestCase):
    def test_non_crypto_never_calls_htx(self) -> None:
        with mock.patch.object(market_data, "_fetch_htx") as fetch:
            self.assertIsNone(market_data.fetch_htx_bars("GER40", "5m", 500))
            self.assertIsNone(market_data.fetch_htx_bars("EURUSD", "5m", 500))
            fetch.assert_not_called()

    def test_returns_yahoo_style_columns(self) -> None:
        with mock.patch.object(market_data, "_fetch_htx", return_value=_htx_frame()):
            df = market_data.fetch_htx_bars("DOT.US", "5m", 500)
        self.assertIsNotNone(df)
        self.assertEqual(list(df.columns), ["Open", "High", "Low", "Close", "Volume"])

    def test_too_few_bars_or_error_gives_none(self) -> None:
        with mock.patch.object(market_data, "_fetch_htx", return_value=_htx_frame(10)):
            self.assertIsNone(market_data.fetch_htx_bars("DOT.US", "5m", 500))
        with mock.patch.object(market_data, "_fetch_htx", return_value=None):
            self.assertIsNone(market_data.fetch_htx_bars("TON.US", "5m", 500))
        with mock.patch.object(market_data, "_fetch_htx", side_effect=RuntimeError("x")):
            self.assertIsNone(market_data.fetch_htx_bars("DOT.US", "5m", 500))


class SweepLoadBarsTests(unittest.TestCase):
    def test_crypto_uses_htx_before_yahoo(self) -> None:
        with (
            mock.patch.object(market_data, "_fetch_htx", return_value=_htx_frame()),
            mock.patch.object(sr, "fetch_intraday") as yahoo,
        ):
            df, meta = sr._load_bars("DOT.US", "5m", max_bars=1000)
            yahoo.assert_not_called()
        self.assertEqual(meta["data_source"], "htx")
        self.assertEqual(meta["feed_symbol"], "dotusdt")
        self.assertEqual(len(df), 60)

    def test_crypto_falls_back_to_yahoo_when_htx_has_no_pair(self) -> None:
        with (
            mock.patch.object(market_data, "_fetch_htx", return_value=None),
            mock.patch.object(
                sr,
                "fetch_intraday",
                return_value=(_yahoo_frame(), "TON11419-USD", None),
            ) as yahoo,
        ):
            df, meta = sr._load_bars("TON.US", "5m", max_bars=1000)
            yahoo.assert_called_once()
        self.assertEqual(meta["data_source"], "yahoo")
        self.assertEqual(len(df), 60)


if __name__ == "__main__":
    unittest.main()
