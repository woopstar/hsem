"""Grid-funded charge is planned within the Huawei grid charge maximum power (#1500)."""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.hsem.coordinator_builder import build_planner_input
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.planned_slot import PlannedSlot
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.planner import run_planner
from custom_components.hsem.planner.milp._bounds import build_bounds
from custom_components.hsem.planner.milp._grid_charge_power import (
    charge_upper_bounds,
    grid_charge_limit_per_slot_kwh,
)
from custom_components.hsem.planner.milp._layout import (
    Bound,
    build_milp_column_layout,
)
from custom_components.hsem.planner.milp_optimizer import solve_milp
from custom_components.hsem.utils.prices import SlotPrice
from tests.planner.fixtures import make_winter_day_input

_TZ = ZoneInfo("Europe/Copenhagen")
_NOW = datetime(2024, 6, 15, 0, 0, tzinfo=_TZ)
_CHARGE_EFF = 0.97
_LIMIT_KWH = 0.5
_TOLERANCE_KWH = 2e-3


def _slots(pv_by_hour: dict[int, float] | None = None) -> list[PlannedSlot]:
    """Two cheap hours, expensive evening hours, optional PV surplus."""
    pv_by_hour = pv_by_hour or {}
    slots: list[PlannedSlot] = []
    for hour in range(24):
        price = 0.05 if hour < 2 else 3.0 if 17 <= hour <= 21 else 0.5
        start = datetime(2024, 6, 15, hour, 0, tzinfo=_TZ)
        slot = PlannedSlot(
            start=start,
            end=start + timedelta(hours=1),
            price=SlotPrice(import_price=price, export_price=round(price * 0.2, 4)),
        )
        slot.avg_house_consumption_kwh = 1.5 if 17 <= hour <= 21 else 0.3
        slot.solcast_pv_estimate_kwh = pv_by_hour.get(hour, 0.0)
        slot.estimated_net_consumption_kwh = (
            slot.avg_house_consumption_kwh - slot.solcast_pv_estimate_kwh
        )
        slots.append(slot)
    return slots


def _solve(
    slots: list[PlannedSlot], limit_kwh: float | None = _LIMIT_KWH
) -> list[PlannedSlot]:
    result = solve_milp(
        slots,
        _NOW,
        current_kwh=0.0,
        usable_kwh=9.0,
        max_charge_per_slot=3.0,
        max_discharge_per_slot=None,
        no_export=True,
        grid_charge_limit_kwh=limit_kwh,
    )
    assert result is not None
    return result[0]


def _pv_funded_charge_kwh(slot: PlannedSlot) -> float:
    surplus = slot.solcast_pv_estimate_kwh - slot.avg_house_consumption_kwh
    return max(surplus, 0.0) * _CHARGE_EFF


def test_without_a_limit_the_cheap_hours_charge_at_full_power() -> None:
    planned = _solve(_slots(), limit_kwh=None)

    assert max(slot.batteries_charged_kwh for slot in planned[:2]) > 2.0


def test_grid_charge_stays_within_the_limit_of_each_slot() -> None:
    planned = _solve(_slots())

    assert sum(slot.batteries_charged_kwh for slot in planned) > _LIMIT_KWH
    for slot in planned:
        assert slot.batteries_charged_kwh <= _LIMIT_KWH + _TOLERANCE_KWH


def test_a_limited_plan_spreads_the_charge_over_more_slots() -> None:
    unlimited = _solve(_slots(), limit_kwh=None)
    limited = _solve(_slots())

    def charge_slots(plan: list[PlannedSlot]) -> int:
        return sum(1 for slot in plan if slot.batteries_charged_kwh > _TOLERANCE_KWH)

    assert charge_slots(limited) > charge_slots(unlimited)


def test_pv_still_charges_at_full_power() -> None:
    slots = _slots({hour: 2.5 for hour in range(9, 15)})
    planned = _solve(slots)

    assert max(slot.batteries_charged_kwh for slot in planned) > 2.0
    for slot in planned:
        ceiling = min(3.0, _pv_funded_charge_kwh(slot) + _LIMIT_KWH)
        assert slot.batteries_charged_kwh <= ceiling + _TOLERANCE_KWH


