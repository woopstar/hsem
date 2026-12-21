"""The planner prices a higher monthly grid import peak (issue #1535)."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from custom_components.hsem.coordinator_builder import build_planner_input
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.planned_slot import PlannedSlot
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.planner.capacity_tariff import (
    MONTHS_PER_YEAR,
    SCORE_TOLERANCE_KWH,
    CapacityTariffMonth,
    CapacityTariffSpec,
    MonthUsage,
    capacity_tariff_cost,
    month_usage,
    resolve_capacity_tariff,
    summarize_capacity_tariff,
)
from custom_components.hsem.planner.cost_function import CostWeights, score_plan
from custom_components.hsem.planner.engine_core import run_planner
from custom_components.hsem.planner.engine_explanation import milp_violation_warning
from custom_components.hsem.planner.milp._capacity_tariff import (
    add_capacity_tariff_rows,
    capacity_tariff_column_count,
    capacity_tariff_rows,
    price_capacity_peak,
)
from custom_components.hsem.planner.milp._ev_net_load import fixed_ev_net_load
from custom_components.hsem.planner.milp._layout import (
    CAPACITY_PEAK_BLOCK,
    build_milp_column_layout,
)
from custom_components.hsem.planner.milp_optimizer import CANDIDATE_MILP, solve_milp
from custom_components.hsem.utils.prices import SlotPrice
from custom_components.hsem.utils.recommendations import Recommendations
from tests.planner.fixtures import make_winter_day_input

_TZ = ZoneInfo("Europe/Brussels")
_NOW = datetime(2026, 12, 20, 0, 0, tzinfo=_TZ)
_SLOT = timedelta(minutes=15)
_SLOT_HOURS = 0.25
#: The issue's installation: 0.4 kW house load, 5 kW battery, 15 kWh.
_HOUSE_KW = 0.4
_MAX_CHARGE_KWH = 5.0 * _SLOT_HOURS
_USABLE_KWH = 10.0
#: A Flemish tariff of 53 per kW and year.
_PRICE_PER_KW = 53.0 / MONTHS_PER_YEAR
_CHARGE_EFF = 0.97
_DISCHARGE_EFF = 0.97
#: How far a published plan held at the free level may sit above it, in kW.
_PEAK_TOLERANCE_KW = SCORE_TOLERANCE_KWH / _SLOT_HOURS
#: A plan that puts its whole charge into the two cheapest hours imports more
#: than this in at least one of their quarter hours, however it spreads it.
_CHEAPEST_WINDOW_PEAK_KW = 4.0


def _price(start: datetime) -> float:
    """Cheapest 02-04, nearly as cheap 00-02 and 04-06, dear 17-21."""
    if 2 <= start.hour < 4:
        return 0.15
    if start.hour < 6:
        return 0.17
    if 17 <= start.hour < 21:
        return 0.45
    return 0.30


def _slots(
    now: datetime = _NOW,
    *,
    count: int = 96,
    house_kw: float = _HOUSE_KW,
    evening_house_kw: float | None = None,
) -> list[PlannedSlot]:
    """Return quarter-hour slots from *now* with the issue's price shape."""
    slots: list[PlannedSlot] = []
    for index in range(count):
        start = now + index * _SLOT
        load_kw = (
            evening_house_kw
            if evening_house_kw is not None and 17 <= start.hour < 21
            else house_kw
        )
        slot = PlannedSlot(
            start=start,
            end=start + _SLOT,
            price=SlotPrice(import_price=_price(start), export_price=0.02),
        )
        slot.avg_house_consumption_kwh = load_kw * _SLOT_HOURS
        slot.estimated_net_consumption_kwh = slot.avg_house_consumption_kwh
        slots.append(slot)
    return slots


def _spec(
    free_import_kw: float = 2.5,
    *,
    price_per_kw: float = _PRICE_PER_KW,
    months: tuple[tuple[int, int], ...] = ((2026, 12),),
) -> CapacityTariffSpec:
    return CapacityTariffSpec(
        price_per_kw=price_per_kw,
        months=tuple(
            CapacityTariffMonth(key, None, free_import_kw, free_import_kw)
            for key in months
        ),
        zone=_TZ,
    )


