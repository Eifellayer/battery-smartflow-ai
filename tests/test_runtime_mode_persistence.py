"""Auswahl von Betriebsart und manueller Aktion muss ein sofortiges Neuladen überstehen.

Übernommen aus dem Original (Commit 89a7c1c46, MIT-Lizenz).
"""

import asyncio

import pytest

from test_dev1_5_cell_voltage_and_house_load import ZendureSmartFlowCoordinator


def test_runtime_selections_are_saved_before_returning():
    coordinator = ZendureSmartFlowCoordinator.__new__(ZendureSmartFlowCoordinator)
    coordinator.runtime_mode = {"ai_mode": "automatic", "manual_action": "standby"}
    saved = []

    async def save():
        saved.append(dict(coordinator.runtime_mode))

    coordinator._save = save
    asyncio.run(coordinator.async_set_runtime_option("ai_mode", "manual"))
    asyncio.run(coordinator.async_set_runtime_option("manual_action", "discharge"))
    assert saved[-1] == {"ai_mode": "manual", "manual_action": "discharge"}
    with pytest.raises(ValueError):
        asyncio.run(coordinator.async_set_runtime_option("manual_action", "invalid"))
    assert len(saved) == 2


def test_coordinator_marks_discharge_hold_in_plan():
    """Eifellayer: der Plan zeigt, bis wann nach einem Entladeabbruch gehalten wird."""
    from datetime import datetime, timezone

    coordinator = ZendureSmartFlowCoordinator.__new__(ZendureSmartFlowCoordinator)
    t0 = datetime(2026, 12, 28, 14, 20, tzinfo=timezone.utc)
    assert coordinator._latch_economic_discharge(t0, {}, -500.0) == -500.0
    coordinator._latch_economic_discharge(t0.replace(minute=25), {}, 0.0)
    plan = {}
    assert coordinator._latch_economic_discharge(t0.replace(minute=26), plan, -200.0) == 0.0
    assert plan["discharge_hold_skipped_w"] == -200
    assert plan["discharge_hold_until"].startswith("2026-12-28")
