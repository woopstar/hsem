# Huawei Solar — Available HA Entities

> **Canonical reference for all AI agents and developers.**
> Before using any battery, inverter, or power-meter value in HSEM, look up the correct
> entity ID here. Do **not** guess or invent entity IDs — use only what appears in this file.
>
> This file reflects the actual entities exposed by the `wlcrs/huawei_solar` integration on
> this installation. Update it whenever the integration or hardware changes.

---

## Batteries

### number entities

| Friendly name             | Entity ID                                    | Unit | Used by HSEM                                                                                                                                                                                                                                                |
| ------------------------- | -------------------------------------------- | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| End-of-charge SOC         | `number.batteries_end_of_charge_soc`         | %    | ✅ `hsem_huawei_solar_batteries_charging_cutoff_capacity`                                                                                                                                                                                                   |
| End-of-discharge SOC      | `number.batteries_end_of_discharge_soc`      | %    | ✅ `hsem_huawei_solar_batteries_end_of_discharge_soc`                                                                                                                                                                                                       |
| Grid charge cutoff SOC    | `number.batteries_grid_charge_cutoff_soc`    | %    | ✅ `hsem_huawei_solar_batteries_grid_charge_cutoff_soc`                                                                                                                                                                                                     |
| Grid charge maximum power | `number.batteries_grid_charge_maximum_power` | W    | ✅ `hsem_huawei_solar_batteries_grid_charge_maximum_power` (issue #831)                                                                                                                                                                                     |
| Maximum charging power    | `number.batteries_maximum_charging_power`    | W    | ✅ `hsem_huawei_solar_batteries_maximum_charging_power` — written by HSEM while `hsem_batteries_topup_min_power_pct` > 0 (issue #1364): scaled to the live grid-charge slot's planned energy, restored to the entity's `max` attribute on every other label |
| Maximum discharging power | `number.batteries_maximum_discharging_power` | W    | ✅ `hsem_huawei_solar_batteries_maximum_discharging_power`                                                                                                                                                                                                  |
| Peak Shaving SOC          | `number.batteries_peak_shaving_soc`          | %    | —                                                                                                                                                                                                                                                           |

### sensor entities

| Friendly name                        | Entity ID                                               | Unit | Used by HSEM                                                                                                                                                                                                                                                                      |
| ------------------------------------ | ------------------------------------------------------- | ---- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| State of capacity (SoC)              | `sensor.batteries_state_of_capacity`                    | %    | ✅ `hsem_huawei_solar_batteries_state_of_capacity`                                                                                                                                                                                                                                |
| Rated capacity                       | `sensor.batteries_rated_capacity`                       | Wh   | ✅ `hsem_huawei_solar_batteries_rated_capacity`                                                                                                                                                                                                                                   |
| Charge/discharge power               | `sensor.batteries_charge_discharge_power`               | W    | ✅ `hsem_huawei_solar_batteries_charge_discharge_power` (issue #831) — signed instantaneous battery power; positive = charging, negative = discharging. Required with phase-aware charging; otherwise optional and used for the savings tracker's discharge savings (issue #1266) |
| TOU charging and discharging periods | `sensor.batteries_tou_charging_and_discharging_periods` | —    | ✅ `hsem_huawei_solar_batteries_tou_charging_and_discharging_periods`                                                                                                                                                                                                             |

Each battery unit is its own device in Huawei Solar, `Battery 1` and
`Battery 2`, with its own sensors:

| Friendly name   | Entity ID                      | Unit | Used by HSEM                                                                                                                                       |
| --------------- | ------------------------------ | ---- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| BMS temperature | `sensor.battery_1_temperature` | °C   | ✅ `hsem_huawei_solar_batteries_temperature` (issue #1513), optional: the battery temperature the grid charge power is learned and planned against |

The upstream register is `STORAGE_UNIT_1_BATTERY_TEMPERATURE` (translation key
`bms_temperature`). With two units, pick the one that is coldest in winter.

Huawei Solar creates the BMS temperature **disabled** for LUNA2000 batteries
(it is enabled by default only for LG RESU). HSEM finds it in the entity
registry by platform `huawei_solar` and translation key `bms_temperature` and
suggests it in the Huawei Solar step even while it is disabled. See
[Entities Huawei Solar creates disabled](#entities-huawei-solar-creates-disabled).

There is no AC-side battery power or energy entity. The LUNA2000 is
DC-coupled to the inverter, and `sensor.inverter_active_power` is PV and
battery together. `hsem_battery_ac_power_entity` (monthly AC-side round-trip
loss, issue #1450) therefore stays empty on this installation; it is meant for
a sensor that measures the battery alone on the AC side.

### select entities

| Friendly name               | Entity ID                                      | Used by HSEM                                                 |
| --------------------------- | ---------------------------------------------- | ------------------------------------------------------------ |
| Working mode                | `select.batteries_working_mode`                | ✅ `hsem_huawei_solar_batteries_working_mode`                |
| Excess PV energy use in TOU | `select.batteries_excess_pv_energy_use_in_tou` | ✅ `hsem_huawei_solar_batteries_excess_pv_energy_use_in_tou` |

---

## EMMA-managed batteries

When an EMMA is present, `wlcrs/huawei_solar` hands battery control to the EMMA
device: `huawei_solar.set_tou_periods` only accepts the EMMA `device_id`, and the
battery device's working-mode / TOU entities are replaced by the EMMA ones below.
The EMMA entities are not present on this installation, so they are listed by
upstream translation key (entity IDs depend on the EMMA device name — pick them
in the config flow rather than typing them).

| Upstream translation key                     | Friendly name               | Options / format                                                                 | Used by HSEM                                                                  |
| -------------------------------------------- | --------------------------- | -------------------------------------------------------------------------------- | ----------------------------------------------------------------------------- |
| `emma_ess_control_mode` (select)             | ESS Control Mode            | `time_of_use`, `maximum_self_consumption`, `fully_fed_to_grid`, …                | ✅ `hsem_huawei_solar_batteries_working_mode`                                 |
| `emma_tou_preferred_use_of_surplus_pv_power` | Excess PV energy use in TOU | `charge`, `fed_to_grid`                                                          | ✅ `hsem_huawei_solar_batteries_excess_pv_energy_use_in_tou`                  |
| `emma_tou_periods` (sensor)                  | TOU periods                 | `Period N` attributes, same format as the LUNA2000 TOU sensor (disabled default) | ✅ `hsem_huawei_solar_batteries_tou_charging_and_discharging_periods`         |
| EMMA device                                  | —                           | —                                                                                | ✅ `hsem_huawei_solar_device_id_tou_controller` (TOU and export-limit writes) |

An EMMA also has a `load_power` sensor (_Load power_, W), and an SDongle has
one in kW (`sdongle_load_power`). Either is the best choice for
`hsem_house_consumption_power`. Without one, HSEM derives the house load from
the inverters' and power meter's active power (`sensor.hsem_house_load_power`,
issue #1310; see [home.md](home.md#where-does-the-house-consumption-power-come-from)).

With an EMMA, `huawei_solar` also registers `set_maximum_feed_grid_power` /
`set_maximum_feed_grid_power_percent` against the EMMA only, so HSEM writes the
grid export limit to the EMMA controller instead of the inverters. It does
**not** create the inverter's `Active power control` sensor when the EMMA is
the primary device, so leave `hsem_huawei_solar_inverter_active_power_control`
empty: the limit is then written once per change and reported as `unverified`
(issue #1120). Do not pick `Inverter active power` — that is a live power
reading, not the configured limit.

**EMMA needs Huawei Solar 2.1.6 or newer.** Before 2.1.6,
`set_maximum_feed_grid_power` validated every request against the inverter-only
`P_MAX` register, so on an EMMA every watt limit (the negative-price export
block and a configured `hsem_max_grid_export_power_kw` cap) failed with
`Failed to read registers P_max`. Fixed upstream in wlcrs/huawei_solar#1439.
HSEM keeps failing closed on that error, so battery writes are skipped in those
cycles, and it logs a one-time warning telling you to update (issue #1131).

HSEM's `WorkingModes` values are the LUNA2000 option strings. The applier maps each
intent to whichever option the configured select advertises
(`utils/workingmodes.py::resolve_working_mode_option`) and maps live states back
with `canonical_working_mode()` before comparing them, so EMMA's `time_of_use` is
treated as `WorkingModes.TimeOfUse`.

---

## Inverter

### sensor entities

| Friendly name         | Entity ID                               | Unit | Used by HSEM                                                                   |
| --------------------- | --------------------------------------- | ---- | ------------------------------------------------------------------------------ |
| Active power          | `sensor.inverter_active_power`          | W    | ✅ `hsem_huawei_solar_inverter_active_power` (derived house load, issue #1310) |
| Active power control  | `sensor.inverter_active_power_control`  | —    | ✅ `hsem_huawei_solar_inverter_active_power_control`                           |
| Locking status        | `sensor.inverter_locking_status`        | —    | —                                                                              |
| Max active power      | `sensor.inverter_max_active_power`      | W    | —                                                                              |
| Monthly yield         | `sensor.inverter_monthly_yield`         | kWh  | —                                                                              |
| Off-grid status       | `sensor.inverter_off_grid_status`       | —    | —                                                                              |
| Off-grid switch       | `sensor.inverter_off_grid_switch`       | —    | —                                                                              |
| Phase A current       | `sensor.inverter_phase_a_current`       | A    | —                                                                              |
| Phase A voltage       | `sensor.inverter_phase_a_voltage`       | V    | —                                                                              |
| Phase B current       | `sensor.inverter_phase_b_current`       | A    | —                                                                              |
| Phase B voltage       | `sensor.inverter_phase_b_voltage`       | V    | —                                                                              |
| Phase C current       | `sensor.inverter_phase_c_current`       | A    | —                                                                              |
| Phase C voltage       | `sensor.inverter_phase_c_voltage`       | V    | —                                                                              |
| Power factor          | `sensor.inverter_power_factor`          | —    | —                                                                              |
| PV 1 current          | `sensor.inverter_pv_1_current`          | A    | —                                                                              |
| PV 1 voltage          | `sensor.inverter_pv_1_voltage`          | V    | —                                                                              |
| PV 2 current          | `sensor.inverter_pv_2_current`          | A    | —                                                                              |
| PV 2 voltage          | `sensor.inverter_pv_2_voltage`          | V    | —                                                                              |
| PV connection status  | `sensor.inverter_pv_connection_status`  | —    | —                                                                              |
| Rated power           | `sensor.inverter_rated_power`           | W    | —                                                                              |
| Reactive power        | `sensor.inverter_reactive_power`        | var  | —                                                                              |
| Shutdown time         | `sensor.inverter_shutdown_time`         | —    | —                                                                              |
| Startup time          | `sensor.inverter_startup_time`          | —    | —                                                                              |
| State                 | `sensor.inverter_inverter_state`        | —    | —                                                                              |
| Total DC input energy | `sensor.inverter_total_dc_input_energy` | kWh  | —                                                                              |
| Total yield           | `sensor.inverter_total_yield`           | kWh  | —                                                                              |
| Yearly yield          | `sensor.inverter_yearly_yield`          | kWh  | —                                                                              |

### number entities

| Friendly name                  | Entity ID                                      | Unit | Used by HSEM |
| ------------------------------ | ---------------------------------------------- | ---- | ------------ |
| MPPT-Scan Interval             | `number.inverter_mppt_scan_interval`           | min  | —            |
| Power derating                 | `number.inverter_power_derating`               | W    | —            |
| Power derating (by percentage) | `number.inverter_power_derating_by_percentage` | %    | —            |

### switch entities

| Friendly name | Entity ID                       | Used by HSEM |
| ------------- | ------------------------------- | ------------ |
| MPPT-Scan     | `switch.inverter_mppt_scanning` | —            |

---

## Power Meter

### sensor entities

| Friendly name        | Entity ID                                 | Unit  | Used by HSEM                                                                                               |
| -------------------- | ----------------------------------------- | ----- | ---------------------------------------------------------------------------------------------------------- |
| A-B line voltage     | `sensor.power_meter_a_b_line_voltage`     | V     | —                                                                                                          |
| Active power         | `sensor.power_meter_active_power`         | W     | ✅ `hsem_huawei_solar_power_meter_active_power` (derived house load, positive when exporting, issue #1310) |
| B-C line voltage     | `sensor.power_meter_b_c_line_voltage`     | V     | —                                                                                                          |
| C-A line voltage     | `sensor.power_meter_c_a_line_voltage`     | V     | —                                                                                                          |
| Consumption          | `sensor.power_meter_consumption`          | kWh   | —                                                                                                          |
| Exported             | `sensor.power_meter_exported`             | kWh   | —                                                                                                          |
| Frequency            | `sensor.power_meter_frequency`            | Hz    | —                                                                                                          |
| Meter status         | `sensor.power_meter_meter_status`         | —     | —                                                                                                          |
| Phase A active power | `sensor.power_meter_phase_a_active_power` | W     | ✅ `hsem_huawei_solar_power_meter_phase_a_active_power` (issues #831, #1083)                               |
| Phase A current      | `sensor.power_meter_current`              | A     | ✅ may be mapped to `hsem_huawei_solar_power_meter_phase_a_active_power` (issue #1119)                     |
| Phase A voltage      | `sensor.power_meter_phase_a_voltage`      | V     | ✅ `hsem_huawei_solar_power_meter_phase_a_voltage` (issue #1119)                                           |
| Phase B active power | `sensor.power_meter_phase_b_active_power` | W     | ✅ `hsem_huawei_solar_power_meter_phase_b_active_power` (issues #831, #1083)                               |
| Phase B current      | `sensor.power_meter_current_2`            | A     | ✅ may be mapped to `hsem_huawei_solar_power_meter_phase_b_active_power` (issue #1119)                     |
| Phase B voltage      | `sensor.power_meter_phase_b_voltage`      | V     | ✅ `hsem_huawei_solar_power_meter_phase_b_voltage` (issue #1119)                                           |
| Phase C active power | `sensor.power_meter_phase_c_active_power` | W     | ✅ `hsem_huawei_solar_power_meter_phase_c_active_power` (issues #831, #1083)                               |
| Phase C current      | `sensor.power_meter_current_3`            | A     | ✅ may be mapped to `hsem_huawei_solar_power_meter_phase_c_active_power` (issue #1119)                     |
| Phase C voltage      | `sensor.power_meter_phase_c_voltage`      | V     | ✅ `hsem_huawei_solar_power_meter_phase_c_voltage` (issue #1119)                                           |
| Power factor         | `sensor.power_meter_power_factor`         | —     | —                                                                                                          |
| Reactive energy      | `sensor.power_meter_reactive_energy`      | kvarh | —                                                                                                          |
| Reactive power       | `sensor.power_meter_reactive_power`       | var   | —                                                                                                          |

---

## Entities Huawei Solar creates disabled

Huawei Solar disables these entities HSEM can use by default
(`entity_registry_enabled_default=False` in its `sensor.py`):

| Entity                                              | HSEM setting                                        | Needed for                         |
| --------------------------------------------------- | --------------------------------------------------- | ---------------------------------- |
| `sensor.batteries_rated_capacity`                   | `hsem_huawei_solar_batteries_rated_capacity`        | Required: battery size             |
| `sensor.inverter_active_power_control`              | `hsem_huawei_solar_inverter_active_power_control`   | Verifying grid export limit writes |
| `sensor.power_meter_phase_a_voltage` (and `b`, `c`) | `hsem_huawei_solar_power_meter_phase_a_voltage` (…) | Phase-aware charging               |
| `sensor.battery_1_temperature` (BMS temperature)    | `hsem_huawei_solar_batteries_temperature`           | Grid charge power per temperature  |

A disabled entity has no state, so HSEM treats it as missing (issue #1513):

- The config flow accepts a disabled entity: it exists, it only has no state
  yet. Only an entity that is neither in the state machine nor in the entity
  registry is `entity_not_found`.
- While any input entity HSEM reads is disabled, Settings → Repairs shows one
  fixable issue, _HSEM input entities are disabled_, listing them. Submitting
  it enables them. Home Assistant then reloads the integrations they belong
  to (about 30 s), and Huawei Solar polls their registers from then on. The
  issue updates when the list changes and clears itself when it is empty.
- HSEM never enables another integration's entity without that
  confirmation, because enabling one reloads that integration and adds Modbus
  load.

The check covers every entity HSEM reads, not only Huawei Solar's, so a
disabled price or EV sensor appears in the same issue.
