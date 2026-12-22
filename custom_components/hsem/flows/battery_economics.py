"""Config flow step for battery economics and planner hysteresis.

This module covers battery depreciation, round-trip efficiency, and
planner anti-flapping hysteresis settings — both plan-level (issue #372)
and window-level (issue #315).
"""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.helpers.selector import selector

from custom_components.hsem.const import (
    PLANNER_SOLVER_TIME_LIMIT_MAX_S,
    PLANNER_SOLVER_TIME_LIMIT_MIN_S,
)
from custom_components.hsem.utils.config_validator import merge_errors, validate_price
from custom_components.hsem.utils.misc import get_config_value
from custom_components.hsem.utils.schema import vol


async def get_battery_economics_step_schema(  # NOSONAR
    config_entry: ConfigEntry | None,
) -> vol.Schema:
    """Return the data schema for the 'battery_economics' step.

    Args:
        config_entry: Existing config entry (used during options flow editing)
            or ``None`` for the initial config flow.

    Returns:
        A ``vol.Schema`` with number/selector inputs for battery economics
        and planner hysteresis.
    """
    return vol.Schema(
        {
            vol.Required(
                "hsem_batteries_purchase_price",
                default=get_config_value(config_entry, "hsem_batteries_purchase_price"),
            ): selector(
                {
                    "number": {
                        "min": 0,
                        "max": 100000,
                        "step": 100,
                        "mode": "box",
                    }
                }
            ),
            vol.Required(
                "hsem_batteries_expected_cycles",
                default=get_config_value(
                    config_entry, "hsem_batteries_expected_cycles"
                ),
            ): selector(
                {
                    "number": {
                        "min": 1,
                        "max": 20000,
                        "step": 100,
                        "mode": "box",
                    }
                }
            ),
            vol.Required(
                "hsem_batteries_cycle_cost",
                default=get_config_value(config_entry, "hsem_batteries_cycle_cost"),
            ): selector(
                {
                    "number": {
                        "min": 0,
                        "max": 1,
                        "step": 0.001,
                        "mode": "box",
                    }
                }
            ),
            vol.Required(
                "hsem_batteries_capacity_loss_pct",
                default=get_config_value(
                    config_entry, "hsem_batteries_capacity_loss_pct"
                ),
            ): selector(
                {
                    "number": {
                        "min": 10,
                        "max": 50,
                        "step": 1,
                        "unit_of_measurement": PERCENTAGE,
                        "mode": "slider",
                    }
                }
            ),
            vol.Required(
                "hsem_batteries_charge_efficiency",
                default=get_config_value(
                    config_entry, "hsem_batteries_charge_efficiency"
                ),
            ): selector(
                {
                    "number": {
                        "min": 50,
                        "max": 100,
                        "step": 1,
                        "unit_of_measurement": PERCENTAGE,
                        "mode": "slider",
                    }
                }
            ),
            vol.Required(
                "hsem_batteries_discharge_efficiency",
                default=get_config_value(
                    config_entry, "hsem_batteries_discharge_efficiency"
                ),
            ): selector(
                {
                    "number": {
                        "min": 50,
                        "max": 100,
                        "step": 1,
                        "unit_of_measurement": PERCENTAGE,
                        "mode": "slider",
                    }
                }
            ),
            # --- Plan with the measured round trip (issue #1431) ---
            vol.Required(
                "hsem_batteries_learned_efficiency_enabled",
                default=bool(
                    get_config_value(
                        config_entry, "hsem_batteries_learned_efficiency_enabled"
                    )
                ),
            ): selector({"boolean": {}}),
            # --- Grid charge power at the battery temperature (#1513) ---
            vol.Required(
                "hsem_batteries_cold_charge_limit_enabled",
                default=bool(
                    get_config_value(
                        config_entry, "hsem_batteries_cold_charge_limit_enabled"
                    )
                ),
            ): selector({"boolean": {}}),
            # --- Planner hysteresis (anti-flapping, issues #315 / #372) ---
            vol.Required(
                "hsem_planner_hysteresis_enabled",
                default=get_config_value(
                    config_entry, "hsem_planner_hysteresis_enabled"
                ),
            ): selector({"boolean": {}}),
            vol.Required(
                "hsem_planner_hysteresis_absolute",
                default=get_config_value(
                    config_entry, "hsem_planner_hysteresis_absolute"
                ),
            ): selector(
                {
                    "number": {
                        "min": 0,
                        "max": 1,
                        "step": 0.01,
                        "mode": "box",
                    }
                }
            ),
            vol.Required(
                "hsem_planner_hysteresis_percentage",
                default=get_config_value(
                    config_entry, "hsem_planner_hysteresis_percentage"
                ),
            ): selector(
                {
                    "number": {
                        "min": 0,
                        "max": 25,
                        "step": 0.5,
                        "unit_of_measurement": PERCENTAGE,
                        "mode": "slider",
                    }
                }
            ),
            vol.Required(
                "hsem_planner_window_hysteresis_minutes",
                default=get_config_value(
                    config_entry, "hsem_planner_window_hysteresis_minutes"
                ),
            ): selector(
                {
                    "number": {
                        "min": 0,
                        "max": 60,
                        "step": 1,
                        "mode": "box",
                    }
                }
            ),
            # --- MILP solver time limit (issue #1309) ---
            vol.Required(
                "hsem_planner_solver_time_limit_s",
                default=get_config_value(
                    config_entry, "hsem_planner_solver_time_limit_s"
                ),
            ): selector(
                {
                    "number": {
                        "min": PLANNER_SOLVER_TIME_LIMIT_MIN_S,
                        "max": PLANNER_SOLVER_TIME_LIMIT_MAX_S,
                        "step": 0.5,
                        "unit_of_measurement": UnitOfTime.SECONDS,
                        "mode": "box",
                    }
                }
            ),
            # --- Estimated price tail for the end value (issue #1453) ---
            vol.Required(
                "hsem_terminal_price_tail_enabled",
                default=bool(
                    get_config_value(config_entry, "hsem_terminal_price_tail_enabled")
                ),
            ): selector({"boolean": {}}),
            # --- Pre-peak reserve for load-forecast uncertainty (issue #1361) ---
            vol.Required(
                "hsem_load_reserve_enabled",
                default=bool(
                    get_config_value(config_entry, "hsem_load_reserve_enabled")
                ),
            ): selector({"boolean": {}}),
            # --- Nightly replay that recommends the two above (issue #1530) ---
            vol.Required(
                "hsem_settings_replay_enabled",
                default=bool(
                    get_config_value(config_entry, "hsem_settings_replay_enabled")
                ),
            ): selector({"boolean": {}}),
        }
    )


