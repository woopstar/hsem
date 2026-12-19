"""The external load forecast in the update cycle (issue #1524).

The forecast sensor and the load's power sensor are optional entities the
user picks, so the cycle takes nothing on trust: a sensor that is gone, an
attribute that is not a forecast, statistics in an unknown unit or a failing
recorder all leave the house-load forecast as it was.  What happened is
published in ``data_quality`` and logged when it changes.
"""

from __future__ import annotations

from collections.abc import Generator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from custom_components.hsem.coordinator import HSEMDataUpdateCoordinator
from custom_components.hsem.coordinator_builder import (
    generate_recommendation_intervals,
)
from custom_components.hsem.coordinator_data import CoordinatorData
from custom_components.hsem.coordinator_external_load import (
    HISTORY_DAYS,
    PROFILE_REFRESH,
    STATUS_ERROR,
    STATUS_INVALID_FORECAST,
    STATUS_NO_FORECAST,
    STATUS_OK,
    STATUS_SENSOR_UNAVAILABLE,
    ExternalLoadForecaster,
    ExternalLoadReport,
    _hour_blocks,
)
from custom_components.hsem.custom_sensors.config_reader import build_sensor_config
from custom_components.hsem.custom_sensors.hourly_data_populator.consumption import (
    ConsumptionPopulation,
)
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.sensor_config import SensorConfig
from tests.coordinator_fixtures import make_real_coordinator
from tests.test_ha_mock_integration import (
    _BASE_ENTITY_STATES,
    _patch_all_ha_helpers,
    make_fake_config_entry,
    make_fake_hass,
)

_MODULE = "custom_components.hsem.coordinator_external_load"
_CYCLE_MODULE = "custom_components.hsem.coordinator_load_forecast"
_FORECAST = "sensor.heat_pump_forecast"
_POWER = "sensor.heat_pump_power"
_TALLINN = ZoneInfo("Europe/Tallinn")
_KOLKATA = ZoneInfo("Asia/Kolkata")
#: 08:00 in Tallinn on the day of the issue's example.
_NOW = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)


class _Statistics:
    """Hourly mean statistics of the power sensor, standing in for the recorder."""

    def __init__(self, means: dict[datetime, float] | None = None) -> None:
        self.means = means or {}
        self.error: Exception | None = None
        self.calls: list[tuple[str, datetime, datetime, str | None]] = []

    def reader(self, _hass: Any) -> _Statistics:
        return self

    async def read_hourly_mean(
        self, entity_id: str, start: datetime, end: datetime, unit: str | None = None
    ) -> dict[datetime, float]:
        self.calls.append((entity_id, start, end, unit))
        if self.error is not None:
            raise self.error
        return dict(self.means)


@pytest.fixture
def clock() -> Generator[SimpleNamespace]:
    """Pin Home Assistant's clock and time zone; both can be changed."""
    state = SimpleNamespace(now=_NOW, zone=_TALLINN)
    with (
        patch("homeassistant.util.dt.utcnow", side_effect=lambda: state.now),
        patch(
            "homeassistant.util.dt.now",
            side_effect=lambda: state.now.astimezone(state.zone),
        ),
        patch(
            "homeassistant.util.dt.as_local",
            side_effect=lambda value: value.astimezone(state.zone),
        ),
        patch(
            "homeassistant.util.dt.get_default_time_zone",
            side_effect=lambda: state.zone,
        ),
    ):
        yield state


def _cfg(*, power: bool = False) -> SensorConfig:
    cfg = SensorConfig()
    cfg.recommendation_interval_minutes = 60
    cfg.recommendation_interval_length = 24
    cfg.house_consumption_energy_weight_1d = 25
    cfg.house_consumption_energy_weight_3d = 25
    cfg.house_consumption_energy_weight_7d = 25
    cfg.house_consumption_energy_weight_14d = 25
    cfg.external_load_forecast_entity = _FORECAST
    cfg.external_load_power_entity = _POWER if power else None
    return cfg


def _recs() -> list[HourlyRecommendation]:
    """Return a local day of hourly slots with 2 kWh of house load each."""
    recs = generate_recommendation_intervals(60, 24)
    for rec in recs:
        rec.avg_house_consumption_kwh = 2.0
        rec.avg_house_consumption_1d_kwh = 2.0
        rec.avg_house_consumption_3d_kwh = 2.0
        rec.avg_house_consumption_7d_kwh = 2.0
        rec.avg_house_consumption_14d_kwh = 2.0
    return recs


