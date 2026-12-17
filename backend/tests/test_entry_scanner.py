"""Live entry-scanner universe + hit gate (no network)."""

from __future__ import annotations

import unittest

from modules import entry_scanner
from modules.scan_universe import SCAN_SYMBOLS, is_live_feed, scan_symbols


class ScanUniverseTests(unittest.TestCase):
    def test_capital_htx_and_alpaca_present(self) -> None:
        for sym in (
            "GER40",
            "EURUSD",
            "GASOLINE",
            "BTC.US",
            "ETH.US",
            "XAUUSD",
            "JPN225",
            "ADS.DE",
            "SAP.DE",
            "NVDA",
            "AAPL",
            "SPY",
        ):
            self.assertIn(sym, SCAN_SYMBOLS)

    def test_covers_full_capital_and_htx_maps(self) -> None:
        from modules.capital_data import EPIC_MAP, capital_epic
        from modules.market_data import _HTX_BASES

        symbols = set(scan_symbols())
        epics = {capital_epic(s) for s in symbols}
        for display, epic in EPIC_MAP.items():
            self.assertIn(
                epic,
                epics,
                msg=f"Capital epic {epic} ({display}) missing from scan universe",
            )
        for base in _HTX_BASES:
            if base == "XBT":
                continue
            self.assertIn(f"{base}.US", symbols)

    def test_yahoo_only_broker_suffix_excluded(self) -> None:
        # Broker CFD equity aliases that are not in the Alpaca US file.
        for sym in ("NVDA.US", "ADSK.US", "TSLA.US"):
            self.assertNotIn(sym, SCAN_SYMBOLS)

    def test_live_feed_gate(self) -> None:
        self.assertTrue(is_live_feed("capital_cfd"))
        self.assertTrue(is_live_feed("htx"))
        self.assertTrue(is_live_feed("alpaca"))
        self.assertTrue(is_live_feed("alpaca_iex"))
        self.assertTrue(is_live_feed("alpaca_iex_rest"))
        self.assertFalse(is_live_feed("yahoo"))
        self.assertFalse(is_live_feed(None))


def _payload(
    *,
    source: str,
    state: str,
    grade: str,
    rr: float = 1.5,
    depth_atr: float = 0.9,
) -> dict:
    return {
        "data_source": source,
        "feed_symbol": "GASOLINE",
        "last_bar_time_ro": "2026-12-08 08:35",
        "current_price": 2.43,
        "htf_trend": "BEARISH",
        "killzone": None,
        "live": {
            "state": state,
            "label": "Zonă de intrare",
            "grade": grade,
            "sweep": {
                "depth_atr": depth_atr,
                "depth_bucket": "deep" if depth_atr >= 0.5 else "shallow",
            },
            "plan": {
                "side": "SHORT",
                "entry": 2.44,
                "stop": 2.48,
                "honest_stop": 2.49,
                "t1": 2.38,
                "honest_rr1": rr,
                "t2": None,
                "honest_rr2": None,
            },
        },
    }


class EntryHitTests(unittest.TestCase):
    def test_keeps_live_entry_zone_ab(self) -> None:
        hit = entry_scanner.hit_from_payload(
            "GASOLINE", "5m", _payload(source="capital_cfd", state="ENTRY_ZONE", grade="A")
        )
        assert hit is not None
        self.assertEqual(hit["symbol"], "GASOLINE")
        self.assertEqual(hit["grade"], "A")
        self.assertEqual(hit["data_source"], "capital_cfd")
        self.assertEqual(hit["target_rr"], 1.5)

    def test_keeps_alpaca_entry_zone(self) -> None:
        hit = entry_scanner.hit_from_payload(
            "NVDA", "5m", _payload(source="alpaca", state="ENTRY_ZONE", grade="B")
        )
        assert hit is not None
        self.assertEqual(hit["symbol"], "NVDA")
        self.assertEqual(hit["data_source"], "alpaca")

    def test_drops_yahoo_even_if_entry_zone(self) -> None:
        hit = entry_scanner.hit_from_payload(
            "NVDA.US", "5m", _payload(source="yahoo", state="ENTRY_ZONE", grade="A")
        )
        self.assertIsNone(hit)

    def test_drops_grade_c_and_wait(self) -> None:
        self.assertIsNone(
            entry_scanner.hit_from_payload(
                "GER40", "5m", _payload(source="capital_cfd", state="ENTRY_ZONE", grade="C")
            )
        )
        self.assertIsNone(
            entry_scanner.hit_from_payload(
                "GER40", "5m", _payload(source="capital_cfd", state="WAIT", grade="A")
            )
        )

    def test_exposes_depth_and_honest_rr(self) -> None:
        hit = entry_scanner.hit_from_payload(
            "GASOLINE",
            "15m",
            _payload(source="capital_cfd", state="ENTRY_ZONE", grade="A", depth_atr=0.92),
        )
        assert hit is not None
        self.assertEqual(hit["depth_atr"], 0.92)
        self.assertEqual(hit["depth_bucket"], "deep")
        self.assertEqual(hit["honest_rr"], 1.5)


class SeriousHitTests(unittest.TestCase):
    def _hit(self, **kwargs: object) -> dict:
        base = {
            "symbol": "GER40",
            "interval": "15m",
            "side": "LONG",
            "grade": "A",
            "depth_atr": 0.9,
            "honest_rr": 1.8,
            "target_rr": 1.8,
        }
        base.update(kwargs)
        return base

    def test_serious_pass(self) -> None:
        self.assertTrue(entry_scanner.is_serious_hit(self._hit()))

    def test_shallow_out(self) -> None:
        self.assertFalse(entry_scanner.is_serious_hit(self._hit(depth_atr=0.4)))

    def test_low_rr_out(self) -> None:
        self.assertFalse(entry_scanner.is_serious_hit(self._hit(honest_rr=1.0)))

    def test_grade_b_out(self) -> None:
        self.assertFalse(entry_scanner.is_serious_hit(self._hit(grade="B")))

    def test_1m_out(self) -> None:
        self.assertFalse(entry_scanner.is_serious_hit(self._hit(interval="1m")))


if __name__ == "__main__":
    unittest.main()
