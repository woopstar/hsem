"""Tests for the coordinator's grid charge power tracking and sensor (issue #1513).

``coordinator_charge_rate`` hands each cycle's battery reading to the charge
rate learner and persists it.  The sensor tests read what that real producer
learned.  The temperature reading and the hook in the meter tracking are
covered here too.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from homeassistant.const import EntityCategory, UnitOfPower, UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError

from custom_components.hsem.coordinator_charge_rate import (
    HISTORY_FILE,
    async_track_charge_rate,
    charge_rate_observation,
)
from custom_components.hsem.coordinator_data import CoordinatorData
from custom_components.hsem.coordinator_meter_tracking import (
    async_accumulate_meter_trackers,
)
from custom_components.hsem.coordinator_state import CoordinatorSharedState
from custom_components.hsem.custom_sensors.battery_charge_rate_sensor import (
    HSEMBatteryChargeRateSensor,
)
from custom_components.hsem.custom_sensors.discharge_power_inputs import (
    read_max_charge_power_limit,
)
from custom_components.hsem.devices import HSEMDevice
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.charge_rate_learner import (
    MIN_SAMPLES,
    ChargeRateLearner,
    band_index,
)
from custom_components.hsem.utils.recommendations import Recommendations

_T0 = datetime(2026, 12, 11, 4, 15, tzinfo=UTC)
_SLOT = timedelta(minutes=15)
_TEMP_ENTITY = "sensor.battery_1_temperature"
_POWER_ENTITY = "sensor.batteries_charge_discharge_power"
_ENTRY_ID = "test_entry"


def _cfg(*, enabled: bool = True) -> SensorConfig:
    cfg = SensorConfig(update_interval=1)
    cfg.huawei_solar_batteries_temperature = _TEMP_ENTITY
    cfg.huawei_solar_batteries_charge_discharge_power = _POWER_ENTITY
    cfg.batteries_cold_charge_limit_enabled = enabled
    cfg.batteries_topup_min_power_pct = 0.0
    return cfg


def _live(
    power_w: float | None = 1200.0, temperature_c: float | None = 16.4
) -> LiveState:
    live = LiveState()
    live.huawei_batteries_charge_discharge_power_w = power_w
    live.battery_temperature_c = temperature_c
    live.huawei_batteries_soc_pct = 5.0
    live.huawei_batteries_max_charge_power_w = 5000.0
    return live


def _rec(
    start: datetime, label: str = Recommendations.BatteriesChargeGrid.value
) -> HourlyRecommendation:
    """Return the fields of a live slot the tracking reads."""
    return cast(
        HourlyRecommendation,
        SimpleNamespace(start=start, end=start + _SLOT, recommendation=label),
    )


def _coordinator(tmp_path: Path, cfg: SensorConfig | None = None) -> Any:
    return SimpleNamespace(
        hass=SimpleNamespace(config=SimpleNamespace(config_dir=str(tmp_path))),
        _charge_rate_learner=ChargeRateLearner(),
        _hourly_recommendation=None,
        _last_planner_input=None,
        last_update_success=True,
        data=CoordinatorData(cfg=cfg or _cfg(), live=_live()),
    )


async def _charge_slots(
    coordinator: Any, cfg: SensorConfig, *, slots: int, power_w: float = 1200.0
) -> None:
    """Run one-minute cycles through *slots* grid charge slots and one more."""
    for slot in range(slots + 1):
        start = _T0 + slot * _SLOT
        label = (
            Recommendations.BatteriesChargeGrid.value
            if slot < slots
            else Recommendations.BatteriesWaitMode.value
        )
        coordinator._hourly_recommendation = _rec(start, label)
        for minute in range(15):
            await async_track_charge_rate(
                cast(CoordinatorSharedState, coordinator),
                start + timedelta(minutes=minute),
                _live(power_w),
                cfg,
            )


def _sensor(coordinator: Any) -> HSEMBatteryChargeRateSensor:
    entry = MagicMock()
    entry.entry_id = _ENTRY_ID
    entry.options = {}
    entry.data = {}
    return HSEMBatteryChargeRateSensor(entry, coordinator)


class TestObservation:
    """A slot counts as grid charging only while HSEM controls the battery."""

    def test_grid_charge_slot(self) -> None:
        obs = charge_rate_observation(_rec(_T0), _live(), _cfg())
        assert obs.grid_charging
        assert obs.slot_start == _T0
        assert obs.slot_end == _T0 + _SLOT
        assert obs.power_w == pytest.approx(1200.0)
        assert obs.temperature_c == pytest.approx(16.4)
        assert obs.planned_w == pytest.approx(5000.0)
        assert obs.commanded_w == pytest.approx(5000.0)
        assert obs.soc_cutoff_pct == pytest.approx(100.0)

    def test_other_label(self) -> None:
        rec = _rec(_T0, Recommendations.BatteriesWaitMode.value)
        assert not charge_rate_observation(rec, _live(), _cfg()).grid_charging

    def test_forced_mode(self) -> None:
        live = _live()
        live.force_working_mode_state = "batteries_charge_grid"
        assert not charge_rate_observation(_rec(_T0), live, _cfg()).grid_charging

    def test_read_only(self) -> None:
        cfg = _cfg()
        cfg.read_only = True
        assert not charge_rate_observation(_rec(_T0), _live(), cfg).grid_charging


class TestTracking:
    """Each cycle feeds the learner and saves what it learned."""

    @pytest.mark.asyncio
    async def test_cycles_learn_and_persist(self, tmp_path: Path) -> None:
        coordinator = _coordinator(tmp_path)
        await _charge_slots(coordinator, _cfg(), slots=MIN_SAMPLES)

        learner = coordinator._charge_rate_learner
        assert learner.learned_power_w(16.4, _T0) == pytest.approx(1200.0)
        assert not learner.dirty
        assert (tmp_path / ".storage" / HISTORY_FILE).exists()

    @pytest.mark.asyncio
    async def test_a_restart_restores_the_samples(self, tmp_path: Path) -> None:
        await _charge_slots(_coordinator(tmp_path), _cfg(), slots=MIN_SAMPLES)
        restarted = _coordinator(tmp_path)
        restarted._hourly_recommendation = _rec(_T0 + timedelta(days=1))

        await async_track_charge_rate(
            restarted, _T0 + timedelta(days=1), _live(), _cfg()
        )

        assert restarted._charge_rate_learner.learned_power_w(
            16.4, _T0
        ) == pytest.approx(1200.0)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "field",
        [
            "_charge_rate_learner",
            "_hourly_recommendation",
            "temperature_entity",
            "power_entity",
        ],
    )
    async def test_nothing_to_do(self, tmp_path: Path, field: str) -> None:
        coordinator = _coordinator(tmp_path)
        coordinator._hourly_recommendation = _rec(_T0)
        cfg = _cfg()
        if field == "temperature_entity":
            cfg.huawei_solar_batteries_temperature = None
        elif field == "power_entity":
            cfg.huawei_solar_batteries_charge_discharge_power = None
        else:
            setattr(coordinator, field, None)

        await async_track_charge_rate(coordinator, _T0, _live(), cfg)

        learner = getattr(coordinator, "_charge_rate_learner", None)
        assert learner is None or learner.history_file == ""

    @pytest.mark.asyncio
    async def test_a_failure_is_logged_and_does_not_raise(self, tmp_path: Path) -> None:
        coordinator = _coordinator(tmp_path)
        coordinator._hourly_recommendation = _rec(_T0)
        coordinator._charge_rate_learner.update = MagicMock(
            side_effect=RuntimeError("x")
        )
        with patch("custom_components.hsem.coordinator_charge_rate.async_log") as log:
            await async_track_charge_rate(coordinator, _T0, _live(), _cfg())
        assert log.call_args.args[0] == "error"

    @pytest.mark.asyncio
    async def test_meter_tracking_feeds_the_learner(self, tmp_path: Path) -> None:
        coordinator = SimpleNamespace(hass=SimpleNamespace())
        with (
            patch(
                "custom_components.hsem.coordinator_meter_tracking.async_track_energy",
                new_callable=AsyncMock,
            ),
            patch(
                "custom_components.hsem.coordinator_meter_tracking.async_track_charge_rate",
                new_callable=AsyncMock,
            ) as tracked,
            patch(
                "custom_components.hsem.coordinator_meter_tracking.persist_all_trackers",
                new_callable=AsyncMock,
            ),
        ):
            await async_accumulate_meter_trackers(
                cast(CoordinatorSharedState, coordinator), _T0, _live(), _cfg(), None
            )
        tracked.assert_awaited_once()


class TestTemperatureReading:
    """The battery temperature is optional and read in °C."""

    def _read(
        self, cfg: SensorConfig, value: object, unit: str | None = None
    ) -> LiveState:
        state = LiveState()
        with (
            patch(
                "custom_components.hsem.custom_sensors.discharge_power_inputs.entity_attribute_float",
                return_value=None,
            ),
            patch(
                "custom_components.hsem.custom_sensors.discharge_power_inputs.ha_get_entity_state_and_convert",
                side_effect=value if isinstance(value, Exception) else None,
                return_value=None if isinstance(value, Exception) else value,
            ),
            patch(
                "custom_components.hsem.utils.ha_helpers.entity_unit",
                return_value=unit,
            ),
        ):
            read_max_charge_power_limit(MagicMock(), cfg, state)
        return state

    def test_celsius(self) -> None:
        state = self._read(_cfg(), 16.4, UnitOfTemperature.CELSIUS)
        assert state.battery_temperature_c == pytest.approx(16.4)
        assert state.missing_entities_list == []

    def test_fahrenheit_is_converted(self) -> None:
        state = self._read(_cfg(), 50.0, UnitOfTemperature.FAHRENHEIT)
        assert state.battery_temperature_c == pytest.approx(10.0)

    def test_unconfigured(self) -> None:
        cfg = _cfg()
        cfg.huawei_solar_batteries_temperature = None
        assert self._read(cfg, 16.4).battery_temperature_c is None

    @pytest.mark.parametrize(
        "error",
        [HomeAssistantError("x"), ValueError("x"), TypeError("x"), AttributeError("x")],
    )
    def test_unreadable(self, error: Exception) -> None:
        state = self._read(_cfg(), error)
        assert state.battery_temperature_c is None
        assert state.missing_entities_list == []


class TestSensor:
    """The sensor shows the plan's grid charge power and the learned bands."""

    def test_entity_contract(self, tmp_path: Path) -> None:
        sensor = _sensor(_coordinator(tmp_path))
        assert sensor.unique_id == f"hsem_{_ENTRY_ID}_battery_charge_rate_sensor"
        assert sensor.entity_id == "sensor.hsem_battery_charge_rate_sensor"
        assert sensor.translation_key == "battery_charge_rate"
        assert sensor.entity_category == EntityCategory.DIAGNOSTIC
        assert sensor.native_unit_of_measurement == UnitOfPower.WATT
        assert sensor._hsem_device == HSEMDevice.BATTERY_ENERGY
        assert sensor.should_poll is False

    def test_no_plan_yet(self, tmp_path: Path) -> None:
        assert _sensor(_coordinator(tmp_path)).native_value is None

    @pytest.mark.parametrize(
        ("limit_w", "expected"),
        [(1200.0, 1200), (None, 5000), (0.0, 5000), (6000.0, 5000)],
    )
    def test_state_is_the_plan_s_grid_charge_power(
        self, tmp_path: Path, limit_w: float | None, expected: int
    ) -> None:
        coordinator = _coordinator(tmp_path)
        coordinator._last_planner_input = PlannerInput(
            battery_max_charge_power_w=5000.0,
            battery_max_grid_charge_power_w=limit_w,
        )
        assert _sensor(coordinator).native_value == expected

    @pytest.mark.asyncio
    async def test_attributes(self, tmp_path: Path) -> None:
        coordinator = _coordinator(tmp_path)
        await _charge_slots(coordinator, _cfg(), slots=MIN_SAMPLES)
        with patch(
            "custom_components.hsem.custom_sensors.battery_charge_rate_sensor.hsem_now",
            return_value=_T0 + timedelta(hours=1),
        ):
            attrs = _sensor(coordinator).extra_state_attributes
        assert attrs is not None
        assert attrs["enabled"] is True
        assert attrs["temperature_entity"] == _TEMP_ENTITY
        assert attrs["grid_charge_limit_w"] == 1200
        assert attrs["grid_charge_limit_source"] == "temperature"
        assert attrs["grid_charge_limit_reason"] == "applied"
        assert attrs["temperature_band"] == "15–20 °C"
        assert attrs["min_samples_per_band"] == MIN_SAMPLES
        assert attrs["max_sample_age_days"] == 60
        assert attrs["bands"][band_index(16.4)]["samples"] == MIN_SAMPLES

    def test_no_attributes_without_data(self, tmp_path: Path) -> None:
        coordinator = _coordinator(tmp_path)
        coordinator.data = None
        assert _sensor(coordinator).extra_state_attributes is None

    def test_no_attributes_without_learner(self, tmp_path: Path) -> None:
        coordinator = _coordinator(tmp_path)
        coordinator._charge_rate_learner = None
        assert _sensor(coordinator).extra_state_attributes is None
