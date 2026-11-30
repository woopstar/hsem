"""Grid-funded charge stops at the Huawei grid charge cutoff SoC (issue #1496)."""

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
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.planner.engine_core import run_planner
from custom_components.hsem.planner.milp._grid_charge_cutoff import (
    add_grid_charge_cutoff_rows,
    grid_charge_cutoff_kwh,
    mark_above_cutoff_mode_binary,
)
from custom_components.hsem.planner.milp._layout import (
    ABOVE_CUTOFF_KWH_BLOCK,
    ABOVE_CUTOFF_MODE_BLOCK,
    MilpColumnLayout,
    build_milp_column_layout,
)
from custom_components.hsem.planner.milp_optimizer import solve_milp
from custom_components.hsem.utils.prices import SlotPrice
from custom_components.hsem.utils.recommendations import Recommendations
from tests.planner.fixtures import make_winter_day_input

_TZ = ZoneInfo("Europe/Copenhagen")
_NOW = datetime(2024, 6, 15, 0, 0, tzinfo=_TZ)
_USABLE_KWH = 9.0
_CUTOFF_KWH = 2.0
_CHARGE_EFF = 0.97
_TOLERANCE_KWH = 2e-3


def _slots(pv_by_hour: dict[int, float] | None = None) -> list[PlannedSlot]:
    """Cheap hours 0-5, expensive hours 17-21, optional PV surplus."""
    pv_by_hour = pv_by_hour or {}
    slots: list[PlannedSlot] = []
    for hour in range(24):
        price = 0.05 if hour < 6 else 3.0 if 17 <= hour <= 21 else 0.5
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
    slots: list[PlannedSlot],
    *,
    current_kwh: float = 0.0,
    cutoff_kwh: float | None = _CUTOFF_KWH,
) -> list[PlannedSlot]:
    result = solve_milp(
        slots,
        _NOW,
        current_kwh=current_kwh,
        usable_kwh=_USABLE_KWH,
        max_charge_per_slot=3.0,
        max_discharge_per_slot=None,
        no_export=True,
        grid_charge_cutoff_kwh=cutoff_kwh,
    )
    assert result is not None
    return result[0]


def _stored_after_each_slot(
    slots: list[PlannedSlot], current_kwh: float
) -> list[float]:
    stored = current_kwh
    series: list[float] = []
    for slot in slots:
        stored += slot.batteries_charged_kwh - slot.batteries_discharged_kwh
        series.append(stored)
    return series


def _pv_funded_charge_kwh(slot: PlannedSlot) -> float:
    surplus = slot.solcast_pv_estimate_kwh - slot.avg_house_consumption_kwh
    return max(surplus, 0.0) * _CHARGE_EFF


def test_without_cutoff_the_plan_fills_the_battery_from_the_grid() -> None:
    planned = _solve(_slots(), cutoff_kwh=None)

    assert max(_stored_after_each_slot(planned, 0.0)) > _CUTOFF_KWH + 1.0


def test_grid_charge_never_lifts_the_battery_above_the_cutoff() -> None:
    planned = _solve(_slots())
    stored = _stored_after_each_slot(planned, 0.0)

    assert sum(slot.batteries_charged_kwh for slot in planned) > 1.0
    assert max(stored) <= _CUTOFF_KWH + _TOLERANCE_KWH


def test_pv_still_fills_the_battery_above_the_cutoff() -> None:
    slots = _slots({hour: 2.5 for hour in range(9, 15)})
    planned = _solve(slots)
    stored = _stored_after_each_slot(planned, 0.0)

    assert max(stored) > _CUTOFF_KWH + 1.0
    for slot, stored_kwh in zip(planned, stored, strict=True):
        pv_funded = _pv_funded_charge_kwh(slot)
        if slot.batteries_charged_kwh > pv_funded + _TOLERANCE_KWH:
            assert stored_kwh <= _CUTOFF_KWH + pv_funded + _TOLERANCE_KWH


