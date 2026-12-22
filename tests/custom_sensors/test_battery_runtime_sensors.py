"""Tests for the battery runtime sensors (issue #1533).

The figures come from the real producer: a whole coordinator cycle reads a
state snapshot, populates prices and PV with the real populator, builds the
planner input, runs the real planner and publishes ``CoordinatorData``.
Only the entity read and the house-load history are stand-ins.

The battery: 10 kWh rated, 10 % end-of-discharge, 98 % discharge efficiency
(the planner's default).  It is 18:05 and the PV forecast is 3 kW from 10:00
to 14:00 on both days.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

import homeassistant.util.dt as dt_util
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory

from custom_components.hsem.coordinator import HSEMDataUpdateCoordinator
from custom_components.hsem.coordinator_data import CoordinatorData
from custom_components.hsem.custom_sensors.battery_runtime_sensors import (
    ROUND_MINUTES,
    HSEMBatteryLastsUntilSensor,
    HSEMBatteryPlannedMinimumSensor,
)
from custom_components.hsem.custom_sensors.hourly_data_populator.consumption import (
    ConsumptionPopulation,
)
from custom_components.hsem.devices import HSEMDevice
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.state_snapshot import StateSnapshot
from custom_components.hsem.planner.milp_optimizer import is_scipy_available
from custom_components.hsem.sensor import async_setup_entry
from custom_components.hsem.utils.battery_runtime import (
    REASON_BATTERY_STATE_UNKNOWN,
    REASON_LASTS_PAST_HORIZON,
    REASON_NO_PLAN,
)
from tests.coordinator_fixtures import make_real_coordinator
from tests.test_entity_gating_config import _collector, _make_sensor_config_entry
from tests.test_ha_mock_integration import make_fake_config_entry

pytestmark = pytest.mark.skipif(not is_scipy_available(), reason="scipy not available")

_TZ = ZoneInfo("Europe/Copenhagen")
_NOW = datetime(2026, 12, 1, 18, 5, tzinfo=_TZ)
_MIDNIGHT = _NOW.replace(hour=0, minute=0)
_TOMORROW = _MIDNIGHT + timedelta(days=1)
_HORIZON_END = _MIDNIGHT + timedelta(days=2)
_IMPORT = "sensor.import_price"
_EXPORT = "sensor.export_price"
_PV_TODAY = "sensor.solcast_today"
_PV_TOMORROW = "sensor.solcast_tomorrow"
_CYCLE = "custom_components.hsem.coordinator_cycle"
_LOAD = "custom_components.hsem.coordinator_load_forecast"
_SENSORS = "custom_components.hsem.custom_sensors.battery_runtime_sensors"
_ENTRY_ID = "entry_1533"


@pytest.fixture(autouse=True)
def _clock() -> Iterator[None]:
    """Run each test at 18:05 Copenhagen time."""
    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(_TZ)
    try:
        with patch("homeassistant.util.dt.now", return_value=_NOW):
            yield
    finally:
        dt_util.set_default_time_zone(previous)


def _prices(day_start: datetime, *, offset: float = 0.0) -> list[dict[str, Any]]:
    """Return one local day of hourly prices: 3.00 from 18:00 to 22:00, else 1.00."""
    return [
        {
            "start": (day_start + timedelta(hours=hour)).isoformat(),
            "price": (3.0 if 18 <= hour < 22 else 1.0) + offset,
        }
        for hour in range(24)
    ]


def _pv(day_start: datetime) -> dict[str, Any]:
    """Return one local day of Solcast points: 3 kW from 10:00 to 14:00."""
    return {
        "detailedHourly": [
            {
                "period_start": (day_start + timedelta(hours=hour)).isoformat(),
                "pv_estimate": 3.0 if 10 <= hour < 14 else 0.0,
            }
            for hour in range(24)
        ]
    }


def _snapshot(soc_pct: float | None, *, pv_tomorrow: bool) -> StateSnapshot:
    """Return what the cycle reads from Home Assistant."""
    attributes: dict[str, dict[str, Any]] = {
        _IMPORT: {
            "prices_today": _prices(_MIDNIGHT),
            "prices_tomorrow": _prices(_TOMORROW),
        },
        _EXPORT: {
            "prices_today": _prices(_MIDNIGHT, offset=-0.8),
            "prices_tomorrow": _prices(_TOMORROW, offset=-0.8),
        },
        _PV_TODAY: _pv(_MIDNIGHT),
    }
    if pv_tomorrow:
        attributes[_PV_TOMORROW] = _pv(_TOMORROW)
    return StateSnapshot(
        live=LiveState(
            force_working_mode_state="auto",
            huawei_batteries_soc_pct=soc_pct,
            huawei_batteries_rated_capacity_wh=10_000.0,
            huawei_batteries_end_of_discharge_soc_pct=10.0,
            huawei_batteries_charging_cutoff_capacity_pct=100.0,
            house_consumption_power_w=1000.0,
        ),
        sensor_attributes=attributes,
    )


async def _cycle(
    *,
    soc_pct: float | None = 65.0,
    load_kwh: float = 0.25,
    load_ready: bool = True,
    pv_tomorrow: bool = True,
) -> tuple[HSEMDataUpdateCoordinator, MagicMock]:
    """Run one whole coordinator cycle and return the coordinator it filled.

    Args:
        soc_pct: The battery's SoC as the cycle reads it.
        load_kwh: The house load of every quarter-hour slot.
        load_ready: Whether the house-load forecast is ready.
        pv_tomorrow: Whether Solcast has published tomorrow's forecast.
    """
    config_entry = make_fake_config_entry(
        {
            "hsem_read_only": True,
            "hsem_import_electricity_price_sensor": _IMPORT,
            "hsem_export_electricity_price_sensor": _EXPORT,
            "hsem_electricity_price_update_interval": 60,
            "hsem_solcast_pv_forecast_forecast_today": _PV_TODAY,
            "hsem_solcast_pv_forecast_forecast_tomorrow": _PV_TOMORROW,
        }
    )
    config_entry.entry_id = _ENTRY_ID

    async def _run_job(job: Any, *args: Any) -> Any:
        return job(*args)

    hass = MagicMock()
    hass.async_add_executor_job = _run_job
    coordinator = make_real_coordinator(hass=hass, config_entry=config_entry)
    coordinator._set_update_interval = AsyncMock()  # type: ignore[method-assign]
    published: list[CoordinatorData] = []
    coordinator.async_set_updated_data = published.append  # type: ignore[method-assign, assignment]  # test monkey-patch

    def _populate_load(
        slots: list[HourlyRecommendation], *_args: Any, **_kwargs: Any
    ) -> ConsumptionPopulation:
        if not load_ready:
            return ConsumptionPopulation(ok=False, missing_hours=tuple(range(6)))
        for slot in slots:
            slot.avg_house_consumption_kwh = load_kwh
            slot.avg_house_consumption_1d_kwh = load_kwh
            slot.avg_house_consumption_3d_kwh = load_kwh
            slot.avg_house_consumption_7d_kwh = load_kwh
            slot.avg_house_consumption_14d_kwh = load_kwh
        return ConsumptionPopulation(ok=True)

    collected: tuple[StateSnapshot, None, list[Any]] = (
        _snapshot(soc_pct, pv_tomorrow=pv_tomorrow),
        None,
        [],
    )
    with (
        patch(f"{_CYCLE}.async_collect_all_states", AsyncMock(return_value=collected)),
        patch(
            f"{_LOAD}.populate_avg_house_consumption_from_snapshot",
            side_effect=_populate_load,
        ),
    ):
        await coordinator._async_run_update_cycle()
    coordinator.data = published[-1]
    return coordinator, config_entry


def _lasts_until(
    cycle: tuple[HSEMDataUpdateCoordinator, MagicMock],
) -> HSEMBatteryLastsUntilSensor:
    coordinator, config_entry = cycle
    return HSEMBatteryLastsUntilSensor(config_entry, coordinator)


def _planned_minimum(
    cycle: tuple[HSEMDataUpdateCoordinator, MagicMock],
) -> HSEMBatteryPlannedMinimumSensor:
    coordinator, config_entry = cycle
    return HSEMBatteryPlannedMinimumSensor(config_entry, coordinator)


class TestLastsUntilFromARealCycle:
    """``sensor.hsem_battery_lasts_until`` after a whole coordinator cycle."""

    @pytest.mark.asyncio
    async def test_the_battery_is_empty_before_midnight(self) -> None:
        """5.5 kWh above the cut-off is 5.39 kWh AC: 5.39 h of 1 kW, 23:28:24."""
        sensor = _lasts_until(await _cycle())

        assert sensor.native_value == _NOW.replace(hour=23, minute=25)
        assert sensor.unknown_reason is None
        assert sensor.extra_state_attributes == {
            "hours_remaining": pytest.approx(5.39),
            "available_kwh": pytest.approx(5.39),
            "horizon_reached": False,
            "lasts_at_least_until": None,
            "soc_at_horizon_end_pct": None,
            "cutoff_soc_pct": pytest.approx(10.0),
            "reason": None,
            "reason_kind": None,
        }

    @pytest.mark.asyncio
    async def test_the_state_is_rounded_down_to_five_minutes(self) -> None:
        sensor = _lasts_until(await _cycle())

        value = sensor.native_value
        assert value is not None
        assert (value.minute % ROUND_MINUTES, value.second, value.microsecond) == (
            0,
            0,
            0,
        )
        assert (
            timedelta(0)
            <= _NOW + timedelta(hours=5.39) - value
            < timedelta(minutes=ROUND_MINUTES)
        )

    @pytest.mark.asyncio
    async def test_a_battery_that_reaches_the_pv_lasts_past_the_plan(self) -> None:
        """90 % and 0.4 kW: 2.5 kWh are left at 10:00, the PV fills the battery
        by 14:00, and ten more hours take 4 / 0.98 kWh: 59.2 % at the end."""
        sensor = _lasts_until(await _cycle(soc_pct=90.0, load_kwh=0.1))

        assert sensor.native_value is None
        assert sensor.unknown_reason == REASON_LASTS_PAST_HORIZON
        attributes = sensor.extra_state_attributes
        assert attributes["horizon_reached"] is True
        assert attributes["lasts_at_least_until"] == _HORIZON_END.isoformat()
        assert attributes["soc_at_horizon_end_pct"] == pytest.approx(59.2)
        assert attributes["available_kwh"] == pytest.approx(7.84)
        assert attributes["hours_remaining"] is None
        assert attributes["reason"] == REASON_LASTS_PAST_HORIZON
        assert attributes["reason_kind"] == "waiting"

    @pytest.mark.asyncio
    async def test_the_walk_stops_where_the_pv_forecast_ends(self) -> None:
        """Without tomorrow's forecast the answer holds until midnight only."""
        sensor = _lasts_until(
            await _cycle(soc_pct=90.0, load_kwh=0.1, pv_tomorrow=False)
        )

        attributes = sensor.extra_state_attributes
        assert sensor.native_value is None
        assert attributes["lasts_at_least_until"] == _TOMORROW.isoformat()
        # 5 h 55 min of 0.4 kW take 2.367 / 0.98 kWh of the 9 kWh stored.
        assert attributes["soc_at_horizon_end_pct"] == pytest.approx(65.85, abs=0.06)

    @pytest.mark.asyncio
    async def test_no_coverage_object_counts_every_slot(self) -> None:
        cycle = await _cycle()
        cycle[0]._forecast_coverage = None

        assert _lasts_until(cycle).native_value == _NOW.replace(hour=23, minute=25)

    @pytest.mark.asyncio
    async def test_a_hold_without_a_load_forecast_is_no_plan(self) -> None:
        """The held slot carries a recommendation, but nothing was planned."""
        cycle = await _cycle(load_ready=False)
        held = cycle[0].data.hourly_recommendation
        assert held is not None and held.recommendation is not None

        sensor = _lasts_until(cycle)

        assert sensor.native_value is None
        assert sensor.unknown_reason == REASON_NO_PLAN
        assert sensor.extra_state_attributes["reason_kind"] == "waiting"
        assert sensor.extra_state_attributes["horizon_reached"] is False

    @pytest.mark.asyncio
    async def test_an_unreadable_soc_is_named(self) -> None:
        cycle = await _cycle()
        data = cycle[0].data
        assert data.live is not None
        cycle[0].data = replace(
            data, live=replace(data.live, huawei_batteries_soc_pct=None)
        )

        sensor = _lasts_until(cycle)

        assert sensor.native_value is None
        assert sensor.unknown_reason == REASON_BATTERY_STATE_UNKNOWN
        assert sensor.extra_state_attributes["reason_kind"] == "action_needed"


