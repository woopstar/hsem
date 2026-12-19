"""External load forecast for an independently controlled load (issue #1524).

A heat pump, a water heater or another load with a schedule of its own draws
its energy at hours that change from day to day.  An average of the last
days cannot place that energy: the daily total may be right while the hours
are wrong.  The integration that controls the load knows its schedule, so it
can publish the expected consumption in a sensor attribute::

    forecast:
      - start: "2026-12-19T09:00:00+02:00"
        end: "2026-12-19T10:00:00+02:00"
        energy_kwh: 1.5

This module reads that attribute and answers one question per planning slot:
how much energy does the forecast put in it?

- An interval is used as a whole or not at all.  One without a start, an
  end or an energy, with an end at or before its start, longer than
  :data:`MAX_INTERVAL`, with a negative or non-finite energy, or with a mean
  power above :data:`~custom_components.hsem.utils.metering.MAX_METER_KW` is
  left out and counted.
- No value in an entry can raise: a time or a number Python cannot hold is
  an invalid entry like any other.
- Intervals may not overlap.  Of two that do, the one that starts first is
  kept.
- A slot has a value only when the intervals cover it from start to end.
  A slot that is covered in part has none, and the caller keeps its own
  forecast for it.
- An energy of ``0`` is a forecast like any other: the load is expected to
  be off.
- Energy is spread evenly inside an interval, so an hourly interval gives
  each of its four quarter-hour slots a quarter of the energy.

All times are compared in UTC.  A time without a UTC offset is taken as
local time in the zone the caller passes.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, tzinfo

from custom_components.hsem.utils.conversion import convert_to_float
from custom_components.hsem.utils.datetime_utils import utc_key
from custom_components.hsem.utils.metering import MAX_METER_KW

#: Attribute of the forecast sensor that holds the list of intervals.
FORECAST_ATTRIBUTE = "forecast"

#: Longest interval taken as a forecast.  A longer one says nothing about
#: when the energy is used.
MAX_INTERVAL = timedelta(hours=24)

#: Coverage a slot may miss and still count as covered, in seconds.
_COVERAGE_TOLERANCE_S = 1.0


@dataclass(frozen=True, slots=True)
class ExternalLoadInterval:
    """Expected energy of the external load in one interval.

    Attributes:
        start: Start of the interval (UTC).
        end: End of the interval (UTC), after ``start``.
        energy_kwh: Energy the load is expected to use in the interval (kWh).
    """

    start: datetime
    end: datetime
    energy_kwh: float


@dataclass(frozen=True, slots=True)
class ExternalLoadForecast:
    """The intervals read from a forecast attribute.

    Attributes:
        intervals: The valid intervals, ordered by start, without overlap.
        rejected: Number of entries that were left out.
    """

    intervals: tuple[ExternalLoadInterval, ...] = ()
    rejected: int = 0


def _parse_time(value: object, default_tz: tzinfo) -> datetime | None:
    """Return *value* as a UTC time, or ``None`` when it is not a time."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=default_tz)
    try:
        return utc_key(value)
    except OverflowError:
        # A time at the edge of the calendar leaves it when moved to UTC.
        return None


def _parse_energy(value: object) -> float | None:
    """Return *value* as an energy in kWh, or ``None`` when it is not a number."""
    if isinstance(value, bool):
        return None
    try:
        return convert_to_float(value)
    except OverflowError:
        # An integer too large for a float.
        return None


def _parse_interval(entry: object, default_tz: tzinfo) -> ExternalLoadInterval | None:
    """Return one forecast entry as an interval, or ``None`` when it is invalid."""
    if not isinstance(entry, Mapping):
        return None
    start = _parse_time(entry.get("start"), default_tz)
    end = _parse_time(entry.get("end"), default_tz)
    energy = _parse_energy(entry.get("energy_kwh"))
    if start is None or end is None or energy is None:
        return None
    duration = end - start
    if duration <= timedelta(0) or duration > MAX_INTERVAL:
        return None
    hours = duration.total_seconds() / 3600.0
    if not math.isfinite(energy) or energy < 0.0 or energy > MAX_METER_KW * hours:
        return None
    return ExternalLoadInterval(start=start, end=end, energy_kwh=energy)


def parse_external_load_forecast(
    raw: object, default_tz: tzinfo
) -> ExternalLoadForecast:
    """Read the ``forecast`` attribute of an external load forecast sensor.

    Args:
        raw: The attribute value: a list of mappings with ``start``, ``end``
            and ``energy_kwh``.  Anything else gives an empty forecast.
        default_tz: Zone of a ``start`` or ``end`` without a UTC offset.

    Returns:
        The valid intervals and the number of entries left out.  A value
        that is not a list counts as one entry left out, a missing attribute
        (``None``) as none.
    """
    if raw is None:
        return ExternalLoadForecast()
    if isinstance(raw, (str, bytes)) or not isinstance(raw, Sequence):
        return ExternalLoadForecast(rejected=1)

    parsed = [_parse_interval(entry, default_tz) for entry in raw]
    valid = sorted(
        (interval for interval in parsed if interval is not None),
        key=lambda interval: (interval.start, interval.end),
    )
    kept: list[ExternalLoadInterval] = []
    for interval in valid:
        if kept and interval.start < kept[-1].end:
            continue
        kept.append(interval)
    return ExternalLoadForecast(intervals=tuple(kept), rejected=len(parsed) - len(kept))


def external_load_in_slot(
    intervals: Sequence[ExternalLoadInterval], start: datetime, end: datetime
) -> float | None:
    """Return the forecast energy of the slot from *start* to *end*.

    Args:
        intervals: Intervals without overlap, as
            :func:`parse_external_load_forecast` returns them.
        start: Start of the slot (timezone-aware).
        end: End of the slot (timezone-aware).

    Returns:
        The energy in kWh, or ``None`` when the intervals do not cover the
        whole slot.
    """
    slot_start = utc_key(start)
    slot_end = utc_key(end)
    slot_seconds = (slot_end - slot_start).total_seconds()
    if slot_seconds <= 0.0:
        return None
    covered = 0.0
    energy = 0.0
    for interval in intervals:
        overlap = (
            min(interval.end, slot_end) - max(interval.start, slot_start)
        ).total_seconds()
        if overlap <= 0.0:
            continue
        covered += overlap
        energy += (
            interval.energy_kwh
            * overlap
            / (interval.end - interval.start).total_seconds()
        )
    if covered < slot_seconds - _COVERAGE_TOLERANCE_S:
        return None
    return energy
