"""The external load forecast replaces the load's usual share (issue #1524).

HeatAdapt schedules a heat pump by price: reduced heating from 10:00 to 14:00
one day, increased heating from 09:00 to 11:00 the next.  The rolling
averages (and the ML forecast) see the load on the hours it ran before, so
the planner reserved battery energy for the wrong hours.

With an external forecast the planner takes the load's hours from the
integration that controls it.  The house history still holds the load, so
its own history (from the statistics of its power sensor) is taken out of
the house forecast first.  A slot the forecast does not cover keeps the
whole-house forecast.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from custom_components.hsem.coordinator_builder import (
    build_planner_input,
    generate_recommendation_intervals,
)
from custom_components.hsem.custom_sensors.hourly_data_populator.external_load import (
    DeviceWindows,
    ExternalLoadPopulation,
    apply_external_load_forecast,
    device_windows_by_hour,
)
from custom_components.hsem.models.external_load_forecast import ExternalLoadInterval
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.planner.engine_core import run_planner
from custom_components.hsem.planner.slot_population import weighted_avg_consumption

_NOW = datetime(2026, 12, 19, 6, 0, tzinfo=UTC)
_DAY = datetime(2026, 12, 19, tzinfo=UTC)
_WEIGHTS = (25, 30, 30, 15)
#: House windows (1d, 3d, 7d, 14d) in kWh per hour, heat pump included.
_HOUSE: DeviceWindows = (2.0, 1.8, 1.9, 1.7)
#: The heat pump's own windows for the same hour.
_PUMP: DeviceWindows = (1.5, 1.2, 1.3, 1.1)
_LIVE = LiveState(
    huawei_batteries_soc_pct=20.0,
    huawei_batteries_rated_capacity_wh=10000,
    huawei_batteries_end_of_discharge_soc_pct=5.0,
    huawei_batteries_charging_cutoff_capacity_pct=100.0,
    huawei_batteries_max_charge_power_w=5000.0,
    battery_usable_capacity_kwh=9.5,
)


def _config(interval_minutes: int = 60) -> SensorConfig:
    cfg = SensorConfig()
    cfg.recommendation_interval_minutes = interval_minutes
    cfg.recommendation_interval_length = 24
    (
        cfg.house_consumption_energy_weight_1d,
        cfg.house_consumption_energy_weight_3d,
        cfg.house_consumption_energy_weight_7d,
        cfg.house_consumption_energy_weight_14d,
    ) = _WEIGHTS
    return cfg


def _blend(windows: DeviceWindows) -> float:
    """Return the planner's blend of four hourly windows in kWh."""
    w1, w3, w7, w14 = _WEIGHTS
    return weighted_avg_consumption(*windows, w1, w3, w7, w14)[0]


def _recommendations(cfg: SensorConfig) -> list[HourlyRecommendation]:
    """Return a day of slots as the rolling-average populator leaves them."""
    interval = cfg.recommendation_interval_minutes
    per_hour = 60 // interval
    blend = _blend(_HOUSE)
    with patch("homeassistant.util.dt.now", return_value=_NOW):
        recs = generate_recommendation_intervals(interval, 24)
    for rec in recs:
        rec.avg_house_consumption_kwh = round(blend / per_hour, 3)
        rec.avg_house_consumption_1d_kwh = round(_HOUSE[0] / per_hour, 3)
        rec.avg_house_consumption_3d_kwh = round(_HOUSE[1] / per_hour, 3)
        rec.avg_house_consumption_7d_kwh = round(_HOUSE[2] / per_hour, 3)
        rec.avg_house_consumption_14d_kwh = round(_HOUSE[3] / per_hour, 3)
        rec.import_price = 2.5 if 17 <= rec.start.hour < 21 else 0.5
        rec.export_price = 0.1
    return recs


def _interval(start_hour: int, end_hour: int, energy: float) -> ExternalLoadInterval:
    return ExternalLoadInterval(
        _DAY + timedelta(hours=start_hour), _DAY + timedelta(hours=end_hour), energy
    )


