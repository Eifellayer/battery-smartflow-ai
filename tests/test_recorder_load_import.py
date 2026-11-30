"""Tests for strict Recorder-to-learned-load conversion."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import ast
from pathlib import Path
import unittest

from custom_components.battery_smartflow_ai.recorder_load_import import (
    RecorderLoadImportError,
    build_learned_slots_from_five_minute_statistics,
    merge_missing_learned_slots,
    validate_house_load_source,
)


class RecorderLoadImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.start = datetime(2026, 11, 23, 7, 30, tzinfo=timezone.utc)
        self.end = self.start + timedelta(minutes=30)

    def rows(self, count: int = 6, mean: float = 600.0):
        return [
            {"start": self.start + timedelta(minutes=5 * offset), "mean": mean}
            for offset in range(count)
        ]

    def test_complete_five_minute_means_become_measured_quarter_hours(self) -> None:
        slots = build_learned_slots_from_five_minute_statistics(
            self.rows(), start=self.start, end=self.end, watts_per_unit=1.0
        )

        self.assertEqual(len(slots), 2)
        self.assertEqual(list(slots.values()), [0.15, 0.15])

    def test_missing_interval_rejects_entire_import(self) -> None:
        rows = self.rows()
        rows.pop(2)

        with self.assertRaisesRegex(
            RecorderLoadImportError, "incomplete_statistics:5/6"
        ):
            build_learned_slots_from_five_minute_statistics(
                rows, start=self.start, end=self.end, watts_per_unit=1.0
            )

    def test_duplicate_invalid_and_implausible_values_are_rejected(self) -> None:
        for rows, message in (
            (self.rows() + [self.rows()[0]], "duplicate_statistic_interval"),
            (self.rows(mean=-1.0), "invalid_statistic_mean"),
            (self.rows(mean=20_001.0), "house_load_above_supported_limit"),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(
                RecorderLoadImportError, message
            ):
                build_learned_slots_from_five_minute_statistics(
                    rows, start=self.start, end=self.end, watts_per_unit=1.0
                )

    def test_only_power_measurements_in_watts_or_kilowatts_are_accepted(self) -> None:
        self.assertEqual(
            validate_house_load_source(
                entity_id="sensor.hausverbrauch_ohne_auto",
                device_class="power",
                state_class="measurement",
                unit="W",
            ),
            1.0,
        )
        self.assertEqual(
            validate_house_load_source(
                entity_id="sensor.hauslast",
                device_class="power",
                state_class="measurement",
                unit="kW",
            ),
            1000.0,
        )
        with self.assertRaisesRegex(
            RecorderLoadImportError, "grid_import_is_not_house_load"
        ):
            validate_house_load_source(
                entity_id="sensor.netzbezug",
                device_class="power",
                state_class="measurement",
                unit="W",
            )

    def test_merge_never_overwrites_live_learning(self) -> None:
        key = self.start.isoformat()
        merged, added = merge_missing_learned_slots(
            {key: 0.123},
            {key: 9.999, (self.start + timedelta(minutes=15)).isoformat(): 0.2},
        )

        self.assertEqual(merged[key], 0.123)
        self.assertEqual(added, 1)

    def test_seven_complete_days_produce_672_learning_slots(self) -> None:
        end = self.start + timedelta(days=7)
        rows = [
            {"start": self.start + timedelta(minutes=5 * offset), "mean": 600.0}
            for offset in range(7 * 24 * 12)
        ]

        slots = build_learned_slots_from_five_minute_statistics(
            rows, start=self.start, end=end, watts_per_unit=1.0
        )

        self.assertEqual(len(slots), 7 * 24 * 4)

    def test_home_assistant_service_is_wired_to_strict_importer(self) -> None:
        component = Path(__file__).resolve().parents[1] / "custom_components" / "battery_smartflow_ai"
        init_source = (component / "__init__.py").read_text(encoding="utf-8")
        coordinator_source = (component / "coordinator.py").read_text(encoding="utf-8")
        services = (component / "services.yaml").read_text(encoding="utf-8")

        ast.parse(init_source)
        ast.parse(coordinator_source)
        self.assertIn("SERVICE_IMPORT_RECORDER_LOAD_HISTORY", init_source)
        self.assertIn("confirm_complete_house_load", init_source)
        self.assertIn("supports_response=SupportsResponse.OPTIONAL", init_source)
        self.assertIn("statistics_during_period", coordinator_source)
        self.assertIn("period_must_align_to_quarter_hour", (component / "recorder_load_import.py").read_text(encoding="utf-8"))
        self.assertIn("import_recorder_load_history:", services)


if __name__ == "__main__":
    unittest.main()
