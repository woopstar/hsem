"""Grid charge maximum power as a per-slot ceiling on charge (issue #1500).

Huawei has two charge power limits.  The maximum charging power is the limit
for any charging and gives the model's ``max_charge_per_slot``.  The grid
charge maximum power limits charging *from the grid*; PV charges at up to the
full charging power.

``pv_avail[t]`` is fixed input, so the limit needs no row and no column.  It
lowers the upper bound of each slot's charge column::

    ec[t] ≤ min(max_charge_per_slot, η_chg · pv_avail[t] + G)

``G`` is the energy the grid limit lets into the battery in one slot.  Without
a limit the bounds are the ones of every other model.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from custom_components.hsem.utils.misc import clamp_efficiency
from custom_components.hsem.utils.soc_bounds import finite_or
from custom_components.hsem.utils.units import max_energy_per_slot_kwh

if TYPE_CHECKING:
    import numpy as np

    from custom_components.hsem.models.planner_input import PlannerInput


def grid_charge_limit_per_slot_kwh(inp: PlannerInput) -> float | None:
    """Return the grid-funded charge one slot may store, or ``None`` for no limit.

    Args:
        inp: The planner input of this cycle.

    Returns:
        Stored energy per slot in kWh, after the charge loss, the same basis
        as ``max_charge_per_slot``.  ``None`` when the grid charge maximum
        power is missing, non-finite or not above zero, or sits at or above
        the maximum charging power, so the input describes no extra limit.
    """
    limit_w = finite_or(inp.battery_max_grid_charge_power_w, 0.0)
    if limit_w <= 0.0 or limit_w >= finite_or(inp.battery_max_charge_power_w, 0.0):
        return None
    return max_energy_per_slot_kwh(
        limit_w,
        inp.interval_minutes,
        efficiency_fraction=clamp_efficiency(inp.battery_charge_efficiency_pct),
    )


def charge_upper_bounds(
    m: int,
    *,
    max_charge_per_slot: float,
    pv_avail: Sequence[float] | np.ndarray,  # type: ignore[name-defined]
    charge_eff: float,
    grid_charge_limit_kwh: float | None,
) -> list[float]:
    """Return the upper bound of ``ec[t]`` for every slot.

    Args:
        m: Number of slots in the model.
        max_charge_per_slot: Charge limit per slot in kWh.
        pv_avail: PV surplus after house load per slot, in AC kWh.
        charge_eff: Charge efficiency as a fraction.
        grid_charge_limit_kwh: Grid-funded charge one slot may store, or
            ``None`` for no limit.

    Returns:
        One bound per slot.  Without a limit every bound is
        ``max_charge_per_slot``.
    """
    if grid_charge_limit_kwh is None:
        return [max_charge_per_slot] * m
    return [
        min(
            max_charge_per_slot,
            max(float(pv_avail[t]), 0.0) * charge_eff + grid_charge_limit_kwh,
        )
        for t in range(m)
    ]
