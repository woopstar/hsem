# HSEM Troubleshooting Guide

This guide helps you diagnose and fix common HSEM problems. Work through the
symptoms below in order — the first sections cover foundational issues
(missing data, wrong data) that must be fixed before later sections
(battery behaviour) can be addressed.

---

## Quick diagnostic checklist

Before diving into individual symptoms, check these four sensors in the
Home Assistant **Developer Tools → States** tab. They answer 90 % of questions.

| Sensor                               | Look for                                                                                                     |
| ------------------------------------ | ------------------------------------------------------------------------------------------------------------ |
| `sensor.hsem_degraded_mode_sensor`   | Must be `ok`. `error` means no hardware writes. `degraded` means some data is missing but writes still work. |
| `sensor.hsem_hardware_writes_sensor` | Must be `allowed`. `blocked` means the system cannot send commands to the inverter.                          |
| `sensor.hsem_read_only_sensor`       | Must be `off`. `on` means you intentionally disabled writes.                                                 |
| `sensor.hsem_applier_status_sensor`  | Must be `ok` or `skipped`. `failed` means the last hardware write did not take effect.                       |

If any of these show a non-ideal value, start with the matching section below.

---

## 1. Missing data

### Symptoms

- `sensor.hsem_degraded_mode_sensor` shows `degraded` or `error`
- `sensor.hsem_missing_entities_sensor` shows a number > 0
- `sensor.hsem_workingmode_sensor` shows `missing_input_entities`
- `sensor.hsem_plan_explanation_sensor` → `data_quality_complete` is `false`
- The `HSEM` device in HA shows unavailable entities

### Checks & likely causes

**1a. Huawei Solar entities missing after HA restart**

The Huawei Solar integration needs one poll cycle before its entities become
available. HSEM can read them only after that.

- **Check:** Look at `sensor.hsem_degraded_mode_sensor` → `missing_entities` attribute.
  Are battery/power entities listed?
- **Fix:** Wait 2–3 minutes after HA restart for the inverter to respond. HSEM
  automatically shortens its update interval to 1 minute while entities are
  missing and returns to the configured interval when data is available.

**1b. Wrong device IDs in the HSEM config flow**

The Huawei Solar step in the config flow requires device IDs for the inverter
and batteries. If these IDs don't match your physical devices, no battery or
inverter entities will be found.

- **Check:** HSEM → **Configure** → **Huawei Solar** step. Verify the
  _Inverter Device ID_ and _Batteries Device ID_ match the Device Info shown in
  the Huawei Solar integration's device list.
- **Fix:** Correct the device IDs in the config flow and save.

**1c. Price feed not installed or broken**

HSEM reads electricity prices from the price sensors chosen in the
**Electricity Prices** step (Strømligning by default). If the integration is
missing, not configured, or its entities are unavailable, HSEM plans from the
prices it has kept (see below) and prices the rest at `0.0`.

- **Check:** Look at the `data_quality` attribute on `sensor.hsem_plan_explanation_sensor`.
  Are `today_price_missing_hours` or `tomorrow_price_missing_hours` high?
- **Fix:** Verify the price integration is installed, configured for your
  price area, and its entities show valid data in HA Developer Tools → States.

When a price sensor publishes no slot of the horizon, HSEM keeps planning for
up to 48 hours: the failed side keeps the prices its sensor last published,
the rest uses the price history (median real price per weekday and time of
day over 8 weeks). The state is `degraded`, the planner runs and writes stay
allowed. After 48 hours the planner stops with `missing_input_entities`.

- **Check:** `sensor.hsem_degraded_mode_sensor` → `degraded_reasons` attribute
  starts with `Price data unavailable`, or `missing_entities` lists
  `electricity price data (unavailable for more than 48 h)`.
- **Fix:** Restore the price integration. With a new installation the price
  history is empty, so the remaining slots are priced `0.0` until it holds 3
  days.
- **Changed price sensor:** the price history is dropped when the import or
  export price entity or its unit changes, and starts again. After a change
  inside the same sensor (VAT, tariff), delete
  `.storage/hsem_price_history.json` and restart Home Assistant.

**1d. Critical sensors missing → Error mode**

If any of these five entities are missing, HSEM enters `error` mode and
**blocks all hardware writes**:

| Sensor label keyword                  | Entity description      |
| ------------------------------------- | ----------------------- |
| `batteries_state_of_capacity`         | Battery state of charge |
| `batteries_maximum_charging_power`    | Max charging power      |
| `batteries_maximum_discharging_power` | Max discharging power   |
| `batteries_rated_capacity`            | Battery rated capacity  |
| `house_consumption_power`             | House consumption power |

- **Check:** `sensor.hsem_degraded_mode_sensor` → `missing_entities` attribute.
- **Fix:** Correct device IDs or reinstall the Huawei Solar integration.

**1e. Consumption energy sensors not ready after restart**

The `sensor.hsem_house_consumption_energy_*` sensors use HA's statistics table.
After a restart they may exist while their restored state is still `unknown` or
`unavailable`. HSEM keeps that state missing; it does not turn it into a
zero-load forecast.

- **Check:** Inspect `sensor.hsem_workingmode_sensor` → `data_quality`.
  `load_forecast_ready` is false until the future profile is safe, and
  `load_forecast_reason` identifies the cause. A zero profile with live house
  demand above 50 W reports `zero_forecast_with_live_demand`.
- **Behaviour:** Automatic mode publishes a strict `batteries_wait_mode` hold
  and does not run or reuse an optimized plan. Manual force mode remains higher
  authority.