class TestPlannedMinimumFromARealCycle:
    """``sensor.hsem_battery_planned_minimum`` after a whole coordinator cycle."""

    @pytest.mark.asyncio
    async def test_the_state_is_the_lowest_soc_of_the_plan(self) -> None:
        """The plan discharges through the expensive evening, so its lowest
        point is below the SoC now and matches the planner's own slots."""
        cycle = await _cycle()
        output = cycle[0]._last_planner_output
        assert output is not None
        lowest = min(
            (slot for slot in output.slots if slot.end > _NOW),
            key=lambda slot: slot.estimated_battery_soc_pct,
        )

        sensor = _planned_minimum(cycle)

        assert lowest.estimated_battery_soc_pct < 60.0
        assert sensor.native_value == pytest.approx(
            lowest.estimated_battery_soc_pct, abs=0.05
        )
        assert sensor.unknown_reason is None
        attributes = sensor.extra_state_attributes
        assert attributes["at"] == lowest.end.isoformat()
        assert attributes["hours_until"] == pytest.approx(
            (lowest.end - _NOW).total_seconds() / 3600.0, abs=0.01
        )
        assert attributes["cutoff_soc_pct"] == pytest.approx(10.0)
        assert attributes["horizon_end"] == _HORIZON_END.isoformat()
        assert attributes["reason"] is None
        assert attributes["reason_kind"] is None

    @pytest.mark.asyncio
    async def test_the_plan_never_goes_below_the_cutoff(self) -> None:
        sensor = _planned_minimum(await _cycle())

        value = sensor.native_value
        assert value is not None
        assert value >= 10.0 - 0.05

    @pytest.mark.asyncio
    async def test_a_hold_without_a_load_forecast_is_no_plan(self) -> None:
        sensor = _planned_minimum(await _cycle(load_ready=False))

        assert sensor.native_value is None
        assert sensor.unknown_reason == REASON_NO_PLAN
        assert sensor.extra_state_attributes == {
            "at": None,
            "hours_until": None,
            "cutoff_soc_pct": None,
            "horizon_end": None,
            "reason": REASON_NO_PLAN,
            "reason_kind": "waiting",
        }

    @pytest.mark.asyncio
    async def test_an_unreadable_soc_still_reports_the_plan(self) -> None:
        cycle = await _cycle()
        with_soc = _planned_minimum(cycle).native_value
        data = cycle[0].data
        assert data.live is not None
        cycle[0].data = replace(
            data, live=replace(data.live, huawei_batteries_soc_pct=None)
        )

        assert _planned_minimum(cycle).native_value == pytest.approx(with_soc)


