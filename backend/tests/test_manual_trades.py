"""Manual XTB trade mirror — SQLite unit tests with injected prices."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from modules import manual_trades as mt


class ManualTradesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db = Path(self._tmp.name) / "manual_trades.db"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_open_buy_and_block_duplicate(self) -> None:
        t = mt.open_trade("GER40", "BUY", db_path=self.db, price=24000.0, source="test")
        self.assertEqual(t["status"], "OPEN")
        self.assertEqual(t["side"], "BUY")
        self.assertEqual(t["entry_price"], 24000.0)
        self.assertEqual(t["symbol"], "GER40")
        self.assertIsNone(t["forecast"])
        self.assertIsInstance(t["entry_chart_at"], int)
        self.assertGreater(t["entry_chart_at"], t["entry_at"])

        with self.assertRaises(mt.ManualTradeError) as ctx:
            mt.open_trade("GER40", "SELL", db_path=self.db, price=24100.0, source="test")
        self.assertEqual(ctx.exception.status_code, 409)

        # Different symbol is fine
        other = mt.open_trade(
            "EURUSD", "SELL", db_path=self.db, price=1.085, source="test"
        )
        self.assertEqual(other["symbol"], "EURUSD")
        self.assertEqual(other["side"], "SELL")

        opens = mt.list_trades(status="OPEN", db_path=self.db)
        self.assertEqual(len(opens), 2)

    def test_close_buy_pnl_positive_and_negative(self) -> None:
        t = mt.open_trade("GER40", "BUY", db_path=self.db, price=100.0, source="test")
        closed = mt.close_trade(t["id"], db_path=self.db, price=105.0, source="test")
        self.assertEqual(closed["status"], "CLOSED")
        self.assertEqual(closed["exit_price"], 105.0)
        self.assertAlmostEqual(closed["pnl_points"], 5.0)
        self.assertAlmostEqual(closed["pnl_pct"], 5.0)
        self.assertGreaterEqual(closed["duration_sec"], 0.0)
        self.assertIsInstance(closed["exit_chart_at"], int)

        t2 = mt.open_trade("GER40", "BUY", db_path=self.db, price=100.0, source="test")
        closed2 = mt.close_trade(t2["id"], db_path=self.db, price=97.0, source="test")
        self.assertAlmostEqual(closed2["pnl_points"], -3.0)
        self.assertAlmostEqual(closed2["pnl_pct"], -3.0)

    def test_close_sell_sign_and_reject_double_close(self) -> None:
        t = mt.open_trade("USA500", "SELL", db_path=self.db, price=5000.0, source="test")
        # Price drops → SELL profits
        win = mt.close_trade(t["id"], db_path=self.db, price=4950.0, source="test")
        self.assertAlmostEqual(win["pnl_points"], 50.0)
        self.assertAlmostEqual(win["pnl_pct"], 1.0)

        with self.assertRaises(mt.ManualTradeError) as ctx:
            mt.close_trade(t["id"], db_path=self.db, price=4900.0, source="test")
        self.assertEqual(ctx.exception.status_code, 409)

        # Price rises → SELL loses
        t2 = mt.open_trade("USA500", "SELL", db_path=self.db, price=5000.0, source="test")
        loss = mt.close_trade(t2["id"], db_path=self.db, price=5100.0, source="test")
        self.assertAlmostEqual(loss["pnl_points"], -100.0)
        self.assertAlmostEqual(loss["pnl_pct"], -2.0)

    def test_unrealized_helper(self) -> None:
        t = mt.open_trade("BTC.US", "BUY", db_path=self.db, price=100000.0, source="test")
        pts, pct = mt.unrealized_pnl(t, 101000.0)
        self.assertAlmostEqual(pts, 1000.0)
        self.assertAlmostEqual(pct, 1.0)

        pts2, pct2 = mt.unrealized_pnl({**t, "side": "SELL"}, 99000.0)
        self.assertAlmostEqual(pts2, 1000.0)
        self.assertAlmostEqual(pct2, 1.0)

    def test_invalid_side_and_missing(self) -> None:
        with self.assertRaises(mt.ManualTradeError):
            mt.open_trade("GER40", "HOLD", db_path=self.db, price=1.0, source="test")
        with self.assertRaises(mt.ManualTradeError) as ctx:
            mt.close_trade(99999, db_path=self.db, price=1.0, source="test")
        self.assertEqual(ctx.exception.status_code, 404)

    def test_set_forecast_save_overwrite_and_reject_closed(self) -> None:
        t = mt.open_trade("GER40", "BUY", db_path=self.db, price=100.0, source="test")
        snap = {
            "anchor_time": 1_700_000_000,
            "interval": "5m",
            "anchor_price": 100.0,
            "atr": 10.0,
            "scenarios": [{"id": "continuation"}],
        }
        saved = mt.set_forecast(t["id"], snap, db_path=self.db)
        self.assertEqual(saved["forecast"]["interval"], "5m")
        self.assertEqual(saved["forecast"]["anchor_price"], 100.0)

        snap2 = {**snap, "interval": "1m", "anchor_price": 101.0}
        overwritten = mt.set_forecast(t["id"], snap2, db_path=self.db)
        self.assertEqual(overwritten["forecast"]["interval"], "1m")
        self.assertEqual(overwritten["forecast"]["anchor_price"], 101.0)

        mt.close_trade(t["id"], db_path=self.db, price=102.0, source="test")
        with self.assertRaises(mt.ManualTradeError) as ctx:
            mt.set_forecast(t["id"], snap, db_path=self.db)
        self.assertEqual(ctx.exception.status_code, 409)

    def test_migrate_legacy_db_without_forecast_column(self) -> None:
        """Opening a DB created before forecast_json still works."""
        conn = sqlite3.connect(self.db)
        conn.executescript(
            """
            CREATE TABLE manual_trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                entry_price REAL NOT NULL,
                entry_at REAL NOT NULL,
                entry_ro TEXT,
                entry_source TEXT,
                status TEXT NOT NULL DEFAULT 'OPEN',
                exit_price REAL,
                exit_at REAL,
                exit_ro TEXT,
                exit_source TEXT,
                pnl_points REAL,
                pnl_pct REAL,
                duration_sec REAL
            );
            """
        )
        conn.execute(
            """
            INSERT INTO manual_trades
            (symbol, side, entry_price, entry_at, entry_ro, entry_source, status)
            VALUES ('GER40', 'BUY', 100.0, 1700000000.0, 'x', 'test', 'OPEN')
            """
        )
        conn.commit()
        conn.close()

        opens = mt.list_trades(status="OPEN", db_path=self.db)
        self.assertEqual(len(opens), 1)
        self.assertIsNone(opens[0]["forecast"])
        self.assertIsInstance(opens[0]["entry_chart_at"], int)

        updated = mt.set_forecast(
            opens[0]["id"],
            {"interval": "5m", "anchor_price": 100.0, "scenarios": []},
            db_path=self.db,
        )
        self.assertEqual(updated["forecast"]["interval"], "5m")


if __name__ == "__main__":
    unittest.main()
