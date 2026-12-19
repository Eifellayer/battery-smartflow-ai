"""Eifellayer: Langzeitspeicher – ein sonst ungenutztes Gruppenmitglied vorladen.

Die normale Planung sieht nur die veröffentlichten Tarife (meist bis zum
nächsten Abend). Bleibt ein Akku dort ganz ungenutzt, plant dieses Modul
zusätzlich mit einer Preisprognose über mehrere Tage. Lohnt sich laut
Prognose ein Vorladen jetzt und eine Entladung an einem späteren, teureren
Tag – nach Lade-, Entlade- und Standverlusten –, übernimmt der Akku diesen
erweiterten Plan und hält die Ladung bis dahin.

Die Prognose ist ein Großhandels- oder Endkundenpreis. Sie wird über die
Abschnitte, für die schon echte Tarife vorliegen, linear auf den eigenen
Tarif umgerechnet. Gerechnet wird vorsichtig: Einkauf zum oberen, Verbrauch
zum unteren Rand der Prognose.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import math
import statistics

from .core.economic_schedule import (
    EconomicBattery,
    EconomicDispatch,
    EconomicSchedule,
    EconomicSlot,
    plan_split_economic_dispatch,
)

CONF_LONG_TERM_STORAGE_ENABLED = "long_term_storage_enabled"
CONF_LONG_TERM_PRICE_FORECAST_ENTITY = "long_term_price_forecast_entity"
PERSIST_LONG_TERM_MEMBERS = "long_term_storage_members"

# Wie weit über die veröffentlichten Preise hinaus geplant wird.
LONG_TERM_HORIZON_HOURS = 96
# Mindestgewinn je kWh, die später ins Haus geht (Tarifeinheit, z. B. EUR).
LONG_TERM_MIN_GAIN_PER_KWH = 0.03
# Standverluste beim Halten (Selbstentladung, Eigenverbrauch der Elektronik),
# vorsichtig angesetzt: 1 % je Tag.
LONG_TERM_STANDBY_LOSS_PER_DAY = 0.01
# Darunter gilt ein Akku als leer, die Langzeit-Bindung endet.
LONG_TERM_EMPTY_KWH = 0.05
_MIN_CALIBRATION_POINTS = 8

LONG_TERM_STATES = [
    "off",
    "no_forecast",
    "inactive",
    "planned",
    "charging",
    "holding",
    "discharging",
]


@dataclass(frozen=True)
class ForecastPoint:
    start: datetime
    end: datetime
    price: float
    low: float | None = None
    high: float | None = None
    forecast: bool = True


@dataclass(frozen=True)
class Calibration:
    offset: float
    factor: float
    points: int

    def apply(self, value: float) -> float:
        return self.offset + self.factor * value


@dataclass
class LongTermResult:
    schedule: EconomicSchedule
    active: dict[str, dict] = field(default_factory=dict)
    state: str = "inactive"


def _as_float(value) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _as_datetime(value) -> datetime | None:
    if isinstance(value, datetime):
        moment = value
    elif isinstance(value, str):
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if moment.tzinfo is None:
        return None
    return moment.astimezone(timezone.utc)


def parse_price_forecast(attributes: Mapping | None) -> tuple[ForecastPoint, ...]:
    """Read a price series from common forecast sensors.

    Unterstützt Listen unter ``prices`` (Einträge mit ``time``/``start``,
    ``price``, optional ``p10``/``p90`` und ``source``) sowie die Listen
    ``raw_today``, ``raw_tomorrow`` und ``raw_forecast`` (``start``, ``end``,
    ``value``). Fehlt ein Ende, reicht ein Eintrag bis zum nächsten.
    """

    if not isinstance(attributes, Mapping):
        return ()
    raw: list[tuple[datetime, datetime | None, float, float | None, float | None, bool]] = []
    for key in ("prices", "raw_today", "raw_tomorrow", "raw_forecast"):
        items = attributes.get(key)
        if not isinstance(items, (list, tuple)):
            continue
        for item in items:
            if not isinstance(item, Mapping):
                continue
            start = _as_datetime(item.get("start", item.get("time", item.get("start_time"))))
            price = _as_float(item.get("price", item.get("value", item.get("price_per_kwh"))))
            if start is None or price is None:
                continue
            end = _as_datetime(item.get("end", item.get("end_time")))
            source = str(item.get("source") or "")
            is_forecast = key == "raw_forecast" or source == "forecast"
            raw.append((
                start, end, price, _as_float(item.get("p10")), _as_float(item.get("p90")), is_forecast,
            ))
    if not raw:
        return ()
    raw.sort(key=lambda item: item[0])
    points: list[ForecastPoint] = []
    for index, (start, end, price, low, high, is_forecast) in enumerate(raw):
        if points and start < points[-1].end:
            continue  # doppelte oder überlappende Einträge
        if end is None:
            following = next((item[0] for item in raw[index + 1:] if item[0] > start), None)
            if following is None:
                step = (points[-1].end - points[-1].start) if points else timedelta(hours=1)
                following = start + step
            end = following
        if end <= start or end - start > timedelta(hours=2):
            continue
        points.append(ForecastPoint(start, end, price, low, high, is_forecast))
    return tuple(points)


def _forecast_value_at(points: Sequence[ForecastPoint], moment: datetime) -> float | None:
    for point in points:
        if point.start <= moment < point.end:
            return point.price
    return None


def calibrate(
    tariffs: Iterable[tuple[datetime, float]], points: Sequence[ForecastPoint],
) -> Calibration | None:
    """Fit tariff = offset + factor * forecast over the published overlap."""

    pairs = []
    for start, price in tariffs:
        value = _forecast_value_at(points, start.astimezone(timezone.utc))
        if value is not None and math.isfinite(price):
            pairs.append((value, price))
    if len(pairs) < _MIN_CALIBRATION_POINTS:
        return None
    xs = [x for x, _ in pairs]
    ys = [y for _, y in pairs]
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    factor = None
    if variance > 1e-6:
        factor = sum((x - mean_x) * (y - mean_y) for x, y in pairs) / variance
    if factor is None or not 0.5 <= factor <= 2.0:
        # Zu wenig Streuung oder unplausibel: nur den festen Abstand übernehmen.
        return Calibration(statistics.median(y - x for x, y in pairs), 1.0, len(pairs))
    return Calibration(mean_y - factor * mean_x, factor, len(pairs))


def forecast_slots(
    after: datetime,
    points: Sequence[ForecastPoint],
    calibration: Calibration,
    *,
    until: datetime,
    load_kwh: Callable[[datetime, datetime], float],
) -> tuple[EconomicSlot, ...]:
    """Contiguous slots after the published tariffs, priced cautiously."""

    after = after.astimezone(timezone.utc)
    cursor = after
    slots = []
    for point in points:
        if point.end <= cursor:
            continue
        if point.start > cursor or cursor >= until:
            break
        end = min(point.end, until)
        middle = point.price
        low = (point.low + middle) / 2 if point.low is not None and point.low < middle else middle
        high = (point.high + middle) / 2 if point.high is not None and point.high > middle else middle
        slots.append(EconomicSlot(
            cursor, end, calibration.apply(low), max(0.0, load_kwh(cursor, end)),
            purchase_price=calibration.apply(high),
        ))
        cursor = end
    return tuple(slots)


def _sum(dispatch: Sequence[EconomicDispatch], field_name: str, device_id: str) -> float:
    return sum(float(getattr(item, field_name).get(device_id, 0.0)) for item in dispatch)


def plan_long_term_storage(
    slots: Sequence[EconomicSlot],
    extra_slots: Sequence[EconomicSlot],
    batteries: Sequence[EconomicBattery],
    normal: EconomicSchedule,
    *,
    latched: Iterable[str],
    max_input_w: float,
    max_output_w: float,
    export_price: float,
) -> LongTermResult:
    """Use the multi-day plan for members that would otherwise sit idle."""

    count = len(normal.dispatch)
    latched = {key for key in latched if any(b.device_id == key for b in batteries)}
    idle = {
        battery.device_id for battery in batteries
        if battery.allow_grid_charge
        and _sum(normal.dispatch, "grid_charge_by_device", battery.device_id) < 0.001
        and _sum(normal.dispatch, "discharge_by_device", battery.device_id) < 0.005
    }
    candidates = idle | latched
    if not candidates or not extra_slots or count == 0 or count != len(slots):
        return LongTermResult(normal)

    extended = plan_split_economic_dispatch(
        list(slots) + list(extra_slots), batteries,
        max_input_w=max_input_w, max_output_w=max_output_w, export_price=export_price,
        holding_loss_per_hour=LONG_TERM_STANDBY_LOSS_PER_DAY / 24,
    )
    if len(extended.dispatch) < count:
        return LongTermResult(normal)

    active: dict[str, dict] = {}
    for battery in batteries:
        key = battery.device_id
        if key not in candidates:
            continue
        charge = [float(item.grid_charge_by_device.get(key, 0.0)) for item in extended.dispatch]
        discharge = [float(item.discharge_by_device.get(key, 0.0)) for item in extended.dispatch]
        published_charge = sum(charge[:count])
        bought = sum(kwh * item.slot.buy_price for kwh, item in zip(charge, extended.dispatch))
        used = sum(kwh * item.slot.price for kwh, item in zip(discharge, extended.dispatch))
        delivered = sum(discharge)
        gain = used - bought
        if key not in latched:
            # Neu binden nur, wenn jetzt (im veröffentlichten Bereich) geladen
            # wird und es sich nach allen Verlusten deutlich lohnt.
            if published_charge < 0.05 or delivered <= 0 or gain < LONG_TERM_MIN_GAIN_PER_KWH * delivered:
                continue
        elif battery.stored_kwh <= LONG_TERM_EMPTY_KWH and published_charge < 0.001:
            continue
        later = [
            item for kwh, item in zip(discharge[count:], extended.dispatch[count:]) if kwh >= 0.005
        ]
        active[key] = {
            "charge_now_kwh": round(published_charge, 3),
            "planned_discharge_kwh": round(delivered, 3),
            "expected_gain": round(gain, 3),
            "discharge_from": later[0].slot.start.isoformat() if later else None,
            "discharge_until": later[-1].slot.end.isoformat() if later else None,
        }

    if not active:
        return LongTermResult(normal)

    merged = []
    for index, (base, ext) in enumerate(zip(normal.dispatch, extended.dispatch[:count], strict=True)):
        slot = base.slot
        charges = dict(base.grid_charge_by_device)
        discharges = dict(base.discharge_by_device)
        for key in active:
            charges[key] = float(ext.grid_charge_by_device.get(key, 0.0))
            discharges[key] = float(ext.discharge_by_device.get(key, 0.0))
        # Gemeinsame Grenzen der Gruppe einhalten: zuerst die normale Planung
        # der übrigen Mitglieder, der Langzeitspeicher passt sich an.
        input_limit = max(0.0, max_input_w) * slot.hours / 1000
        others_in = sum(value for key, value in charges.items() if key not in active)
        extra_in = sum(charges[key] for key in active)
        if extra_in > 0 and others_in + extra_in > input_limit:
            share = max(0.0, input_limit - others_in) / extra_in
            for key in active:
                charges[key] *= share
        demand = min(max(0.0, max_output_w) * slot.hours / 1000, max(0.0, slot.net_load_kwh))
        long_out = sum(discharges[key] for key in active)
        others_out = sum(value for key, value in discharges.items() if key not in active)
        if long_out > 0 and others_out + long_out > demand:
            # Die Langzeit-Entladung ersetzt einen Teil der übrigen Abgabe.
            rest = max(0.0, demand - long_out)
            share = rest / others_out if others_out > 0 else 0.0
            for key in list(discharges):
                if key not in active:
                    discharges[key] *= share
        merged.append(EconomicDispatch(
            slot, sum(charges.values()), sum(discharges.values()), charges, discharges,
        ))

    current = merged[0] if merged else None
    state = "holding"
    if current is not None:
        if any(current.grid_charge_by_device.get(key, 0.0) >= 0.001 for key in active):
            state = "charging"
        elif any(current.discharge_by_device.get(key, 0.0) >= 0.001 for key in active):
            state = "discharging"
        elif any(
            item.grid_charge_by_device.get(key, 0.0) >= 0.001 for item in merged[1:] for key in active
        ):
            state = "planned"
    schedule = EconomicSchedule(tuple(merged), normal.stored_for_later_kwh, normal.available_now_kwh)
    return LongTermResult(schedule, active, state)


def find_forecast_entity(states: Iterable) -> str | None:
    """Pick the price forecast sensor that reaches furthest into the future."""

    best = None
    best_end = None
    for state in states:
        entity_id = getattr(state, "entity_id", "")
        if not str(entity_id).startswith("sensor."):
            continue
        attributes = getattr(state, "attributes", None)
        if not isinstance(attributes, Mapping):
            continue
        if not any(isinstance(attributes.get(key), (list, tuple)) for key in ("prices", "raw_forecast")):
            continue
        points = parse_price_forecast(attributes)
        if not any(point.forecast for point in points):
            continue
        end = points[-1].end
        if best_end is None or end > best_end:
            best, best_end = entity_id, end
    return best