async def validate_battery_economics_input(
    user_input: dict,
) -> dict[str, str]:  # NOSONAR
    """Validate user input for the 'battery_economics' step.

    Args:
        user_input: Dict of field name → value submitted by the user.

    Returns:
        Dict mapping field names to translation error keys; empty on success.
    """
    scalar_required = [
        "hsem_batteries_purchase_price",
        "hsem_batteries_expected_cycles",
        "hsem_batteries_cycle_cost",
        "hsem_batteries_capacity_loss_pct",
        "hsem_batteries_charge_efficiency",
        "hsem_batteries_discharge_efficiency",
        "hsem_batteries_learned_efficiency_enabled",
        "hsem_batteries_cold_charge_limit_enabled",
        "hsem_planner_hysteresis_enabled",
        "hsem_planner_hysteresis_absolute",
        "hsem_planner_hysteresis_percentage",
        "hsem_planner_window_hysteresis_minutes",
        "hsem_planner_solver_time_limit_s",
        "hsem_terminal_price_tail_enabled",
        "hsem_load_reserve_enabled",
        "hsem_settings_replay_enabled",
    ]
    required_errors: dict[str, str] = {
        f: "required" for f in scalar_required if f not in user_input
    }

    price_errors = validate_price(
        user_input,
        "hsem_batteries_purchase_price",
        min_price=0.0,
        max_price=100_000.0,
        allow_negative=False,
    )

    return merge_errors(required_errors, price_errors)
