"""Config flow step for Huawei Solar device and entity selections.

This step contains only the Huawei-specific device and entity selectors.
Battery economics (purchase price, expected cycles, cycle cost, efficiencies)
have been moved to the separate ``battery_economics`` step.
"""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.selector import selector

from custom_components.hsem.utils.battery_temperature import (
    find_bms_temperature_entity_id,
)
from custom_components.hsem.utils.config_validator import (
    async_validate_device_ids,
    async_validate_entity_ids,
    merge_errors,
)
from custom_components.hsem.utils.misc import get_config_value, optional_entity_id
from custom_components.hsem.utils.schema import vol


async def get_huawei_solar_step_schema(
    config_entry: ConfigEntry | None,
    hass: HomeAssistant | None = None,
) -> vol.Schema:  # NOSONAR
    """Return the data schema for the 'huawei_solar' step.

    Args:
        config_entry: The entry being reconfigured, or ``None`` on setup.
        hass: Used to suggest the Huawei Solar battery temperature entity
            when none is stored yet (issue #1513), even while it is disabled.
    """
    battery_temperature = optional_entity_id(
        get_config_value(config_entry, "hsem_huawei_solar_batteries_temperature")
    )
    if battery_temperature is None and hass is not None:
        battery_temperature = find_bms_temperature_entity_id(hass)
    max_discharging_power_2 = optional_entity_id(
        get_config_value(
            config_entry, "hsem_huawei_solar_batteries_maximum_discharging_power_2"
        )
    )
    return vol.Schema(
        {
            vol.Required(
                "hsem_huawei_solar_device_id_inverter_1",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_device_id_inverter_1"
                ),
            ): selector({"device": {"integration": "huawei_solar"}}),
            vol.Optional(
                "hsem_huawei_solar_device_id_inverter_2",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_device_id_inverter_2"
                ),
            ): selector({"device": {"integration": "huawei_solar"}}),
            vol.Required(
                "hsem_huawei_solar_device_id_batteries",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_device_id_batteries"
                ),
            ): selector({"device": {"integration": "huawei_solar"}}),
            vol.Optional(
                "hsem_huawei_solar_device_id_batteries_2",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_device_id_batteries_2"
                ),
            ): selector({"device": {"integration": "huawei_solar"}}),
            vol.Optional(
                "hsem_huawei_solar_device_id_tou_controller",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_device_id_tou_controller"
                ),
            ): selector({"device": {"integration": "huawei_solar"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_working_mode",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_batteries_working_mode"
                ),
            ): selector({"entity": {"domain": "select"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_state_of_capacity",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_batteries_state_of_capacity"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            # Optional and clearable (suggested value, not default): EMMA
            # systems have no active power control sensor (issue #1120).
            vol.Optional(
                "hsem_huawei_solar_inverter_active_power_control",
                description={
                    "suggested_value": get_config_value(
                        config_entry,
                        "hsem_huawei_solar_inverter_active_power_control",
                    )
                },
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_maximum_charging_power",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_batteries_maximum_charging_power"
                ),
            ): selector({"entity": {"domain": "number"}}),
            vol.Optional(
                "hsem_huawei_solar_batteries_maximum_discharging_power",
                default=get_config_value(
                    config_entry,
                    "hsem_huawei_solar_batteries_maximum_discharging_power",
                ),
            ): selector({"entity": {"domain": "number"}}),
            # Optional and clearable (suggested value, not default): only a
            # second battery stack on a second inverter has one (issue #1521).
            vol.Optional(
                "hsem_huawei_solar_batteries_maximum_discharging_power_2",
                description=(
                    {"suggested_value": max_discharging_power_2}
                    if max_discharging_power_2
                    else None
                ),
            ): selector({"entity": {"domain": "number"}}),
            vol.Optional(
                "hsem_huawei_solar_batteries_grid_charge_maximum_power",
                default=get_config_value(
                    config_entry,
                    "hsem_huawei_solar_batteries_grid_charge_maximum_power",
                ),
            ): selector({"entity": {"domain": "number"}}),
            vol.Optional(
                "hsem_huawei_solar_batteries_charge_discharge_power",
                default=get_config_value(
                    config_entry,
                    "hsem_huawei_solar_batteries_charge_discharge_power",
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            # Optional and clearable (suggested value, not default): only the
            # grid charge power per temperature uses it (issue #1513).
            vol.Optional(
                "hsem_huawei_solar_batteries_temperature",
                description=(
                    {"suggested_value": battery_temperature}
                    if battery_temperature
                    else None
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_grid_charge_cutoff_soc",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_batteries_grid_charge_cutoff_soc"
                ),
            ): selector({"entity": {"domain": "number"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_charging_cutoff_capacity",
                default=get_config_value(
                    config_entry,
                    "hsem_huawei_solar_batteries_charging_cutoff_capacity",
                ),
            ): selector({"entity": {"domain": "number"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_end_of_discharge_soc",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_batteries_end_of_discharge_soc"
                ),
            ): selector({"entity": {"domain": "number"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_tou_charging_and_discharging_periods",
                default=get_config_value(
                    config_entry,
                    "hsem_huawei_solar_batteries_tou_charging_and_discharging_periods",
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_rated_capacity",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_batteries_rated_capacity"
                ),
            ): selector({"entity": {"domain": ["sensor", "input_number"]}}),
            vol.Required(
                "hsem_huawei_solar_batteries_forcible_charge",
                default=get_config_value(
                    config_entry, "hsem_huawei_solar_batteries_forcible_charge"
                ),
            ): selector({"entity": {"domain": "sensor"}}),
            vol.Required(
                "hsem_huawei_solar_batteries_excess_pv_energy_use_in_tou",
                default=get_config_value(
                    config_entry,
                    "hsem_huawei_solar_batteries_excess_pv_energy_use_in_tou",
                ),
            ): selector({"entity": {"domain": "select"}}),
        }
    )


async def validate_huawei_solar_input(
    hass: HomeAssistant, user_input: dict
) -> dict[str, str]:
    """Validate user input for the 'huawei_solar' step."""
    # --- entity existence ---
    entity_errors = await async_validate_entity_ids(
        hass,
        user_input,
        required_fields=[
            "hsem_huawei_solar_batteries_working_mode",
            "hsem_huawei_solar_batteries_state_of_capacity",
            "hsem_huawei_solar_batteries_maximum_charging_power",
            "hsem_huawei_solar_batteries_grid_charge_cutoff_soc",
            "hsem_huawei_solar_batteries_charging_cutoff_capacity",
            "hsem_huawei_solar_batteries_tou_charging_and_discharging_periods",
            "hsem_huawei_solar_batteries_rated_capacity",
            "hsem_huawei_solar_batteries_excess_pv_energy_use_in_tou",
            "hsem_huawei_solar_batteries_end_of_discharge_soc",
        ],
        optional_fields=[
            "hsem_huawei_solar_inverter_active_power_control",
            "hsem_huawei_solar_batteries_maximum_discharging_power",
            "hsem_huawei_solar_batteries_maximum_discharging_power_2",
            "hsem_huawei_solar_batteries_grid_charge_maximum_power",
            "hsem_huawei_solar_batteries_charge_discharge_power",
            "hsem_huawei_solar_batteries_temperature",
        ],
    )

    # --- device existence ---
    device_errors = await async_validate_device_ids(
        hass,
        user_input,
        required_fields=["hsem_huawei_solar_device_id_inverter_1"],
        optional_fields=[
            "hsem_huawei_solar_device_id_inverter_2",
            "hsem_huawei_solar_device_id_batteries",
            "hsem_huawei_solar_device_id_batteries_2",
            "hsem_huawei_solar_device_id_tou_controller",
        ],
    )

    return merge_errors(entity_errors, device_errors)