def _entry(start_hour: int, end_hour: int, energy: float) -> dict[str, Any]:
    """Return a forecast entry in Tallinn local time on the test day."""
    return {
        "start": f"2026-12-19T{start_hour:02d}:00:00+02:00",
        "end": f"2026-12-19T{end_hour:02d}:00:00+02:00",
        "energy_kwh": energy,
    }


def _hass(
    forecast: object = None,
    *,
    forecast_state: str | None = "1.5",
    power_unit: str | None = "W",
    recorder: bool = True,
) -> MagicMock:
    """Return a hass with the forecast sensor and the load's power sensor."""
    states: dict[str, SimpleNamespace] = {}
    if forecast_state is not None:
        attributes = {} if forecast is None else {"forecast": forecast}
        states[_FORECAST] = SimpleNamespace(state=forecast_state, attributes=attributes)
    if power_unit is not None:
        states[_POWER] = SimpleNamespace(
            state="900", attributes={"unit_of_measurement": power_unit}
        )
    hass = MagicMock()
    hass.states.get.side_effect = states.get
    hass.config.components = {"recorder"} if recorder else set()
    return hass


def _pump_statistics(watts: float = 1500.0, days: int = 3) -> _Statistics:
    """Return statistics with the pump at *watts* in every hour of *days* days."""
    return _Statistics(
        {_NOW - timedelta(hours=hours): watts for hours in range(1, days * 24 + 1)}
    )


async def _apply(
    forecaster: ExternalLoadForecaster,
    hass: MagicMock,
    cfg: SensorConfig,
    recs: list[HourlyRecommendation],
    statistics: _Statistics | None = None,
    *,
    direct: bool = False,
) -> tuple[ExternalLoadReport, MagicMock]:
    log = MagicMock()
    statistics = statistics or _Statistics()
    with (
        patch(f"{_MODULE}.StatisticsReader", statistics.reader),
        patch(f"{_MODULE}.async_log", log),
    ):
        report = await forecaster.async_apply(hass, cfg, recs, direct_forecast=direct)
    return report, log


def _levels(log: MagicMock) -> list[str]:
    return [call.args[0] for call in log.call_args_list if call.args[0] != "debug"]


