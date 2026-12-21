"""Capacity tariff settings and the meter's monthly peak (issue #1535).

The Home Assistant side of the capacity tariff: the options of the config
entry, the month's grid import peak from the meter, and the fields both
become on the planner input.  The pricing itself is pure planner code in
:mod:`custom_components.hsem.planner.capacity_tariff`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.const import UnitOfPower
from homeassistant.exceptions import HomeAssistantError

from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.conversion import (
    convert_to_boolean,
    convert_to_float,
)
from custom_components.hsem.utils.ha_helpers import (
    ha_get_entity_state_and_convert,
    normalize_entity_float,
)
from custom_components.hsem.utils.misc import get_config_value, optional_entity_id


@dataclass
class MonthPeakMemory:
    """The last monthly peak the meter reported in the running month.

    A meter that drops out for a while must not make the planner forget a
    peak it has already read: without one the month counts from the minimum
    billable capacity and the plan gives up cheap import it could have had.
    The memory lasts until the month changes or Home Assistant restarts.

    Attributes:
        month: ``(year, month)`` the remembered peak belongs to.
        peak_kw: The last reading of that month in kW, or ``None``.
    """

    month: tuple[int, int] | None = None
    peak_kw: float | None = None

    def update(self, now: datetime, reading_kw: float | None) -> float | None:
        """Take in this cycle's reading and return the month's peak to plan with.

        Args:
            now: Timezone-aware current datetime, in the local time zone.
            reading_kw: The meter's monthly peak in kW, or ``None`` when the
                sensor has no usable state.

        Returns:
            The reading, or the last one of the same month when there is
            none.  ``None`` when the month has had no reading yet.
        """
        month = (now.year, now.month)
        if month != self.month:
            self.month = month
            self.peak_kw = None
        if reading_kw is not None:
            # The newest reading replaces the old one, higher or lower: a
            # meter still showing last month's peak in the first seconds of
            # a month is corrected by its next state.
            self.peak_kw = reading_kw
        return self.peak_kw


def _non_negative_option(config_entry: Any, key: str) -> float:
    """Return a numeric option as a finite float of at least zero."""
    value = convert_to_float(get_config_value(config_entry, key))
    if value is None or not math.isfinite(value):
        return 0.0
    return max(value, 0.0)


def apply_capacity_tariff_config(cfg: SensorConfig, config_entry: Any) -> None:
    """Read the capacity tariff options of *config_entry* into *cfg*.

    Args:
        cfg: The sensor configuration being built.
        config_entry: The Home Assistant config entry, or ``None``.
    """
    cfg.capacity_tariff_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_capacity_tariff_enabled")
    )
    cfg.capacity_tariff_per_kw_year = _non_negative_option(
        config_entry, "hsem_capacity_tariff_per_kw_year"
    )
    cfg.capacity_tariff_min_billable_kw = _non_negative_option(
        config_entry, "hsem_capacity_tariff_min_billable_kw"
    )
    cfg.capacity_tariff_margin_kw = _non_negative_option(
        config_entry, "hsem_capacity_tariff_margin_kw"
    )
    cfg.capacity_tariff_monthly_peak_sensor = optional_entity_id(
        get_config_value(config_entry, "hsem_capacity_tariff_monthly_peak_sensor")
    )


def _read_peak_kw(coordinator: Any, entity_id: str) -> float | None:
    """Return the peak sensor's state in kW, or ``None`` without a usable one."""
    try:
        raw = ha_get_entity_state_and_convert(coordinator, entity_id, "float", 3)
    except HomeAssistantError:
        return None
    peak_kw = normalize_entity_float(
        coordinator,
        entity_id,
        convert_to_float(raw),
        UnitOfPower.KILO_WATT,
        label="capacity_tariff_monthly_peak",
    )
    if peak_kw is None or not math.isfinite(peak_kw) or peak_kw < 0.0:
        return None
    return peak_kw


def read_month_peak_kw(
    coordinator: Any, cfg: SensorConfig, now: datetime
) -> float | None:
    """Return the running month's grid import peak from the meter, in kW.

    Args:
        coordinator: The coordinator, which exposes ``hass`` and keeps the
            :class:`MonthPeakMemory` between cycles.
        cfg: Current sensor configuration.
        now: Timezone-aware current datetime, in the local time zone.

    Returns:
        The peak in kW.  ``None`` when the capacity tariff is off, no peak
        sensor is configured, or the sensor has had no usable state this
        month.
    """
    entity_id = cfg.capacity_tariff_monthly_peak_sensor
    if not cfg.capacity_tariff_enabled or not entity_id:
        return None
    memory = getattr(coordinator, "_capacity_tariff_peak", None)
    if not isinstance(memory, MonthPeakMemory):
        memory = coordinator._capacity_tariff_peak = MonthPeakMemory()
    return memory.update(now, _read_peak_kw(coordinator, entity_id))


def capacity_tariff_input(
    cfg: SensorConfig, month_peak_kw: float | None
) -> dict[str, Any]:
    """Return the capacity tariff fields of the planner input.

    Args:
        cfg: Current sensor configuration.
        month_peak_kw: The running month's peak from the meter, in kW.

    Returns:
        Keyword arguments for :class:`PlannerInput`.
    """
    return {
        "capacity_tariff_enabled": cfg.capacity_tariff_enabled is True,
        "capacity_tariff_per_kw_year": cfg.capacity_tariff_per_kw_year,
        "capacity_tariff_min_billable_kw": cfg.capacity_tariff_min_billable_kw,
        "capacity_tariff_margin_kw": cfg.capacity_tariff_margin_kw,
        "capacity_tariff_month_peak_kw": month_peak_kw,
    }
