"""How long the battery lasts without the grid, and the plan's lowest SoC (issue #1533).

Two questions the plan's slots answer without any solver work:

- :func:`battery_runtime` — "how long does the battery last?".  The slots
  are walked from now with the forecast house load minus the forecast PV and
  **no grid**: a deficit is taken from the battery, a surplus charges it, and
  the walk ends when the stored energy reaches the end-of-discharge SoC.  The
  live power is not used: it jumps with every appliance.
- :func:`planned_minimum` — the lowest SoC the plan in force reaches, which
  is a different number: the plan imports from the grid.

The walk is an estimate, not a backup guarantee.  It supplies the whole
forecast house load, leaves planned EV charging out, and knows nothing of
the inverter's backup power limit or of which circuits are on the backup
output.

Pure functions with no Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import takewhile
from math import inf

from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.planner.hindsight_scoring import SiteLimits
from custom_components.hsem.utils.datetime_utils import slot_is_future, utc_key
from custom_components.hsem.utils.units import (
    hours_ahead,
    remaining_slot_fraction,
    slot_duration_hours,
)

#: Why a sensor has no value: no plan covers the time from now on.
REASON_NO_PLAN = "no_plan"
#: Why a sensor has no value: the battery's SoC or capacity is not known.
REASON_BATTERY_STATE_UNKNOWN = "battery_state_unknown"
#: Why "lasts until" has no time: the battery is not empty at the horizon end.
REASON_LASTS_PAST_HORIZON = "lasts_past_horizon"

_EPS_KWH = 1e-9


@dataclass(frozen=True)
class BatteryRuntime:
    """When the battery is empty if nothing is imported from the grid.

    Attributes:
        reason: Why there is no ``empty_at``, else ``None``.
        empty_at: When the stored energy reaches the end-of-discharge SoC.
        hours_remaining: Hours from now to ``empty_at``.
        available_kwh: AC energy the battery can deliver now, down to the
            end-of-discharge SoC and after the discharge loss.
        horizon_end: End of the last slot the walk covered.
        soc_at_horizon_end_pct: SoC the walk ends with when the battery
            lasts past the horizon.
    """

    reason: str | None = None
    empty_at: datetime | None = None
    hours_remaining: float | None = None
    available_kwh: float | None = None
    horizon_end: datetime | None = None
    soc_at_horizon_end_pct: float | None = None

    @property
    def horizon_reached(self) -> bool:
        """Return whether the battery lasts past the end of the horizon."""
        return self.reason == REASON_LASTS_PAST_HORIZON


@dataclass(frozen=True)
class PlannedMinimum:
    """The lowest SoC the plan in force reaches from now on.

    Attributes:
        reason: Why there is no value, else ``None``.
        soc_pct: The lowest SoC, in percent of the rated capacity.
        at: When the plan reaches it: now, or the end of a slot.
        horizon_end: End of the last planned slot.
    """

    reason: str | None = None
    soc_pct: float | None = None
    at: datetime | None = None
    horizon_end: datetime | None = None


def planned_slots(
    slots: Sequence[HourlyRecommendation], now: datetime
) -> list[HourlyRecommendation]:
    """Return the slots the plan covers from *now* on, in time order.

    A slot without a recommendation has not been through the planner: its
    PV value is still the source's power and its SoC is the default.  The
    plan ends at the first such slot.

    Args:
        slots: The recommendation slots of the cycle.
        now: Current time.
    """
    ahead = sorted(
        (slot for slot in slots if slot_is_future(slot.end, now)),
        key=lambda slot: utc_key(slot.start),
    )
    return list(takewhile(lambda slot: slot.recommendation is not None, ahead))


def _power_cap_kwh(limit_kw: float, hours: float) -> float:
    """Return the energy a power limit allows in *hours*; none means no cap."""
    return limit_kw * hours if limit_kw > 0.0 else inf


def battery_runtime(
    slots: Sequence[HourlyRecommendation],
    *,
    now: datetime,
    soc_pct: float | None,
    site: SiteLimits | None,
    has_pv: Callable[[datetime], bool] = lambda start: True,
) -> BatteryRuntime:
    """Return when the battery is empty with the forecast load, PV and no grid.

    The house load is the slot's load without the EV energy still embedded
    in it; planned EV charging is left out.  The slot *now* counts only for
    the part of it that is left.  Charge and discharge are held to the
    battery's power limits and efficiencies, and a surplus never fills past
    the charging cut-off SoC.

    Args:
        slots: The recommendation slots of the cycle, with the plan applied.
        now: Current time.
        soc_pct: The battery's SoC now, in percent of the rated capacity.
        site: The installation's limits, as the planner was configured.
        has_pv: Whether the slot starting at the given time has a PV
            forecast.  The walk ends before the first slot that has none:
            its PV would count as zero.

    Returns:
        The time the battery is empty, or the reason there is none.
    """
    ahead = list(takewhile(lambda slot: has_pv(slot.start), planned_slots(slots, now)))
    if site is None or not ahead:
        return BatteryRuntime(reason=REASON_NO_PLAN)
    if soc_pct is None or site.rated_kwh <= 0.0:
        return BatteryRuntime(reason=REASON_BATTERY_STATE_UNKNOWN)

    floor = site.rated_kwh * site.min_soc_pct / 100.0
    stored = site.rated_kwh * soc_pct / 100.0
    ceiling = max(site.rated_kwh * site.max_soc_pct / 100.0, stored)
    available = max(stored - floor, 0.0) * site.discharge_efficiency
    if stored <= floor + _EPS_KWH:
        return BatteryRuntime(empty_at=now, hours_remaining=0.0, available_kwh=0.0)

    # Slot boundaries carry a fixed offset and *now* a ZoneInfo.  The walk
    # runs in UTC so every difference is a physical duration (issue #1160).
    clock = now.astimezone(UTC)
    for slot in ahead:
        start = max(slot.start.astimezone(UTC), clock)
        hours = hours_ahead(start, slot.end)
        share = remaining_slot_fraction(
            hours, slot_duration_hours(slot.start, slot.end)
        )
        house = slot.avg_house_consumption_kwh - max(slot.ev_accounted_load_kwh, 0.0)
        net = (house - slot.solcast_pv_estimate_kwh) * share
        if net > 0.0:
            drawn = (
                min(net, _power_cap_kwh(site.max_discharge_kw, hours))
                / site.discharge_efficiency
            )
            if stored - drawn <= floor + _EPS_KWH:
                left = hours * min((stored - floor) / drawn, 1.0)
                empty_at = start + timedelta(hours=left)
                return BatteryRuntime(
                    empty_at=empty_at.astimezone(now.tzinfo),
                    hours_remaining=hours_ahead(clock, empty_at),
                    available_kwh=available,
                    horizon_end=ahead[-1].end,
                )
            stored -= drawn
        else:
            charged = (
                min(-net, _power_cap_kwh(site.max_charge_kw, hours))
                * site.charge_efficiency
            )
            stored = min(stored + charged, ceiling)
    return BatteryRuntime(
        reason=REASON_LASTS_PAST_HORIZON,
        available_kwh=available,
        horizon_end=ahead[-1].end,
        soc_at_horizon_end_pct=stored / site.rated_kwh * 100.0,
    )


def planned_minimum(
    slots: Sequence[HourlyRecommendation],
    *,
    now: datetime,
    soc_pct: float | None,
) -> PlannedMinimum:
    """Return the lowest SoC of the plan in force, and when it is reached.

    The plan's SoC is the one at the end of each slot.  The SoC now counts
    too: a battery that only charges from here is at its lowest now.  The
    earliest time wins a tie.

    Args:
        slots: The recommendation slots of the cycle, with the plan applied.
        now: Current time.
        soc_pct: The battery's SoC now, or ``None`` when it is not known.

    Returns:
        The lowest planned SoC, or the reason there is none.
    """
    ahead = planned_slots(slots, now)
    if not ahead:
        return PlannedMinimum(reason=REASON_NO_PLAN)
    points = [(slot.estimated_battery_soc_pct, slot.end) for slot in ahead]
    if soc_pct is not None:
        points.insert(0, (soc_pct, now))
    lowest, at = min(points, key=lambda point: point[0])
    return PlannedMinimum(soc_pct=lowest, at=at, horizon_end=ahead[-1].end)