def _solve(
    slots: list[PlannedSlot],
    spec: CapacityTariffSpec | None,
    *,
    now: datetime = _NOW,
    current_kwh: float = 0.0,
) -> list[PlannedSlot]:
    result = solve_milp(
        slots,
        now,
        current_kwh=current_kwh,
        usable_kwh=_USABLE_KWH,
        max_charge_per_slot=_MAX_CHARGE_KWH,
        max_discharge_per_slot=_MAX_CHARGE_KWH,
        charge_efficiency_pct=_CHARGE_EFF * 100.0,
        discharge_efficiency_pct=_DISCHARGE_EFF * 100.0,
        no_export=True,
        capacity_tariff=spec,
    )
    assert result is not None
    return result[0]


def _peak_kw(slots: list[PlannedSlot]) -> float:
    return max(slot.grid_import_kwh / _SLOT_HOURS for slot in slots)


def _energy_cost(slots: list[PlannedSlot]) -> float:
    return sum(slot.grid_import_kwh * slot.price.import_price for slot in slots)


def _input(**overrides: object) -> PlannerInput:
    """Return a quarter-hour winter day with an empty battery and the tariff on."""
    base = make_winter_day_input(
        now_iso="2024-01-15T00:00:00+01:00",
        battery_soc_pct=12.0,
        interval_minutes=15,
    )
    settings: dict[str, object] = {
        "capacity_tariff_enabled": True,
        "capacity_tariff_per_kw_year": 600.0,
        "capacity_tariff_min_billable_kw": 2.5,
        "capacity_tariff_margin_kw": 0.0,
    }
    settings.update(overrides)
    return replace(base, **settings)  # type: ignore[arg-type]


# --- resolving the tariff --------------------------------------------------


class TestResolve:
    def test_off_by_default(self) -> None:
        inp = make_winter_day_input()

        assert inp.capacity_tariff_enabled is False
        assert resolve_capacity_tariff(inp, _slots(), _NOW) is None

    @pytest.mark.parametrize("tariff", [0.0, -5.0, math.nan, math.inf])
    def test_a_tariff_that_prices_nothing_is_off(self, tariff: float) -> None:
        inp = _input(capacity_tariff_per_kw_year=tariff)

        assert resolve_capacity_tariff(inp, _slots(), _NOW) is None

    def test_without_a_future_slot_there_is_nothing_to_price(self) -> None:
        after = _NOW + timedelta(days=2)

        assert resolve_capacity_tariff(_input(), _slots(), after) is None

    def test_one_month_is_billed_a_twelfth_of_the_yearly_tariff(self) -> None:
        spec = resolve_capacity_tariff(_input(), _slots(), _NOW)

        assert spec is not None
        assert spec.price_per_kw == pytest.approx(50.0)
        assert [month.key for month in spec.months] == [(2026, 12)]

    def test_without_a_meter_peak_the_month_counts_from_the_minimum(self) -> None:
        spec = resolve_capacity_tariff(_input(), _slots(), _NOW)

        assert spec is not None
        month = spec.months[0]
        assert month.measured_peak_kw is None
        assert month.billable_peak_kw == pytest.approx(2.5)
        assert month.free_import_kw == pytest.approx(2.5)

    @pytest.mark.parametrize(
        ("measured", "billable"), [(1.8, 2.5), (2.5, 2.5), (4.5, 4.5), (5.7, 5.7)]
    )
    def test_a_peak_already_set_this_month_is_free_to_use(
        self, measured: float, billable: float
    ) -> None:
        inp = _input(capacity_tariff_month_peak_kw=measured)

        spec = resolve_capacity_tariff(inp, _slots(), _NOW)

        assert spec is not None
        assert spec.months[0].measured_peak_kw == pytest.approx(measured)
        assert spec.months[0].billable_peak_kw == pytest.approx(billable)

    def test_the_margin_lowers_the_free_level_and_never_below_zero(self) -> None:
        with_margin = resolve_capacity_tariff(
            _input(capacity_tariff_month_peak_kw=4.5, capacity_tariff_margin_kw=0.2),
            _slots(),
            _NOW,
        )
        swallowed = resolve_capacity_tariff(
            _input(capacity_tariff_min_billable_kw=0.1, capacity_tariff_margin_kw=0.5),
            _slots(),
            _NOW,
        )

        assert with_margin is not None and swallowed is not None
        assert with_margin.months[0].billable_peak_kw == pytest.approx(4.5)
        assert with_margin.months[0].free_import_kw == pytest.approx(4.3)
        assert swallowed.months[0].free_import_kw == pytest.approx(0.0)

    @pytest.mark.parametrize("reading", [-1.0, math.nan, math.inf])
    def test_an_unusable_meter_reading_is_no_reading(self, reading: float) -> None:
        inp = _input(capacity_tariff_month_peak_kw=reading)

        spec = resolve_capacity_tariff(inp, _slots(), _NOW)

        assert spec is not None
        assert spec.months[0].measured_peak_kw is None
        assert spec.months[0].billable_peak_kw == pytest.approx(2.5)

    def test_negative_settings_count_as_zero(self) -> None:
        inp = _input(
            capacity_tariff_min_billable_kw=-2.0, capacity_tariff_margin_kw=-1.0
        )

        spec = resolve_capacity_tariff(inp, _slots(), _NOW)

        assert spec is not None
        assert spec.months[0].free_import_kw == pytest.approx(0.0)

    def test_the_next_month_starts_again_at_the_minimum(self) -> None:
        """The meter's peak belongs to the running month only."""
        now = datetime(2026, 12, 31, 12, 0, tzinfo=_TZ)
        inp = _input(capacity_tariff_month_peak_kw=5.7)

        spec = resolve_capacity_tariff(inp, _slots(now), now)

        assert spec is not None
        assert [month.key for month in spec.months] == [(2026, 12), (2027, 1)]
        december, january = spec.months
        assert december.free_import_kw == pytest.approx(5.7)
        assert january.measured_peak_kw is None
        assert january.free_import_kw == pytest.approx(2.5)

    def test_months_are_counted_in_the_planners_time_zone(self) -> None:
        """23:30 UTC on 31 December is already January in Brussels."""
        utc = ZoneInfo("UTC")
        start = datetime(2026, 12, 31, 23, 30, tzinfo=utc)
        now = start.astimezone(_TZ)

        spec = resolve_capacity_tariff(_input(), _slots(start, count=2), now)

        assert spec is not None
        assert [month.key for month in spec.months] == [(2027, 1)]
        assert spec.month_key(start) == (2027, 1)


