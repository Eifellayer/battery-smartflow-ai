"""Eigene SoC-Untergrenze je Gruppenmitglied im Winterbetrieb."""

from __future__ import annotations

from collections.abc import Mapping
import math

from .battery_groups import GROUP_OBJECTIVE_NEAR_ZERO, enabled_group_members
from .const import CONF_BATTERY_GROUPS

MEMBER_WINTER_SOC_MINIMUMS = "member_winter_soc_minimums"
MAX_WINTER_SOC_MINIMUM_PCT = 50


def winter_soc_minimums(options, selected_id) -> dict[str, float]:
    """Return the saved, valid winter minimums of the active group's members.

    Members without a saved value are left out; the common SoC minimum
    applies to them.
    """

    if not isinstance(options, Mapping) or not isinstance(selected_id, str):
        return {}
    saved = options.get(MEMBER_WINTER_SOC_MINIMUMS)
    if not isinstance(saved, Mapping) or not saved:
        return {}
    members = enabled_group_members(
        options.get(CONF_BATTERY_GROUPS), selected_id,
        objective=GROUP_OBJECTIVE_NEAR_ZERO,
    )
    if len(members) < 2:
        return {}
    minimums = {}
    for member in members:
        try:
            value = float(saved[member])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(value):
            minimums[member] = min(float(MAX_WINTER_SOC_MINIMUM_PCT), max(0.0, value))
    return minimums
