"""Eifellayer: kein Pendeln zwischen Halten und Preis-Entladung in einer Planviertelstunde."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from support import bootstrap

bootstrap()

from custom_components.battery_smartflow_ai.economic_discharge_latch import (  # noqa: E402
    EconomicDischargeLatch,
)

START = datetime(2026, 12, 28, 14, 20, 0, tzinfo=timezone.utc)


class EconomicDischargeLatchTests(unittest.TestCase):
    def test_flapping_plan_stays_on_hold_until_slot_end(self) -> None:
        # Nachgestellt nach dem Verlauf: Restbudget der Viertelstunde nur
        # wenige Wattstunden, der Plan kippt alle 30–60 s.
        latch = EconomicDischargeLatch()
        sequence = [
            (0, -900.0), (60, -700.0), (333, 0.0), (343, -290.0),
            (392, 0.0), (420, -260.0), (473, 0.0), (503, -140.0),
            (555, 0.0), (583, -200.0),
        ]
        results = [latch.apply(START + timedelta(seconds=s), p) for s, p in sequence]
        powers = [r.power_w for r in results]
        self.assertEqual(powers[:2], [-900.0, -700.0])
        self.assertTrue(all(p == 0.0 for p in powers[2:]))
        self.assertEqual(sum(1 for r in results if r.started), 1)
        self.assertEqual(
            results[2].released_at, datetime(2026, 12, 28, 14, 30, tzinfo=timezone.utc)
        )

    def test_next_slot_follows_plan_again(self) -> None:
        latch = EconomicDischargeLatch()
        latch.apply(START, -500.0)
        latch.apply(START + timedelta(minutes=5), 0.0)
        self.assertEqual(latch.apply(START + timedelta(minutes=8), -400.0).power_w, 0.0)
        nxt = latch.apply(START + timedelta(minutes=10, seconds=1), -400.0)
        self.assertEqual(nxt.power_w, -400.0)
        self.assertFalse(nxt.latched)

    def test_charging_is_never_blocked(self) -> None:
        latch = EconomicDischargeLatch()
        latch.apply(START, -500.0)
        latch.apply(START + timedelta(minutes=1), 0.0)
        self.assertEqual(latch.apply(START + timedelta(minutes=2), 800.0).power_w, 800.0)

    def test_discharge_to_charge_does_not_latch(self) -> None:
        latch = EconomicDischargeLatch()
        latch.apply(START, -500.0)
        self.assertFalse(latch.apply(START + timedelta(minutes=1), 800.0).latched)
        self.assertEqual(latch.apply(START + timedelta(minutes=2), -300.0).power_w, -300.0)

    def test_first_discharge_of_a_slot_starts_normally(self) -> None:
        latch = EconomicDischargeLatch()
        self.assertEqual(latch.apply(START, 0.0).power_w, 0.0)
        self.assertEqual(latch.apply(START + timedelta(minutes=1), -600.0).power_w, -600.0)

    def test_missing_plan_passes_through(self) -> None:
        latch = EconomicDischargeLatch()
        self.assertIsNone(latch.apply(START, None).power_w)


if __name__ == "__main__":
    unittest.main()
