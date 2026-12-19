"""External load forecast in the update cycle (issue #1524).

:class:`ExternalLoadForecaster` reads the two optional entities of the
feature and applies the forecast to the cycle's recommendation slots:

- ``hsem_external_load_forecast_entity``: a sensor whose ``forecast``
  attribute lists the expected energy of an independently controlled load
  (see :mod:`custom_components.hsem.models.external_load_forecast`).
- ``hsem_external_load_power_entity``: the measured power of that load.  Its
  hourly long-term statistics say how much of the house history is the
  load's own, so that share can be taken out before the forecast is added
  (see :mod:`.custom_sensors.hourly_data_populator.external_load`).

The feature can only add information.  Without a forecast sensor nothing
runs.  A sensor that is unavailable, an attribute that is missing or
invalid, and every slot the forecast does not cover leave the house-load
forecast as it was.  An error nobody foresaw is caught and reported as
:data:`STATUS_ERROR`: an optional input must never stop the update cycle.
The outcome of each cycle is an
:class:`ExternalLoadReport`, published in ``data_quality`` and logged when it
changes.

Statistics are read at most once per :data:`PROFILE_REFRESH`.  They are
asked for in W, and only while the power sensor's state has a power unit:
Home Assistant converts statistics by the unit of the current state, so a
sensor without one cannot be trusted to be in W.  A failed read is logged
and not repeated until the next refresh.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

import homeassistant.util.dt as dt_util
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    STATE_UNAVAILABLE,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant

from custom_components.hsem.custom_sensors.hourly_data_populator.external_load import (
    DeviceWindows,
    apply_external_load_forecast,
    device_windows_by_hour,
)
from custom_components.hsem.ml.statistics_reader import StatisticsReader
from custom_components.hsem.models.external_load_forecast import (
    FORECAST_ATTRIBUTE,
    parse_external_load_forecast,
)
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.datetime_utils import cache_is_fresh
from custom_components.hsem.utils.logger import async_log
from custom_components.hsem.utils.metering import MAX_METER_KW
from custom_components.hsem.utils.unit_normalize import unit_is_convertible

#: Days of statistics read: the longest average window plus the current day.
HISTORY_DAYS = 15

#: How long the load's history is kept before the statistics are read again.
#: Home Assistant compiles hourly statistics once an hour.
PROFILE_REFRESH = timedelta(hours=1)

#: At least one slot carries the external forecast.
STATUS_OK = "ok"
#: The forecast sensor has no state or is unavailable.
STATUS_SENSOR_UNAVAILABLE = "sensor_unavailable"
#: The sensor has a ``forecast`` attribute but no entry in it is valid.
STATUS_INVALID_FORECAST = "invalid_forecast"
#: No valid interval covers a whole slot of the plan.
STATUS_NO_FORECAST = "no_forecast"
#: Reading or applying the forecast raised.
STATUS_ERROR = "error"


@dataclass(frozen=True, slots=True)
class ExternalLoadReport:
    """What the external load forecast did in one cycle.

    Attributes:
        status: One of the ``STATUS_*`` values, or ``None`` when no forecast
            sensor is configured.
        slots: Number of slots that carry the external forecast.
        forecast_kwh: External forecast energy in those slots (kWh).
        replaced_kwh: Energy of the load's own history taken out of the
            house forecast of those slots (kWh).
        rejected_intervals: Number of forecast entries left out as invalid
            or overlapping.
    """

    status: str | None = None
    slots: int = 0
    forecast_kwh: float = 0.0
    replaced_kwh: float = 0.0
    rejected_intervals: int = 0


@dataclass(frozen=True, slots=True)
class _CachedWindows:
    """The load's window averages and what they were read from."""

    fetched_at: datetime
    entity_id: str
    windows: dict[int, DeviceWindows]


def _hour_blocks(means_w: dict[datetime, float]) -> dict[tuple[str, int], float]:
    """Turn hourly mean power in W into kWh per local ``(ISO date, hour)``.

    A mean of W over one hour is Wh.  A negative mean counts as 0 and an hour
    above :data:`~custom_components.hsem.utils.metering.MAX_METER_KW` is left
    out.  Nothing is returned when the Home Assistant time zone is not a
    whole number of hours from UTC: statistics hours would not line up with
    the hour blocks.
    """
    blocks: dict[tuple[str, int], float] = {}
    for hour_start, watts in means_w.items():
        local = dt_util.as_local(hour_start)
        if local.minute:
            return {}
        energy = max(watts, 0.0) / 1000.0
        if energy > MAX_METER_KW:
            continue
        # Both folds of an autumn repeated hour land in the same block, as
        # they do in the house average sensors.
        block = (local.date().isoformat(), local.hour)
        blocks[block] = blocks.get(block, 0.0) + energy
    return blocks