def test_battery_above_the_cutoff_plans_no_grid_charge() -> None:
    planned = _solve(_slots(), current_kwh=4.0)

    stored = _stored_after_each_slot(planned, 4.0)
    for index, slot in enumerate(planned):
        before = 4.0 if index == 0 else stored[index - 1]
        if before >= _CUTOFF_KWH - _TOLERANCE_KWH:
            assert slot.batteries_charged_kwh == pytest.approx(0.0, abs=_TOLERANCE_KWH)
            assert slot.recommendation != Recommendations.BatteriesChargeGrid.value


def test_energy_balance_holds_with_the_cutoff() -> None:
    slots = _slots({hour: 2.5 for hour in range(9, 15)})
    planned = _solve(slots)

    for slot in planned:
        supply = (
            slot.grid_import_kwh
            + slot.solcast_pv_estimate_kwh
            + slot.batteries_discharged_kwh * 0.97
        )
        demand = (
            slot.avg_house_consumption_kwh
            + slot.batteries_charged_kwh / _CHARGE_EFF
            + slot.grid_export_kwh
        )
        # PV may be curtailed, so supply is at or above demand.
        assert supply >= demand - 5e-3


@pytest.mark.parametrize(
    ("cutoff_pct", "expected"),
    [
        (None, None),
        (math.nan, None),
        (math.inf, None),
        (-5.0, None),
        (100.0, None),
        (120.0, None),
        (30.0, 2.0),
        (5.0, 0.0),
    ],
)
def test_cutoff_in_model_kwh(cutoff_pct: float | None, expected: float | None) -> None:
    inp = replace(
        make_winter_day_input(),
        battery_grid_charge_cutoff_soc_pct=cutoff_pct,
    )

    cutoff = grid_charge_cutoff_kwh(inp, _USABLE_KWH)

    if expected is None:
        assert cutoff is None
    else:
        assert cutoff == pytest.approx(expected)


def test_cutoff_is_off_without_capacity() -> None:
    inp = replace(make_winter_day_input(), battery_grid_charge_cutoff_soc_pct=30.0)

    assert grid_charge_cutoff_kwh(inp, 0.0) is None
    assert (
        grid_charge_cutoff_kwh(replace(inp, battery_rated_capacity_kwh=0.0), 9.0)
        is None
    )


def test_cutoff_at_the_end_of_charge_soc_is_off() -> None:
    inp = replace(
        make_winter_day_input(),
        battery_max_soc_pct=80.0,
        battery_grid_charge_cutoff_soc_pct=80.0,
    )

    assert grid_charge_cutoff_kwh(inp, 7.0) is None


def test_cutoff_above_the_model_capacity_is_off() -> None:
    # 90 % of 10 kWh rated is 8 kWh above the floor, the model holds 5 kWh.
    inp = replace(make_winter_day_input(), battery_grid_charge_cutoff_soc_pct=90.0)

    assert grid_charge_cutoff_kwh(inp, 5.0) is None


def test_layout_declares_the_blocks_only_with_a_cutoff() -> None:
    plain = build_milp_column_layout(4, 0, fuse_active=False)
    limited = build_milp_column_layout(4, 0, fuse_active=False, grid_charge_cutoff=True)

    assert not plain.has(ABOVE_CUTOFF_KWH_BLOCK)
    assert not plain.has(ABOVE_CUTOFF_MODE_BLOCK)
    assert limited.width(ABOVE_CUTOFF_KWH_BLOCK) == 4
    assert limited.width(ABOVE_CUTOFF_MODE_BLOCK) == 4
    assert limited.column_count == plain.column_count + 8