class TestReport:
    """Every cycle says what the external forecast did."""

    @pytest.mark.asyncio
    async def test_nothing_runs_without_a_forecast_sensor(
        self, clock: SimpleNamespace
    ) -> None:
        cfg = _cfg(power=True)
        cfg.external_load_forecast_entity = None
        hass = _hass([_entry(9, 10, 1.5)])
        recs = _recs()

        report, log = await _apply(ExternalLoadForecaster(), hass, cfg, recs)

        assert report == ExternalLoadReport()
        assert report.status is None
        assert [rec.avg_house_consumption_kwh for rec in recs] == [2.0] * 24
        hass.states.get.assert_not_called()
        log.assert_not_called()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("state", [None, "unavailable"])
    async def test_a_sensor_that_is_gone_keeps_the_house_forecast(
        self, clock: SimpleNamespace, state: str | None
    ) -> None:
        hass = _hass([_entry(9, 10, 1.5)], forecast_state=state)
        recs = _recs()

        report, log = await _apply(ExternalLoadForecaster(), hass, _cfg(), recs)

        assert report == ExternalLoadReport(status=STATUS_SENSOR_UNAVAILABLE)
        assert [rec.avg_house_consumption_kwh for rec in recs] == [2.0] * 24
        assert _levels(log) == ["warning"]

    @pytest.mark.asyncio
    async def test_a_sensor_with_an_unknown_state_still_gives_its_forecast(
        self, clock: SimpleNamespace
    ) -> None:
        """The forecast is the attribute; the state may be anything."""
        hass = _hass([_entry(9, 10, 1.5)], forecast_state="unknown")

        report, _log = await _apply(ExternalLoadForecaster(), hass, _cfg(), _recs())

        assert report.status == STATUS_OK

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("forecast", "status", "rejected"),
        [
            (None, STATUS_NO_FORECAST, 0),
            ([], STATUS_NO_FORECAST, 0),
            ("09:00-10:00 1.5 kWh", STATUS_INVALID_FORECAST, 1),
            ([{"start": "soon"}, _entry(9, 10, -1.0)], STATUS_INVALID_FORECAST, 2),
        ],
    )
    async def test_an_attribute_without_a_valid_interval_is_reported(
        self, clock: SimpleNamespace, forecast: object, status: str, rejected: int
    ) -> None:
        recs = _recs()

        report, log = await _apply(
            ExternalLoadForecaster(), _hass(forecast), _cfg(), recs
        )

        assert report == ExternalLoadReport(status=status, rejected_intervals=rejected)
        assert [rec.avg_house_consumption_kwh for rec in recs] == [2.0] * 24
        assert _levels(log) == ["warning"]

    @pytest.mark.asyncio
    async def test_a_forecast_outside_the_plan_covers_no_slot(
        self, clock: SimpleNamespace
    ) -> None:
        yesterday = {
            "start": "2026-12-18T09:00:00+02:00",
            "end": "2026-12-18T10:00:00+02:00",
            "energy_kwh": 1.5,
        }

        report, log = await _apply(
            ExternalLoadForecaster(), _hass([yesterday]), _cfg(), _recs()
        )

        assert report == ExternalLoadReport(status=STATUS_NO_FORECAST)
        assert _levels(log) == ["warning"]

    @pytest.mark.asyncio
    async def test_without_power_sensor_the_forecast_is_added_on_top(
        self, clock: SimpleNamespace
    ) -> None:
        recs = _recs()
        statistics = _pump_statistics()

        report, log = await _apply(
            ExternalLoadForecaster(),
            _hass([_entry(9, 11, 3.0), {"start": "bad"}]),
            _cfg(),
            recs,
            statistics,
        )

        assert report == ExternalLoadReport(
            status=STATUS_OK,
            slots=2,
            forecast_kwh=3.0,
            replaced_kwh=0.0,
            rejected_intervals=1,
        )
        assert recs[9].avg_house_consumption_kwh == pytest.approx(3.5)
        assert recs[10].avg_house_consumption_kwh == pytest.approx(3.5)
        assert recs[8].avg_house_consumption_kwh == pytest.approx(2.0)
        assert statistics.calls == []
        assert _levels(log) == ["info"]

    @pytest.mark.asyncio
    async def test_a_time_without_offset_is_home_assistant_local_time(
        self, clock: SimpleNamespace
    ) -> None:
        naive = {
            "start": "2026-12-19T09:00:00",
            "end": "2026-12-19T10:00:00",
            "energy_kwh": 1.0,
        }
        recs = _recs()

        await _apply(ExternalLoadForecaster(), _hass([naive]), _cfg(), recs)

        assert [rec.start.hour for rec in recs if rec.external_load_kwh] == [9]


class TestUnexpectedErrors:
    """An optional input never stops the update cycle."""

    @pytest.mark.asyncio
    async def test_an_error_is_reported_and_named_once(
        self, clock: SimpleNamespace
    ) -> None:
        forecaster = ExternalLoadForecaster()
        hass = _hass([_entry(9, 10, 1.0)])
        recs = _recs()

        with patch(
            f"{_MODULE}.apply_external_load_forecast",
            side_effect=ZeroDivisionError("slot width"),
        ):
            report, log = await _apply(forecaster, hass, _cfg(), recs)
            second, second_log = await _apply(forecaster, hass, _cfg(), _recs())

        assert report == ExternalLoadReport(status=STATUS_ERROR)
        assert second == report
        assert [rec.avg_house_consumption_kwh for rec in recs] == [2.0] * 24
        # The error itself, then the status.
        assert _levels(log) == ["warning", "warning"]
        assert "ZeroDivisionError" in repr(log.call_args_list[0].args)
        assert _levels(second_log) == []

    @pytest.mark.asyncio
    async def test_the_forecast_is_used_again_once_the_error_is_gone(
        self, clock: SimpleNamespace
    ) -> None:
        forecaster = ExternalLoadForecaster()
        hass = _hass([_entry(9, 10, 1.0)])

        with patch(
            f"{_MODULE}.apply_external_load_forecast", side_effect=RuntimeError("x")
        ):
            await _apply(forecaster, hass, _cfg(), _recs())
        report, log = await _apply(forecaster, hass, _cfg(), _recs())

        assert report.status == STATUS_OK
        assert _levels(log) == ["info"]

    @pytest.mark.asyncio
    async def test_values_python_cannot_hold_are_invalid_entries(
        self, clock: SimpleNamespace
    ) -> None:
        """They raised OverflowError and failed every cycle before the fix."""
        forecast = [
            {
                "start": "0001-01-01T00:00:00",
                "end": "0001-01-01T01:00:00",
                "energy_kwh": 1,
            },
            {**_entry(9, 10, 1.0), "energy_kwh": 10**400},
            _entry(11, 12, 1.0),
        ]

        report, _log = await _apply(
            ExternalLoadForecaster(), _hass(forecast), _cfg(), _recs()
        )

        assert report == ExternalLoadReport(
            status=STATUS_OK, slots=1, forecast_kwh=1.0, rejected_intervals=2
        )


