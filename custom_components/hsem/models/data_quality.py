"""Dataclass for structured diagnostics about planning input completeness."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class DataQuality:
    """Structured diagnostics about the completeness of planning inputs.

    Populated by :func:`~custom_components.hsem.planner.engine.run_planner`
    after aligning price and PV series, then enriched by the coordinator with
    house-load forecast readiness.  All ``missing_*`` fields list wall-clock
    hours (0-23) for which data was absent.

    Attributes:
        tomorrow_price_missing_hours:
            Hours in tomorrow's slot grid (day_offset=1) that had no price data.
            Empty list means tomorrow price data is complete (or the
            planning horizon does not reach tomorrow).
        tomorrow_pv_missing_hours:
            Hours in tomorrow's slot grid (day_offset=1) that had no PV
            forecast data.  Empty list means complete (or not required).
        day2_price_missing_hours:
            Hours in the day-after-tomorrow slot grid (day_offset=2) that
            had no price data.  Empty when horizon is < 48 h or data is
            complete.
        day2_pv_missing_hours:
            Hours in the day-after-tomorrow slot grid (day_offset=2) that
            had no PV forecast data.
        today_price_missing_hours:
            Hours in today's slot grid that had no price data.
        today_pv_missing_hours:
            Hours in today's slot grid that had no PV forecast data.
        horizon_has_tomorrow:
            ``True`` when the planning horizon extends into tomorrow
            (``interval_length_hours`` > 24 or effectively spans midnight).
        horizon_days:
            Number of distinct calendar days covered by the horizon
            (1 = today only, 2 = today + tomorrow, 3 = today + 2 future days).
        load_forecast_ready:
            True only when the consumption source provided a complete, finite
            future load profile that passed coordinator readiness checks.
        load_forecast_reason:
            Machine-readable reason the load profile was rejected, or None
            when it is ready.
        load_forecast_missing_hours:
            Hours (0-23) whose rolling-average consumption sensors had no
            stored sample this cycle (issue #1110).
        load_forecast_estimated_hours:
            Missing hours that were filled with the conservative neighbour
            estimate so planning could continue.  Non-empty makes
            :attr:`is_complete` False.
        external_load_forecast_status:
            Outcome of the external load forecast this cycle (issue #1524):
            ``ok``, ``sensor_unavailable``, ``invalid_forecast``,
            ``no_forecast`` or ``error``.  ``None`` when no forecast sensor is
            configured.
            It never makes the report incomplete: without the external
            forecast the house-load forecast is used as it is.
        external_load_forecast_slots:
            Number of slots that carry the external load forecast.
        external_load_forecast_kwh:
            External forecast energy in those slots (kWh).
        external_load_replaced_kwh:
            Energy of the load's own history that was taken out of the
            house-load forecast of those slots (kWh).
    """

    tomorrow_price_missing_hours: list[int] = field(default_factory=list)
    tomorrow_pv_missing_hours: list[int] = field(default_factory=list)
    day2_price_missing_hours: list[int] = field(default_factory=list)
    day2_pv_missing_hours: list[int] = field(default_factory=list)
    today_price_missing_hours: list[int] = field(default_factory=list)
    today_pv_missing_hours: list[int] = field(default_factory=list)
    horizon_has_tomorrow: bool = False
    horizon_days: int = 1
    load_forecast_ready: bool = True
    load_forecast_reason: str | None = None
    load_forecast_missing_hours: list[int] = field(default_factory=list)
    load_forecast_estimated_hours: list[int] = field(default_factory=list)
    external_load_forecast_status: str | None = None
    external_load_forecast_slots: int = 0
    external_load_forecast_kwh: float = 0.0
    external_load_replaced_kwh: float = 0.0

    @property
    def is_complete(self) -> bool:
        """Return ``True`` when no missing data was detected."""
        return self.load_forecast_ready and not (
            self.load_forecast_estimated_hours
            or self.tomorrow_price_missing_hours
            or self.tomorrow_pv_missing_hours
            or self.day2_price_missing_hours
            or self.day2_pv_missing_hours
            or self.today_price_missing_hours
            or self.today_pv_missing_hours
        )

    def as_dict(self) -> dict[str, Any]:
        """Serialise the quality report to a plain dict for HA attributes.

        Returns:
            A JSON-safe dictionary representation of the data quality report.
        """
        return {
            "is_complete": self.is_complete,
            "horizon_has_tomorrow": self.horizon_has_tomorrow,
            "horizon_days": self.horizon_days,
            "load_forecast_ready": self.load_forecast_ready,
            "load_forecast_reason": self.load_forecast_reason,
            "load_forecast_missing_hours": sorted(self.load_forecast_missing_hours),
            "load_forecast_estimated_hours": sorted(self.load_forecast_estimated_hours),
            "external_load_forecast_status": self.external_load_forecast_status,
            "external_load_forecast_slots": self.external_load_forecast_slots,
            "external_load_forecast_kwh": self.external_load_forecast_kwh,
            "external_load_replaced_kwh": self.external_load_replaced_kwh,
            "tomorrow_price_missing_hours": sorted(self.tomorrow_price_missing_hours),
            "tomorrow_pv_missing_hours": sorted(self.tomorrow_pv_missing_hours),
            "day2_price_missing_hours": sorted(self.day2_price_missing_hours),
            "day2_pv_missing_hours": sorted(self.day2_pv_missing_hours),
            "today_price_missing_hours": sorted(self.today_price_missing_hours),
            "today_pv_missing_hours": sorted(self.today_pv_missing_hours),
        }