# --- pricing a plan --------------------------------------------------------


class TestCost:
    def test_import_up_to_the_free_level_costs_nothing(self) -> None:
        slots = _slots(count=4)
        for slot in slots:
            slot.grid_import_kwh = 2.5 * _SLOT_HOURS

        assert capacity_tariff_cost(slots, _spec(), _NOW) == pytest.approx(0.0)

    def test_a_higher_peak_is_priced_once_whatever_its_length(self) -> None:
        one_slot = _slots(count=8)
        many_slots = _slots(count=8)
        one_slot[2].grid_import_kwh = 5.4 * _SLOT_HOURS
        for slot in many_slots:
            slot.grid_import_kwh = 5.4 * _SLOT_HOURS

        expected = _PRICE_PER_KW * (5.4 - 2.5)
        assert capacity_tariff_cost(one_slot, _spec(), _NOW) == pytest.approx(expected)
        assert capacity_tariff_cost(many_slots, _spec(), _NOW) == pytest.approx(
            expected
        )

    def test_the_highest_slot_of_the_month_sets_the_cost(self) -> None:
        slots = _slots(count=8)
        slots[1].grid_import_kwh = 3.0 * _SLOT_HOURS
        slots[5].grid_import_kwh = 4.0 * _SLOT_HOURS

        usage = month_usage(slots, _spec(), _NOW)

        assert usage[(2026, 12)].planned_peak_kw == pytest.approx(4.0)
        assert usage[(2026, 12)].added_peak_kw == pytest.approx(1.5)

    def test_each_month_of_the_horizon_is_priced_on_its_own(self) -> None:
        now = datetime(2026, 12, 31, 23, 0, tzinfo=_TZ)
        slots = _slots(now, count=8)
        slots[0].grid_import_kwh = 3.5 * _SLOT_HOURS  # December
        slots[6].grid_import_kwh = 4.5 * _SLOT_HOURS  # January
        spec = _spec(months=((2026, 12), (2027, 1)))

        usage = month_usage(slots, spec, now)

        assert usage[(2026, 12)].added_peak_kw == pytest.approx(1.0)
        assert usage[(2027, 1)].added_peak_kw == pytest.approx(2.0)
        assert capacity_tariff_cost(slots, spec, now) == pytest.approx(
            _PRICE_PER_KW * 3.0
        )

    def test_import_within_the_rounding_of_the_flows_adds_nothing(self) -> None:
        """A plan held at the free level is published a few Wh above it."""
        slots = _slots(count=2)
        slots[0].grid_import_kwh = 2.5 * _SLOT_HOURS + 0.004

        usage = month_usage(slots, _spec(), _NOW)

        assert usage[(2026, 12)].added_peak_kw == pytest.approx(0.0)
        assert usage[(2026, 12)].planned_peak_kw == pytest.approx(2.516)
        slots[0].grid_import_kwh = 2.5 * _SLOT_HOURS + 0.02
        above = month_usage(slots, _spec(), _NOW)
        assert above[(2026, 12)].added_peak_kw == pytest.approx(0.08)

    def test_a_slot_that_has_ended_is_not_priced(self) -> None:
        slots = _slots(count=8)
        slots[0].grid_import_kwh = 9.0 * _SLOT_HOURS
        later = _NOW + _SLOT

        assert capacity_tariff_cost(slots, _spec(), later) == pytest.approx(0.0)
        assert capacity_tariff_cost(slots, _spec(), _NOW) > 0.0

    def test_without_a_clock_time_passed_slots_are_not_priced(self) -> None:
        slots = _slots(count=4)
        slots[0].grid_import_kwh = 9.0 * _SLOT_HOURS
        slots[0].recommendation = Recommendations.TimePassed.value

        assert capacity_tariff_cost(slots, _spec()) == pytest.approx(0.0)
        slots[0].recommendation = None
        assert capacity_tariff_cost(slots, _spec()) > 0.0

    def test_a_slot_outside_the_months_of_the_spec_is_left_out(self) -> None:
        slots = _slots(count=4)
        for slot in slots:
            slot.grid_import_kwh = 9.0 * _SLOT_HOURS

        usage = month_usage(slots, _spec(months=((2027, 6),)), _NOW)

        assert usage == {(2027, 6): MonthUsage()}

    def test_a_slot_without_a_width_is_left_out(self) -> None:
        slot = PlannedSlot(start=_NOW, end=_NOW, price=SlotPrice(0.1, 0.0))
        slot.grid_import_kwh = 5.0

        assert capacity_tariff_cost([slot], _spec()) == pytest.approx(0.0)

    def test_no_spec_no_cost(self) -> None:
        slots = _slots(count=4)
        slots[0].grid_import_kwh = 9.0

        assert capacity_tariff_cost(slots, None, _NOW) == pytest.approx(0.0)

    def test_the_score_gains_the_cost_and_the_money_total_does_not(self) -> None:
        slots = _slots(count=8)
        slots[3].grid_import_kwh = 4.5 * _SLOT_HOURS
        plain = score_plan(slots, CostWeights(), slot_duration_hours=_SLOT_HOURS)

        priced = score_plan(
            slots,
            CostWeights(capacity_tariff=_spec()),
            slot_duration_hours=_SLOT_HOURS,
        )

        expected = _PRICE_PER_KW * 2.0
        assert plain.capacity_tariff_cost == pytest.approx(0.0)
        assert priced.capacity_tariff_cost == pytest.approx(expected)
        assert priced.total_cost == pytest.approx(plain.total_cost)
        assert priced.score == pytest.approx(plain.score + expected)
        assert priced.total == pytest.approx(priced.score)

    def test_the_cost_is_not_discounted(self) -> None:
        """A peak late in the horizon is billed like one now."""
        slots = _slots(count=96)
        slots[-1].grid_import_kwh = 4.5 * _SLOT_HOURS
        weights = CostWeights(capacity_tariff=_spec(), time_discount_rate=0.9)
        plain = CostWeights(time_discount_rate=0.9)

        priced = score_plan(slots, weights, slot_duration_hours=_SLOT_HOURS, now=_NOW)
        base = score_plan(slots, plain, slot_duration_hours=_SLOT_HOURS, now=_NOW)

        assert priced.score - base.score == pytest.approx(_PRICE_PER_KW * 2.0)


