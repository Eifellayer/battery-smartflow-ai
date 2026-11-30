"""Strict conversion of Recorder power statistics into learned-load slots."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any, Iterable, Mapping


FIVE_MINUTES = timedelta(minutes=5)
FIFTEEN_MINUTES = timedelta(minutes=15)
MAX_HOUSE_LOAD_W = 20_000.0


class RecorderLoadImportError(ValueError):
    """Raised when Recorder data cannot be imported without guessing."""


def _utc_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        parsed = datetime.fromtimestamp(float(value), tz=timezone.utc)
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise RecorderLoadImportError("invalid_statistic_start")

    if parsed.tzinfo is None:
        raise RecorderLoadImportError("naive_statistic_start")
    return parsed.astimezone(timezone.utc)


def validate_house_load_source(
    *, entity_id: str, device_class: object, state_class: object, unit: object
) -> float:
    """Validate an explicitly selected complete house-load power sensor.

    The service deliberately does not derive load from grid import.  Semantic
    confirmation remains explicit in the service call; these checks prevent an
    energy counter or an incompatible unit from being accepted accidentally.
    """

    if not str(entity_id).startswith("sensor."):
        raise RecorderLoadImportError("source_must_be_sensor")
    normalized_entity_id = str(entity_id).lower()
    if any(
        marker in normalized_entity_id
        for marker in ("netzbezug", "grid_import", "power_import", "import_total")
    ):
        raise RecorderLoadImportError("grid_import_is_not_house_load")
    if str(device_class or "").lower() != "power":
        raise RecorderLoadImportError("source_must_be_power_sensor")
    if str(state_class or "").lower() != "measurement":
        raise RecorderLoadImportError("source_must_be_measurement")

    normalized_unit = str(unit or "").strip().lower()
    if normalized_unit == "w":
        return 1.0
    if normalized_unit == "kw":
        return 1000.0
    raise RecorderLoadImportError("source_unit_must_be_w_or_kw")


def build_learned_slots_from_five_minute_statistics(
    rows: Iterable[Mapping[str, Any]],
    *,
    start: datetime,
    end: datetime,
    watts_per_unit: float,
) -> dict[str, float]:
    """Build exact 15-minute energy slots from complete five-minute means.

    Every expected five-minute interval must exist exactly once.  Missing,
    duplicate, invalid, negative or implausibly high values reject the whole
    import; no interpolation, fallback or synthetic value is used.
    """

    start_utc = _utc_datetime(start)
    end_utc = _utc_datetime(end)
    if end_utc <= start_utc:
        raise RecorderLoadImportError("invalid_period")
    if start_utc.minute % 15 or start_utc.second or start_utc.microsecond:
        raise RecorderLoadImportError("period_must_align_to_quarter_hour")
    if end_utc.minute % 15 or end_utc.second or end_utc.microsecond:
        raise RecorderLoadImportError("period_must_align_to_quarter_hour")

    expected_count = int((end_utc - start_utc) / FIVE_MINUTES)
    values: dict[datetime, float] = {}
    for row in rows:
        ts = _utc_datetime(row.get("start"))
        if ts < start_utc or ts >= end_utc:
            continue
        if ts.second or ts.microsecond or ts.minute % 5:
            raise RecorderLoadImportError("statistics_not_five_minute_aligned")
        if ts in values:
            raise RecorderLoadImportError("duplicate_statistic_interval")

        try:
            watts = float(row.get("mean")) * float(watts_per_unit)
        except (TypeError, ValueError):
            raise RecorderLoadImportError("missing_statistic_mean") from None
        if not math.isfinite(watts) or watts < 0.0:
            raise RecorderLoadImportError("invalid_statistic_mean")
        if watts > MAX_HOUSE_LOAD_W:
            raise RecorderLoadImportError("house_load_above_supported_limit")
        values[ts] = watts

    if len(values) != expected_count:
        raise RecorderLoadImportError(
            f"incomplete_statistics:{len(values)}/{expected_count}"
        )

    slots: dict[str, float] = {}
    cursor = start_utc
    while cursor < end_utc:
        samples = [values.get(cursor + FIVE_MINUTES * offset) for offset in range(3)]
        if any(sample is None for sample in samples):
            raise RecorderLoadImportError("incomplete_quarter_hour")
        energy_kwh = sum(float(sample) for sample in samples) / 12.0 / 1000.0
        slots[cursor.isoformat()] = round(energy_kwh, 6)
        cursor += FIFTEEN_MINUTES

    return slots


def merge_missing_learned_slots(
    existing: Mapping[str, object], imported: Mapping[str, float]
) -> tuple[dict[str, float], int]:
    """Fill only absent slots, preserving all measurements learned live."""

    merged: dict[str, float] = {}
    for key, value in existing.items():
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(numeric) and numeric >= 0.0:
            merged[str(key)] = numeric

    added = 0
    for key, value in imported.items():
        if key in merged:
            continue
        merged[key] = float(value)
        added += 1
    return merged, added
