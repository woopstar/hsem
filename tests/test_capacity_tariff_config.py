"""Capacity tariff options, the meter's monthly peak and the prices step (issue #1535)."""

from __future__ import annotations

import math
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.hsem.custom_sensors.config_reader import build_sensor_config
from custom_components.hsem.entity_availability import configured_entity_references
from custom_components.hsem.flows.prices import (
    CAPACITY_TARIFF_PEAK_SENSOR_KEY,
    get_prices_step_schema,
    validate_prices_input,
)
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.capacity_tariff import (
    MonthPeakMemory,
    apply_capacity_tariff_config,
    capacity_tariff_input,
    read_month_peak_kw,
)
from custom_components.hsem.utils.misc import suggested_entity
from custom_components.hsem.utils.schema import vol
from tests.test_coordinator_planner_phase import (
    _coordinator,
    _planner_output,
    _run_phase,
)
from tests.test_flow_step_routing import (
    _OPTIONS_FLOW_MODULE,
    _make_entry,
    _make_options_flow,
    _schema,
    _serialized_fields,
)

_TZ = ZoneInfo("Europe/Brussels")
_NOW = datetime(2026, 12, 20, 12, 0, tzinfo=_TZ)
_PEAK = "sensor.p1_meter_peak_demand_current_month"
_NUMBER_KEYS = (
    "hsem_capacity_tariff_per_kw_year",
    "hsem_capacity_tariff_min_billable_kw",
    "hsem_capacity_tariff_margin_kw",
)


def _entry(options: dict[str, Any] | None = None) -> MagicMock:
    entry = MagicMock()
    entry.options = dict(options or {})
    entry.data = {}
    return entry


def _state(value: str, unit: str | None = "W") -> SimpleNamespace:
    attributes = {} if unit is None else {"unit_of_measurement": unit}
    return SimpleNamespace(state=value, attributes=attributes)


def _coordinator_with(states: dict[str, SimpleNamespace]) -> SimpleNamespace:
    hass = SimpleNamespace(states=SimpleNamespace(get=states.get))
    return SimpleNamespace(hass=hass)


def _serve_states(coordinator: Any, states: dict[str, SimpleNamespace]) -> None:
    """Make the coordinator's state machine answer from *states*."""
    coordinator.hass.states.get = states.get


def _cfg(*, enabled: bool = True, sensor: str | None = _PEAK) -> SensorConfig:
    cfg = SensorConfig()
    cfg.capacity_tariff_enabled = enabled
    cfg.capacity_tariff_monthly_peak_sensor = sensor
    return cfg


class TestMonthPeakMemory:
    def test_a_reading_is_returned_and_kept(self) -> None:
        memory = MonthPeakMemory()

        assert memory.update(_NOW, 3.2) == pytest.approx(3.2)
        assert memory.month == (2026, 12)
        assert memory.update(_NOW, None) == pytest.approx(3.2)

    def test_the_newest_reading_wins_even_when_lower(self) -> None:
        """A meter still showing last month's peak is corrected by its next state."""
        memory = MonthPeakMemory()
        memory.update(_NOW, 5.7)

        assert memory.update(_NOW, 0.4) == pytest.approx(0.4)

    def test_a_new_month_forgets_the_old_peak(self) -> None:
        memory = MonthPeakMemory()
        memory.update(_NOW, 5.7)
        january = datetime(2027, 1, 1, 0, 5, tzinfo=_TZ)

        assert memory.update(january, None) is None
        assert memory.month == (2027, 1)
        assert memory.update(january, 0.6) == pytest.approx(0.6)

    def test_no_reading_yet_is_none(self) -> None:
        assert MonthPeakMemory().update(_NOW, None) is None


