"""Diagnostic sensor for the grid charge power per battery temperature (issue #1513).

State is the grid charge power, in W, the plan in force was made with: the
limit the planner got, or the maximum charging power when it got none.
The attributes say where that limit came from, the battery temperature and
its band, and the learned power, sample count and newest sample per band.
``grid_charge_limit_reason`` says why the learned power was not used:
``disabled``, ``no_temperature``, ``learning`` or ``not_limiting``.
"""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfPower

from custom_components.hsem.coordinator import HSEMDataUpdateCoordinator
from custom_components.hsem.devices import HSEMDevice
from custom_components.hsem.entity import HSEMCoordinatorEntity, HSEMEntity
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.utils.charge_power_limit import resolve_grid_charge_limit
from custom_components.hsem.utils.charge_rate_learner import (
    MAX_SAMPLE_AGE,
    MIN_SAMPLES,
    ChargeRateLearner,
)
from custom_components.hsem.utils.datetime_utils import now as hsem_now
from custom_components.hsem.utils.sensornames.diagnostics import (
    get_battery_charge_rate_sensor_entity_id,
    get_battery_charge_rate_sensor_unique_id,
)


class HSEMBatteryChargeRateSensor(HSEMCoordinatorEntity, SensorEntity, HSEMEntity):
    """Diagnostic sensor exposing the planned and learned grid charge power."""

    _attr_icon = "mdi:battery-charging-high"
    _attr_has_entity_name = True
    _attr_translation_key = "battery_charge_rate"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0
    _unrecorded_attributes = frozenset({"bands"})

    def __init__(
        self,
        config_entry: ConfigEntry,
        coordinator: HSEMDataUpdateCoordinator,
    ) -> None:
        """Initialise the battery charge rate sensor.

        Args:
            config_entry: The HSEM config entry.
            coordinator: The shared :class:`HSEMDataUpdateCoordinator`.
        """
        HSEMCoordinatorEntity.__init__(self, coordinator)
        HSEMEntity.__init__(self, config_entry)
        self._hsem_device = HSEMDevice.BATTERY_ENERGY
        self._attr_unique_id = get_battery_charge_rate_sensor_unique_id(
            config_entry.entry_id
        )
        self.entity_id = get_battery_charge_rate_sensor_entity_id()

    @property
    @override
    def should_poll(self) -> bool:
        """No polling — driven by the coordinator."""
        return False

    @property
    @override
    def native_value(self) -> float | None:
        """Return the grid charge power the plan in force used, in W."""
        inp: PlannerInput | None = getattr(
            self.coordinator, "_last_planner_input", None
        )
        if inp is None:
            return None
        limit_w = inp.battery_max_grid_charge_power_w
        max_w = inp.battery_max_charge_power_w
        if limit_w is None or limit_w <= 0.0 or limit_w >= max_w:
            return round(max_w)
        return round(limit_w)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the limit's source, the temperature and the bands."""
        learner: ChargeRateLearner | None = getattr(
            self.coordinator, "_charge_rate_learner", None
        )
        data = self.coordinator.data
        if learner is None or data is None or data.cfg is None or data.live is None:
            return None
        now = hsem_now()
        limit = resolve_grid_charge_limit(data.cfg, data.live, learner, now)
        return {
            "enabled": data.cfg.batteries_cold_charge_limit_enabled,
            "temperature_entity": data.cfg.huawei_solar_batteries_temperature,
            **limit.as_attributes(),
            "min_samples_per_band": MIN_SAMPLES,
            "max_sample_age_days": MAX_SAMPLE_AGE.days,
            "bands": learner.bands(now),
        }