class TestHistory:
    """The load's own history comes from its power sensor's statistics."""

    @pytest.mark.asyncio
    async def test_the_pumps_history_is_taken_out_before_the_forecast_is_added(
        self, clock: SimpleNamespace
    ) -> None:
        recs = _recs()
        statistics = _pump_statistics(1500.0)

        report, _log = await _apply(
            ExternalLoadForecaster(),
            _hass([_entry(10, 14, 0.0), _entry(15, 16, 2.5)]),
            _cfg(power=True),
            recs,
            statistics,
        )

        # 2 kWh of house history, 1.5 kWh of it the pump's.
        for hour in range(10, 14):
            assert recs[hour].avg_house_consumption_kwh == pytest.approx(0.5)
        assert recs[15].avg_house_consumption_kwh == pytest.approx(3.0)
        assert recs[14].avg_house_consumption_kwh == pytest.approx(2.0)
        assert report == ExternalLoadReport(
            status=STATUS_OK, slots=5, forecast_kwh=2.5, replaced_kwh=7.5
        )
        assert statistics.calls == [
            (_POWER, _NOW - timedelta(days=HISTORY_DAYS), _NOW, "W")
        ]

    @pytest.mark.asyncio
    async def test_an_ml_forecast_loses_the_pumps_14_day_average(
        self, clock: SimpleNamespace
    ) -> None:
        recs = _recs()
        for rec in recs:
            rec.avg_house_consumption_kwh = 1.8

        await _apply(
            ExternalLoadForecaster(),
            _hass([_entry(9, 10, 0.0)]),
            _cfg(power=True),
            recs,
            _pump_statistics(1500.0),
            direct=True,
        )

        assert recs[9].avg_house_consumption_kwh == pytest.approx(0.3)

    @pytest.mark.asyncio
    async def test_statistics_are_read_once_per_refresh(
        self, clock: SimpleNamespace
    ) -> None:
        forecaster = ExternalLoadForecaster()
        hass = _hass([_entry(9, 10, 1.0)])
        statistics = _pump_statistics()

        await _apply(forecaster, hass, _cfg(power=True), _recs(), statistics)
        clock.now += PROFILE_REFRESH - timedelta(minutes=1)
        await _apply(forecaster, hass, _cfg(power=True), _recs(), statistics)
        assert len(statistics.calls) == 1

        clock.now += timedelta(minutes=1)
        await _apply(forecaster, hass, _cfg(power=True), _recs(), statistics)
        assert len(statistics.calls) == 2

    @pytest.mark.asyncio
    async def test_another_power_sensor_is_read_at_once(
        self, clock: SimpleNamespace
    ) -> None:
        forecaster = ExternalLoadForecaster()
        statistics = _pump_statistics()
        hass = _hass([_entry(9, 10, 1.0)])
        water_heater = "sensor.water_heater_power"
        states = {
            _FORECAST: hass.states.get(_FORECAST),
            water_heater: SimpleNamespace(
                state="0.9", attributes={"unit_of_measurement": "kW"}
            ),
        }
        other_hass = _hass()
        other_hass.states.get.side_effect = states.get
        other_cfg = _cfg(power=True)
        other_cfg.external_load_power_entity = water_heater

        await _apply(forecaster, hass, _cfg(power=True), _recs(), statistics)
        await _apply(forecaster, other_hass, other_cfg, _recs(), statistics)

        assert [call[0] for call in statistics.calls] == [_POWER, water_heater]
        # A sensor in kW is still asked for in W.
        assert statistics.calls[1][3] == "W"

    @pytest.mark.asyncio
    async def test_without_recorder_nothing_is_read(
        self, clock: SimpleNamespace
    ) -> None:
        recs = _recs()
        statistics = _pump_statistics()

        report, _log = await _apply(
            ExternalLoadForecaster(),
            _hass([_entry(9, 10, 1.0)], recorder=False),
            _cfg(power=True),
            recs,
            statistics,
        )

        assert statistics.calls == []
        assert report.replaced_kwh == pytest.approx(0.0)
        assert recs[9].avg_house_consumption_kwh == pytest.approx(3.0)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("unit", [None, "kWh", "A", ""])
    async def test_a_sensor_without_a_power_unit_is_not_read(
        self, clock: SimpleNamespace, unit: str | None
    ) -> None:
        """Statistics follow the state's unit; without one the scale is unknown."""
        forecaster = ExternalLoadForecaster()
        cfg = _cfg(power=True)
        statistics = _pump_statistics()
        hass = _hass([_entry(9, 10, 1.0)], power_unit=unit)
        recs = _recs()

        report, log = await _apply(forecaster, hass, cfg, recs, statistics)
        _report, second_log = await _apply(forecaster, hass, cfg, _recs(), statistics)

        assert statistics.calls == []
        assert report.status == STATUS_OK
        assert recs[9].avg_house_consumption_kwh == pytest.approx(3.0)
        # Named once, then once the forecast itself.
        assert _levels(log) == ["warning", "info"]
        assert _levels(second_log) == []

        # Not cached: read as soon as the sensor reports in a power unit.
        recs = _recs()
        await _apply(forecaster, _hass([_entry(9, 10, 1.0)]), cfg, recs, statistics)
        assert len(statistics.calls) == 1
        assert recs[9].avg_house_consumption_kwh == pytest.approx(1.5)

    @pytest.mark.asyncio
    async def test_a_failing_recorder_is_logged_and_not_asked_again(
        self, clock: SimpleNamespace
    ) -> None:
        forecaster = ExternalLoadForecaster()
        cfg = _cfg(power=True)
        hass = _hass([_entry(9, 10, 1.0)])
        statistics = _pump_statistics()
        statistics.error = RuntimeError("database is locked")
        recs = _recs()

        report, log = await _apply(forecaster, hass, cfg, recs, statistics)
        _report, second_log = await _apply(forecaster, hass, cfg, _recs(), statistics)

        assert report.status == STATUS_OK
        assert recs[9].avg_house_consumption_kwh == pytest.approx(3.0)
        assert len(statistics.calls) == 1
        assert _levels(log) == ["warning", "info"]
        assert "database is locked" in repr(log.call_args_list[0].args)
        assert _levels(second_log) == []

        statistics.error = None
        clock.now += PROFILE_REFRESH
        recs = _recs()
        await _apply(forecaster, hass, cfg, recs, statistics)
        assert len(statistics.calls) == 2
        assert recs[9].avg_house_consumption_kwh == pytest.approx(1.5)


