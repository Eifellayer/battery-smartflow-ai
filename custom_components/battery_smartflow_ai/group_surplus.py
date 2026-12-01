"""Move PV surplus of a full group member into a member with free room.

Eifellayer: a full member with its own PV passes the solar power straight
to the AC side. When that is more than the house needs, the rest went to
the grid even though another member of the group still had room. The group
controller only knows one direction for all members, so this case gets its
own, deliberately small rule:

* the full member keeps passing its PV through (output limit = PV power),
  never more, so its battery is not drained into the other member;
* the member with room charges exactly the measured export, closed loop on
  the grid meter (previous target + export - import);
* the rule starts only at a clear export and ends when the surplus is gone.
"""

from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any

START_EXPORT_W = 80.0
KEEP_MIN_W = 30.0
FULL_MARGIN_PCT = 0.5
PASSTHROUGH_GAIN = 0.5


def _value(measured: Any) -> float | None:
    if measured is None or not getattr(measured, "valid", False):
        return None
    try:
        value = float(getattr(measured, "value", None))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _previous_power(previous: Mapping[str, Any], device_id: str) -> float:
    item = previous.get(device_id)
    if not isinstance(item, Mapping):
        return 0.0
    try:
        value = float(item.get("power_w", 0.0))
    except (TypeError, ValueError):
        return 0.0
    return value if math.isfinite(value) else 0.0


def surplus_redirect_targets(
    snapshots: Mapping[str, Mapping[str, Any]],
    states: Mapping[str, Any],
    previous: Mapping[str, Any],
    *,
    grid_import_w: float | None,
    grid_export_w: float | None,
    start_export_w: float = START_EXPORT_W,
    keep_min_w: float = KEEP_MIN_W,
) -> dict[str, float] | None:
    """Return signed per-member targets (W, + charge, - output) or ``None``."""

    if grid_import_w is None or grid_export_w is None:
        return None
    grid_import_w, grid_export_w = float(grid_import_w), float(grid_export_w)
    if not (math.isfinite(grid_import_w) and math.isfinite(grid_export_w)):
        return None

    sources: dict[str, float] = {}
    rooms: list[tuple[float, str]] = []
    for device_id, snapshot in snapshots.items():
        soc = snapshot.get("soc_pct")
        maximum = snapshot.get("maximum_soc_pct")
        if soc is None or maximum is None:
            return None
        soc, maximum = float(soc), float(maximum)
        pv_w = _value(getattr(states.get(device_id), "pv_power_w", None))
        if soc >= maximum - FULL_MARGIN_PCT:
            if pv_w is not None and pv_w > 0.0:
                sources[device_id] = min(pv_w, float(snapshot.get("max_discharge_w") or 0.0))
            continue
        if float(snapshot.get("max_charge_w") or 0.0) > 0.0:
            rooms.append((soc, device_id))
    if not sources or not rooms:
        return None

    # Prefer the member that is already taking the surplus, then the emptiest.
    taking = [device_id for _soc, device_id in rooms if _previous_power(previous, device_id) > 0.0]
    sink = taking[0] if taking else min(rooms)[1]
    previous_charge = max(0.0, _previous_power(previous, sink))
    wanted = previous_charge + grid_export_w - grid_import_w
    if previous_charge <= 0.0 and grid_export_w < start_export_w:
        return None
    if wanted < keep_min_w:
        return None
    charge_w = min(wanted, float(snapshots[sink].get("max_charge_w") or 0.0))

    targets = {device_id: 0.0 for device_id in snapshots}
    for device_id, pv_w in sources.items():
        targets[device_id] = -max(0.0, pv_w)
    targets[sink] = float(math.floor(charge_w))
    return targets


def pv_passthrough_outputs(
    snapshots: Mapping[str, Mapping[str, Any]],
    states: Mapping[str, Any],
    previous: Mapping[str, Any],
    planned_outputs_w: Mapping[str, float],
    *,
    grid_import_w: float | None,
    grid_export_w: float | None,
) -> dict[str, float]:
    """Let a member's own PV reach the house instead of its battery.

    Eifellayer: the plan subtracts all PV from the house load and asks the
    batteries only for the rest. A member with its own PV that got no output
    target stored that PV in its battery while the house drew from the grid
    (and paid the storage losses later). Each such member now outputs up to
    its PV power, closed loop on the grid meter so nothing is exported.
    Returns the raised output targets (W) only for members that change.
    """

    if grid_import_w is None or grid_export_w is None:
        return {}
    grid_import_w, grid_export_w = float(grid_import_w), float(grid_export_w)
    if not (math.isfinite(grid_import_w) and math.isfinite(grid_export_w)):
        return {}
    raised: dict[str, float] = {}
    for device_id, snapshot in snapshots.items():
        pv_w = _value(getattr(states.get(device_id), "pv_power_w", None))
        if pv_w is None or pv_w <= 0.0:
            continue
        max_out = float(snapshot.get("max_discharge_w") or 0.0)
        planned = max(0.0, float(planned_outputs_w.get(device_id, 0.0)))
        last_out = max(0.0, -_previous_power(previous, device_id))
        # Half gain: the group controller corrects the same grid error, two
        # full-gain loops on one meter would overshoot each other.
        wanted = min(pv_w, max_out, max(0.0, last_out + PASSTHROUGH_GAIN * (grid_import_w - grid_export_w)))
        target = float(math.floor(max(planned, wanted)))
        if target > planned + 0.5:
            raised[device_id] = target
    return raised
