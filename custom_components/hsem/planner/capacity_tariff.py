"""Capacity tariff: what a higher monthly grid import peak costs (issue #1535).

Some grid operators bill the highest average grid import power of a calendar
month, on top of the energy.  The Flemish capacity tariff is one: the meter
averages the import over fixed quarter hours, the highest quarter hour of a
month is that month's peak, and a minimum capacity is billed whatever the peak.

A peak costs once.  Import up to the month's billable peak so far adds
nothing, and every kW above it adds the tariff of one month.  This module
resolves that into a :class:`CapacityTariffSpec` for one planner run and
prices a plan against it.  The MILP side (one column per month and one row per
slot) lives in :mod:`custom_components.hsem.planner.milp._capacity_tariff`;
the selector adds :func:`capacity_tariff_cost` to every candidate's ``score``
(never to ``total_cost``) through ``CostWeights.capacity_tariff``.

Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

from custom_components.hsem.models.planned_slot import PlannedSlot
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.utils.datetime_utils import as_tz, slot_is_future
from custom_components.hsem.utils.logger import log_planner
from custom_components.hsem.utils.recommendations import Recommendations
from custom_components.hsem.utils.soc_bounds import finite_or
from custom_components.hsem.utils.units import slot_duration_hours

#: The tariff is entered per kW and year; one month's peak is billed a twelfth.
MONTHS_PER_YEAR = 12

#: Import of one slot above the free level that the score ignores, in kWh.
#: A published plan is the solver's plan rounded to 3 decimals: a slot's grid
#: import follows from its rounded battery flows, and a battery that runs
#: empty takes the rounding of every slot before it in its last discharge.
#: Both put a plan the solver held at the free level a few Wh above it.
SCORE_TOLERANCE_KWH = 0.01

#: ``(year, month)`` of a slot's local start.
MonthKey = tuple[int, int]


@dataclass(frozen=True)
class CapacityTariffMonth:
    """One calendar month of the planning horizon.

    Attributes:
        key: ``(year, month)`` in the planner's time zone.
        measured_peak_kw: The month's peak so far from the meter, in kW.
            ``None`` for a month that has not started, and for the current
            month when no peak sensor is configured or it has no reading.
        billable_peak_kw: The peak the month is billed for as things stand:
            the measured peak, or the minimum billable capacity when that is
            higher or nothing is measured.
        free_import_kw: Average import power per slot that adds no cost:
            ``billable_peak_kw`` less the safety margin, never below zero.
    """

    key: MonthKey
    measured_peak_kw: float | None
    billable_peak_kw: float
    free_import_kw: float


@dataclass(frozen=True)
class CapacityTariffSpec:
    """The capacity tariff of one planner run.

    Attributes:
        price_per_kw: Cost of one kW of added monthly peak, in the price
            currency: the yearly tariff divided by twelve.  Undiscounted.
        months: Every calendar month with a future slot, in time order.
        zone: Time zone the months are counted in (the planner's ``now``).
    """

    price_per_kw: float
    months: tuple[CapacityTariffMonth, ...]
    zone: tzinfo | None

    def month_key(self, slot_start: datetime) -> MonthKey:
        """Return the ``(year, month)`` a slot starting at *slot_start* is billed in."""
        return _month_key(slot_start, self.zone)


@dataclass(frozen=True)
class MonthUsage:
    """What a plan does to one month's peak.

    Attributes:
        planned_peak_kw: Highest average import power of a future slot.
        added_peak_kw: How far that lies above the month's free level, in kW.
            Zero when no slot imports more than the free level.
    """

    planned_peak_kw: float = 0.0
    added_peak_kw: float = 0.0


def _month_key(value: datetime, zone: tzinfo | None) -> MonthKey:
    """Return the ``(year, month)`` of *value* in *zone*."""
    local = as_tz(value, zone)
    return (local.year, local.month)


def _non_negative(value: float | None) -> float:
    """Return *value* as a finite float of at least zero."""
    return max(finite_or(value, 0.0), 0.0)


def resolve_capacity_tariff(
    inp: PlannerInput,
    slots: Sequence[PlannedSlot],
    now: datetime,
) -> CapacityTariffSpec | None:
    """Resolve the capacity tariff for this run, or ``None`` when it is off.

    Args:
        inp: The planner input of this cycle.
        slots: The slot list of the run.
        now: Timezone-aware current datetime.

    Returns:
        The spec, or ``None`` when the option is off, the tariff is zero or
        not finite, or no slot lies in the future.
    """
    if not inp.capacity_tariff_enabled:
        return None
    price_per_kw = _non_negative(inp.capacity_tariff_per_kw_year) / MONTHS_PER_YEAR
    if price_per_kw <= 1e-9:
        return None
    minimum_kw = _non_negative(inp.capacity_tariff_min_billable_kw)
    margin_kw = _non_negative(inp.capacity_tariff_margin_kw)
    raw_peak = inp.capacity_tariff_month_peak_kw
    measured_kw = (
        float(raw_peak)
        if raw_peak is not None and math.isfinite(raw_peak) and raw_peak >= 0.0
        else None
    )

    zone = now.tzinfo
    current = _month_key(now, zone)
    keys: list[MonthKey] = []
    for slot in slots:
        if slot_is_future(slot.end, now) and (
            (key := _month_key(slot.start, zone)) not in keys
        ):
            keys.append(key)
    if not keys:
        return None

    months: list[CapacityTariffMonth] = []
    for key in keys:
        # The meter's peak belongs to the running month; a later month in
        # the horizon starts again at the minimum billable capacity.
        month_peak_kw = measured_kw if key == current else None
        billable_kw = max(month_peak_kw or 0.0, minimum_kw)
        months.append(
            CapacityTariffMonth(
                key=key,
                measured_peak_kw=month_peak_kw,
                billable_peak_kw=billable_kw,
                free_import_kw=max(billable_kw - margin_kw, 0.0),
            )
        )
    log_planner(
        "debug",
        "[capacity_tariff] price_per_kw=%.4f  months=%s",
        price_per_kw,
        [(m.key, round(m.free_import_kw, 3)) for m in months],
    )
    return CapacityTariffSpec(price_per_kw, tuple(months), zone)


def _is_planned(slot: PlannedSlot, now: datetime | None) -> bool:
    """Return whether *slot* still lies ahead, by the rule ``score_plan`` uses."""
    if now is not None:
        return slot_is_future(slot.end, now)
    return slot.recommendation != Recommendations.TimePassed.value


def month_usage(
    slots: Sequence[PlannedSlot],
    spec: CapacityTariffSpec,
    now: datetime | None = None,
) -> dict[MonthKey, MonthUsage]:
    """Return the planned peak of every month of *spec* and what it adds.

    Args:
        slots: A plan's slots, with ``grid_import_kwh`` filled in.
        spec: The capacity tariff of the run.
        now: Current datetime; slots that have ended are left out.  ``None``
            leaves out the slots labelled ``TimePassed`` instead.

    Returns:
        One :class:`MonthUsage` per month of the spec, in the spec's order.
    """
    free_kw = {month.key: month.free_import_kw for month in spec.months}
    planned = dict.fromkeys(free_kw, 0.0)
    added = dict.fromkeys(free_kw, 0.0)
    for slot in slots:
        if not _is_planned(slot, now):
            continue
        key = spec.month_key(slot.start)
        hours = slot_duration_hours(slot.start, slot.end)
        if key not in free_kw or hours <= 1e-9:
            continue
        import_kwh = float(slot.grid_import_kwh)
        planned[key] = max(planned[key], import_kwh / hours)
        above_kwh = import_kwh - free_kw[key] * hours
        if above_kwh > SCORE_TOLERANCE_KWH:
            added[key] = max(added[key], above_kwh / hours)
    return {key: MonthUsage(planned[key], added[key]) for key in free_kw}


def capacity_tariff_cost(
    slots: Sequence[PlannedSlot],
    spec: CapacityTariffSpec | None,
    now: datetime | None = None,
) -> float:
    """Return what the plan adds to the capacity bill, in the price currency.

    Per month the highest planned slot import above the free level, priced
    once at ``spec.price_per_kw``.  Undiscounted, like the MILP term.

    Args:
        slots: A plan's slots, with ``grid_import_kwh`` filled in.
        spec: The capacity tariff of the run, or ``None`` when it is off.
        now: Current datetime, as :func:`month_usage` takes it.

    Returns:
        The cost, ``0.0`` without a spec.
    """
    if spec is None:
        return 0.0
    usage = month_usage(slots, spec, now)
    return spec.price_per_kw * sum(month.added_peak_kw for month in usage.values())


def summarize_capacity_tariff(
    spec: CapacityTariffSpec | None,
    slots: Sequence[PlannedSlot],
    now: datetime,
) -> dict[str, Any] | None:
    """Return the capacity tariff record of a finished plan, for diagnostics.

    Args:
        spec: The capacity tariff of the run, or ``None`` when it is off.
        slots: The published plan's slots.
        now: Timezone-aware current datetime.

    Returns:
        ``None`` when the tariff is off.  Otherwise the price per kW, the
        plan's total added cost and, per month, the measured peak, the
        billable peak, the free import level, the planned peak, the peak the
        plan adds and its cost.
    """
    if spec is None:
        return None
    usage = month_usage(slots, spec, now)
    months: list[dict[str, Any]] = [
        {
            "month": f"{month.key[0]:04d}-{month.key[1]:02d}",
            "measured_peak_kw": (
                None
                if month.measured_peak_kw is None
                else round(month.measured_peak_kw, 3)
            ),
            "billable_peak_kw": round(month.billable_peak_kw, 3),
            "free_import_kw": round(month.free_import_kw, 3),
            "planned_peak_kw": round(usage[month.key].planned_peak_kw, 3),
            "added_peak_kw": round(usage[month.key].added_peak_kw, 3),
            "cost": round(spec.price_per_kw * usage[month.key].added_peak_kw, 4),
        }
        for month in spec.months
    ]
    return {
        "price_per_kw": round(spec.price_per_kw, 4),
        "cost": round(
            spec.price_per_kw * sum(used.added_peak_kw for used in usage.values()), 4
        ),
        "months": months,
    }