class TestOptions:
    def test_defaults_leave_the_tariff_off(self) -> None:
        cfg = SensorConfig()

        apply_capacity_tariff_config(cfg, None)

        assert cfg.capacity_tariff_enabled is False
        assert cfg.capacity_tariff_per_kw_year == pytest.approx(0.0)
        assert cfg.capacity_tariff_min_billable_kw == pytest.approx(2.5)
        assert cfg.capacity_tariff_margin_kw == pytest.approx(0.2)
        assert cfg.capacity_tariff_monthly_peak_sensor is None

    def test_the_sensor_config_is_built_from_the_options(self) -> None:
        cfg = build_sensor_config(
            _entry(
                {
                    "hsem_capacity_tariff_enabled": True,
                    "hsem_capacity_tariff_per_kw_year": "53.26",
                    "hsem_capacity_tariff_min_billable_kw": 3.5,
                    "hsem_capacity_tariff_margin_kw": 0.1,
                    CAPACITY_TARIFF_PEAK_SENSOR_KEY: _PEAK,
                }
            )
        )

        assert cfg.capacity_tariff_enabled is True
        assert cfg.capacity_tariff_per_kw_year == pytest.approx(53.26)
        assert cfg.capacity_tariff_min_billable_kw == pytest.approx(3.5)
        assert cfg.capacity_tariff_margin_kw == pytest.approx(0.1)
        assert cfg.capacity_tariff_monthly_peak_sensor == _PEAK

    @pytest.mark.parametrize("value", [-4.0, "nan", "inf", "abc"])
    def test_an_unusable_number_counts_as_zero(self, value: object) -> None:
        cfg = SensorConfig()

        apply_capacity_tariff_config(cfg, _entry(dict.fromkeys(_NUMBER_KEYS, value)))

        assert cfg.capacity_tariff_per_kw_year == pytest.approx(0.0)
        assert cfg.capacity_tariff_min_billable_kw == pytest.approx(0.0)
        assert cfg.capacity_tariff_margin_kw == pytest.approx(0.0)

    @pytest.mark.parametrize("stored", ["", None, vol.UNDEFINED])
    def test_a_cleared_peak_sensor_is_no_sensor(self, stored: object) -> None:
        cfg = SensorConfig()

        apply_capacity_tariff_config(
            cfg, _entry({CAPACITY_TARIFF_PEAK_SENSOR_KEY: stored})
        )

        assert cfg.capacity_tariff_monthly_peak_sensor is None

    def test_the_planner_input_fields(self) -> None:
        cfg = _cfg()
        cfg.capacity_tariff_per_kw_year = 53.0
        cfg.capacity_tariff_min_billable_kw = 2.5
        cfg.capacity_tariff_margin_kw = 0.2

        assert capacity_tariff_input(cfg, 4.4) == {
            "capacity_tariff_enabled": True,
            "capacity_tariff_per_kw_year": pytest.approx(53.0),
            "capacity_tariff_min_billable_kw": pytest.approx(2.5),
            "capacity_tariff_margin_kw": pytest.approx(0.2),
            "capacity_tariff_month_peak_kw": pytest.approx(4.4),
        }
        assert (
            capacity_tariff_input(SensorConfig(), None)["capacity_tariff_enabled"]
            is False
        )