class TestSummary:
    def test_off_has_no_record(self) -> None:
        assert summarize_capacity_tariff(None, _slots(count=2), _NOW) is None

    def test_the_record_names_every_month(self) -> None:
        now = datetime(2026, 12, 31, 23, 0, tzinfo=_TZ)
        slots = _slots(now, count=8)
        slots[0].grid_import_kwh = 6.0 * _SLOT_HOURS
        spec = CapacityTariffSpec(
            price_per_kw=4.0,
            months=(
                CapacityTariffMonth((2026, 12), 5.7, 5.7, 5.5),
                CapacityTariffMonth((2027, 1), None, 2.5, 2.3),
            ),
            zone=_TZ,
        )

        record = summarize_capacity_tariff(spec, slots, now)

        assert record == {
            "price_per_kw": pytest.approx(4.0),
            "cost": pytest.approx(2.0),
            "months": [
                {
                    "month": "2026-12",
                    "measured_peak_kw": pytest.approx(5.7),
                    "billable_peak_kw": pytest.approx(5.7),
                    "free_import_kw": pytest.approx(5.5),
                    "planned_peak_kw": pytest.approx(6.0),
                    "added_peak_kw": pytest.approx(0.5),
                    "cost": pytest.approx(2.0),
                },
                {
                    "month": "2027-01",
                    "measured_peak_kw": None,
                    "billable_peak_kw": pytest.approx(2.5),
                    "free_import_kw": pytest.approx(2.3),
                    "planned_peak_kw": pytest.approx(0.0),
                    "added_peak_kw": pytest.approx(0.0),
                    "cost": pytest.approx(0.0),
                },
            ],
        }


