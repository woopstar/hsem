"""Sensor platform for the HSEM integration.

Sets up all HSEM sensor entities from a config entry, including
diagnostic sensors, forecast accuracy, working mode, and EV charging
sensors.  All sensors subscribe to the shared
:class:`HSEMDataUpdateCoordinator` for periodic updates.
"""

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from custom_components.hsem import HSEMConfigEntry
from custom_components.hsem.coordinator import HSEMDataUpdateCoordinator
from custom_components.hsem.custom_sensors.applier_status_sensor import (
    HSEMApplierStatusSensor,
)
from custom_components.hsem.custom_sensors.battery_charge_rate_sensor import (
    HSEMBatteryChargeRateSensor,
)
from custom_components.hsem.custom_sensors.battery_efficiency_sensor import (
    HSEMBatteryEfficiencySensor,
)
from custom_components.hsem.custom_sensors.battery_runtime_sensors import (
    HSEMBatteryLastsUntilSensor,
    HSEMBatteryPlannedMinimumSensor,
)
from custom_components.hsem.custom_sensors.battery_soc_sensor import (
    HSEMBatterySoCSensor,
)
from custom_components.hsem.custom_sensors.config_reader import build_sensor_config
from custom_components.hsem.custom_sensors.daily_plan_vs_actual_sensor import (
    HSEMDailyPlanVsActualSensor,
)
from custom_components.hsem.custom_sensors.degraded_mode_sensor import (
    HSEMDegradedModeSensor,
)
from custom_components.hsem.custom_sensors.effective_discharge_floor_sensor import (
    HSEMEffectiveDischargeFloorSensor,
)
from custom_components.hsem.custom_sensors.ev_charger_calculated_power_sensor import (
    HSEMEVChargerCalculatedPowerSensor,
    HSEMEVSecondChargerCalculatedPowerSensor,
)
from custom_components.hsem.custom_sensors.ev_charger_current_limit_sensor import (
    HSEMEVChargerCurrentLimitSensor,
    HSEMEVSecondChargerCurrentLimitSensor,
)
from custom_components.hsem.custom_sensors.ev_charging_sensor import (
    HSEMEVChargingSensor,
)
from custom_components.hsem.custom_sensors.ev_optimal_charging_plan_sensor import (
    HSEMEVOptimalChargingPlanSensor,
)
from custom_components.hsem.custom_sensors.ev_second_optimal_charging_plan_sensor import (
    HSEMEVSecondOptimalChargingPlanSensor,
)
from custom_components.hsem.custom_sensors.ev_second_soc_economics_sensor import (
    HSEMEVSecondSoCEconomicsSensor,
)
from custom_components.hsem.custom_sensors.ev_soc_economics_sensor import (
    HSEMEVSoCEconomicsSensor,
)
from custom_components.hsem.custom_sensors.ev_soc_sensor import HSEMEVSoCSensor
from custom_components.hsem.custom_sensors.financial_sensors import (
    HSEMExportIncomeSensor,
    HSEMImportCostSensor,
    HSEMNetGridBalanceSensor,
)
from custom_components.hsem.custom_sensors.force_mode_sensor import HSEMForceModeSensor
from custom_components.hsem.custom_sensors.forecast_accuracy_sensor import (
    HSEMForecastAccuracySensor,
)
from custom_components.hsem.custom_sensors.hardware_writes_sensor import (
    HSEMHardwareWritesSensor,
)
from custom_components.hsem.custom_sensors.house_consumption_power_sensor import (
    HSEMHouseConsumptionPowerSensor,
)
from custom_components.hsem.custom_sensors.house_load_power_sensor import (
    HSEMHouseLoadPowerSensor,
)
from custom_components.hsem.custom_sensors.last_updated_sensor import (
    HSEMLastUpdatedSensor,
)
from custom_components.hsem.custom_sensors.missing_entities_sensor import (
    HSEMMissingEntitiesSensor,
)
from custom_components.hsem.custom_sensors.monthly_energy_sensors import (
    build_monthly_energy_sensors,
)
from custom_components.hsem.custom_sensors.net_consumption_sensor import (
    HSEMNetConsumptionSensor,
)
from custom_components.hsem.custom_sensors.next_update_sensor import (
    HSEMNextUpdateSensor,
)
from custom_components.hsem.custom_sensors.ocpp_sensors import (
    HSEMOCPPChargerInfoSensor,
    HSEMOCPPChargerPowerSensor,
    HSEMOCPPChargerSessionsSensor,
    HSEMOCPPChargerStatusSensor,
)
from custom_components.hsem.custom_sensors.performance_sensors import (
    build_performance_sensors,
)
from custom_components.hsem.custom_sensors.plan_explanation_sensor import (
    HSEMPlanExplanationSensor,
)
from custom_components.hsem.custom_sensors.prediction_accuracy_sensor import (
    HSEMPredictionAccuracySensor,
)
from custom_components.hsem.custom_sensors.pv_curtailment_sensor import (
    HSEMPVTailedSensor,
)
from custom_components.hsem.custom_sensors.read_only_sensor import HSEMReadOnlySensor
from custom_components.hsem.custom_sensors.recommendation_interval_sensor import (
    HSEMRecommendationIntervalSensor,
)
from custom_components.hsem.custom_sensors.savings_sensor import (
    HSEMSavingsSensor,
)
from custom_components.hsem.custom_sensors.settings_recommendation_sensor import (
    HSEMSettingsRecommendationSensor,
)
from custom_components.hsem.custom_sensors.solar_confidence_sensor import (
    HSEMSolarConfidenceSensor,
)
from custom_components.hsem.custom_sensors.update_interval_sensor import (
    HSEMUpdateIntervalSensor,
)
from custom_components.hsem.custom_sensors.working_mode_sensor import (
    HSEMWorkingModeSensor,
)
from custom_components.hsem.utils.house_load import cfg_house_load_inputs
from custom_components.hsem.utils.misc import get_config_value