class TestHourBlocks:
    """Statistics hours become local hour blocks in kWh."""

    def test_a_mean_in_w_is_wh_of_the_local_hour(self, clock: SimpleNamespace) -> None:
        blocks = _hour_blocks({datetime(2026, 12, 18, 7, tzinfo=UTC): 1500.0})

        assert blocks == {("2026-12-18", 9): pytest.approx(1.5)}

    def test_a_negative_mean_counts_as_zero(self, clock: SimpleNamespace) -> None:
        blocks = _hour_blocks({datetime(2026, 12, 18, 7, tzinfo=UTC): -40.0})

        assert blocks == {("2026-12-18", 9): pytest.approx(0.0)}

    def test_an_implausible_hour_is_left_out(self, clock: SimpleNamespace) -> None:
        blocks = _hour_blocks(
            {
                datetime(2026, 12, 18, 7, tzinfo=UTC): 60_000.0,
                datetime(2026, 12, 18, 8, tzinfo=UTC): 900.0,
            }
        )

        assert blocks == {("2026-12-18", 10): pytest.approx(0.9)}

    def test_both_folds_of_the_autumn_hour_share_a_block(
        self, clock: SimpleNamespace
    ) -> None:
        blocks = _hour_blocks(
            {
                datetime(2026, 10, 25, 0, tzinfo=UTC): 1000.0,
                datetime(2026, 10, 25, 1, tzinfo=UTC): 500.0,
            }
        )

        assert blocks == {("2026-10-25", 3): pytest.approx(1.5)}

    def test_a_time_zone_off_the_hour_gives_no_blocks(
        self, clock: SimpleNamespace
    ) -> None:
        clock.zone = _KOLKATA

        assert _hour_blocks({datetime(2026, 12, 18, 7, tzinfo=UTC): 1500.0}) == {}


