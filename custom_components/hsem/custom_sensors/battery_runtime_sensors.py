"""Diagnostic sensors: how long the battery lasts and the plan's lowest SoC (issue #1533).

``sensor.hsem_battery_lasts_until``
    When the battery is empty with the forecast house load, the forecast PV
    and no grid (``utils/battery_runtime.py``).  ``unknown`` with the reason
    ``lasts_past_horizon`` when it is not empty at the end of the plan; the
    ``lasts_at_least_until`` attribute then holds that end.

``sensor.hsem_battery_planned_minimum``
    The lowest SoC the plan in force reaches from now on, with the time in
    the ``at`` attribute.

Both are worked out from the slots and the planner input of the last cycle,
so they follow every coordinator update and cost no solver work.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory

from custom_components.hsem.coordinator import HSEMDataUpdateCoordinator
from custom_components.hsem.devices import HSEMDevice
from custom_components.hsem.entity import HSEMCoordinatorEntity, HSEMEntity
from custom_components.hsem.models.forecast_coverage import ForecastCoverage
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.planner.hindsight_scoring import SiteLimits
from custom_components.hsem.utils.battery_runtime import (
    BatteryRuntime,
    PlannedMinimum,
    battery_runtime,
    planned_minimum,
)
from custom_components.hsem.utils.datetime_utils import now as hsem_now
from custom_components.hsem.utils.sensornames.diagnostics import (
    get_battery_lasts_until_sensor_entity_id,
    get_battery_lasts_until_sensor_unique_id,
    get_battery_planned_minimum_sensor_entity_id,
    get_battery_planned_minimum_sensor_unique_id,
)
from custom_components.hsem.utils.units import hours_ahead
from custom_components.hsem.utils.unknown_reason import unknown_reason_attributes

#: The "lasts until" time is rounded down to this many minutes.  The forecast
#: is not exact to the minute, and a state that moves every cycle fills the
#: recorder (issue #1099).
ROUND_MINUTES = 5


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _rounded(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


class _BatteryRuntimeSensor(HSEMCoordinatorEntity, SensorEntity, HSEMEntity):
    """What the two sensors share: the plan, the battery and the limits."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Hours counted from "now" and the SoC at the end of the walk change on
    # every cycle (issue #1099).
    _unrecorded_attributes = frozenset(
        {"hours_remaining", "hours_until", "soc_at_horizon_end_pct"}
    )

    def __init__(
        self,
        config_entry: ConfigEntry,
        coordinator: HSEMDataUpdateCoordinator,
    ) -> None:
        """Initialise the sensor.

        Args:
            config_entry: The HSEM config entry.
            coordinator: The shared :class:`HSEMDataUpdateCoordinator`.
        """
        HSEMCoordinatorEntity.__init__(self, coordinator)
        HSEMEntity.__init__(self, config_entry)
        self._hsem_device = HSEMDevice.BATTERY_ENERGY

    @property
    @override
    def should_poll(self) -> bool:
        """No polling — driven by the coordinator."""
        return False

    def _slots(self) -> list[HourlyRecommendation]:
        """Return the cycle's planned slots, empty when the cycle has no plan.

        Without a load forecast the planner does not run: the battery is
        held and only the slot now carries a recommendation.  That hold is
        not a plan, and its slots carry no load to walk.
        """
        data = self.coordinator.data
        if data is None or not data.data_quality.load_forecast_ready:
            return []
        return data.hourly_recommendations

    def _soc_pct(self) -> float | None:
        """Return the battery's SoC as the cycle read it."""
        data = self.coordinator.data
        if data is None or data.live is None:
            return None
        return data.live.huawei_batteries_soc_pct

    def _site(self) -> SiteLimits | None:
        """Return the limits the plan in force was made with."""
        inp: PlannerInput | None = getattr(
            self.coordinator, "_last_planner_input", None
        )
        return None if inp is None else SiteLimits.from_planner_input(inp)


