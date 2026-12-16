"""Die Prüfung "Befehl wirkt" misst die ganze Gruppe (Original d0ecdff5)."""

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

from types import SimpleNamespace

from custom_components.battery_smartflow_ai.coordinator import (
    ZendureSmartFlowCoordinator,
)

HYPER = "hyper"
SF800 = "sf800"


def _value(value):
    return SimpleNamespace(value=value, valid=value is not None)


def _state(charge, discharge):
    return SimpleNamespace(
        charge_power_w=_value(charge), discharge_power_w=_value(discharge)
    )


def _coordinator(control_enabled=True):
    coordinator = ZendureSmartFlowCoordinator.__new__(ZendureSmartFlowCoordinator)
    coordinator.entry = SimpleNamespace(options={
        "battery_groups": {
            "groups": {
                "home": {
                    "name": "Haus",
                    "members": [HYPER, SF800],
                    "control_enabled": control_enabled,
                }
            }
        }
    })
    return coordinator


def _runtime(states):
    return SimpleNamespace(
        control_enabled=True,
        selected_device_id=HYPER,
        fresh_device_state_map=lambda: states,
    )


def test_empty_selected_device_with_supplying_member_counts_group_power():
    """Hyper leer (0 W), der 800er liefert: der Befehl wirkt trotzdem."""
    runtime = _runtime({HYPER: _state(0.0, 0.0), SF800: _state(0.0, 620.0)})
    active, totals = _coordinator()._native_group_effectiveness_power(runtime)
    assert active is True
    assert totals == (0.0, 620.0)


def test_incomplete_group_measurement_is_not_replaced_by_one_member():
    runtime = _runtime({HYPER: _state(0.0, 0.0)})
    active, totals = _coordinator()._native_group_effectiveness_power(runtime)
    assert active is True
    assert totals is None


def test_without_controlled_group_the_selected_device_is_used():
    runtime = _runtime({HYPER: _state(0.0, 0.0), SF800: _state(0.0, 620.0)})
    active, totals = _coordinator(False)._native_group_effectiveness_power(
        runtime
    )
    assert active is False
    assert totals is None
