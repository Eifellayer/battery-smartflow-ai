"""Fork: Eine Notladung geht an erreichbare Mitglieder, auch wenn ein anderes scheitert."""

from __future__ import annotations

import asyncio
import sys
from types import ModuleType
from datetime import datetime, timezone
from types import SimpleNamespace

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


from custom_components.battery_smartflow_ai.coordinator import (  # noqa: E402
    ZendureSmartFlowCoordinator,
    _is_emergency_group_charge,
)
from custom_components.battery_smartflow_ai.core.models import (  # noqa: E402
    CommandExecutionResult,
    CommandExecutionStatus,
    DeviceCommand,
)

NOW = datetime(2026, 12, 26, 23, 30, tzinfo=timezone.utc)


def _runtime(fail: set[str]):
    writes: list[tuple[str, DeviceCommand]] = []

    async def execute(command, *, device_id=None):
        writes.append((device_id, command))
        if device_id in fail:
            return CommandExecutionResult(CommandExecutionStatus.FAILED, "transport_error")
        return CommandExecutionResult(CommandExecutionStatus.APPLIED, "complete")

    runtime = SimpleNamespace(
        control_enabled=True,
        selected_device_id="lead",
        async_execute_device_command=execute,
        fresh_device_state_map=lambda: {},
    )
    return runtime, writes


def _coordinator(targets, runtime):
    coordinator = ZendureSmartFlowCoordinator.__new__(ZendureSmartFlowCoordinator)
    coordinator._persist = {}
    coordinator._clock = SimpleNamespace(utc_now=lambda: NOW)
    coordinator.native_zendure = runtime
    coordinator._productive_group_targets = (
        lambda command, native_runtime, strategy_intent=None: ("group_control_active", targets)
    )
    return coordinator


def _targets(reason: str):
    return {
        "lead": DeviceCommand("input", input_limit_w=0.0, reason=reason,
                              metadata={"group_objective": "test"}),
        "hyper": DeviceCommand("input", input_limit_w=1000.0, reason=reason,
                               metadata={"group_objective": "test"}),
    }


def test_emergency_charge_reaches_hyper_when_lead_fails() -> None:
    runtime, writes = _runtime({"lead"})
    targets = _targets("emergency_latched_charge")
    coordinator = _coordinator(targets, runtime)
    command = DeviceCommand("input", input_limit_w=1000.0, reason="emergency_latched_charge")

    result = asyncio.run(coordinator._execute_device_command(command))

    assert result.status is CommandExecutionStatus.FAILED
    assert result.reason.startswith("group_member_command_failed_emergency_kept:")
    charged = [cmd for device, cmd in writes if device == "hyper" and cmd.input_limit_w > 0]
    assert charged, writes
    # Der Hyper wird danach nicht wieder angehalten, nur das gescheiterte Mitglied.
    stops = [device for device, cmd in writes if cmd.reason == "group_control_pause"]
    assert stops == ["lead"]


def test_normal_charge_still_stops_the_whole_group() -> None:
    runtime, writes = _runtime({"lead"})
    targets = _targets("economic_planning_charge")
    coordinator = _coordinator(targets, runtime)
    command = DeviceCommand("input", input_limit_w=1000.0, reason="economic_planning_charge")

    result = asyncio.run(coordinator._execute_device_command(command))

    assert result.reason.startswith("group_member_command_failed:")
    stops = sorted(device for device, cmd in writes if cmd.reason == "group_control_pause")
    assert stops == ["hyper", "lead"]


def test_emergency_detection_needs_a_charging_member() -> None:
    idle = {"a": DeviceCommand("input", input_limit_w=0.0, reason="emergency_latched_charge")}
    assert not _is_emergency_group_charge(DeviceCommand("input"), idle)
    assert _is_emergency_group_charge(
        DeviceCommand("input", reason="cell_voltage_emergency_charge"), _targets("x")
    )
