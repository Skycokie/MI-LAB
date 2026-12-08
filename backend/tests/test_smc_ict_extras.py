"""Smoke: SMC payload exposes iFVG / Breaker / MSS / CISD fields."""

from __future__ import annotations

import unittest

from modules import smc


class SmcIctExtrasTests(unittest.TestCase):
    def test_compute_smc_exposes_new_ict_fields(self) -> None:
        payload = smc.compute_smc("EURUSD", interval="15m", bars=240, force=True)
        self.assertIn("ifvgs", payload)
        self.assertIsInstance(payload["ifvgs"], list)
        self.assertIn("ifvg_count", payload["summary"])
        self.assertIn("breaker_count", payload["summary"])
        for ob in payload["order_blocks"]:
            self.assertIn("kind", ob)
            self.assertIn(ob["kind"], ("ORDER_BLOCK", "BREAKER"))
        for ev in payload["structure_events"]:
            self.assertIn("type", ev)
            # MSS / CISD / classic types all share direction + price.
            self.assertIn("direction", ev)
            self.assertIn("price", ev)


if __name__ == "__main__":
    unittest.main()
