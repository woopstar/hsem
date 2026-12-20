"""Generic electricity price config/options flow step for HSEM.

Replaces the former ``energidataservice`` step with a provider-agnostic
prices step that supports:

* Import and export price sensors (required)
* Optional separate forecast sensors (e.g. Amber Electric)
* Configurable update interval (15, 30, or 60 minutes)
* A minimum export price slider
* The optional capacity tariff (issue #1535): the tariff per kW of monthly
  grid import peak, the minimum billable capacity, a safety margin and the
  meter's monthly peak sensor

The naming convention uses ``electricity_price`` rather than a specific
provider name so that users of Strømligning, Open Spot Forecast, Energi Data
Service, Nordpool, Amber Electric, or any other price source share the same configuration step.
"""

from __future__ import annotations

import math
from typing import Any

from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.selector import selector

from custom_components.hsem.utils.config_validator import (
    async_validate_entity_ids,
    merge_errors,
    validate_price,
)
from custom_components.hsem.utils.conversion import convert_to_float
from custom_components.hsem.utils.misc import get_config_value, suggested_entity
from custom_components.hsem.utils.schema import vol

# A forecast source may be a binary sensor: Strømligning publishes tomorrow's
# prices on ``binary_sensor.stromligning_tomorrow_*``.
FORECAST_SENSOR_DOMAINS = ["sensor", "binary_sensor"]

#: The meter's monthly peak sensor of the capacity tariff (issue #1535).
#: Optional and clearable: the form leaves a cleared field out of its data,
#: so the options flow stores ``""`` when it is missing.
CAPACITY_TARIFF_PEAK_SENSOR_KEY = "hsem_capacity_tariff_monthly_peak_sensor"

#: ``(key, max, step)`` of the capacity tariff's power fields, in kW.
_CAPACITY_TARIFF_KW_FIELDS = (
    ("hsem_capacity_tariff_min_billable_kw", 100.0, 0.1),
    ("hsem_capacity_tariff_margin_kw", 5.0, 0.05),
)
#: Highest tariff per kW and year the form accepts, in the price currency.
_CAPACITY_TARIFF_MAX_PER_KW_YEAR = 100000.0


def _capacity_tariff_fields(config_entry: ConfigEntry | None) -> dict[vol.Marker, Any]:
    """Return the capacity tariff fields of the prices step (issue #1535)."""
    fields: dict[vol.Marker, Any] = {
        vol.Required(
            "hsem_capacity_tariff_enabled",
            default=bool(
                get_config_value(config_entry, "hsem_capacity_tariff_enabled")
            ),
        ): selector({"boolean": {}}),
        vol.Required(
            "hsem_capacity_tariff_per_kw_year",
            default=get_config_value(config_entry, "hsem_capacity_tariff_per_kw_year"),
        ): selector(
            {
                "number": {
                    "min": 0,
                    "max": _CAPACITY_TARIFF_MAX_PER_KW_YEAR,
                    "step": 0.01,
                    "mode": "box",
                }
            }
        ),
    }
    for key, maximum, step in _CAPACITY_TARIFF_KW_FIELDS:
        fields[vol.Required(key, default=get_config_value(config_entry, key))] = (
            selector(
                {
                    "number": {
                        "min": 0,
                        "max": maximum,
                        "step": step,
                        "mode": "box",
                        "unit_of_measurement": UnitOfPower.KILO_WATT,
                    }
                }
            )
        )
    fields[
        vol.Optional(
            CAPACITY_TARIFF_PEAK_SENSOR_KEY,
            description=suggested_entity(config_entry, CAPACITY_TARIFF_PEAK_SENSOR_KEY),
        )
    ] = selector(
        {"entity": {"domain": "sensor", "device_class": SensorDeviceClass.POWER}}
    )
    return fields


