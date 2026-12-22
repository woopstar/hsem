"""Pure-Python dataclass representing the full configuration of HSEMWorkingModeSensor.

This module is the single source of truth for all config-entry values that the
sensor reads during each update cycle.  It carries **no** Home Assistant imports
and can therefore be constructed and inspected in plain unit tests without a
running HA instance.

The :func:`build_sensor_config` factory function (in
``custom_sensors/state_collector.py``) is responsible for reading a
``ConfigEntry`` and returning a populated :class:`SensorConfig`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

from custom_components.hsem.const import DEFAULT_CONFIG_VALUES
from custom_components.hsem.utils.ev_economics_deadlines import (
    DEFAULT_ECONOMICS_DEADLINES,
)
from custom_components.hsem.utils.solcast_likelihood import DEFAULT_SOLCAST_LIKELIHOOD
from custom_components.hsem.utils.wait_mode_behavior import DEFAULT_WAIT_MODE_BEHAVIOR


@dataclass
class EVChargerConfig:
    """Configuration for a single EV charger.

    Holds the entity IDs for the charger's status, power, SoC, and
    connection sensors, along with behavioural flags such as whether to
    allow charging past the target SoC and force maximum discharge power.
    """

    status_entity: str | None = None
    power_entity: str | None = None
    soc_entity: str | None = None
    connected_entity: str | None = None
    allow_charge_past_target_soc: bool = False
    #: Confidence multiplier (0.0-1.0) applied to the avoided-future-import
    #: valuation of charge-past-target EV charging in the MILP. See
    #: ``ev_future_charge_value_per_kwh`` in ``planner/candidate_selector.py``.
    past_target_confidence_factor: float = 0.9
    force_max_discharge_power: bool = False
    max_discharge_power: int = 0


@dataclass
class SensorConfig:
    """Complete set of configuration values for :class:`HSEMWorkingModeSensor`.

    All fields are plain Python types; no Home Assistant objects are stored here.
    Fields mirror the config-entry option keys defined in ``const.py`` and
    populated by ``_update_settings()`` in the sensor.

    Attributes:
        read_only: When True the sensor skips all hardware writes.
        verbose_logging: Enable extra debug log output.
        extended_attributes: Expose extra diagnostic attributes on the entity.
        update_interval: Polling interval in minutes.
        recommendation_interval_minutes: Slot width in minutes (15 or 60).
        recommendation_interval_length: Planning horizon in hours.
        electricity_price_update_interval: Price sensor update cadence in minutes (15, 30, or 60).

        huawei_solar_device_id_inverter_1: Device ID for inverter 1.
        huawei_solar_device_id_inverter_2: Device ID for inverter 2 (optional).
        huawei_solar_device_id_batteries: Device ID for the primary battery pack.
        huawei_solar_device_id_batteries_2: Device ID for the secondary battery pack (optional).
        huawei_solar_device_id_tou_controller: Optional device ID that owns the
            selected TOU periods entity (for example EMMA). When unset, HSEM
            writes TOU periods to the configured battery device(s) and the
            grid export limit to the inverter device(s); when set, both go to
            this device (issue #1120).
        huawei_solar_batteries_working_mode: Entity ID for working mode select.
        huawei_solar_batteries_end_of_discharge_soc: Entity ID for EoD SoC number.
        huawei_solar_batteries_state_of_capacity: Entity ID for SoC sensor.
        huawei_solar_batteries_charging_cutoff_capacity: Entity ID for charging cutoff SoC (max SoC).
        huawei_solar_batteries_grid_charge_cutoff_soc: Entity ID for grid charge cutoff SoC.
        huawei_solar_batteries_maximum_charging_power: Entity ID for max charge power.
        huawei_solar_batteries_maximum_discharging_power: Entity ID for max discharge power.
        huawei_solar_batteries_maximum_discharging_power_2: Entity ID for the
            second stack's max discharge power, on a second inverter (issue
            #1521).  HSEM splits the discharge limit over both entities.
        huawei_solar_batteries_grid_charge_maximum_power: Entity ID for the grid-charge
            maximum-power number, written by the live phase-aware charging limiter.
        huawei_solar_batteries_charge_discharge_power: Entity ID for the signed
            instantaneous battery charge/discharge power sensor.
        huawei_solar_inverter_active_power: Entity ID for inverter 1's active
            power, an input of the derived house load (issue #1310).
        huawei_solar_inverter_2_active_power: Entity ID for inverter 2's active
            power, added to inverter 1's when set.
        huawei_solar_power_meter_active_power: Entity ID for the power meter's
            active power (positive when exporting).
        huawei_solar_power_meter_phase_a_active_power: Entity ID for phase A live
            power or current.
        huawei_solar_power_meter_phase_b_active_power: Entity ID for phase B live
            power or current.
        huawei_solar_power_meter_phase_c_active_power: Entity ID for phase C live
            power or current.
        huawei_solar_power_meter_phase_a_voltage: Entity ID for phase A live voltage.
        huawei_solar_power_meter_phase_b_voltage: Entity ID for phase B live voltage.
        huawei_solar_power_meter_phase_c_voltage: Entity ID for phase C live voltage.
        huawei_solar_batteries_tou_charging_and_discharging_periods: Entity ID for TOU periods.
        huawei_solar_batteries_excess_pv_energy_use_in_tou: Entity ID for excess PV use select.
        huawei_solar_inverter_active_power_control: Optional entity ID of the
            active power control sensor that verifies export limit writes
            (none on EMMA systems, issue #1120).
        huawei_solar_batteries_rated_capacity: Entity ID for rated battery capacity sensor.

        house_consumption_power: Entity ID for house power meter.
        solar_production_power: Entity ID for solar production meter.
        house_power_includes_ev_charger_power: True if EV draw is already in house meter.
        external_load_forecast_entity: Optional sensor whose ``forecast``
            attribute holds the expected energy of an independently
            controlled load (issue #1524).
        external_load_power_entity: Optional power sensor of that load.  Its
            statistics are used to take the load's own history out of the
            house-load forecast before the external forecast is added.

        solcast_pv_forecast_forecast_today: Entity ID for today's Solcast forecast.
        solcast_pv_forecast_forecast_tomorrow: Entity ID for tomorrow's Solcast forecast.
        solcast_pv_forecast_forecast_likelihood: Attribute key for Solcast estimate field.

        import_electricity_price_sensor: Entity ID for the import price sensor.
        export_electricity_price_sensor: Entity ID for the export price sensor.
        import_electricity_price_forecast_sensor: Optional entity ID for a separate import forecast sensor (e.g. Amber Electric).
        export_electricity_price_forecast_sensor: Optional entity ID for a separate export forecast sensor.
        export_electricity_min_price: Minimum export price to allow grid export.
        curtail_pv_below_export_min_price: Opt-in physical PV curtailment
            (issue #930). When ``True``, the applier writes a physical grid-export
            block whenever the export price drops below
            ``export_electricity_min_price``, even if the price is still
            non-negative. When ``False`` (default), preserves the #767 behavior:
            surplus PV keeps exporting for any non-negative price and only
            battery-to-grid export is gated by the minimum price.

        ev: First EV charger configuration.
        ev_second_enabled: Whether the second EV charger is active.
        ev_second: Second EV charger configuration.

        batteries_charge_efficiency: Charge efficiency as a percentage (0-100).
            Energy stored in the battery = input_energy × (charge_efficiency / 100).
            Defaults to 97 % (3 % charge-side loss).
        batteries_discharge_efficiency: Discharge efficiency as a percentage (0-100).
            Energy delivered to the house = battery_energy × (discharge_efficiency / 100).
            Defaults to 97 % (3 % discharge-side loss).
        batteries_purchase_price: Battery pack purchase price for depreciation calc.
        batteries_expected_cycles: Expected total cycle life of the battery.
        batteries_cycle_cost: User-configured lower limit for the per-kWh
            cycle cost.  The auto-derived depreciation applies when it is
            higher; the two are not added.  0.0 = no lower limit.

        batteries_enable_excess_export: Enable opportunistic forced-discharge export.
        batteries_excess_export_discharge_buffer: Safety buffer percentage to keep.
        batteries_forecast_reserve_pct: Extra SoC percentage points above the
            Huawei end-of-discharge limit that intentional battery export must
            leave available for unexpected local demand.
        batteries_export_min_price: Per-slot hard floor for intentional
            battery-to-grid export (issue #752).  ``0.0`` disables the floor.
        batteries_target_soc_enabled: Opt-in house-battery target SoC by a
            daily deadline, funded only by otherwise-exported PV (issue #1109).
        batteries_target_soc_pct: House-battery target, absolute SoC percent.
        batteries_target_soc_time: Daily target time (``HH:MM:SS``).
        batteries_topup_min_power_pct: Floor for the grid-charge power that is
            scaled to the live slot's planned energy, as a percentage of the
            charging-power entity's ``max`` attribute (issue #1364). ``0``
            disables the scaling and HSEM never writes the entity.
        batteries_wait_mode_behavior: How ``batteries_wait_mode`` is interpreted.
            ``strict`` keeps the battery idle; ``self_consumption_with_reserve``
            allows normal household self-consumption while protecting the
            planner's required battery reserve.

        phase_aware_charging_enabled: Enable the live per-phase Huawei
            grid-charge safety limiter (issue #831).

        months_winter: List of month integers (1-12) treated as winter.
        months_summer: List of month integers (1-12) treated as summer.

        house_consumption_energy_weight_1d: Weight (%) for 1-day consumption average.
        house_consumption_energy_weight_3d: Weight (%) for 3-day consumption average.
        house_consumption_energy_weight_7d: Weight (%) for 7-day consumption average.
        house_consumption_energy_weight_14d: Weight (%) for 14-day consumption average.
    """

    # General
    read_only: bool = False
    verbose_logging: bool = True
    extended_attributes: bool = False
    update_interval: int = 1
    recommendation_interval_minutes: int = 15
    recommendation_interval_length: int = 48
    electricity_price_update_interval: int = 15

    # Huawei Solar device IDs
    huawei_solar_device_id_inverter_1: str | None = None
    huawei_solar_device_id_inverter_2: str | None = None
    huawei_solar_device_id_batteries: str | None = None
    huawei_solar_device_id_batteries_2: str | None = None
    #: Optional device owning the configured TOU periods entity (for example EMMA).
    #: When absent, HSEM preserves the legacy battery-device routing.
    huawei_solar_device_id_tou_controller: str | None = None

    # Huawei Solar entity IDs
    huawei_solar_batteries_working_mode: str | None = None
    huawei_solar_batteries_end_of_discharge_soc: str | None = None
    huawei_solar_batteries_state_of_capacity: str | None = None
    huawei_solar_batteries_charging_cutoff_capacity: str | None = None
    huawei_solar_batteries_grid_charge_cutoff_soc: str | None = None
    huawei_solar_batteries_maximum_charging_power: str | None = None
    huawei_solar_batteries_maximum_discharging_power: str | None = None
    huawei_solar_batteries_maximum_discharging_power_2: str | None = None
    #: Entity ID for the Huawei grid-charge maximum-power number (issue #831).
    #: Written by the live phase-aware charging limiter to cap grid-funded
    #: charge power below the fuse limit; ``None`` disables the write path.
    huawei_solar_batteries_grid_charge_maximum_power: str | None = None
    #: Entity ID for the signed instantaneous battery charge/discharge power
    #: sensor (issue #831). Positive = charging, negative = discharging.
    #: Required by the live phase-aware charging limiter to remove Huawei's
    #: own contribution from the live phase snapshot before computing
    #: headroom; ``None`` makes the limiter fail closed.
    huawei_solar_batteries_charge_discharge_power: str | None = None
    #: Battery (BMS) temperature sensor, e.g. ``sensor.battery_1_temperature``
    #: (issue #1513).  ``None`` disables the cold charge limit.
    huawei_solar_batteries_temperature: str | None = None
    huawei_solar_batteries_tou_charging_and_discharging_periods: str | None = None
    huawei_solar_batteries_excess_pv_energy_use_in_tou: str | None = None
    huawei_solar_batteries_forcible_charge: str | None = None
    huawei_solar_inverter_active_power_control: str | None = None
    huawei_solar_batteries_rated_capacity: str | None = None
    #: Inputs of the derived House Load Power sensor (issue #1310).
    huawei_solar_inverter_active_power: str | None = None
    huawei_solar_inverter_2_active_power: str | None = None
    huawei_solar_power_meter_active_power: str | None = None
    #: Entity IDs for the three live per-phase grid sensors (issue #831).
    #: Each may report power (W/kW) or current (A) (issue #1119).  All three
    #: must be configured for the live per-phase fuse checks to pass.
    huawei_solar_power_meter_phase_a_active_power: str | None = None
    huawei_solar_power_meter_phase_b_active_power: str | None = None
    huawei_solar_power_meter_phase_c_active_power: str | None = None
    #: Optional live per-phase voltage sensors (issue #1119), used to turn a
    #: power reading into current; 230 V is assumed when unset.
    huawei_solar_power_meter_phase_a_voltage: str | None = None
    huawei_solar_power_meter_phase_b_voltage: str | None = None
    huawei_solar_power_meter_phase_c_voltage: str | None = None

    # Power meters
    house_consumption_power: str | None = None
    solar_production_power: str | None = None
    house_power_includes_ev_charger_power: bool = False
    #: Main fuse/breaker rating in amps (0 = disabled).  The MILP optimizer
    #: uses this as a soft constraint on total grid import power.
    main_fuse_amps: int = 0
    #: Electrical phase count (1 or 3).  Single-phase installations MUST
    #: set this to 1 — using 3 on a single-phase install makes the fuse
    #: protection constraint silenty 3× too permissive.
    main_fuse_phases: int = 3
    #: Maximum grid export power in kW (0 = disabled).  DNO/inverter export
    #: cap for export-limited connections (issue #726).  The MILP optimizer
    #: uses this as a hard bound on per-slot grid export energy.
    max_grid_export_power_kw: float = 0.0
    #: Enable the live per-phase Huawei grid-charge safety limiter (issue
    #: #831).  Requires ``main_fuse_phases == 3`` and both the grid-charge
    #: maximum-power entity and all three phase power-meter entities to be
    #: configured.  Disabled by default — fully backward compatible.
    phase_aware_charging_enabled: bool = False

    # Solcast
    solcast_pv_forecast_forecast_today: str | None = None
    solcast_pv_forecast_forecast_tomorrow: str | None = None
    solcast_pv_forecast_forecast_likelihood: str = DEFAULT_SOLCAST_LIKELIHOOD

    # Electricity prices (generic — supports Energi Data Service, Nordpool, Amber Electric, …)
    import_electricity_price_sensor: str | None = None
    export_electricity_price_sensor: str | None = None
    import_electricity_price_forecast_sensor: str | None = None
    export_electricity_price_forecast_sensor: str | None = None
    export_electricity_min_price: float = 0.0
    #: Retailer margin/balancing-fee cost per kWh exported (issue #925).
    #: Netted out of the export price wherever export profitability is
    #: decided (applier physical block, MILP objective, cost function).
    #: 0.0 (default) is fully backward compatible.
    export_fee_per_kwh: float = 0.0
    #: Opt-in physical PV curtailment below export_electricity_min_price
    #: (issue #930). ``False`` (default) preserves the #767 behavior.
    curtail_pv_below_export_min_price: bool = False

    # EV chargers
    ev: EVChargerConfig = field(default_factory=EVChargerConfig)
    ev_second_enabled: bool = False
    ev_second: EVChargerConfig = field(default_factory=EVChargerConfig)

    # Battery economics
    batteries_charge_efficiency: float = 98.0
    batteries_discharge_efficiency: float = 98.0
    # Plan with the measured round-trip efficiency (issue #1431).
    batteries_learned_efficiency_enabled: bool = False
    # Plan grid charge at the power learned for the temperature (#1513).
    batteries_cold_charge_limit_enabled: bool = False
    batteries_purchase_price: float = 0.0
    batteries_expected_cycles: int = 6000
    #: User-configured per-kWh cycle cost. When > 0 it is added directly to
    #: the min-price-difference guard so cycling only happens when the price
    #: spread covers both losses AND wear.  0.0 means no extra guard.
    batteries_cycle_cost: float = 0.0

    #: Expected battery capacity loss at end-of-life as a percentage (0-100).
    #: LiFePO4 EOL is typically 20 % (80 % retained).  Default 30 % includes
    #: margin for calendar ageing.
    batteries_capacity_loss_pct: float = field(
        default_factory=lambda: cast(
            float, DEFAULT_CONFIG_VALUES["hsem_batteries_capacity_loss_pct"]
        )
    )

    # Excess export
    batteries_enable_excess_export: bool = False
    batteries_excess_export_discharge_buffer: float = 10.0
    #: Extra SoC percentage points above Huawei's end-of-discharge limit that
    #: intentional battery export must leave after each export slot. Ordinary
    #: self-consumption may use this energy when actual demand exceeds forecast.
    batteries_forecast_reserve_pct: float = 0.0
    #: Per-slot hard floor for intentional battery-to-grid export (issue #752).
    #: When ``> 0`` and a slot's export price is strictly below this floor the
    #: MILP caps the battery discharge variable so the battery can only cover
    #: house load (no grid export).  ``0.0`` = disabled (default) — fully
    #: backward compatible.
    batteries_export_min_price: float = 0.0
    #: House-battery target SoC by deadline (issue #1109); off by default.
    batteries_target_soc_enabled: bool = False
    batteries_target_soc_pct: float = 100.0
    batteries_target_soc_time: str = "17:00:00"

    # Wait mode behaviour
    batteries_wait_mode_behavior: str = DEFAULT_WAIT_MODE_BEHAVIOR
    #: Floor for the slot-scaled grid-charge power, as a percentage of the
    #: entity's maximum (issue #1364); 0 leaves ``maximum_charging_power``
    #: untouched.
    batteries_topup_min_power_pct: float = 10.0

    # EV planned load integration — primary EV (optional, disabled by default)
    ev_planned_load_enabled: bool = False
    ev_planned_load_battery_capacity_kwh: float = 0.0
    ev_planned_load_charger_power_kw: float = 0.0
    ev_planned_load_charger_efficiency_pct: float = 100.0
    ev_planned_load_charger_min_power_w: float = 1380.0
    #: Electrical topology of the primary charger (see ``utils/phase_power``).
    ev_planned_load_charger_phase_topology: str = "single_phase"
    #: Percentage of the deadline shortfall budgeted as extra safety margin
    #: above the target SoC, so execution-layer friction doesn't turn an
    #: exact plan into a missed deadline (issue #845).
    ev_planned_load_deadline_safety_margin_pct: float = 0.0
    #: Minimum whole-amp *reduction* the plan must ask for before the live
    #: charger ceiling is lowered.  Raising the ceiling is never held.
    #: Damps integer-lattice churn that costs nothing to ignore.
    #: 0 disables the deadband.
    ev_planned_load_command_deadband_a: float = 3.0
    #: Tail of a slot (minutes) during which a zero command is suppressed
    #: while unmet EV need remains, so a few seconds of leftover slot
    #: cannot stop and restart the charging session.  0 disables it.
    ev_planned_load_stub_floor_minutes: float = 2.0
    #: Configured ``(hour, minute)`` deadlines of the EV SoC economics table
    #: (issue #1344). The EV's target deadline is always added on top.
    ev_planned_load_economics_deadlines: tuple[tuple[int, int], ...] = (
        DEFAULT_ECONOMICS_DEADLINES
    )
    # EV planned load integration — second EV (optional, disabled by default)
    ev_second_planned_load_enabled: bool = False
    ev_second_planned_load_battery_capacity_kwh: float = 0.0
    ev_second_planned_load_charger_power_kw: float = 0.0
    ev_second_planned_load_charger_efficiency_pct: float = 100.0
    ev_second_planned_load_charger_min_power_w: float = 1380.0
    #: Electrical topology of the second charger (see ``utils/phase_power``).
    ev_second_planned_load_charger_phase_topology: str = "single_phase"
    #: Same as ev_planned_load_deadline_safety_margin_pct, for the second EV.
    ev_second_planned_load_deadline_safety_margin_pct: float = 0.0
    #: Same as ev_planned_load_command_deadband_a, for the second EV.
    ev_second_planned_load_command_deadband_a: float = 3.0
    #: Same as ev_planned_load_stub_floor_minutes, for the second EV.
    ev_second_planned_load_stub_floor_minutes: float = 2.0
    #: Same as ev_planned_load_economics_deadlines, for the second EV.
    ev_second_planned_load_economics_deadlines: tuple[tuple[int, int], ...] = (
        DEFAULT_ECONOMICS_DEADLINES
    )

    # Seasonal configuration
    months_winter: list[int] = field(default_factory=list)
    months_summer: list[int] = field(default_factory=list)

    # Daily plan-vs-actual tracking — optional cumulative energy meter entities.
    # When not configured, the sensor falls back to Riemann sums from power sensors.
    grid_import_energy_entity: str | None = None
    grid_export_energy_entity: str | None = None
    pv_energy_entity: str | None = None
    # Monthly AC-side round-trip loss (issue #1450) — optional signed battery
    # power on the AC side of the inverter, positive while charging.
    battery_ac_power_entity: str | None = None
    # External load forecast (issue #1524) — both optional.
    external_load_forecast_entity: str | None = None
    external_load_power_entity: str | None = None

    # ML consumption prediction — toggle and settings
    ml_consumption_enabled: bool = False
    ml_consumption_energy_entity: str | None = None
    ml_consumption_history_days: int = 14
    ml_consumption_sequential: bool = False
    ml_consumption_temperature_entity: str | None = None
    #: Optional weather entity supplying forecast temperatures for FUTURE
    #: inference slots.  Requires ml_consumption_temperature_entity to also
    #: be configured (and to have trained a temperature-aware model) —
    #: otherwise the predictor has no temperature coefficient to feed.
    ml_consumption_weather_forecast_entity: str | None = None
    #: Enable the wind-chill index feature (issue #943): wind_speed_kmh *
    #: max(0, reference_temp - outdoor_temp). Requires both
    #: ml_consumption_temperature_entity and
    #: ml_consumption_weather_forecast_entity — wind history and forecast
    #: are both derived from the weather entity, no dedicated wind sensor
    #: is used.
    ml_consumption_wind_chill_enabled: bool = False
    #: Balance-point temperature (°C) for the wind-chill index — the
    #: outdoor temperature above which wind no longer meaningfully
    #: increases heat loss.
    ml_consumption_wind_chill_reference_temperature: float = 18.0

    # Planner hysteresis — keep the active plan unless a new plan is
    # materially better (anti-flapping, issue #372).
    planner_hysteresis_enabled: bool = True
    planner_hysteresis_absolute: float = 0.0
    planner_hysteresis_percentage: float = 5.0
    # Window-level hysteresis — minimum hold time (minutes) before allowing
    # any recommendation change.  0 disables the feature.
    planner_window_hysteresis_minutes: int = 10
    # MILP solver time limit per solve, in seconds (issue #1309).
    planner_solver_time_limit_s: float = 2.0
    # Estimated price tail behind the terminal end value (issue #1453).
    terminal_price_tail_enabled: bool = False
    # Pre-peak reserve for load-forecast uncertainty (issue #1361).
    load_reserve_enabled: bool = False
    # Nightly replay that recommends planner settings (issue #1530).
    settings_replay_enabled: bool = False
    # Capacity tariff (issue #1535): tariff per kW of monthly import peak and
    # year, the capacity billed whatever the peak, the room kept below the
    # billable peak, and the meter's optional monthly peak sensor.
    capacity_tariff_enabled: bool = False
    capacity_tariff_per_kw_year: float = 0.0
    capacity_tariff_min_billable_kw: float = 2.5
    capacity_tariff_margin_kw: float = 0.2
    capacity_tariff_monthly_peak_sensor: str | None = None

    # Embedded OCPP 1.6 server for EV charger control (issue #603).
    ocpp_enabled: bool = False
    ocpp_port: int = 9000
    ocpp_cpid: str = ""
    ocpp_start_window_s: int = 60
    ocpp_stop_window_s: int = 180
    ocpp_charging_rate_unit: str = "auto"
    # Second OCPP server for the optional second EV (separate port).
    ocpp_second_enabled: bool = False
    ocpp_second_port: int = 9001
    ocpp_second_cpid: str = ""
    ocpp_second_charging_rate_unit: str = "auto"
    # TLS for both OCPP servers (issue #1341).
    ocpp_tls_mode: str = "off"
    ocpp_tls_server_cert_path: str = ""
    ocpp_tls_server_key_path: str = ""
    ocpp_tls_client_ca_path: str = ""
    ocpp_tls_allow_cn_mismatch: bool = False

    # Consumption weights
    house_consumption_energy_weight_1d: int = 50
    house_consumption_energy_weight_3d: int = 20
    house_consumption_energy_weight_7d: int = 15
    house_consumption_energy_weight_14d: int = 10

    def __repr__(self) -> str:
        return (
            f"SensorConfig(read_only={self.read_only}, "
            f"interval_minutes={self.recommendation_interval_minutes}, "
            f"interval_length_hours={self.recommendation_interval_length}, "
            f"weights=[{self.house_consumption_energy_weight_1d}/"
            f"{self.house_consumption_energy_weight_3d}/"
            f"{self.house_consumption_energy_weight_7d}/"
            f"{self.house_consumption_energy_weight_14d}])"
        )
