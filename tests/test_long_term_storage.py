"""Langzeitspeicher: sonst ungenutzten Akku laut Preisprognose vorladen."""

from datetime import datetime, timedelta, timezone
import time

from support import bootstrap

bootstrap()

from custom_components.battery_smartflow_ai.core.economic_schedule import (
    EconomicBattery,
    EconomicSlot,
    plan_split_economic_dispatch,
)
from custom_components.battery_smartflow_ai.long_term_storage import (
    Calibration,
    ForecastPoint,
    LONG_TERM_STATES,
    calibrate,
    find_forecast_entity,
    forecast_slots,
    parse_price_forecast,
    plan_long_term_storage,
)

START = datetime(2026, 12, 19, 12, tzinfo=timezone.utc)


def hyper(stored=0.0):
    return EconomicBattery("Hyper", 1.82, stored, 1200, 1200, 0.79, 27, True)


def sf800(stored=1.0):
    return EconomicBattery("800", 1.0, stored, 1000, 800, 0.87, 20, True)


def published(prices, load=0.3):
    return [
        EconomicSlot(START + timedelta(hours=i), START + timedelta(hours=i + 1), price, load)
        for i, price in enumerate(prices)
    ]


def later(prices, load=0.3, *, after=None, buy_extra=0.0):
    after = after or START + timedelta(hours=24)
    return [
        EconomicSlot(
            after + timedelta(hours=i), after + timedelta(hours=i + 1), price, load,
            purchase_price=price + buy_extra,
        )
        for i, price in enumerate(prices)
    ]


def run(slots, extra, batteries, latched=()):
    normal = plan_split_economic_dispatch(
        slots, batteries, max_input_w=2200, max_output_w=2000, export_price=0.0,
    )
    return normal, plan_long_term_storage(
        slots, extra, batteries, normal, latched=latched,
        max_input_w=2200, max_output_w=2000, export_price=0.0,
    )


def test_parse_spot_forecast_with_quantiles_and_open_end():
    points = parse_price_forecast({"prices": [
        {"time": "2026-12-19T00:00:00+01:00", "price": 0.10, "source": "market"},
        {"time": "2026-12-19T00:15:00+01:00", "price": 0.11, "source": "market"},
        {"time": "2026-12-19T01:00:00+01:00", "price": 0.12, "source": "forecast", "p10": 0.05, "p90": 0.2},
    ]})
    assert [p.end - p.start for p in points] == [timedelta(minutes=15), timedelta(minutes=45), timedelta(minutes=45)]
    assert points[0].forecast is False and points[-1].forecast is True
    assert points[-1].low == 0.05 and points[-1].high == 0.2


def test_parse_raw_lists_and_skip_duplicates():
    points = parse_price_forecast({
        "raw_today": [{"start": "2026-12-19T23:00:00Z", "end": "2026-12-19T23:15:00Z", "value": 0.4}],
        "raw_forecast": [
            {"start": "2026-12-19T23:00:00Z", "end": "2026-12-19T23:15:00Z", "value": 0.9},
            {"start": "2026-12-19T23:15:00Z", "end": "2026-12-19T23:30:00Z", "value": 0.5},
        ],
    })
    assert [p.price for p in points] == [0.4, 0.5]
    assert parse_price_forecast(None) == ()
    assert parse_price_forecast({"prices": [{"time": "kaputt", "price": 1}]}) == ()


def test_calibration_maps_wholesale_to_tariff():
    points = tuple(
        ForecastPoint(START + timedelta(hours=i), START + timedelta(hours=i + 1), 0.05 + 0.01 * i)
        for i in range(12)
    )
    tariffs = [(p.start, 0.2 + 1.19 * p.price) for p in points]
    calibration = calibrate(tariffs, points)
    assert abs(calibration.factor - 1.19) < 1e-6 and abs(calibration.offset - 0.2) < 1e-6
    assert calibrate(tariffs[:3], points) is None
    flat = tuple(ForecastPoint(p.start, p.end, 0.1) for p in points)
    assert calibrate([(p.start, 0.33) for p in flat], flat) == Calibration(0.23, 1.0, 12)


def test_forecast_slots_are_cautious_and_contiguous():
    points = (
        ForecastPoint(START, START + timedelta(hours=1), 0.2, low=0.1, high=0.4),
        ForecastPoint(START + timedelta(hours=1), START + timedelta(hours=2), 0.2),
        ForecastPoint(START + timedelta(hours=3), START + timedelta(hours=4), 0.2),
    )
    slots = forecast_slots(
        START + timedelta(minutes=30), points, Calibration(0.0, 1.0, 10),
        until=START + timedelta(days=4), load_kwh=lambda a, b: 0.3,
    )
    assert len(slots) == 2  # Lücke beendet die Reihe
    assert slots[0].start == START + timedelta(minutes=30)
    assert abs(slots[0].price - 0.15) < 1e-9 and abs(slots[0].purchase_price - 0.3) < 1e-9
    assert slots[1].price == slots[1].purchase_price == 0.2


