"""Config-entry reader for HSEMWorkingModeSensor.

Single responsibility: read all config-entry options and convert them into
a typed :class:`~custom_components.hsem.models.sensor_config.SensorConfig`
dataclass.

This module has **no** Home Assistant entity I/O — it only reads
``config_entry.options`` via :func:`get_config_value`.  It can therefore be
called synchronously and tested without a running HA instance.
"""

from __future__ import annotations

from typing import Any, cast

from custom_components.hsem.models.sensor_config import (
    EVChargerConfig,
    SensorConfig,
)
from custom_components.hsem.utils.capacity_tariff import apply_capacity_tariff_config
from custom_components.hsem.utils.conversion import (
    convert_months_to_int,
    convert_to_boolean,
    convert_to_float,
    convert_to_int,
)
from custom_components.hsem.utils.ev_economics_deadlines import (
    parse_economics_deadlines,
)
from custom_components.hsem.utils.logger import HSEM_LOGGER
from custom_components.hsem.utils.misc import (
    get_config_value,
    optional_entity_id,
    solver_time_limit_s,
)
from custom_components.hsem.utils.phase_power import (
    normalize_ev_phase_topology,
)
from custom_components.hsem.utils.schema import vol
from custom_components.hsem.utils.solcast_likelihood import DEFAULT_SOLCAST_LIKELIHOOD
from custom_components.hsem.utils.wait_mode_behavior import DEFAULT_WAIT_MODE_BEHAVIOR


def _normalize_optional_device_id(value: Any) -> str | None:
    """Return a valid device ID string or ``None``.

    Existing config entries may store ``vol.UNDEFINED`` for optional device IDs
    that were added after the entry was created.  This helper coerces those
    sentinels — along with empty or whitespace-only strings — to ``None`` so
    downstream code only has to handle a real string or ``None``.
    """
    if value is None or value is vol.UNDEFINED:
        return None
    if isinstance(value, str) and value.strip() == "":
        return None
    return cast(str, value)