# --- the MILP --------------------------------------------------------------


class TestMilp:
    def test_without_the_tariff_the_plan_charges_in_the_cheapest_hours(self) -> None:
        """All of the charge in 02-04 needs well above 2.5 kW."""
        planned = _solve(_slots(), None)

        assert _peak_kw(planned) > _CHEAPEST_WINDOW_PEAK_KW

    def test_the_issues_example_charges_slower_and_keeps_the_peak(self) -> None:
        """Scenario B of issue #1535: a little more for energy, no higher peak."""
        fast = _solve(_slots(), None)
        slow = _solve(_slots(), _spec())

        assert _peak_kw(slow) == pytest.approx(2.5, abs=_PEAK_TOLERANCE_KW)
        assert capacity_tariff_cost(slow, _spec(), _NOW) == pytest.approx(0.0)
        assert sum(slot.batteries_charged_kwh for slot in slow) > 5.0
        added_energy_cost = _energy_cost(slow) - _energy_cost(fast)
        assert 0.0 < added_energy_cost < 0.5
        assert capacity_tariff_cost(fast, _spec(), _NOW) > 8.0

    def test_a_peak_already_set_this_month_is_used_in_full(self) -> None:
        planned = _solve(_slots(), _spec(5.4))

        assert _CHEAPEST_WINDOW_PEAK_KW < _peak_kw(planned) <= 5.4 + _PEAK_TOLERANCE_KW
        assert capacity_tariff_cost(planned, _spec(5.4), _NOW) == pytest.approx(0.0)

    def test_the_peak_is_raised_when_that_pays_for_the_tariff(self) -> None:
        """A tariff of almost nothing leaves the cheapest plan in place."""
        cheap = _spec(price_per_kw=0.001)

        planned = _solve(_slots(), cheap)

        assert _peak_kw(planned) > _CHEAPEST_WINDOW_PEAK_KW
        assert capacity_tariff_cost(planned, cheap, _NOW) > 0.0

    def test_the_battery_is_discharged_through_a_forecast_load_peak(self) -> None:
        """An evening load above the free level is covered from the battery."""
        slots = _slots(evening_house_kw=4.0)

        planned = _solve(slots, _spec(), current_kwh=_USABLE_KWH)

        evening = [slot for slot in planned if 17 <= slot.start.hour < 21]
        assert _peak_kw(planned) <= 2.5 + _PEAK_TOLERANCE_KW
        assert all(slot.batteries_discharged_kwh > 0.1 for slot in evening)

    def test_a_load_peak_the_battery_cannot_cover_stays_feasible(self) -> None:
        slots = _slots(house_kw=6.0)

        planned = _solve(slots, _spec())

        assert _peak_kw(planned) >= 6.0 - 0.005
        assert capacity_tariff_cost(planned, _spec(), _NOW) > 0.0

    def test_each_month_keeps_its_own_peak(self) -> None:
        """December may use its 5.4 kW, January starts again at 2.5 kW."""
        now = datetime(2026, 12, 31, 0, 0, tzinfo=_TZ)
        slots = _slots(now, count=192)
        spec = CapacityTariffSpec(
            price_per_kw=_PRICE_PER_KW,
            months=(
                CapacityTariffMonth((2026, 12), 5.4, 5.4, 5.4),
                CapacityTariffMonth((2027, 1), None, 2.5, 2.5),
            ),
            zone=_TZ,
        )

        planned = _solve(slots, spec, now=now)

        usage = month_usage(planned, spec, now)
        december_peak_kw = usage[(2026, 12)].planned_peak_kw
        assert _CHEAPEST_WINDOW_PEAK_KW < december_peak_kw <= 5.4 + _PEAK_TOLERANCE_KW
        assert usage[(2027, 1)].planned_peak_kw <= 2.5 + _PEAK_TOLERANCE_KW
        assert capacity_tariff_cost(planned, spec, now) == pytest.approx(0.0)

    def test_energy_balance_and_soc_bounds_hold_with_the_tariff(self) -> None:
        planned = _solve(_slots(evening_house_kw=4.0), _spec(), current_kwh=3.0)

        stored = 3.0
        for slot in planned:
            supply = slot.grid_import_kwh + slot.batteries_discharged_kwh * (
                _DISCHARGE_EFF
            )
            demand = (
                slot.avg_house_consumption_kwh
                + slot.batteries_charged_kwh / _CHARGE_EFF
                + slot.grid_export_kwh
            )
            assert supply == pytest.approx(demand, abs=2e-3)
            stored += slot.batteries_charged_kwh - slot.batteries_discharged_kwh
            assert -2e-3 <= stored <= _USABLE_KWH + 2e-3

    def test_a_spec_for_other_months_adds_nothing_to_the_model(self) -> None:
        other = _spec(months=((2027, 6),))

        assert capacity_tariff_rows(other, _slots(count=4), [0, 1, 2, 3]) is None
        planned = _solve(_slots(), other)
        assert _peak_kw(planned) > _CHEAPEST_WINDOW_PEAK_KW