def test_idle_hyper_precharges_for_expensive_monday():
    slots = published([0.33] * 24)
    extra = later([0.36] * 24 + [0.60] * 12)
    normal, result = run(slots, extra, [hyper(), sf800()])
    assert sum(d.grid_charge_by_device["Hyper"] for d in normal.dispatch) == 0
    assert "Hyper" in result.active
    assert result.state in {"charging", "planned"}
    info = result.active["Hyper"]
    assert info["expected_gain"] > 0
    assert info["discharge_from"] >= (START + timedelta(hours=48)).isoformat()
    # Im veröffentlichten Bereich wird nur geladen, nicht entladen.
    assert sum(d.discharge_by_device["Hyper"] for d in result.schedule.dispatch) == 0
    assert sum(d.grid_charge_by_device["Hyper"] for d in result.schedule.dispatch) > 1.5
    # Die übrige Planung bleibt unverändert.
    for base, merged in zip(normal.dispatch, result.schedule.dispatch):
        assert merged.discharge_by_device["800"] == base.discharge_by_device["800"]


def test_precharge_starts_in_cheapest_published_slot():
    slots = published([0.30] + [0.36] * 23)
    extra = later([0.36] * 24 + [0.60] * 12)
    _, result = run(slots, extra, [hyper(), sf800()])
    assert result.state == "charging"
    assert result.schedule.dispatch[0].grid_charge_by_device["Hyper"] > 0


def test_small_difference_does_not_pay_after_losses():
    slots = published([0.33] * 24)
    extra = later([0.36] * 24 + [0.41] * 12)
    _, result = run(slots, extra, [hyper(), sf800()])
    assert result.active == {}
    assert result.state == "inactive"


def test_cautious_purchase_price_waits_for_cheaper_forecast_night():
    slots = published([0.36] * 24)
    extra = later([0.30] * 6 + [0.60] * 6)
    _, result = run(slots, extra, [hyper(), sf800()])
    # Laut Prognose ist der Einkauf später billiger: jetzt nicht vorladen.
    assert result.active == {}


def test_member_used_by_normal_plan_is_left_alone():
    slots = published([0.30] * 6 + [0.50] * 18)
    extra = later([0.70] * 12)
    normal, result = run(slots, extra, [hyper(), sf800()])
    assert sum(d.grid_charge_by_device["Hyper"] for d in normal.dispatch) > 0
    assert result.active == {}
    assert result.schedule is normal


def test_latched_member_holds_charge_instead_of_today():
    slots = published([0.40] * 24)
    extra = later([0.40] * 24 + [0.65] * 12)
    normal, result = run(slots, extra, [hyper(stored=1.8), sf800(stored=0.0)], latched={"Hyper"})
    assert sum(d.discharge_by_device["Hyper"] for d in normal.dispatch) > 1.0
    assert result.state == "holding"
    assert sum(d.discharge_by_device["Hyper"] for d in result.schedule.dispatch) < 0.01


def test_latched_member_releases_when_the_expensive_day_is_published():
    slots = published([0.40] * 12 + [0.65] * 12)
    extra = later([0.40] * 12)
    _, result = run(slots, extra, [hyper(stored=1.8), sf800(stored=0.0)], latched={"Hyper"})
    assert result.state in {"holding", "planned", "discharging"}
    out = [d.discharge_by_device["Hyper"] for d in result.schedule.dispatch]
    assert sum(out[12:]) > 1.0 and sum(out[:12]) < 0.01


def test_latch_ends_when_empty():
    slots = published([0.40] * 24)
    extra = later([0.40] * 24)
    _, result = run(slots, extra, [hyper(stored=0.0), sf800()], latched={"Hyper"})
    assert result.active == {}


def test_long_term_discharge_never_exceeds_household_demand():
    slots = published([0.40] * 12 + [0.65] * 12)
    extra = later([0.40] * 12)
    _, result = run(slots, extra, [hyper(stored=1.8), sf800(stored=1.0)], latched={"Hyper"})
    for entry in result.schedule.dispatch:
        assert entry.discharge_kwh <= entry.slot.net_load_kwh + 1e-6


def test_planning_four_days_stays_fast():
    slots = [
        EconomicSlot(START + timedelta(minutes=15 * i), START + timedelta(minutes=15 * (i + 1)),
                     0.33 + 0.01 * (i % 7), 0.08)
        for i in range(96)
    ]
    extra = later([0.36 + 0.02 * (i % 11) for i in range(72)], after=slots[-1].end)
    started = time.perf_counter()
    run(slots, extra, [hyper(), sf800()])
    assert time.perf_counter() - started < 5.0