class TestLogging:
    """The outcome is logged when it changes, not every cycle."""

    @pytest.mark.asyncio
    async def test_a_steady_forecast_is_logged_once(
        self, clock: SimpleNamespace
    ) -> None:
        forecaster = ExternalLoadForecaster()
        hass = _hass([_entry(9, 10, 1.0)])

        _report, first = await _apply(forecaster, hass, _cfg(), _recs())
        _report, second = await _apply(forecaster, hass, _cfg(), _recs())

        assert _levels(first) == ["info"]
        assert _levels(second) == []

    @pytest.mark.asyncio
    async def test_losing_and_regaining_the_forecast_is_logged(
        self, clock: SimpleNamespace
    ) -> None:
        forecaster = ExternalLoadForecaster()
        good = _hass([_entry(9, 10, 1.0)])
        gone = _hass(forecast_state="unavailable")

        _report, first = await _apply(forecaster, good, _cfg(), _recs())
        _report, lost = await _apply(forecaster, gone, _cfg(), _recs())
        _report, back = await _apply(forecaster, good, _cfg(), _recs())

        assert _levels(first) == ["info"]
        assert _levels(lost) == ["warning"]
        assert _levels(back) == ["info"]

    @pytest.mark.asyncio
    async def test_a_new_invalid_entry_is_logged(self, clock: SimpleNamespace) -> None:
        forecaster = ExternalLoadForecaster()

        await _apply(forecaster, _hass([_entry(9, 10, 1.0)]), _cfg(), _recs())
        _report, log = await _apply(
            forecaster, _hass([_entry(9, 10, 1.0), {"start": "bad"}]), _cfg(), _recs()
        )

        assert _levels(log) == ["info"]

    @pytest.mark.asyncio
    async def test_removing_the_sensor_is_not_logged(
        self, clock: SimpleNamespace
    ) -> None:
        forecaster = ExternalLoadForecaster()
        await _apply(forecaster, _hass([_entry(9, 10, 1.0)]), _cfg(), _recs())
        cfg = _cfg()
        cfg.external_load_forecast_entity = None

        _report, log = await _apply(forecaster, _hass(), cfg, _recs())

        log.assert_not_called()


class TestConfiguration:
    """Both entities are optional options of the config entry."""

    def test_the_entities_are_read_from_the_options(self) -> None:
        entry = make_fake_config_entry(
            {
                "hsem_external_load_forecast_entity": _FORECAST,
                "hsem_external_load_power_entity": _POWER,
            }
        )

        cfg = build_sensor_config(entry)

        assert cfg.external_load_forecast_entity == _FORECAST
        assert cfg.external_load_power_entity == _POWER

    @pytest.mark.parametrize("unset", ["", None])
    def test_an_unset_or_cleared_option_is_no_entity(self, unset: str | None) -> None:
        overrides = {
            "hsem_external_load_forecast_entity": unset,
            "hsem_external_load_power_entity": unset,
        }

        cfg = build_sensor_config(make_fake_config_entry(overrides))

        assert cfg.external_load_forecast_entity is None
        assert cfg.external_load_power_entity is None


def _coordinator(
    forecast: object,
) -> tuple[HSEMDataUpdateCoordinator, list[CoordinatorData]]:
    states: dict[str, Any] = dict(_BASE_ENTITY_STATES)
    states[_FORECAST] = {"state": "1.5", "attributes": {"forecast": forecast}}
    coordinator = make_real_coordinator(
        hass=make_fake_hass(states),
        config_entry=make_fake_config_entry(
            {"hsem_read_only": True, "hsem_external_load_forecast_entity": _FORECAST}
        ),
    )
    published: list[CoordinatorData] = []
    coordinator.async_set_updated_data = published.append  # type: ignore[method-assign, assignment]  # test monkey-patch
    return coordinator, published


