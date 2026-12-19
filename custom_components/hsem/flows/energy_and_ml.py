"""Config flow step for energy entities and ML consumption settings.

Combines daily plan-vs-actual energy meter configuration with the ML
consumption prediction toggle.  When ML is enabled, the house consumption
energy sensor is the data source for the ridge regression predictor and the
step rejects ML without it (issue #1497).  An optional temperature sensor improves weather-driven load
predictions, and an optional weather forecast entity lets future prediction
slots use forecast temperatures instead of a single broadcast value. The
same weather forecast entity can also drive an opt-in wind-chill index
feature (wind history/forecast derived from it, no dedicated wind sensor
needed).

The step also takes the two optional entities of the external load forecast
(issue #1524): a sensor that publishes the expected consumption of an
independently controlled load, and the power sensor of that load.  They work
with the rolling averages and with ML alike.
"""

from typing import Any

from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.selector import selector

from custom_components.hsem.utils.misc import get_config_value, optional_entity_id
from custom_components.hsem.utils.schema import vol

#: Optional entities of this step that can be emptied again.  The form
#: leaves a cleared field out of its data, so the options flow stores ``""``
#: for each of them that is missing (issues #1450, #1524).
CLEARABLE_ENTITY_KEYS = (
    "hsem_battery_ac_power_entity",
    "hsem_external_load_forecast_entity",
    "hsem_external_load_power_entity",
)


def _suggested(config_entry: ConfigEntry | None, key: str) -> dict[str, str] | None:
    """Return the saved entity as a suggestion, so the field can be emptied.

    Unset, the option is ``vol.UNDEFINED``, which Home Assistant cannot send
    to the frontend: the suggestion is left out then.
    """
    entity_id = optional_entity_id(get_config_value(config_entry, key))
    return {"suggested_value": entity_id} if entity_id else None


async def get_energy_and_ml_step_schema(  # NOSONAR
    config_entry: ConfigEntry | None,
) -> vol.Schema:
    """Return the data schema for the 'energy_and_ml' step.

    Includes energy meter entities for plan-vs-actual tracking AND
    the ML consumption prediction settings.
    """
    return vol.Schema(
        {
            # --- Energy meter entities (daily plan-vs-actual + ML data source) ---
            vol.Optional(
                "hsem_grid_import_energy_entity",
                default=get_config_value(
                    config_entry, "hsem_grid_import_energy_entity"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Optional(
                "hsem_grid_export_energy_entity",
                default=get_config_value(
                    config_entry, "hsem_grid_export_energy_entity"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Optional(
                "hsem_pv_energy_entity",
                default=get_config_value(config_entry, "hsem_pv_energy_entity"),
            ): selector({"entity": {"domain": "sensor"}}),
            # Optional and clearable (suggested value, not default): only the
            # monthly AC-side round-trip loss uses it (issue #1450).
            vol.Optional(
                "hsem_battery_ac_power_entity",
                description=_suggested(config_entry, "hsem_battery_ac_power_entity"),
            ): selector({"entity": {"domain": "sensor"}}),
            # --- ML consumption prediction ---
            vol.Required(
                "hsem_ml_consumption_enabled",
                default=bool(
                    get_config_value(config_entry, "hsem_ml_consumption_enabled")
                ),
            ): selector({"boolean": {}}),
            vol.Optional(
                "hsem_ml_consumption_energy_entity",
                default=get_config_value(
                    config_entry, "hsem_ml_consumption_energy_entity"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Required(
                "hsem_ml_consumption_history_days",
                default=get_config_value(
                    config_entry, "hsem_ml_consumption_history_days"
                ),
            ): selector(
                {
                    "number": {
                        "min": 7,
                        "max": 90,
                        "step": 1,
                        "unit_of_measurement": UnitOfTime.DAYS,
                        "mode": "slider",
                    }
                }
            ),
            vol.Required(
                "hsem_ml_consumption_sequential",
                default=bool(
                    get_config_value(config_entry, "hsem_ml_consumption_sequential")
                ),
            ): selector({"boolean": {}}),
            vol.Optional(
                "hsem_ml_consumption_temperature_entity",
                default=get_config_value(
                    config_entry, "hsem_ml_consumption_temperature_entity"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Optional(
                "hsem_ml_consumption_weather_forecast_entity",
                default=get_config_value(
                    config_entry, "hsem_ml_consumption_weather_forecast_entity"
                ),
            ): selector({"entity": {"domain": "weather"}}),
            vol.Required(
                "hsem_ml_consumption_wind_chill_enabled",
                default=bool(
                    get_config_value(
                        config_entry, "hsem_ml_consumption_wind_chill_enabled"
                    )
                ),
            ): selector({"boolean": {}}),
            vol.Required(
                "hsem_ml_consumption_wind_chill_reference_temperature",
                default=get_config_value(
                    config_entry,
                    "hsem_ml_consumption_wind_chill_reference_temperature",
                ),
            ): selector(
                {
                    "number": {
                        "min": 10,
                        "max": 26,
                        "step": 0.5,
                        "unit_of_measurement": "°C",
                        "mode": "slider",
                    }
                }
            ),
            # --- External load forecast (issue #1524), optional and clearable ---
            vol.Optional(
                "hsem_external_load_forecast_entity",
                description=_suggested(
                    config_entry, "hsem_external_load_forecast_entity"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Optional(
                "hsem_external_load_power_entity",
                description=_suggested(config_entry, "hsem_external_load_power_entity"),
            ): selector(
                {
                    "entity": {
                        "domain": "sensor",
                        "device_class": SensorDeviceClass.POWER,
                    }
                }
            ),
        }
    )


async def validate_energy_and_ml_input(  # NOSONAR
    _hass: HomeAssistant,
    user_input: dict[str, Any],
) -> dict[str, str]:
    """Validate user input for the 'energy_and_ml' step.

    ML consumption needs the house consumption energy sensor.  The grid
    import meter is not house consumption on a site with a battery or PV, so
    it is not a fallback (issue #1497).

    Args:
        _hass: The Home Assistant instance (unused).
        user_input: The submitted form data.

    Returns:
        Errors keyed by field; empty when the input is valid.
    """
    if user_input.get("hsem_ml_consumption_enabled") and not optional_entity_id(
        user_input.get("hsem_ml_consumption_energy_entity")
    ):
        return {"hsem_ml_consumption_energy_entity": "ml_consumption_sensor_required"}
    return {}
