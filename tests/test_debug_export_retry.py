"""Fehlgeschlagener Debug-Export wird behalten und wiederholt (Original 0a538fad)."""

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

import asyncio
from types import SimpleNamespace

from custom_components.battery_smartflow_ai.coordinator import (
    ZendureSmartFlowCoordinator,
)
from custom_components.battery_smartflow_ai.debug_exporter import (
    DebugExportError,
)


class _Clock:
    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now


class _Hass:
    def __init__(self, failures):
        self.failures = failures
        self.calls = 0
        self.config = SimpleNamespace(config_dir="/tmp")

    async def async_add_executor_job(self, _job):
        self.calls += 1
        if self.calls <= self.failures:
            raise DebugExportError("Platte voll")
        return SimpleNamespace(path="/tmp/bsfai/debug/paket.json.gz")


def _coordinator(failures):
    coordinator = ZendureSmartFlowCoordinator.__new__(ZendureSmartFlowCoordinator)
    coordinator.hass = _Hass(failures)
    coordinator.entry = SimpleNamespace(entry_id="test")
    coordinator._clock = _Clock()
    coordinator._debug_last_package = None
    coordinator._debug_last_error = None
    coordinator._debug_pending_package = None
    coordinator._debug_export_retry_after_monotonic = 0.0
    coordinator._debug_export_in_progress = False
    return coordinator


def test_failed_export_is_retained_and_retried_after_60_seconds():
    coordinator = _coordinator(failures=1)
    package = object()

    asyncio.run(coordinator._async_export_debug_package(package))
    assert coordinator._debug_pending_package is package
    assert coordinator._debug_last_error == "Platte voll"

    coordinator._clock.now += 30
    asyncio.run(coordinator._async_retry_pending_debug_export())
    assert coordinator.hass.calls == 1

    coordinator._clock.now += 31
    asyncio.run(coordinator._async_retry_pending_debug_export())
    assert coordinator.hass.calls == 2
    assert coordinator._debug_pending_package is None
    assert coordinator._debug_last_error is None
    assert coordinator._debug_last_package.endswith(".json.gz")


def test_new_package_does_not_replace_unexported_one():
    coordinator = _coordinator(failures=5)
    first, second = object(), object()
    asyncio.run(coordinator._async_export_debug_package(first))
    asyncio.run(coordinator._async_export_debug_package(second))
    assert coordinator._debug_pending_package is first
    assert coordinator.hass.calls == 1
