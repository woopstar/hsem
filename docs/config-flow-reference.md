# HSEM Config Flow Reference

This document describes every step in the HSEM configuration and options flows.

---

## Config flow steps

The config flow is a multi-step wizard. Steps appear in this order:

```
quick_setup → init → prices → months → solcast → huawei_solar
    → battery_economics → power → ev → [ev_second] → ev_planned_load
    → [ev_second_planned_load] → ocpp
    → batteries_wait_mode → batteries_excess_export → weighted_values
    → energy_and_ml
```

### When options changes take effect

Most options are applied in place: saving the options flow triggers a
debounced coordinator re-run with the new values, with no integration reload.

The exceptions are the four flags that decide which entities exist (issue
#859): `hsem_ev_planned_load_enabled`, `hsem_ev_second_planned_load_enabled`,
`hsem_ocpp_enabled` and `hsem_ocpp_second_enabled`. Turning any of them on or
off makes HSEM reload its config entry automatically, so the EV switches,
target-SoC numbers, deadline times, EV sensors and OCPP charger sensors appear
or disappear right away (issue #1139). Entities of a flag that was turned off
stay in the entity registry as unavailable, keeping any name or icon
customisations if the flag is turned back on.

Changing any OCPP TLS setting (`hsem_ocpp_tls_mode`, one of the
`hsem_ocpp_tls_*_path` fields or `hsem_ocpp_tls_allow_cn_mismatch`) also
reloads the entry. The OCPP servers are
only built at setup, so applying the change in place would leave them serving
the old protocol: switching TLS on would keep plain `ws://` running (issue
#1341).

State writes by HSEM's own switches, numbers, times and selectors also land in
the config entry options. They never cause a reload.

### Restore from a backup

When `<config>/hsem_backups/` holds at least one `.json` file, the setup flow
opens with a menu (`setup_method`) instead of the first form:

- **Set up from scratch** continues with the steps above, unchanged.
- **Restore from a backup** sets HSEM up from a file written by
  [`hsem.export_data`](services-reference.md#13-hsemexport_data), or by HSEM when
  its config entry was deleted.

Without a backup file the menu is not shown and setup is as before. A file
that cannot be restored still brings up the menu: the `restore` step says why
it is rejected. On a
new Home Assistant, install HSEM, copy the backup file into
`<config>/hsem_backups/` and add the integration.

```
setup_method → restore → restore_confirm → (entry created)
```

#### Step: `restore`

| Field       | Key           | Default                | Description                                              |
| ----------- | ------------- | ---------------------- | -------------------------------------------------------- |
| Backup file | `backup_file` | Newest restorable file | A `.json` file in `<config>/hsem_backups/`, newest first |

The list holds every `.json` file in the folder. The chosen file gets the
checks `hsem.import_data` runs with `restore_configuration`. Nothing is
written in this step. A rejected file shows one of these errors and the form
stays open:

| Error                   | Cause                                                                                             |
| ----------------------- | ------------------------------------------------------------------------------------------------- |
| `backup_unreadable`     | The file is missing, too large or not JSON                                                        |
| `backup_invalid`        | Not an HSEM backup, a malformed backup, or a backup without configuration                         |
| `backup_too_new`        | Written by a newer HSEM version, or with a newer backup `schema_version`. Update HSEM first       |
| `backup_config_version` | The configuration has another config entry version, or a newer minor version, than this HSEM uses |

A backup with another config entry version cannot set HSEM up. Set HSEM up
from scratch and restore the learned data with `hsem.import_data` without
`restore_configuration`.

#### Step: `restore_confirm`

Shows the file, when and by which HSEM version it was written, and:

- **Not in the backup.** The redacted keys: charge point IDs
  (`hsem_ocpp_cpid`, `hsem_ocpp_second_cpid`), the OCPP certificate paths and
  anything named like a secret. They get their default.
- **Switched off.** Features that were on in the backup and need one of those
  values: `hsem_ocpp_enabled` and `hsem_ocpp_second_enabled` without their
  charge point ID, and both when `hsem_ocpp_tls_mode` is not `off`, since the
  certificate paths are redacted. HSEM does not start them with TLS off
  instead. Enter the values under **Configure** after the restore and switch
  the features on again.
- **Devices that do not exist here.** A `hsem_huawei_solar_device_id_*` option
  whose device is not in the device registry of this Home Assistant. Device
  IDs differ between installations, so on a new host this is every device.
  The option is left empty, as the setup form would reject it. Pick the
  devices under **Configure** after the restore. HSEM starts without them: a
  device is only used when HSEM writes to the inverter or the batteries, and
  those writes fail until it is set.
- **History files not restored.** The price history, when it was recorded from
  other price sensors or units than the configuration in the backup names.

Submitting replaces the history files under `.storage`, all or nothing, and
creates the config entry with the data and options from the backup. HSEM then
starts and loads the solar correction, the forecast accuracy records and the
hourly averages. If the files cannot be written, or `hsem.import_data` is
running, the step shows `backup_write_failed` and no entry is created.

History files survive the removal of HSEM. When one is under `.storage`, the
restore replaces it and says so in this step. It first saves the existing
history as `hsem_backup_<date>_<time>_before_import.json`, as
`hsem.import_data` does, and shows the path when the entry is created. If that
file cannot be written, the step shows `backup_safety_copy_failed`, nothing is
replaced and no entry is created. That backup holds history and no
configuration: `hsem.import_data` can import it, the setup flow cannot.

Entity IDs from the backup that do not exist on this Home Assistant show up as
missing entities until you correct them under **Configure**. The restore does
not test the price and battery sensors the way the last step of a normal setup
does.

### Step: `quick_setup`

Initial entity auto-detection step. Scans available HA entities and
pre-populates the config flow with discovered sensors and devices.

| Field              | Key | Default | Description                                            |
| ------------------ | --- | ------- | ------------------------------------------------------ |
| Confirm & Continue | —   | —       | Accept auto-detected entities and skip to final review |
| Advanced Setup     | —   | —       | Proceed through the full step-by-step wizard           |

When the user selects "Confirm & Continue", all auto-detected entities
are saved and the config flow jumps directly to `energy_and_ml` for
review and confirmation. Selecting "Advanced Setup" walks through
every step in order so individual entities can be customised.

### Step: `init`

| Field                   | Key                                    | Default                            | Description                                                                                                       |
| ----------------------- | -------------------------------------- | ---------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Device name             | `device_name`                          | `"Huawei Solar Energy Management"` | Friendly name for the integration                                                                                 |
| Update interval         | `hsem_update_interval`                 | 5 minutes                          | Coordinator polling interval                                                                                      |
| Recommendation interval | `hsem_recommendation_interval_minutes` | 15 minutes                         | Planner slot resolution (15 or 60 minutes)                                                                        |
| Planning horizon        | `hsem_recommendation_interval_length`  | 48 hours                           | Physical horizon: 12, 24, 36, or 48 hours (72 h removed in issue #1002; legacy stored values are clamped to 48 h) |
| Read-only mode          | `hsem_read_only`                       | `False`                            | Block all hardware writes when enabled                                                                            |
| Verbose logging         | `hsem_verbose_logging`                 | `False`                            | Enable debug-level planner logging                                                                                |

### Step: `prices`

Generic electricity price sensor configuration. Provider-agnostic — supports
Strømligning, Open Spot Forecast, Energi Data Service, Nordpool, Amber Electric,
and any other price source. See
[Recommended setup: Strømligning and Open Spot Forecast](price-scaling.md#recommended-setup-strømligning-and-open-spot-forecast)
for which sensor goes in which field.

A price sensor with no forecast attribute, such as a template sensor holding
a fixed feed-in tariff, is read as a flat price: its numeric state applies
to every slot of the horizon. While it is unavailable its slots count as
missing and the planner estimates them (issue #978).

| Field                             | Key                                             | Default                                 | Description                                                                                                                                                                                                                                                                                                                                                                                       |
| --------------------------------- | ----------------------------------------------- | --------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Import price sensor               | `hsem_import_electricity_price_sensor`          | `sensor.stromligning_current_price_vat` | HA entity for import price                                                                                                                                                                                                                                                                                                                                                                        |
| Export price sensor               | `hsem_export_electricity_price_sensor`          | `sensor.stromligning_spotprice_ex_vat`  | HA entity for export price                                                                                                                                                                                                                                                                                                                                                                        |
| Import price forecast sensor      | `hsem_import_electricity_price_forecast_sensor` | —                                       | Optional sensor or binary sensor that extends the import prices; wins where both cover a slot.                                                                                                                                                                                                                                                                                                    |
| Export price forecast sensor      | `hsem_export_electricity_price_forecast_sensor` | —                                       | Optional sensor or binary sensor that extends the export prices; wins where both cover a slot.                                                                                                                                                                                                                                                                                                    |
| Export min price                  | `hsem_export_electricity_min_price`             | 0.0                                     | Minimum export price for intentional battery-to-grid discharge. By default (see the curtailment option below), the inverter does not throttle the grid feed-in limit for non-negative prices; surplus PV export is allowed up to `max_grid_export_power_kw` regardless of this threshold (issue #767). Negative export prices always trigger a physical block because exporting then costs money. |
| Export fee per kWh                | `hsem_export_fee_per_kwh`                       | 0.0                                     | Retailer margin/balancing fee per kWh exported (issue #925), subtracted from the raw export price everywhere export profitability is decided. A raw price that is positive but net-negative after this fee is treated like a negative price — PV export gets physically curtailed.                                                                                                                |
| Curtail PV below export min price | `hsem_curtail_pv_below_export_min_price`        | `False`                                 | Opt-in (issue #930). When enabled, the applier also physically blocks grid export (the same watt floor used for negative prices) whenever the export price drops below the minimum export price above, even if it is still non-negative. When disabled (default), the #767 behavior applies unchanged.                                                                                            |
| Price update interval             | `hsem_electricity_price_update_interval`        | 15 minutes                              | How often the price source publishes (15, 30, or 60)                                                                                                                                                                                                                                                                                                                                              |

### Step: `months`

Seasonal month classification.

| Field         | Key                  | Default                 | Description                                                                                                                                                           |
| ------------- | -------------------- | ----------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Summer months | `hsem_months_summer` | `[4, 5, 6, 7, 8, 9]`    | Months classified as summer (derived as the complement of winter)                                                                                                     |
| Winter months | `hsem_months_winter` | `[1, 2, 3, 10, 11, 12]` | Months classified as winter. Selecting **all 12 months** is allowed (issue #725) — this keeps Winter/Spring (TOU) mode active year-round and the summer set is empty. |

### Step: `solcast`

PV forecast sensor configuration.

| Field               | Key                                            | Default                                        | Description                          |
| ------------------- | ---------------------------------------------- | ---------------------------------------------- | ------------------------------------ |
| Forecast today      | `hsem_solcast_pv_forecast_forecast_today`      | `sensor.solcast_pv_forecast_forecast_today`    | Today's Solcast forecast             |
| Forecast tomorrow   | `hsem_solcast_pv_forecast_forecast_tomorrow`   | `sensor.solcast_pv_forecast_forecast_tomorrow` | Tomorrow's Solcast forecast          |
| Forecast likelihood | `hsem_solcast_pv_forecast_forecast_likelihood` | `pv_estimate`                                  | Attribute key for the estimate field |

HSEM reads the forecast from the sensors' `detailedHourly` attribute and, when
the Solcast integration also publishes it, the half-hourly `detailedForecast`
attribute. Either one is enough, and both may be enabled. Both hold **average
power in kW** per period (issue #1191):

- With only `detailedHourly`, the planner gets one value per hour and splits
  it evenly over the hour's slots.
- With `detailedForecast`, 15- and 30-minute planner slots follow the
  half-hourly forecast, so the morning ramp and the evening fall-off are
  planned in half-hour steps. At 60-minute slots the two half-hours are
  averaged.
- A source at 15-minute cadence in the same attribute format reaches
  15-minute slots at 15-minute resolution.

### Step: `huawei_solar`

Huawei Solar inverter and battery entity configuration (device selectors and entity sensors only).

| Field                     | Key                                                                | Default                                                 | Description                                                                                                                                                                                                                                                                                                                                                           |
| ------------------------- | ------------------------------------------------------------------ | ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Inverter 1 device ID      | `hsem_huawei_solar_device_id_inverter_1`                           | —                                                       | Device registry ID for inverter 1                                                                                                                                                                                                                                                                                                                                     |
| Inverter 2 device ID      | `hsem_huawei_solar_device_id_inverter_2`                           | —                                                       | Device registry ID for inverter 2 (optional)                                                                                                                                                                                                                                                                                                                          |
| Batteries device ID       | `hsem_huawei_solar_device_id_batteries`                            | —                                                       | Device registry ID for battery                                                                                                                                                                                                                                                                                                                                        |
| Batteries 2 device ID     | `hsem_huawei_solar_device_id_batteries_2`                          | —                                                       | Device registry ID for second battery (optional)                                                                                                                                                                                                                                                                                                                      |
| TOU controller device ID  | `hsem_huawei_solar_device_id_tou_controller`                       | —                                                       | Optional EMMA device. When set, TOU periods and the grid export limit are written to this device instead of the battery and inverter devices (required when an EMMA manages the batteries)                                                                                                                                                                            |
| Working mode              | `hsem_huawei_solar_batteries_working_mode`                         | `select.batteries_working_mode`                         | Battery working mode select (LUNA2000 or EMMA)                                                                                                                                                                                                                                                                                                                        |
| End of discharge SoC      | `hsem_huawei_solar_batteries_end_of_discharge_soc`                 | `number.batteries_end_of_discharge_soc`                 | Min SoC floor entity                                                                                                                                                                                                                                                                                                                                                  |
| State of capacity         | `hsem_huawei_solar_batteries_state_of_capacity`                    | `sensor.batteries_state_of_capacity`                    | SoC sensor                                                                                                                                                                                                                                                                                                                                                            |
| Charging cutoff capacity  | `hsem_huawei_solar_batteries_charging_cutoff_capacity`             | `number.batteries_end_of_charge_soc`                    | Max SoC during charging                                                                                                                                                                                                                                                                                                                                               |
| Grid charge cutoff SoC    | `hsem_huawei_solar_batteries_grid_charge_cutoff_soc`               | `number.batteries_grid_charge_cutoff_soc`               | Max SoC when charging from grid                                                                                                                                                                                                                                                                                                                                       |
| Max charging power        | `hsem_huawei_solar_batteries_maximum_charging_power`               | `number.batteries_maximum_charging_power`               | Max charge power                                                                                                                                                                                                                                                                                                                                                      |
| Max discharging power     | `hsem_huawei_solar_batteries_maximum_discharging_power`            | `number.batteries_maximum_discharging_power`            | Number entity HSEM writes the discharge limit to. The limit comes from the rated capacity and never exceeds the entity's own `max` (issue #1291)                                                                                                                                                                                                                      |
| Grid charge maximum power | `hsem_huawei_solar_batteries_grid_charge_maximum_power`            | —                                                       | Optional. Written by the live phase-aware charging safety limiter (issue #831, `hsem_phase_aware_charging_enabled` in the `power` step) to cap grid-funded charging below the main fuse's per-phase limit. Required only when that limiter is enabled                                                                                                                 |
| Charge/discharge power    | `hsem_huawei_solar_batteries_charge_discharge_power`               | —                                                       | Optional. Signed instantaneous battery power sensor (positive = charging, negative = discharging). Required by the phase-aware charging safety limiter to remove Huawei's own contribution from the live phase snapshot before computing headroom. Also read without the limiter, for the savings tracker: without it, savings from battery discharge are not counted |
| Rated capacity            | `hsem_huawei_solar_batteries_rated_capacity`                       | `sensor.batteries_rated_capacity`                       | Nameplate capacity sensor                                                                                                                                                                                                                                                                                                                                             |
| TOU periods               | `hsem_huawei_solar_batteries_tou_charging_and_discharging_periods` | `sensor.batteries_tou_charging_and_discharging_periods` | TOU period schedule                                                                                                                                                                                                                                                                                                                                                   |
| Excess PV use             | `hsem_huawei_solar_batteries_excess_pv_energy_use_in_tou`          | `select.batteries_excess_pv_energy_use_in_tou`          | Excess PV mode in TOU                                                                                                                                                                                                                                                                                                                                                 |
| Active power control      | `hsem_huawei_solar_inverter_active_power_control`                  | `sensor.inverter_active_power_control`                  | Optional. Export power control mode, read back to verify export limit writes. Leave empty on EMMA systems (no such sensor): the limit is then written once per change and reported `unverified` (issue #1120)                                                                                                                                                         |

### Step: `battery_economics`

Battery depreciation and efficiency parameters.

| Field                         | Key                                         | Default | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| ----------------------------- | ------------------------------------------- | ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Purchase price                | `hsem_batteries_purchase_price`             | 0       | Battery system cost                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| Expected cycles               | `hsem_batteries_expected_cycles`            | 6000    | Total expected lifetime cycles                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Cycle cost                    | `hsem_batteries_cycle_cost`                 | 0       | Extra per-kWh wear margin                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Capacity loss at EOL          | `hsem_batteries_capacity_loss_pct`          | 30 %    | Expected capacity loss at end-of-life (%)                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Charge efficiency             | `hsem_batteries_charge_efficiency`          | 98 %    | Charge-side efficiency                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Discharge efficiency          | `hsem_batteries_discharge_efficiency`       | 98 %    | Discharge-side efficiency                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Planner solver time limit     | `hsem_planner_solver_time_limit_s`          | 2 s     | Maximum time for one MILP solve, 1–10 s (issue #1309). A solve that reaches it uses the best plan found so far, which can be far from optimal. Raise it only when the Plan Strategy sensor shows `solver_status: time_limit`; a higher limit makes every update cycle longer, and a cycle can run up to three solves                                                                                                                                                          |
| Plan with measured efficiency | `hsem_batteries_learned_efficiency_enabled` | Off     | Experimental (issue #1431). The planner uses a measured round trip: the AC-side monthly one when an AC-side battery power sensor is configured, else the one measured at the battery (40 measurements and 10 kWh per direction; inverter loss not included). Only below the configured round trip, and never under 70 %. Both configured values are scaled by the same factor. The last trusted value is kept when a measurement lapses                                       |
| Estimated price tail          | `hsem_terminal_price_tail_enabled`          | Off     | Experimental (issue #1453). Values the energy left at the horizon end half with price-history prices for the 24 hours after it. Only when no published price reaches past the horizon. Changes that end value only, never a slot. Off by default: no cost gain in backtests, and slower solves                                                                                                                                                                                |
| Load forecast reserve         | `hsem_load_reserve_enabled`                 | Off     | Experimental (issue #1361). The optimiser may keep a reserve in the battery through an expensive period, sized from how far the load forecast has been off over the same hours on earlier days (at most two standard deviations). It keeps only the part that costs less to carry than a shortfall is expected to cost. None with flat prices, a full battery or fewer than seven days of forecast history. Shown in the `load_reserve` attribute of the Plan Strategy sensor |

### Step: `power`

Power sensor configuration.

| Field                        | Key                                                        | Default                             | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| ---------------------------- | ---------------------------------------------------------- | ----------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| House consumption power      | `hsem_house_consumption_power`                             | `sensor.power_house_load`           | House load power sensor. **Watts expected** — automatically normalized from a declared `unit_of_measurement` (e.g. kW), and from live-timer samples too (issue #946). Optional since issue #1310: leave it empty when the installation has no house sensor and the inverter and power meter inputs below are set; HSEM then uses its derived `sensor.hsem_house_load_power`. A configured sensor that exists always wins; one that does not exist also falls back to the derived sensor. See [home.md](home.md#where-does-the-house-consumption-power-come-from)                                                                                                                                                            |
| Inverter active power        | `hsem_huawei_solar_inverter_active_power`                  | —                                   | Optional (issue #1310). Inverter 1's active power (`sensor.inverter_active_power`, positive when producing). With the power meter below, HSEM derives the house load: Σ inverter active power − power meter active power                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Inverter 2 active power      | `hsem_huawei_solar_inverter_2_active_power`                | —                                   | Optional (issue #1310). A second inverter's active power, added to inverter 1's. Requires inverter 1                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Power meter active power     | `hsem_huawei_solar_power_meter_active_power`               | —                                   | Optional (issue #1310). The power meter's active power (`sensor.power_meter_active_power`, positive when exporting). Generation that does not pass through a Huawei inverter is not seen; an EV charger behind the meter is included                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Solar production power       | `hsem_solar_production_power`                              | `sensor.power_inverter_input_total` | PV production sensor. **Watts expected** — automatically normalized from a declared `unit_of_measurement` (e.g. kW), and from live-timer samples too (issue #946)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| House includes EV            | `hsem_house_power_includes_ev_charger_power`               | `True`                              | Whether the raw live house meter includes EV charger power (CT position). HSEM separately derives per-EV normalized planner-baseline accounting from configured EV power telemetry                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| Main fuse amps               | `hsem_main_fuse_amps`                                      | 25                                  | Main fuse/breaker rating in amps. Set to 0 to disable. The MILP optimizer will respect this limit when scheduling battery and EV charging                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Main fuse phases             | `hsem_main_fuse_phases`                                    | 3                                   | Electrical phase count (1 or 3). Single-phase installations MUST set this to 1 — setting 3 on a single-phase install makes the fuse constraint 3× too permissive                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Max grid export power        | `hsem_max_grid_export_power_kw`                            | 0                                   | DNO/inverter grid export cap in kW for export-limited connections (issue #726). The MILP planner never schedules export above this limit, and the applier writes this value in watts to the inverter when export is allowed (issue #770). Set to 0 to disable                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Phase A/B/C power or current | `hsem_huawei_solar_power_meter_phase_{a,b,c}_active_power` | —                                   | Optional. Live per-phase **power (W/kW) or current (A/mA)** sensors, e.g. the Huawei power meter's `sensor.power_meter_phase_{a,b,c}_active_power` or `sensor.power_meter_current`/`_2`/`_3`, or a HAN/P1 reader. Each field is detected from its own `unit_of_measurement`; only `power` and `current` device classes are offered. The fuse is checked in amps: a current reading is used as its magnitude (always import), a power reading is divided by the phase voltage. A missing or other unit (e.g. `var`) makes the phase unavailable, which blocks the checks below and logs a WARNING (issue #1119). Required by the phase-aware charging limiter and by a `three_phase_switchable` EV charger's phase-mode hold |
| Phase A/B/C voltage          | `hsem_huawei_solar_power_meter_phase_{a,b,c}_voltage`      | —                                   | Optional. Live per-phase voltage sensors (e.g. `sensor.power_meter_phase_{a,b,c}_voltage`), used to convert a power reading into current for the fuse check. 230 V is assumed when unset, unavailable, or outside 90–264 V (issue #1119)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Enable phase-aware charging  | `hsem_phase_aware_charging_enabled`                        | `False`                             | Enable a live safety check immediately before each Huawei grid-charge hardware write (issue #831). Uses the three phase power-or-current sensors above plus the grid-charge maximum-power entity (`huawei_solar` step) to cap grid-funded charging so it never pushes a phase over the fuse rating, even if load changed since the plan was solved. Requires `hsem_main_fuse_phases = 3` and all four entities configured                                                                                                                                                                                                                                                                                                   |

### Step: `ev`

Primary EV charger configuration.

| Field                                 | Key                                         | Default | Description                                                                                                                                                                                                                                                                                                                          |
| ------------------------------------- | ------------------------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| EV charger status                     | `hsem_ev_charger_status`                    | —       | Charger status sensor entity                                                                                                                                                                                                                                                                                                         |
| EV charger power                      | `hsem_ev_charger_power`                     | —       | Charger power sensor entity. **Watts expected** — a sensor reporting kW must have `unit_of_measurement: kW` so HSEM can convert it automatically                                                                                                                                                                                     |
| EV SoC sensor                         | `hsem_ev_soc`                               | —       | EV battery SoC sensor                                                                                                                                                                                                                                                                                                                |
| EV SoC target                         | `hsem_ev_soc_target`                        | 80 %    | EV target SoC                                                                                                                                                                                                                                                                                                                        |
| EV connected sensor                   | `hsem_ev_connected`                         | —       | Binary sensor for EV plugged in                                                                                                                                                                                                                                                                                                      |
| Allow charge past target              | `hsem_ev_allow_charge_past_target_soc`      | `False` | Allow charging beyond target SoC from surplus PV, valued against export by avoided future import cost                                                                                                                                                                                                                                |
| Past-target confidence factor         | `hsem_ev_past_target_confidence_factor`     | `0.9`   | Discount (0.0–1.0) applied to the avoided-future-import valuation used for past-target charging                                                                                                                                                                                                                                      |
| Auto-Full on negative price           | `hsem_ev_auto_full_negative_price`          | `False` | Charge the primary EV at full power while the import price is ≤ 0                                                                                                                                                                                                                                                                    |
| Charge below minimum SoC              | `hsem_ev_min_soc_charge_enabled`            | `False` | Charge at full power, whatever the price or deadline, while the EV SoC is below the minimum SoC (issue #1323)                                                                                                                                                                                                                        |
| Minimum SoC                           | `hsem_ev_min_soc_charge_soc`                | 20 %    | Threshold (1–100 %) for the field above; also `number.hsem_ev_min_soc_charge_soc`                                                                                                                                                                                                                                                    |
| Charge at a cheap price               | `hsem_ev_cheap_price_charge_enabled`        | `False` | Charge at full power while the import price is at or below the maximum price (issue #1324)                                                                                                                                                                                                                                           |
| Maximum price for immediate charging  | `hsem_ev_cheap_price_charge_max_price`      | 0.00    | Threshold (−10 to 10) in the import price sensor's own unit; also `number.hsem_ev_cheap_price_charge_max_price`                                                                                                                                                                                                                      |
| Allow Huawei discharge while charging | `hsem_ev_charger_force_max_discharge_power` | `False` | Permission (not a command): allows the Huawei house battery to discharge while this EV is charging. Huawei exposes one global discharge limit shared by the battery and every EV, so leaving this off forces battery discharge to 0 W whenever the EV is active/planned. Enabling it requires a ceiling above 0 W below (issue #991) |
| Max discharge power                   | `hsem_ev_charger_max_discharge_power`       | 0       | Discharge ceiling (W) while this EV charges, once permission above is granted. The applier's actual cap is the planner's own solved discharge rate for the slot, clamped to this ceiling — never a command on its own. Must be above 0 W when the permission is enabled; a 0 W ceiling silently blocks all discharge (issue #991)    |

### Step: `ev_second`

Second EV charger configuration (identical fields to primary EV step; only shown when second EV enabled).

### Step: `ev_planned_load`

Primary EV planned load integration (optional, default disabled).

| Field                      | Key                                               | Default          | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| -------------------------- | ------------------------------------------------- | ---------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Enable                     | `hsem_ev_planned_load_enabled`                    | `False`          | Master switch                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Battery capacity           | `hsem_ev_planned_load_battery_capacity_kwh`       | 0.0              | EV battery nameplate capacity (kWh)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| Charger power              | `hsem_ev_planned_load_charger_power_kw`           | 0.0              | Charger AC output (kW)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Charger efficiency         | `hsem_ev_planned_load_charger_efficiency`         | 100 %            | Charger efficiency                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Charger min power          | `hsem_ev_planned_load_charger_min_power_w`        | 1380 W           | Minimum charger power for physical operation                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Charger phase topology     | `hsem_ev_planned_load_charger_phase_topology`     | `single_phase`   | How the charger spreads load across mains phases. `single_phase` (safe default) makes the hard per-phase fuse rows assume the whole command can land on one phase; `three_phase_balanced` charges only one third to each phase; `three_phase_switchable` models both executable modes and avoids disruptive mode changes during active below-target charging when safety, deadline feasibility, target protection, and material economics permit. See [planner-spec.md](planner-spec.md) _Optional hard per-phase charging protection_ and _EV charger command stability_.                                                        |
| Deadline safety margin     | `hsem_ev_planned_load_deadline_safety_margin_pct` | 0 %              | Extra energy budgeted above the target SoC so charging friction doesn't miss the deadline. Opt-in.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Ceiling deadband           | `hsem_ev_planned_load_command_deadband_a`         | 3 A              | Smallest _reduction_ in the published charging ceiling that is actually applied (0–5 A). Raising the ceiling is normally never delayed. For `three_phase_switchable`, the same setting also enables active-session phase-mode hysteresis in both directions. Neither hold applies while charging past target SoC, where the ceiling is the PV surplus (issue #1015). 0 disables both. See [planner-spec.md](planner-spec.md) _EV charger command stability_.                                                                                                                                                                      |
| Slot-tail stop suppression | `hsem_ev_planned_load_stub_floor_minutes`         | 2 min            | In the last N minutes of a slot, suppress a 0 W command while the EV still has unmet need before its deadline (0–10 min). Prevents a stop/restart handshake over a few seconds of leftover slot. 0 disables.                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Economics table deadlines  | `hsem_ev_planned_load_economics_deadlines`        | `08:00`, `17:00` | Times of day (`HH:MM`, up to 3) for the cost table of `sensor.hsem_ev_soc_economics`: the cost of charging to each target SoC by the next occurrence of each time. The EV's own deadline (`time.hsem_ev_deadline_time`) is always added as an extra column, so it does not need to be listed; an empty list leaves only that column. Duplicates are ignored. A malformed time is rejected with `invalid_time_value`, more than 3 different times with `too_many_economics_deadlines`. Each time adds up to 5 planner runs per recompute. See [sensors-reference.md](sensors-reference.md#ev-soc-economics-sensors) (issue #1344). |

The planner's per-slot charging decision for this charger is published as a
whole-amp ceiling on the diagnostic sensor `sensor.hsem_ev_charger_current_limit`
(and `sensor.hsem_ev_second_charger_current_limit` for the second EV) for an
external current controller to consume — no separate config field. Conversion
respects the charger's `..._charger_phase_topology` above. See
[planner-spec.md](planner-spec.md) _Published charging ceiling and
stranded-residue re-portioning_.

Target SoC and deadline are configured outside this step:

- **Target SoC**: via the number entity `number.hsem_ev_target_soc`
- **Deadline**: via the HSEM time entity `time.hsem_ev_deadline_time`
- **Smart charging**: via the HSEM switch `switch.hsem_ev_smart_charging`
- **Force charge now**: via the HSEM switch `switch.hsem_ev_force_charge_now`
- **Charge below minimum SoC**: via `switch.hsem_ev_min_soc_charge_enabled` and
  `number.hsem_ev_min_soc_charge_soc`, or in the EV charger step
- **Charge at a cheap price**: via `switch.hsem_ev_cheap_price_charge_enabled` and
  `number.hsem_ev_cheap_price_charge_max_price`, or in the EV charger step
- **Allow charge past target**: via `hsem_ev_allow_charge_past_target_soc` in the EV charger step
- **Past-target confidence factor**: via `hsem_ev_past_target_confidence_factor` in the EV charger step

### Step: `ev_second_planned_load`

Second EV planned load integration (identical fields; only shown when second EV enabled).
Each charger carries its own `..._charger_phase_topology`, so a three-phase
primary charger and a single-phase second charger are modelled independently.
The same holds for `..._economics_deadlines`: the second EV's table
(`sensor.hsem_ev_second_soc_economics`) uses its own list and always adds
`time.hsem_ev_second_deadline_time`.

### Step: `ocpp`

OCPP (Open Charge Point Protocol) integration for EV charger remote control.
HSEM runs **one OCPP server per EV**: the primary EV's charger connects to the
primary server, and — when the second EV is enabled — the second EV's charger
can connect to a dedicated second server on its own port. The second-server
fields are only shown when the second EV is configured.

| Field                           | Key                                   | Default | Description                                                                                                                                                                                                             |
| ------------------------------- | ------------------------------------- | ------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| OCPP enabled                    | `hsem_ocpp_enabled`                   | `False` | Master switch for OCPP integration                                                                                                                                                                                      |
| OCPP port                       | `hsem_ocpp_port`                      | `9000`  | TCP port for the primary EV's OCPP WebSocket server                                                                                                                                                                     |
| OCPP charge point ID            | `hsem_ocpp_cpid`                      | —       | Charge point identifier (as configured in the charger)                                                                                                                                                                  |
| Start window                    | `hsem_ocpp_start_window_s`            | `60`    | Seconds a positive target must hold before `RemoteStartTransaction` is sent. Force charge now skips it (issue #1381)                                                                                                    |
| Stop window                     | `hsem_ocpp_stop_window_s`             | `180`   | Seconds a zero target must hold before `RemoteStopTransaction` is sent                                                                                                                                                  |
| Charging rate unit              | `hsem_ocpp_charging_rate_unit`        | `auto`  | Unit used in charging profiles. `auto` negotiates from the charger's reported `ChargingScheduleAllowedChargingRateUnit` and prefers watts (unambiguous for auto-phase-switching chargers); `amps`/`watts` force a unit  |
| Second OCPP enabled             | `hsem_ocpp_second_enabled`            | `False` | Enable the dedicated second-EV server (only shown with second EV)                                                                                                                                                       |
| Second OCPP port                | `hsem_ocpp_second_port`               | `9001`  | TCP port for the second EV's OCPP WebSocket server (must differ from the primary port)                                                                                                                                  |
| Second charge point ID          | `hsem_ocpp_second_cpid`               | —       | Charge point identifier of the second EV charger                                                                                                                                                                        |
| Second charging rate unit       | `hsem_ocpp_second_charging_rate_unit` | `auto`  | Same as the primary server's charging rate unit, for the second charger                                                                                                                                                 |
| TLS mode                        | `hsem_ocpp_tls_mode`                  | `off`   | Encryption for both servers: `off` (plain `ws://`), `tls` (`wss://` with a server certificate), `mtls` (`wss://` and a client certificate whose CN matches the CPID). If TLS cannot be set up, the servers stay stopped |
| Server certificate path         | `hsem_ocpp_tls_server_cert_path`      | —       | Your own server certificate (PEM). Empty: use the certificate HSEM generates in `/ssl/hsem/ocpp/` (or `<config>/ssl/hsem/ocpp/`)                                                                                        |
| Server key path                 | `hsem_ocpp_tls_server_key_path`       | —       | Private key (PEM) for your own server certificate. Set both paths or neither                                                                                                                                            |
| Client CA path                  | `hsem_ocpp_tls_client_ca_path`        | —       | `mtls` only: CA that charger client certificates must chain to. Empty: use HSEM's CA                                                                                                                                    |
| Allow certificate name mismatch | `hsem_ocpp_tls_allow_cn_mismatch`     | `False` | `mtls` only: accept a client certificate whose CN differs from the CPID (for chargers whose certificate names their serial number). It must still chain to the client CA, but can then connect under any CPID           |

The TLS paths are only validated when TLS is on: each file must exist, the
certificate and key must load together, and the client CA must be a valid PEM
certificate. See
[Securing the OCPP connection](ev-charge-plan-setup.md#securing-the-ocpp-connection-tls).

### Step: `batteries_wait_mode`

Battery wait-mode behaviour.

| Field                     | Key                                  | Default  | Description                                                                                                                                                                                                                                                                                                                                   |
| ------------------------- | ------------------------------------ | -------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Wait mode behaviour       | `hsem_batteries_wait_mode_behavior`  | `strict` | `strict` keeps the battery idle in Wait mode; `self_consumption_with_reserve` allows normal household self-consumption while protecting the planner's required battery reserve                                                                                                                                                                |
| Top-up charge power floor | `hsem_batteries_topup_min_power_pct` | 10 %     | Lowest grid-charging power, as a percentage of the charging-power entity's `max` attribute, when HSEM scales `maximum_charging_power` to the energy planned for the live `batteries_charge_grid` slot (issue #1364). On every other label the entity is restored to its maximum. 0 switches the scaling off and HSEM never writes the entity. |

### Step: `batteries_excess_export`

Excess battery export configuration, and the optional house-battery target SoC
built from PV that would otherwise be exported.

| Field                     | Key                                             | Default         | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| ------------------------- | ----------------------------------------------- | --------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Enable excess export      | `hsem_batteries_enable_excess_export`           | `False`         | Master switch                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| Discharge buffer          | `hsem_batteries_excess_export_discharge_buffer` | 10 %            | Conditional SoC reserve retained through the demand window after intentional battery export. Every slot in one contiguous PV-surplus run shares the same later checkpoint; direct PV export is unaffected.                                                                                                                                                                                                                                                                                                                 |
| Forecast reserve          | `hsem_batteries_forecast_reserve_pct`           | 0 % (disabled)  | Extra absolute SoC percentage points above Huawei's hardware end-of-discharge limit that intentional battery export must retain **immediately after** each export slot (issue #807) — unlike the discharge buffer above, a later forecast PV/grid refill cannot justify spending it first. Ordinary household self-consumption may still use the energy when the forecast is wrong; direct PV export is unaffected. Range 0–50 %.                                                                                          |
| Battery export min price  | `hsem_batteries_export_min_price`               | `0.0`           | Per-slot hard floor for intentional battery-to-grid export (issue #752). When > 0, the MILP forbids marking a slot as `force_batteries_discharge` when the export price is strictly below this floor — the battery can still serve house load in those slots. Reaching the threshold does NOT automatically trigger export; the optimizer still decides whether selling is worthwhile. Applies only to intentional battery-to-grid export, not to normal self-consumption, PV export, or PV charging. Set to 0 to disable. |
| Price threshold           | —                                               | Auto-calculated | Computed from battery depreciation settings at runtime                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| Enable battery target SoC | `hsem_batteries_target_soc_enabled`             | `False`         | Opt-in house-battery target by a daily deadline (issue #1109). Builds an extra reserve towards the target using **only PV that would otherwise be exported**. Never increases grid import, and never reduces or replaces the grid charging or discharge the normal plan already needs.                                                                                                                                                                                                                                     |
| Battery target SoC        | `hsem_batteries_target_soc_pct`                 | 100 %           | Target as absolute SoC, including Huawei's end-of-discharge limit. Range 0–100 %. Clamped to the configured maximum SoC.                                                                                                                                                                                                                                                                                                                                                                                                   |
| Battery target time       | `hsem_batteries_target_soc_time`                | `17:00:00`      | Daily local time by which the target should be reached. A deadline, not "charge as soon as possible": HSEM may export now when enough surplus is forecast later. Only the next occurrence is planned; after it the battery behaves normally. An invalid time is rejected with `invalid_time_value`.                                                                                                                                                                                                                        |

### Step: `weighted_values`

Consumption prediction weight configuration.

| Field         | Key                                        | Default | Description               |
| ------------- | ------------------------------------------ | ------- | ------------------------- |
| Weight 1-day  | `hsem_house_consumption_energy_weight_1d`  | 25 %    | Weight for 1-day average  |
| Weight 3-day  | `hsem_house_consumption_energy_weight_3d`  | 30 %    | Weight for 3-day average  |
| Weight 7-day  | `hsem_house_consumption_energy_weight_7d`  | 30 %    | Weight for 7-day average  |
| Weight 14-day | `hsem_house_consumption_energy_weight_14d` | 15 %    | Weight for 14-day average |

Battery parameters and planner settings in this step duplicate their primary-step
counterparts and are kept for backward compatibility during migration.

### Step: `energy_and_ml`

Energy meter entities and ML consumption prediction (last step, creates entry).

| Field                    | Key                                                    | Default | Description                                                                                                                                                                                                                                                                                                                                                                        |
| ------------------------ | ------------------------------------------------------ | ------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Grid Import Energy       | `hsem_grid_import_energy_entity`                       | —       | Cumulative grid import meter. **kWh expected** — automatically normalized from a declared `unit_of_measurement` (e.g. Wh), including recorder-history reads used for ML training (issue #946). Not used for ML (issue #1497).                                                                                                                                                      |
| Grid Export Energy       | `hsem_grid_export_energy_entity`                       | —       | Cumulative grid export meter. **kWh expected** — automatically normalized from a declared `unit_of_measurement` (issue #946). Used for net consumption.                                                                                                                                                                                                                            |
| AC-Side Battery Power    | `hsem_battery_ac_power_entity`                         | —       | Optional. Signed power of the battery on the AC side of its inverter, positive while charging. **A power unit is required** (W, kW, MW): a sensor with another unit or without one is not read. Only used for `sensor.hsem_monthly_ac_round_trip_loss` (issue #1450). Leave empty when no sensor measures the battery alone, as on a Huawei hybrid inverter. Can be cleared again. |
| PV Energy                | `hsem_pv_energy_entity`                                | —       | Cumulative PV production meter. **kWh expected** — automatically normalized from a declared `unit_of_measurement` (issue #946).                                                                                                                                                                                                                                                    |
| ML enabled               | `hsem_ml_consumption_enabled`                          | `False` | Enable ridge regression predictor instead of rolling averages.                                                                                                                                                                                                                                                                                                                     |
| House consumption energy | `hsem_ml_consumption_energy_entity`                    | —       | Cumulative house consumption energy meter, excluding battery and EV charging. **Required when ML is enabled** (issue #1497): the step rejects ML without it. Grid import is not a fallback.                                                                                                                                                                                        |
| ML history days          | `hsem_ml_consumption_history_days`                     | 14      | Days of recorder history for ML training (7–90).                                                                                                                                                                                                                                                                                                                                   |
| Net consumption          | `hsem_ml_consumption_net_consumption`                  | `False` | Subtract export from import for net house consumption.                                                                                                                                                                                                                                                                                                                             |
| Sequential prediction    | `hsem_ml_consumption_sequential`                       | `False` | Feed each slot's prediction as lag input to the next (captures intra-day momentum).                                                                                                                                                                                                                                                                                                |
| Temperature sensor       | `hsem_ml_consumption_temperature_entity`               | —       | Outdoor (ambient) temperature in °C for weather-driven predictions.                                                                                                                                                                                                                                                                                                                |
| Weather forecast entity  | `hsem_ml_consumption_weather_forecast_entity`          | —       | Optional `weather` entity supplying forecast temperatures for future inference slots (issue #918). Requires the temperature sensor above; falls back to it per-slot when forecast coverage is missing/stale.                                                                                                                                                                       |
| Wind chill enabled       | `hsem_ml_consumption_wind_chill_enabled`               | `False` | Adds a wind-chill index (wind × heat loss below the reference temperature) to the ML model (issue #943). Wind history/forecast both derive from the weather forecast entity above — no separate wind sensor. Requires the temperature sensor above.                                                                                                                                |
| Wind chill reference °C  | `hsem_ml_consumption_wind_chill_reference_temperature` | 18.0    | Balance-point temperature (°C) above which wind no longer increases heat loss. Only used when wind chill is enabled. See "Choosing the reference temperature" in `docs/consumption-prediction.md` for how to pick and tune this value for your home.                                                                                                                               |
