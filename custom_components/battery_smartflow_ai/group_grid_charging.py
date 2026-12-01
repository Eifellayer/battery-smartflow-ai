"""Per-system price thresholds for automatic AC purchases in a group."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence

from .const import CONF_NATIVE_ZENDURE_DEVICE_SETUPS
from .native_device_setup import native_device_profile_key

MEMBER_GRID_CHARGE_SPREADS = "member_grid_charge_spreads"
MAX_GRID_CHARGE_SPREAD_PCT = 100
DEFAULT_AC_ROUND_TRIP_EFFICIENCY = 0.81
# Kept for compatibility; the value now lives in the SF800Plus profile.
SF800_PLUS_SUMMER_PV_BUFFER_PCT = 10.0


def _profile_planning_values(profile_key):
    """Return (default spread or None, efficiency, summer PV buffer) of a model."""

    from .device_profiles import DEVICE_PROFILES

    profile = DEVICE_PROFILES.get(profile_key) if profile_key else None
    profile = profile if isinstance(profile, Mapping) else {}
    spread = profile.get("GRID_CHARGE_SPREAD_PCT")
    efficiency = profile.get("AC_ROUND_TRIP_EFFICIENCY", DEFAULT_AC_ROUND_TRIP_EFFICIENCY)
    buffer_pct = profile.get("SUMMER_PV_BUFFER_PCT", 0.0)
    return (
        float(spread) if spread is not None else None,
        float(efficiency),
        float(buffer_pct),
    )


def member_grid_charge_policy(options, members, default_spread_pct):
    """Return (gross price spread, AC efficiency, extra summer PV buffer) by device."""

    saved = options.get(MEMBER_GRID_CHARGE_SPREADS)
    saved = saved if isinstance(saved, Mapping) else {}
    setups = options.get(CONF_NATIVE_ZENDURE_DEVICE_SETUPS)
    profiles = {key: native_device_profile_key(setups, key) for key in members}
    values = {key: _profile_planning_values(profile) for key, profile in profiles.items()}
    # Per-device planning starts once a model brings its own spread or the
    # user saved one; otherwise the classic single threshold applies.
    if not any(item[0] is not None for item in values.values()) and not saved.keys() & profiles.keys():
        return {}

    policies = {}
    for key in profiles:
        profile_spread, efficiency, summer_pv_buffer_pct = values[key]
        default = profile_spread if profile_spread is not None else default_spread_pct
        try:
            spread = float(saved.get(key, default))
        except (TypeError, ValueError):
            spread = default
        if not math.isfinite(spread):
            spread = default
        policies[key] = (
            min(MAX_GRID_CHARGE_SPREAD_PCT, max(0.0, spread)),
            efficiency,
            summer_pv_buffer_pct,
        )
    return policies


def minimum_future_price(price: float, spread_pct: float, efficiency: float) -> float:
    """Apply the gross spread once and never buy below physical break-even."""

    if price <= 0:
        return 0.0
    return max(price * (1 + spread_pct / 100), price / efficiency)


def eligible_grid_charge_members(
    policies: Mapping, price: float | None, future_prices: Sequence[float], *, winter: bool,
) -> tuple[str, ...]:
    """Allow classic price charging only where no summer PV budget is required."""

    peak = max((value for value in future_prices if math.isfinite(value)), default=0.0)
    if price is None or not math.isfinite(price) or peak <= 0 or peak <= price:
        return ()
    return tuple(
        key for key, (spread, efficiency, summer_pv_buffer_pct) in policies.items()
        if (winter or not summer_pv_buffer_pct)
        and peak + 1e-9 >= minimum_future_price(price, spread, efficiency)
    )


def summer_grid_charge_budget_kwh(
    *, capacity_kwh: float, soc_pct: float, maximum_soc_pct: float,
    extra_buffer_pct: float, expected_solar_input_kwh: float, round_trip_efficiency: float,
) -> float:
    """AC energy that fits below the SoC limit after forecast PV and its buffer."""

    charge_efficiency = math.sqrt(round_trip_efficiency)
    space_in_battery_kwh = capacity_kwh * (maximum_soc_pct - soc_pct - extra_buffer_pct) / 100
    return max(0.0, space_in_battery_kwh / charge_efficiency - expected_solar_input_kwh)
