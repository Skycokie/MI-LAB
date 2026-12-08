"""ICT scenario builder + scanner grade gate (no network)."""

from __future__ import annotations

import unittest

from modules import ict_scenarios


def _smc_rich() -> dict:
    """Enough levels for 3+ scenarios on SHORT at mark 100."""
    return {
        "current_price": 100.0,
        "atr": 2.0,
        "structure_trend": "BEARISH",
        "dealing_range": {"pdh": 108.0, "pdl": 92.0},
        "liquidity": {
            "bsl": [
                {"kind": "EQH", "price": 105.0},
                {"kind": "PDH", "price": 108.0},
            ],
            "ssl": [
                {"kind": "EQL", "price": 95.0},
                {"kind": "PDL", "price": 92.0},
            ],
        },
        "fvgs": [
            {
                "type": "BEARISH",
                "status": "OPEN",
                "top": 103.0,
                "bottom": 101.0,
                "ce": 102.0,
            },
            {
                "type": "BULLISH",
                "status": "OPEN",
                "top": 98.0,
                "bottom": 96.0,
                "ce": 97.0,
            },
        ],
        "sweeps": [{"type": "BEARISH_SWEEP"}],
    }


def _two_scenario_rows() -> list[dict]:
    """ALV-like: doar Continuare + Respingere disponibile."""
    base = dict(structure="structură mixtă", structure_score=0.5)
    return [
        ict_scenarios._scenario_row(
            "continuation",
            available=True,
            reason=None,
            path_summary="MARK → T1",
            **base,
        ),
        ict_scenarios._scenario_row(
            "fvg_retest",
            available=False,
            reason="Niciun SIBI activ peste preț",
            **base,
        ),
        ict_scenarios._scenario_row(
            "liquidity_sweep",
            available=False,
            reason="Lipsește BSL de măturat",
            **base,
        ),
        ict_scenarios._scenario_row(
            "rejection",
            available=True,
            reason=None,
            path_summary="MARK → obstacol → bounce",
            **base,
        ),
        ict_scenarios._scenario_row(
            "invalidation",
            available=False,
            reason="Nu există nivel clar de invalidare",
            **base,
        ),
    ]


class BuildScenariosTests(unittest.TestCase):
    def test_rich_short_has_at_least_three_available(self) -> None:
        scenarios = ict_scenarios.build_position_scenarios(
            _smc_rich(),
            "SHORT",
            100.0,
            100.0,
            trend15m="BEARISH",
            trend1h="BEARISH",
        )
        summary = ict_scenarios.summarize_scenarios(scenarios)
        self.assertGreaterEqual(summary["ict_scenario_count"], 3)

    def test_summarize_counts_available_only(self) -> None:
        summary = ict_scenarios.summarize_scenarios(_two_scenario_rows())
        self.assertEqual(summary["ict_scenario_count"], 2)
        ids = set(summary["ict_scenario_ids"])
        self.assertEqual(ids, {"continuation", "rejection"})


class EnrichHitTests(unittest.TestCase):
    def test_downgrades_a_when_few_scenarios(self) -> None:
        from unittest.mock import patch

        hit = {
            "symbol": "ALV.DE",
            "interval": "5m",
            "side": "SHORT",
            "grade": "A",
            "entry": 100.0,
            "price": 100.0,
        }

        class FakeCache:
            def get(self, symbol: str, interval: str, *, force: bool = True) -> dict:
                return _smc_rich()

            def trends(self, symbol: str) -> tuple[str | None, str | None]:
                return "BULLISH", "BULLISH"

        with patch(
            "modules.ict_scenarios.build_position_scenarios",
            return_value=_two_scenario_rows(),
        ):
            out = ict_scenarios.enrich_hit_with_ict(hit, FakeCache())  # type: ignore[arg-type]
        self.assertEqual(out["grade"], "B")
        self.assertTrue(out["ict_downgraded"])
        self.assertEqual(out["ict_scenario_count"], 2)

    def test_keeps_a_when_enough_scenarios(self) -> None:
        hit = {
            "symbol": "GER40",
            "interval": "5m",
            "side": "SHORT",
            "grade": "A",
            "entry": 100.0,
            "price": 100.0,
        }

        class FakeCache:
            def get(self, symbol: str, interval: str, *, force: bool = True) -> dict:
                return _smc_rich()

            def trends(self, symbol: str) -> tuple[str | None, str | None]:
                return "BEARISH", "BEARISH"

        out = ict_scenarios.enrich_hit_with_ict(hit, FakeCache())  # type: ignore[arg-type]
        self.assertEqual(out["grade"], "A")
        self.assertFalse(out["ict_downgraded"])
        self.assertGreaterEqual(out["ict_scenario_count"], 3)


if __name__ == "__main__":
    unittest.main()