def test_rows_and_binaries_are_added_only_with_the_blocks() -> None:
    plain = build_milp_column_layout(2, 0, fuse_active=False)
    limited = build_milp_column_layout(2, 0, fuse_active=False, grid_charge_cutoff=True)

    def rows(
        layout: MilpColumnLayout, cutoff_kwh: float | None
    ) -> tuple[np.ndarray, np.ndarray]:
        return add_grid_charge_cutoff_rows(
            np.zeros((1, layout.column_count)),
            np.zeros(1),
            column_layout=layout,
            cutoff_kwh=cutoff_kwh,
            pv_avail=np.array([0.0, 1.0]),
            charge_eff=0.5,
            current_kwh=3.0,
            usable_kwh=9.0,
        )

    a_plain, b_plain = rows(plain, 2.0)
    a_off, _ = rows(limited, None)
    a_ub, b_ub = rows(limited, 2.0)

    assert a_plain.shape == (1, plain.column_count)
    assert b_plain.shape == (1,)
    assert a_off.shape == (1, limited.column_count)
    assert a_ub.shape == (9, limited.column_count)
    mode = limited.offset(ABOVE_CUTOFF_MODE_BLOCK)
    above = limited.offset(ABOVE_CUTOFF_KWH_BLOCK)
    charge = limited.offset("battery_charge")
    discharge = limited.offset("battery_discharge")
    # soc[1] − h[1] ≤ E_cut
    assert a_ub[2, charge : charge + 2].tolist() == pytest.approx([1.0, 1.0])
    assert a_ub[2, discharge : discharge + 2].tolist() == pytest.approx([-1.0, -1.0])
    assert a_ub[2, above + 1] == pytest.approx(-1.0)
    assert b_ub[2] == pytest.approx(2.0 - 3.0)
    # h[1] − soc[1] − s_min[1] + E_cut·u[1] ≤ 0
    assert a_ub[4, above + 1] == pytest.approx(1.0)
    assert a_ub[4, mode + 1] == pytest.approx(2.0)
    assert a_ub[4, limited.offset("soc_min_penalty") + 1] == pytest.approx(-1.0)
    assert b_ub[4] == pytest.approx(3.0)
    # h[1] − s_max[1] − M·u[1] ≤ 0 with M = 9 − 2
    assert a_ub[6, mode + 1] == pytest.approx(-7.0)
    assert a_ub[6, limited.offset("soc_max_penalty") + 1] == pytest.approx(-1.0)
    # h[0] ≤ PV-funded charge + the energy above the cutoff at the start
    assert a_ub[7, above] == pytest.approx(1.0)
    assert b_ub[7] == pytest.approx(0.0 + 1.0)
    # h[1] − h[0] ≤ 0.5 · 1.0
    assert a_ub[8, above + 1] == pytest.approx(1.0)
    assert a_ub[8, above] == pytest.approx(-1.0)
    assert b_ub[8] == pytest.approx(0.5)

    integrality = np.zeros(limited.column_count, dtype=int)
    mark_above_cutoff_mode_binary(integrality, limited)
    assert integrality[mode : mode + 2].tolist() == [1, 1]
    assert int(integrality.sum()) == 2
    untouched = np.zeros(plain.column_count, dtype=int)
    mark_above_cutoff_mode_binary(untouched, plain)
    assert int(untouched.sum()) == 0


def test_full_planner_run_respects_the_cutoff() -> None:
    base = make_winter_day_input(battery_soc_pct=12.0)
    unlimited = run_planner(base)
    limited = run_planner(replace(base, battery_grid_charge_cutoff_soc_pct=30.0))

    assert unlimited.plan_cost is not None
    assert limited.plan_cost is not None
    assert math.isfinite(limited.plan_cost.score)
    grid_charge = Recommendations.BatteriesChargeGrid.value
    unlimited_peak = max(
        slot.estimated_battery_soc_pct
        for slot in unlimited.slots
        if slot.recommendation == grid_charge
    )
    assert unlimited_peak > 40.0
    assert any(slot.recommendation == grid_charge for slot in limited.slots)
    assert max(slot.estimated_battery_soc_pct for slot in limited.slots) > 40.0
    for slot in limited.slots:
        if slot.recommendation == grid_charge:
            # 10 kWh rated: 1 kWh of PV-funded charge is 10 SoC points.
            pv_funded_pct = _pv_funded_charge_kwh(slot) * 10.0
            assert slot.estimated_battery_soc_pct <= 30.0 + pv_funded_pct + 0.5


def test_planner_input_carries_the_cutoff() -> None:
    live = LiveState(
        huawei_batteries_soc_pct=20.0,
        huawei_batteries_rated_capacity_wh=10000,
        huawei_batteries_end_of_discharge_soc_pct=10.0,
        huawei_batteries_charging_cutoff_capacity_pct=100.0,
        huawei_batteries_grid_charge_cutoff_soc_pct=30.0,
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

    assert inp.battery_grid_charge_cutoff_soc_pct == pytest.approx(30.0)
