"""Regression tests for #1515: hourly utility meters fail with
``None is not a recognized energy unit``.

``UtilityMeterSensor`` has no native unit until its first valid source
reading, but a value can exist before that (a restored state saved without a
unit, or a scheduled reset to 0). HSEM pins the display unit to kWh, so HA
converted ``None`` -> kWh and raised while adding the entity. These tests use
the real HA ``SensorEntity.state`` path, not a patched one.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest

from homeassistant.components.utility_meter.const import (
    DATA_TARIFF_SENSORS,
    DATA_UTILITY,
)
from homeassistant.const import UnitOfEnergy

from custom_components.hsem.custom_sensors.utility_meter_sensor import (
    HSEMUtilityMeterSensor,
)

SOURCE = "sensor.hsem_house_consumption_energy_03_04_integral"


def _make_sensor() -> HSEMUtilityMeterSensor:
    entry = MagicMock()
    entry.entry_id = "test_entry_id"
    return HSEMUtilityMeterSensor(
        cron_pattern=None,
        delta_values=False,
        meter_offset=timedelta(hours=3),
        meter_type="daily",
        name="utility meter test sensor",
        net_consumption=True,
        parent_meter=SOURCE,
        periodically_resetting=True,
        source_entity=SOURCE,
        tariff_entity=None,
        tariff=None,
        unique_id="utility_unique_id",
        hass=MagicMock(),
        sensor_always_available=True,
        id="utility_unique_id",
        e_id="sensor.utility_test",
        config_entry=entry,
    )


class TestNativeUnitFallback:
    """The meter always reports a valid energy unit."""

    def test_native_unit_defaults_to_kwh_before_first_reading(self) -> None:
        sensor = _make_sensor()

        assert sensor.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR

    def test_state_with_value_but_no_source_unit_does_not_raise(self) -> None:
        """Restored value without a unit (or a reset to 0) must render."""
        sensor = _make_sensor()
        sensor._attr_native_unit_of_measurement = None
        sensor._attr_native_value = Decimal("1.25")

        assert sensor.state == Decimal("1.25")

    def test_reset_value_zero_without_unit_does_not_raise(self) -> None:
        sensor = _make_sensor()
        sensor._attr_native_value = 0

        assert sensor.state == 0

    def test_source_unit_is_used_once_known(self) -> None:
        """A Wh source is still converted to the kWh display unit."""
        sensor = _make_sensor()
        sensor._attr_native_unit_of_measurement = UnitOfEnergy.WATT_HOUR
        sensor._attr_native_value = Decimal(1500)

        assert sensor.native_unit_of_measurement == UnitOfEnergy.WATT_HOUR
        assert sensor.state == 1.5

    def test_restore_data_stores_kwh_unit(self) -> None:
        """Saved restore data carries kWh, healing a unit-less stored state."""
        sensor = _make_sensor()
        sensor._attr_native_value = Decimal(0)

        extra = sensor.extra_restore_state_data

        assert extra.native_unit_of_measurement == UnitOfEnergy.KILO_WATT_HOUR


class TestRemovalCleanup:
    """A removed meter leaves HA's utility-meter book-keeping."""

    @staticmethod
    def _attach(sensor: HSEMUtilityMeterSensor, data: dict[Any, Any]) -> None:
        hass = MagicMock()
        hass.data = data
        sensor.hass = hass

    @pytest.mark.asyncio
    async def test_removed_meter_is_dropped_from_tariff_sensors(self) -> None:
        old, new = _make_sensor(), _make_sensor()
        data: dict[Any, Any] = {
            DATA_UTILITY: {SOURCE: {DATA_TARIFF_SENSORS: [old, new]}}
        }
        self._attach(old, data)

        await old.async_will_remove_from_hass()

        assert data[DATA_UTILITY][SOURCE][DATA_TARIFF_SENSORS] == [new]

    @pytest.mark.asyncio
    async def test_removal_without_book_keeping_is_a_no_op(self) -> None:
        sensor = _make_sensor()
        self._attach(sensor, {})

        await sensor.async_will_remove_from_hass()

    @pytest.mark.asyncio
    async def test_removal_when_not_registered_is_a_no_op(self) -> None:
        sensor, other = _make_sensor(), _make_sensor()
        data: dict[Any, Any] = {DATA_UTILITY: {SOURCE: {DATA_TARIFF_SENSORS: [other]}}}
        self._attach(sensor, data)

        await sensor.async_will_remove_from_hass()

        assert data[DATA_UTILITY][SOURCE][DATA_TARIFF_SENSORS] == [other]
