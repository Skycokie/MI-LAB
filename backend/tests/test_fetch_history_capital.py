"""fetch_history prefers Capital CFD over Yahoo for mapped epics."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import pandas as pd

from modules import market_data


def _ohlcv(n: int = 40, close: float = 18000.0) -> pd.DataFrame:
    idx = pd.date_range("2026-12-01", periods=n, freq="5min", tz="UTC")
    return pd.DataFrame(
        {
            "Open": [close] * n,
            "High": [close + 1] * n,
            "Low": [close - 1] * n,
            "Close": [close] * n,
            "Volume": [10.0] * n,
        },
        index=idx,
    )


class FetchHistoryCapitalTests(unittest.TestCase):
    @patch("modules.capital_data.fetch_capital_bars")
    @patch("modules.capital_data.capital_epic", return_value="DE40")
    @patch("modules.capital_data.capital_configured", return_value=True)
    @patch.object(market_data, "_fetch_yahoo")
    def test_ger40_uses_capital(
        self,
        yahoo_mock,
        _cfg,
        _epic,
        cap_mock,
    ) -> None:
        cap_mock.return_value = (_ohlcv(), {"epic": "DE40", "note": "test"})
        df, source = market_data.fetch_history("GER40", "^GDAXI", "5m", 120)
        self.assertEqual(source, "capital_cfd")
        self.assertGreaterEqual(len(df), 32)
        self.assertIn("close", df.columns)
        yahoo_mock.assert_not_called()

    @patch("modules.capital_data.fetch_capital_bars", return_value=None)
    @patch("modules.capital_data.capital_epic", return_value="DE40")
    @patch("modules.capital_data.capital_configured", return_value=True)
    @patch.object(market_data, "_fetch_yahoo")
    def test_falls_back_yahoo_when_capital_down(
        self,
        yahoo_mock,
        _cfg,
        _epic,
        _cap,
    ) -> None:
        yahoo_mock.return_value = market_data._normalize_ohlcv(_ohlcv(close=17900.0))
        df, source = market_data.fetch_history("GER40", "^GDAXI", "5m", 120)
        self.assertEqual(source, "yahoo")
        self.assertFalse(df.empty)
        yahoo_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
