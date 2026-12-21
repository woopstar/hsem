"""Variable-bounds assembly for the MILP model.

Extracted from ``_constraints.py`` to satisfy the repository's 30 KB /
1000-line file limit. Pure move: every bound is written through the declared
:class:`MilpColumnLayout` exactly as before.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

import numpy as np

from custom_components.hsem.planner.milp._battery_target_rows import (
    BATTERY_TARGET_PENALTY_BLOCK,
    grid_export_bounds,
    grid_import_bounds,
)
from custom_components.hsem.planner.milp._layout import (
    ABOVE_CUTOFF_KWH_BLOCK,
    ABOVE_CUTOFF_MODE_BLOCK,
    CAPACITY_PEAK_BLOCK,
    LOAD_RESERVE_SLACK_BLOCK,
    Bound,
    MilpBoundsBuilder,
    MilpColumnLayout,
)
from custom_components.hsem.utils.units import remaining_slot_fraction

if TYPE_CHECKING:
    from custom_components.hsem.models.ev_config import EVConfig
    from custom_components.hsem.planner.milp._ev_amp_lattice import EvAmpPlan


def build_bounds(
    *,
    m: int,
    column_layout: MilpColumnLayout,
    active_evs: list[EVConfig],
    session_ev_indices: list[int],
    session_dc_by_ev: dict[int, dict[int, float]],
    available_slot_hours: np.ndarray,  # type: ignore[name-defined]
    slot_hours: float,
    pv_avail: np.ndarray,  # type: ignore[name-defined]
    max_charge_per_slot: float,
    max_dis: float,
    ed_ub_per_slot: Sequence[float] | np.ndarray,  # type: ignore[name-defined]
    grid_import_ub_per_slot: np.ndarray,  # type: ignore[name-defined]
    grid_export_ub_per_slot: np.ndarray,  # type: ignore[name-defined]
    current_kwh: float,
    usable_kwh: float,
    no_export: bool,
    reserve_active: bool,
    fuse_active: bool,
    ev_amp_plan: EvAmpPlan | None = None,
    grid_import_floor_per_slot: Sequence[float] | None = None,
    grid_export_floor_per_slot: Sequence[float] | None = None,
    load_reserve_slack_bounds: Sequence[Bound] | None = None,
    charge_ub_per_slot: Sequence[float] | None = None,
) -> list[Bound]:
    """Return the complete, validated solver bounds vector.

    ``grid_import_floor_per_slot`` (issue #1109) is the per-slot lower bound
    on ``gi[t]`` used by the house-battery target stage-2 solve to pin grid
    import to the stage-1 plan; ``None`` keeps every lower bound at 0.

    ``grid_export_floor_per_slot`` (issue #1203) is the per-slot lower bound
    on ``ge[t]`` the same solve uses to keep the battery-origin export of the
    stage-1 plan; ``None`` keeps every lower bound at 0.

    ``load_reserve_slack_bounds`` (issue #1361) holds one bound per
    ``load_reserve_slack`` column when that block exists.

    ``charge_ub_per_slot`` (issue #1500) is the upper bound of each
    ``ec[t]``, lowered where the grid charge maximum power limits the slot;
    ``None`` bounds every slot at ``max_charge_per_slot``.
    """
    unbounded: tuple[float, float | None] = (0.0, None)
    bounds_builder = MilpBoundsBuilder(column_layout)
    if charge_ub_per_slot is None:
        bounds_builder.fill("battery_charge", (0.0, max_charge_per_slot))
    else:
        bounds_builder.set(
            "battery_charge",
            [(0.0, float(charge_ub_per_slot[t])) for t in range(m)],
        )
    bounds_builder.set(
        "battery_discharge",
        [(0.0, float(ed_ub_per_slot[t])) for t in range(m)],
    )
    bounds_builder.set(
        "grid_import",
        grid_import_bounds(grid_import_ub_per_slot[:m], grid_import_floor_per_slot),
    )
    bounds_builder.set(
        "grid_export",
        grid_export_bounds(grid_export_ub_per_slot[:m], grid_export_floor_per_slot),
    )
    bounds_builder.set(
        "pv",
        [(float(pv_avail[t]), float(pv_avail[t])) for t in range(m)],
    )
    bounds_builder.fill("primary_throughput", unbounded)
    bounds_builder.fill(
        "soc_max_penalty",
        (0.0, max(float(current_kwh - usable_kwh), 0.0)),
    )
    bounds_builder.fill(
        "soc_min_penalty",
        (0.0, max(float(-current_kwh), 0.0)),
    )
    bounds_builder.set(
        "curtailment",
        [(0.0, float(pv_avail[t])) for t in range(m)],
    )
    bounds_builder.set(
        "primary_battery_export",
        [((0.0, 0.0) if no_export else (0.0, max_dis)) for _t in range(m)],
    )
    bounds_builder.set(
        "battery_export_mode",
        [((0.0, 1.0) if reserve_active else (0.0, 0.0)) for _t in range(m)],
    )
    bounds_builder.set(
        "grid_flow_mode",
        [(0.0, 1.0) for _t in range(m)],
    )

    for ev_idx, ev in enumerate(active_evs):
        is_session_ev = ev_idx in session_ev_indices
        fixed_dc = session_dc_by_ev.get(ev_idx)
        ev_bounds: list[tuple[float, float | None]] = []
        for t in range(m):
            if is_session_ev and fixed_dc is not None and t in fixed_dc:
                session_dc = float(fixed_dc[t])
                ev_bounds.append((session_dc, session_dc))
            elif ev.fixed_session_only:
                ev_bounds.append((0.0, 0.0))
            else:
                # A partly elapsed current slot can only deliver its remaining
                # minutes of charge, so the flexible ceiling is scaled down
                # accordingly.  Without this the optimiser reserves a full
                # slot's energy that the charger cannot physically deliver.
                duration_scale = remaining_slot_fraction(
                    float(available_slot_hours[t]), slot_hours
                )
                ev_bounds.append((0.0, ev.max_charge_per_slot * duration_scale))
        bounds_builder.set(f"ev_{ev_idx}_charge", ev_bounds)
        bounds_builder.fill(
            f"ev_{ev_idx}_target_penalty",
            unbounded,
        )
    if fuse_active:
        bounds_builder.fill("grid_import_penalty", unbounded)
    if column_layout.has(BATTERY_TARGET_PENALTY_BLOCK):
        bounds_builder.fill(BATTERY_TARGET_PENALTY_BLOCK, unbounded)
    if column_layout.has(LOAD_RESERVE_SLACK_BLOCK):
        bounds_builder.set(LOAD_RESERVE_SLACK_BLOCK, load_reserve_slack_bounds or [])
    if column_layout.has(ABOVE_CUTOFF_MODE_BLOCK):
        bounds_builder.fill(ABOVE_CUTOFF_KWH_BLOCK, unbounded)
        bounds_builder.fill(ABOVE_CUTOFF_MODE_BLOCK, (0.0, 1.0))
    if column_layout.has(CAPACITY_PEAK_BLOCK):  # issue #1535
        bounds_builder.fill(CAPACITY_PEAK_BLOCK, unbounded)

    if ev_amp_plan is not None:
        from custom_components.hsem.planner.milp._ev_amp_lattice import (
            write_ev_amp_bounds,
        )

        write_ev_amp_bounds(bounds_builder, ev_amp_plan, m=m)

    return bounds_builder.finalize()
