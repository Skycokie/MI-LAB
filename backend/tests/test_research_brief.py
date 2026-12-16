"""On-demand research brief — local stance, not scan-cycle."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from modules import research_brief


class LocalStanceTests(unittest.TestCase):
    def test_confirm_grade_a_ict_of(self) -> None:
        hit = {
            "symbol": "GER40",
            "interval": "5m",
            "side": "LONG",
            "grade": "A",
            "ict_scenario_count": 4,
            "of_aligned": True,
            "of_stacked_side": "BUY",
            "of_stacked_count": 3,
        }
        local = research_brief._local_stance(hit, None)
        self.assertEqual(local["stance"], "CONFIRM")
        self.assertGreaterEqual(local["score"], 3)

    def test_contra_of_against(self) -> None:
        hit = {
            "symbol": "US100",
            "interval": "15m",
            "side": "LONG",
            "grade": "B",
            "ict_scenario_count": 0,
            "of_aligned": False,
            "of_stacked_side": "SELL",
            "of_stacked_count": 4,
        }
        local = research_brief._local_stance(hit, None)
        self.assertEqual(local["stance"], "CONTRA")


class BuildBriefTests(unittest.TestCase):
    @patch.object(research_brief, "_openai_polish", return_value=None)
    @patch.object(research_brief, "_news_headlines", return_value=[])
    @patch.object(research_brief, "_sentiment_blob", return_value=None)
    @patch.object(research_brief.disk_cache, "get", return_value=None)
    @patch.object(research_brief.disk_cache, "set")
    def test_build_brief_local(
        self,
        _set,
        _get,
        _sent,
        _news,
        _llm,
    ) -> None:
        pack = research_brief.build_brief(
            {
                "symbol": "GER40",
                "interval": "5m",
                "side": "SHORT",
                "grade": "A",
                "ict_scenario_count": 3,
            },
            force=True,
        )
        self.assertEqual(pack["symbol"], "GER40")
        self.assertEqual(pack["source"], "local")
        self.assertIn(pack["stance"], {"CONFIRM", "CAUTION", "CONTRA"})
        self.assertFalse(pack["cached"])

    def test_requires_symbol(self) -> None:
        with self.assertRaises(ValueError):
            research_brief.build_brief({"interval": "5m"}, force=True)


if __name__ == "__main__":
    unittest.main()