class TestRows:
    def test_no_spec_declares_no_block_and_no_row(self) -> None:
        layout = build_milp_column_layout(2, 0, fuse_active=False)
        a_ub = np.zeros((1, layout.column_count))
        b_ub = np.zeros(1)
        c_obj = np.zeros(layout.column_count)

        assert capacity_tariff_rows(None, _slots(count=2), [0, 1]) is None
        assert capacity_tariff_column_count(None) == 0
        assert not layout.has(CAPACITY_PEAK_BLOCK)
        price_capacity_peak(c_obj, layout, None)
        a_out, b_out = add_capacity_tariff_rows(a_ub, b_ub, None, column_layout=layout)
        assert a_out is a_ub and b_out is b_ub
        assert not c_obj.any()

    def test_one_column_per_month_and_one_row_per_slot(self) -> None:
        now = datetime(2026, 12, 31, 23, 30, tzinfo=_TZ)
        slots = _slots(now, count=4)
        spec = CapacityTariffSpec(
            price_per_kw=4.0,
            months=(
                CapacityTariffMonth((2026, 12), 5.0, 5.0, 4.8),
                CapacityTariffMonth((2027, 1), None, 2.5, 2.3),
            ),
            zone=_TZ,
        )

        rows = capacity_tariff_rows(spec, slots, [0, 1, 2, 3])

        assert rows is not None
        assert rows.slot_month == (0, 0, 1, 1)
        assert rows.slot_hours == pytest.approx((0.25, 0.25, 0.25, 0.25))
        assert rows.slot_free_kw == pytest.approx((4.8, 4.8, 2.3, 2.3))
        assert capacity_tariff_column_count(rows) == 2

        layout = build_milp_column_layout(
            4, 0, fuse_active=False, capacity_tariff=capacity_tariff_column_count(rows)
        )
        peak = layout.offset(CAPACITY_PEAK_BLOCK)
        grid_import = layout.offset("grid_import")
        assert layout.width(CAPACITY_PEAK_BLOCK) == 2
        c_obj = np.zeros(layout.column_count)
        price_capacity_peak(c_obj, layout, rows)
        assert c_obj[peak : peak + 2].tolist() == pytest.approx([4.0, 4.0])
        assert c_obj.sum() == pytest.approx(8.0)

        a_ub, b_ub = add_capacity_tariff_rows(
            np.zeros((1, layout.column_count)),
            np.zeros(1),
            rows,
            column_layout=layout,
        )
        assert a_ub.shape == (5, layout.column_count)
        # gi[1] − 0.25·x[0] ≤ 4.8·0.25
        assert a_ub[2, grid_import + 1] == pytest.approx(1.0)
        assert a_ub[2, peak] == pytest.approx(-0.25)
        assert a_ub[2, peak + 1] == pytest.approx(0.0)
        assert b_ub[2] == pytest.approx(1.2)
        # gi[3] − 0.25·x[1] ≤ 2.3·0.25
        assert a_ub[4, grid_import + 3] == pytest.approx(1.0)
        assert a_ub[4, peak + 1] == pytest.approx(-0.25)
        assert b_ub[4] == pytest.approx(0.575)
        assert np.count_nonzero(a_ub[1:]) == 8