PARALLEL_UPDATES = 0


async def async_setup_entry(  # NOSONAR -- HA platform callback, must be async
    hass: HomeAssistant,
    config_entry: HSEMConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up HSEM sensors from a config entry."""

    # Retrieve the coordinator from runtime_data (Bronze rule: runtime-data).
    coordinator: HSEMDataUpdateCoordinator = config_entry.runtime_data.coordinator

    # Diagnostic sensors — all subscribe to coordinator updates.
    degraded_mode_sensor = HSEMDegradedModeSensor(config_entry, coordinator)
    read_only_sensor = HSEMReadOnlySensor(config_entry, coordinator)
    next_update_sensor = HSEMNextUpdateSensor(config_entry, coordinator)
    last_updated_sensor = HSEMLastUpdatedSensor(config_entry, coordinator)
    update_interval_sensor = HSEMUpdateIntervalSensor(config_entry, coordinator)
    recommendation_interval_sensor = HSEMRecommendationIntervalSensor(
        config_entry, coordinator
    )
    missing_entities_sensor = HSEMMissingEntitiesSensor(config_entry, coordinator)
    hardware_writes_sensor = HSEMHardwareWritesSensor(config_entry, coordinator)
    net_consumption_sensor = HSEMNetConsumptionSensor(config_entry, coordinator)
    battery_soc_sensor = HSEMBatterySoCSensor(config_entry, coordinator)
    force_mode_sensor = HSEMForceModeSensor(config_entry, coordinator)

    # EV1 sensors — only meaningful when the primary EV's planned load
    # (managed charging) is configured (issue #859).
    ev_entities = []
    if bool(get_config_value(config_entry, "hsem_ev_planned_load_enabled")):
        ev_entities = [
            HSEMEVChargingSensor(config_entry, coordinator),
            HSEMEVOptimalChargingPlanSensor(config_entry, coordinator),
            HSEMEVChargerCalculatedPowerSensor(config_entry, coordinator),
            HSEMEVChargerCurrentLimitSensor(config_entry, coordinator),
            HSEMEVSoCEconomicsSensor(config_entry, coordinator),
            HSEMEVSoCSensor(config_entry, coordinator),
        ]

    # EV2 sensors — only when the second EV's planned load is configured.
    ev_second_entities = []
    if bool(get_config_value(config_entry, "hsem_ev_second_planned_load_enabled")):
        ev_second_entities = [
            HSEMEVSecondOptimalChargingPlanSensor(config_entry, coordinator),
            HSEMEVSecondChargerCalculatedPowerSensor(config_entry, coordinator),
            HSEMEVSecondChargerCurrentLimitSensor(config_entry, coordinator),
            HSEMEVSecondSoCEconomicsSensor(config_entry, coordinator),
            HSEMEVSoCSensor(config_entry, coordinator, is_second=True),
        ]

    # Forecast accuracy sensor — exposes predicted-vs-actual metrics.
    forecast_accuracy_sensor = HSEMForecastAccuracySensor(config_entry, coordinator)

    # Solar confidence sensor — exposes per-hour PV forecast accuracy factors.
    solar_confidence_sensor = HSEMSolarConfidenceSensor(config_entry, coordinator)

    # Prediction accuracy sensor — SoC MAE, solar MAPE, action mix scorecard.
    prediction_accuracy_sensor = HSEMPredictionAccuracySensor(config_entry, coordinator)

    # PV curtailment sensor — detects when inverter throttles solar production.
    pv_curtailment_sensor = HSEMPVTailedSensor(config_entry, coordinator)

    # Working-mode sensor — subscribes to coordinator updates and owns hardware writes.
    working_mode_sensor = HSEMWorkingModeSensor(config_entry, coordinator)

    # Applier-status sensor — exposes write-and-verify results per cycle.
    applier_status_sensor = HSEMApplierStatusSensor(config_entry, coordinator)

    # Plan-explanation sensor — exposes the active planner strategy and score.
    plan_explanation_sensor = HSEMPlanExplanationSensor(config_entry, coordinator)

    # Daily plan-vs-actual sensor — exposes cumulative daily and historical metrics.
    daily_plan_vs_actual_sensor = HSEMDailyPlanVsActualSensor(config_entry, coordinator)

    # Effective discharge floor sensor — dynamic floor diagnostics.
    effective_discharge_floor_sensor = HSEMEffectiveDischargeFloorSensor(
        config_entry, coordinator
    )

    # Battery efficiency sensor — measured efficiency per power step (#1431).
    battery_efficiency_sensor = HSEMBatteryEfficiencySensor(config_entry, coordinator)
    # Grid charge power per battery temperature (issue #1513).
    battery_charge_rate_sensor = HSEMBatteryChargeRateSensor(config_entry, coordinator)
    # How long the battery lasts without the grid, and the plan's lowest SoC
    # (issue #1533).
    battery_lasts_until_sensor = HSEMBatteryLastsUntilSensor(config_entry, coordinator)
    battery_planned_minimum_sensor = HSEMBatteryPlannedMinimumSensor(
        config_entry, coordinator
    )

    # Financial sensors — export income, import cost, and net grid balance.
    export_income_sensor = HSEMExportIncomeSensor(config_entry, coordinator)
    import_cost_sensor = HSEMImportCostSensor(config_entry, coordinator)
    net_grid_balance_sensor = HSEMNetGridBalanceSensor(config_entry, coordinator)

    # Savings tracker sensor — exposes actual vs missed savings metrics.
    savings_sensor = HSEMSavingsSensor(config_entry, coordinator)

    # Performance (KPI) sensors — the last 24 h scored against hindsight.
    performance_sensors = build_performance_sensors(config_entry, coordinator)

    # Settings recommendation — result of the nightly settings replay (#1530).
    settings_recommendation_sensor = HSEMSettingsRecommendationSensor(
        config_entry, coordinator
    )

    # Monthly energy sensors — self-sufficiency, cycles, wear, round-trip loss.
    monthly_energy_sensors = build_monthly_energy_sensors(config_entry, coordinator)

    # OCPP charger sensors — expose charger state when OCPP server is enabled.
    # One set per EV: each set only when that EV's OCPP server is configured
    # (issue #859 — previously the primary set was always created).
    ocpp_entities = []
    if bool(get_config_value(config_entry, "hsem_ocpp_enabled")):
        ocpp_entities = [
            HSEMOCPPChargerStatusSensor(config_entry, coordinator),
            HSEMOCPPChargerPowerSensor(config_entry, coordinator),
            HSEMOCPPChargerInfoSensor(config_entry, coordinator),
            HSEMOCPPChargerSessionsSensor(config_entry, coordinator),
        ]

    ocpp_second_entities = []
    if bool(
        get_config_value(config_entry, "hsem_ev_second_planned_load_enabled")
    ) and bool(get_config_value(config_entry, "hsem_ocpp_second_enabled")):
        ocpp_second_entities = [
            HSEMOCPPChargerStatusSensor(config_entry, coordinator, charger_index=2),
            HSEMOCPPChargerPowerSensor(config_entry, coordinator, charger_index=2),
            HSEMOCPPChargerInfoSensor(config_entry, coordinator, charger_index=2),
            HSEMOCPPChargerSessionsSensor(config_entry, coordinator, charger_index=2),
        ]

    entities = [
        degraded_mode_sensor,
        read_only_sensor,
        next_update_sensor,
        last_updated_sensor,
        update_interval_sensor,
        recommendation_interval_sensor,
        missing_entities_sensor,
        hardware_writes_sensor,
        net_consumption_sensor,
        battery_soc_sensor,
        force_mode_sensor,
        *ev_entities,
        *ev_second_entities,
        applier_status_sensor,
        plan_explanation_sensor,
        forecast_accuracy_sensor,
        solar_confidence_sensor,
        prediction_accuracy_sensor,
        pv_curtailment_sensor,
        daily_plan_vs_actual_sensor,
        effective_discharge_floor_sensor,
        battery_efficiency_sensor,
        battery_charge_rate_sensor,
        battery_lasts_until_sensor,
        battery_planned_minimum_sensor,
        savings_sensor,
        *performance_sensors,
        settings_recommendation_sensor,
        *monthly_energy_sensors,
        export_income_sensor,
        import_cost_sensor,
        net_grid_balance_sensor,
        working_mode_sensor,
        *ocpp_entities,
        *ocpp_second_entities,
    ]
    async_add_entities(entities)
    # Reports why one of them is unknown, once per reason change (#1482).
    # The sensors added below are unavailable by design and are not watched.
    coordinator.unknown_sensor_monitor.watch(entities)

    # Derived house load (issue #1310) — only when an inverter and the power
    # meter are configured as its inputs.
    house_load = cfg_house_load_inputs(build_sensor_config(config_entry))
    if house_load is not None:
        inverters, power_meter = house_load
        async_add_entities(
            [HSEMHouseLoadPowerSensor(config_entry, inverters, power_meter)]
        )

    # Add power, energy and energy average sensors (these remain self-polling).
    power_sensors = []
    for hour in range(24):
        hour_start = hour
        hour_end = (hour + 1) % 24
        sensor = HSEMHouseConsumptionPowerSensor(
            config_entry, hour_start, hour_end, async_add_entities
        )
        power_sensors.append(sensor)

    # Add sensors to Home Assistant
    async_add_entities(power_sensors)