def test_holding_loss_costs_value():
    slots = published([0.30] * 2 + [0.40] * 46)
    batteries = [hyper()]
    plain = plan_split_economic_dispatch(slots, batteries, max_input_w=2200, max_output_w=2000, export_price=0)
    lossy = plan_split_economic_dispatch(
        slots, batteries, max_input_w=2200, max_output_w=2000, export_price=0, holding_loss_per_hour=0.5,
    )
    assert sum(d.grid_charge_kwh for d in lossy.dispatch) < sum(d.grid_charge_kwh for d in plain.dispatch)


def test_find_forecast_entity_prefers_longest_series():
    class State:
        def __init__(self, entity_id, attributes):
            self.entity_id, self.attributes = entity_id, attributes

    short = {"raw_forecast": [{"start": "2026-12-20T00:00:00Z", "end": "2026-12-20T01:00:00Z", "value": 0.1}]}
    long = {"prices": [{"time": "2026-12-25T00:00:00Z", "price": 0.1, "source": "forecast"}]}
    states = [State("sensor.a", short), State("sensor.b", long), State("sensor.c", {"prices": []}),
              State("binary_sensor.d", long)]
    assert find_forecast_entity(states) == "sensor.b"
    assert find_forecast_entity([]) is None


def test_sensor_states_are_stable_keys():
    assert LONG_TERM_STATES[0] == "off" and "holding" in LONG_TERM_STATES


def _coordinator_with(options, states):
    import asyncio
    from types import SimpleNamespace

    from tests.test_group_peak_reserve import _coordinator

    coordinator = _coordinator()
    coordinator.entry = SimpleNamespace(options=options)

    async def executor(job, *args):
        return job(*args)

    by_id = {state.entity_id: state for state in states}
    coordinator.hass = SimpleNamespace(
        async_add_executor_job=executor,
        states=SimpleNamespace(
            get=by_id.get, async_all=lambda domain=None: list(by_id.values()),
        ),
    )
    return coordinator, asyncio


def _spot_sensor(published_prices, monday_price):
    from types import SimpleNamespace

    prices = []
    for i, tariff in enumerate(published_prices):
        prices.append({"time": (START + timedelta(hours=i)).isoformat(),
                       "price": round((tariff - 0.2) / 1.19, 5), "source": "market"})
    for i in range(72):
        moment = START + timedelta(hours=24 + i)
        value = monday_price if 48 <= 24 + i < 60 else 0.36
        prices.append({"time": moment.isoformat(), "price": round((value - 0.2) / 1.19, 5),
                       "source": "forecast"})
    return SimpleNamespace(entity_id="sensor.spot_forecast", attributes={"prices": prices})


def _plan(coordinator, asyncio, season="winter"):
    from types import SimpleNamespace

    slots = published([0.30] + [0.36] * 23)
    batteries = [hyper(), sf800()]
    normal = plan_split_economic_dispatch(slots, batteries, max_input_w=2200, max_output_w=2000, export_price=0)
    ctx = SimpleNamespace(season=season, now=START)
    snapshots = {"Hyper": {"name": "Hyper 2000"}, "800": {"name": "SolarFlow 800 Plus"}}
    return asyncio.run(coordinator._long_term_storage_plan(
        ctx, slots, batteries, normal, snapshots, max_input_w=2200, max_output_w=2000,
        export_price=0.0, load_model=None, forecast_base_load_w=300.0, planned=(),
    )), normal


def test_coordinator_switch_off_keeps_normal_plan():
    coordinator, asyncio = _coordinator_with({}, [_spot_sensor([0.30] + [0.36] * 23, 0.6)])
    (schedule, info), normal = _plan(coordinator, asyncio)
    assert schedule is normal and info == {"state": "off"}


def test_coordinator_precharges_and_latches_with_forecast():
    coordinator, asyncio = _coordinator_with(
        {"long_term_storage_enabled": True}, [_spot_sensor([0.30] + [0.36] * 23, 0.6)],
    )
    (schedule, info), _ = _plan(coordinator, asyncio)
    assert info["state"] == "charging"
    assert info["forecast_entity"] == "sensor.spot_forecast"
    assert abs(info["calibration"]["factor"] - 1.19) < 0.01
    assert "Hyper 2000" in info["members"]
    assert coordinator._persist["long_term_storage_members"] == {"Hyper": START.isoformat()}
    assert schedule.dispatch[0].grid_charge_by_device["Hyper"] > 0


def test_coordinator_without_forecast_or_outside_winter_releases_latch():
    coordinator, asyncio = _coordinator_with({"long_term_storage_enabled": True}, [])
    coordinator._persist["long_term_storage_members"] = {"Hyper": "x"}
    (schedule, info), normal = _plan(coordinator, asyncio)
    assert info["state"] == "no_forecast" and schedule is normal
    assert "long_term_storage_members" not in coordinator._persist
    coordinator._persist["long_term_storage_members"] = {"Hyper": "x"}
    (_, info), _ = _plan(coordinator, asyncio, season="summer")
    assert info == {"state": "inactive", "detail": "not_winter"}
    assert "long_term_storage_members" not in coordinator._persist