def _house_without_pump() -> float:
    """Blend of the house windows after the pump's windows are taken out."""
    h1, h3, h7, h14 = (house - pump for house, pump in zip(_HOUSE, _PUMP))
    return _blend((h1, h3, h7, h14))


class TestDeviceWindows:
    """The load's windows hold its newest days, like the house averages."""

    def test_windows_average_the_newest_days(self) -> None:
        blocks = {(f"2026-12-{day:02d}", 9): float(day) for day in range(1, 19)}

        windows = device_windows_by_hour(blocks)

        assert windows[9] == pytest.approx(
            (
                18.0,
                (18 + 17 + 16) / 3,
                sum(range(12, 19)) / 7,
                sum(range(5, 19)) / 14,
            )
        )

    def test_a_short_history_fills_every_window_with_what_there_is(self) -> None:
        blocks = {("2026-12-17", 9): 1.0, ("2026-12-18", 9): 2.0}

        assert device_windows_by_hour(blocks)[9] == pytest.approx((2.0, 1.5, 1.5, 1.5))

    def test_a_missing_day_does_not_shorten_a_window(self) -> None:
        blocks = {
            ("2026-12-14", 9): 3.0,
            ("2026-12-16", 9): 1.0,
            ("2026-12-18", 9): 2.0,
        }

        assert device_windows_by_hour(blocks)[9][1] == pytest.approx(2.0)

    def test_hours_are_kept_apart_and_an_hour_without_value_is_absent(self) -> None:
        blocks = {("2026-12-18", 9): 2.0, ("2026-12-18", 10): 0.0}

        windows = device_windows_by_hour(blocks)

        assert set(windows) == {9, 10}
        assert windows[10] == pytest.approx((0.0, 0.0, 0.0, 0.0))

    def test_no_statistics_give_no_windows(self) -> None:
        assert device_windows_by_hour({}) == {}


