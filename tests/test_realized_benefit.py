"""Realized battery profit values discharged energy at its own charge cost."""

from __future__ import annotations

import pytest

from support import bootstrap

bootstrap()

from custom_components.battery_smartflow_ai.economics import (
    STORAGE_ROUND_TRIP_EFFICIENCY,
    EconomicEnergyFlows,
    EconomicsEngine,
)
from custom_components.battery_smartflow_ai.market_price.models import MarketPriceDirection
from tests.test_economics import _price

IMPORT = MarketPriceDirection.IMPORT
EXPORT = MarketPriceDirection.EXPORT


def _book(engine: EconomicsEngine, price: float, **flows: float) -> None:
    item = EconomicEnergyFlows(**flows)
    engine.record_grid_flows(
        flows=item, import_price=_price(IMPORT, price), export_price=_price(EXPORT, 0.0)
    )
    engine.record_battery_value_flows(
        flows=item, import_price=_price(IMPORT, price), export_price=_price(EXPORT, 0.0)
    )


def test_night_charge_does_not_make_the_day_negative() -> None:
    engine = EconomicsEngine(currency="EUR")
    _book(engine, 0.48, grid_to_battery_kwh=2.0)
    daily = engine.daily_snapshot()
    assert daily.battery_benefit == pytest.approx(-0.96)
    assert daily.realized_benefit == pytest.approx(0.0)
    assert daily.stored_energy_kwh == pytest.approx(2.0 * STORAGE_ROUND_TRIP_EFFICIENCY)
    assert daily.stored_energy_cost == pytest.approx(0.96)

    _book(engine, 0.60, battery_to_home_kwh=1.0)
    unit_cost = 0.96 / (2.0 * STORAGE_ROUND_TRIP_EFFICIENCY)
    assert engine.daily_snapshot().realized_benefit == pytest.approx(0.60 - unit_cost)
    assert engine.daily_snapshot().stored_energy_cost == pytest.approx(0.96 - unit_cost)


def test_selling_below_cost_shows_a_real_loss() -> None:
    engine = EconomicsEngine(currency="EUR")
    _book(engine, 0.60, grid_to_battery_kwh=1.0)
    _book(engine, 0.50, battery_to_home_kwh=0.5)
    assert engine.daily_snapshot().realized_benefit < 0.0


def test_pool_survives_restart_and_seeds_once_from_old_state() -> None:
    engine = EconomicsEngine(currency="EUR")
    _book(engine, 0.50, grid_to_battery_kwh=2.0)
    restored = EconomicsEngine.from_state(engine.to_state(), currency="EUR")
    assert restored.daily_snapshot().stored_energy_cost == pytest.approx(1.0)

    old = engine.to_state()
    old.pop("pool")
    seeded = EconomicsEngine.from_state(old, currency="EUR")
    assert seeded.daily_snapshot().stored_energy_kwh == pytest.approx(2.0 * STORAGE_ROUND_TRIP_EFFICIENCY)
    assert seeded.daily_snapshot().realized_benefit == pytest.approx(0.0)
