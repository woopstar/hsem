"""LP rows for the capacity tariff (issue #1535).

One ``capacity_peak_excess`` column ``x[k]`` per calendar month ``k`` of the
horizon: the kW by which the plan's highest slot import of that month lies
above the month's free level ``F[k]``.  One row per future slot ``t`` of
month ``k``, with ``h[t]`` the slot's width in hours::

    gi[t] − h[t] · x[k] ≤ F[k] · h[t]

``x[k]`` is priced once, undiscounted, at the tariff of one month per kW.  So
import up to the free level is as before, and the solver raises a month's
peak only when that pays for the tariff.  ``x[k]`` has no upper bound, which
keeps every row feasible whatever the house draws.  The block and the rows
exist only while a capacity tariff is in force, so every other model is
unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from custom_components.hsem.planner.capacity_tariff import CapacityTariffSpec
from custom_components.hsem.planner.milp._layout import (
    CAPACITY_PEAK_BLOCK,
    MilpColumnLayout,
)
from custom_components.hsem.utils.units import slot_duration_hours

if TYPE_CHECKING:
    import numpy as np

    from custom_components.hsem.models.planned_slot import PlannedSlot


@dataclass(frozen=True)
class CapacityTariffRows:
    """What the LP needs for the capacity tariff.

    Attributes:
        price_per_kw: Objective coefficient of every ``x[k]``.
        month_count: Number of ``x[k]`` columns.
        slot_month: Per LP slot, the index ``k`` of its month's column.
        slot_hours: Per LP slot, its width in hours.
        slot_free_kw: Per LP slot, the free level ``F[k]`` of its month.
    """

    price_per_kw: float
    month_count: int
    slot_month: tuple[int, ...]
    slot_hours: tuple[float, ...]
    slot_free_kw: tuple[float, ...]


def capacity_tariff_rows(
    spec: CapacityTariffSpec | None,
    slots: Sequence[PlannedSlot],
    future_idx: Sequence[int],
) -> CapacityTariffRows | None:
    """Return the LP row data of the capacity tariff, or ``None`` when off.

    Args:
        spec: The capacity tariff of this run, or ``None`` when off.
        slots: The slot list of the solve.
        future_idx: Slot index per LP index.
    """
    if spec is None:
        return None
    column = {month.key: k for k, month in enumerate(spec.months)}
    keys = [spec.month_key(slots[i].start) for i in future_idx]
    if any(key not in column for key in keys):
        # The spec was resolved for other slots; price nothing rather than
        # a month the rows cannot name.
        return None
    return CapacityTariffRows(
        price_per_kw=spec.price_per_kw,
        month_count=len(spec.months),
        slot_month=tuple(column[key] for key in keys),
        slot_hours=tuple(
            slot_duration_hours(slots[i].start, slots[i].end) for i in future_idx
        ),
        slot_free_kw=tuple(spec.months[column[key]].free_import_kw for key in keys),
    )


def capacity_tariff_column_count(rows: CapacityTariffRows | None) -> int:
    """Return the number of ``capacity_peak_excess`` columns the model needs."""
    return 0 if rows is None else rows.month_count


def price_capacity_peak(
    c_obj: np.ndarray,  # type: ignore[name-defined]
    column_layout: MilpColumnLayout,
    rows: CapacityTariffRows | None,
) -> None:
    """Write the undiscounted price of every month's added peak into the objective."""
    if rows is None:
        return
    offset = column_layout.offset(CAPACITY_PEAK_BLOCK)
    c_obj[offset : offset + rows.month_count] = rows.price_per_kw


def add_capacity_tariff_rows(
    a_ub: np.ndarray,  # type: ignore[name-defined]
    b_ub: np.ndarray,  # type: ignore[name-defined]
    rows: CapacityTariffRows | None,
    *,
    column_layout: MilpColumnLayout,
) -> tuple[np.ndarray, np.ndarray]:  # type: ignore[name-defined]
    """Append one peak row per future slot.

    Args:
        a_ub: Inequality matrix built so far.
        b_ub: Its right-hand side.
        rows: The capacity tariff row data, or ``None`` for no rows.
        column_layout: The model's declared column layout.

    Returns:
        ``(a_ub, b_ub)`` with one row per slot added, or unchanged without
        a capacity tariff.
    """
    import numpy as np

    if rows is None:
        return a_ub, b_ub
    gi_off = column_layout.offset("grid_import")
    peak_off = column_layout.offset(CAPACITY_PEAK_BLOCK)
    m = len(rows.slot_month)
    block = np.zeros((m, a_ub.shape[1]))
    rhs = np.zeros(m)
    for t in range(m):
        # gi[t] − h[t]·x[k] ≤ F[k]·h[t]
        block[t, gi_off + t] = 1.0
        block[t, peak_off + rows.slot_month[t]] = -rows.slot_hours[t]
        rhs[t] = rows.slot_free_kw[t] * rows.slot_hours[t]
    return np.vstack([a_ub, block]), np.append(b_ub, rhs)