class TestBeforeTheFirstCycle:
    """A coordinator that has not published anything yet."""

    @staticmethod
    def _new() -> tuple[HSEMDataUpdateCoordinator, MagicMock]:
        config_entry = make_fake_config_entry()
        config_entry.entry_id = _ENTRY_ID
        coordinator = make_real_coordinator(config_entry=config_entry)
        coordinator.data = None  # type: ignore[assignment]
        return coordinator, config_entry

    def test_lasts_until_is_unknown_with_a_reason(self) -> None:
        sensor = _lasts_until(self._new())

        assert sensor.native_value is None
        assert sensor.unknown_reason == REASON_NO_PLAN
        assert sensor.extra_state_attributes["cutoff_soc_pct"] is None

    def test_planned_minimum_is_unknown_with_a_reason(self) -> None:
        sensor = _planned_minimum(self._new())

        assert sensor.native_value is None
        assert sensor.unknown_reason == REASON_NO_PLAN

    def test_data_without_a_live_state_has_no_soc(self) -> None:
        cycle = self._new()
        cycle[0].data = CoordinatorData()

        assert _lasts_until(cycle).unknown_reason == REASON_NO_PLAN


class TestEntityContract:
    """Identity, device and recorder footprint of the two sensors."""

    def test_lasts_until(self) -> None:
        sensor = _lasts_until(TestBeforeTheFirstCycle._new())

        assert sensor.unique_id == f"hsem_{_ENTRY_ID}_battery_lasts_until"
        assert sensor.entity_id == "sensor.hsem_battery_lasts_until"
        assert sensor.translation_key == "battery_lasts_until"
        assert sensor.device_class == SensorDeviceClass.TIMESTAMP
        assert sensor.entity_category == EntityCategory.DIAGNOSTIC
        assert sensor._hsem_device == HSEMDevice.BATTERY_ENERGY
        assert sensor.should_poll is False

    def test_planned_minimum(self) -> None:
        sensor = _planned_minimum(TestBeforeTheFirstCycle._new())

        assert sensor.unique_id == f"hsem_{_ENTRY_ID}_battery_planned_minimum"
        assert sensor.entity_id == "sensor.hsem_battery_planned_minimum"
        assert sensor.translation_key == "battery_planned_minimum"
        assert sensor.native_unit_of_measurement == PERCENTAGE
        assert sensor.state_class == SensorStateClass.MEASUREMENT
        assert sensor.entity_category == EntityCategory.DIAGNOSTIC
        assert sensor._hsem_device == HSEMDevice.BATTERY_ENERGY
        assert sensor.should_poll is False

    @pytest.mark.asyncio
    async def test_values_that_move_every_cycle_are_not_recorded(self) -> None:
        """They are published, so a dashboard still sees them (issue #1099)."""
        cycle = await _cycle()
        lasts_until = _lasts_until(cycle)
        minimum = _planned_minimum(cycle)

        assert {"hours_remaining", "soc_at_horizon_end_pct"} <= (
            HSEMBatteryLastsUntilSensor._unrecorded_attributes
            & set(lasts_until.extra_state_attributes)
        )
        assert "hours_until" in (
            HSEMBatteryPlannedMinimumSensor._unrecorded_attributes
            & set(minimum.extra_state_attributes)
        )

    @pytest.mark.asyncio
    async def test_the_platform_adds_both_and_has_them_watched(self) -> None:
        """An unknown state is then logged with its reason (issue #1482)."""
        config_entry = _make_sensor_config_entry()
        added, add_entities = _collector()

        await async_setup_entry(MagicMock(), config_entry, add_entities)

        watch = config_entry.runtime_data.coordinator.unknown_sensor_monitor.watch
        watched = watch.call_args.args[0]
        for sensor_cls in (
            HSEMBatteryLastsUntilSensor,
            HSEMBatteryPlannedMinimumSensor,
        ):
            assert sum(isinstance(entity, sensor_cls) for entity in added) == 1
            assert sum(isinstance(entity, sensor_cls) for entity in watched) == 1