class TestRollingAverages:
    """Window-blend cycles: each window loses the load's own window."""

    def test_the_forecast_replaces_the_pumps_share_in_covered_slots(self) -> None:
        cfg = _config()
        recs = _recommendations(cfg)
        untouched = recs[8].avg_house_consumption_kwh

        result = apply_external_load_forecast(
            recs,
            [_interval(9, 11, 5.0)],
            {hour: _PUMP for hour in range(24)},
            cfg,
            direct_forecast=False,
        )

        expected = _house_without_pump() + 2.5
        assert recs[9].avg_house_consumption_kwh == pytest.approx(expected, abs=1e-3)
        assert recs[10].avg_house_consumption_kwh == pytest.approx(expected, abs=1e-3)
        assert recs[9].external_load_kwh == pytest.approx(2.5)
        # Not covered: the whole-house forecast, pump included, stays.
        for index in (8, 11):
            assert recs[index].avg_house_consumption_kwh == pytest.approx(untouched)
            assert recs[index].external_load_kwh is None
        assert result.slots == 2
        assert result.forecast_kwh == pytest.approx(5.0)
        assert result.replaced_kwh == pytest.approx(
            2 * (untouched - _house_without_pump()), abs=1e-3
        )

    def test_an_explicit_zero_plans_the_house_without_the_pump(self) -> None:
        """Reduced heating from 10:00 to 14:00: the pump is expected off."""
        cfg = _config()
        recs = _recommendations(cfg)

        result = apply_external_load_forecast(
            recs,
            [_interval(10, 14, 0.0)],
            {hour: _PUMP for hour in range(24)},
            cfg,
            direct_forecast=False,
        )

        for index in range(10, 14):
            assert recs[index].avg_house_consumption_kwh == pytest.approx(
                _house_without_pump(), abs=1e-3
            )
            assert recs[index].external_load_kwh == pytest.approx(0.0)
            assert recs[index].external_load_kwh is not None
        assert result == ExternalLoadPopulation(
            slots=4, forecast_kwh=0.0, replaced_kwh=result.replaced_kwh
        )
        assert result.replaced_kwh > 0.0

    def test_the_window_fields_keep_the_house_averages(self) -> None:
        cfg = _config()
        recs = _recommendations(cfg)

        apply_external_load_forecast(
            recs,
            [_interval(9, 10, 1.0)],
            {9: _PUMP},
            cfg,
            direct_forecast=False,
        )

        assert (
            recs[9].avg_house_consumption_1d_kwh,
            recs[9].avg_house_consumption_3d_kwh,
            recs[9].avg_house_consumption_7d_kwh,
            recs[9].avg_house_consumption_14d_kwh,
        ) == pytest.approx(_HOUSE)

    def test_without_history_the_forecast_is_added_on_top(self) -> None:
        """No power sensor, or no statistics for the hour: nothing to take out."""
        cfg = _config()
        recs = _recommendations(cfg)
        before = recs[9].avg_house_consumption_kwh

        result = apply_external_load_forecast(
            recs,
            [_interval(9, 11, 2.0)],
            {10: _PUMP},
            cfg,
            direct_forecast=False,
        )

        assert recs[9].avg_house_consumption_kwh == pytest.approx(before + 1.0)
        assert recs[10].avg_house_consumption_kwh == pytest.approx(
            _house_without_pump() + 1.0, abs=1e-3
        )
        assert result.replaced_kwh == pytest.approx(
            before - _house_without_pump(), abs=1e-3
        )

    def test_a_pump_window_above_the_house_window_leaves_no_negative_load(
        self,
    ) -> None:
        cfg = _config()
        recs = _recommendations(cfg)

        apply_external_load_forecast(
            recs,
            [_interval(9, 10, 0.25)],
            {9: (9.0, 9.0, 9.0, 9.0)},
            cfg,
            direct_forecast=False,
        )

        assert recs[9].avg_house_consumption_kwh == pytest.approx(0.25)

    def test_quarter_hour_slots_take_a_quarter_of_the_hour(self) -> None:
        cfg = _config(15)
        recs = _recommendations(cfg)

        result = apply_external_load_forecast(
            recs,
            [_interval(9, 10, 2.0)],
            {9: _PUMP},
            cfg,
            direct_forecast=False,
        )

        covered = [rec for rec in recs if rec.external_load_kwh is not None]
        assert [rec.start.hour for rec in covered] == [9] * 4
        for rec in covered:
            assert rec.external_load_kwh == pytest.approx(0.5)
            assert rec.avg_house_consumption_kwh == pytest.approx(
                _house_without_pump() / 4 + 0.5, abs=2e-3
            )
        assert result.slots == 4
        assert result.forecast_kwh == pytest.approx(2.0)

    def test_no_interval_changes_nothing(self) -> None:
        cfg = _config()
        recs = _recommendations(cfg)
        before = [rec.avg_house_consumption_kwh for rec in recs]

        result = apply_external_load_forecast(
            recs, [], {hour: _PUMP for hour in range(24)}, cfg, direct_forecast=False
        )

        assert result == ExternalLoadPopulation()
        assert [rec.avg_house_consumption_kwh for rec in recs] == before
        assert all(rec.external_load_kwh is None for rec in recs)


class TestMLForecast:
    """ML cycles: the slot's forecast loses the load's 14-day average."""

    def test_the_14_day_average_of_the_pump_is_taken_out(self) -> None:
        cfg = _config(15)
        recs = _recommendations(cfg)
        for rec in recs:
            rec.avg_house_consumption_kwh = 0.6

        result = apply_external_load_forecast(
            recs,
            [_interval(9, 10, 2.0)],
            {9: _PUMP},
            cfg,
            direct_forecast=True,
        )

        covered = [rec for rec in recs if rec.external_load_kwh is not None]
        assert len(covered) == 4
        for rec in covered:
            assert rec.avg_house_consumption_kwh == pytest.approx(
                0.6 - _PUMP[3] / 4 + 0.5, abs=1e-3
            )
        assert result.replaced_kwh == pytest.approx(_PUMP[3], abs=1e-3)

    def test_the_ml_forecast_never_goes_below_zero(self) -> None:
        cfg = _config()
        recs = _recommendations(cfg)
        recs[9].avg_house_consumption_kwh = 0.4

        apply_external_load_forecast(
            recs,
            [_interval(9, 10, 0.0)],
            {9: _PUMP},
            cfg,
            direct_forecast=True,
        )

        assert recs[9].avg_house_consumption_kwh == pytest.approx(0.0)