class TestReadMonthPeak:
    def test_a_meter_reporting_watts_is_read_in_kilowatts(self) -> None:
        coordinator = _coordinator_with({_PEAK: _state("4512")})

        assert read_month_peak_kw(coordinator, _cfg(), _NOW) == pytest.approx(4.512)

    @pytest.mark.parametrize("unit", ["kW", None])
    def test_kilowatts_and_a_missing_unit_are_read_as_they_are(
        self, unit: str | None
    ) -> None:
        coordinator = _coordinator_with({_PEAK: _state("3.25", unit)})

        assert read_month_peak_kw(coordinator, _cfg(), _NOW) == pytest.approx(3.25)

    def test_off_reads_nothing(self) -> None:
        coordinator = _coordinator_with({_PEAK: _state("4512")})

        assert read_month_peak_kw(coordinator, _cfg(enabled=False), _NOW) is None
        assert not hasattr(coordinator, "_capacity_tariff_peak")

    def test_without_a_sensor_there_is_no_peak(self) -> None:
        coordinator = _coordinator_with({})

        assert read_month_peak_kw(coordinator, _cfg(sensor=None), _NOW) is None

    @pytest.mark.parametrize("value", ["unavailable", "unknown", "-12", "nan", "x"])
    def test_an_unusable_state_is_no_reading(self, value: str) -> None:
        coordinator = _coordinator_with({_PEAK: _state(value)})

        assert read_month_peak_kw(coordinator, _cfg(), _NOW) is None

    def test_a_missing_entity_is_no_reading(self) -> None:
        assert read_month_peak_kw(_coordinator_with({}), _cfg(), _NOW) is None

    def test_a_meter_that_drops_out_keeps_the_peak_it_reported(self) -> None:
        states = {_PEAK: _state("4512")}
        coordinator = _coordinator_with(states)

        assert read_month_peak_kw(coordinator, _cfg(), _NOW) == pytest.approx(4.512)
        states[_PEAK] = _state("unavailable")
        assert read_month_peak_kw(coordinator, _cfg(), _NOW) == pytest.approx(4.512)
        del states[_PEAK]
        assert read_month_peak_kw(coordinator, _cfg(), _NOW) == pytest.approx(4.512)
        assert isinstance(coordinator._capacity_tariff_peak, MonthPeakMemory)

    def test_the_kept_peak_does_not_survive_the_month(self) -> None:
        states = {_PEAK: _state("4512")}
        coordinator = _coordinator_with(states)
        read_month_peak_kw(coordinator, _cfg(), _NOW)
        states[_PEAK] = _state("unavailable")

        january = datetime(2027, 1, 1, 0, 5, tzinfo=_TZ)

        assert read_month_peak_kw(coordinator, _cfg(), january) is None

    @pytest.mark.asyncio
    async def test_the_planner_phase_passes_the_meter_peak(
        self, tmp_path: Path
    ) -> None:
        """Off: nothing is read.  On: the sensor's state reaches the builder."""
        coordinator, _ = _coordinator(tmp_path, _planner_output())
        _serve_states(coordinator, {_PEAK: _state("5700")})
        _, build = await _run_phase(coordinator, LiveState())
        assert build.call_args.kwargs["capacity_tariff_month_peak_kw"] is None

        coordinator, _ = _coordinator(
            tmp_path,
            _planner_output(),
            {
                "hsem_capacity_tariff_enabled": True,
                "hsem_capacity_tariff_per_kw_year": 53.0,
                CAPACITY_TARIFF_PEAK_SENSOR_KEY: _PEAK,
            },
        )
        _serve_states(coordinator, {_PEAK: _state("5700")})
        _, build = await _run_phase(coordinator, LiveState())

        assert build.call_args.kwargs["capacity_tariff_month_peak_kw"] == (
            pytest.approx(5.7)
        )


class TestEntityAvailability:
    def test_the_peak_sensor_is_tracked_while_the_tariff_is_on(self) -> None:
        keys = {
            ref.entity_id: ref.config_key
            for ref in configured_entity_references(_cfg())
        }

        assert keys == {_PEAK: CAPACITY_TARIFF_PEAK_SENSOR_KEY}
        assert configured_entity_references(_cfg(enabled=False)) == ()
        assert configured_entity_references(_cfg(sensor=None)) == ()


class TestSuggestedEntity:
    def test_a_saved_entity_is_suggested(self) -> None:
        entry = _entry({CAPACITY_TARIFF_PEAK_SENSOR_KEY: _PEAK})

        assert suggested_entity(entry, CAPACITY_TARIFF_PEAK_SENSOR_KEY) == {
            "suggested_value": _PEAK
        }

    @pytest.mark.parametrize("stored", ["", None])
    def test_nothing_saved_suggests_nothing(self, stored: object) -> None:
        entry = _entry({CAPACITY_TARIFF_PEAK_SENSOR_KEY: stored})

        assert suggested_entity(entry, CAPACITY_TARIFF_PEAK_SENSOR_KEY) is None
        assert suggested_entity(None, CAPACITY_TARIFF_PEAK_SENSOR_KEY) is None