# --- the whole planner -----------------------------------------------------


class TestPlannerRun:
    def test_off_the_output_carries_no_record_and_no_cost(self) -> None:
        output = run_planner(replace(_input(), capacity_tariff_enabled=False))

        assert output.capacity_tariff is None
        assert output.explanation is not None
        assert output.explanation.capacity_tariff is None
        assert output.explanation.as_dict()["capacity_tariff"] is None
        assert output.plan_cost is not None
        assert output.plan_cost.capacity_tariff_cost == pytest.approx(0.0)

    def test_on_the_plan_keeps_the_peak_it_would_otherwise_raise(self) -> None:
        off = run_planner(replace(_input(), capacity_tariff_enabled=False))
        on = run_planner(_input())

        assert on.winner_name == CANDIDATE_MILP
        assert _peak_kw(off.slots) > 4.0
        assert _peak_kw(on.slots) <= 2.5 + _PEAK_TOLERANCE_KW
        record = on.capacity_tariff
        assert record is not None
        assert record["price_per_kw"] == pytest.approx(50.0)
        assert record["cost"] == pytest.approx(0.0)
        assert record["months"][0]["month"] == "2024-01"
        assert record["months"][0]["planned_peak_kw"] <= 2.5 + _PEAK_TOLERANCE_KW
        assert on.explanation is not None
        assert on.explanation.as_dict()["capacity_tariff"] == record

    def test_the_published_cost_is_the_winners_cost(self) -> None:
        """Spec invariant: ``winner.score == output.plan_cost.score``."""
        output = run_planner(_input(capacity_tariff_min_billable_kw=0.3))

        assert output.plan_cost is not None and output.candidates is not None
        winner = next(c for c in output.candidates if c.name == output.winner_name)
        assert winner._cost is not None
        assert winner._cost.score == pytest.approx(output.plan_cost.score)
        assert winner.slots == output.slots
        cost = output.plan_cost
        assert cost.capacity_tariff_cost > 0.0
        assert output.capacity_tariff is not None
        assert output.capacity_tariff["cost"] == pytest.approx(
            cost.capacity_tariff_cost, abs=1e-3
        )
        assert cost.total_cost == pytest.approx(
            cost.import_cost - cost.export_revenue + cost.cycle_cost
        )
        assert cost.score == pytest.approx(
            cost.total_cost
            + cost.soc_penalty
            + cost.grid_limit_penalty
            + cost.terminal_soc_value
            + cost.battery_target_penalty
            + cost.load_reserve_penalty
            + cost.charge_timing_bias
            + cost.capacity_tariff_cost
        )

    def test_every_candidate_is_priced_with_the_same_tariff(self) -> None:
        output = run_planner(_input(capacity_tariff_min_billable_kw=0.3))

        assert output.candidates is not None
        for candidate in output.candidates:
            assert candidate._cost is not None
            spec = resolve_capacity_tariff(
                _input(capacity_tariff_min_billable_kw=0.3),
                candidate.slots,
                datetime.fromisoformat("2024-01-15T00:00:00+01:00"),
            )
            assert candidate._cost.capacity_tariff_cost == pytest.approx(
                capacity_tariff_cost(candidate.slots, spec), abs=1e-6
            )

    def test_the_planner_input_carries_the_settings_and_the_meter_peak(self) -> None:
        """The record's data comes from the real producer chain (issue #1398)."""
        cfg = SensorConfig()
        cfg.recommendation_interval_minutes = 15
        cfg.recommendation_interval_length = 24
        cfg.capacity_tariff_enabled = True
        cfg.capacity_tariff_per_kw_year = 53.0
        cfg.capacity_tariff_min_billable_kw = 2.5
        cfg.capacity_tariff_margin_kw = 0.2
        live = LiveState(
            huawei_batteries_soc_pct=50.0,
            huawei_batteries_rated_capacity_wh=15000,
            huawei_batteries_end_of_discharge_soc_pct=10.0,
            huawei_batteries_charging_cutoff_capacity_pct=100.0,
        )

        inp = build_planner_input(
            cfg=cfg,
            live=live,
            hourly_recommendations=[],
            previous_winner_name=None,
            previous_winner_score=0.0,
            capacity_tariff_month_peak_kw=4.5,
        )
        output = run_planner(inp)

        assert inp.capacity_tariff_enabled is True
        assert inp.capacity_tariff_per_kw_year == pytest.approx(53.0)
        assert inp.capacity_tariff_min_billable_kw == pytest.approx(2.5)
        assert inp.capacity_tariff_margin_kw == pytest.approx(0.2)
        assert inp.capacity_tariff_month_peak_kw == pytest.approx(4.5)
        record = output.capacity_tariff
        assert record is not None
        assert record["price_per_kw"] == pytest.approx(53.0 / 12, abs=1e-4)
        month = record["months"][0]
        assert month["measured_peak_kw"] == pytest.approx(4.5)
        assert month["billable_peak_kw"] == pytest.approx(4.5)
        assert month["free_import_kw"] == pytest.approx(4.3)

    def test_planner_input_defaults_leave_the_tariff_off(self) -> None:
        inp = build_planner_input(
            cfg=SensorConfig(),
            live=LiveState(),
            hourly_recommendations=[],
            previous_winner_name=None,
            previous_winner_score=0.0,
        )

        assert inp.capacity_tariff_enabled is False
        assert inp.capacity_tariff_month_peak_kw is None


