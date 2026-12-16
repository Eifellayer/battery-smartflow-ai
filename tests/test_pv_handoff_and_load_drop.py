"""Regressionstests: Übergang ins PV-Laden und Lastabfall beim Entladen."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import unittest

from support import bootstrap

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "battery_smartflow_ai"
bootstrap()

from custom_components.battery_smartflow_ai.core.models import (  # noqa: E402
    RuntimeSnapshot,
)
from custom_components.battery_smartflow_ai.decision_engine import (  # noqa: E402
    advance_pv_charge_hysteresis,
)


NOW = datetime(2026, 12, 14, 6, 48, tzinfo=timezone.utc)


def snapshot(**overrides: object) -> RuntimeSnapshot:
    values: dict[str, object] = {
        "now": NOW,
        "soc": 50.0,
        "soc_min": 10.0,
        "soc_max": 90.0,
        "emergency_soc": 5.0,
        "emergency_charge_w": 500.0,
        "max_charge_w": 1000.0,
        "max_discharge_w": 800.0,
        "grid_import_w": 0.0,
        "grid_export_w": 0.0,
        "pv_w": 0.0,
        "house_load_w": 300.0,
        "avg_charge_price": None,
        "expensive_threshold": 0.30,
        "very_expensive_threshold": 0.40,
        "profit_margin_pct": 5.0,
        "ai_mode": "automatic",
        "manual_action": None,
        "season": "winter",
        "profile": {"MAX_INPUT_W": 1000.0, "MAX_OUTPUT_W": 800.0},
        "prev_discharge_w": 0.0,
        "prev_charge_w": 0.0,
        "battery_capacity_kwh": 2.0,
    }
    values.update(overrides)
    return RuntimeSnapshot(**values)  # type: ignore[arg-type]


def run_cycles(cycles: int, **sample: float) -> tuple[int, int, bool]:
    start, stop, latched = 0, 0, False
    for _ in range(cycles):
        start, stop, latched = advance_pv_charge_hysteresis(
            start_counter=start,
            stop_counter=stop,
            latched=latched,
            pv_charge_start_export_w=80.0,
            **sample,
        )
    return start, stop, latched


class LoadDropWhileDischargingTests(unittest.TestCase):
    def test_battery_export_without_pv_never_starts_pv_charge(self):
        start, _stop, latched = run_cycles(
            10,
            grid_import_w=0.0,
            grid_export_w=309.0,
            pv_w=0.0,
            battery_discharge_w=900.0,
            previous_discharge_w=900.0,
            last_output_w=900.0,
        )
        self.assertFalse(latched)
        self.assertEqual(start, 0)

    def test_battery_export_with_little_pv_never_starts_pv_charge(self):
        start, _stop, latched = run_cycles(
            10,
            grid_import_w=0.0,
            grid_export_w=600.0,
            pv_w=150.0,
            battery_discharge_w=700.0,
            previous_discharge_w=700.0,
            last_output_w=700.0,
        )
        self.assertFalse(latched)
        self.assertEqual(start, 0)

    def test_active_output_command_still_blocks_pv_start(self):
        """Die Sperre bleibt, solange wirklich ein Abgabebefehl läuft."""
        start, _stop, latched = run_cycles(
            10,
            grid_import_w=0.0,
            grid_export_w=350.0,
            pv_w=100.0,
            battery_discharge_w=0.0,
            previous_discharge_w=0.0,
            last_output_w=152.0,
        )
        self.assertFalse(latched)
        self.assertEqual(start, 0)


class PvChargeHandoffTests(unittest.TestCase):
    def test_input_mode_without_stale_output_starts_pv_charge(self):
        """Im Lademodus gibt der Coordinator 0 W als Abgabe-Sollwert weiter."""
        _start, _stop, latched = run_cycles(
            10,
            grid_import_w=0.0,
            grid_export_w=350.0,
            pv_w=600.0,
            battery_discharge_w=0.0,
            previous_discharge_w=0.0,
            last_output_w=0.0,
        )
        self.assertTrue(latched)

    def test_battery_state_reports_measured_charge_power(self):
        ctx = snapshot(prev_charge_w=0.0, battery_charge_w=640.0)
        self.assertEqual(ctx.battery.charge_power_w.value, 640.0)

    def test_coordinator_ignores_stale_output_in_reported_input_mode(self):
        source = (COMPONENT / "coordinator.py").read_text(encoding="utf-8")
        mode_at = source.index("current_ac_mode = resolve_observed_ac_mode(")
        hysteresis_at = source.index("self._update_pv_charge_hysteresis(\n")
        self.assertLess(mode_at, hysteresis_at)
        call = source[hysteresis_at:source.index(
            "mppt_clips_without_output=", hysteresis_at
        )]
        self.assertIn('if current_ac_mode == "input"', call)
        self.assertNotIn(
            "current_ac_mode=self._state(self.entities.ac_mode)", source
        )
        self.assertIn("battery_charge_w=float(battery_charge_w),\n"
                      "                last_output_w=float(", source)


if __name__ == "__main__":
    unittest.main()
