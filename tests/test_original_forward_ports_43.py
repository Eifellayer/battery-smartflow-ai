"""Regressionstests für die Übernahmen aus dem Original in 6.0.10-eifellayer.43."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from support import bootstrap

bootstrap()

from custom_components.battery_smartflow_ai.command_effectiveness import (  # noqa: E402
    CommandEffectivenessState,
    evaluate_command_effectiveness,
)

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "battery_smartflow_ai"
START = datetime(2026, 12, 10, 18, 0, tzinfo=timezone.utc)


def _output_cycle(state, *, discharge_w, grid_import_w, offset_s):
    return evaluate_command_effectiveness(
        now=START + timedelta(seconds=offset_s),
        requested_mode="output",
        input_target_w=0.0,
        output_target_w=500.0,
        battery_charge_w=0.0,
        battery_discharge_w=discharge_w,
        battery_sensor_valid=True,
        grid_import_w=grid_import_w,
        current_ac_mode="output",
        active_command_write_pending=False,
        previous=state,
    )


class CommandEffectivenessForwardPortTests(unittest.TestCase):
    """Original bf6fade7: Schreib-Flags des laufenden Zyklus zählen nicht als ausstehend."""

    def test_coordinator_no_longer_derives_pending_from_current_write_flags(self):
        source = (COMPONENT / "coordinator.py").read_text(encoding="utf-8")
        call = source[source.index("command_effectiveness_result = evaluate_command_effectiveness("):]
        call = call[: call.index("self._store_command_effectiveness_result(")]
        self.assertIn("active_command_write_pending=False,", call)
        self.assertNotIn("active_command_write_pending = bool(", source)

    def test_ineffective_output_is_detected_after_confirm_cycles(self):
        state = CommandEffectivenessState()
        reasons = []
        for cycle in range(4):
            result = _output_cycle(
                state, discharge_w=0.0, grid_import_w=480.0, offset_s=30 * cycle
            )
            reasons.append(result.reason)
            state = result.state
        # Neustart/neue Richtung: erst beobachten, dann 3 Zyklen bestätigen.
        self.assertEqual(reasons[0], "active_direction_started")
        self.assertEqual(reasons[1:3], ["measured_power_missing"] * 2)
        self.assertEqual(result.status, "retry_due")
        self.assertEqual(result.retry_direction, "output")

    def test_delivering_group_or_pv_covered_load_never_triggers_retry(self):
        for discharge_w, grid_import_w in ((420.0, 80.0), (0.0, 0.0)):
            state = CommandEffectivenessState()
            for cycle in range(6):
                result = _output_cycle(
                    state,
                    discharge_w=discharge_w,
                    grid_import_w=grid_import_w,
                    offset_s=30 * cycle,
                )
                self.assertIsNone(result.retry_direction)
                state = result.state
            self.assertEqual(state.mismatch_cycles, 0)


class PvPassthroughForwardPortTests(unittest.TestCase):
    """Original 5dbbe74a: erzwungene Durchleitung nur mit gemessener PV."""

    def test_forced_passthrough_requires_live_pv(self):
        source = (COMPONENT / "coordinator.py").read_text(encoding="utf-8")
        block = source[source.index("            forced = bool(\n"):]
        block = block[: block.index("forced_prev")]
        self.assertIn("pv_val > 0.0\n                and mppt_clips_without_output", block)
        # Gruppen-Durchleitung und Überschussaufnahme bleiben unverändert.
        self.assertIn("pv_passthrough_outputs", source)


if __name__ == "__main__":
    unittest.main()
