"""The terminal-SoC term takes the time discount of the horizon end (issue #1542).

Slot costs are weighed by ``time_discount_rate ** hours_ahead``.  The term
values the energy left at the end of the last slot, so it takes that point's
weight, ``d^T``.  At full weight a purchase late in the horizon was discounted
and its end value was not: the plan bought energy at a price above ``V`` only
to end full, and late in the horizon it kept energy that saved more than ``V``.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.hsem.models.planned_slot import PlannedSlot
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.planner_output import PlannerOutput
from custom_components.hsem.models.price_point import PricePoint
from custom_components.hsem.models.solcast_slot import SolcastSlot
from custom_components.hsem.planner.candidate_generator import CANDIDATE_MILP
from custom_components.hsem.planner.cost_function import CostWeights, score_plan
from custom_components.hsem.planner.cost_helpers import terminal_discount_factor
from custom_components.hsem.planner.engine_core import run_planner
from custom_components.hsem.planner.milp_optimizer import is_scipy_available, solve_milp
from custom_components.hsem.utils.prices import SlotPrice
from tests.planner.fixtures import make_winter_day_input

_TZ = ZoneInfo("Europe/Stockholm")
_NOW = datetime(2026, 12, 21, 19, 0, tzinfo=_TZ)
_RATE = 0.995
_ETA = 0.98
_HOURS = 30
#: End value per stored kWh: an overnight recharge at 2.985.
_V = 2.985 / _ETA
_USABLE_KWH = 5.0
_MAX_PER_SLOT = 1.25

pytestmark = pytest.mark.skipif(
    not is_scipy_available(), reason="scipy is required for the MILP"
)


def _slots(
    prices: list[float],
    *,
    load_kwh: dict[int, float] | None = None,
) -> list[PlannedSlot]:
    """Return one hourly no-PV slot per price, the first starting at ``_NOW``."""
    out: list[PlannedSlot] = []
    for hour, price in enumerate(prices):
        start = _NOW + timedelta(hours=hour)
        slot = PlannedSlot(
            start=start,
            end=start + timedelta(hours=1),
            price=SlotPrice(import_price=price, export_price=0.0),
        )
        load = (load_kwh or {}).get(hour, 0.0)
        slot.avg_house_consumption_kwh = load
        slot.estimated_net_consumption_kwh = load
        out.append(slot)
    return out


def _solve(
    slots: list[PlannedSlot],
    *,
    current_kwh: float,
    rate: float = _RATE,
) -> list[PlannedSlot]:
    """Solve *slots* with the end value ``_V`` and return the planned slots."""
    result = solve_milp(
        slots,
        _NOW,
        current_kwh=current_kwh,
        usable_kwh=_USABLE_KWH,
        max_charge_per_slot=_MAX_PER_SLOT,
        max_discharge_per_slot=_MAX_PER_SLOT,
        charge_efficiency_pct=_ETA * 100.0,
        discharge_efficiency_pct=_ETA * 100.0,
        cycle_cost_per_kwh=0.0,
        time_discount_rate=rate,
        replacement_price_per_kwh=_V,
        no_export=True,
    )
    assert result is not None
    return result[0]


class TestTerminalDiscountFactor:
    """``terminal_discount_factor`` is ``d^T`` for the end of the last slot."""

    def test_is_the_discount_of_the_horizon_end(self) -> None:
        slots = _slots([1.0] * _HOURS)

        assert terminal_discount_factor(slots, _NOW, _RATE) == pytest.approx(
            _RATE**_HOURS
        )

    def test_reads_the_latest_end_whatever_the_order(self) -> None:
        slots = _slots([1.0] * _HOURS)

        assert terminal_discount_factor(slots[::-1], _NOW, _RATE) == pytest.approx(
            _RATE**_HOURS
        )

    def test_counts_from_now_inside_the_horizon(self) -> None:
        slots = _slots([1.0] * _HOURS)
        later = _NOW + timedelta(hours=12, minutes=30)

        assert terminal_discount_factor(slots, later, _RATE) == pytest.approx(
            _RATE**17.5
        )

    @pytest.mark.parametrize("rate", [1.0, 1.0 - 1e-12, 1.2])
    def test_is_one_without_a_discount(self, rate: float) -> None:
        assert terminal_discount_factor(
            _slots([1.0] * _HOURS), _NOW, rate
        ) == pytest.approx(1.0)

    def test_is_one_without_a_clock_or_slots(self) -> None:
        assert terminal_discount_factor(
            _slots([1.0] * _HOURS), None, _RATE
        ) == pytest.approx(1.0)
        assert terminal_discount_factor([], _NOW, _RATE) == pytest.approx(1.0)

    def test_is_one_once_the_horizon_has_ended(self) -> None:
        slots = _slots([1.0] * 2)

        assert terminal_discount_factor(
            slots, _NOW + timedelta(hours=5), _RATE
        ) == pytest.approx(1.0)


class TestScorePlanWeighsTheEndValue:
    """``score_plan`` reports the term as it enters the score."""

    @staticmethod
    def _plan() -> list[PlannedSlot]:
        slots = _slots([3.3] * _HOURS)
        slots[28].batteries_charged_kwh = 2.0
        slots[28].grid_import_kwh = 2.0 / _ETA
        return slots

    def test_the_term_takes_the_horizon_end_discount(self) -> None:
        breakdown = score_plan(
            self._plan(),
            CostWeights(cycle_cost_per_kwh=0.0, time_discount_rate=_RATE),
            now=_NOW,
            initial_battery_kwh=0.0,
            replacement_price_per_kwh=_V,
        )

        assert breakdown.terminal_soc_value == pytest.approx(
            -2.0 * _V * _RATE**_HOURS, abs=1e-6
        )

    def test_a_purchase_above_the_end_value_raises_the_score(self) -> None:
        """3.3 per kWh bought is 3.37 per kWh stored, above ``V`` = 3.05."""
        weights = CostWeights(cycle_cost_per_kwh=0.0, time_discount_rate=_RATE)
        bought, idle = (
            score_plan(
                slots,
                weights,
                now=_NOW,
                initial_battery_kwh=0.0,
                replacement_price_per_kwh=_V,
            )
            for slots in (self._plan(), _slots([3.3] * _HOURS))
        )

        assert bought.score > idle.score

    @pytest.mark.parametrize("now", [None, _NOW])
    def test_without_a_discount_the_term_is_at_full_weight(
        self, now: datetime | None
    ) -> None:
        breakdown = score_plan(
            self._plan(),
            CostWeights(
                cycle_cost_per_kwh=0.0,
                time_discount_rate=_RATE if now is None else 1.0,
            ),
            now=now,
            initial_battery_kwh=0.0,
            replacement_price_per_kwh=_V,
        )

        assert breakdown.terminal_soc_value == pytest.approx(-2.0 * _V, abs=1e-6)


class TestMilpDoesNotBuyToEndFull:
    """A late purchase pays for the end state only below ``V``."""

    def test_no_purchase_above_the_end_value(self) -> None:
        """Flat 3.3: a stored kWh costs 3.37, and is worth 3.05 at the end."""
        planned = _solve(_slots([3.3] * _HOURS), current_kwh=0.0)

        assert sum(s.batteries_charged_kwh for s in planned) == pytest.approx(
            0.0, abs=1e-3
        )

    def test_a_purchase_below_the_end_value_is_still_planned(self) -> None:
        """The last four hours at 2.5: a stored kWh costs 2.55, below ``V``."""
        prices = [3.3] * (_HOURS - 4) + [2.5] * 4
        planned = _solve(_slots(prices), current_kwh=0.0)

        charged = sum(s.batteries_charged_kwh for s in planned[-4:])
        assert charged == pytest.approx(_USABLE_KWH, abs=1e-2)

    def test_a_cheap_slot_for_a_later_peak_is_still_used(self) -> None:
        """Buy at 1.0, use at 4.0: decided on cash, the end energy is unchanged."""
        prices = [3.3] * _HOURS
        prices[5] = prices[6] = 1.0
        load = {hour: 1.0 for hour in range(10, 16)}
        for hour in load:
            prices[hour] = 4.0
        planned = _solve(_slots(prices, load_kwh=load), current_kwh=0.0)

        assert sum(s.batteries_charged_kwh for s in planned[5:7]) > 2.0
        assert sum(s.batteries_discharged_kwh for s in planned[10:16]) > 2.0
        assert sum(s.batteries_charged_kwh for s in planned[16:]) == pytest.approx(
            0.0, abs=1e-3
        )

    def test_without_a_discount_the_plan_never_bought(self) -> None:
        planned = _solve(_slots([3.3] * _HOURS), current_kwh=0.0, rate=1.0)

        assert sum(s.batteries_charged_kwh for s in planned) == pytest.approx(
            0.0, abs=1e-3
        )


class TestMilpUsesStoredEnergyLateInTheHorizon:
    """Energy that saves more than ``V`` is used, however late."""

    def test_a_late_load_is_covered_from_the_battery(self) -> None:
        """Load in hours 20-29 at 3.3: a stored kWh saves 3.23, above ``V``."""
        load = {hour: 1.0 for hour in range(20, _HOURS)}
        planned = _solve(_slots([3.3] * _HOURS, load_kwh=load), current_kwh=_USABLE_KWH)

        discharged = sum(s.batteries_discharged_kwh for s in planned)
        assert discharged == pytest.approx(_USABLE_KWH, abs=1e-2)

    def test_energy_worth_more_at_the_end_is_kept(self) -> None:
        """Load at 2.5: a stored kWh saves 2.45 now and is worth 3.05 later."""
        load = {hour: 1.0 for hour in range(26, _HOURS)}
        planned = _solve(_slots([2.5] * _HOURS, load_kwh=load), current_kwh=_USABLE_KWH)

        assert sum(s.batteries_discharged_kwh for s in planned) == pytest.approx(
            0.0, abs=1e-3
        )


#: Hourly import prices shaped like the cycle reported in issue #1542: a
#: night at about 2.98 on the last day, and a last evening at 3.2-3.9.
_TODAY = [3.20, 3.15, 3.12, 3.10, 3.10, 3.20, 3.52, 3.73, 3.92, 3.83, 3.92, 3.88] + [
    3.81,
    4.01,
    4.02,
    4.03,
    4.02,
    4.01,
    4.01,
    3.93,
    3.65,
    3.39,
    3.15,
    3.19,
]
_TOMORROW = [2.96, 2.96, 2.95, 2.99, 3.00, 3.05, 3.25, 3.50, 3.67, 3.56, 3.40, 3.34] + [
    3.34,
    3.45,
    3.56,
    3.74,
    3.78,
    3.86,
    3.89,
    3.85,
    3.73,
    3.55,
    3.44,
    3.19,
]


def _reported_input(rate: float = _RATE) -> PlannerInput:
    """Return a no-PV winter input at 19:00 with prices to the next midnight."""
    return replace(
        make_winter_day_input(
            now_iso="2026-12-21T19:00:00+01:00",
            battery_soc_pct=10.0,
            battery_rated_capacity_kwh=5.0,
            battery_max_charge_power_w=2500.0,
            interval_length_hours=48,
        ),
        battery_purchase_price=0.0,
        price_points=[
            PricePoint(
                hour=hour, import_price=price, export_price=0.6 * price, day_offset=day
            )
            for day, prices in enumerate((_TODAY, _TOMORROW))
            for hour, price in enumerate(prices)
        ],
        solcast_slots=[
            SolcastSlot(hour=hour, pv_estimate=0.0, day_offset=day)
            for day in (0, 1)
            for hour in range(24)
        ],
        time_discount_rate=rate,
    )


def _charged_after_last_discharge(output: PlannerOutput) -> float:
    """Return the kWh stored after the plan's last discharge."""
    last = max(
        (i for i, s in enumerate(output.slots) if s.batteries_discharged_kwh > 1e-3),
        default=-1,
    )
    return sum(s.batteries_charged_kwh for s in output.slots[last + 1 :])


class TestPlannerRun:
    """``run_planner`` on the reported shape: prices end at midnight tomorrow."""

    def test_no_grid_charge_after_the_last_discharge(self) -> None:
        output = run_planner(_reported_input())

        assert output.winner_name == CANDIDATE_MILP
        assert _charged_after_last_discharge(output) == pytest.approx(0.0, abs=1e-3)
        assert output.battery_soc_at_end == pytest.approx(10.0, abs=0.5)

    def test_the_plan_is_the_one_without_a_discount_at_the_horizon_end(self) -> None:
        """The discount no longer decides what the battery holds at the end."""
        discounted = run_planner(_reported_input())
        plain = run_planner(_reported_input(rate=1.0))

        assert discounted.battery_soc_at_end == pytest.approx(
            plain.battery_soc_at_end, abs=0.5
        )

    def test_the_published_cost_is_the_winners_cost(self) -> None:
        """Spec invariant: ``winner.score == output.plan_cost.score``."""
        output = run_planner(_reported_input())

        assert output.plan_cost is not None and output.candidates is not None
        winner = next(c for c in output.candidates if c.name == output.winner_name)
        assert winner._cost is not None
        assert winner._cost.score == pytest.approx(output.plan_cost.score)
        assert winner.slots == output.slots