async def get_prices_step_schema(
    config_entry: ConfigEntry | None,
) -> vol.Schema:  # NOSONAR
    """Return the data schema for the 'prices' step.

    Args:
        config_entry: A Home Assistant ``ConfigEntry`` (may be ``None``
            during initial config flow before the entry is created).

    Returns:
        A ``vol.Schema`` with entity selectors for import/export price
        sensors, optional forecast sensors, a minimum export price
        slider, an update-interval dropdown and the capacity tariff fields.
    """
    return vol.Schema(
        {
            vol.Required(
                "hsem_import_electricity_price_sensor",
                default=get_config_value(
                    config_entry, "hsem_import_electricity_price_sensor"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Required(
                "hsem_export_electricity_price_sensor",
                default=get_config_value(
                    config_entry, "hsem_export_electricity_price_sensor"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Optional(
                "hsem_import_electricity_price_forecast_sensor",
                default=get_config_value(
                    config_entry,
                    "hsem_import_electricity_price_forecast_sensor",
                ),
            ): selector({"entity": {"domain": FORECAST_SENSOR_DOMAINS}}),
            vol.Optional(
                "hsem_export_electricity_price_forecast_sensor",
                default=get_config_value(
                    config_entry,
                    "hsem_export_electricity_price_forecast_sensor",
                ),
            ): selector({"entity": {"domain": FORECAST_SENSOR_DOMAINS}}),
            vol.Required(
                "hsem_export_electricity_min_price",
                default=get_config_value(
                    config_entry, "hsem_export_electricity_min_price"
                ),
            ): selector(
                {
                    "number": {
                        "min": -2.00,
                        "max": 2.00,
                        "step": 0.01,
                        "mode": "slider",
                    }
                }
            ),
            vol.Optional(
                "hsem_curtail_pv_below_export_min_price",
                default=get_config_value(
                    config_entry, "hsem_curtail_pv_below_export_min_price"
                ),
            ): selector({"boolean": {}}),
            vol.Required(
                "hsem_export_fee_per_kwh",
                default=get_config_value(config_entry, "hsem_export_fee_per_kwh"),
            ): selector(
                {
                    "number": {
                        "min": 0.00,
                        "max": 1.00,
                        "step": 0.001,
                        "mode": "slider",
                    }
                }
            ),
            vol.Required(
                "hsem_electricity_price_update_interval",
                default=str(
                    get_config_value(
                        config_entry, "hsem_electricity_price_update_interval"
                    )
                ),
            ): selector(
                {
                    "select": {
                        "multiple": False,
                        "translation_key": "update_interval_minutes",
                        "mode": "list",
                        "options": [
                            "15",
                            "30",
                            "60",
                        ],
                    }
                }
            ),
            **_capacity_tariff_fields(config_entry),
        }
    )


async def validate_prices_input(
    hass: HomeAssistant, user_input: dict
) -> dict[str, str]:
    """Validate user input for the 'prices' step.

    Args:
        hass: Home Assistant instance (used for entity existence checks).
        user_input: Raw user-supplied dict from the config/options form.

    Returns:
        A dict of field → error-key; empty dict when validation passes.
    """
    entity_errors = await async_validate_entity_ids(
        hass,
        user_input,
        required_fields=[
            "hsem_import_electricity_price_sensor",
            "hsem_export_electricity_price_sensor",
        ],
        optional_fields=[CAPACITY_TARIFF_PEAK_SENSOR_KEY],
    )
    price_errors = validate_price(
        user_input,
        "hsem_export_electricity_min_price",
        min_price=-2.0,
        max_price=2.0,
        allow_negative=True,
    )
    fee_errors = validate_price(
        user_input,
        "hsem_export_fee_per_kwh",
        min_price=0.0,
        max_price=1.0,
        allow_negative=False,
    )
    required_errors: dict[str, str] = {}
    for field in (
        "hsem_export_electricity_min_price",
        "hsem_export_fee_per_kwh",
        "hsem_electricity_price_update_interval",
    ):
        if field not in user_input:
            required_errors[field] = "required"
    return merge_errors(
        entity_errors,
        price_errors,
        fee_errors,
        required_errors,
        _capacity_tariff_errors(user_input),
    )


def _capacity_tariff_errors(user_input: dict) -> dict[str, str]:
    """Return the errors of the capacity tariff fields (issue #1535).

    The numbers must be finite and inside the range their field offers.  A
    capacity tariff that is switched on needs a tariff above zero, or it
    would price nothing.
    """
    errors: dict[str, str] = {}
    limits = (
        ("hsem_capacity_tariff_per_kw_year", _CAPACITY_TARIFF_MAX_PER_KW_YEAR),
        *((key, maximum) for key, maximum, _step in _CAPACITY_TARIFF_KW_FIELDS),
    )
    values: dict[str, float] = {}
    for key, maximum in limits:
        if key not in user_input:
            continue
        value = convert_to_float(user_input[key])
        if value is None or not math.isfinite(value) or not 0.0 <= value <= maximum:
            errors[key] = "capacity_tariff_out_of_range"
        else:
            values[key] = value
    if (
        user_input.get("hsem_capacity_tariff_enabled") is True
        and "hsem_capacity_tariff_per_kw_year" not in errors
        and values.get("hsem_capacity_tariff_per_kw_year", 0.0) <= 1e-9
    ):
        errors["hsem_capacity_tariff_per_kw_year"] = "capacity_tariff_price_required"
    return errors
