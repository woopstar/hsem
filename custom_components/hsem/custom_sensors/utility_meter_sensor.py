"""Custom HSEM utility meter sensor with HSEM device metadata.

Wraps Home Assistant's built-in :class:`UtilityMeterSensor` so that all
per-hour energy meters appear on the HSEM device page.
"""

from __future__ import annotations

import inspect
from typing import Any, override

from homeassistant.components.sensor.const import SensorDeviceClass, SensorStateClass
from homeassistant.components.utility_meter.const import (
    DATA_TARIFF_SENSORS,
    DATA_UTILITY,
)
from homeassistant.components.utility_meter.sensor import UtilityMeterSensor
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy

from custom_components.hsem.devices import HSEMDevice
from custom_components.hsem.entity import HSEMEntity


class HSEMUtilityMeterSensor(UtilityMeterSensor, HSEMEntity):
    """Custom Utility Meter Sensor with HSEM device_info.

    Tracks daily energy accumulation per hour block with
    ``state_class=TOTAL`` so the energy dashboard can sum
    across hours correctly.
    """

    _attr_icon = "mdi:counter"

    def __init__(
        self,
        *args: Any,
        id: str,
        e_id: str,
        config_entry: ConfigEntry | None = None,
        **kwargs: Any,
    ) -> None:
        """Initialize the HSEM utility meter sensor.

        Args:
            *args: Positional arguments forwarded to :class:`UtilityMeterSensor`.
            id: Unique ID for the HA entity registry.
            e_id: Entity ID for the sensor.
            config_entry: The HSEM config entry (required).
            **kwargs: Keyword arguments forwarded to :class:`UtilityMeterSensor`.
        """
        # Home Assistant core removed the `hass` parameter from
        # UtilityMeterSensor.__init__ in 2026.8 (home-assistant/core#177603)
        # without listing it as a breaking change, since the class is
        # considered internal API. Only pass `hass` through when the
        # installed HA version still accepts it, so this works on both
        # sides of that change.
        if "hass" not in inspect.signature(UtilityMeterSensor.__init__).parameters:
            kwargs.pop("hass", None)
        UtilityMeterSensor.__init__(self, *args, **kwargs)
        assert config_entry is not None, (
            "config_entry is required for HSEMUtilityMeterSensor"
        )
        HSEMEntity.__init__(self, config_entry)
        self._hsem_device = HSEMDevice.HOURLY_CONSUMPTION
        self._attr_unique_id = id
        self.entity_id = e_id

    @property
    @override
    def unique_id(self) -> str | None:
        return self._attr_unique_id

    @property
    @override
    def native_unit_of_measurement(self) -> str:
        """Return the native unit, falling back to kWh before the source reports.

        ``UtilityMeterSensor`` starts with no native unit and only learns it
        from the first valid source reading. A value can exist before that: a
        restored state saved without a unit, or a scheduled reset that sets
        the meter to 0. HA then converts ``None`` to the kWh display unit
        below and raises ``None is not a recognized energy unit`` while adding
        the entity (#1515). The source is always HSEM's kWh integral sensor,
        so kWh is the correct unit until the source says otherwise.
        """
        return self._attr_native_unit_of_measurement or UnitOfEnergy.KILO_WATT_HOUR

    @override
    async def async_will_remove_from_hass(self) -> None:
        """Drop this meter from HA's utility-meter book-keeping on removal.

        HSEM registers every meter in ``hass.data[DATA_UTILITY]`` so the
        first source reading can initialise it. A reload creates new meter
        instances; without this cleanup the removed ones stay in that list
        and the first reading calls ``start()`` on an entity that no longer
        has ``hass`` (#1515).
        """
        await super().async_will_remove_from_hass()
        utility_data = self.hass.data.get(DATA_UTILITY) or {}
        meter_info = utility_data.get(self._parent_meter)
        if meter_info is None:
            return
        tariff_sensors = meter_info.get(DATA_TARIFF_SENSORS, [])
        if self in tariff_sensors:
            tariff_sensors.remove(self)

    @property  # type: ignore[misc]  # HA stub declares unit_of_measurement as @final
    @override
    def unit_of_measurement(self) -> str:
        return UnitOfEnergy.KILO_WATT_HOUR

    @property
    @override
    def device_class(self) -> SensorDeviceClass:
        return SensorDeviceClass.ENERGY

    @property
    @override
    def state_class(self) -> SensorStateClass:
        return SensorStateClass.TOTAL

    @property
    @override
    def should_poll(self) -> bool:
        return True