class HSEMBatteryLastsUntilSensor(_BatteryRuntimeSensor):
    """When the battery is empty with the forecast load and PV and no grid."""

    _attr_icon = "mdi:battery-clock"
    _attr_translation_key = "battery_lasts_until"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self,
        config_entry: ConfigEntry,
        coordinator: HSEMDataUpdateCoordinator,
    ) -> None:
        """Initialise the sensor.

        Args:
            config_entry: The HSEM config entry.
            coordinator: The shared :class:`HSEMDataUpdateCoordinator`.
        """
        super().__init__(config_entry, coordinator)
        self._attr_unique_id = get_battery_lasts_until_sensor_unique_id(
            config_entry.entry_id
        )
        self.entity_id = get_battery_lasts_until_sensor_entity_id()

    def _runtime(self) -> BatteryRuntime:
        coverage: ForecastCoverage | None = getattr(
            self.coordinator, "_forecast_coverage", None
        )
        return battery_runtime(
            self._slots(),
            now=hsem_now(),
            soc_pct=self._soc_pct(),
            site=self._site(),
            has_pv=(lambda start: True) if coverage is None else coverage.has_pv,
        )

    @property
    @override
    def native_value(self) -> datetime | None:
        """Return when the battery is empty, rounded down to five minutes."""
        empty_at = self._runtime().empty_at
        if empty_at is None:
            return None
        return empty_at.replace(second=0, microsecond=0) - timedelta(
            minutes=empty_at.minute % ROUND_MINUTES
        )

    @property
    def unknown_reason(self) -> str | None:
        """Return why the state is unknown, ``None`` when it has a value."""
        return self._runtime().reason

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the hours left, the energy available and the horizon."""
        runtime = self._runtime()
        site = self._site()
        return {
            "hours_remaining": _rounded(runtime.hours_remaining, 2),
            "available_kwh": _rounded(runtime.available_kwh, 2),
            "horizon_reached": runtime.horizon_reached,
            "lasts_at_least_until": (
                _iso(runtime.horizon_end) if runtime.horizon_reached else None
            ),
            "soc_at_horizon_end_pct": _rounded(runtime.soc_at_horizon_end_pct, 1),
            "cutoff_soc_pct": None if site is None else site.min_soc_pct,
            **unknown_reason_attributes(runtime.reason),
        }


class HSEMBatteryPlannedMinimumSensor(_BatteryRuntimeSensor):
    """The lowest SoC the plan in force reaches from now on."""

    _attr_icon = "mdi:battery-arrow-down-outline"
    _attr_translation_key = "battery_planned_minimum"
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(
        self,
        config_entry: ConfigEntry,
        coordinator: HSEMDataUpdateCoordinator,
    ) -> None:
        """Initialise the sensor.

        Args:
            config_entry: The HSEM config entry.
            coordinator: The shared :class:`HSEMDataUpdateCoordinator`.
        """
        super().__init__(config_entry, coordinator)
        self._attr_unique_id = get_battery_planned_minimum_sensor_unique_id(
            config_entry.entry_id
        )
        self.entity_id = get_battery_planned_minimum_sensor_entity_id()

    def _minimum(self) -> PlannedMinimum:
        return planned_minimum(self._slots(), now=hsem_now(), soc_pct=self._soc_pct())

    @property
    @override
    def native_value(self) -> float | None:
        """Return the lowest planned SoC in percent."""
        return _rounded(self._minimum().soc_pct, 1)

    @property
    def unknown_reason(self) -> str | None:
        """Return why the state is unknown, ``None`` when it has a value."""
        return self._minimum().reason

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return when the minimum is reached and the end of the plan."""
        now = hsem_now()
        minimum = planned_minimum(self._slots(), now=now, soc_pct=self._soc_pct())
        site = self._site()
        return {
            "at": _iso(minimum.at),
            "hours_until": (
                None if minimum.at is None else round(hours_ahead(now, minimum.at), 2)
            ),
            "cutoff_soc_pct": None if site is None else site.min_soc_pct,
            "horizon_end": _iso(minimum.horizon_end),
            **unknown_reason_attributes(minimum.reason),
        }
