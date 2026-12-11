"""Autarkie-Kennzahlen (Übernahme aus dem Original) mit Gruppen-Anbindung im Fork."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from support import bootstrap

bootstrap()

from custom_components.battery_smartflow_ai.autarky import (  # noqa: E402
    AutarkyAccumulator,
    aggregate_charge_sources,
    household_source_power,
)

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "battery_smartflow_ai"
START = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)


class AutarkyMathTests(unittest.TestCase):
    def test_battery_covering_house_counts_as_independent(self):
        direct_pv, battery_home = household_source_power(
            house_load_w=600.0, pv_w=0.0, grid_import_w=20.0, grid_export_w=0.0,
            battery_charge_w=0.0, battery_discharge_w=580.0,
            grid_charge_w=0.0, pv_charge_w=0.0,
        )
        self.assertEqual(direct_pv, 0.0)
        self.assertEqual(battery_home, 580.0)

    def test_grid_charging_without_split_is_grid_energy(self):
        grid, pv = aggregate_charge_sources(
            total_charge_w=900.0, measured_charge_w=900.0, pricing=None,
            grid_import_w=1300.0, grid_export_w=0.0,
        )
        self.assertEqual((grid, pv), (900.0, 0.0))

    def test_period_values_net_grid_charge_against_discharge(self):
        acc = AutarkyAccumulator()
        # Eine Stunde Netzladung 1 kW bei 400 W Hauslast aus dem Netz.
        acc.add_sample(sampled_at=START, valid=True, house_load_w=400.0,
                       direct_pv_to_home_w=0.0, battery_to_home_w=0.0, grid_charge_w=1000.0)
        for minute in range(5, 61, 5):
            acc.add_sample(sampled_at=START + timedelta(minutes=minute), valid=True,
                           house_load_w=400.0, direct_pv_to_home_w=0.0,
                           battery_to_home_w=0.0, grid_charge_w=1000.0)
        values = acc.values()
        self.assertEqual(values["autarky_today_pct"], 0.0)
        # Danach eine Stunde 500 W Haus vollständig aus dem Akku.
        for minute in range(65, 121, 5):
            values = acc.add_sample(sampled_at=START + timedelta(minutes=minute), valid=True,
                                    house_load_w=500.0, direct_pv_to_home_w=0.0,
                                    battery_to_home_w=500.0, grid_charge_w=0.0)
        self.assertEqual(values["autarky_now_pct"], 100.0)
        # Akku gab 0,5 kWh, Netzladung 1 kWh: netto nichts unabhängig.
        self.assertEqual(values["autarky_today_pct"], 0.0)

    def test_invalid_sample_and_restore_do_not_backfill_downtime(self):
        acc = AutarkyAccumulator()
        acc.add_sample(sampled_at=START, valid=True, house_load_w=500.0,
                       direct_pv_to_home_w=500.0, battery_to_home_w=0.0, grid_charge_w=0.0)
        restored = AutarkyAccumulator.from_state(acc.to_state())
        values = restored.add_sample(sampled_at=START + timedelta(hours=3), valid=True,
                                     house_load_w=500.0, direct_pv_to_home_w=0.0,
                                     battery_to_home_w=0.0, grid_charge_w=0.0)
        self.assertEqual(values["autarky_today_pct"], 0.0)
        self.assertIsNone(acc.add_sample(
            sampled_at=START + timedelta(minutes=1), valid=False, house_load_w=500.0,
            direct_pv_to_home_w=0.0, battery_to_home_w=0.0, grid_charge_w=0.0,
        )["autarky_now_pct"])


class AutarkyIntegrationContractTests(unittest.TestCase):
    def test_coordinator_uses_group_ledger_and_persists_state(self):
        source = (COMPONENT / "coordinator.py").read_text(encoding="utf-8")
        block = source[source.index("# Autarkie-Kennzahlen"):]
        block = block[: block.index('self._persist["autarky_state"]')]
        self.assertIn("total_charge_w=float(ledger_charge_w)", block)
        self.assertIn("battery_discharge_w=float(ledger_discharge_w)", block)
        self.assertIn('house_load_battery_power_source == "native_multi_system"', block)
        self.assertIn("AutarkyAccumulator.from_state(", source)
        self.assertIn("**autarky_runtime_values,", source)

    def test_sensors_dashboard_and_translations(self):
        sensor = (COMPONENT / "sensor.py").read_text(encoding="utf-8")
        dashboard = (COMPONENT / "dashboard.py").read_text(encoding="utf-8")
        script = (COMPONENT / "frontend" / "hems-dashboard.js").read_text(encoding="utf-8")
        keys = [f"autarky_{p}_pct" for p in ("now", "today", "week", "month", "quarter", "year")]
        for key in keys:
            self.assertIn(f'key="{key}"', sensor)
            self.assertIn(f'"{key}"', dashboard)
        self.assertIn("_autarkyCard(entities)", script)
        for filename in ("strings.json", "de.json", "en.json", "fr.json", "nl.json"):
            path = COMPONENT / (filename if filename == "strings.json" else f"translations/{filename}")
            sensors = json.loads(path.read_text(encoding="utf-8"))["entity"]["sensor"]
            for key in keys:
                self.assertIn(key, sensors, f"{filename}: {key}")
        for lang in ("de", "en", "fr", "nl"):
            texts = json.loads((COMPONENT / "frontend" / "translations" / f"{lang}.json").read_text(encoding="utf-8"))
            for key in ("autarky_title", "autarky_help", "autarky_now", "autarky_year"):
                self.assertIn(key, texts, f"{lang}: {key}")


if __name__ == "__main__":
    unittest.main()
