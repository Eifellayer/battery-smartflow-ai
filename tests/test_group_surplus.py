from types import SimpleNamespace

from support import bootstrap  # noqa: F401

from custom_components.battery_smartflow_ai.group_surplus import surplus_redirect_targets


def _measured(value):
    return SimpleNamespace(valid=True, value=value)


def _snapshots(hyper_soc=100, sf_soc=70):
    return {
        "hyper": {"soc_pct": hyper_soc, "maximum_soc_pct": 100, "max_charge_w": 1200, "max_discharge_w": 1200},
        "sf800": {"soc_pct": sf_soc, "maximum_soc_pct": 100, "max_charge_w": 1000, "max_discharge_w": 800},
    }


STATES = {"hyper": SimpleNamespace(pv_power_w=_measured(370)), "sf800": SimpleNamespace(pv_power_w=None)}


def test_export_from_full_hyper_goes_into_the_800():
    # 30.11.: Hyper full passes 370 W PV through, house needs ~200 W, 160 W export.
    targets = surplus_redirect_targets(
        _snapshots(), STATES, {}, grid_import_w=0, grid_export_w=160,
    )
    assert targets == {"hyper": -370, "sf800": 160}


def test_small_export_does_not_start_charging():
    assert surplus_redirect_targets(
        _snapshots(), STATES, {}, grid_import_w=0, grid_export_w=50,
    ) is None


def test_running_redirect_follows_the_grid_meter():
    previous = {"sf800": {"power_w": 160}}
    # 20 W import now: take a little less.
    assert surplus_redirect_targets(
        _snapshots(), STATES, previous, grid_import_w=20, grid_export_w=0,
    )["sf800"] == 140
    # Surplus gone (cloud): stop below 30 W.
    assert surplus_redirect_targets(
        _snapshots(), STATES, previous, grid_import_w=150, grid_export_w=0,
    ) is None


def test_no_redirect_without_a_full_member_or_free_room():
    assert surplus_redirect_targets(
        _snapshots(hyper_soc=90), STATES, {}, grid_import_w=0, grid_export_w=200,
    ) is None
    assert surplus_redirect_targets(
        _snapshots(sf_soc=100), STATES, {}, grid_import_w=0, grid_export_w=200,
    ) is None


def test_full_member_never_outputs_more_than_its_pv():
    states = {"hyper": SimpleNamespace(pv_power_w=_measured(1500)), "sf800": SimpleNamespace(pv_power_w=None)}
    targets = surplus_redirect_targets(
        _snapshots(), states, {}, grid_import_w=0, grid_export_w=2000,
    )
    assert targets["hyper"] == -1200
    assert targets["sf800"] == 1000


def test_missing_grid_reading_disables_the_rule():
    assert surplus_redirect_targets(
        _snapshots(), STATES, {}, grid_import_w=None, grid_export_w=160,
    ) is None


from custom_components.battery_smartflow_ai.group_surplus import pv_passthrough_outputs


def test_own_pv_goes_to_the_house_instead_of_the_battery():
    # 01.12. 15:00: Hyper 360 W PV charged its own battery, house 475 W,
    # 377 W from the grid, the 800 discharged 98 W.
    snapshots = _snapshots(hyper_soc=83, sf_soc=100)
    states = {"hyper": SimpleNamespace(pv_power_w=_measured(360)), "sf800": SimpleNamespace(pv_power_w=None)}
    first = pv_passthrough_outputs(
        snapshots, states, {"hyper": {"power_w": 0}}, {"sf800": 135, "hyper": 0},
        grid_import_w=377, grid_export_w=0,
    )
    assert first == {"hyper": 188}
    second = pv_passthrough_outputs(
        snapshots, states, {"hyper": {"power_w": -188}}, {"sf800": 135, "hyper": 0},
        grid_import_w=189, grid_export_w=0,
    )
    assert second == {"hyper": 282}
    # Converges to the PV power, never more.
    third = pv_passthrough_outputs(
        snapshots, states, {"hyper": {"power_w": -340}}, {"sf800": 135, "hyper": 0},
        grid_import_w=100, grid_export_w=0,
    )
    assert third == {"hyper": 360}


def test_passthrough_backs_off_on_export_and_keeps_planned_output():
    snapshots = _snapshots(hyper_soc=83, sf_soc=100)
    states = {"hyper": SimpleNamespace(pv_power_w=_measured(360)), "sf800": SimpleNamespace(pv_power_w=None)}
    # Exporting 80 W: lower the passthrough.
    assert pv_passthrough_outputs(
        snapshots, states, {"hyper": {"power_w": -360}}, {"hyper": 0},
        grid_import_w=0, grid_export_w=80,
    ) == {"hyper": 320}
    # A planned battery output above the PV stays untouched.
    assert pv_passthrough_outputs(
        snapshots, states, {"hyper": {"power_w": -500}}, {"hyper": 500},
        grid_import_w=50, grid_export_w=0,
    ) == {}
    # No PV, no change.
    no_pv = {"hyper": SimpleNamespace(pv_power_w=_measured(0)), "sf800": SimpleNamespace(pv_power_w=None)}
    assert pv_passthrough_outputs(
        snapshots, no_pv, {}, {}, grid_import_w=300, grid_export_w=0,
    ) == {}
