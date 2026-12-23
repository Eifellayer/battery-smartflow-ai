"""Eigene Untergrenze je Gruppenmitglied im Winterbetrieb."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.test_group_peak_reserve import HYPER, SF800, _coordinator

from custom_components.battery_smartflow_ai.shadow_allocator import (
    ShadowDevice,
    allocate_staged_efficiency,
)
from custom_components.battery_smartflow_ai.winter_soc_minimum import (
    MEMBER_WINTER_SOC_MINIMUMS,
    winter_soc_minimums,
)


def _options(saved=None, **group):
    options = {"battery_groups": {"version": 1, "groups": {
        "home": {"name": "Haus", "members": [HYPER, SF800], "control_enabled": True, **group},
    }}}
    if saved is not None:
        options[MEMBER_WINTER_SOC_MINIMUMS] = saved
    return options


def _setup(socs, saved=None, season="winter"):
    def reading(value):
        return SimpleNamespace(soc_pct=SimpleNamespace(value=value, valid=True))

    runtime = SimpleNamespace(
        selected_device_id=HYPER,
        fresh_device_state_map=lambda: {key: reading(value) for key, value in socs.items()},
        shadow_allocation_snapshots=lambda *, reserve_soc_pct, maximum_soc_pct: tuple(
            {"device_id": key, "soc_pct": value, "reserve_soc_pct": reserve_soc_pct,
             "maximum_soc_pct": maximum_soc_pct}
            for key, value in socs.items()
        ),
    )
    coordinator = _coordinator()
    coordinator.entry = SimpleNamespace(options=_options(saved))
    coordinator.native_zendure = runtime
    coordinator._persist["season_mode"] = season
    coordinator._get_setting = lambda key, default=None: 5.0 if key == "soc_min" else default
    return coordinator, runtime


def _reserves(coordinator, runtime, reserve):
    return {
        item["device_id"]: item["reserve_soc_pct"]
        for item in coordinator._member_allocation_snapshots(
            runtime, reserve_soc_pct=reserve, maximum_soc_pct=100.0,
        )
    }


def test_only_the_configured_member_gets_its_own_minimum() -> None:
    coordinator, runtime = _setup({HYPER: 50.0, SF800: 50.0}, {HYPER: 10.0})
    # Auch wenn schon die Grenze des Steuergeräts übergeben wird, behält das
    # andere Mitglied das gemeinsame Minimum.
    assert _reserves(coordinator, runtime, 10.0) == {HYPER: 10.0, SF800: 5.0}


@pytest.mark.parametrize(("saved", "season"), [({HYPER: 10.0}, "summer"), (None, "winter")])
def test_common_minimum_applies_in_summer_and_without_own_value(saved, season) -> None:
    coordinator, runtime = _setup({HYPER: 50.0, SF800: 50.0}, saved, season)
    assert coordinator._winter_member_minimums() == {}
    assert _reserves(coordinator, runtime, 5.0) == {HYPER: 5.0, SF800: 5.0}
    assert coordinator._group_discharge_soc(runtime, 50.0, 5.0) == (50.0, HYPER)


def test_discharge_gate_uses_each_members_own_reserve() -> None:
    # Steuergerät auf seiner Grenze (10 %), das andere Mitglied hat noch 3 %.
    coordinator, runtime = _setup({HYPER: 10.0, SF800: 8.0}, {HYPER: 10.0})
    soc, device = coordinator._group_discharge_soc(runtime, 10.0, 10.0)
    assert device == SF800
    assert soc - 10.0 == pytest.approx(3.0)
    # Beide an ihrer Grenze: Die Gruppe entlädt nicht, obwohl das
    # Steuergerät über dem gemeinsamen Minimum liegt.
    coordinator, runtime = _setup({HYPER: 10.0, SF800: 5.0}, {HYPER: 10.0})
    soc, _device = coordinator._group_discharge_soc(runtime, 10.0, 10.0)
    assert soc <= 10.0


def test_allocation_skips_only_the_member_below_its_own_minimum() -> None:
    coordinator, runtime = _setup({HYPER: 8.0, SF800: 8.0}, {HYPER: 10.0})
    reserves = _reserves(coordinator, runtime, 10.0)
    result = allocate_staged_efficiency(-500.0, tuple(
        ShadowDevice(
            device_id=key, name=key, available=True, configured=True, supported=True,
            hems_blocked=False, protected=False, soc_pct=8.0, reserve_soc_pct=reserves[key],
            maximum_soc_pct=100.0, capacity_kwh=1.92, max_charge_w=800.0,
            max_discharge_w=800.0, circuit_ids=(),
        ) for key in (HYPER, SF800)
    ))
    # Der Verteiler meldet Beträge ohne Vorzeichen, die Richtung steht extra.
    assert result.direction == "discharge"
    power = {item["device_id"]: item["proposed_power_w"] for item in result.devices}
    assert power[HYPER] == 0.0
    assert power[SF800] == 500.0


def test_saved_values_are_validated() -> None:
    assert winter_soc_minimums(_options({HYPER: "x", SF800: 80}), HYPER) == {SF800: 50.0}
    assert winter_soc_minimums(_options({HYPER: float("nan")}), HYPER) == {}
    assert winter_soc_minimums(_options({HYPER: 10}, control_enabled=False), HYPER) == {}
    assert winter_soc_minimums(None, HYPER) == {}


def test_coordinator_without_persisted_state_uses_the_common_minimum() -> None:
    coordinator, runtime = _setup({HYPER: 50.0, SF800: 50.0}, {HYPER: 10.0})
    del coordinator._persist
    assert coordinator._winter_member_minimums() == {}
    assert _reserves(coordinator, runtime, 5.0) == {HYPER: 5.0, SF800: 5.0}