class TestPricesStep:
    @pytest.mark.asyncio
    async def test_the_step_offers_the_capacity_tariff_fields(self) -> None:
        fields = {
            field["name"]: field
            for field in _serialized_fields(await get_prices_step_schema(None))
        }

        assert fields["hsem_capacity_tariff_enabled"]["default"] is False
        assert fields["hsem_capacity_tariff_enabled"]["selector"] == {"boolean": {}}
        tariff = fields["hsem_capacity_tariff_per_kw_year"]
        assert tariff["default"] == pytest.approx(0.0)
        assert tariff["selector"]["number"]["min"] == pytest.approx(0.0)
        assert tariff["selector"]["number"]["mode"] == "box"
        minimum = fields["hsem_capacity_tariff_min_billable_kw"]
        assert minimum["default"] == pytest.approx(2.5)
        assert minimum["selector"]["number"]["unit_of_measurement"] == "kW"
        margin = fields["hsem_capacity_tariff_margin_kw"]
        assert margin["default"] == pytest.approx(0.2)
        assert margin["selector"]["number"]["max"] == pytest.approx(5.0)
        peak = fields[CAPACITY_TARIFF_PEAK_SENSOR_KEY]
        assert peak["optional"] is True
        assert "description" not in peak
        assert "default" not in peak
        assert peak["selector"]["entity"]["domain"] == ["sensor"]
        assert peak["selector"]["entity"]["device_class"] == ["power"]

    @pytest.mark.asyncio
    async def test_the_saved_values_are_offered_again(self) -> None:
        entry = _entry(
            {
                "hsem_capacity_tariff_enabled": True,
                "hsem_capacity_tariff_per_kw_year": 53.26,
                CAPACITY_TARIFF_PEAK_SENSOR_KEY: _PEAK,
            }
        )

        fields = {
            field["name"]: field
            for field in _serialized_fields(await get_prices_step_schema(entry))
        }

        assert fields["hsem_capacity_tariff_enabled"]["default"] is True
        assert fields["hsem_capacity_tariff_per_kw_year"]["default"] == (
            pytest.approx(53.26)
        )
        assert fields[CAPACITY_TARIFF_PEAK_SENSOR_KEY]["description"] == {
            "suggested_value": _PEAK
        }

    @staticmethod
    async def _errors(**capacity: object) -> dict[str, str]:
        user_input: dict[str, object] = {
            "hsem_import_electricity_price_sensor": "sensor.import_price",
            "hsem_export_electricity_price_sensor": "sensor.export_price",
            "hsem_export_electricity_min_price": 0.0,
            "hsem_export_fee_per_kwh": 0.0,
            "hsem_electricity_price_update_interval": "15",
            "hsem_capacity_tariff_enabled": False,
            "hsem_capacity_tariff_per_kw_year": 0.0,
            "hsem_capacity_tariff_min_billable_kw": 2.5,
            "hsem_capacity_tariff_margin_kw": 0.2,
            **capacity,
        }
        with patch(
            "custom_components.hsem.utils.config_validator.async_entity_exists",
            AsyncMock(return_value=True),
        ):
            return await validate_prices_input(MagicMock(), user_input)

    @pytest.mark.asyncio
    async def test_the_defaults_and_a_complete_tariff_are_accepted(self) -> None:
        assert await self._errors() == {}
        assert (
            await self._errors(
                hsem_capacity_tariff_enabled=True,
                hsem_capacity_tariff_per_kw_year=53.26,
                hsem_capacity_tariff_monthly_peak_sensor=_PEAK,
            )
            == {}
        )

    @pytest.mark.asyncio
    async def test_switched_on_it_needs_a_tariff(self) -> None:
        errors = await self._errors(hsem_capacity_tariff_enabled=True)

        assert errors == {
            "hsem_capacity_tariff_per_kw_year": "capacity_tariff_price_required"
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("key", _NUMBER_KEYS)
    @pytest.mark.parametrize("value", [-0.1, 1e9, math.nan, "abc"])
    async def test_a_number_outside_its_range_is_rejected(
        self, key: str, value: object
    ) -> None:
        errors = await self._errors(hsem_capacity_tariff_enabled=True, **{key: value})

        assert errors[key] == "capacity_tariff_out_of_range"

    @pytest.mark.asyncio
    async def test_missing_numbers_are_left_to_their_defaults(self) -> None:
        """A partial input, as a test or an older client sends it, is not an error."""
        with patch(
            "custom_components.hsem.utils.config_validator.async_entity_exists",
            AsyncMock(return_value=True),
        ):
            errors = await validate_prices_input(
                MagicMock(),
                {
                    "hsem_import_electricity_price_sensor": "sensor.import_price",
                    "hsem_export_electricity_price_sensor": "sensor.export_price",
                    "hsem_export_electricity_min_price": 0.0,
                    "hsem_export_fee_per_kwh": 0.0,
                    "hsem_electricity_price_update_interval": "15",
                },
            )

        assert errors == {}

    @pytest.mark.asyncio
    async def test_a_peak_sensor_that_does_not_exist_is_rejected(self) -> None:
        with patch(
            "custom_components.hsem.utils.config_validator.async_entity_exists",
            AsyncMock(side_effect=lambda _hass, entity_id: entity_id != _PEAK),
        ):
            errors = await validate_prices_input(
                MagicMock(),
                {
                    "hsem_import_electricity_price_sensor": "sensor.import_price",
                    "hsem_export_electricity_price_sensor": "sensor.export_price",
                    "hsem_export_electricity_min_price": 0.0,
                    "hsem_export_fee_per_kwh": 0.0,
                    "hsem_electricity_price_update_interval": "15",
                    CAPACITY_TARIFF_PEAK_SENSOR_KEY: _PEAK,
                },
            )

        assert list(errors) == [CAPACITY_TARIFF_PEAK_SENSOR_KEY]


class TestOptionsFlow:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("new_entity", [None, "sensor.new_peak"])
    async def test_the_peak_sensor_can_be_cleared_and_changed(
        self, new_entity: str | None
    ) -> None:
        """A cleared sensor must not come back from the old options."""
        flow = _make_options_flow(
            _make_entry(options={CAPACITY_TARIFF_PEAK_SENSOR_KEY: "sensor.old"})
        )
        # The form leaves a cleared field out of its data.
        user_input = (
            {} if new_entity is None else {CAPACITY_TARIFF_PEAK_SENSOR_KEY: new_entity}
        )

        with (
            patch(
                f"{_OPTIONS_FLOW_MODULE}.validate_prices_input",
                AsyncMock(return_value={}),
            ),
            patch.object(flow, "async_step_months", AsyncMock(return_value={})),
        ):
            await flow.async_step_prices(user_input)

        assert flow._user_input[CAPACITY_TARIFF_PEAK_SENSOR_KEY] == (new_entity or "")

    @pytest.mark.asyncio
    async def test_the_options_form_suggests_the_saved_sensor(self) -> None:
        flow = _make_options_flow(
            _make_entry(options={CAPACITY_TARIFF_PEAK_SENSOR_KEY: "sensor.old"})
        )

        result = await flow.async_step_prices()

        markers = {str(marker): marker for marker in _schema(result).schema}
        assert markers[CAPACITY_TARIFF_PEAK_SENSOR_KEY].description == {
            "suggested_value": "sensor.old"
        }
