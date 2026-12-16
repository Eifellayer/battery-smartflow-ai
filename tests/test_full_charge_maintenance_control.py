"""Strategy-boundary tests for full-charge maintenance."""

from __future__ import annotations

from pathlib import Path
import unittest

from support import bootstrap

ROOT = Path(__file__).resolve().parents[1]
bootstrap()

from custom_components.battery_smartflow_ai.core.full_charge_maintenance import (  # noqa: E402
    FullChargeMaintenanceDecision,
    FullChargeMaintenanceRecord,
    MaintenanceState,
    MaintenanceWindow,
)
from custom_components.battery_smartflow_ai.decision_engine import DecisionResult  # noqa: E402
from custom_components.battery_smartflow_ai.full_charge_maintenance_control import (  # noqa: E402
    apply_maintenance_charge_request,
)


def request(window: MaintenanceWindow) -> FullChargeMaintenanceDecision:
    return FullChargeMaintenanceDecision(
        record=FullChargeMaintenanceRecord("device", active=True),
        state=MaintenanceState.CHARGING_TO_FULL,
        selected_window=window,
        request_full_charge=True,
        target_soc_pct=100.0,
        temporary_user_limit_override=True,
    )


class FullChargeMaintenanceControlTests(unittest.TestCase):
    def test_price_window_temporarily_targets_full_without_mutating_input(self):
        normal = DecisionResult("idle", "output", 0.0, 0.0, "soc_limit_upper")
        result = apply_maintenance_charge_request(
            normal,
            request(MaintenanceWindow.LOW_PRICE),
            configured_soc_max=80.0,
            max_charge_w=1200.0,
            grid_export_w=0.0,
            automation_allowed=True,
        )
        self.assertTrue(result.applied)
        self.assertEqual(result.effective_soc_max, 100.0)
        self.assertEqual(result.decision.target_soc, 100.0)
        self.assertEqual(result.decision.charge_w, 1200.0)
        self.assertEqual(normal.action, "idle")

    def test_plan_window_keeps_plan_reason_and_power_across_cycles(self):
        """Regression: Pendeln zwischen Plan- und Wartungsleistung im Plan-Fenster.

        Zyklus 1: Wartung fordert Volladung an, Zyklus 2: Wartung kurz blockiert
        (kein Request). Grund und Leistung müssen in beiden Zyklen gleich sein.
        """
        planned = DecisionResult(
            "charge", "input", 750.0, 0.0, "economic_planning_charge"
        )
        with_request = apply_maintenance_charge_request(
            planned,
            request(MaintenanceWindow.LOW_PRICE),
            configured_soc_max=80.0,
            max_charge_w=1800.0,
            grid_export_w=0.0,
            automation_allowed=True,
        )
        without_request = apply_maintenance_charge_request(
            planned,
            None,
            configured_soc_max=80.0,
            max_charge_w=1800.0,
            grid_export_w=0.0,
            automation_allowed=True,
        )
        for result in (with_request, without_request):
            self.assertEqual(result.decision.reason, "economic_planning_charge")
            self.assertEqual(result.decision.charge_w, 750.0)
            self.assertEqual(result.decision.action, "charge")
        self.assertTrue(with_request.applied)
        self.assertEqual(with_request.effective_soc_max, 100.0)
        self.assertEqual(with_request.decision.target_soc, 100.0)

    def test_pv_window_starts_only_with_available_surplus(self):
        result = apply_maintenance_charge_request(
            DecisionResult("idle", "output", 0.0, 0.0, "idle"),
            request(MaintenanceWindow.PV_SURPLUS),
            configured_soc_max=80.0,
            max_charge_w=1200.0,
            grid_export_w=340.0,
            automation_allowed=True,
        )
        self.assertEqual(result.decision.charge_w, 340.0)
        self.assertEqual(result.decision.reason, "pv_surplus_charge")

    def test_zero_watt_pv_window_does_not_override_high_price_discharge(self):
        discharge = DecisionResult(
            "discharge", "output", 0.0, 700.0, "very_expensive_force_discharge"
        )
        result = apply_maintenance_charge_request(
            discharge,
            request(MaintenanceWindow.PV_SURPLUS),
            configured_soc_max=80.0,
            max_charge_w=1200.0,
            grid_export_w=0.0,
            automation_allowed=True,
        )
        self.assertFalse(result.applied)
        self.assertIs(result.decision, discharge)
        self.assertEqual(result.effective_soc_max, 80.0)

    def test_load_drop_while_discharging_without_pv_keeps_discharge(self):
        """Regression: Pendeln beim Entladen durch die Volladungswartung.

        Fällt beim Entladen Last weg, speist der Akku kurz ein. Dieser Export
        stammt nicht aus PV und darf die Entladung nicht in eine
        PV-Wartungsladung mit 0 W verwandeln.
        """
        from custom_components.battery_smartflow_ai.decision_engine import (
            compute_pv_attributable_export_w,
        )

        # PV liefert 0 W, die Gruppe entlädt 900 W, durch den Lastabfall
        # gehen kurz 309 W ins Netz.
        pv_export_w = compute_pv_attributable_export_w(
            grid_export_w=309.0,
            battery_discharge_w=900.0,
            previous_discharge_w=900.0,
            last_output_w=900.0,
        )
        self.assertEqual(pv_export_w, 0.0)
        discharge = DecisionResult(
            "discharge", "output", 0.0, 900.0, "economic_price_discharge"
        )
        for _cycle in range(3):
            result = apply_maintenance_charge_request(
                discharge,
                request(MaintenanceWindow.PV_SURPLUS),
                configured_soc_max=80.0,
                max_charge_w=1200.0,
                grid_export_w=pv_export_w,
                automation_allowed=True,
            )
            self.assertFalse(result.applied)
            self.assertIs(result.decision, discharge)
            self.assertEqual(result.decision.reason, "economic_price_discharge")
            self.assertEqual(result.decision.discharge_w, 900.0)

    def test_real_pv_export_still_starts_pv_maintenance_charge(self):
        idle = DecisionResult("idle", "output", 0.0, 0.0, "soc_limit_upper")
        result = apply_maintenance_charge_request(
            idle,
            request(MaintenanceWindow.PV_SURPLUS),
            configured_soc_max=80.0,
            max_charge_w=1200.0,
            grid_export_w=450.0,
            automation_allowed=True,
        )
        self.assertTrue(result.applied)
        self.assertEqual(result.decision.reason, "pv_surplus_charge")
        self.assertEqual(result.decision.charge_w, 450.0)

    def test_manual_and_emergency_paths_are_never_overridden(self):
        emergency = DecisionResult(
            "emergency", "input", 300.0, 0.0, "emergency_latched_charge"
        )
        for allowed in (False, True):
            result = apply_maintenance_charge_request(
                emergency,
                request(MaintenanceWindow.OVERDUE_DEADLINE),
                configured_soc_max=80.0,
                max_charge_w=1200.0,
                grid_export_w=0.0,
                automation_allowed=allowed,
            )
            self.assertFalse(result.applied)
            self.assertIs(result.decision, emergency)
            self.assertEqual(result.effective_soc_max, 80.0)

    def test_inactive_request_leaves_normal_strategy_untouched(self):
        normal = DecisionResult("discharge", "output", 0.0, 500.0, "idle")
        result = apply_maintenance_charge_request(
            normal,
            None,
            configured_soc_max=75.0,
            max_charge_w=1200.0,
            grid_export_w=0.0,
            automation_allowed=True,
        )
        self.assertFalse(result.applied)
        self.assertIs(result.decision, normal)
        self.assertEqual(result.effective_soc_max, 75.0)


if __name__ == "__main__":
    unittest.main()