- **Fix:** Wait for the next statistics cycle (usually 5 minutes), or repair an
  average sensor that remains unavailable. HSEM retries every minute and runs a
  fresh plan when the profile recovers.
- **Misconfigured utility meter (e.g. net-consumption accounting) producing a
  negative reading:** the rolling-average sensors
  (`sensor.hsem_*_avg_energy_{1,3,7,14}d_*`) reject non-finite/negative
  readings before storing them — a bad reading is logged and skipped rather
  than persisted, so the sensor reports `unavailable` for that block instead
  of a negative value. Once the source configuration is corrected, the next
  completed hour block stores a valid sample and `load_forecast_ready`
  recovers on the next cycle — it does not wait for a multi-day window to
  age out the bad entry.
- **Home Assistant was down across one or more hour blocks:** on restart each
  missed `…_utility_meter` runs its overdue daily reset and shows `0 kWh`.
  The rolling-average sensors only store a block they observed end to end.
  The meter's `last_reset` must match the block start, and HA must have been
  down for no more than 5 minutes inside that block (issue #1101). A block
  missed by downtime, or cut short by it, is skipped. The window keeps its
  previous valid days instead of recording a fake `0`. Downtime is measured
  from a heartbeat each average sensor persists, so a quick restart or HSEM
  reload inside or right after a block keeps the block (issue #1110). The
  first restart after upgrading has no heartbeat yet and applies the older
  strict rule once.
- **Some hours stay `unavailable` after a reset or a crash:** check
  `data_quality.load_forecast_missing_hours`. Up to 4 missing hours are
  planned with a conservative estimate (listed in
  `load_forecast_estimated_hours`, logged once as `[load] No stored
consumption sample for hour block(s) …`). More missing hours hold the
  battery until enough blocks complete once. Each listed block recovers
  after its hour next passes with HA running. The `Energy (Integral)` sensors are
  lifetime running totals (e.g. `1.164 kWh`) and are not the hourly value.
  Only the utility meter's per-block difference is used.

**1f. ML consumption forecast still using the legacy averages**

With `hsem_ml_consumption_enabled` on, the ML model needs
`hsem_ml_consumption_history_days` of recorder history before it trains. Until
then the legacy weighted averages are used by design, and the recorder is only
re-read when the span can be long enough (issue #1355).

- **Check:** `sensor.hsem_plan_explanation_sensor` → `ml_status`.
  `no_consumption_sensor` means ML is on without a house consumption energy
  sensor. ML does not use the grid import meter (issue #1497). Select the
  sensor in **Configure** → **Energy & ML**. Home Assistant shows a repair
  issue for this too.
- **Check:** the same attribute for the history. While it is
  `insufficient_history`, `ml_available_history_days` shows the span measured
  so far and `ml_history_ready_at` when the minimum is expected to be reached
  (issue #1365). `recorder_empty` means the energy entity has no usable
  recorder states at all; `failed` carries the reason in the debug log.
- **Log:** `[ml] ML consumption skipped: insufficient_history, 38.6/40 days,
next check …` once per cycle. A `[ml] ML consumption failed (…)` line is a
  real failure, not a wait.
- **Fix:** wait for `ml_history_ready_at`, lower the configured days, or make
  sure the recorder keeps the energy entity (`purge_keep_days` ≥ the configured
  days, see section 8). An energy entity with long-term statistics does not
  need this: the purged days are read from its hourly statistics
  (`ml_statistics_history_days`, issue #1433).

---

## 2. Wrong prices

### Symptoms

- The planner makes decisions that don't match your intuition about electricity
  prices
- `sensor.hsem_plan_explanation_sensor` → `selected_strategy` doesn't match price
  patterns you see in EDS
- Charge/discharge happens at unexpected times

### Checks & likely causes

**2a. Price cadence not detectable**

HSEM auto-detects the cadence of each price attribute from its timestamps.
If an attribute has fewer than two parseable timestamps, or the timestamps are
malformed, HSEM falls back to the configured EDS interval and may only match
part of the data.

- **Check:** HSEM → **Configure** → **Electricity Prices** step. Verify the
  sensor attributes contain valid timestamps and that the active attribute key
  matches the data actually published by your price source.
- **Fix:** Correct the timestamp format or attribute key so HSEM can detect
  the real cadence. If the source truly changes cadence (for example, `forecast`
  vs `prices_today`), HSEM now handles that automatically.

**2b. Grid fee or tax configuration**

HSEM adds grid fees and taxes to spot prices. Wrong values here distort the
cost function.

- **Check:** HSEM → **Configure** → **Electricity Prices** step. Review
  _Grid Fee_ (net-tariff), _Grid Tariff_ (transmissions-net), _El-afgift_,
  and _Reduktion_. Verify against your electricity bill.
- **Fix:** Correct any mismatched values.

**2c. Export minimum price blocks battery-to-grid export only**

The `export_min_price` setting (and the dedicated `battery_export_min_price`)
only gate **intentional battery-to-grid export** — the battery keeps serving
house load normally below the threshold, and the optimizer still decides
whether exporting is worthwhile above it. It does **not** block PV surplus
export: PV keeps exporting at any non-negative price (issue #767). Only a
**negative** export price makes HSEM physically block the whole grid
connection point, because exporting would then cost money. If PV export
looks blocked at a positive-but-low price, look elsewhere (grid export power
cap, inverter fault, `no_export` setting) — it is not this setting.

- **Check:** HSEM → **Configure** → **Electricity Prices** step.
  _Export Minimum Price_. Compare against current export spot prices.
- **Fix:** Lower or set to 0 if you want the battery to export at all
  positive prices too.

**2d. Negative prices trigger force-export**

If the live import price is negative, the runtime recommendation resolver
forces `force_export` mode regardless of planner output. This is correct
behaviour — the battery should discharge to avoid paying to import.

- **Check:** `sensor.hsem_workingmode_sensor` shows `force_export` during a
  slot with negative prices. This is normal — verify the spot price in EDS.
- **Fix:** If you don't want force-export, disable it in your battery
  schedule configuration (set _Allow Forced Export_ to off).

**2e. Export price is positive but exporting still loses money**

Your price sensor reports the raw market spot price, but your retailer's
margin and balancing fees can mean the real net revenue is negative even
when the market price is a small positive number (issue #925).

- **Check:** HSEM → **Configure** → **Electricity Prices** step. Compare
  your electricity bill's actual per-kWh export payout against the market
  price shown by your price sensor for the same period. The difference is
  your retailer fee.
- **Fix:** Set _Export Fee Per kWh_ to that difference. HSEM subtracts it
  from the raw export price before deciding whether exporting is
  worthwhile — once the net price goes negative, HSEM physically curtails
  PV export instead of exporting at a loss, exactly like a genuinely
  negative market price. Leave at `0` if your price sensor already reports
  net revenue.

---

## 3. Wrong PV forecast

### Symptoms

- The planner charges or discharges at unexpected times despite plenty of solar
- `sensor.hsem_plan_explanation_sensor` → `data_quality` shows `tomorrow_pv_missing_hours` > 0
- `sensor.forecast_accuracy` shows `mae_pv_kwh` consistently high
- Battery does not charge from solar when PV is available

### Checks & likely causes

**3a. Solcast integration not installed or wrong entity**

HSEM reads PV forecasts from the `solcast_solar` integration. If it's missing
or the entity ID is wrong, all PV estimates default to `0.0`.

- **Check:** HSEM → **Configure** → **Solcast** step. Verify the
  _Solcast Entity ID_ points to an existing, working entity.
- **Fix:** Install the `solcast_solar` integration and configure HSEM to
  use the correct entity. The entity should show forecast values > 0 during
  daylight hours.

**3b. Solcast forecast attribute key**

HSEM reads a specific attribute from the Solcast entity (configurable as
_Forecast Likelihood_). If the attribute key doesn't match what Solcast
exposes, PV forecast will be all zeros.

- **Check:** In HA Developer Tools → States, find your Solcast entity and
  inspect its attributes. Check which attribute key holds the forecast data
  (typically `pv_estimate`, `pv_estimate10`, or `pv_estimate90`).
- **Fix:** Set the _Forecast Likelihood_ field in the HSEM Solcast config
  step to match the attribute name that exists.

**3c. Seasonal mode classification wrong**

HSEM classifies each month as winter or summer based on the _Winter Months_
setting. In winter mode the planner uses `batteries_wait_mode` — it does not
actively charge from solar. In summer mode it uses solar charging strategies.
You can change **Wait mode behaviour** to _Self-consumption with reserve_ if
you want the battery to cover normal household load during wait periods while
still protecting the planner's required reserve.

- **Check:** `sensor.hsem_plan_explanation_sensor` → `forecast_mode`. Does it
  match your expectation for the current month?
- **Fix:** HSEM → **Configure** → **Months** step. Adjust the _Winter
  Months_ list so months are correctly classified for your climate.

**3d. Persistent forecast bias (Solcast consistently over/under)**

Use the `sensor.forecast_accuracy` sensor to track forecast quality over time.

- **Check:** `mae_pv_kwh` (mean absolute error in kWh) and `bias_pv_kwh`
  (systematic over/under prediction).
- **Fix:** If bias is consistently high in one direction, consider switching
  the _Forecast Likelihood_ to a different percentile (e.g. from
  `pv_estimate` to `pv_estimate90` for a conservative estimate, or to
  `pv_estimate10` for an optimistic one).

**3e. Current-slot live house or solar reading ignored (or a stale reading trusted)**

The coordinator marks a live house-power or solar-power reading
authoritative only when it can prove the reading is genuine: the entity is
configured, its value is present, finite, and non-negative, and it is not on
the live state's missing-entities list (`coordinator_builder._resolve_live_house_measurement`
/ `_resolve_live_solar_measurement`, issue #792). A real, measured **0 W**
reading (house load, or solar production under heavy cloud cover) is a
valid value and overwrites the current slot's forecast; an unavailable
reading (missing entity, negative/non-finite value) leaves the forecast
untouched instead of being masked by whatever number happens to sit in the
raw watt field.

- **Check:** `sensor.hsem_plan_explanation_sensor` for the current slot's
  `avg_house_consumption_kwh` / `solcast_pv_estimate_kwh` against your house
  power / solar power sensor's live value.
- **Behaviour:** If the house or solar power sensor is temporarily
  unavailable, the slot keeps using the forecast until the sensor
  recovers — this is expected, not a bug.
- **Fix:** If the plan still doesn't reflect a genuine live reading, verify
  the configured _House Consumption Power_ / _Solar Production Power_ entity
  is not appearing in HSEM's missing-entities diagnostics and reports a
  non-negative, numeric value in Watts.

---

## 4. Inverter write failures

### Symptoms

- `sensor.hsem_applier_status_sensor` shows `failed`
- `sensor.hsem_degraded_mode_sensor` shows `error` (writes blocked)
- `sensor.hsem_hardware_writes_sensor` shows `blocked`
- Battery does not change behaviour despite planner recommendations
- `sensor.hsem_plan_explanation_sensor` → `last_apply_status` is `failed`

### Checks & likely causes

**4a. Degraded mode = Error**

When critical entities are missing, all hardware writes are blocked. See
[Section 1d](#1d-critical-sensors-missing--error-mode).

- **Fix:** Resolve the missing critical entities first.

**4b. Read-only mode active**

`switch.hsem_read_only` being `on` blocks all writes intentionally. This is
a safety feature for when you want to monitor the planner without letting it
control hardware.

- **Check:** `sensor.hsem_read_only_sensor` state. Is it `on`?
- **Fix:** Set `switch.hsem_read_only` to `off`.

**4c. Write accepted but unverified (transient)**

`unverified` status means the write was sent but the read-back timed out or
returned `None`. The inverter may still have accepted the value.

- **Check:** `sensor.hsem_applier_status_sensor` → `last_apply_details` attribute.
  Look for entries with status `unverified`.
- **Fix:** Usually self-corrects on the next cycle (HSEM retries up to 3
  times per write). If persistent, the inverter entity may be slow to
  update — check Huawei Solar integration health.
- **Expected on EMMA systems:** Huawei Solar has no active power control
  sensor for an EMMA, so the grid export limit (`inverter:<device>` entry) is
  always `unverified`. Battery writes still run (issue #1120).

**4d. Persistent write failures**

`failed` status means all 3 retry attempts were exhausted — the inverter did
not accept the value.

- **Check:** `sensor.hsem_applier_status_sensor` → `failed_entities` attribute for
  the specific entity IDs that failed.
- **Check:** Home Assistant logs for errors from the `huawei_solar`
  integration.
- **Fix:**
  1. Verify the inverter is online and reachable.
  2. Check that the working mode or settings being written are valid for
     your inverter model.
  3. Restart the Huawei Solar integration.
  4. If the failure is on `set_tou_periods`, check that the planner's
     current recommendation maps to a valid TOU mode for your inverter
     model.
  5. On an EMMA system, if the export limit (`inverter:<device>`) fails with
     `Failed to read registers P_max`, update the Huawei Solar integration to
     2.1.6 or newer. Older versions reject every watt limit on an EMMA
     (issue #1131).

**4e. Force working mode override active**

When `select.hsem_force_working_mode` is set to anything other than `auto`,
the planner is bypassed and HSEM writes the forced mode directly. If that
mode is invalid for your inverter, writes may fail.

- **Check:** `select.hsem_force_working_mode` state.
- **Fix:** Set to `auto` to restore normal planner control, or set a valid
  mode for your inverter.

Up to and including 7.3.0-beta3 a forced mode changed the working-mode sensor's
state but wrote nothing to the inverter: `sensor.hsem_applier_status_sensor`
stayed on `skipped` with `total_writes: 0` (issue #1551). Update HSEM if a
forced mode has no effect. Read-only mode and degraded mode `error` still block
the writes of a forced mode.

---

## 5. Plan not changing

### Symptoms

- `sensor.hsem_plan_explanation_sensor` → `selected_strategy` stays the same for
  many hours
- The working mode sensor never changes recommendation
- You expect the battery to switch between charge/discharge but it doesn't

### Checks & likely causes

**5a. Hysteresis holding previous plan**

The planner has hysteresis: it keeps the previous plan if the new plan's
improvement is less than 5 %. This prevents oscillation between similar
strategies.

- **Check:** `sensor.hsem_plan_explanation_sensor` → `hysteresis_active` (is it
  `true`?) and `hysteresis_reason`.
- **Fix:** This is normal behaviour. If you want more responsive switching,
  reduce the hysteresis threshold in HSEM → **Configure** → **Batteries
  Hysteresis** step.

**5b. Window hysteresis preventing slot-level changes**

`planner_window_hysteresis_minutes` prevents rapid recommendation toggling
(e.g. `ev_smart_charging` ↔ `batteries_charge_solar`) by enforcing a
minimum hold time. When enabled, a slot's recommendation is locked once
established.

- **Check:** HSEM → **Configure** → **Battery Economics & Hysteresis** step.
  _Window Hysteresis Hold Time_ value (0 = disabled).
- **Fix:** Set to 0 to disable window hysteresis, or lower it if slots are
  staying locked too long.

**5c. Planner in winter wait mode**

In winter months, the planner uses `batteries_wait_mode` by default — it
doesn't actively charge or discharge. This is intentional, but you can enable
**Self-consumption with reserve** in the **Battery Wait Mode Behaviour** step if
you prefer the battery to cover household load using surplus capacity above the
planner reserve.

- **Check:** `sensor.hsem_plan_explanation_sensor` → `forecast_mode` is `winter`
  and `selected_strategy` is `winter_wait`.
- **Fix:** If this is unexpected, check the _Winter Months_ setting in the
  Months config step. Adjust if your climate has different seasonal patterns.

**5c-1. Plan is Wait everywhere, or flips between Wait and a normal plan**

On slow hardware (for example a Raspberry Pi) the optimiser can reach its time
limit before it finds a good plan. It then publishes the best plan found so
far, which can be Wait in every slot (issue #1309, reported in #978).

- **Check:** `sensor.hsem_plan_explanation_sensor` → `solver_status`.
  `time_limit` means the solve was cut short (`selected_strategy` is then
  `solver_time_limit`, and `solver_time_s` / `solver_gap_pct` show how long it
  ran and how far from proven optimal it was). `failed` means no plan was found
  and a fallback plan is used. After three time-limited cycles in a row
  `hsem.log` has one WARNING naming the setting.
- **Fix:** HSEM → **Configure** → **Battery Economics & Hysteresis** → raise
  _Planner Solver Time Limit_ (`hsem_planner_solver_time_limit_s`, default 2 s,
  up to 10 s) step by step until `solver_status` shows `optimal`. Every update
  cycle gets longer by up to that much per solve, so do not raise it when the
  status is already `optimal`.

**5d. Consumption weights prevent plan selection**

If the consumption prediction weights don't sum to 100 %, the planner logs a
warning and may produce suboptimal plans.

- **Check:** HSEM → **Configure** → **Weighted Values** step. Do the
  weights sum to 100 %?
- **Check:** `hsem.log` for the warning "Consumption weights sum to X, not 100."
- **Fix:** Adjust weights to sum to exactly 100 %.

---

## 6. Battery not charging

### Symptoms

- Battery SoC stays low or doesn't increase
- `sensor.hsem_workingmode_sensor` never shows `batteries_charge` recommendations
- Battery draws no power from grid or solar despite low SoC

### Checks & likely causes

**6a. Planner never assigns a charge recommendation**

HSEM only commands charging when the planner's optimal candidate assigns a
charge recommendation to a slot — driven by price, solar, and consumption
forecasts, not a manual schedule.

- **Check:** `sensor.hsem_plan_explanation_sensor` → `selected_strategy`. Does it
  include "charge"? Look at the `planned_slots` attribute — are any marked
  with a charge recommendation?
- **Fix:** Review your electricity price sensor and battery economics
  settings (purchase price, cycle cost, capacity loss) — an unrealistic
  cycle cost can make every charge opportunity look unprofitable. See
  [Battery Charging Economics](battery-charging-economics.md).

**6b. SoC already at or above the grid charge cutoff**

The inverter stops charging from the grid at the grid charge cutoff SoC. PV
still charges above it, up to the end-of-charge SoC. HSEM plans with both
limits (issue #1496): it schedules grid charge up to the cutoff and no
further, and none while the battery is above it.

- **Check:** HSEM → **Configure** → **Huawei Solar** step. The
  _Grid Charge Cutoff SoC_ entity must point at
  `number.batteries_grid_charge_cutoff_soc`.
- **Check:** Current battery SoC vs the value of that entity.
- **Fix:** Raise the grid charge cutoff SoC in the Huawei Solar integration
  if the battery should charge higher from the grid. HSEM reads the value
  and never writes it.

**6c. Winter season blocks solar charging**

In winter mode, the planner does not actively charge from solar. It waits
for prices to drop below the charge threshold.

- **Check:** `sensor.hsem_plan_explanation_sensor` → `forecast_mode` is `winter`.
- **Fix:** If you want solar charging in what HSEM considers winter, adjust
  the _Winter Months_ in the Months config step.

**6d. Charge efficiency configured incorrectly**

If `charge_efficiency` is set to 100 % but the actual round-trip efficiency
is lower, the planner overestimates how much energy reaches the battery.

- **Check:** HSEM → **Configure** → **Battery Economics** step.
  _Charge Efficiency_ value.
- **Fix:** Set to realistic values (e.g. 95–98 % for lithium-ion).

**6e. Cycle cost too high**

If the `purchase_price` is set very high and `battery_cycle_cost` is auto-derived
from it, the cycle cost can be high enough that the planner decides charging
is not economical.

- **Check:** HSEM → **Configure** → **Battery Economics** step.
  _Purchase Price_ and _Cycle Cost_ values.
- **Fix:** Set `purchase_price` to your actual battery purchase price per kWh
  of usable capacity for accurate cycle cost calculation.

**6f. Consumption exceeds available energy**

If house consumption is higher than available solar + low-price grid energy,
the planner may determine there's no surplus to charge the battery.

- **Check:** `sensor.hsem_net_consumption_sensor` — is it positive (house draws
  from battery/grid) during sunny hours?
- **Fix:** This is normal if consumption is high. The planner correctly
  prioritises serving house load over charging.

**6h. Grid charge runs at reduced power, or the battery flaps charge/discharge before a peak**

Since issue #1364 a `batteries_charge_grid` slot charges at the slot-average
rate of its planned energy, not at the rated power: a planned 0.3 kWh in a
15-minute slot is written as 1200 W to `number.batteries_maximum_charging_power`,
and every other label restores the entity's maximum. A live-slot discharge
smaller than a quarter of one slot's maximum is not executed at all (the slot
is published as `batteries_wait_mode`), because MaximizeSelfConsumption would
run the whole house load from the battery for the whole slot.

- **Check:** `sensor.hsem_applier_status_sensor` → `last_apply_details` lists
  the charging-power write; the debug log line starts with
  `Top-up charge power:`. `sensor.hsem_workingmode_sensor` →
  `current_slot_held` is `true` while window hysteresis keeps the previous
  label against the latest solve; the energy fields then belong to the latest
  solve and the charge runs at the floor.
- **Fix:** raise `hsem_batteries_topup_min_power_pct` if the floor is too low
  for your site, or set it to 0 to leave the charging power entirely to the
  inverter's own setting.

**6g. Non-critical configuration issues**

- `batteries_charging_cutoff_capacity` in the Huawei Solar step: sets the
  SoC at which the battery physically stops charging. Must coordinate with
  the planner's charge targets.
- `end_of_discharge_soc`: HSEM uses this for safety floors but incorrect
  values can confuse the planner.

---

## 7. Battery not discharging

### Symptoms

- Battery SoC stays high or doesn't decrease during peak price hours
- `sensor.hsem_workingmode_sensor` never shows `batteries_discharge` recommendations
- Battery does not export or serve house load when expected

### Checks & likely causes

**7a. Planner never assigns a discharge recommendation**

Discharge only happens when the planner's optimal candidate determines it's
economically worthwhile — driven by the price spread, the discharge floor,
and battery cycle-cost economics, not a manual schedule.

- **Check:** `sensor.hsem_plan_explanation_sensor` → `selected_strategy`. Does it
  include "discharge"?
- **Fix:** Review your electricity export/import price spread and battery
  economics settings — see
  [Battery Charging Economics](battery-charging-economics.md) for how the
  minimum profitable price difference is calculated.

**7b. SoC at or below end-of-discharge floor**

HSEM respects the battery's minimum SoC. If the battery is already near the
end-of-discharge threshold, no discharge is scheduled.

- **Check:** Current battery SoC vs the configured `end_of_discharge_soc`
  in the Huawei Solar config step.
- **Fix:** Lower the `end_of_discharge_soc` if safe for your battery
  chemistry. Never set below the manufacturer's recommended minimum.

**7c. Export minimum price blocks battery-to-grid export only**

See [Section 2c](#2c-export-minimum-price-blocks-battery-to-grid-export-only).
If `export_min_price` is set above current export prices, HSEM won't force
the battery to discharge to the grid. The battery still discharges to serve
house load, and PV surplus still exports normally — neither is blocked by
this setting.

- **Check:** Current export spot price vs the `export_min_price` setting.
- **Fix:** Lower the threshold if you want the battery to export during
  low-price periods too.

**7d. Discharge efficiency configured incorrectly**

If `discharge_efficiency` is unrealistically high, the planner overestimates
usable energy from the battery.

- **Check:** HSEM → **Configure** → **Battery Economics** step.
  _Discharge Efficiency_ value.
- **Fix:** Set to realistic values (e.g. 95–98 %).

**7e. Capacity loss factor too high**

`capacity_loss_pct` (default 30 %) accounts for battery wear. Higher values
make cycling more expensive in the cost function, which may reduce discharge.

- **Check:** HSEM → **Configure** → **Battery Economics** step.
  _Capacity Loss %_.
- **Fix:** Adjust to match your battery's expected lifetime degradation.

**7f. Excess export feature misconfigured**

The _Excess Export_ feature (in the Batteries Excess Export config step)
discharges battery surplus above a buffer to the grid. If disabled or the
buffer is too high, excess energy stays in the battery.

- **Check:** Is the feature enabled? What is the `discharge_buffer` value?
- **Fix:** Enable the feature and set a reasonable buffer for your needs.

**7g. Forecast reserve holding back more export than expected**

`hsem_batteries_forecast_reserve_pct` (issue #807, default 0 = disabled)
reserves extra SoC points above the hardware floor immediately after each
export slot — unlike the discharge buffer above, a later PV/grid refill
cannot release it early. A high value can noticeably reduce export volume.

- **Check:** Batteries Excess Export config step → _Forecast reserve_.
- **Fix:** Lower the percentage, or set to 0 to disable if you don't need
  protection against a wrong PV forecast.

**7h. Export physically blocked at inverter level**

HSEM writes `set_maximum_feed_grid_power_percent` to 0 % when export is
not allowed for the current slot. If the inverter's own export limit is also
set to 0, the battery cannot export regardless of HSEM's decision.

- **Check:** The inverter's grid export settings in the Huawei Solar
  integration or FusionSolar app. Ensure export is permitted at the
  inverter level.

**7i. Maximum discharging power capped at 0 W**

The battery physically cannot discharge while the Huawei _Maximum
discharging power_ register is 0 W, even if the recommendation looks
correct. HSEM writes that cap deliberately in several situations:

- an EV is charging or about to be commanded and has not been given
  permission via _Force max discharge power_,
- the slot is a solar-charge-only slot (`batteries_charge_solar`), where the
  grid — not the battery — covers any house-load deficit,
- the slot is a genuine `batteries_wait_mode` hold, or wait-mode
  self-consumption has reached its reserve floor,
- the remaining battery energy is at or below the reserve the planner needs
  for its upcoming scheduled plans.

- **Check:** `number.*_maximum_discharging_power` (or the equivalent entity
  configured in the Huawei Solar config step) against
  `sensor.hsem_workingmode_sensor`. Then turn on
  `switch.hsem_verbose_logging` and search `hsem.log` for
  `capped max discharge power to` — the log line names the exact reason.
- **Fix:** Address whichever reason the log reports. If the cap is 0 W
  while the recommendation is `batteries_discharge_mode` and none of the
  above applies, that is the bug fixed in issue #983 — upgrade.

**7j. The plan says "Wait" but the battery discharges**

Expected when **Wait mode behaviour** is `self_consumption_with_reserve`. A
`batteries_wait_mode` slot then runs as self-consumption while the battery
holds more than the planner's reserve, so the house is served from the
battery. The plan books no discharge on a wait slot, so the estimated SoC in
the plan stays flat while the real SoC falls. The next replan starts from the
real SoC.

- **Check:** `sensor.hsem_workingmode_sensor` → `wait_mode_self_consumption`.
  `active: true` means the current wait slot runs as self-consumption;
  `reserve_kwh` is the energy held back and `surplus_kwh` the energy the house
  may still use.
- **Fix:** None needed. To keep the battery idle in wait slots, set **Wait
  mode behaviour** to `strict`.

---

## 8. Home Assistant database growing large

### Symptoms

- `home-assistant_v2.db` grows by gigabytes; backups get slow.
- HSEM entities such as `sensor.hsem_house_consumption_energy_avg_*` or
  `sensor.hsem_forecast_accuracy_sensor` rank high in a per-entity
  `states` / `state_attributes` size query.

### Checks & likely causes

- **HSEM version before the issue #1099 fix.** The 96 rolling-average
  sensors wrote a new state (with a fresh `last_updated` timestamp and the
  full `measurements` dict) every 30 s, and coordinator sensors recorded
  their large structured attributes (rejected plans, EV charging slots,
  cost tables, daily histories, restore blobs) on every cycle. Upgrade;
  afterwards each average sensor writes only a few rows per day and the
  coordinator sensors record only small scalar attributes (see
  [Sensors reference → Recorder footprint](sensors-reference.md#recorder-footprint)).
- **Retention.** Compare the oldest `states` row with your
  `purge_keep_days`. If history is much older, auto-purge is not running —
  check `home-assistant.log` for recorder errors and run `recorder.purge`.

### Which HSEM entities can be excluded from the recorder

HSEM never reads the recorder **history** of its own sensors. Restart
restore uses `RestoreEntity` storage (`.storage/core.restore_state`), which
is independent of the recorder. These can be excluded safely — you only lose
their history graphs:

```yaml
recorder:
  purge_keep_days: 15 # >= ML history days (default 14), see below
  exclude:
    entity_globs:
      - sensor.hsem_house_consumption_power_*
      - sensor.hsem_house_consumption_energy_integral_*
      - sensor.hsem_house_consumption_energy_*_utility_meter
      - sensor.hsem_house_consumption_energy_avg_*
    entities:
      - sensor.hsem_forecast_accuracy_sensor
```

**Do not exclude** the entities configured as ML energy, grid import
energy, grid export energy, outdoor temperature or weather forecast. ML
consumption prediction reads their recorder history (up to 90 days).
`purge_keep_days` should be at least `hsem_ml_consumption_history_days`.
With a shorter retention the energy entities fall back to their hourly
long-term statistics for the purged days (issue #1433), which have no
15-minute shape; temperature and wind history have no such fallback.

To delete existing rows after adding the excludes, call
`recorder.purge_entities` with the same globs and `keep_days: 0`, then
repack the database (`recorder.purge` with `repack: true`, or `VACUUM` with
HA stopped for very large SQLite files).

---

## When to check the logs

### HSEM log (`hsem.log`)

Located in your Home Assistant config directory. Enable verbose logging by
turning on `switch.hsem_verbose_logging` before collecting logs.

Search for these patterns in `hsem.log`:

| Pattern                                              | Meaning                                                                                                                                                                            |
| ---------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `[core] run_planner ABORTED — no slots generated`    | `interval_minutes` or `interval_length_hours` config error                                                                                                                         |
| `Consumption weights sum to`                         | Weight misconfiguration                                                                                                                                                            |
| `MILP: SoC penalty violations`                       | Battery was overcharged at planning start                                                                                                                                          |
| `Hardware writes BLOCKED`                            | Error mode — critical input entities missing (warns once)                                                                                                                          |
| `Hardware writes SKIPPED — read_only=True`           | Read-only mode active (verbose logging only)                                                                                                                                       |
| `write FAILED for … blocking further battery writes` | A verified inverter write failed; rest of cycle skipped                                                                                                                            |
| `entity not configured; skipping write`              | A Huawei write entity is not mapped (warns once)                                                                                                                                   |
| `[selector] No eligible candidates`                  | All plans rejected during validation                                                                                                                                               |
| `[selector] HYSTERESIS kept previous plan`           | Plan switch suppressed by hysteresis                                                                                                                                               |
| `Sensor read failed for entity_id`                   | Specific entity reading error — check entity                                                                                                                                       |
| `capped max discharge power to`                      | Battery discharge limited — line names the reason                                                                                                                                  |
| `EV is physically charging but no slot has load > 0` | EV charging without planned load                                                                                                                                                   |
| `is unknown: <code> (<kind>)`                        | An HSEM sensor has no value: the line names the reason and its kind. Logged once per reason change (see [When a sensor is unknown](sensors-reference.md#when-a-sensor-is-unknown)) |
| `has a value again`                                  | The sensor of an earlier `is unknown` line has a value                                                                                                                             |
| `is unknown and gives no reason`                     | An HSEM sensor stayed `unknown` without a reason. Check the entities it reads                                                                                                      |
| `Battery efficiency history of schema version`       | The stored efficiency measurements are from another HSEM version and were not read. The battery efficiency sensor is back to `learning`                                            |

### Home Assistant log (`home-assistant.log`)

HSEM messages do **not** propagate to `home-assistant.log` by default. To
see them there, add to `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.hsem: debug
```

### Huawei Solar integration logs

Check the Huawei Solar integration for network errors, timeouts, or
authentication failures. These affect HSEM's ability to read and write
hardware entities.

---

## System recovery steps

If you've checked everything and HSEM still doesn't work:

1. **Reload the integration:** HA Settings → Devices & Services → HSEM →
   ⋮ menu → Reload.

2. **Restart HA:** Full restart clears any stuck state.

3. **Re-run config flow:** HSEM → Configure → step through all config
   steps → save. This re-validates all entity IDs and device IDs.

4. **Enable extended attributes:** Turn on `switch.hsem_extended_attributes`
   to expose additional diagnostic attributes on the working mode and plan
   explanation sensors.

5. **Enable verbose logging:** Turn on `switch.hsem_verbose_logging`,
   wait for 2–3 coordinator cycles, then collect `hsem.log` from the
   HA config directory. The log shows every planning step in detail.

6. **Check for known issues:** Review open issues at
   [github.com/woopstar/hsem/issues](https://github.com/woopstar/hsem/issues).
   To report a new one, see [Reporting a bug](#reporting-a-bug).

7. **Reset the house-consumption history:** wiping the recorder database
   does **not** reset HSEM's hour-block sensors. The integral totals,
   utility meters and rolling-average `measurements` are restored from
   `.storage/core.restore_state`, not from the database. To reset them:

   1. Stop Home Assistant. HA rewrites `core.restore_state` while running and
      on shutdown, so an edit made while it runs is overwritten.
   2. Back up `.storage/core.restore_state`, then remove only the HSEM
      hour-block entries. Do not delete the whole file. It also holds the
      restored state of every other integration (other utility meters and
      integrals, `input_*` helpers, …).

      ```bash
      jq '.data |= map(select(.state.entity_id | startswith("sensor.hsem_house_consumption_") | not))' \
        core.restore_state > core.restore_state.new && mv core.restore_state.new core.restore_state
      ```

   3. Start Home Assistant. Until each hour block has completed once (up to
      24 h), its average sensors are `unavailable`. While more than 4 hours
      are missing, `load_forecast_ready` is `false` and automatic mode holds
      `batteries_wait_mode`, unless ML consumption prediction is enabled and
      has enough recorder history. With 4 or fewer missing hours HSEM plans
      with a conservative estimate for them (see
      `data_quality.load_forecast_estimated_hours`).

   HSEM's own tracker files (`.storage/hsem_*_history.json`: prediction,
   financial, savings, daily, performance) are separate. Delete them only to
   reset those statistics as well. Call `hsem.export_data` first to keep a
   copy.

---

## Reporting a bug

1. Call `hsem.export_diagnostics` with `write_file: true` in **Developer Tools
   → Actions**.
2. Open the notification _HSEM debug export_. It shows the path of the file,
   `<config>/hsem_debug/hsem_debug_<date>_<time>.json`, and a link to a new
   GitHub issue.
3. Follow the link. The issue is prefilled with your HSEM and Home Assistant
   versions only.
4. Describe what happened and attach the debug file.

The file is redacted: entity IDs and secrets are replaced with
`**REDACTED**`. It still holds your prices, forecasts and battery numbers, so
read it before you share it.

---

## Backing up and moving learned data

HSEM learns over weeks. The history lives in `.storage/hsem_*_history.json`
and in the restore state of the solar confidence sensor, the forecast accuracy
sensor and the hourly average sensors. A backup holds all of them.

- **Back up:** call `hsem.export_data`. The file lands in
  `<config>/hsem_backups/`.
- **Move to another Home Assistant:** install HSEM there, copy the backup file
  into `<config>/hsem_backups/` and add the integration. Choose **Restore from
  a backup** in the setup flow. Charge point IDs and certificate paths are not
  in a backup, so OCPP stays off until you enter them under **Configure**.
  With HSEM already set up, call `hsem.import_data` with the `filename`
  instead.
- **Undo an import:** every import first writes
  `hsem_backup_<date>_<time>_before_import.json`. Import that file.
- **Deleted the integration:** HSEM wrote
  `hsem_backup_<date>_<time>_deleted.json` on the way out. It holds the
  learned sensor state only when HSEM ran since Home Assistant started.

| Symptom                               | Cause                                                                               |
| ------------------------------------- | ----------------------------------------------------------------------------------- |
| `The file is not an HSEM backup`      | The file is not a backup, or it was edited                                          |
| `... is newer than the installed ...` | The backup comes from a newer HSEM. Update HSEM, then import                        |
| `... is not a backup file name`       | `filename` held a path. Give the file name only                                     |
| `HSEM is in the state '...'`          | HSEM is retrying or failed its setup. Fix that, then import                         |
| `Another import is running`           | Wait for the first import to finish, then call the service again                    |
| `... has config entry version ...`    | The options come from another HSEM generation. Import without restore_configuration |
| Entities are missing after a restore  | The entity IDs from the backup do not exist on this Home Assistant. Fix the options |

See [Services Reference](services-reference.md) for the file layout.

### A history file that cannot be loaded

HSEM never writes over a history file it could not load. `hsem.log` holds one
warning that names the file.

- **`... could not be read`:** the file is there but the read failed, for
  example a permission error or a file locked by a backup tool. HSEM leaves
  the file as it is, runs without that history, and tries again before each
  save. Nothing is saved to the file until it loads. Fix the cause and the
  history comes back on its own.
- **`... cannot be used`:** the file is damaged. HSEM moved it to
  `<name>.corrupt-<date>T<time>Z` in `.storage` and started a new history. The
  old file is kept for you to inspect or repair. Delete it when you no longer
  need it.

---

## Key diagnostic entities reference

| Entity                                | Type   | Purpose                                                |
| ------------------------------------- | ------ | ------------------------------------------------------ |
| `sensor.hsem_degraded_mode_sensor`    | Sensor | `ok` / `degraded` / `error`                            |
| `sensor.hsem_missing_entities_sensor` | Sensor | Count of missing input entities                        |
| `sensor.hsem_hardware_writes_sensor`  | Sensor | `allowed` / `blocked`                                  |
| `sensor.hsem_read_only_sensor`        | Sensor | `on` / `off`                                           |
| `sensor.hsem_applier_status_sensor`   | Sensor | `ok` / `unverified` / `failed` / `skipped` / `pending` |
| `sensor.hsem_plan_explanation_sensor` | Sensor | Active strategy + detailed attributes                  |
| `sensor.hsem_workingmode_sensor`      | Sensor | Current slot recommendation                            |
| `sensor.forecast_accuracy`            | Sensor | PV/load forecast accuracy metrics                      |
| `switch.hsem_read_only`               | Switch | Toggle read-only mode                                  |
| `switch.hsem_verbose_logging`         | Switch | Toggle verbose HSEM logging                            |
| `switch.hsem_extended_attributes`     | Switch | Expose additional sensor attributes                    |
| `select.hsem_force_working_mode`      | Select | Manual working mode override                           |
