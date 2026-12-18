"""Live readings of the Huawei ``maximum_discharging_power`` number entity.

The entity carries two different values, and they must stay apart:

- its **state** is the limit HSEM last commanded. The applier lowers it for a
  hold, an EV or the wait-mode reserve, so it is not a capability (issue #592).
- its ``max`` **attribute** is the highest value the hardware accepts. Home
  Assistant rejects a write above it (issue #1291).

The charge-side readings live here too: the charging power's own maximum
(issue #1364), the grid charge maximum power (issue #1500) and the battery
temperature (issue #1513).  ``state_collector.py`` is at the file limit.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.const import UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError

from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.conversion import convert_to_float
from custom_components.hsem.utils.ha_helpers import (
    entity_attribute_float,
    ha_get_entity_state_and_convert,
    normalize_entity_float,
)


def read_max_discharge_power(
    sensor: Any,  # NOSONAR -- HA internal type; circular import risk
    cfg: SensorConfig,
    state: LiveState,
    reader: Callable[..., Any],
) -> None:
    """Read the commanded discharge limit and the entity's own maximum.

    Args:
        sensor: The working-mode sensor, used for ``hass`` access.
        cfg: Current sensor configuration.
        state: Live state to fill. A missing commanded limit is recorded as a
            critical missing entity; a missing ``max`` attribute is not, since
            the capacity table still gives a limit.
        reader: Read closure ``(entity_id, "float", label=...) -> Any`` that
            returns ``None`` for an unconfigured or unreadable entity.
    """
    entity_id = cfg.huawei_solar_batteries_maximum_discharging_power
    max_discharge_w = convert_to_float(
        reader(entity_id, "float", label="max_discharging_power")
    )
    if max_discharge_w is None:
        state.add_missing_entity(
            "Critical: battery max discharge power returned None (unavailable/invalid)"
        )
    state.huawei_batteries_max_discharge_power_w = max_discharge_w
    state.huawei_batteries_max_discharge_power_limit_w = entity_attribute_float(
        sensor, entity_id, "max"
    )
    _read_second_max_discharge_power(sensor, cfg, state)


def _read_second_max_discharge_power(
    sensor: Any,  # NOSONAR -- HA internal type; circular import risk
    cfg: SensorConfig,
    state: LiveState,
) -> None:
    """Read the second stack's discharging-power entity (issue #1521).

    The entity is optional, so an unconfigured or unreadable one is ``None``
    and never a missing entity.  The combined ``max`` of both entities bounds
    the battery's total discharge power
    (``LiveState.huawei_batteries_max_discharge_power_total_limit_w``).

    Args:
        sensor: The working-mode sensor, used for ``hass`` access.
        cfg: Current sensor configuration.
        state: Live state to fill.
    """
    entity_id = cfg.huawei_solar_batteries_maximum_discharging_power_2
    if entity_id:
        try:
            state.huawei_batteries_2_max_discharge_power_w = convert_to_float(
                ha_get_entity_state_and_convert(sensor, entity_id, "float", 0)
            )
        except HomeAssistantError, ValueError, TypeError, AttributeError:
            state.huawei_batteries_2_max_discharge_power_w = None
        state.huawei_batteries_2_max_discharge_power_limit_w = entity_attribute_float(
            sensor, entity_id, "max"
        )
    state.huawei_batteries_2_max_discharge_power_configured = bool(entity_id)


def read_max_charge_power_limit(
    sensor: Any,  # NOSONAR -- HA internal type; circular import risk
    cfg: SensorConfig,
    state: LiveState,
) -> None:
    """Read the charging-power entity's own maximum and the charge inputs.

    Also reads the grid charge maximum power for the planner (issue #1500)
    and the battery temperature (issue #1513).

    The ``max`` attribute is the hardware capability the top-up charge power
    is scaled against and restored to; the entity's state is a commanded
    value that HSEM itself writes, so it must never serve as the reference.

    Args:
        sensor: The working-mode sensor, used for ``hass`` access.
        cfg: Current sensor configuration.
        state: Live state to fill; a missing attribute is left as ``None``
            and the scaling then skips its write.
    """
    state.huawei_batteries_max_charge_power_limit_w = entity_attribute_float(
        sensor, cfg.huawei_solar_batteries_maximum_charging_power, "max"
    )
    state.huawei_batteries_grid_charge_setting_w = _grid_charge_setting_w(sensor, cfg)
    state.battery_temperature_c = _battery_temperature_c(sensor, cfg)


def _battery_temperature_c(
    sensor: Any,  # NOSONAR -- HA internal type; circular import risk
    cfg: SensorConfig,
) -> float | None:
    """Return the battery temperature in °C for the charge limit (issue #1513).

    The entity is optional, so an unconfigured or unreadable one gives
    ``None`` and never a missing entity.  A sensor in °F is converted.

    Args:
        sensor: The working-mode sensor, used for ``hass`` access.
        cfg: Current sensor configuration.
    """
    entity_id = cfg.huawei_solar_batteries_temperature
    if not entity_id:
        return None
    try:
        value = convert_to_float(
            ha_get_entity_state_and_convert(sensor, entity_id, "float", 2)
        )
    except HomeAssistantError, ValueError, TypeError, AttributeError:
        return None
    return normalize_entity_float(
        sensor,
        entity_id,
        value,
        UnitOfTemperature.CELSIUS,
        label="battery_temperature",
    )


def _grid_charge_setting_w(
    sensor: Any,  # NOSONAR -- HA internal type; circular import risk
    cfg: SensorConfig,
) -> float | None:
    """Return the user's grid charge maximum power for the planner (issue #1500).

    The entity is optional, so an unconfigured or unreadable one is no limit
    and never a missing entity.  With phase-aware charging on HSEM writes the
    entity from the live phase headroom every cycle (issue #831).  Reading
    that back would make a small write the ceiling of the next plan, so the
    planner gets no limit then.

    Args:
        sensor: The working-mode sensor, used for ``hass`` access.
        cfg: Current sensor configuration.

    Returns:
        The entity's state in Watts, or ``None``.
    """
    entity_id = cfg.huawei_solar_batteries_grid_charge_maximum_power
    if cfg.phase_aware_charging_enabled or not entity_id:
        return None
    try:
        return convert_to_float(
            ha_get_entity_state_and_convert(sensor, entity_id, "float", 3)
        )
    except HomeAssistantError, ValueError, TypeError, AttributeError:
        return None
