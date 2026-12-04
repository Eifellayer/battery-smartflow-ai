"""Gruppenentladung: stabiler Lead, Spitzenreserve und überbrückter Plan."""

from __future__ import annotations

import sys
from types import ModuleType

from support import bootstrap

bootstrap()

ha_helpers = ModuleType("homeassistant.helpers")
ha_helpers.__path__ = []
sys.modules.setdefault("homeassistant.helpers", ha_helpers)
ha_event = ModuleType("homeassistant.helpers.event")
ha_event.async_call_later = lambda *_args, **_kwargs: None
ha_event.async_track_state_change_event = lambda *_args, **_kwargs: None
ha_event.async_track_time_interval = lambda *_args, **_kwargs: None
sys.modules.setdefault("homeassistant.helpers.event", ha_event)
ha_storage = ModuleType("homeassistant.helpers.storage")


class _Store:
    def __init__(self, *_args, **_kwargs):
        pass


ha_storage.Store = _Store
sys.modules.setdefault("homeassistant.helpers.storage", ha_storage)
ha_coordinator = ModuleType("homeassistant.helpers.update_coordinator")


class _DataUpdateCoordinator:
    @classmethod
    def __class_getitem__(cls, _item):
        return cls

    def __init__(self, *_args, **_kwargs):
        pass


class _UpdateFailed(Exception):
    pass


ha_coordinator.DataUpdateCoordinator = _DataUpdateCoordinator
ha_coordinator.UpdateFailed = _UpdateFailed
sys.modules.setdefault("homeassistant.helpers.update_coordinator", ha_coordinator)
ha_aiohttp = ModuleType("homeassistant.helpers.aiohttp_client")
ha_aiohttp.async_get_clientsession = lambda *_args, **_kwargs: None
sys.modules.setdefault("homeassistant.helpers.aiohttp_client", ha_aiohttp)

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from custom_components.battery_smartflow_ai.coordinator import (
    ZendureSmartFlowCoordinator,
    _group_discharge_within_budget,
    _hems_confirmation_pending,
)
from custom_components.battery_smartflow_ai.shadow_allocator import (
    ShadowDevice,
    allocate_staged_efficiency,
)

HYPER = "hyper"
SF800 = "sf800"
NOW = datetime(2026, 12, 3, 15, 58, tzinfo=timezone.utc)


def _device(device_id: str, soc: float, *, peak: bool = False) -> ShadowDevice:
    return ShadowDevice(
        device_id=device_id, name=device_id, available=True, configured=True,
        supported=True, hems_blocked=False, protected=False, soc_pct=soc,
        reserve_soc_pct=10.0, maximum_soc_pct=100.0, capacity_kwh=1.92,
        max_charge_w=1200.0 if device_id == HYPER else 1000.0,
        max_discharge_w=1200.0 if device_id == HYPER else 800.0,
        peak_reserve_only=peak,
    )


def _split(target: float, devices, lead=None) -> dict[str, float]:
    allocation = allocate_staged_efficiency(target, devices, preferred_lead_device_id=lead)
    return {item["device_id"]: item["proposed_power_w"] for item in allocation.devices}


def _coordinator(settings=None) -> ZendureSmartFlowCoordinator:
    coordinator = ZendureSmartFlowCoordinator.__new__(ZendureSmartFlowCoordinator)
    coordinator._clock = SimpleNamespace(utc_now=lambda: NOW)
    coordinator._persist = {}
    values = {"group_peak_reserve_soc": 30.0, **(settings or {})}
    coordinator._get_setting = lambda key, default=None: values.get(key, default)
    return coordinator


def test_load_drop_cuts_the_second_member_first() -> None:
    devices = (_device(HYPER, 50), _device(SF800, 60))
    before = _split(-2000.0, devices, lead=SF800)
    assert before == {SF800: 800.0, HYPER: 1200.0}
    # Nach dem Lastabfall bleibt der schnelle Lead, der träge Hyper wird gesenkt.
    after = _split(-650.0, devices, lead=SF800)
    assert after[SF800] == 600.0
    assert after[HYPER] == 50.0


def test_member_in_peak_reserve_only_covers_what_the_other_cannot() -> None:
    devices = (_device(HYPER, 50), _device(SF800, 29, peak=True))
    # Der bevorzugte 800er liegt in seiner Reserve: der Hyper übernimmt allein.
    assert _split(-900.0, devices, lead=SF800) == {HYPER: 900.0, SF800: 0.0}
    allocation = allocate_staged_efficiency(-900.0, devices, preferred_lead_device_id=SF800)
    assert allocation.lead_device_id == HYPER
    # Eine Spitze über dem Hyper-Maximum holt den 800er dazu.
    assert _split(-1700.0, devices, lead=SF800) == {HYPER: 1200.0, SF800: 500.0}


def test_reserve_is_shared_again_when_every_member_is_inside_it() -> None:
    devices = (_device(HYPER, 25, peak=True), _device(SF800, 28, peak=True))
    split = _split(-1000.0, devices)
    assert split[HYPER] > 0 and split[SF800] > 0
    assert sum(split.values()) == 1000.0


def test_peak_reserve_membership_has_hysteresis() -> None:
    coordinator = _coordinator()
    snapshots = {
        HYPER: {"soc_pct": 50.0, "reserve_soc_pct": 10.0},
        SF800: {"soc_pct": 30.0, "reserve_soc_pct": 10.0},
    }
    assert coordinator._group_peak_reserve_members([HYPER, SF800], snapshots) == {SF800}
    snapshots[SF800]["soc_pct"] = 31.0
    assert coordinator._group_peak_reserve_members([HYPER, SF800], snapshots) == {SF800}
    snapshots[SF800]["soc_pct"] = 33.0
    assert coordinator._group_peak_reserve_members([HYPER, SF800], snapshots) == set()
    snapshots[SF800]["soc_pct"] = 31.0
    assert coordinator._group_peak_reserve_members([HYPER, SF800], snapshots) == set()