# --- code moved for the file-size limit ------------------------------------


def test_fixed_ev_net_load_splits_demand_and_pv_surplus() -> None:
    slots = _slots(count=3)
    slots[0].solcast_pv_estimate_kwh = 0.5
    slots[1].ev_planned_load_kwh = 1.0

    net_load, pv_avail, base_load = fixed_ev_net_load(slots, [0, 1, 2])

    assert net_load.tolist() == pytest.approx([-0.4, 1.1, 0.1])
    assert pv_avail.tolist() == pytest.approx([0.4, 0.0, 0.0])
    assert base_load.tolist() == pytest.approx([0.0, 1.1, 0.1])


class TestMilpViolationWarning:
    def test_only_a_winning_milp_plan_with_violations_warns(self) -> None:
        violations = {"has_violations": True, "total_violation_kwh": 0.5}

        assert milp_violation_warning("passive", violations) is None
        assert milp_violation_warning(CANDIDATE_MILP, None) is None
        assert milp_violation_warning(CANDIDATE_MILP, {"has_violations": False}) is None
        assert milp_violation_warning(CANDIDATE_MILP, {"has_violations": True}) is None

    def test_the_warning_names_each_penalty_used(self) -> None:
        soc = milp_violation_warning(
            CANDIDATE_MILP, {"has_violations": True, "total_violation_kwh": 0.5}
        )
        both = milp_violation_warning(
            CANDIDATE_MILP,
            {
                "has_violations": True,
                "total_violation_kwh": 0.5,
                "total_fuse_violation_kwh": 0.25,
            },
        )

        assert soc is not None and "SoC penalty=0.5000 kWh" in soc
        assert "fuse excess" not in soc
        assert both is not None
        assert "SoC penalty=0.5000 kWh, fuse excess=0.2500 kWh" in both
