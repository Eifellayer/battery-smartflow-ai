"""Group discharge must not be blocked by an empty selected device."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

from custom_components.battery_smartflow_ai.core.models import RuntimeSnapshot
from custom_components.battery_smartflow_ai.decision_engine import DecisionEngine

from tests.test_group_peak_reserve import HYPER, SF800, _coordinator


def _snapshot(**overrides) -> RuntimeSnapshot:
    values = dict(
        now=datetime(2026, 12, 5, 17, 0, tzinfo=timezone.utc), soc=5.0, soc_min=5.0,
        soc_max=100.0, emergency_soc=2.0, emergency_charge_w=300.0,
        max_charge_w=2200.0, max_discharge_w=2000.0,
        grid_import_w=500.0, grid_export_w=0.0, pv_w=0.0, house_load_w=500.0,
        avg_charge_price=None, expensive_threshold=0.30,
        very_expensive_threshold=0.40, profit_margin_pct=5.0,
        ai_mode="automatic", manual_action=None, season="winter",
        profile={"MAX_INPUT_W": 2200.0, "MAX_OUTPUT_W": 2000.0},
        prev_discharge_w=0.0, prev_charge_w=0.0, battery_capacity_kwh=3.84,
        economic_power_w=-500.0,
    )
    values.update(overrides)
    return RuntimeSnapshot(**values)


def test_economic_discharge_uses_group_member_soc() -> None:
    result = DecisionEngine().evaluate(_snapshot(discharge_soc=94.0))
    assert result.reason == "economic_price_discharge"
    assert result.discharge_w == 500.0


def test_economic_discharge_still_holds_when_whole_group_is_empty() -> None:
    result = DecisionEngine().evaluate(_snapshot(discharge_soc=5.0))
    assert result.reason == "economic_schedule_hold"


def _soc_state(value, valid=True):
    return SimpleNamespace(soc_pct=SimpleNamespace(value=value, valid=valid))


def test_group_discharge_soc_picks_fullest_member() -> None:
    coordinator = _coordinator()
    coordinator.entry = SimpleNamespace(options={"battery_groups": {"version": 1, "groups": {
        "home": {"name": "Haus", "members": [HYPER, SF800], "control_enabled": True},
    }}})
    runtime = SimpleNamespace(
        selected_device_id=HYPER,
        fresh_device_state_map=lambda: {HYPER: _soc_state(5.0), SF800: _soc_state(94.0)},
    )
    assert coordinator._group_discharge_soc(runtime, 5.0, 5.0) == (94.0, SF800)
    runtime.fresh_device_state_map = lambda: {HYPER: _soc_state(5.0), SF800: _soc_state(None, False)}
    assert coordinator._group_discharge_soc(runtime, 5.0, 5.0) == (5.0, HYPER)
    assert coordinator._group_discharge_soc(None, 40.0, 5.0) == (40.0, None)