def test_peak_reserve_can_be_switched_off() -> None:
    coordinator = _coordinator({"group_peak_reserve_soc": 0.0})
    snapshots = {
        HYPER: {"soc_pct": 20.0, "reserve_soc_pct": 10.0},
        SF800: {"soc_pct": 20.0, "reserve_soc_pct": 10.0},
    }
    assert coordinator._group_peak_reserve_members([HYPER, SF800], snapshots) == set()
    # Ein einzelnes Gerät hat niemanden, für den es Reserve halten müsste.
    coordinator = _coordinator()
    assert coordinator._group_peak_reserve_members([SF800], snapshots) == set()


def test_member_in_peak_reserve_does_not_lead() -> None:
    coordinator = _coordinator()
    coordinator._persist["group_control_lead_state"] = {
        "group_id": "home", "device_id": SF800,
        "selected_at": NOW.isoformat(), "last_active_at": NOW.isoformat(),
    }
    natural = SimpleNamespace(
        lead_device_id=HYPER,
        devices=[
            {"device_id": HYPER, "effective_limit_w": 1200.0, "reasons": ["lead_selected"]},
            {"device_id": SF800, "effective_limit_w": 800.0, "reasons": ["peak_reserve_only"]},
        ],
    )
    lead = coordinator._stable_group_lead_device_id(
        group_id="home", target_w=-500.0, natural_allocation=natural,
        snapshots_by_id={HYPER: {"soc_pct": 50}, SF800: {"soc_pct": 29}},
        preferred_lead=SF800,
    )
    assert lead == HYPER


def test_discharge_plan_is_one_group_budget() -> None:
    limits = {HYPER: 0.0, SF800: 416.0}
    # Wer liefert, entscheidet der Lead; begrenzt wird nur die Summe.
    assert _group_discharge_within_budget(-900.0, limits, [HYPER, SF800]) == -416.0
    assert _group_discharge_within_budget(-300.0, limits, [HYPER, SF800]) == -300.0
    assert _group_discharge_within_budget(-900.0, {HYPER: 500.0, "gone": 400.0}, [HYPER]) == -500.0


def test_a_single_missing_plan_cycle_is_bridged() -> None:
    coordinator = _coordinator()
    plan = {
        "status": "active",
        "discharge_kwh": {
            "start": NOW.isoformat(),
            "end": (NOW + timedelta(minutes=2)).isoformat(),
        },
        "_member_limits_w": {SF800: 600.0},
    }
    assert coordinator._hold_economic_plan(NOW, dict(plan), -600.0)[1] == -600.0

    later = NOW + timedelta(seconds=10)
    held, power = coordinator._hold_economic_plan(
        later, {"status": "device_data_missing", "detail": "soc_or_capacity_missing"}, None,
    )
    assert power == -600.0
    assert held["status"] == "active"
    assert held["_member_limits_w"] == {SF800: 600.0}
    assert held["held_after"]["detail"] == "soc_or_capacity_missing"

    # Zu lange her: die Ersatzregeln übernehmen wieder.
    too_late = NOW + timedelta(seconds=60)
    assert coordinator._hold_economic_plan(
        too_late, {"status": "device_data_missing"}, None,
    )[1] is None


def test_bridge_ends_with_the_live_slot_and_for_real_reasons() -> None:
    coordinator = _coordinator()
    plan = {
        "status": "active",
        "discharge_kwh": {
            "start": NOW.isoformat(),
            "end": (NOW + timedelta(seconds=20)).isoformat(),
        },
    }
    coordinator._hold_economic_plan(NOW, dict(plan), -600.0)
    assert coordinator._hold_economic_plan(
        NOW + timedelta(seconds=25), {"status": "device_data_missing"}, None,
    )[1] is None

    coordinator._hold_economic_plan(NOW, dict(plan), -600.0)
    # Manueller Modus oder abgeschaltete Gruppe sind kein Aussetzer.
    assert coordinator._hold_economic_plan(NOW + timedelta(seconds=5), None, None) == (None, None)


def test_only_an_unconfirmed_hems_state_is_skipped() -> None:
    assert _hems_confirmation_pending({"hems_blocked": True, "hems_status": "unknown"})
    assert not _hems_confirmation_pending({"hems_blocked": True, "hems_status": "active"})
    assert not _hems_confirmation_pending({"hems_blocked": False, "hems_status": "inactive"})


def _pv_state(value, valid=True):
    return SimpleNamespace(pv_power_w=SimpleNamespace(value=value, valid=valid))


def test_group_pv_sums_members_and_tolerates_missing_readings() -> None:
    coordinator = _coordinator()
    coordinator.entry = SimpleNamespace(options={"battery_groups": {"version": 1, "groups": {
        "home": {"name": "Haus", "members": [HYPER, SF800], "control_enabled": True},
    }}})
    runtime = SimpleNamespace(
        selected_device_id=HYPER,
        fresh_device_state_map=lambda: {HYPER: _pv_state(300.0), SF800: _pv_state(120.0)},
    )
    assert coordinator._native_group_pv_power(runtime, 300.0) == 420.0
    runtime.fresh_device_state_map = lambda: {HYPER: _pv_state(300.0), SF800: _pv_state(None, False)}
    assert coordinator._native_group_pv_power(runtime, 300.0) == 300.0
    runtime.fresh_device_state_map = lambda: {}
    assert coordinator._native_group_pv_power(runtime, 250.0) == 250.0
