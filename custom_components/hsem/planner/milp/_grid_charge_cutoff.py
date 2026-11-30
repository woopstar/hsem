"""Grid charge cutoff SoC as a ceiling on grid-funded charge (issue #1496).

Huawei has two charge limits.  The end-of-charge SoC is the ceiling for any
charging and is the model's ``usable_kwh``.  The grid charge cutoff SoC stops
charging *from the grid*; PV still charges above it.

The model has one charge column per slot.  It gets the split from the stored
energy above the cutoff, ``h[t] = max(soc[t] − E_cut, 0)``, which may rise in
a slot by no more than that slot's PV surplus can fund::

    h[t] − h[t−1] ≤ η_chg · pv_avail[t]

So a battery below the cutoff ends a slot at or below the cutoff plus the PV
funded charge of the slot, and a battery above it gains nothing from the grid.

``h[t]`` (block ``above_cutoff_kwh``) is tied to the SoC by one binary per
slot, ``u[t]`` (block ``above_cutoff_mode``, 1 while the slot ends above the
cutoff), with ``soc[t] = E_0 + Σ_{k≤t}(ec[k] − ed[k])`` and
``M = usable_kwh − E_cut``::

    soc[t] − h[t] ≤ E_cut
    h[t] − soc[t] − s_min[t] + E_cut·u[t] ≤ 0
    h[t] − s_max[t] − M·u[t] ≤ 0

``u[t] = 0`` gives ``h[t] = 0`` and ``soc[t] ≤ E_cut``.  ``u[t] = 1`` gives
``h[t] = soc[t] − E_cut``.  Holding the battery satisfies every row, so the
rows never make a model infeasible.  The blocks and rows exist only while a
cutoff below the end-of-charge SoC is in force, so every other model is
unchanged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from custom_components.hsem.planner.milp._layout import (
    ABOVE_CUTOFF_KWH_BLOCK,
    ABOVE_CUTOFF_MODE_BLOCK,
)
from custom_components.hsem.utils.soc_bounds import finite_or, resolve_soc_bounds_pct

if TYPE_CHECKING:
    import numpy as np

    from custom_components.hsem.models.planner_input import PlannerInput
    from custom_components.hsem.planner.milp._layout import MilpColumnLayout

# A cutoff this close to the end-of-charge SoC limits nothing.
_MIN_HEADROOM_KWH = 1e-6


def grid_charge_cutoff_kwh(inp: PlannerInput, usable_kwh: float) -> float | None:
    """Return the grid charge cutoff in model kWh, or ``None`` when it is off.

    Model kWh are measured above the hardware end-of-discharge SoC, the same
    origin as ``usable_kwh`` and ``current_kwh``.

    Args:
        inp: The planner input of this cycle.
        usable_kwh: The model's usable capacity in kWh.

    Returns:
        The cutoff clamped to ``[0, usable_kwh]``.  ``None`` when the cutoff
        is missing or non-finite, or sits at or above the end-of-charge SoC,
        so the planner input describes no extra limit.
    """
    raw_pct = inp.battery_grid_charge_cutoff_soc_pct
    cutoff_pct = finite_or(raw_pct, -1.0)
    model_usable_kwh = max(finite_or(usable_kwh, 0.0), 0.0)
    rated_kwh = max(finite_or(inp.battery_rated_capacity_kwh, 0.0), 0.0)
    if cutoff_pct < 0.0 or model_usable_kwh <= 1e-9 or rated_kwh <= 1e-9:
        return None
    floor_pct, _, maximum_pct = resolve_soc_bounds_pct(
        inp.battery_end_of_discharge_soc_pct, inp.battery_max_soc_pct
    )
    if cutoff_pct >= maximum_pct:
        return None
    cutoff = rated_kwh * max(cutoff_pct - floor_pct, 0.0) / 100.0
    if cutoff >= model_usable_kwh - _MIN_HEADROOM_KWH:
        return None
    return cutoff


def mark_above_cutoff_mode_binary(
    integrality: np.ndarray,  # type: ignore[name-defined]
    column_layout: MilpColumnLayout,
) -> None:
    """Mark the ``above_cutoff_mode`` columns as binary, when the block exists."""
    if not column_layout.has(ABOVE_CUTOFF_MODE_BLOCK):
        return
    offset = column_layout.offset(ABOVE_CUTOFF_MODE_BLOCK)
    integrality[offset : offset + column_layout.width(ABOVE_CUTOFF_MODE_BLOCK)] = 1


def add_grid_charge_cutoff_rows(
    a_ub: np.ndarray,  # type: ignore[name-defined]
    b_ub: np.ndarray,  # type: ignore[name-defined]
    *,
    column_layout: MilpColumnLayout,
    cutoff_kwh: float | None,
    pv_avail: np.ndarray,  # type: ignore[name-defined]
    charge_eff: float,
    current_kwh: float,
    usable_kwh: float,
) -> tuple[np.ndarray, np.ndarray]:  # type: ignore[name-defined]
    """Append the four grid charge cutoff rows of every slot.

    Args:
        a_ub: Inequality matrix built so far.
        b_ub: Its right-hand side.
        column_layout: The model's declared column layout.
        cutoff_kwh: The cutoff in model kWh, or ``None`` for no rows.
        pv_avail: PV surplus after house load per slot, in AC kWh.
        charge_eff: Charge efficiency as a fraction.
        current_kwh: Stored energy at the start of the horizon in model kWh.
        usable_kwh: The model's usable capacity in kWh.

    Returns:
        ``(a_ub, b_ub)`` with ``4·m`` rows added, or unchanged when the
        layout has no ``above_cutoff_mode`` block.
    """
    import numpy as np

    if cutoff_kwh is None or not column_layout.has(ABOVE_CUTOFF_MODE_BLOCK):
        return a_ub, b_ub

    m = column_layout.width(ABOVE_CUTOFF_MODE_BLOCK)
    mode_off = column_layout.offset(ABOVE_CUTOFF_MODE_BLOCK)
    above_off = column_layout.offset(ABOVE_CUTOFF_KWH_BLOCK)
    ec_off = column_layout.offset("battery_charge")
    ed_off = column_layout.offset("battery_discharge")
    s_max_off = column_layout.offset("soc_max_penalty")
    s_min_off = column_layout.offset("soc_min_penalty")
    cutoff = float(cutoff_kwh)
    current = float(current_kwh)
    big_m = max(float(usable_kwh) - cutoff, 0.0)

    rows = np.zeros((4 * m, a_ub.shape[1]))
    rhs = np.zeros(4 * m)
    for t in range(m):
        # soc[t] − h[t] ≤ E_cut
        rows[t, ec_off : ec_off + t + 1] = 1.0
        rows[t, ed_off : ed_off + t + 1] = -1.0
        rows[t, above_off + t] = -1.0
        rhs[t] = cutoff - current
        # h[t] − soc[t] − s_min[t] + E_cut·u[t] ≤ 0
        rows[m + t, ec_off : ec_off + t + 1] = -1.0
        rows[m + t, ed_off : ed_off + t + 1] = 1.0
        rows[m + t, above_off + t] = 1.0
        rows[m + t, s_min_off + t] = -1.0
        rows[m + t, mode_off + t] = cutoff
        rhs[m + t] = current
        # h[t] − s_max[t] − M·u[t] ≤ 0
        rows[2 * m + t, above_off + t] = 1.0
        rows[2 * m + t, s_max_off + t] = -1.0
        rows[2 * m + t, mode_off + t] = -big_m
        # h[t] − h[t−1] ≤ η_chg · pv_avail[t]
        rows[3 * m + t, above_off + t] = 1.0
        rhs[3 * m + t] = max(float(pv_avail[t]), 0.0) * charge_eff
        if t > 0:
            rows[3 * m + t, above_off + t - 1] = -1.0
        else:
            rhs[3 * m + t] += max(current - cutoff, 0.0)
    return np.vstack([a_ub, rows]), np.append(b_ub, rhs)