def build_sensor_config(
    config_entry: Any,
) -> SensorConfig:  # NOSONAR -- HA ConfigEntry; circular import risk
    """Read all config-entry options and return a populated :class:`SensorConfig`.

    This is a pure synchronous function that reads from ``config_entry.options``
    (or ``.data``) via :func:`get_config_value`.  It performs no I/O and can be
    called from tests with a mock config entry.

    Args:
        config_entry: A Home Assistant ``ConfigEntry`` or any object that
            :func:`get_config_value` accepts.

    Returns:
        A fully populated :class:`SensorConfig`.
    """
    cfg = SensorConfig()

    cfg.read_only = convert_to_boolean(get_config_value(config_entry, "hsem_read_only"))
    cfg.verbose_logging = convert_to_boolean(
        get_config_value(config_entry, "hsem_verbose_logging")
    )
    cfg.extended_attributes = convert_to_boolean(
        get_config_value(config_entry, "hsem_extended_attributes")
    )
    cfg.planner_hysteresis_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_planner_hysteresis_enabled")
    )
    cfg.planner_hysteresis_absolute = (
        convert_to_float(
            get_config_value(config_entry, "hsem_planner_hysteresis_absolute")
        )
        or 0.0
    )
    cfg.planner_hysteresis_percentage = (
        convert_to_float(
            get_config_value(config_entry, "hsem_planner_hysteresis_percentage")
        )
        or 0.0
    )
    cfg.planner_window_hysteresis_minutes = (
        convert_to_int(
            get_config_value(config_entry, "hsem_planner_window_hysteresis_minutes")
        )
        or 0
    )
    cfg.planner_solver_time_limit_s = solver_time_limit_s(
        get_config_value(config_entry, "hsem_planner_solver_time_limit_s")
    )
    cfg.terminal_price_tail_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_terminal_price_tail_enabled")
    )
    cfg.load_reserve_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_load_reserve_enabled")
    )
    cfg.settings_replay_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_settings_replay_enabled")
    )
    apply_capacity_tariff_config(cfg, config_entry)  # issue #1535
    _update_interval = convert_to_int(
        get_config_value(config_entry, "hsem_update_interval")
    )
    cfg.update_interval = _update_interval if _update_interval is not None else 5
    _rec_interval_min = convert_to_int(
        get_config_value(config_entry, "hsem_recommendation_interval_minutes")
    )
    cfg.recommendation_interval_minutes = (
        _rec_interval_min if _rec_interval_min is not None else 15
    )
    _rec_interval_len = convert_to_int(
        get_config_value(config_entry, "hsem_recommendation_interval_length")
    )
    if _rec_interval_len is not None and _rec_interval_len > 48:
        # The 72-hour option was removed (issue #1002): spot prices are
        # never published that far ahead, so the tail had no real data.
        # Clamp legacy stored values to the longest supported horizon.
        HSEM_LOGGER.warning(
            "hsem_recommendation_interval_length=%d is no longer supported; "
            "clamping to 48 hours (issue #1002).",
            _rec_interval_len,
        )
        _rec_interval_len = 48
    cfg.recommendation_interval_length = (
        _rec_interval_len if _rec_interval_len is not None else 48
    )
    _price_update_interval = convert_to_int(
        get_config_value(config_entry, "hsem_electricity_price_update_interval")
    )
    cfg.electricity_price_update_interval = (
        _price_update_interval if _price_update_interval is not None else 15
    )

    # Seasonal months
    months_winter = get_config_value(config_entry, "hsem_months_winter")
    months_summer = get_config_value(config_entry, "hsem_months_summer")
    cfg.months_winter = (
        convert_months_to_int(months_winter) if isinstance(months_winter, list) else []
    )
    cfg.months_summer = (
        convert_months_to_int(months_summer) if isinstance(months_summer, list) else []
    )

    # Huawei Solar device IDs
    cfg.huawei_solar_device_id_inverter_1 = get_config_value(
        config_entry, "hsem_huawei_solar_device_id_inverter_1"
    )
    cfg.huawei_solar_device_id_inverter_2 = _normalize_optional_device_id(
        get_config_value(config_entry, "hsem_huawei_solar_device_id_inverter_2")
    )

    cfg.huawei_solar_device_id_batteries = get_config_value(
        config_entry, "hsem_huawei_solar_device_id_batteries"
    )
    cfg.huawei_solar_device_id_batteries_2 = _normalize_optional_device_id(
        get_config_value(config_entry, "hsem_huawei_solar_device_id_batteries_2")
    )

    # Huawei Solar entity IDs
    cfg.huawei_solar_batteries_working_mode = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_working_mode"
    )
    cfg.huawei_solar_batteries_end_of_discharge_soc = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_end_of_discharge_soc"
    )
    cfg.huawei_solar_batteries_state_of_capacity = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_state_of_capacity"
    )
    cfg.huawei_solar_batteries_charging_cutoff_capacity = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_charging_cutoff_capacity"
    )
    cfg.huawei_solar_batteries_grid_charge_cutoff_soc = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_grid_charge_cutoff_soc"
    )
    cfg.huawei_solar_batteries_maximum_charging_power = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_maximum_charging_power"
    )
    cfg.huawei_solar_batteries_maximum_discharging_power = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_maximum_discharging_power"
    )
    cfg.huawei_solar_batteries_maximum_discharging_power_2 = optional_entity_id(
        get_config_value(
            config_entry, "hsem_huawei_solar_batteries_maximum_discharging_power_2"
        )
    )
    cfg.huawei_solar_batteries_grid_charge_maximum_power = optional_entity_id(
        get_config_value(
            config_entry, "hsem_huawei_solar_batteries_grid_charge_maximum_power"
        )
    )
    cfg.huawei_solar_batteries_charge_discharge_power = optional_entity_id(
        get_config_value(
            config_entry, "hsem_huawei_solar_batteries_charge_discharge_power"
        )
    )
    cfg.huawei_solar_batteries_temperature = optional_entity_id(
        get_config_value(config_entry, "hsem_huawei_solar_batteries_temperature")
    )
    cfg.huawei_solar_device_id_tou_controller = _normalize_optional_device_id(
        get_config_value(config_entry, "hsem_huawei_solar_device_id_tou_controller")
    )
    cfg.huawei_solar_batteries_tou_charging_and_discharging_periods = get_config_value(
        config_entry,
        "hsem_huawei_solar_batteries_tou_charging_and_discharging_periods",
    )
    cfg.huawei_solar_batteries_excess_pv_energy_use_in_tou = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_excess_pv_energy_use_in_tou"
    )
    cfg.huawei_solar_batteries_forcible_charge = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_forcible_charge"
    )
    cfg.huawei_solar_inverter_active_power_control = optional_entity_id(
        get_config_value(
            config_entry, "hsem_huawei_solar_inverter_active_power_control"
        )
    )
    cfg.huawei_solar_batteries_rated_capacity = get_config_value(
        config_entry, "hsem_huawei_solar_batteries_rated_capacity"
    )
    cfg.huawei_solar_power_meter_phase_a_active_power = optional_entity_id(
        get_config_value(
            config_entry, "hsem_huawei_solar_power_meter_phase_a_active_power"
        )
    )
    cfg.huawei_solar_power_meter_phase_b_active_power = optional_entity_id(
        get_config_value(
            config_entry, "hsem_huawei_solar_power_meter_phase_b_active_power"
        )
    )
    cfg.huawei_solar_power_meter_phase_c_active_power = optional_entity_id(
        get_config_value(
            config_entry, "hsem_huawei_solar_power_meter_phase_c_active_power"
        )
    )
    cfg.huawei_solar_power_meter_phase_a_voltage = optional_entity_id(
        get_config_value(config_entry, "hsem_huawei_solar_power_meter_phase_a_voltage")
    )
    cfg.huawei_solar_power_meter_phase_b_voltage = optional_entity_id(
        get_config_value(config_entry, "hsem_huawei_solar_power_meter_phase_b_voltage")
    )
    cfg.huawei_solar_power_meter_phase_c_voltage = optional_entity_id(
        get_config_value(config_entry, "hsem_huawei_solar_power_meter_phase_c_voltage")
    )

    # Inputs of the derived house load (issue #1310)
    cfg.huawei_solar_inverter_active_power = optional_entity_id(
        get_config_value(config_entry, "hsem_huawei_solar_inverter_active_power")
    )
    cfg.huawei_solar_inverter_2_active_power = optional_entity_id(
        get_config_value(config_entry, "hsem_huawei_solar_inverter_2_active_power")
    )
    cfg.huawei_solar_power_meter_active_power = optional_entity_id(
        get_config_value(config_entry, "hsem_huawei_solar_power_meter_active_power")
    )

    # Power meters
    cfg.house_consumption_power = optional_entity_id(
        get_config_value(config_entry, "hsem_house_consumption_power")
    )
    cfg.solar_production_power = get_config_value(
        config_entry, "hsem_solar_production_power"
    )
    cfg.house_power_includes_ev_charger_power = convert_to_boolean(
        get_config_value(config_entry, "hsem_house_power_includes_ev_charger_power")
    )
    _main_fuse = convert_to_int(get_config_value(config_entry, "hsem_main_fuse_amps"))
    cfg.main_fuse_amps = _main_fuse if _main_fuse is not None else 0
    _main_fuse_phases = convert_to_int(
        get_config_value(config_entry, "hsem_main_fuse_phases")
    )
    cfg.main_fuse_phases = _main_fuse_phases if _main_fuse_phases is not None else 3
    _max_export_kw = convert_to_float(
        get_config_value(config_entry, "hsem_max_grid_export_power_kw")
    )
    cfg.max_grid_export_power_kw = _max_export_kw if _max_export_kw is not None else 0.0
    cfg.phase_aware_charging_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_phase_aware_charging_enabled")
    )

    # Solcast
    cfg.solcast_pv_forecast_forecast_today = get_config_value(
        config_entry, "hsem_solcast_pv_forecast_forecast_today"
    )
    cfg.solcast_pv_forecast_forecast_tomorrow = get_config_value(
        config_entry, "hsem_solcast_pv_forecast_forecast_tomorrow"
    )
    cfg.solcast_pv_forecast_forecast_likelihood = (
        get_config_value(config_entry, "hsem_solcast_pv_forecast_forecast_likelihood")
        or DEFAULT_SOLCAST_LIKELIHOOD
    )

    # Electricity prices (generic — Strømligning, Energi Data Service, Nordpool, Amber Electric, …)
    cfg.import_electricity_price_sensor = get_config_value(
        config_entry, "hsem_import_electricity_price_sensor"
    )
    cfg.export_electricity_price_sensor = get_config_value(
        config_entry, "hsem_export_electricity_price_sensor"
    )
    cfg.import_electricity_price_forecast_sensor = optional_entity_id(
        get_config_value(config_entry, "hsem_import_electricity_price_forecast_sensor")
    )
    cfg.export_electricity_price_forecast_sensor = optional_entity_id(
        get_config_value(config_entry, "hsem_export_electricity_price_forecast_sensor")
    )
    cfg.export_electricity_min_price = (
        convert_to_float(
            get_config_value(config_entry, "hsem_export_electricity_min_price")
        )
        or 0.0
    )
    cfg.export_fee_per_kwh = (
        convert_to_float(get_config_value(config_entry, "hsem_export_fee_per_kwh"))
        or 0.0
    )
    cfg.curtail_pv_below_export_min_price = convert_to_boolean(
        get_config_value(config_entry, "hsem_curtail_pv_below_export_min_price")
    )

    # First EV charger
    ev = EVChargerConfig()
    ev.status_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ev_charger_status")
    )
    ev.power_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ev_charger_power")
    )
    ev.soc_entity = optional_entity_id(get_config_value(config_entry, "hsem_ev_soc"))
    ev.connected_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ev_connected")
    )
    ev.allow_charge_past_target_soc = convert_to_boolean(
        get_config_value(config_entry, "hsem_ev_allow_charge_past_target_soc")
    )
    ev.past_target_confidence_factor = (
        convert_to_float(
            get_config_value(config_entry, "hsem_ev_past_target_confidence_factor")
        )
        or 0.9
    )
    ev.force_max_discharge_power = convert_to_boolean(
        get_config_value(config_entry, "hsem_ev_charger_force_max_discharge_power")
    )
    _ev_max_discharge = convert_to_int(
        get_config_value(config_entry, "hsem_ev_charger_max_discharge_power")
    )
    ev.max_discharge_power = _ev_max_discharge if _ev_max_discharge is not None else 0
    cfg.ev = ev

    # Second EV charger
    ev2 = EVChargerConfig()
    ev2.status_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ev_second_charger_status")
    )
    ev2.power_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ev_second_charger_power")
    )
    ev2.soc_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ev_second_soc")
    )
    ev2.connected_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ev_second_connected")
    )
    ev2.allow_charge_past_target_soc = convert_to_boolean(
        get_config_value(config_entry, "hsem_ev_second_allow_charge_past_target_soc")
    )
    ev2.past_target_confidence_factor = (
        convert_to_float(
            get_config_value(
                config_entry, "hsem_ev_second_past_target_confidence_factor"
            )
        )
        or 0.9
    )
    ev2.force_max_discharge_power = convert_to_boolean(
        get_config_value(
            config_entry, "hsem_ev_second_charger_force_max_discharge_power"
        )
    )
    _ev2_max_discharge = convert_to_int(
        get_config_value(config_entry, "hsem_ev_second_charger_max_discharge_power")
    )
    ev2.max_discharge_power = (
        _ev2_max_discharge if _ev2_max_discharge is not None else 0
    )
    cfg.ev_second = ev2

    # Battery economics
    cfg.batteries_charge_efficiency = (
        convert_to_float(
            get_config_value(config_entry, "hsem_batteries_charge_efficiency")
        )
        or 98.0
    )
    cfg.batteries_discharge_efficiency = (
        convert_to_float(
            get_config_value(config_entry, "hsem_batteries_discharge_efficiency")
        )
        or 98.0
    )
    cfg.batteries_learned_efficiency_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_batteries_learned_efficiency_enabled")
    )
    cfg.batteries_cold_charge_limit_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_batteries_cold_charge_limit_enabled")
    )
    cfg.batteries_purchase_price = (
        convert_to_float(
            get_config_value(config_entry, "hsem_batteries_purchase_price")
        )
        or 0.0
    )
    _expected_cycles = convert_to_int(
        get_config_value(config_entry, "hsem_batteries_expected_cycles")
    )
    cfg.batteries_expected_cycles = (
        _expected_cycles if _expected_cycles is not None else 6000
    )
    cfg.batteries_cycle_cost = (
        convert_to_float(get_config_value(config_entry, "hsem_batteries_cycle_cost"))
        or 0.0
    )
    cfg.batteries_capacity_loss_pct = (
        convert_to_float(
            get_config_value(config_entry, "hsem_batteries_capacity_loss_pct")
        )
        or 30.0
    )

    # Excess export
    cfg.batteries_enable_excess_export = bool(
        get_config_value(config_entry, "hsem_batteries_enable_excess_export")
    )
    _excess_export_discharge_buffer = convert_to_float(
        get_config_value(config_entry, "hsem_batteries_excess_export_discharge_buffer")
    )
    cfg.batteries_excess_export_discharge_buffer = (
        _excess_export_discharge_buffer
        if _excess_export_discharge_buffer is not None
        else 10.0
    )
    _forecast_reserve_pct = convert_to_float(
        get_config_value(config_entry, "hsem_batteries_forecast_reserve_pct")
    )
    cfg.batteries_forecast_reserve_pct = (
        _forecast_reserve_pct if _forecast_reserve_pct is not None else 0.0
    )
    # House-battery target SoC by deadline (issue #1109).
    cfg.batteries_target_soc_enabled = bool(
        get_config_value(config_entry, "hsem_batteries_target_soc_enabled")
    )
    _target_soc_pct = convert_to_float(
        get_config_value(config_entry, "hsem_batteries_target_soc_pct")
    )
    cfg.batteries_target_soc_pct = (
        _target_soc_pct if _target_soc_pct is not None else 100.0
    )
    cfg.batteries_target_soc_time = str(
        get_config_value(config_entry, "hsem_batteries_target_soc_time")
    )
    # Per-slot hard floor for intentional battery-to-grid export (issue #752).
    # 0.0 = disabled — fully backward compatible.
    _battery_export_min_price = convert_to_float(
        get_config_value(config_entry, "hsem_batteries_export_min_price")
    )
    cfg.batteries_export_min_price = (
        _battery_export_min_price if _battery_export_min_price is not None else 0.0
    )

    # Top-up charge power floor (issue #1364)
    _topup_min_power_pct = convert_to_float(
        get_config_value(config_entry, "hsem_batteries_topup_min_power_pct")
    )
    cfg.batteries_topup_min_power_pct = (
        _topup_min_power_pct if _topup_min_power_pct is not None else 10.0
    )

    # Wait mode behaviour
    _wait_mode_behavior = get_config_value(
        config_entry, "hsem_batteries_wait_mode_behavior"
    )
    cfg.batteries_wait_mode_behavior = (
        str(_wait_mode_behavior).lower()
        if _wait_mode_behavior is not None
        else DEFAULT_WAIT_MODE_BEHAVIOR
    )

    # EV planned load integration
    cfg.ev_planned_load_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_ev_planned_load_enabled")
    )
    _bat_cap = convert_to_float(
        get_config_value(config_entry, "hsem_ev_planned_load_battery_capacity_kwh")
    )
    cfg.ev_planned_load_battery_capacity_kwh = _bat_cap if _bat_cap is not None else 0.0
    _chg_pwr = convert_to_float(
        get_config_value(config_entry, "hsem_ev_planned_load_charger_power_kw")
    )
    cfg.ev_planned_load_charger_power_kw = _chg_pwr if _chg_pwr is not None else 0.0
    _chg_eff = convert_to_float(
        get_config_value(config_entry, "hsem_ev_planned_load_charger_efficiency")
    )
    cfg.ev_planned_load_charger_efficiency_pct = (
        _chg_eff if _chg_eff is not None else 100.0
    )
    _min_pwr = convert_to_float(
        get_config_value(config_entry, "hsem_ev_planned_load_charger_min_power_w")
    )
    cfg.ev_planned_load_charger_min_power_w = (
        _min_pwr if _min_pwr is not None else 1380.0
    )
    cfg.ev_planned_load_charger_phase_topology = normalize_ev_phase_topology(
        get_config_value(config_entry, "hsem_ev_planned_load_charger_phase_topology")
    )
    _margin_pct = convert_to_float(
        get_config_value(
            config_entry, "hsem_ev_planned_load_deadline_safety_margin_pct"
        )
    )
    cfg.ev_planned_load_deadline_safety_margin_pct = (
        _margin_pct if _margin_pct is not None else 0.0
    )
    _deadband_a = convert_to_float(
        get_config_value(config_entry, "hsem_ev_planned_load_command_deadband_a")
    )
    cfg.ev_planned_load_command_deadband_a = (
        _deadband_a if _deadband_a is not None else 3.0
    )
    _stub_min = convert_to_float(
        get_config_value(config_entry, "hsem_ev_planned_load_stub_floor_minutes")
    )
    cfg.ev_planned_load_stub_floor_minutes = _stub_min if _stub_min is not None else 2.0
    cfg.ev_planned_load_economics_deadlines = parse_economics_deadlines(
        get_config_value(config_entry, "hsem_ev_planned_load_economics_deadlines")
    )

    # Second EV planned load integration
    cfg.ev_second_planned_load_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_ev_second_planned_load_enabled")
    )
    _s2_cap = convert_to_float(
        get_config_value(
            config_entry, "hsem_ev_second_planned_load_battery_capacity_kwh"
        )
    )
    cfg.ev_second_planned_load_battery_capacity_kwh = (
        _s2_cap if _s2_cap is not None else 0.0
    )
    _s2_pwr = convert_to_float(
        get_config_value(config_entry, "hsem_ev_second_planned_load_charger_power_kw")
    )
    cfg.ev_second_planned_load_charger_power_kw = (
        _s2_pwr if _s2_pwr is not None else 0.0
    )
    _s2_eff = convert_to_float(
        get_config_value(config_entry, "hsem_ev_second_planned_load_charger_efficiency")
    )
    cfg.ev_second_planned_load_charger_efficiency_pct = (
        _s2_eff if _s2_eff is not None else 100.0
    )
    _s2_min = convert_to_float(
        get_config_value(
            config_entry, "hsem_ev_second_planned_load_charger_min_power_w"
        )
    )
    cfg.ev_second_planned_load_charger_min_power_w = (
        _s2_min if _s2_min is not None else 1380.0
    )
    cfg.ev_second_planned_load_charger_phase_topology = normalize_ev_phase_topology(
        get_config_value(
            config_entry, "hsem_ev_second_planned_load_charger_phase_topology"
        )
    )
    _s2_margin_pct = convert_to_float(
        get_config_value(
            config_entry, "hsem_ev_second_planned_load_deadline_safety_margin_pct"
        )
    )
    cfg.ev_second_planned_load_deadline_safety_margin_pct = (
        _s2_margin_pct if _s2_margin_pct is not None else 0.0
    )
    _s2_deadband_a = convert_to_float(
        get_config_value(config_entry, "hsem_ev_second_planned_load_command_deadband_a")
    )
    cfg.ev_second_planned_load_command_deadband_a = (
        _s2_deadband_a if _s2_deadband_a is not None else 3.0
    )
    _s2_stub_min = convert_to_float(
        get_config_value(config_entry, "hsem_ev_second_planned_load_stub_floor_minutes")
    )
    cfg.ev_second_planned_load_stub_floor_minutes = (
        _s2_stub_min if _s2_stub_min is not None else 2.0
    )
    cfg.ev_second_planned_load_economics_deadlines = parse_economics_deadlines(
        get_config_value(
            config_entry, "hsem_ev_second_planned_load_economics_deadlines"
        )
    )

    # Daily plan-vs-actual tracking — optional cumulative energy meter entities.
    cfg.grid_import_energy_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_grid_import_energy_entity")
    )
    cfg.grid_export_energy_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_grid_export_energy_entity")
    )
    cfg.pv_energy_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_pv_energy_entity")
    )
    cfg.battery_ac_power_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_battery_ac_power_entity")
    )
    cfg.external_load_forecast_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_external_load_forecast_entity")
    )
    cfg.external_load_power_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_external_load_power_entity")
    )

    # ML consumption prediction — toggle and settings
    cfg.ml_consumption_enabled = bool(
        get_config_value(config_entry, "hsem_ml_consumption_enabled")
    )
    cfg.ml_consumption_energy_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ml_consumption_energy_entity")
    )
    _ml_hist_days = convert_to_int(
        get_config_value(config_entry, "hsem_ml_consumption_history_days")
    )
    cfg.ml_consumption_history_days = _ml_hist_days if _ml_hist_days is not None else 14
    cfg.ml_consumption_sequential = bool(
        get_config_value(config_entry, "hsem_ml_consumption_sequential")
    )
    cfg.ml_consumption_temperature_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ml_consumption_temperature_entity")
    )
    cfg.ml_consumption_weather_forecast_entity = optional_entity_id(
        get_config_value(config_entry, "hsem_ml_consumption_weather_forecast_entity")
    )
    cfg.ml_consumption_wind_chill_enabled = bool(
        get_config_value(config_entry, "hsem_ml_consumption_wind_chill_enabled")
    )
    _wind_chill_ref_temp = convert_to_float(
        get_config_value(
            config_entry, "hsem_ml_consumption_wind_chill_reference_temperature"
        )
    )
    cfg.ml_consumption_wind_chill_reference_temperature = (
        _wind_chill_ref_temp if _wind_chill_ref_temp is not None else 18.0
    )

    # Consumption weights
    _w1d = convert_to_int(
        get_config_value(config_entry, "hsem_house_consumption_energy_weight_1d")
    )
    cfg.house_consumption_energy_weight_1d = _w1d if _w1d is not None else 25
    _w3d = convert_to_int(
        get_config_value(config_entry, "hsem_house_consumption_energy_weight_3d")
    )
    cfg.house_consumption_energy_weight_3d = _w3d if _w3d is not None else 30
    _w7d = convert_to_int(
        get_config_value(config_entry, "hsem_house_consumption_energy_weight_7d")
    )
    cfg.house_consumption_energy_weight_7d = _w7d if _w7d is not None else 30
    _w14d = convert_to_int(
        get_config_value(config_entry, "hsem_house_consumption_energy_weight_14d")
    )
    cfg.house_consumption_energy_weight_14d = _w14d if _w14d is not None else 15

    # Embedded OCPP 1.6 server for EV charger control (issue #603).
    cfg.ocpp_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_ocpp_enabled")
    )
    _ocpp_port = convert_to_int(get_config_value(config_entry, "hsem_ocpp_port"))
    cfg.ocpp_port = _ocpp_port if _ocpp_port is not None else 9000
    cfg.ocpp_cpid = get_config_value(config_entry, "hsem_ocpp_cpid") or ""
    _start = convert_to_int(get_config_value(config_entry, "hsem_ocpp_start_window_s"))
    cfg.ocpp_start_window_s = _start if _start is not None else 60
    _stop = convert_to_int(get_config_value(config_entry, "hsem_ocpp_stop_window_s"))
    cfg.ocpp_stop_window_s = _stop if _stop is not None else 180
    cfg.ocpp_charging_rate_unit = str(
        get_config_value(config_entry, "hsem_ocpp_charging_rate_unit") or "auto"
    )

    # Second OCPP server for the optional second EV (separate port).
    cfg.ocpp_second_enabled = convert_to_boolean(
        get_config_value(config_entry, "hsem_ocpp_second_enabled")
    )
    _ocpp_second_port = convert_to_int(
        get_config_value(config_entry, "hsem_ocpp_second_port")
    )
    cfg.ocpp_second_port = _ocpp_second_port if _ocpp_second_port is not None else 9001
    cfg.ocpp_second_cpid = get_config_value(config_entry, "hsem_ocpp_second_cpid") or ""
    cfg.ocpp_second_charging_rate_unit = str(
        get_config_value(config_entry, "hsem_ocpp_second_charging_rate_unit") or "auto"
    )

    # TLS for both OCPP servers (issue #1341). An unknown mode is kept as-is
    # so the server refuses to start instead of silently serving plain ws://.
    cfg.ocpp_tls_mode = str(
        get_config_value(config_entry, "hsem_ocpp_tls_mode") or "off"
    )
    cfg.ocpp_tls_server_cert_path = str(
        get_config_value(config_entry, "hsem_ocpp_tls_server_cert_path") or ""
    ).strip()
    cfg.ocpp_tls_server_key_path = str(
        get_config_value(config_entry, "hsem_ocpp_tls_server_key_path") or ""
    ).strip()
    cfg.ocpp_tls_client_ca_path = str(
        get_config_value(config_entry, "hsem_ocpp_tls_client_ca_path") or ""
    ).strip()
    cfg.ocpp_tls_allow_cn_mismatch = convert_to_boolean(
        get_config_value(config_entry, "hsem_ocpp_tls_allow_cn_mismatch")
    )

    return cfg
