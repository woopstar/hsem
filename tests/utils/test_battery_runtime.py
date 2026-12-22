"""Tests for the battery runtime walk and the plan's lowest SoC (issue #1533).

The battery in every test: 10 kWh rated, 10 % end-of-discharge, 100 %
charging cut-off, 5 kW each way, 98 % discharge and 95 % charge efficiency.
At 65 % it holds 5.5 kWh above the cut-off, which is 5.39 kWh at the AC side.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

import homeassistant.util.dt as dt_util

from custom_components.hsem.coordinator_builder import (
    generate_recommendation_intervals,
)
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.planner.hindsight_scoring import SiteLimits
from custom_components.hsem.utils.battery_runtime import (
    REASON_BATTERY_STATE_UNKNOWN,
    REASON_LASTS_PAST_HORIZON,
    REASON_NO_PLAN,
    battery_runtime,
    planned_minimum,
    planned_slots,
)
from custom_components.hsem.utils.recommendations import Recommendations

_START = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
_SLOT = timedelta(minutes=15)
_WAIT = Recommendations.BatteriesWaitMode.value
_SITE = SiteLimits(
    rated_kwh=10.0,
    min_soc_pct=10.0,
    max_soc_pct=100.0,
    max_charge_kw=5.0,
    max_discharge_kw=5.0,
    charge_efficiency=0.95,
    discharge_efficiency=0.98,
)


def _slot(
    index: int,
    *,
    load: float = 0.25,
    pv: float = 0.0,
    ev: float = 0.0,
    soc: float = 50.0,
    planned: bool = True,
) -> HourlyRecommendation:
    """Return the quarter-hour slot *index* after 18:00."""
    start = _START + _SLOT * index
    return HourlyRecommendation(
        start=start,
        end=start + _SLOT,
        avg_house_consumption_kwh=load,
        avg_house_consumption_1d_kwh=load,
        avg_house_consumption_3d_kwh=load,
        avg_house_consumption_7d_kwh=load,
        avg_house_consumption_14d_kwh=load,
        batteries_charged_kwh=0.0,
        batteries_discharged_kwh=0.0,
        estimated_battery_capacity_kwh=0.0,
        estimated_battery_soc_pct=soc,
        estimated_cost_currency=0.0,
        estimated_net_consumption_kwh=0.0,
        export_price=0.0,
        grid_export_kwh=0.0,
        grid_import_kwh=0.0,
        import_price=0.0,
        recommendation=_WAIT if planned else None,
        solcast_pv_estimate_kwh=pv,
        ev_accounted_load_kwh=ev,
    )


def _flat(count: int, **kwargs: Any) -> list[HourlyRecommendation]:
    return [_slot(index, **kwargs) for index in range(count)]


class TestPlannedSlots:
    """Which slots the plan covers from now on."""

    def test_past_slots_are_left_out_and_the_slot_now_is_kept(self) -> None:
        slots = _flat(4)

        ahead = planned_slots(slots, _START + timedelta(minutes=20))

        assert [slot.start for slot in ahead] == [
            _START + _SLOT,
            _START + _SLOT * 2,
            _START + _SLOT * 3,
        ]

    def test_the_plan_ends_at_the_first_slot_without_a_recommendation(self) -> None:
        slots = [_slot(0), _slot(1), _slot(2, planned=False), _slot(3)]

        ahead = planned_slots(slots, _START)

        assert [slot.start for slot in ahead] == [_START, _START + _SLOT]

    def test_slots_are_walked_in_time_order(self) -> None:
        slots = [_slot(2), _slot(0), _slot(1)]

        ahead = planned_slots(slots, _START)

        assert [slot.start for slot in ahead] == [
            _START,
            _START + _SLOT,
            _START + _SLOT * 2,
        ]


class TestEmptyTime:
    """When the stored energy reaches the end-of-discharge SoC."""

    def test_a_flat_load_empties_the_battery_inside_a_slot(self) -> None:
        """5.39 kWh at 1 kW lasts 5.39 h: 18:00 + 5 h 23 min 24 s."""
        runtime = battery_runtime(_flat(48), now=_START, soc_pct=65.0, site=_SITE)

        assert runtime.reason is None
        assert runtime.empty_at == _START + timedelta(hours=5, minutes=23, seconds=24)
        assert runtime.hours_remaining == pytest.approx(5.39)
        assert runtime.available_kwh == pytest.approx(5.39)
        assert runtime.horizon_end == _START + _SLOT * 48
        assert runtime.horizon_reached is False
        assert runtime.soc_at_horizon_end_pct is None

    def test_the_slot_now_counts_for_the_part_that_is_left(self) -> None:
        """Five minutes into the slot the same 5.39 h run from 18:05."""
        now = _START + timedelta(minutes=5)

        runtime = battery_runtime(_flat(48), now=now, soc_pct=65.0, site=_SITE)

        assert runtime.empty_at == now + timedelta(hours=5, minutes=23, seconds=24)
        assert runtime.hours_remaining == pytest.approx(5.39)

    def test_the_discharge_loss_shortens_the_time(self) -> None:
        """Without a loss the same 5.5 kWh would last 5.5 h."""
        lossless = SiteLimits(
            rated_kwh=10.0,
            min_soc_pct=10.0,
            max_soc_pct=100.0,
            max_charge_kw=5.0,
            max_discharge_kw=5.0,
            charge_efficiency=1.0,
            discharge_efficiency=1.0,
        )

        runtime = battery_runtime(_flat(48), now=_START, soc_pct=65.0, site=lossless)

        assert runtime.hours_remaining == pytest.approx(5.5)
        assert runtime.available_kwh == pytest.approx(5.5)

    def test_ev_energy_still_in_the_load_is_left_out(self) -> None:
        """A 0.75 kWh slot with 0.5 kWh of EV energy is a 1 kW house load."""
        slots = _flat(48, load=0.75, ev=0.5)

        runtime = battery_runtime(slots, now=_START, soc_pct=65.0, site=_SITE)

        assert runtime.hours_remaining == pytest.approx(5.39)

    def test_a_negative_ev_value_does_not_add_load(self) -> None:
        slots = _flat(48, ev=-0.5)

        runtime = battery_runtime(slots, now=_START, soc_pct=65.0, site=_SITE)

        assert runtime.hours_remaining == pytest.approx(5.39)

    def test_pv_below_the_load_stretches_the_time(self) -> None:
        """Half the load from PV halves the draw: 10.78 h."""
        slots = _flat(96, pv=0.125)

        runtime = battery_runtime(slots, now=_START, soc_pct=65.0, site=_SITE)

        assert runtime.hours_remaining == pytest.approx(10.78)

    def test_a_pv_surplus_charges_the_battery_with_the_charge_loss(self) -> None:
        """One hour of 2 kW surplus adds 1.9 kWh, which is 1.862 kWh at the AC side."""
        slots = _flat(4, pv=0.75) + [_slot(index) for index in range(4, 96)]

        runtime = battery_runtime(slots, now=_START, soc_pct=65.0, site=_SITE)

        assert runtime.hours_remaining == pytest.approx(1.0 + 5.39 + 1.862)

    def test_a_surplus_never_fills_past_the_charging_cutoff(self) -> None:
        """At 95 % only 0.5 kWh fits, whatever the surplus: 9 kWh then lasts 8.82 h."""
        slots = _flat(4, pv=1.25) + [_slot(index) for index in range(4, 96)]

        runtime = battery_runtime(slots, now=_START, soc_pct=95.0, site=_SITE)

        assert runtime.hours_remaining == pytest.approx(1.0 + 9.0 * 0.98)

    def test_a_battery_above_the_cutoff_is_not_cut_down_by_a_surplus(self) -> None:
        capped = SiteLimits(
            rated_kwh=10.0,
            min_soc_pct=10.0,
            max_soc_pct=80.0,
            max_charge_kw=5.0,
            max_discharge_kw=5.0,
            charge_efficiency=0.95,
            discharge_efficiency=0.98,
        )
        slots = _flat(4, pv=1.25) + [_slot(index) for index in range(4, 96)]

        runtime = battery_runtime(slots, now=_START, soc_pct=90.0, site=capped)

        assert runtime.hours_remaining == pytest.approx(1.0 + 8.0 * 0.98)

    def test_the_charge_power_limit_caps_a_surplus(self) -> None:
        """A 4 kW surplus into a 2 kW battery charges 2 kW: 1.9 kWh in the hour."""
        slow = SiteLimits(
            rated_kwh=10.0,
            min_soc_pct=10.0,
            max_soc_pct=100.0,
            max_charge_kw=2.0,
            max_discharge_kw=5.0,
            charge_efficiency=0.95,
            discharge_efficiency=0.98,
        )
        slots = _flat(4, pv=1.25) + [_slot(index) for index in range(4, 96)]

        runtime = battery_runtime(slots, now=_START, soc_pct=65.0, site=slow)

        assert runtime.hours_remaining == pytest.approx(1.0 + 5.39 + 1.862)

    def test_the_discharge_power_limit_caps_the_draw(self) -> None:
        """A 4 kW load on a 2 kW battery draws 2 kW: 5.39 kWh lasts 2.695 h."""
        weak = SiteLimits(
            rated_kwh=10.0,
            min_soc_pct=10.0,
            max_soc_pct=100.0,
            max_charge_kw=5.0,
            max_discharge_kw=2.0,
            charge_efficiency=0.95,
            discharge_efficiency=0.98,
        )

        runtime = battery_runtime(
            _flat(48, load=1.0), now=_START, soc_pct=65.0, site=weak
        )

        assert runtime.hours_remaining == pytest.approx(2.695)

    def test_a_power_limit_of_zero_is_no_limit(self) -> None:
        unlimited = SiteLimits(
            rated_kwh=10.0,
            min_soc_pct=10.0,
            max_soc_pct=100.0,
            max_charge_kw=0.0,
            max_discharge_kw=0.0,
            charge_efficiency=0.95,
            discharge_efficiency=0.98,
        )

        runtime = battery_runtime(
            _flat(48, load=1.0), now=_START, soc_pct=65.0, site=unlimited
        )

        assert runtime.hours_remaining == pytest.approx(5.39 / 4.0)

    @pytest.mark.parametrize("soc_pct", [10.0, 4.0])
    def test_a_battery_at_or_below_the_cutoff_is_empty_now(
        self, soc_pct: float
    ) -> None:
        runtime = battery_runtime(_flat(48), now=_START, soc_pct=soc_pct, site=_SITE)

        assert runtime.reason is None
        assert runtime.empty_at == _START
        assert runtime.hours_remaining == pytest.approx(0.0)
        assert runtime.available_kwh == pytest.approx(0.0)


class TestPastTheHorizon:
    """The battery is not empty when the plan ends."""

    def test_the_end_of_the_plan_and_the_soc_there_are_reported(self) -> None:
        """Four hours of 1 kW take 4 / 0.98 kWh: 65 % falls to 24.18 %."""
        runtime = battery_runtime(_flat(16), now=_START, soc_pct=65.0, site=_SITE)

        assert runtime.reason == REASON_LASTS_PAST_HORIZON
        assert runtime.horizon_reached is True
        assert runtime.empty_at is None
        assert runtime.hours_remaining is None
        assert runtime.available_kwh == pytest.approx(5.39)
        assert runtime.horizon_end == _START + timedelta(hours=4)
        assert runtime.soc_at_horizon_end_pct == pytest.approx(65.0 - 40.0 / 0.98)

    def test_the_walk_ends_before_a_slot_without_a_pv_forecast(self) -> None:
        """Its PV would count as zero, so the horizon ends there."""
        covered_until = _START + timedelta(hours=2)

        runtime = battery_runtime(
            _flat(48),
            now=_START,
            soc_pct=65.0,
            site=_SITE,
            has_pv=lambda start: start < covered_until,
        )

        assert runtime.reason == REASON_LASTS_PAST_HORIZON
        assert runtime.horizon_end == covered_until

    def test_the_walk_ends_before_a_slot_the_planner_left_out(self) -> None:
        slots = _flat(8) + [_slot(index, planned=False) for index in range(8, 48)]

        runtime = battery_runtime(slots, now=_START, soc_pct=65.0, site=_SITE)

        assert runtime.reason == REASON_LASTS_PAST_HORIZON
        assert runtime.horizon_end == _START + timedelta(hours=2)


class TestNoValue:
    """Why there is no empty time."""

    def test_no_slot_ahead_is_no_plan(self) -> None:
        runtime = battery_runtime(
            _flat(4), now=_START + timedelta(hours=2), soc_pct=65.0, site=_SITE
        )

        assert runtime.reason == REASON_NO_PLAN
        assert runtime.empty_at is None
        assert runtime.available_kwh is None

    def test_slots_the_planner_never_saw_are_no_plan(self) -> None:
        runtime = battery_runtime(
            _flat(4, planned=False), now=_START, soc_pct=65.0, site=_SITE
        )

        assert runtime.reason == REASON_NO_PLAN

    def test_no_pv_forecast_for_the_slot_now_is_no_plan(self) -> None:
        runtime = battery_runtime(
            _flat(4), now=_START, soc_pct=65.0, site=_SITE, has_pv=lambda start: False
        )

        assert runtime.reason == REASON_NO_PLAN

    def test_no_planner_input_yet_is_no_plan(self) -> None:
        runtime = battery_runtime(_flat(4), now=_START, soc_pct=65.0, site=None)

        assert runtime.reason == REASON_NO_PLAN

    def test_an_unknown_soc_is_battery_state_unknown(self) -> None:
        runtime = battery_runtime(_flat(4), now=_START, soc_pct=None, site=_SITE)

        assert runtime.reason == REASON_BATTERY_STATE_UNKNOWN
        assert runtime.horizon_reached is False

    def test_an_unknown_capacity_is_battery_state_unknown(self) -> None:
        no_capacity = SiteLimits(
            rated_kwh=0.0,
            min_soc_pct=10.0,
            max_soc_pct=100.0,
            max_charge_kw=5.0,
            max_discharge_kw=5.0,
            charge_efficiency=0.95,
            discharge_efficiency=0.98,
        )

        runtime = battery_runtime(_flat(4), now=_START, soc_pct=65.0, site=no_capacity)

        assert runtime.reason == REASON_BATTERY_STATE_UNKNOWN


class TestPlannedMinimum:
    """The lowest SoC of the plan in force."""

    def test_the_lowest_slot_end_is_reported(self) -> None:
        slots = [_slot(0, soc=60.0), _slot(1, soc=42.5), _slot(2, soc=70.0)]

        minimum = planned_minimum(slots, now=_START, soc_pct=65.0)

        assert minimum.reason is None
        assert minimum.soc_pct == pytest.approx(42.5)
        assert minimum.at == _START + _SLOT * 2
        assert minimum.horizon_end == _START + _SLOT * 3

    def test_a_battery_that_only_charges_is_lowest_now(self) -> None:
        slots = [_slot(0, soc=40.0), _slot(1, soc=55.0)]
        now = _START + timedelta(minutes=5)

        minimum = planned_minimum(slots, now=now, soc_pct=35.0)

        assert minimum.soc_pct == pytest.approx(35.0)
        assert minimum.at == now

    def test_the_earliest_time_wins_a_tie(self) -> None:
        slots = [_slot(0, soc=50.0), _slot(1, soc=30.0), _slot(2, soc=30.0)]

        minimum = planned_minimum(slots, now=_START, soc_pct=65.0)

        assert minimum.at == _START + _SLOT * 2

    def test_an_unknown_soc_leaves_the_plan_alone(self) -> None:
        slots = [_slot(0, soc=40.0), _slot(1, soc=55.0)]

        minimum = planned_minimum(slots, now=_START, soc_pct=None)

        assert minimum.soc_pct == pytest.approx(40.0)
        assert minimum.at == _START + _SLOT

    def test_slots_past_the_plan_do_not_count(self) -> None:
        """An unplanned slot holds the default SoC, not a planned one."""
        slots = [_slot(0, soc=40.0), _slot(1, soc=0.0, planned=False)]

        minimum = planned_minimum(slots, now=_START, soc_pct=65.0)

        assert minimum.soc_pct == pytest.approx(40.0)
        assert minimum.horizon_end == _START + _SLOT

    def test_no_plan_has_no_minimum(self) -> None:
        minimum = planned_minimum(_flat(2, planned=False), now=_START, soc_pct=65.0)

        assert minimum.reason == REASON_NO_PLAN
        assert minimum.soc_pct is None
        assert minimum.at is None


class TestDaylightSaving:
    """The walk counts physical hours on the night the clocks go back."""

    _ZONE = ZoneInfo("Europe/Copenhagen")
    _MIDNIGHT = datetime(2026, 10, 25, 0, 0, tzinfo=_ZONE)

    @pytest.fixture(autouse=True)
    def _copenhagen(self) -> Iterator[None]:
        previous = dt_util.get_default_time_zone()
        dt_util.set_default_time_zone(self._ZONE)
        try:
            yield
        finally:
            dt_util.set_default_time_zone(previous)

    def _night(self) -> list[HourlyRecommendation]:
        """Return the coordinator's own slot grid for the 25-hour day."""
        with patch("homeassistant.util.dt.now", return_value=self._MIDNIGHT):
            slots = generate_recommendation_intervals(15, 24)
        for slot in slots:
            slot.avg_house_consumption_kwh = 0.25
            slot.recommendation = _WAIT
        return slots

    def test_the_repeated_hour_is_counted_twice(self) -> None:
        """5.39 h after 00:00 summer time is 04:23:24 winter time, not 05:23."""
        slots = self._night()

        runtime = battery_runtime(slots, now=self._MIDNIGHT, soc_pct=65.0, site=_SITE)

        assert len(slots) == 100
        assert runtime.hours_remaining == pytest.approx(5.39)
        assert runtime.empty_at is not None
        assert runtime.empty_at.astimezone(UTC) == datetime(
            2026, 10, 25, 3, 23, 24, tzinfo=UTC
        )
        assert runtime.empty_at.isoformat() == "2026-10-25T04:23:24+01:00"

    def test_a_now_in_the_second_occurrence_skips_the_first(self) -> None:
        """02:30 winter time: the four slots of 02:00-03:00 summer time are past."""
        now = datetime(2026, 10, 25, 2, 30, tzinfo=self._ZONE, fold=1)

        ahead = planned_slots(self._night(), now)

        assert ahead[0].start.astimezone(UTC) == datetime(
            2026, 10, 25, 1, 30, tzinfo=UTC
        )
        assert len(ahead) == 100 - 14