@pytest.mark.parametrize(
    ("limit_w", "expected"),
    [
        (None, None),
        (math.nan, None),
        (math.inf, None),
        (0.0, None),
        (-100.0, None),
        (5000.0, None),
        (7000.0, None),
        (2000.0, 2.0 * _CHARGE_EFF),
    ],
)
def test_limit_per_slot(limit_w: float | None, expected: float | None) -> None:
    inp = replace(make_winter_day_input(), battery_max_grid_charge_power_w=limit_w)

    limit = grid_charge_limit_per_slot_kwh(inp)

    if expected is None:
        assert limit is None
    else:
        assert limit == pytest.approx(expected)


def test_limit_per_slot_follows_the_slot_length() -> None:
    inp = replace(
        make_winter_day_input(interval_minutes=15),
        battery_max_grid_charge_power_w=2000.0,
    )

    assert grid_charge_limit_per_slot_kwh(inp) == pytest.approx(0.5 * _CHARGE_EFF)


def test_charge_upper_bounds() -> None:
    assert charge_upper_bounds(
        2,
        max_charge_per_slot=3.0,
        pv_avail=[0.0, 1.0],
        charge_eff=0.5,
        grid_charge_limit_kwh=None,
    ) == pytest.approx([3.0, 3.0])
    assert charge_upper_bounds(
        3,
        max_charge_per_slot=3.0,
        pv_avail=[0.0, 1.0, 10.0],
        charge_eff=0.5,
        grid_charge_limit_kwh=0.4,
    ) == pytest.approx([0.4, 0.9, 3.0])


def test_bounds_take_the_per_slot_ceiling() -> None:
    import numpy as np

    layout = build_milp_column_layout(2, 0, fuse_active=False)

    def bounds(charge_ub: list[float] | None) -> list[Bound]:
        return build_bounds(
            m=2,
            column_layout=layout,
            active_evs=[],
            session_ev_indices=[],
            session_dc_by_ev={},
            available_slot_hours=np.full(2, 1.0),
            slot_hours=1.0,
            pv_avail=np.zeros(2),
            max_charge_per_slot=3.0,
            max_dis=3.0,
            ed_ub_per_slot=[3.0, 3.0],
            grid_import_ub_per_slot=np.full(2, 5.0),
            grid_export_ub_per_slot=np.full(2, 5.0),
            current_kwh=1.0,
            usable_kwh=9.0,
            no_export=True,
            reserve_active=False,
            fuse_active=False,
            charge_ub_per_slot=charge_ub,
        )

    charge = layout.offset("battery_charge")
    assert bounds(None)[charge : charge + 2] == [(0.0, 3.0), (0.0, 3.0)]
    assert bounds([0.4, 0.9])[charge : charge + 2] == [(0.0, 0.4), (0.0, 0.9)]


def test_full_planner_run_respects_the_limit() -> None:
    base = make_winter_day_input(battery_soc_pct=12.0)
    unlimited = run_planner(base)
    limited = run_planner(replace(base, battery_max_grid_charge_power_w=1000.0))

    assert limited.plan_cost is not None
    assert math.isfinite(limited.plan_cost.score)
    assert max(slot.batteries_charged_kwh for slot in unlimited.slots[:6]) > 3.0
    night = limited.slots[:6]
    assert sum(slot.batteries_charged_kwh for slot in night) > 1.0
    for slot in night:
        assert slot.batteries_charged_kwh <= 1.0 * _CHARGE_EFF + _TOLERANCE_KWH


def test_planner_input_carries_the_limit() -> None:
    live = LiveState(
        huawei_batteries_soc_pct=20.0,
        huawei_batteries_rated_capacity_wh=10000,
        huawei_batteries_end_of_discharge_soc_pct=10.0,
        huawei_batteries_charging_cutoff_capacity_pct=100.0,
        huawei_batteries_grid_charge_setting_w=2000.0,
    )
    cfg = SensorConfig()
    cfg.recommendation_interval_minutes = 60
    cfg.recommendation_interval_length = 24

    inp = build_planner_input(
        cfg=cfg,
        live=live,
        hourly_recommendations=[],
        previous_winner_name=None,
        previous_winner_score=0.0,
    )

    assert inp.battery_max_grid_charge_power_w == pytest.approx(2000.0)
