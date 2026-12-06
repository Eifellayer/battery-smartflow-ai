"""Volladungswartung: günstigstes Ladefenster statt sofortiger Ladung."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from support import bootstrap

bootstrap()

from custom_components.battery_smartflow_ai.core.full_charge_maintenance import (
    FullChargeMaintenanceInput,
    FullChargeMaintenancePlanner,
    FullChargeMaintenanceRecord,
    MaintenanceState,
    MaintenanceWindow,
    cheapest_full_charge_window,
)

NOW = datetime(2026, 12, 4, 18, 0, tzinfo=timezone.utc)


@dataclass(frozen=True)
class _Point:
    start: datetime
    end: datetime
    price: float


def _quarters(prices, start=NOW):
    return [
        _Point(start + timedelta(minutes=15 * i), start + timedelta(minutes=15 * (i + 1)), p)
        for i, p in enumerate(prices)
    ]


def test_window_is_the_cheapest_block_long_enough_to_fill() -> None:
    # 2 h teuer, dann 1 h mittel, dann 2 h billig.
    points = _quarters([1.2] * 8 + [0.6] * 4 + [0.4] * 8)
    # 1,92 kWh von 50 % mit 1000 W: 0,96 kWh / 0,9 kW * 1,25 ≈ 1 h 20 min.
    start, end = cheapest_full_charge_window(
        points, NOW, soc_pct=50.0, capacity_kwh=1.92, max_charge_w=1000.0,
    )
    assert start == NOW + timedelta(hours=3)
    assert timedelta(hours=1, minutes=15) < end - start <= timedelta(hours=1, minutes=25)


def test_window_can_start_now_and_never_in_the_past() -> None:
    points = _quarters([0.3] * 4 + [0.9] * 8, start=NOW - timedelta(minutes=30))
    start, _ = cheapest_full_charge_window(
        points, NOW, soc_pct=90.0, capacity_kwh=1.92, max_charge_w=1000.0,
    )
    assert start == NOW


def test_no_window_without_forecast_or_when_full() -> None:
    assert cheapest_full_charge_window([], NOW, soc_pct=50, capacity_kwh=1.92, max_charge_w=1000) is None
    points = _quarters([0.4] * 8)
    assert cheapest_full_charge_window(points, NOW, soc_pct=100, capacity_kwh=1.92, max_charge_w=1000) is None
    # Zu kurze Vorschau: Akku lässt sich darin nicht füllen.
    assert cheapest_full_charge_window(points[:2], NOW, soc_pct=5, capacity_kwh=1.92, max_charge_w=1000) is None


def test_window_does_not_bridge_gaps_in_the_forecast() -> None:
    points = _quarters([0.4] * 2) + _quarters([0.4] * 2, start=NOW + timedelta(hours=5))
    assert cheapest_full_charge_window(
        points, NOW, soc_pct=60, capacity_kwh=1.92, max_charge_w=1000,
    ) is None


def _input(**kwargs) -> FullChargeMaintenanceInput:
    values = dict(now=NOW, enabled=True, soc_pct=60.0, soc_fresh=True, charge_power_w=0.0)
    values.update(kwargs)
    return FullChargeMaintenanceInput(**values)


def test_overdue_maintenance_waits_for_the_cheaper_window_ahead() -> None:
    planner = FullChargeMaintenancePlanner()
    overdue = FullChargeMaintenanceRecord(
        device_id="sf800", last_confirmed_full_at=NOW - timedelta(days=60),
    )
    waiting = planner.evaluate(overdue, _input(cheaper_window_ahead=True))
    assert waiting.state is MaintenanceState.WAITING_FOR_FAVORABLE_WINDOW
    assert not waiting.request_full_charge

    in_window = planner.evaluate(overdue, _input(price_window_favorable=True))
    assert in_window.request_full_charge
    assert in_window.selected_window is MaintenanceWindow.LOW_PRICE

    # Ohne Preisvorschau bleibt die Frist als letzte Sicherung.
    forced = planner.evaluate(overdue, _input())
    assert forced.selected_window is MaintenanceWindow.OVERDUE_DEADLINE


def test_a_reached_full_charge_is_confirmed() -> None:
    planner = FullChargeMaintenancePlanner()
    record = FullChargeMaintenanceRecord(device_id="sf800")
    first = planner.evaluate(record, _input(soc_pct=100.0))
    assert first.state is MaintenanceState.CONFIRMING_FULL
    later = planner.evaluate(first.record, _input(soc_pct=100.0, now=NOW + timedelta(minutes=6)))
    assert later.state is MaintenanceState.COMPLETED
    assert later.record.last_confirmed_full_at == NOW + timedelta(minutes=6)


def test_maintenance_window_survives_a_missing_reading() -> None:
    from tests.test_group_peak_reserve import _coordinator

    coordinator = _coordinator()
    start = datetime(2026, 12, 7, 2, 30, tzinfo=timezone.utc)
    window = (start, start + timedelta(hours=2))
    before = start - timedelta(hours=3)
    assert coordinator._stable_maintenance_window("hyper", window, before) == window
    assert coordinator._stable_maintenance_window("hyper", None, before) == window
    after = window[1] + timedelta(minutes=1)
    assert coordinator._stable_maintenance_window("hyper", None, after) is None
