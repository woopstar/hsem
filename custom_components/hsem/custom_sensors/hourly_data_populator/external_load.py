"""External load forecast population (issue #1524).

Runs after the house-load forecast is in the recommendation slots and puts
the forecast of an independently controlled load (see
:mod:`custom_components.hsem.models.external_load_forecast`) into the slots
it covers.

The house-load forecast is built from history, and that history holds the
load on the hours it ran before.  Adding the external forecast on top would
count the load twice, so the load's own history is taken out first:

- **Rolling averages.**  The four house windows of the slot's hour each lose
  the load's average over the same window, and the rest is blended with the
  configured weights by
  :func:`~custom_components.hsem.planner.slot_population.weighted_avg_consumption`.
  That is the forecast the average sensors would give for a house without
  the load.
- **ML forecast.**  The forecast is one value per slot, so it loses the
  load's 14-day average of the slot's hour.

The load's history comes from the long-term statistics of its power sensor
(:func:`device_windows_by_hour`).  Without that sensor, or for an hour it has
no statistics for, nothing is taken out and the external forecast is added to
the house forecast as it is.

A slot the forecast does not cover is left untouched: it keeps the
whole-house forecast, which still holds the load's usual consumption.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from custom_components.hsem.models.external_load_forecast import (
    ExternalLoadInterval,
    external_load_in_slot,
)
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.planner.slot_population import weighted_avg_consumption

#: Average energy of the load in one hour block, in kWh, over the newest
#: 1, 3, 7 and 14 days that have statistics.
type DeviceWindows = tuple[float, float, float, float]

_WINDOW_DAYS = (1, 3, 7, 14)


@dataclass(frozen=True, slots=True)
class ExternalLoadPopulation:
    """Outcome of one external load forecast pass.

    Attributes:
        slots: Number of slots that carry the external forecast.
        forecast_kwh: External forecast energy in those slots (kWh).
        replaced_kwh: Energy of the load's own history taken out of the
            house forecast of those slots (kWh).
    """

    slots: int = 0
    forecast_kwh: float = 0.0
    replaced_kwh: float = 0.0


def device_windows_by_hour(
    blocks: Mapping[tuple[str, int], float],
) -> dict[int, DeviceWindows]:
    """Return the load's window averages per hour block.

    The windows hold the newest days with a value, like the house average
    sensors do: a day without statistics does not shorten a window.

    Args:
        blocks: Energy in kWh per ``(ISO date, hour)`` in local time.

    Returns:
        ``(1d, 3d, 7d, 14d)`` averages in kWh per hour (0-23).  An hour
        without any value is absent.
    """
    by_hour: dict[int, list[tuple[str, float]]] = {}
    for (day, hour), energy in blocks.items():
        by_hour.setdefault(hour, []).append((day, energy))
    windows: dict[int, DeviceWindows] = {}
    for hour, days in by_hour.items():
        newest_first = [energy for _day, energy in sorted(days, reverse=True)]
        w1, w3, w7, w14 = (
            sum(newest_first[:count]) / len(newest_first[:count])
            for count in _WINDOW_DAYS
        )
        windows[hour] = (w1, w3, w7, w14)
    return windows


def _house_load_without_device(
    rec: HourlyRecommendation,
    device: DeviceWindows,
    cfg: SensorConfig,
    *,
    direct_forecast: bool,
) -> float:
    """Return the slot's house forecast without the load's history, in kWh."""
    slots_per_hour = 60.0 / cfg.recommendation_interval_minutes
    if direct_forecast:
        return max(rec.avg_house_consumption_kwh - device[3] / slots_per_hour, 0.0)
    house = (
        rec.avg_house_consumption_1d_kwh,
        rec.avg_house_consumption_3d_kwh,
        rec.avg_house_consumption_7d_kwh,
        rec.avg_house_consumption_14d_kwh,
    )
    h1, h3, h7, h14 = (
        max(window * slots_per_hour - own, 0.0) for window, own in zip(house, device)
    )
    hourly, _outliers = weighted_avg_consumption(
        h1,
        h3,
        h7,
        h14,
        int(cfg.house_consumption_energy_weight_1d),
        int(cfg.house_consumption_energy_weight_3d),
        int(cfg.house_consumption_energy_weight_7d),
        int(cfg.house_consumption_energy_weight_14d),
    )
    return hourly / slots_per_hour


def apply_external_load_forecast(
    recommendations: Sequence[HourlyRecommendation],
    intervals: Sequence[ExternalLoadInterval],
    device_windows: Mapping[int, DeviceWindows],
    cfg: SensorConfig,
    *,
    direct_forecast: bool,
) -> ExternalLoadPopulation:
    """Put the external load forecast into the slots it covers.

    Must run after the house-load forecast is populated and only when that
    succeeded.  A covered slot gets ``avg_house_consumption_kwh`` = the house
    forecast without the load's history + the external forecast, and
    ``external_load_kwh`` = the external forecast.  The four window fields
    keep the house averages.

    Args:
        recommendations: The cycle's recommendation slots, updated in place.
        intervals: The external forecast, without overlap.
        device_windows: The load's window averages per hour block; empty
            when its history is unknown.
        cfg: Current sensor configuration (slot width and window weights).
        direct_forecast: ``avg_house_consumption_kwh`` is a forecast of its
            own (the ML predictor) and not the blend of the window fields.

    Returns:
        How many slots were covered and the energy added and taken out.
    """
    slots = 0
    forecast_kwh = 0.0
    replaced_kwh = 0.0
    for rec in recommendations:
        external = external_load_in_slot(intervals, rec.start, rec.end)
        if external is None:
            continue
        house = rec.avg_house_consumption_kwh
        device = device_windows.get(rec.start.hour)
        if device is not None:
            house = _house_load_without_device(
                rec, device, cfg, direct_forecast=direct_forecast
            )
        replaced_kwh += rec.avg_house_consumption_kwh - house
        rec.avg_house_consumption_kwh = round(house + external, 3)
        rec.external_load_kwh = round(external, 3)
        slots += 1
        forecast_kwh += external
    return ExternalLoadPopulation(
        slots=slots,
        forecast_kwh=round(forecast_kwh, 3),
        replaced_kwh=round(replaced_kwh, 3),
    )