async def _cycle(
    coordinator: HSEMDataUpdateCoordinator, population: ConsumptionPopulation
) -> None:
    """Run one cycle whose house forecast is 0.5 kWh in every slot."""

    def populate(
        recommendations: list[HourlyRecommendation], *_args: object, **_kwargs: object
    ) -> ConsumptionPopulation:
        for rec in recommendations:
            rec.avg_house_consumption_kwh = 0.5
            rec.avg_house_consumption_1d_kwh = 0.5
            rec.avg_house_consumption_3d_kwh = 0.5
            rec.avg_house_consumption_7d_kwh = 0.5
            rec.avg_house_consumption_14d_kwh = 0.5
        return population

    with (
        _patch_all_ha_helpers(),
        patch(
            f"{_CYCLE_MODULE}.populate_avg_house_consumption_from_snapshot",
            side_effect=populate,
        ),
    ):
        await coordinator._async_run_update_cycle()


def _whole_day_forecast() -> list[dict[str, Any]]:
    """Return 0.4 kWh for every hour of the two days around the real now."""
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=30
    )
    return [
        {
            "start": (start + timedelta(hours=hour)).isoformat(),
            "end": (start + timedelta(hours=hour + 1)).isoformat(),
            "energy_kwh": 0.4,
        }
        for hour in range(96)
    ]


class TestCycle:
    """The coordinator applies the forecast and publishes the report."""

    @pytest.mark.asyncio
    async def test_the_report_is_published_in_data_quality(self) -> None:
        coordinator, published = _coordinator(_whole_day_forecast())

        await _cycle(coordinator, ConsumptionPopulation(ok=True))

        quality = published[-1].data_quality.as_dict()
        slots = len(coordinator._hourly_recommendations)
        assert slots > 0
        assert quality["external_load_forecast_status"] == STATUS_OK
        assert quality["external_load_forecast_slots"] == slots
        assert quality["external_load_forecast_kwh"] == pytest.approx(
            sum(
                rec.external_load_kwh or 0.0
                for rec in coordinator._hourly_recommendations
            )
        )
        assert quality["external_load_replaced_kwh"] == pytest.approx(0.0)
        # 0.4 kWh per hour on top of 0.5 kWh per slot.
        hourly_share = coordinator._cfg.recommendation_interval_minutes / 60
        assert [
            rec.avg_house_consumption_kwh for rec in coordinator._hourly_recommendations
        ] == pytest.approx([0.5 + 0.4 * hourly_share] * slots)
        assert quality["load_forecast_ready"] is True

    @pytest.mark.asyncio
    async def test_a_useless_forecast_does_not_hold_the_plan(self) -> None:
        coordinator, published = _coordinator("not a forecast")

        await _cycle(coordinator, ConsumptionPopulation(ok=True))

        quality = published[-1].data_quality.as_dict()
        assert quality["external_load_forecast_status"] == STATUS_INVALID_FORECAST
        assert quality["external_load_forecast_slots"] == 0
        # The external forecast can only add information: the plan goes on
        # with the house forecast.
        assert quality["load_forecast_ready"] is True
        assert [
            rec.avg_house_consumption_kwh for rec in coordinator._hourly_recommendations
        ] == pytest.approx([0.5] * len(coordinator._hourly_recommendations))

    @pytest.mark.asyncio
    async def test_a_failed_house_forecast_skips_the_external_one(self) -> None:
        coordinator, published = _coordinator(_whole_day_forecast())

        await _cycle(coordinator, ConsumptionPopulation(ok=False))

        quality = published[-1].data_quality.as_dict()
        assert quality["external_load_forecast_status"] is None
        assert quality["load_forecast_ready"] is False
        assert all(
            rec.external_load_kwh is None for rec in coordinator._hourly_recommendations
        )

    @pytest.mark.asyncio
    async def test_data_quality_without_the_feature_reports_nothing(self) -> None:
        coordinator = make_real_coordinator(
            hass=make_fake_hass(dict(_BASE_ENTITY_STATES)),
            config_entry=make_fake_config_entry({"hsem_read_only": True}),
        )

        quality = coordinator._published_data_quality().as_dict()

        assert quality["external_load_forecast_status"] is None
        assert quality["external_load_forecast_slots"] == 0
        assert quality["external_load_forecast_kwh"] == pytest.approx(0.0)
        assert quality["external_load_replaced_kwh"] == pytest.approx(0.0)