class ExternalLoadForecaster:
    """Applies the external load forecast to a cycle's recommendation slots."""

    def __init__(self) -> None:
        """Start without a cached history and without a logged report."""
        self._cached: _CachedWindows | None = None
        self._last_report: ExternalLoadReport | None = None
        self._reported_power_entity: str | None = None

    async def async_apply(
        self,
        hass: HomeAssistant,
        cfg: SensorConfig,
        recommendations: list[HourlyRecommendation],
        *,
        direct_forecast: bool,
    ) -> ExternalLoadReport:
        """Put the external forecast into the slots it covers.

        Must run after the house-load forecast is populated and only when
        that succeeded.

        Args:
            hass: The Home Assistant instance.
            cfg: Current sensor configuration.
            recommendations: The cycle's recommendation slots, updated in
                place.
            direct_forecast: The house forecast is the ML forecast and not
                the blend of the window averages.

        Returns:
            The report of this cycle.
        """
        try:
            report = await self._async_report(
                hass, cfg, recommendations, direct_forecast=direct_forecast
            )
        except Exception as exc:
            # An optional input must never stop the update cycle.  The error
            # is named once; the status below is logged while it lasts.
            previous = self._last_report
            if previous is None or previous.status != STATUS_ERROR:
                async_log(
                    "warning",
                    "[load] External load forecast from %s raised %s: %r",
                    cfg.external_load_forecast_entity,
                    type(exc).__name__,
                    exc,
                )
            report = ExternalLoadReport(status=STATUS_ERROR)
        self._log_change(cfg, report)
        return report

    async def _async_report(
        self,
        hass: HomeAssistant,
        cfg: SensorConfig,
        recommendations: list[HourlyRecommendation],
        *,
        direct_forecast: bool,
    ) -> ExternalLoadReport:
        """Read the forecast, apply it and say what happened."""
        entity_id = cfg.external_load_forecast_entity
        if not entity_id:
            return ExternalLoadReport()
        state = hass.states.get(entity_id)
        if state is None or state.state == STATE_UNAVAILABLE:
            return ExternalLoadReport(status=STATUS_SENSOR_UNAVAILABLE)

        forecast = parse_external_load_forecast(
            state.attributes.get(FORECAST_ATTRIBUTE), dt_util.get_default_time_zone()
        )
        if not forecast.intervals:
            return ExternalLoadReport(
                status=STATUS_INVALID_FORECAST
                if forecast.rejected
                else STATUS_NO_FORECAST,
                rejected_intervals=forecast.rejected,
            )

        population = apply_external_load_forecast(
            recommendations,
            forecast.intervals,
            await self._async_device_windows(hass, cfg.external_load_power_entity),
            cfg,
            direct_forecast=direct_forecast,
        )
        return ExternalLoadReport(
            status=STATUS_OK if population.slots else STATUS_NO_FORECAST,
            slots=population.slots,
            forecast_kwh=population.forecast_kwh,
            replaced_kwh=population.replaced_kwh,
            rejected_intervals=forecast.rejected,
        )

    async def _async_device_windows(
        self, hass: HomeAssistant, entity_id: str | None
    ) -> dict[int, DeviceWindows]:
        """Return the load's window averages per hour, empty when unknown."""
        if not entity_id or "recorder" not in hass.config.components:
            return {}
        now = dt_util.utcnow()
        cached = self._cached
        if (
            cached is not None
            and cached.entity_id == entity_id
            and cache_is_fresh(cached.fetched_at, now, PROFILE_REFRESH)
        ):
            return cached.windows

        state = hass.states.get(entity_id)
        unit = None if state is None else state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        if not unit_is_convertible(unit, UnitOfPower.WATT):
            # Not cached: the next cycle looks again.
            if self._reported_power_entity != entity_id:
                self._reported_power_entity = entity_id
                async_log(
                    "warning",
                    "[load] External load power sensor %s has no state with a "
                    "power unit (unit=%r), so its history cannot be taken out "
                    "of the house-load forecast.",
                    entity_id,
                    unit,
                )
            return {}
        self._reported_power_entity = None

        windows: dict[int, DeviceWindows] = {}
        try:
            means = await StatisticsReader(hass).read_hourly_mean(
                entity_id, now - timedelta(days=HISTORY_DAYS), now, UnitOfPower.WATT
            )
        except Exception as exc:
            # A recorder or database error must not stop the update cycle.
            # The empty result is cached, so it is logged and asked once.
            async_log(
                "warning",
                "[load] Reading the statistics of the external load power "
                "sensor %s failed, next try in %s: %s: %r",
                entity_id,
                PROFILE_REFRESH,
                type(exc).__name__,
                exc,
            )
        else:
            windows = device_windows_by_hour(_hour_blocks(means))
            async_log(
                "debug",
                "[load] External load history: %d hour block(s) from the "
                "statistics of %s",
                len(windows),
                entity_id,
            )
        self._cached = _CachedWindows(now, entity_id, windows)
        return windows

    def _log_change(self, cfg: SensorConfig, report: ExternalLoadReport) -> None:
        """Log the report when its status or its rejected entries change."""
        previous = self._last_report
        self._last_report = report
        if previous is not None and (
            previous.status,
            previous.rejected_intervals,
        ) == (report.status, report.rejected_intervals):
            return
        if report.status is None:
            return
        entity_id = cfg.external_load_forecast_entity
        if report.status == STATUS_OK:
            async_log(
                "info",
                "[load] External load forecast from %s is used in %d slot(s): "
                "%.3f kWh forecast, %.3f kWh of the load's history taken out "
                "(%d invalid entries left out).",
                entity_id,
                report.slots,
                report.forecast_kwh,
                report.replaced_kwh,
                report.rejected_intervals,
            )
            return
        async_log(
            "warning",
            "[load] External load forecast from %s is not used (%s, %d invalid "
            "entries left out); planning with the house-load forecast alone.",
            entity_id,
            report.status,
            report.rejected_intervals,
        )