def _planner_input(
    cfg: SensorConfig, recs: list[HourlyRecommendation], *, direct: bool = False
) -> PlannerInput:
    with patch("homeassistant.util.dt.now", return_value=_NOW):
        return build_planner_input(
            cfg=cfg,
            live=_LIVE,
            hourly_recommendations=recs,
            previous_winner_name=None,
            previous_winner_score=0.0,
            direct_load_forecast=direct,
        )


class TestPlannerInput:
    """Only the covered slots travel to the planner as a supplied forecast."""

    def test_a_cycle_without_external_forecast_is_a_window_blend_cycle(self) -> None:
        cfg = _config(15)

        inp = _planner_input(cfg, _recommendations(cfg))

        assert inp.load_forecast_slots == []

    def test_covered_slots_get_an_entry_and_the_rest_is_blended(self) -> None:
        cfg = _config(15)
        recs = _recommendations(cfg)
        apply_external_load_forecast(
            recs,
            [_interval(9, 11, 5.0)],
            {hour: _PUMP for hour in range(24)},
            cfg,
            direct_forecast=False,
        )

        inp = _planner_input(cfg, recs)

        assert [(e.day_offset, e.slot_in_day) for e in inp.load_forecast_slots] == [
            (0, index) for index in range(36, 44)
        ]
        assert [e.load_kwh for e in inp.load_forecast_slots] == pytest.approx(
            [rec.avg_house_consumption_kwh for rec in recs[36:44]]
        )

    def test_an_ml_cycle_still_sends_every_slot(self) -> None:
        cfg = _config(15)
        recs = _recommendations(cfg)
        apply_external_load_forecast(
            recs, [_interval(9, 10, 1.0)], {}, cfg, direct_forecast=True
        )

        inp = _planner_input(cfg, recs, direct=True)

        assert len(inp.load_forecast_slots) == 96

    def test_the_plan_moves_the_pump_and_leaves_the_other_hours_alone(self) -> None:
        """The planner's house load follows the forecast, slot by slot."""
        cfg = _config(15)
        reference = run_planner(_planner_input(cfg, _recommendations(cfg)))
        recs = _recommendations(cfg)
        # Heating is reduced from 10:00 to 14:00 and increased from 15:00 to 17:00.
        apply_external_load_forecast(
            recs,
            [_interval(10, 14, 0.0), _interval(15, 17, 5.0)],
            {hour: _PUMP for hour in range(24)},
            cfg,
            direct_forecast=False,
        )

        out = run_planner(_planner_input(cfg, recs))

        assert len(out.slots) == len(reference.slots)
        for slot, before, rec in zip(out.slots, reference.slots, recs):
            assert slot.start == rec.start
            if rec.external_load_kwh is None:
                assert slot.avg_house_consumption_kwh == pytest.approx(
                    before.avg_house_consumption_kwh
                )
            else:
                assert slot.avg_house_consumption_kwh == pytest.approx(
                    rec.avg_house_consumption_kwh, abs=5e-4
                )
        off = [s for s in out.slots if 10 <= s.start.hour < 14]
        on = [s for s in out.slots if 15 <= s.start.hour < 17]
        assert sum(s.avg_house_consumption_kwh for s in off) == pytest.approx(
            4 * _house_without_pump(), abs=0.02
        )
        assert sum(s.avg_house_consumption_kwh for s in on) == pytest.approx(
            2 * _house_without_pump() + 5.0, abs=0.02
        )
