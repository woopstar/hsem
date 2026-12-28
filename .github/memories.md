# HSEM Repository Memory

This file captures architecture decisions, coding conventions, and hard-won lessons
for the HSEM (Home Smart Energy Management) project. Read this before making any change.

---

## RTK CLI Rule (Mandatory)

- **Always use `rtk` as a prefix for shell commands** (e.g. `rtk git status`, `rtk pytest`, `rtk grep`).
- **Always use `rtk grep` / `rtk rg` for code search** instead of native `grep`/`rg` — output is compacted and grouped by file.
- Use `rtk gain` to check token savings; `rtk proxy <cmd>` runs raw without filtering.

---

## Release Lines — 7.0.0 Is Out, 6.3.x Support Has Ended (2026-11-06)

- **v7.0.0 was released on 2026-11-06** from `main`, after eight betas. The feedback and bug-report thread is **#1377** (pinned, labels `feedback` + `skip-changelog`); its _What changed since 6.3_ section is the upgrade-pitfall list and must be kept current when a 7.0.x release changes behaviour. Rename the issue to the current patch version at each release, as #978 was.
- **v6.3.15 is the last 6.3.x release.** The `v6.3.0-hotfix` branch is frozen: no more backport PRs, no more "one PR on `main`, one on `v6.3.0-hotfix`". #978 (the 6.3.x thread) is closed with a handover comment pointing to #1377. A 6.3.x user with a bug is told to upgrade to 7.0.
- Fixes go to `main` only. `Fixes #N` in a PR body closes the issue because `main` is the default branch; it was inert on the hotfix branch.
- Why the line ended: 7.0 was in beta for a month, Home Assistant 2026.11 broke both lines at once (#1370, #1375) and keeping two lines working against each new core doubled every fix.

---

## Architecture — Module Responsibilities

### Coordinator layer (`custom_components/hsem/`)

| File                                     | Responsibility                                                                                                                                     |
| ---------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `coordinator.py`                         | HA lifecycle and collect/populate/plan/publication orchestration                                                                                   |
| `coordinator_data.py`                    | Atomic `CoordinatorData` snapshot exposed to entities                                                                                              |
| `coordinator_dynamic_floor.py`           | Dynamic floor from a floor-free reference solve: its per-slot net load, charge decisions and prices (#1140, #1187)                                 |
| `coordinator_helpers.py`                 | Pure strict-hold, load-readiness/signature, fuse-budget and coherent EV-write helpers                                                              |
| `coordinator_ev_overrides.py`            | Current-slot EV overrides after the hold: force charge (#1103), auto-full on price ≤ 0 (#1325), cheap-price (#1324) and minimum-SoC charge (#1323) |
| `coordinator_load_forecast.py`           | ML/avg consumption population, load readiness, missing/estimated-hour diagnostics (issue #1110)                                                    |
| `coordinator_external_load.py`           | `ExternalLoadForecaster`: external load forecast sensor + the load's power statistics, applied to the cycle's slots (issue #1524)                  |
| `coordinator_load_hold.py`               | Non-planner load-forecast safety hold, grid-only EV-only fallback (issue #1106), force-charge re-apply (issue #1103)                               |
| `coordinator_tracking.py`                | Forecast, daily, financial, and savings accumulation                                                                                               |
| `coordinator_meter_tracking.py`          | Feeds the daily, financial and savings trackers once per cycle, with or without a plan (issue #1267)                                               |
| `coordinator_daily_plan.py`              | Plan side of the daily plan-vs-actual tracker: each slot's planned energy, once                                                                    |
| `coordinator_performance.py`             | Performance record: per-cycle sample, hindsight evaluation as a background executor task (issue #1182)                                             |
| `coordinator_efficiency.py`              | Feeds and persists the battery efficiency learner once per cycle (issue #1431)                                                                     |
| `coordinator_charge_rate.py`             | Feeds and persists the grid charge power learner once per cycle, from the meter tracking (issue #1513)                                             |
| `coordinator_what_if.py`                 | `hsem.what_if` (issue #1432): copies completed days into the what-if history, runs the replay in its own executor, single flight                   |
| `entity_availability.py`                 | Per-input unavailable/recovery transition tracking and logging                                                                                     |
| `custom_sensors/block_observation.py`    | Avg-sensor downtime tracking: heartbeat, unobserved intervals, `block_observed()` (issues #1101/#1110)                                             |
| `coordinator_energy_backfill.py`         | One-time backfill of the energy tracker's daily records from hourly long-term statistics (issue #1450)                                             |
| `custom_sensors/consumption_backfill.py` | Hour-block consumption profile from long-term statistics, shared per config entry; seeds the avg-sensor windows (issue #1433)                      |

Load-average availability must remain explicit: unknown/non-finite values are
missing, genuine finite zero is valid, and contradictory zero load above 50 W
live demand fails closed. Registered state events received during an in-flight
cycle are durable; stale generations must not publish.

### Planner layer (`custom_components/hsem/planner/`)

| File                           | Responsibility                                                                                                                                                          |
| ------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `engine.py`                    | Main entry point — orchestrates the full planning pipeline                                                                                                              |
| `slot_population.py`           | Builds the 48/96/192-slot time horizon; populates PV/consumption/capacity                                                                                               |
| `slot_price_population.py`     | Populates per-slot prices incl. missing-price estimation (issue #1002) — split out of `slot_population.py` for the 30 KB limit                                          |
| `candidate_generator.py`       | Generates charge/discharge plan candidates (partial-SoC, MILP, solar)                                                                                                   |
| `candidate_selector.py`        | Picks the best candidate using time-discounted score; also hosts the EV avoided-cost pricing helper (`ev_future_charge_value_per_kwh`)                                  |
| `charge_scheduler.py`          | Assigns charge recommendations to slots                                                                                                                                 |
| `discharge_scheduler.py`       | Assigns discharge recommendations to slots; `concentrate_discharge_on_expensive_slots` uses **per-calendar-day** budget pools                                           |
| `milp_optimizer.py`            | Solves the MILP LP problem — variable vector is 8\*n base, growing to 8n + 2n·E + E with EV co-optimisation. Accepts optional `EVConfig` list for EV integration.       |
| `milp/_price_sanitise.py`      | Pre-solve price transformations: NaN handling, battery-export floor mask, export-≤-import clamp, negative-import clamp.                                                 |
| `milp/_constraints.py`         | Builds LP constraint matrices and variable bounds.                                                                                                                      |
| `milp/_objective.py`           | Builds LP objective vector.                                                                                                                                             |
| `milp/_write_results.py`       | Translates LP solution back into `PlannedSlot` recommendations and energy flows.                                                                                        |
| `milp/_diagnostics.py`         | Computes MILP diagnostics and violation reports.                                                                                                                        |
| `milp/_export_cap.py`          | Resolves DNO/inverter grid-export power cap per slot.                                                                                                                   |
| `milp/_grid_charge_cutoff.py`  | Limits grid-funded charge to the Huawei grid charge cutoff SoC (issue #1496).                                                                                           |
| `milp/_grid_charge_power.py`   | Per-slot charge ceiling from the Huawei grid charge maximum power (issue #1500).                                                                                        |
| `capacity_tariff.py`           | Capacity tariff (issue #1535): resolves the months of the horizon into a `CapacityTariffSpec`, prices a plan's added monthly import peak, builds the plan summary       |
| `milp/_capacity_tariff.py`     | One `capacity_peak_excess` column per month and one row per slot for the capacity tariff (issue #1535).                                                                 |
| `cost_function.py`             | Scores a candidate plan — source of truth for cost math                                                                                                                 |
| `soc_simulation.py`            | Simulates battery SoC forward through a slot plan                                                                                                                       |
| `ev_planner.py`                | EV-specific planning logic                                                                                                                                              |
| `battery_target.py`            | House-battery target SoC by deadline (issue #1109): resolves the next occurrence into a `BatteryTargetSpec`, prices the shortfall, scores it                            |
| `milp/_battery_target.py`      | Two-stage solve wrapper for the battery target; `candidate_generator.py` calls this, not `solve_milp`                                                                   |
| `milp/_battery_target_rows.py` | Stage-2 LP rows: target slack row, grid-import cap/floor helpers                                                                                                        |
| `ev_load_accounting.py`        | Canonical pure-house/EV split for normalized planner slot loads                                                                                                         |
| `hindsight_oracle.py`          | Hindsight scoring of a past window (issues #1208, #1182): grid cost, self-consumption baseline, perfect-foresight oracle with hard limits only; not used by the planner |
| `hindsight_scoring.py`         | `SiteLimits`, `realized_window`, `score_window`, `capture_share`: the regret/potential/savings/capture definitions shared by the backtest and the performance sensors   |
| `hindsight_ev.py`              | EV charging sessions and the EV timing score: joint oracle and plug-and-charge baseline (issue #1271)                                                                   |

### ML layer (`custom_components/hsem/ml/`)

| File                          | Responsibility                                                                                                             |
| ----------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `consumption_predictor.py`    | Two-stage ridge: per-(DOW, slot) weighted group means shrunk toward slot-level means, then DOY/temp fitted on the residual |
| `history_reader.py`           | Queries HA recorder for energy accumulator and instantaneous sensor history                                                |
| `history_cache.py`            | Per-entity energy history cache: incremental refresh from the last completed slot, daily full read, unit-change tracking   |
| `statistics_reader.py`        | Hourly long-term statistics (`sum` deltas, `mean`) via `statistics_during_period`; fallback for purged raw states (#1433)  |
| `slot_deltas.py`              | Per-slot energy deltas from accumulator readings (completed slot ends, then deltas)                                        |
| `populator.py`                | Bridges ML predictions into `HourlyRecommendation` slots with safety buffer                                                |
| `average_fallback.py`         | `average_fallback_kwh()`: a slot the model has no data for keeps its rolling average (issue #1494)                         |
| `consumption_sensor_issue.py` | Repair issue while ML is on without a house consumption sensor (issue #1497)                                               |

### Utils layer (`custom_components/hsem/utils/`)

| File                        | Responsibility                                                                                                                                                                                                                                                                                                   |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `recommendations.py`        | `Recommendations` enum + canonical `DISCHARGE_RECS`, `CHARGE_RECS`, and `SENTINEL_RECS` frozensets                                                                                                                                                                                                               |
| `misc.py`                   | Shared math helpers: `clamp_efficiency()`, `calculate_recommended_threshold()`, etc.                                                                                                                                                                                                                             |
| `sensornames.py`            | All HA entity name constants — never hardcode sensor names elsewhere                                                                                                                                                                                                                                             |
| `prices.py`                 | Price lookup, grid fee calculation, spot price helpers                                                                                                                                                                                                                                                           |
| `huawei.py`                 | Huawei Solar inverter API helpers                                                                                                                                                                                                                                                                                |
| `logger.py`                 | `HSEM_LOGGER` — rotating file handler, `propagate=False`; `log_latched_warning()` (issue #1114)                                                                                                                                                                                                                  |
| `solar_corrector.py`        | Per-hour PV forecast accuracy auto-correction (issue #602)                                                                                                                                                                                                                                                       |
| `dynamic_floor.py`          | Dynamic self-learning discharge floor (bridge-to-refill; an affordable refill → reserve 0, #1156; a planned charge ends the bridge at any size, #1214/#1220)                                                                                                                                                     |
| `dynamic_floor_bridge.py`   | Stateless bridge arithmetic of the dynamic floor: refill detection, planned-charge credit, cheap window, per-slot reserve profile (split out in #1274)                                                                                                                                                           |
| `soc_bounds.py`             | `resolve_soc_bounds_pct()` — planner model origin; dynamic floor capped at live SoC (issue #1094); `reserve_floor_pct()` — reserve kWh to floor SoC (#1221)                                                                                                                                                      |
| `charge_rate_learner.py`    | Average charge power of each grid charge slot HSEM ran, per battery temperature band; median of the newest samples (issue #1513)                                                                                                                                                                                 |
| `battery_temperature.py`    | Finds the Huawei Solar BMS temperature entity in the entity registry, even disabled (issue #1513)                                                                                                                                                                                                                |
| `battery_runtime.py`        | `battery_runtime()` walks the planned slots with forecast load minus PV and no grid until the battery is empty; `planned_minimum()` is the plan's lowest SoC (issue #1533)                                                                                                                                       |
| `disabled_entities.py`      | One fixable repair issue listing every disabled input entity, kept in step by `EntityAvailabilityTracker`; fix flow in `repairs.py` enables them (issue #1513)                                                                                                                                                   |
| `charge_power_limit.py`     | Planning max charge power, and the grid charge limit lowered to the learned power while `hsem_batteries_cold_charge_limit_enabled` is on (issue #1513)                                                                                                                                                           |
| `capacity_learner.py`       | Battery usable capacity auto-detection from BMS readings                                                                                                                                                                                                                                                         |
| `planning_efficiency.py`    | Picks the planner's charge/discharge efficiency: configured, or scaled to the measured round trip when the option is on and the measurement is trusted (issue #1431)                                                                                                                                             |
| `efficiency_learner.py`     | Battery round trip and apparent charge/discharge efficiency per 500 W step, as ratios of summed energy against rated capacity; dates its samples (issue #1431)                                                                                                                                                   |
| `prediction_tracker.py`     | Prediction accuracy scorecard (SoC MAE, solar MAPE, action mix)                                                                                                                                                                                                                                                  |
| `weekday_profile.py`        | Weekday/weekend split house load EWMA profiles                                                                                                                                                                                                                                                                   |
| `ev_accounting.py`          | Raw CT versus per-EV normalized-baseline accounting helper                                                                                                                                                                                                                                                       |
| `unit_normalize.py`         | Generic sensor unit normalization via HA's `unit_conversion` converters (issues #945, #1119)                                                                                                                                                                                                                     |
| `performance_scoring.py`    | Scores recorded performance slots: coverage/limit/residual guards, SoC-derived battery flows, `evaluate_performance` for the executor (issue #1182)                                                                                                                                                              |
| `persistence.py`            | Validation helpers for restored JSON, bounded `read_json_history_file`, atomic `write_json_history_file` — use these for any new history file                                                                                                                                                                    |
| `ocpp_tls.py`               | OCPP server TLS (#1341): generated CA/server/client certs in `/ssl/hsem/ocpp/` (or `<config>/ssl/hsem/ocpp/`), `SSLContext`, CN↔CPID check; no `ws://` fallback; `modern_server_context()` wraps the core's ssl helper, which 2026.11 renamed (#1370)                                                           |
| `ev_economics_deadlines.py` | Configured EV SoC economics deadlines (issue #1344): default 08:00/17:00, max 3, `parse_economics_deadlines()` shared by flow validator and config reader; the EV's target deadline is always an extra column                                                                                                    |
| `backup.py`                 | Backup payload of `hsem.export_data` / `hsem.import_data` and the debug export file (#1436). A new `.storage` history file must be added to `HISTORY_FILES` (`tests/test_backup_covers_storage_files.py` fails otherwise, #1447); `redact_configuration()` redacts secrets and certificate paths, not entity IDs |

---

## Canonical Patterns — Use These, Never Re-Invent

### Efficiency conversion

```python
# ALWAYS use this — never inline max(min(..., 100.0), 1.0) / 100.0
from custom_components.hsem.utils.misc import clamp_efficiency
charge_eff = clamp_efficiency(charge_efficiency_pct)   # returns fraction 0.01-1.0
```

### Discharge recommendation check

```python
# ALWAYS import from utils/recommendations.py — never redefine locally
from custom_components.hsem.utils.recommendations import (
    CHARGE_RECS,
    DISCHARGE_RECS,
    SENTINEL_RECS,
)
if slot.recommendation in DISCHARGE_RECS:
    ...

# SENTINEL_RECS contains enum members for the genuinely inert planner states:
# TimePassed and MissingInputEntities. Strict BatteriesWaitMode is actionable
# and must not be treated as a sentinel.
```

### Recommended threshold

```python
# ALWAYS use calculate_recommended_threshold() — never use cycle_cost * 0.30 as proxy
from custom_components.hsem.utils.misc import calculate_recommended_threshold
threshold = calculate_recommended_threshold(
    purchase_price=purchase_price,
    cycle_cost_per_kwh=cycle_cost_per_kwh,
    charge_efficiency_pct=charge_efficiency_pct,
    discharge_efficiency_pct=discharge_efficiency_pct,
    capacity_loss_pct=capacity_loss_pct,
    grid_fee=grid_fee,
)
```

### Floating point comparisons

```python
# NEVER use == or != for floats in production code
# Use epsilon guard:
if abs(value) > 1e-9:   # instead of: if value != 0
# In tests always use:
assert result == pytest.approx(expected, rel=1e-6)
```

### Missing vs. zero telemetry (issues #988 and #1056)

```python
# convert_to_float() returns None for unavailable/unknown ON PURPOSE —
# never collapse that to 0.0 with `or 0.0` / `else 0.0` for values the
# planner acts on. EV SoC stays None end-to-end (LiveState → PlannerInput)
# and the planner refuses to plan EV charging on it; a real 0.0 reading
# is still honoured as an empty battery.
# ha_get_entity_state_and_convert(..., "boolean") raises EntityNotFoundError
# for unavailable/unknown. Callers must preserve that missing-state distinction;
# the inclusive-house live-power guard treats a configured missing EV status as
# ambiguous rather than as a definite idle charger.
```

### EV planning SoC sensor (issue #1388)

`custom_sensors/ev_soc_sensor.py` (`HSEMEVSoCSensor`, `is_second=` for EV 2)
exposes `LiveState.ev_planning_soc_pct()` as `sensor.hsem_ev_soc` /
`sensor.hsem_ev_second_soc` (battery, measurement, diagnostic). Unknown SoC
makes it unavailable, never 0. `soc_kind` says whether the state is the
effective or the reported SoC. Read-only: no planner change.

### Missing-price estimation (issue #1002)

```python
# populate_prices NEVER plans price-missing slots as free energy.
# A slot with no source price is filled with the same-hour price from the
# nearest earlier day that has data; 0.0 only when NO earlier day has that
# hour. The gap is always recorded on tsi.missing_price_slots (both the
# slot_in_day and hourly paths) so DataQuality warnings still fire.
# Sub-hourly points (issue #1219): the same wall-clock QUARTER of that day,
# keyed (day_offset, hour, slot_in_day * interval % 60) -- never by
# slot_in_day itself, which shifts on DST days -- else the hour's MEAN.
```

### Planned-slot price access (issue #1053)

`PlannerOutput.slots` contains `PlannedSlot` objects. Read prices through
`slot.price.import_price` and `slot.price.export_price`; `PlannedSlot` has no
top-level price attributes. Financial averages must exclude non-finite and
non-positive import prices and derive their calendar day from the coordinator
cycle's timezone-aware `now`, never `date.today()`.

Planning horizon selector offers **12/24/36/48 h only** — 72 h was removed
(spot prices are never published that far ahead). Legacy stored values > 48
are clamped to 48 in `custom_sensors/config_reader.py`. The engine itself
stays horizon-agnostic.

### Parsing a time of day (issue #1344)

Use `utils/datetime_utils.py::parse_time_of_day()` for any `HH:MM[:SS]` string
from config or a time entity: it returns `(hour, minute)` or `None`, and is what
the EV deadline resolver and the economics deadline option use. Do not add
another regex.

### Grid fuse limit

```python
# ALWAYS use fuse_max_energy_per_slot_kwh() — never inline amps*230*phases/1000*hours
from custom_components.hsem.utils.units import fuse_max_energy_per_slot_kwh
max_kwh = fuse_max_energy_per_slot_kwh(amps, phases, slot_hours)
```

Used by BOTH the MILP grid-import constraint and the post-hoc EV/battery
throttle so the optimiser and the safety clamp never disagree.

### Live per-phase fuse checks are in amps (issue #1119)

```python
# ALWAYS use these for a LIVE per-phase fuse check — never compare phase
# Watts with main_fuse_amps * GRID_PHASE_VOLTAGE inline.
from custom_components.hsem.utils.phase_power import (
    phase_fuse_headroom_a,   # per-phase amps left before the fuse, or None
    phase_headroom_power_w,  # amp headroom -> W at the same phase voltage
)
```

The Huawei grid-charge limiter and the switchable-EV one-phase hold both go
through these, so they cannot diverge. Live phase inputs are
`LiveState.grid_phase_readings` (`PhaseReading(value, unit)`, unit `W` or
`A`) plus optional `grid_phase_voltage_v`; read them only via
`custom_sensors/phase_inputs.py::read_grid_phase_inputs()`. A current
reading is always used as `|I|` (no sign convention in HA, reversed CTs), so
only a signed W reading earns export headroom. A missing or foreign unit is
`None` (fail closed) — never pass it through as Watts; 16 A read as 16 W is
the bug #1119 fixed. The MILP's planning-time fuse model
(`planner/milp/_phase_fuse.py`, `fuse_max_energy_per_slot_kwh`) deliberately
stays in energy terms at 230 V.

### EV charger DC ↔ AC conversion

```python
# ALWAYS use these — never inline x / charger_efficiency or x * charger_efficiency
from custom_components.hsem.utils.units import ev_dc_to_ac_kwh, ev_ac_to_dc_kwh
ac_load = ev_dc_to_ac_kwh(dc_kwh, eff)   # grid/PV draw for a DC-side delivery
dc_kwh  = ev_ac_to_dc_kwh(ac_kwh, eff)   # energy delivered to the EV battery
```

EV charger efficiency **percentage** → fraction uses the same
`clamp_efficiency()` as battery efficiency (never `max(pct, 1.0) / 100.0` inline).

### EV raw meter versus normalized baseline (issue #1080)

`PlannerInput.house_power_includes_ev` describes only the raw live CT position.
The per-EV `base_load_includes_ev` fields describe whether that EV remains
embedded in normalized planner house averages. HSEM history sensors remove each
EV with configured power telemetry before accumulation, so an upstream CT does
not imply that configured EV remains in the planner baseline. Current-slot live
removal is tracked per EV through `EVConfig.current_session_removed_from_base`;
never use a site-wide `any(...)` shortcut. `ev_planned_load_kwh` contains
normalized-out contributions, `ev_accounted_load_kwh` contains contributions
still embedded, and both MILP and SoC simulation recover pure house as
`avg_house_consumption_kwh - ev_accounted_load_kwh` without clamping.

### Partly elapsed live slot (issue #1012)

```python
# ALWAYS use this — never inline available_slot_hours[t] / slot_hours with its guards
from custom_components.hsem.utils.units import remaining_slot_fraction
scale = remaining_slot_fraction(float(available_slot_hours[t]), slot_hours)
```

Any per-slot energy budget derived from a **full-width** forecast must be
scaled by this fraction before it constrains the live slot. The MILP's EV
bounds, the amp lattice, the phase-fuse rows, the session pins and the
charge-past-target surplus rows all work in remaining-slot terms, and
`_ev_power_writeout.py` divides the live slot's energy by the hours that
_remain_ to produce the charger command — mixing a full-width budget into that
chain silently multiplies the published command.
Note: LP matrix _coefficients_ in `planner/milp/_constraints.py` and
`_objective.py` intentionally stay as raw `1.0 / ev.charger_efficiency`
(they are constraint coefficients, not energy conversions) — do not wrap those.

**Deadline need is measured at full-slot resolution (issue #1117).** The
live slot's whole-amp lattice is finer (`one_amp × remaining_fraction`), so
any hard total-energy requirement between two full-slot lattice points lets it
close a rounding residual that full slots can't. At the deadline penalty (~10×
max price per kWh), closing that residual outweighed any price spread, and
mid-slot replans pulled deferrable EV energy into the dearer live slot. The
per-kWh objective coefficients were never the problem; the lattice was.
`_ev_amp_lattice.full_slot_executable_shortfall_dc()` snaps the need up to a
total full slots deliver exactly. The capacity row admits the target-cap
activation quantum (the car ends the charge when full), because a 100 %
target otherwise has no executable point at or above the need. Reproduce any
suspected recurrence with a sweep of `now` across the live slot, not a single
solve. `tests/planner/test_ev_mid_slot_placement.py` does exactly that.

### Aligning per-slot data with a MILP solve (issue #1015)

```python
# ALWAYS use this — never re-derive `as_tz(s.end, now.tzinfo) > now` inline
from custom_components.hsem.utils.datetime_utils import future_slot_indices
future_idx = future_slot_indices((s.end for s in slots), now)  # LP index t -> slot
```

`solve_milp` enumerates exactly these slots as LP indices, so anything that maps
a solve's output back onto LP rows (e.g. the charge-past-target reservation in
`planner/milp/_past_target_reservation.py`) must use the same helper.

### Charge-past-target is a two-stage solve (issue #1015)

`candidate_generator.py` calls `solve_milp_with_past_target_reservation`, not
`solve_milp`. While a charge-past-target EV is active it first solves without
it, reserves the battery/other-EV energy per slot on
`EVConfig.past_target_reserved_ac_kwh`, and caps the EV at the PV left unused.
`ec[t]` is the battery's TOTAL charge (grid + PV share one column), so no single
linear row can both let the battery grid-charge and stop the EV displacing it.
A direct `solve_milp` call without a reservation keeps the conservative
battery-first row — safe, but it blocks battery grid-charging while such an EV
is plugged in. The #775 objective cap is skipped in reservation mode.
A past-target EV's command is a PV-surplus ceiling, so neither post-plan hold applies to it: the
slot-entry hold (`_hold_current_slot_ev_power(follow_plan=True)`, selected from
`EVConfig.charge_past_target`) and the command deadband both follow the plan.

### OCPP: is a car plugged in / is this EV managed? (issue #1018)

```python
# ALWAYS use these — never re-derive the status set or the config-only check
from custom_components.hsem.custom_sensors.ocpp_commands import connector_has_car
from custom_components.hsem.coordinator_helpers import (
    ev_is_managed, ev_management_enabled, ocpp_management_flags,
)
```

The coordinator passes both flags to `update_charge_target` via
`**ocpp_management_flags(cfg, live, is_second=...)`.

`ev_is_managed` = `ev_management_enabled` (feature on and smart charging on) plus
the HA car-connected reading. That entity can blip for one cycle while the car
stays plugged in, so the OCPP layer takes `connector_has_car(session)` (the
charger's own connector status) as ground truth: an EV with management enabled
stays managed while the charger reports a car, and a planned zero stays enforced.
Never write a 0 A profile onto a connector with no car (issue #920 standing block).

`management_enabled=False` with a zero target is an explicit hand-back (issue
#1105). `update_charge_target` handles it first, before the gate and flap state
machine: `_relinquish_charger_control()` clears HSEM's profile IDs once and
resets the anti-flap bookkeeping to `Idle`, with **no** 0 A profile and **no**
`RemoteStopTransaction`, even mid-session. It only fires while
`_holds_charger_control()` is true (flap non-idle, zero held, gate pending, or a
last-sent current), so it is idempotent and never touches a charger HSEM never
commanded. A positive target (force charge with smart charging off) still
commands normally.

### Sensor unit normalization (issue #945)

```python
# ALWAYS use this when reading a user-configured sensor-domain entity whose
# unit HA cannot auto-convert (no device_class — template sensors, some
# integrations). Never hand-roll a new per-unit multiplier.
from custom_components.hsem.utils.unit_normalize import normalize_to_unit
value = normalize_to_unit(
    raw_value, source_unit, canonical_unit, entity_id=entity_id, label=label,
)
```

Delegates to HA's own `homeassistant.util.unit_conversion` converters
(`TemperatureConverter`, `PowerConverter`, `EnergyConverter`,
`SpeedConverter`) — the same mechanism HA itself uses for device_class
auto-conversion. Falls back to the raw value (never raises) when the unit
is missing, unrecognised, or mismatched with `canonical_unit`; a missing
unit is assumed to already be canonical (matches pre-#945 behaviour) and
is logged at debug, mismatches at info/warning.

Recorder-history reads take an optional `expected_unit` kwarg wired the
same way on every `ml/history_reader.py` reader method —
`read_instantaneous_history()` (used by
`ml/weather_features.py::get_temperature_history()` with
`UnitOfTemperature.CELSIUS`, since PR #944 moved the old
`populator.py::_read_temperature_history()` into that shared module),
`read_energy_history()`, and `read_today_actuals()` (both used by
`ml/populator.py::populate_ml_house_consumption()` with
`UnitOfEnergy.KILO_WATT_HOUR` for `hsem_ml_consumption_energy_entity` /
`hsem_grid_import_energy_entity` fallback and `hsem_grid_export_energy_entity`,
issue #946). This closed the confirmed gap where a °F-reporting or
unit-less `hsem_ml_consumption_temperature_entity` could silently corrupt
both the temperature feature (#918) and wind chill (#943), plus the same
class of gap for Wh-reporting energy meters corrupting ML training deltas
by 1000×.

The three history readers (`read_energy_history()`,
`read_instantaneous_history()`, `read_instantaneous_attribute_history()`)
return a `HistoryResult` (`samples`, `ready_at`), not a bare list. An
insufficient span has empty samples and `ready_at` = earliest sample + the
required days, the UTC instant at which the span is long enough. Callers
remember an insufficient outcome for `insufficient_retry_window(now,
ready_at)`: the time until `ready_at`, floored at
`INSUFFICIENT_HISTORY_RETRY` (15 min), and the floor alone when the recorder
held no states (`ready_at is None`). `populator._insufficient_history_cache`
stores `(read_at, window)` per effective-configuration key and the
weather-feature caches store `_HistoryCacheEntry(read_at, window, values,
units)`; usable history keeps the 60-minute refresh. Before #1355 every
insufficient read was repeated every 15 min, re-reading the full 90-day
window (7-22 s recorder query per call on a 720K-row sensor). An
insufficient result never stands in for usable history (#780).

Sufficient energy history is refreshed incrementally by
`ml/history_cache.py::get_energy_history()` (#1355): the entry keeps the
processed samples plus the `anchor` (last reading of the newest completed
slot, returned by every energy read); a refresh passes it as `since` and the
reader queries from one slot before it and returns only the slots after the
anchor's. A full window read happens on the first call, once per
`FULL_READ_INTERVAL` (1 day), when the cache key `(id(hass), entity_id,
slot_minutes)` is new and when the unit changes. Reads use
`no_attributes=True` with the unit from `HistoryReader.resolve_unit()` (live
state, else the newest recorded state that declares one); `UnitTracker`
switches back to per-state attributes for `max_days` after a unit change so
older states keep their own unit. `read_instantaneous_attribute_history()`
and `read_today_actuals()` always join attributes. Only the energy path is
incremental; temperature and wind stay full 60-minute reads.

**Live HA-state reads** (not recorder history) use a second pair of
helpers in `utils/ha_helpers.py`, next to `ha_get_entity_state_and_convert()`:

```python
# For callers that already have a converted float + hass:
from custom_components.hsem.utils.ha_helpers import normalize_entity_float
value = normalize_entity_float(self, entity_id, value, canonical_unit, label=label)

# For callers with a read closure (mirrors state_collector.py's `_read`):
from custom_components.hsem.utils.ha_helpers import read_normalized_float
value = read_normalized_float(self, entity_id, _read, canonical_unit, label=label)
```

Both delegate to `normalize_to_unit()` after resolving `entity_id`'s
unit via `utils/ha_helpers.py::entity_unit()`. Wired into
(issue #946): `custom_sensors/state_collector.py` — house/solar power meters
(`UnitOfPower.WATT`) and grid import/export/PV energy
meters (`UnitOfEnergy.KILO_WATT_HOUR`); and
`coordinator_live_power.py::_read_live_power_number()` — the fast-timer
house/solar power samples (`UnitOfPower.WATT`), independently of the
full-cycle `state_collector.py` read.

**Safety inputs must not use the pass-through.** `normalize_to_unit()`
returns the raw value for an unknown unit, which is fine for a forecast input
but silently disabled the live fuse guard (issue #1119). A field that accepts
more than one quantity, or that feeds a safety check, uses
`normalize_to_unit_family(value, unit, (canonical_a, canonical_b))` instead:
it returns `(value, canonical_unit)` or `None` for a missing/foreign unit. The
live phase inputs (power or current) use it in `custom_sensors/phase_inputs.py`;
phase voltages still use `read_normalized_float(..., UnitOfElectricPotential.VOLT)`
because a bad voltage falls back to 230 V rather than blocking.
`ElectricCurrentConverter` and `ElectricPotentialConverter` are registered in
`_CONVERTER_CLASSES`.

`utils/conversion.py::normalize_ev_power_w()` (issue #592) is intentionally
**not** migrated onto this utility — its plausibility checks (implausibly
high / suspiciously low while charging) are tied to EV charging state,
which this generic normalizer has no concept of. The two stay separate by
design.

---

## MILP Variable Vector

The MILP in `milp_optimizer.py` uses **9\*n** LP variables for battery-only (n = number of
future slots). When EV co-optimisation is active (one or more `EVConfig` objects passed),
the vector grows by **n·E + E** where E is the number of active EVs. When the main-fuse
soft constraint is active, a further **n** `gi_pen[t]` variables are appended.

```
Index range      Variable     Meaning
[0 .. n-1]       ec[t]        Energy charged in slot t (kWh)
[n .. 2n-1]      ed[t]        Energy discharged in slot t (kWh)
[2n .. 3n-1]     gi[t]        Grid import in slot t (kWh)
[3n .. 4n-1]     ge[t]        Grid export in slot t (kWh)
[4n .. 5n-1]     pv[t]        PV surplus used in slot t (kWh)
[5n .. 6n-1]     m[t]         max(ec[t], ed[t]) auxiliary variable for cycle cost
[6n .. 7n-1]     s_max_pen[t] Penalty: kWh SoC exceeds usable_kwh
[7n .. 8n-1]     s_min_pen[t] Penalty: kWh SoC drops below 0
[8n .. 9n-1]     curt[t]      PV curtailment in slot t (kWh)
--- EV co-optimisation (when ev_configs is provided) ---
[9n .. 10n-1]    ev0_c[t]     EV0 DC-side charge per slot (kWh)
[10n .. 11n-1]   ev1_c[t]     EV1 DC-side charge per slot (kWh) (if second EV active)
[11n]            ev0_pen      EV0 deadline target slack (kWh shortfall)
[11n+1]          ev1_pen      EV1 deadline target slack (if second EV active)
--- Main-fuse soft constraint (when main_fuse_amps > 0) ---
[... .. +n-1]    gi_pen[t]    Grid-import excess above fuse limit per slot (kWh)
--- House-battery target stage 2 only (issue #1109) ---
[...]            bt_pen       Target shortfall at slot T (kWh), width 1
```

Offsets are never computed by hand: `milp/_layout.py::build_milp_column_layout`
declares the blocks (`battery_target_penalty` only when `battery_target=True`)
and `derive_milp_offsets` resolves them by name.

Grid export power cap (issue #726): when `max_grid_export_power_kw > 0` the
`ge[t]` upper bound is `max_grid_export_power_kw * slot_hours` (hard bound, no
extra variables); otherwise `ge[t]` is unbounded above.

Cycle cost is counted as `α * m[t]` — **not** `α * (ec[t] + ed[t])`.
The `m[t]` constraints are: `m[t] >= ec[t]` and `m[t] >= ed[t]`.

---

## File Size Rules

- **Hard limit for the integration: 30 KiB (30,720 bytes) AND 1000 lines per
  Python file**; `scripts/` gets twice that and `tests/` is out of scope
  (issue #1278). Both limits must be satisfied — a file under 30 KiB but over
  1000 lines still needs splitting.
  These limits keep files small enough for efficient AI development (context
  window, diff size, review latency). `CODE_QUALITY_STANDARDS.md` → File Size
  Limits is the single statement of the rule.
- `./scripts/quality.sh file-size` (`scripts/check_file_size.py`) enforces it in
  `all`, in `format-check` (CI) and as a pre-commit hook (issue #1277).
- If a file exceeds either limit, split it before adding more features.
- Current oversized files (as of 2026-10-12). The `ALLOWLIST` of
  `scripts/check_file_size.py` is the authoritative list, and the check fails on
  an entry that is no longer needed:

  - No integration file. Within 700 bytes of the limit, so split before adding
    to them: `planner/discharge_scheduler.py`,
    `custom_sensors/state_collector.py`, `planner/milp_optimizer.py`,
    `coordinator_helpers.py`, `utils/forecast_tracker.py`.
  - No script, and the `ALLOWLIST` is empty. Test modules are not measured
    (issue #1278): six are over 60 KiB, the largest
    `tests/planner/test_ev_planned_load.py` at 132,939 bytes. Split one by
    responsibility when it is being reworked anyway, not as a gate.

- Resolved in issue #1274: the stateless bridge arithmetic moved from
  `utils/dynamic_floor.py` (35.0 KB) to `utils/dynamic_floor_bridge.py`; the
  two are now ~19 KB and ~17 KB.

- Resolved in issue #1267: the plan-side slot helpers moved from
  `coordinator_tracking.py` (30.6 KB) to `coordinator_daily_plan.py`; the
  tracking module is now ~26.5 KB.

- Resolved in issue #1186: the dynamic-floor steps of the planner phase
  (enable/clear, reference solve, margin learning) moved from
  `coordinator_planner_phase.py` (31.7 KB) to `CoordinatorDynamicFloorMixin`
  in `coordinator_dynamic_floor.py`; the phase module is now ~29.9 KB.
- Resolved in issue #1109: the attribute dict moved from
  `custom_sensors/working_mode_sensor.py` (33.1 KB) to
  `custom_sensors/working_mode_attributes.py`; the sensor is now ~21 KB.
  `planner/milp_optimizer.py` (30,579 B) and `planner/engine_core.py`
  (30,368 B) are within ~150–350 bytes of the limit: move code out before
  adding to either.
- Resolved in issue #1110: the load-forecast population/readiness block moved
  from `coordinator_cycle.py` to `coordinator_load_forecast.py` (cycle now
  ~28.5 KB).
- Resolved in issue #1057: EV deadline parsing moved from `state_collector.py`
  to `custom_sensors/ev_deadline.py`, bringing the collector below 30 KB.
- Check before every PR (also part of `./scripts/quality.sh all` and of CI):
  ```bash
  ./scripts/quality.sh file-size
  ```

---

## Documentation Style

- Use Mermaid fenced code blocks for architecture and flow diagrams.
- Do not use ASCII/Markdown box diagrams for architecture.
- Use math equations for formulas instead of plain text or code-block formulas.
- **Display math uses the block form** (issue #1184): `$$` alone on a line, the
  formula, `$$` alone on a line. Never write `$$ ... $$` on one line: prettier
  treats it as text and rewrites `C_{total}` to `C*{total}` or `p\_{imp}`, and
  `./scripts/quality.sh lint` re-applies that on every run.
- **GitHub strips a backslash before punctuation inside `$...$` and `$$...$$`**
  (Markdown escapes are applied to math). `\_` becomes a subscript, `\,` a comma
  and `\{` an opening group. Write them doubled: `\\_`, `\\,`, `\\;`, `\\%`,
  `\\{`, `\\}`. A `\\` line break must be the last thing on its line; in the
  middle of a line GitHub turns it into a single backslash.
- **No Markdown inside a `$$` block**: no blank line, and no line that starts
  with `+ `, `- `, `* `, `> `, `#` or `1. `. Put a leading operator at the end
  of the previous line (or write `{} + ...`). Rows indented by four spaces
  inside `aligned` are fine.
- A fenced ` ```math ` block and inline ``$`...`$`` are passed through
  untouched by both tools; there LaTeX is written with single backslashes.
- `scripts/check_docs_math.py` enforces all of this for `docs/**/*.md`. It
  runs in `./scripts/quality.sh lint`, `format-check` (CI) and `all`, and alone
  as `./scripts/quality.sh docs-math`. To see what GitHub will hand to its
  renderer: `gh api -X POST /markdown -f mode=gfm -F text=@docs/<file>.md` and
  read the `<math-renderer>` elements.

---

## Cost Score Formula

The selector score contains no fixed-schedule/override term:

$$
score = total\_cost + soc\_penalty + grid\_limit\_penalty + terminal\_soc\_value + battery\_target\_penalty
$$

`battery_target_penalty` is zero unless the opt-in house-battery target is
active (issue #1109). It is selector-only, like the other penalties.

Recommendation labels are not independent economic costs. Their effects are
already represented by energy flows, conversion losses, cycle wear, and terminal
inventory valuation.

The former seven-bucket charge-rate learner and number entities are retired. They
had no wired battery-temperature input and therefore never produced a functional
temperature-dependent planner limit. Use the live Huawei maximum-charge-power
entity as the planner's physical charge limit.

## Cycle Cost Formula

**Single source of truth:** `resolve_cycle_cost()` in `utils/misc.py`.

$$
cycle\_cost\_per\_kwh = \frac{purchase\_price \times capacity\_loss\_pct / 100}{2 \times usable\_kwh \times expected\_cycles}
$$

Returns `max(auto, user_margin)` where `user_margin` is `battery_cycle_cost_per_kwh`
from the config flow (default 0.0).

The `2×` denominator accounts for one full round-trip (charge + discharge = 2 × usable_kwh throughput per cycle).
`capacity_loss_pct` (configurable via `hsem_batteries_capacity_loss_pct`, default 30 %) accounts for the
fraction of battery value consumed over its lifetime. LiFePO4 EOL retention is typically 80 %, so
`capacity_loss_pct` captures the 20 % lost value plus margin for calendar ageing.

With `battery_cycle_cost_per_kwh = 0.0` (the default), the effective cycle cost is purely the
auto-calculated depreciation — no extra margin. Set a positive value to add additional friction
for even more conservative cycling behaviour.

Do **not** remove or change this factor without updating `docs/planner-spec.md`.

---

## Export Price Clamping (MILP + Cost Function)

`export_min_price` is no longer a physical grid-export block. It is a
battery-export floor only: the MILP and discharge scheduler prevent
intentional battery-to-grid export when the export price is below the floor,
but surplus PV export continues unrestricted (issue #767). To keep the
planner consistent:

- **MILP** (`milp_optimizer.py`): the combined battery-export floor
  (`max(export_min_price, battery_export_min_price)`) is applied only to
  `ed[t]`, capping battery discharge to house load on blocked slots. PV
  export (`ge[t]`) is left unrestricted for non-negative prices.
- **Cost function** (`cost_function.py`): battery-destined export revenue is
  zeroed on blocked slots; PV export is counted at the live export price.

Negative export prices are physically blocked at the inverter by the
applier (`GRID_EXPORT_LIMIT_WATT`), because exporting then costs money.
The LP's `curt[t]` variable (zero objective cost) naturally handles them:
when `p_exp < 0`, exporting costs money (`−p_exp·ge` becomes a positive cost
in the objective) and the LP prefers curtailment (cost 0) over export
(cost > 0).

The raw `slot.price.export_price` is **not** mutated — clamping only affects
optimisation and scoring.

## Export Fee Per kWh — Net Export Pricing (Issue #925)

Real net export revenue can be negative even when the raw market price is
positive, because retailer margin/balancing fees eat into it. Rather than
adding a second "block PV below price X" mechanism (which is exactly what
issue #767 reverted), `export_fee_per_kwh` (config `hsem_export_fee_per_kwh`,
default `0.0`) is subtracted from the export price so the **existing**
negative-price mechanics fire correctly:

- **Applier** (`applier_power_control.py`): the `< 0.0` physical
  connection-point block now checks `net_export_price = export_price -
cfg.export_fee_per_kwh`, not the raw price.
- **MILP objective** (`milp/_objective.py::_build_objective`): builds a
  local `p_exp_net = p_exp - export_fee_per_kwh` and uses it for the
  export-revenue coefficient (`c_obj[ge_off+t]`). Since #1138 the
  terminal-SoC term reads no export price, so the fee no longer reaches it.
  No new LP constraint needed — `curt[t]` already has zero objective cost,
  so the LP already prefers curtailment once net price goes negative.
- **Cost function** (`cost_function.py::score_plan`): mirrors the objective
  exactly via `CostWeights.export_fee_per_kwh` on the export-revenue term.
  Grep both files together when touching either — same rule as the
  terminal-SoC valuation mismatch class (issues #638/#657).
- **Reported cost** (`milp/_write_results.py` → `cost_helpers.py`):
  `grid_cash_flow_cost()`/`slot_grid_cash_flow_cost()` net the fee into
  `estimated_cost_currency` too, so it matches what the LP optimised for.

**Ordering rule in `grid_cash_flow_cost()` and `score_plan()`:** the fee is
subtracted only when the slot's export revenue was NOT already zeroed by the
`export_min_price`/`battery_export_min_price` floor check. Applying the fee
after a floor-zero would manufacture a negative revenue for export that was
never counted — floor-zero and fee-netting are mutually exclusive per slot.

**Explicitly unaffected:** `export_min_price`/`battery_export_min_price`
floor comparisons stay on the **raw** price — this is a separate, additive
concept, not a replacement for those floors. Default `0.0` is fully
backward compatible.

**Merge note (issue #930, opt-in curtailment below `export_electricity_min_price`):**
#930 landed via a separate PR branched from the same #925 discussion thread and
rewrote the _same_ `if export_price < 0.0:` gate in `applier_power_control.py` to
add `curtail_below_min_price = cfg.curtail_pv_below_export_min_price and
export_price < min_price`. Git could not auto-merge the two PRs — they were
hand-combined into `if net_export_price < 0.0 or curtail_below_min_price:`.
`curtail_below_min_price` deliberately compares the **raw** `export_price` to
`min_price` (not the fee-netted price) to match the "explicitly unaffected"
rule above: the opt-in threshold is a user-chosen price floor, not a
profitability check, so it must not double-count the fee that the negative-net
branch already accounts for. If either gate is touched again, grep both
conditions together in this function before changing either.

## Grid Export Power Cap — Applier Enforcement (Issue #770)

`max_grid_export_power_kw` (config step `power`) is a hard cap on grid export.
It is enforced in two places:

- **Planner** (`milp/_export_cap.py`): when > 0, the MILP upper-bounds `ge[t]`
  to `max_grid_export_power_kw * slot_hours` so the plan never schedules more
  export than the DNO/inverter limit.
- **Applier** (`custom_sensors/applier.py::async_apply_inverter_power_control`):
  when export is allowed for non-negative prices, the applier writes the
  configured limit in watts to the inverter (`set_maximum_feed_grid_power`)
  instead of 100 %. This means "100 % export" becomes "100 % of the
  configured grid export limit", not 100 % of inverter capability. When the
  cap is `0` or unset, the applier writes unlimited/100 %.

Negative export prices always override the cap and write `GRID_EXPORT_LIMIT_WATT`
to block all export, because exporting then costs money.

**Unit-aware export-limit read-back (#1130):** with no cap, the two targets
are 100 W (the block) and 100 %, so the value alone is ambiguous. The applier
passes `async_write_and_verify` a unit-tagged `desired`
(`_format_power_control_limit()` → `"100w"` / `"100%"`) and a reader that
returns the same form (`_parse_power_control_limit()`; `Unlimited` →
`"100%"`, bare numbers → `None`). Never hand write-and-verify the bare
`_parse_power_control_pct()` value for an export limit: `"Unlimited"`,
`"Limited to 100%"` and `"Limited to 100W"` all parse to `100`, which made
the pre-flight skip both transitions and let a wrong-unit read-back verify.

## MILP Grid Flow Direction Exclusivity (Issues #635 / #655 — Unbounded LP Fix)

The historical `np.minimum(p_exp, p_imp)` and `np.maximum(p_imp, 0.0)`
price-sanitisation clamps (issues #635 and #655) have been **removed**.
Unbounded wash-flow directions are now closed structurally in the MILP
by a binary `grid_flow_mode[t]` variable that makes import and export
directionally mutually exclusive per slot. See `docs/planner-spec.md`
(§"Signed-price boundedness") for the full description.

- `planner/milp/_price_sanitise.py::sanitize_prices()` now returns finite
  signed market prices unchanged (NaN→0 only); no `min`/`max` clamps.
- Finite negative import prices correctly credit consumption in the
  objective. Export prices above import no longer need clamping because
  `grid_flow_mode[t]` prevents simultaneous import+export.
- This is the authoritative mechanism — do **not** re-introduce the old
  `np.minimum(p_exp, p_imp)` / `np.maximum(p_imp, 0.0)` clamps.

## MILP EV Discharge Guard + No-Export Cap (Issue #592)

In `planner/milp/_constraints.py`, two hard per-slot upper bounds on `ed[t]`:

1. **EV discharge guard** — when EV co-optimisation is NOT active and
   `ev_accounted_load_kwh > 0`: `ed[t] ≤ max(base_load − ev_accounted, 0) / η_dis`.
   The formula looks like it double-counts PV (base*load is PV-netted,
   ev_accounted is gross) but it is **exact**: with H = gross house load and
   P = PV, `max(base_load − ev, 0) == max(H − ev − P, 0)` in all cases.
   Do not "fix" it by re-adding PV — that would \_under*-block and let the
   battery feed the EV.
2. **No-export cap** — when `no_export=True`: `ed[t] ≤ base_load / η_dis` on
   every slot, so the battery can never export to the grid.

Also in `_build_constraints`, the session-EV AC load is simply
`session_charge_kw × slot_hours` — the DC/AC efficiency conversion cancels
by definition. Do not re-introduce a multiply-then-divide by
`charger_efficiency`.

## Grouped Battery-Export Reserve Checkpoints

The MILP uses explicit battery-origin export and direct-PV export source fields.
When excess export and its discharge buffer are enabled, material battery export
activates a binary reserve condition. All slots in one contiguous forecast
PV-surplus run share the checkpoint derived from the run's final slot—the end of
the following demand window, immediately before the next distinct surplus run,
or horizon end. This prevents adjacent surplus slots from bypassing the reserve
by moving battery export to the run's final slot. Direct PV export remains
unrestricted by the battery reserve.

## Battery Export Minimum Price Floor (Issues #752 and #767)

A third per-slot ed cap, in the same `_build_constraints` loop:

3. **Battery-export-min-price floor** — the combined floor is
   `max(min_export_price, battery_export_min_price)`, where
   `min_export_price` is passed from the engine as
   `max(export_min_price, recommended_threshold)`. When the slot's RAW
   export price is strictly below the combined floor
   (`p_exp[t] < effective_floor`, evaluated on the raw p*exp BEFORE the
   export-≤-import clamp), apply `ed[t] ≤ base_load / η_dis` to that slot.
   This is the per-slot, soft-switch companion to the global `no_export`
   cap — it blocks \_intentional* battery-to-grid export only on slots below
   the floor, not everywhere. Above the floor the optimizer is free to
   decide whether exporting is worthwhile; reaching the threshold does NOT
   auto-trigger export. The non-MILP `apply_excess_export` path enforces
   the same floor via
   `export_price >= max(export_min_price, recommended_threshold, battery_export_min_price)`.

   - The combined mask is computed in
     `planner/milp/_price_sanitise.py::sanitize_prices`
     (`battery_export_blocked`) and passed through `solve_milp` to
     `_build_constraints` via the `battery_export_blocked=` kwarg.
     Wire it end-to-end:
     `const.py` (`hsem_batteries_export_min_price` default 0.0) →
     `flows/batteries_excess_export.py` schema/validator →
     `models/sensor_config.py::batteries_export_min_price` →
     `custom_sensors/config_reader.py` →
     `models/planner_input.py::battery_export_min_price` →
     `coordinator_builder.py::build_planner_input` →
     `planner/candidate_generator.py::generate_candidates` →
     `planner/milp_optimizer.py::solve_milp` (kwarg) →
     `planner/milp/_price_sanitise.py::sanitize_prices` (mask) →
     `planner/milp/_constraints.py::_build_constraints` (mask).
   - The cost function mirrors the `battery_export_min_price` floor via
     `CostWeights.battery_export_min_price`; battery-destined export
     revenue (and discharge-loss export-destined pricing) is zeroed on
     blocked slots so scored costs match the optimisation. The legacy
     blanket `export_min_price` clamp on all export revenue has been
     removed (issue #767).
   - The applier (`custom_sensors/applier.py::async_apply_inverter_power_control`)
     MUST NOT express a battery-export price floor by writing the grid
     feed-in limit for non-negative export prices. Doing so blocks surplus
     PV export as well as battery export once the battery is full
     (issue #767). The applier keeps the grid connection point at
     unlimited/100% for non-negative prices and lets the planner gate the
     battery path. **Negative export prices are the exception:** when
     exporting costs money, the applier still writes a physical watt limit
     to block all grid export.
   - The guard applies ONLY to intentional battery-to-grid export
     (`force_batteries_discharge`). It does NOT affect normal battery
     self-consumption, PV export, or PV charging. With the default
     `0.0` the planner is identical to the pre-#752 code (backward
     compatible) — verify the backward-compat invariant in tests.

## Live-Injection Spike Floor (Issue #592)

In `planner/engine_population.py::_inject_live_data_into_current_slot`, the
unmetered-EV spike cap is `max(3 × forecast, 0.05 kWh)`. The absolute
0.05 kWh floor is mandatory — without it, a ~0 forecast (night slots)
disables the cap and the full EV spike is injected, re-opening the
battery-into-EV hole.

## EV Label Layer 2 — charge_solar is NOT protected (Issue #592 spec compliance)

In `planner/engine_core.py::run_planner`, the `_EV_KEEP` frozenset must NOT
include `BatteriesChargeSolar`. Per `docs/planner-spec.md` Layer 2, both
`batteries_charge_solar` and `batteries_wait_mode` are relabelled
`ev_smart_charging` when `ev_total_planned_load_kwh > 0`. PR #576 added
`BatteriesChargeSolar` to the protected set, silently diverging from the
spec — reverted. Only `batteries_charge_grid`, `force_batteries_discharge`,
`force_export`, `time_passed`, and `missing_input_entities` are protected.

## Consumption Predictor — Two-Stage Fit (test-driven fix)

`ml/consumption_predictor.py::_fit` uses a two-stage (backfitting) ridge.
A joint ridge over 674 one-hot + continuous features with only a handful of
samples is under-determined: the day-of-year sin/cos columns soak up the
variance and the one-hot (DOW, slot) coefficients collapse to the floor,
destroying the per-slot signal. Stage 1 fits each (DOW, slot) coefficient
as a time-decay weighted group mean shrunk toward the **slot-level** mean
(same slot across all weekdays) by `alpha`. Stage 2 fits DOY/temperature/lag
on the residual. Do not revert to a single joint ridge — it reintroduces
the sparse-data collapse (see `tests/ml/test_consumption_predictor.py`).

## EV Plan Rebuild — Solar/Import Split (MILP path)

`planner/ev_planner.py::rebuild_ev_plan_from_slots` computes the
`solar_surplus_kwh` / `import_needed_kwh` split from the slot's PV surplus
(`max(pv − house, 0)`, capped at the AC load, converted to DC). It must
NOT be hardcoded to 0 — the MILP co-optimisation path decides EV charging
alongside PV, so PV-surplus attribution is well-defined per slot.

---

## Candidate Deduplication

When generating discharge fraction candidates, deduplicate targets within `0.05 kWh` of each other.
This prevents near-identical plans from polluting the candidate list, especially when `current_kwh` is low.

```python
DUPLICATE_THRESHOLD_KWH = 0.05
filtered = [targets[0]]
for t in sorted(targets)[1:]:
    if t - filtered[-1] >= DUPLICATE_THRESHOLD_KWH:
        filtered.append(t)
```

---

## LP Opportunity-Cost Valuations: Linear Terms in c_obj (issue #638/#655)

Opportunity-cost valuations that represent the marginal value of stored energy
(e.g., terminal-SoC replacement price, EV future-value-per-kWh) **must** be
linear terms in the LP's `c_obj` objective vector so the LP itself optimises
for them. Computing them as post-hoc adjustments after `linprog()` returns
creates a mismatch between the LP's optimisation target and the selector's
scoring function.

Canonical pattern for terminal-SoC valuation (issue #1138, cycle-neutral):

```python
# One end value V on net stored energy, weighed by the time discount of the
# horizon end (w = d^T, issue #1542), the same for every slot:
#   terminal term = −w × V × Σ(ec − ed) = −w × V × (E_end − E_0)
# Both sides go through the shared helpers, so the MILP and score_plan agree.
end_weight = terminal_discount_factor(slots, now, time_discount_rate)
terminal_charge_coef = end_weight * terminal_soc_value(1.0, 0.0, V)
terminal_discharge_coef = end_weight * terminal_soc_value(0.0, 1.0, V)
for t in range(m):
    c_obj[ec_off + t] += terminal_charge_coef  # −w × V
    c_obj[ed_off + t] += terminal_discharge_coef  # +w × V
```

**The terminal term takes the discount of the horizon end (issue #1542).**
From #1138 until #1542 it was at full weight while slot costs were weighed by
`d^t`. A purchase late in the horizon was discounted and its end value was
not, so the plan bought energy at a price above `V` only to end full (reported
on 7.2.0: 4.29 kWh at 3.07–3.41 against `V = 3.05`), and late in the horizon it
kept energy that saved more than `V`. Any term that is compared with a
discounted slot cost must sit on the same time basis. `score_plan` multiplies
the summed term by the same `cost_helpers.terminal_discount_factor`, and
`PlanCostBreakdown.terminal_soc_value` and the MILP diagnostics'
`terminal_soc_credit` are the weighed term. Closed loop
(`scripts/backtest_price_tail.py sim --weight 0`, two 30-day windows): realised
cost fell by 0.1–0.2 % at a 24 h horizon and did not change at 48 h.

`V` (passed as `replacement_price_per_kwh`) comes from
`cost_helpers.terminal_end_value_from_last_day`:
`max(0, min(0.9 × (η_dis × peak − c), night / η_chg + c))` over the last known
day of prices. It stands for the value of energy **after** the horizon; never
derive it from a price inside the horizon (the old `R`). The 0.9 factor is what
keeps #638's flat-price case discharging.

**Learned battery efficiency (issue #1431, opt-in, default off).** With
`hsem_batteries_learned_efficiency_enabled` on, `utils/planning_efficiency.py`
scales both configured efficiencies by one factor so their product is a
measured round trip. Resolve it once in `build_planner_input`; the planner
only reads `battery_charge_efficiency_pct` / `battery_discharge_efficiency_pct`.
Order: AC-side month of the energy tracker (the meter-side loss, #1450), fresh
battery-side learner figure, the held figure (`EfficiencyLearner.held_round_trip`,
persisted), old or undated learner sums. Never fall back from a measured
figure to the configured one because trust lapsed: that is a jump to the
optimistic side. Under 70 % plan with 70 %. Never feed the learner's
per-direction figures (they carry state of health) or its per-step curve
(smoothed) to the planner. A measurement may lower the efficiency and never
raise it. `PlannerInput.battery_efficiency_basis` is provenance only. What-if
and hindsight read the planner input; the energy tracker and the phase charge
limiter keep the configured values on purpose.

**Estimated price tail (issue #1453, opt-in, default off).** With
`hsem_terminal_price_tail_enabled` on, `planner/terminal_tail.py` prices the 24
hours after the horizon from the price profile and `engine_core.py` blends
`V = 0.5 × V_last_day + 0.5 × V_tail`. The tail changes `V` only: never add
tail slots to the plan or to the MILP. It is not used when published prices
reach past the horizon (`PlannerInput.price_published_until`, from the
populator), and it carries one level: shifted as a whole or not at all.
Closed-loop backtests showed no cost gain at 24 h or 48 h and slower solves,
so do not turn it on by default without a new measurement.

**Pre-peak load reserve (issue #1361, opt-in, default off).** With
`hsem_load_reserve_enabled` on, `planner/load_reserve.py` finds the expensive
windows ahead and asks the MILP for stock at the END of each window: one soft
row per window, one slack column per 0.5 σ tier, priced
`Cu × (1 − Φ(z))` so the solver picks the newsvendor quantile at its own
carrying cost. `Cu` comes from the CHEAPEST price of the window's last two
hours: the tail mean let the row be met by importing inside the window. Never
inflate the house load. σ is `1.4826 × median|x|` (not an RMSE: one outlier
evening would set it for 30 days) of the summed forecast error over the
window's hours on earlier days
(`LoadErrorProfile`, from `PredictionRecord.forecast_load_kwh`, the forecast
frozen before the slot began): per-slot RMSE × √n understates it by half. The
same slack cost is `PlanCostBreakdown.load_reserve_penalty` in every
candidate's `score`. `scripts/backtest_load_reserve.py` repeats the
measurements in the spec.

**Charge-timing term (issue #1420).** The time discount alone prefers "export
PV now, charge later" at one export price, by `(cycle_cost + p_exp) × (d^t1 − d^t2)`
per kWh. The late charge then rests on forecast PV. `c_obj[ec[t]] += κ × (1 − d^t)`
with `κ = 1.1 × (cycle_cost + max net export price)` cancels it, so the battery
fills before PV is exported. Real export-price differences still decide.
`score_plan` mirrors it as `PlanCostBreakdown.charge_timing_bias` (score only)
through `cost_helpers.charge_timing_rate` / `charge_timing_cost`. Do not move
the term to `ge` or `m`: a zero export price would leave the cycle-cost
discount unopposed. The term applies **only in slots with PV above the house
load** (`cost_helpers.pv_above_house_load_kwh`, issue #1439). On a slot
without PV surplus it is a plain cost on a grid charge and removed profitable
winter night charges in 7.1.0. Never apply it to every `ec[t]` again.

**Never reintroduce a per-slot terminal premium (issues #1118, #1138).** The
old term was `max(0, R − p_imp[t])` on discharge (#638/#655) with a charge
credit further capped by `p_exp[t]/η_chg` (#694) and a deferred-export
correction (#592). Per-slot premiums do not cancel across an in-horizon cycle:
they penalised a profitable evening/night cycle and, without the #694 cap,
paid a bonus for grid-charging to export at the peak. No per-slot shape can fix
both. Any change to this term needs a rolling-horizon, cash-only simulation
against a perfect-foresight benchmark (see #1138's PR), not a single solve that
values end energy at `R` (circular).

The same principle applies to any valuation that affects the LP's decisions:
if `cost_function.py` includes it in `score`, the MILP's `c_obj` must include
it too. Post-hoc adjustments are for diagnostics only.

**Both sides must match (issues #657, #1138):** `cost_function.py`'s
`score_plan()` once kept a stale flat formula after the MILP moved to per-slot
premiums (#657). Since #1138 both compute the term through
`cost_helpers.terminal_soc_value()`, and
`test_milp_terminal_soc_matches_score_plan_with_varying_prices` checks the two
against each other with varying (non-flat) prices. Conversion efficiency is
priced once through physical grid flows; compatibility loss fields remain zero.
Always grep both files together when touching any pricing term.

---

## EV Charge-Past-Target Valuation (issue #630)

When `allow_charge_past_target_soc` is enabled and the EV has reached its
target SoC but is below 100 %, surplus PV diverted to the EV is priced at
`EVConfig.future_value_per_kwh` — the avoided cost of importing that same
energy later:

```
future_value_per_kwh = confidence_factor * mean(import_price[t] for t in next 24h of slots)
```

Computed by `ev_future_charge_value_per_kwh()` in `planner/candidate_selector.py`
(the house battery's terminal SoC uses a similar avoided-cost value, `V`), and
wired into
`EVConfig` per-EV in `_build_ev_configs_for_milp()` (`planner/engine_core.py`).
`confidence_factor` defaults to 0.9 and is configurable per EV via
`hsem_ev_past_target_confidence_factor` / `hsem_ev_second_past_target_confidence_factor`.
When no future price data is available, the MILP falls back to a tiny fixed
tiebreaker (0.0001/kWh AC) in `milp_optimizer.py`. Never hardcode a
replacement constant here — always source it from `ev_future_charge_value_per_kwh()`.

## EV Battery-First Surplus Priority (issue #775)

When the EV is at/above its target SoC (charge-past-target mode), surplus PV
must fill the **house battery first**; the EV only absorbs what the battery
cannot take. Without this, the EV's speculative avoided-future-import value
(issue #630) outranks the battery's concrete charge credit, and the EV and
battery oscillate for the same surplus across replans.

Two mechanisms enforce this (both in `planner/milp/`):

1. **Shared surplus-budget constraint** (`_ev_constraints.py`): one row per
   slot, emitted once by the first charge-past-target EV:
   `ec[t] + Σ ev_c[t]/η_charger ≤ surplus_remaining[t]`. The battery
   (`ec`) and every charge-past-target EV share the slot's PV surplus budget,
   so the EV can only use what the battery leaves. Pre-deadline (below-target)
   EVs are excluded — they keep their deadline benefit.

   `surplus_remaining[t]` is `max(0, pv[t] − base_load[t])` scaled by
   `remaining_slot_fraction(available_slot_hours[t], slot_hours)` — the surplus
   the slot still has to deliver (issue #1012). The full-width forecast energy
   must never bound a partly elapsed live slot: `_ev_power_writeout.py` derives
   the charger command by dividing that slot's energy by the hours that
   _remain_, so an un-pro-rated bound admits a command of
   `full_slot_surplus / remaining_hours` and the excess comes from the battery
   or the grid. The same applies to the per-EV surplus-only row.

2. **Objective benefit cap** (`_objective.py`): the EV's per-kWh
   charge-past-target benefit is capped at the battery's charge credit
   (`abs(c_obj[ec_off + t])`) when the battery can absorb the full slot
   surplus. The battery's per-slot absorption is
   `min(max_charge_per_slot, usable_kwh − current_kwh)`; when that is ≥ the
   slot's PV surplus, the EV's (speculative) benefit is capped at the
   battery's (concrete) charge credit so the battery wins. When the battery
   cannot absorb the full surplus (tiny battery, or battery nearly full), the
   EV keeps its full benefit for the remainder.

`_build_objective` now receives `current_kwh`, `pv_avail`, and `base_load`
(alongside the existing `usable_kwh` / `max_charge_per_slot`) to evaluate the
per-slot absorption signal. The constraint row count `ev_battery_first_rows`
is `sum(1 for ev in active_evs if ev.charge_past_target) * m` and is included
in `ev_total_rows`.

EV charger watts must remain coherent with the accepted slot's EV energy,
grid flow, net load, and cost fields. PR #783 removed the old
`coordinator.py::_freeze_ev_charger_power_for_current_slot` mechanism because
it restored stale watts **in isolation**, after replanning, independent of
whatever the freshly accepted plan's energy/grid-flow/cost fields said —
a command could get resurrected for a charge whose energy was no longer
reserved. **Issue #957 reintroduced a current-slot hold in a different,
narrower form that does not repeat that mistake** — see
"Current-Slot EV Power Hold (Issue #957)" below. The key difference: the
new hold runs **once, after candidate selection**, mutates only the
display/command wattage field (never energy, grid-flow, or cost), and
clears itself immediately the instant the accepted plan retracts the
charge — it never restores a value the current plan has disowned. If
touching either mechanism again, read both write-ups before assuming one
supersedes or duplicates the other.

## Current-Slot EV Power Hold (Issue #957)

`_compute_ev_charger_power` (baseline path, `planner/engine_ev.py`) and the
MILP write-out (`planner/milp/_ev_power_writeout.py`) both derive the
_current_ slot's target power as allocated-energy ÷ remaining-slot-time,
re-derived from the live clock on every solve. In the steady, capacity-bound
case both terms shrink together and the ratio is a stable constant — but
because the coordinator re-solves far more often than once per slot
(sometimes under a second apart), rounding on an already-small energy
numerator dominates as remaining time collapses toward its floor, and the
ratio degenerates into "run at rated power to deliver a trickle in a
fraction of a second". That degenerate value can then stay published past
the slot's actual end, spiking to rated power then dropping straight to 0 W
at the next boundary and stopping the charger mid-session. Confirmed against
`logs/20260909_133056` where the **MILP write-out** (not the baseline path)
was the winning candidate producing exactly this pattern — the bug is not
baseline-only, so the fix must not be either.

`_hold_current_slot_ev_power()` (`planner/engine_ev.py`) fixes this by
running **once, after candidate selection**, directly on `winner.slots` —
agnostic to which internal path produced the raw value, since it operates
on whichever candidate actually won. It only mutates the display/command
wattage field, never energy, grid-flow, or cost, so `winner.cost ==
final_output.cost` is untouched. Semantics: the first time the current slot
is seen as current, or the first time its allocation goes from zero to
non-zero (a session starting mid-slot, or a genuine re-rank that newly
selects it), the freshly computed rate is captured once and held; every
subsequent solve within the same slot republishes that held rate verbatim,
discarding whatever the fresh (potentially degenerate) recomputation
produced. The instant the current slot's allocation is retracted to zero,
the hold clears and zero publishes immediately — never a stale non-zero
value.

The hold state (`ev_held_slot_start` / `ev_held_power_w`, plus
`ev_second_*`) is threaded through `PlannerInput` → `PlannerOutput` and
persisted by the coordinator (`coordinator_planner_phase.py`) across solves,
mirroring the existing `_last_plan_ev_*` cross-cycle state pattern — the
engine itself stays a pure function of its input. It must also be added to
`coordinator_cycle.py::_capture_accepted_plan_state`'s snapshot/restore list
alongside `_ev_charging_plan`, or a stale/cancelled cycle can roll back the
EV plan while leaving the hold pointing at energy that plan no longer
reserves — the exact class of bug PR #783 fixed, reintroduced through a
different door.

This is orthogonal to the phase-mode hysteresis / amp deadband / slot-tail stop
suppression in `coordinator_ev_command_stability.py` — that layer still runs
afterward as a defense-in-depth execution-layer smoother (see "EV charger
command stability" in `docs/planner-spec.md`), but with the current slot's rate now
stable by construction it typically has nothing left to damp for this class
of churn. Do not fix this class of bug there — see that section's own
docstring for why a deadband structurally cannot catch a spike-to-max or a
same-cycle large drop.

## Force Charge Must Run After the Load-Forecast Hold (Issue #1103)

`set_strict_storage_hold()` zeroes the EV command fields too, and on a managed
EV that becomes an enforced 0 A OCPP profile. Force-charge-now is a user
override, so it must always be applied **after** `apply_load_forecast_hold()`.
Use `coordinator_ev_overrides.apply_force_charge_overrides(...)`: it runs the
issue #900 disconnect auto-reset, then auto-full on a negative price
(`apply_negative_price_auto_full`, issue #1325), then the cheap-price charge
(`apply_cheap_price_charge`, issue #1324), then the minimum-SoC charge
(`apply_min_soc_charge`, issue #1323), then `apply_force_charge_now()`.
Any new current-slot EV override belongs in this entry point too, never before
the hold. A price-driven override must also check
`live.import_electricity_price_available`: the state collector stores `0.0`
for an unavailable price, so `live.import_electricity_price <= x` alone fires
on a missing sensor (issue #1325). An SoC-driven override reads
`live.ev_planning_soc_pct(is_second=...)`, the same SoC the planner uses. The entry point is called from both hold
sites:

- `coordinator_planner_phase.py` step 8d, after the 8c load-forecast hold and
  before 8e command stability.
- `coordinator_load_hold.py::_apply_load_forecast_safety_hold`, called from
  `coordinator_cycle.py::_async_run_update_cycle` on the non-planner hold path
  (the planner phase is skipped while `consumption_ok` is false). No plan is
  accepted there, so that path advances `_last_plan_ev_connected` /
  `_last_plan_ev_second_connected` itself to keep the disconnect reset working.

The override writes EV fields only through `write_ev_slot_commands()`, so
`batteries_charged_kwh` / `batteries_discharged_kwh` stay zero and the applier
still derives a primary-battery hold (0 W discharge cap). Never add EV-field
carve-outs to `set_strict_storage_hold()`. Ordering is the contract.

**EV-only fallback during the hold (issue #1106).** On the non-planner hold path
the order is: strict hold, then `planner/ev_fallback.py::build_ev_only_fallback_plan`
per enabled EV (grid-only, `slot_net_surplus_kwh = 0`, cheapest import slots via
`build_ev_charging_plan`), then force charge, then
`_apply_ev_command_stability()`, then the current slot's label follows the final
command. `estimate_unpriced_tail()` applies the issue #1002 missing-price rule to
coordinator slots, because they have no "price missing" flag (an unpublished
price reads `0.0`). `finalize_fallback_plan()` rebuilds the published plan from
the final commands and re-prices every slot as grid import, because
`rebuild_ev_plan_from_slots()` would credit PV surplus against an unknown house
load. Never credit PV surplus on this path.

## EV Pre-Deadline Target Cap (Issue #636 — Overcharge Fix)

In `milp_optimizer.py`, the EV deadline benefit coefficient (`-ev_penalty_cost`)
is applied to **every** kWh of `ev_c[t]` before the deadline. Without an
additional constraint, the LP sees a net positive benefit for charging all the
way to `capacity_kwh` — not just to `target_kwh`.

To fix this, a **hard upper-bound row** is added per EV (only when
`deadline_slot` is set, `target_kwh > initial_soc_kwh + 1e-9`, and
`charge_past_target` is **not** enabled):

```python
# Σ_{k≤D} ev_c[k] ≤ target_kwh - initial_soc_kwh
shortfall = ev.target_kwh - ev.initial_soc_kwh
for k in range(d + 1):
    A_ub[ev_row, ev_off + k] = 1.0
b_ub[ev_row] = shortfall
```

- This is **separate** from the existing `ev_soc_rows` capacity constraint
  (which caps at `capacity_kwh - initial_soc_kwh` — the physical ceiling).
- This must **never** apply to `charge_past_target=True` EVs — that mode
  intentionally allows charging beyond `target_kwh` via its own surplus-only
  mechanism.
- The row count variable `ev_target_rows` (1 per eligible EV) is included
  in `ev_total_rows` alongside `ev_soc_rows`, `ev_deadline_rows`,
  `ev_post_deadline_rows`, and `ev_surplus_rows`.

## EV Pre-Deadline Benefit / Charge-Past-Target Mutual Exclusivity (Issue #643)

In `milp_optimizer.py`, the pre-deadline benefit block and the
charge-past-target benefit block both add benefit coefficients to the same
`ev_c[t]` LP variable. Today `engine_core.py`'s `_build_ev_configs_for_milp()`
sets `EVConfig` fields such that they are never both true in practice, but
`milp_optimizer.py` itself does not enforce this. If any future caller or test
constructs an `EVConfig` where both are true, the two benefit blocks would
stack, double-counting the reward on the same variable.

**Invariant**: The LP construction must guard the pre-deadline benefit block
with `and not ev.charge_past_target`, mirroring the existing
post-deadline zero-charge and target-cap constraint guards. This makes the
LP itself robust regardless of what any caller does.

- The guard is a one-line addition to the outer condition of the pre-deadline
  benefit block (search for `ev_penalty_cost = max(p_imp_max, 0.1) *
max(energy_needed, 1.0) * 10.0`).
- This follows the exact same pattern already used by the post-deadline
  zero-charge constraint and the target-cap constraint in the same file.

---

## Discharge Concentration — Per-Day Budget Pools

`concentrate_discharge_on_expensive_slots` groups discharge slots by calendar day
and gives each day its own independent `usable_kwh` budget. Do NOT revert to
a single global pool — the battery is recharged by solar between discharge
windows on different days, so day N+1 must not compete with day N.

```python
by_day: dict[date, list[PlannedSlot]] = defaultdict(list)
for s in discharge_slots:
    by_day[as_tz(s.start, now.tzinfo).date()].append(s)
```

**Three materiality thresholds, three jobs (issue #1199).** Do not mix them:

- `milp/_write_results._MIN_ACTION_KWH` (1e-4) filters **raw LP values**
  before they are labelled and rounded.
- `utils/recommendations.MATERIAL_ENERGY_KWH` (1e-9) is the one threshold for
  **published** slot energy in every planner pass that decides a label
  (`simulate_soc` guards, the concentration reservation, the self-consistency
  gate). The smallest published value, 0.001 kWh, is a solved decision.
- `utils/units.is_material_planned_energy_kwh` (> 0.001) is the **applier's**
  hold heuristic (#797). Never relabel a planned slot with it.

Concentration reserved LP slots with the applier's threshold, so a slot with
exactly 0.001 kWh was not reserved and, once another LP discharge on the same
calendar day had spent the day budget, became `batteries_wait_mode` with the
energy still on it (5.01 % SoC on a 5 % floor; needs an export spike on
tomorrow evening to spend that budget, which is why a day-0-only fixture does
not reproduce it). Regression: `tests/planner/test_residual_discharge_label.py`.

---

## Huawei Solar Entity Wiring

When adding a new sensor/entity from the inverter:

1. `const.py` — add config key constant
2. `flows/huawei_solar.py` — add to config flow step
3. `translations/en.json` — add to both `config` and `options` `huawei_solar` steps
4. `models/sensor_config.py` — add field
5. `custom_sensors/config_reader.py` — read from config entry
6. `custom_sensors/state_collector.py` — collect live HA state
7. `models/live_state.py` — add to live state model
8. `coordinator.py` — wire into coordinator

Never hardcode entity IDs — always use `sensornames.py` constants.
Always check `docs/huawei_entities.md` before looking elsewhere.

HSEM's own entity IDs come from the `utils/sensornames/*` `get_*_entity_id()`
helpers (every entity sets `self.entity_id` from one), and most end in
`_sensor`. Docs and the bundled `dashboards/dashboard_en.yaml` must quote those
exact IDs: `tests/test_entity_id_references.py` fails on any `hsem_` ID no
helper produces. Before it existed, ~100 doc references and one dashboard tile
had drifted (e.g. `sensor.hsem_plan_explanation` for `…_sensor`). Note one
outlier: the plan-vs-actual sensor is `sensor.daily_plan_vs_actual`, with no
`hsem_` prefix.

### LUNA2000 vs. EMMA working-mode options (PR #1098, related #408)

- `WorkingModes` values are HSEM _intents_ (the LUNA2000 option strings).
  EMMA's select uses `time_of_use` / `maximum_self_consumption` instead.
- **Writes:** resolve the intent against the configured select's advertised
  `options` with `utils/workingmodes.py::resolve_working_mode_option()`
  (options read via `applier_state_readers._read_select_options()`). No
  matching option → a `FAILED` `ApplyResult` is recorded (surfaced by the
  applier status sensor), never a silent skip.
- **Comparisons:** never compare `live.huawei_batteries_working_mode` to a
  `WorkingModes` value directly — wrap it in `canonical_working_mode()`
  first (applier idempotency guard and
  `primary_grid_charge_is_known_disarmed()` both do). A raw comparison would
  treat EMMA's `time_of_use` as non-TOU.
- **TOU routing:** `applier_caps._tou_device_ids()` — when
  `hsem_huawei_solar_device_id_tou_controller` (EMMA) is set, TOU periods go
  only to that device (upstream `set_tou_periods` rejects battery devices
  when an EMMA exists); otherwise the legacy battery-device routing is kept.
- Forcible charge/discharge still targets battery devices — upstream
  `huawei_solar` keeps those services on the battery schema even with EMMA.
- **Export-limit routing (#1120):** `applier_power_control._export_limit_device_ids()`
  sends `set_maximum_feed_grid_power*` to the EMMA controller when it is set —
  with an EMMA, upstream registers those services against the EMMA only and
  rejects an inverter `device_id` (`wrong_device_type`).
- **No export-limit feedback on EMMA (#1120):** upstream creates the active
  power control sensor only when the primary device is not an EMMA, so
  `hsem_huawei_solar_inverter_active_power_control` is optional. A bare
  number is a power reading, not a limit (`_is_power_measurement()`); without
  usable feedback the limit is written via `async_write_and_verify(reader=None)`
  — accepted → `UNVERIFIED` (battery writes proceed), every attempt errors →
  `FAILED` (still blocks them) — and latched on the sensor so it is only
  rewritten when the target changes.
- **Huawei Solar ≥ 2.1.6 required for EMMA watt limits (#1131):** older
  versions validate `set_maximum_feed_grid_power` against the inverter-only
  `P_MAX` register, so every EMMA watt write (negative-price 100 W floor, the
  configured export cap) fails with `P_max` `IllegalDataValueError`. Fixed
  upstream in wlcrs/huawei_solar#1439. HSEM keeps failing closed and logs a
  one-time update hint (`applier_power_control._warn_emma_p_max_once`); there
  is deliberately no HSEM-side 0 % workaround.

---

## Testing Rules

- Every bug fix requires a regression test.
- Every planner math change requires a unit test verifying the cost identity:
  `winner.total_cost == final_output.total_cost`
- Run `pytest tests/` before every PR.
- Run `./scripts/quality.sh lint` then `./scripts/quality.sh quality` before every commit.
- Use `pytest.approx()` for all float comparisons in tests.
- Fixtures cannot contain input combinations nobody thought of. When a planner
  bug reaches production, add the diagnostics dump to `tests/backtest/corpus/`
  as well as writing the unit regression test — see the backtest harness below.
- `scripts/` is not a package. A test of a script loads it with
  `tests/script_loader.py::load_script("<name>")`; do not copy the
  `importlib.util.spec_from_file_location` boilerplate into the test module.

---

## Planner Backtest Harness (issue #1037)

`tests/backtest/` replays recorded production cycles offline and checks them
against `docs/planner-spec.md`.

- `utils/planner_input_codec.py::planner_input_from_json` (wrapped by
  `tests/backtest/replay.py`) is the **inverse** of
  `utils/diagnostics.py::planner_input_to_dict`. Add or remove a
  `PlannerInput` field and the two must be grepped together — the corpus stops
  round-tripping when they disagree, which is what
  `ReplayReport.is_faithful` asserts.
- Datetime fields are discovered from `PlannerInput`'s own annotations, not
  hard-coded. Do not replace that with a literal list.
- `tests/backtest/invariants.py::check_invariants` returns violations, never
  raises, and delegates the label/energy contract to the shipped
  `plan_consistency.check_plan_self_consistency` so the harness cannot drift
  from the gate users run.
- Two things the checks must keep doing, both learned from real dumps:
  `time_passed`/`missing_input_entities` slots are never simulated and must be
  skipped for SoC and terminal-SoC checks (69 false positives on a 48 h
  afternoon dump otherwise), and the no-action comparison uses `score`, not
  `total_cost` — a correct plan can spend more money in-horizon and win by
  leaving the battery fuller.
- `tests/backtest/actuals.py` loads realized outcomes and aligns them to slots.
  Three rules it must keep: **missing stays `None`** (regret is a difference of
  costs, so a fabricated zero manufactures savings rather than cancelling);
  alignment goes through `datetime_utils.slot_key()` so a UTC export matches a
  `+02:00` plan and both folds of an autumn repeated hour stay distinct; and a
  slot-width mismatch **raises** rather than resampling.
- Accumulator→slot energy uses **step-function boundary sampling**
  (`slot_energy_from_readings`: value in force at slot end minus value in force
  at slot start), **not** `HistoryReader._compute_slot_deltas`. HA records a
  state only on change, so a flat meter has no rows; the ML routine discards
  zero slots and any slot whose predecessor had no reading — right for "what did
  the house consume", wrong for actuals, where it drops the first slot after
  every quiet stretch (import after an export afternoon, battery discharge
  after idle). Only `MAX_SLOT_KWH` is shared. Do not "DRY" this back onto the
  ML routine.
- Flat-vs-outage is decided **across all exported entities**: any slot
  overlapping a silence longer than `max_silence` (default 10 min) in the union
  of every entity's readings is unobserved. `unavailable`/`unknown` rows are kept
  as `None`, never dropped, so a last good value cannot bridge an outage. A
  sparse meter exported without a chatty heartbeat (house load) stays missing on
  its flat stretches, by design.
- Corpus discovery reads `*.json` and `*.jsonl` (an HA append log), from the
  committed dir plus `HSEM_BACKTEST_CORPUS`. `HSEM_BACKTEST_MAX_CYCLES`
  (default 25) caps cycles per file so a three-week log cannot blow the test
  timeout. Collection must be **time-pattern triggered**, not state-triggered:
  the working-mode sensor only changes when the recommendation changes, so
  state triggers skip exactly the stable stretches a baseline needs.
- **The dump's prices are not always the realized prices.** `price_points` holds
  what the planner _used_; beyond the ~13:00 day-ahead publication horizon that
  is the #1002 estimate (same hour, nearest earlier day), flagged by
  `data_quality.tomorrow_price_missing_hours` / `day2_price_missing_hours`.
  Never read a realized price off the cycle being scored.
- **HSEM adds no grid fee of its own on import** — it uses the price sensor's
  state directly (`const.py` has only `hsem_export_fee_per_kwh`, default 0.0).
  So the price sensor's recorded state _is_ the settled price, and exporting it
  makes realized cost computable for the whole recorder window with no matching
  dump. Verified on a real install: `import_electricity_price_state` equalled
  the plan slot's `import_price` exactly. `collect_actuals.sh --verify` proves
  it per install rather than assuming.
- **Stage 2b scores days (issue #1208):** `tests/backtest/scoring.py` +
  `scripts/backtest_score.py`, on top of the HA-free
  `planner/hindsight_oracle.py` (self-consumption baseline and a
  perfect-foresight MILP with hard limits only; shared with #1182). Rules it
  must keep:
  - **Compare only runs that start and end at the same stored energy.**
    `regret = realized − oracle(end ≥ realized end)`,
    `potential = baseline − oracle(end ≥ baseline end)`,
    `savings = potential − regret`, `capture = savings ÷ potential`
    (`None` below `MIN_POTENTIAL`, never clamped; it can be negative). A plain
    "baseline bill − real bill" is dominated by what each run leaves in the
    battery (14 kWh on a committed day).
  - **The oracle is a lower bound by construction:** the load is
    `grid_import − grid_export − battery_charged + battery_discharged` (EV
    included, as a fixed load), the end energy is the one the measured battery
    flows imply, and every limit is widened to what the realized day did. So
    the realized day is always feasible for the oracle. Do not tighten a limit
    below the realized flows.
  - The site limits come from a recorded `PlannerInput` of the **same**
    installation (`SiteLimits.from_planner_input`); the actuals carry none.
  - Missing actuals make the whole day `not scored`; never read them as zero.
- **Stage 2c attributes the regret (issue #1208):**
  `tests/backtest/attribution.py` + `scripts/backtest_attribute.py` replay a
  day slot by slot through the real planner, once on the recorded forecasts
  and once with realized prices/PV/house load substituted
  (`with_realized_forecasts`). `execution + forecast + planner = regret`, each
  run's regret taken against the oracle that ends at **that run's** stored
  energy. Rules:
  - Never compare the replays' raw costs: the run that buys the night has the
    higher bill and the lower regret.
  - A slot is planned from the first cycle whose **`now_iso`** is in it (dumps
    repeat one input between replans); under 50 % slot coverage the day is not
    attributed. Dumps from before 7.0.0 record no `time_zone`: pass `--tz`.
  - `execute_decision` is the applier model (forced modes move the planned
    energy, MSC modes follow the real load, held modes only take a surplus,
    the battery never serves the EV). Plan slot energies are battery-side:
    convert with the efficiencies before executing. Its error is reported as
    execution error, never hidden.
  - It needs a live corpus (a cycle per slot); the committed sample cannot run
    it. Tests build a synthetic hourly day instead.
- `hsem.log` is not a corpus — derived `[soc_sim]`/`[avg]`/`[pop]` traces, no
  `planner_input`.
- **Replays lift the MILP's 2 s solver time limit**: `planner_input_from_dict()`
  sets `PlannerInput.planner_solver_time_limit_s` to 60 s (issue #1309 replaced
  the `generous_solver_limit()` patch of `_SOLVER_TIME_LIMIT_S`). Real cycles take ~1.5 s idle; under
  load the same input returned a time-limited incumbent (143.61 vs 110.12) and
  failed `winner_not_worse_than_no_action` — a machine-load artefact. Never
  replay corpus cycles under the production limit, or CI turns flaky.
- **Time-limited incumbents vs passive (#1312):** `candidate_selector.py` makes
  a valid MILP the sole executable candidate, except when its solve stopped at
  the time limit and `passive` scores lower — then passive is published. Do not
  extend that comparison to optimal solves: the MILP's model is richer than
  `score_plan`, so a lower passive score is no evidence of a better plan.
- **The committed corpus grows by harvest**, not by hand:
  `scripts/backtest_update.sh` → `tests/backtest/harvest.py` commits a cycle only
  for a new `Situation` (winner, modes, SoC quartile, EV/negative-price/DST
  flags), slim (no `planner_output`), faithful, entity-free; caps 10/run, 50
  total. 340 real cycles held only 8 situations. Actuals are committed per
  complete day in `tests/backtest/actuals/`.
- **Adding or removing a `PlannerInput` field breaks the corpus tests on
  purpose.** Fix with `python3 scripts/backtest_harvest.py --refresh-corpus`
  and commit the result in the same PR. It fills new fields with their defaults
  and lists them; a default is right only when it means "the feature did not
  exist yet". `time_zone` (#1169) was the exception — set by hand.

---

## Logging

- Use `HSEM_LOGGER` from `utils/logger.py` for all planner output.
- Never use `logging.getLogger(__name__)` directly in planner files.
- `HSEM_LOGGER.propagate = False` keeps output out of `home-assistant.log`.
- Non-verbose mode keeps `INFO` enabled so availability and recovery transitions are never suppressed; only `DEBUG` requires verbose logging.
- `EntityAvailabilityTracker` logs each configured input's first unavailable state and recovery once, pruning history when an entity is removed from configuration.
- Log to `hsem.log` (10 MB × 5 files rotating) in HA config dir.
- **Never call `HSEM_LOGGER.debug()`/`.info()`/`.warning()` directly from pure-Python
  planner/utils modules that can run synchronously inside the coordinator's async
  update cycle** (e.g. `planner/*.py`, `utils/solar_corrector.py`,
  `utils/dynamic_floor.py`, `utils/capacity_learner.py`). The `RotatingFileHandler`
  performs blocking `open()`/`write()` calls that trigger Home Assistant's
  "Detected blocking call to open" warning when invoked from the event loop.
  Always use `log_planner(level, msg, *args)` instead — it offloads file I/O to a
  thread-pool executor when a running event loop is detected, falling back to a
  direct call only when no loop is present (tests, early init). See issue #632.
- **Never pass a log-level string to an `HSEM_LOGGER` / `_LOGGER` method** (issue
  #1114). `_LOGGER.debug("msg", "warning")` is not a warning: `HSEM_LOGGER` is a plain
  `logging.Logger`, so `"warning"` becomes a `%`-format argument. The record is always
  DEBUG (dropped with verbose off) and formatting raises `TypeError: not all arguments
converted` with verbose on, so the message is lost either way. Call the matching
  method (`_LOGGER.warning(...)`, `_LOGGER.error(...)`). Only `async_log(level, ...)` /
  `log_planner(level, ...)` take the level as an argument, and it is always the
  _first_ one. `tests/test_logging_call_levels.py` AST-scans the package and fails on
  any `*logger.<level>(...)` call with a level-string positional argument.
- Use `%` placeholders and no trailing period in log messages; never f-strings.
- **Per-cycle conditions** (unconfigured write entity, degraded-mode write block) use
  `log_latched_warning(owner, key, active, msg, *args)` from `utils/logger.py`: WARNING on
  the first active cycle, DEBUG on repeats, and the latch re-arms when the condition
  clears. Call it on every pass (with `active=False` when the condition does not hold)
  so the re-arm happens. The latch lives on the owning entity (`_hsem_warning_latch`).
  The applier's verified-write aborts log at ERROR via `_log_write_failed()` in
  `custom_sensors/applier.py`.

---

## MILP Energy Flow Source-of-Truth Rule (issue #637)

`solve_milp()` writes **every** per-slot energy flow field
(`batteries_charged_kwh`, `batteries_discharged_kwh`, `grid_import_kwh`,
`grid_export_kwh`) from a **single merged write-out pass** that first
resolves degenerate LP vertices (simultaneous charge+discharge) and then
derives grid import/export from the slot's energy balance equation using
the **same resolved** ec/ed values. There is no second pass that reads
raw LP arrays independently.

- `simulate_soc()` accepts an optional `milp_prepopulated=True` parameter.
  When `True`, it preserves the LP's pre-populated energy flow values
  verbatim — it does **not** re-derive discharge from the recommendation
  label and `net_demand`.
- The candidate selector passes `milp_prepopulated=True` for MILP
  candidates (detected by `candidate.name == CANDIDATE_MILP`).
- Non-MILP candidates (no_action, passive, etc.) use the default
  `milp_prepopulated=False` and continue with the existing greedy
  derivation — their behaviour is unchanged.

**Do NOT** add any post-processing step that silently overwrites the
LP-derived per-slot energy flows (`batteries_discharged_kwh`,
`grid_import_kwh`, `grid_export_kwh`) on MILP-sourced slots.
If a step needs to adjust these values, it must be part of the LP
formulation itself, not a downstream patch.

### Degenerate-Vertex Consistency Rule (issue #659, #662)

When the LP write-out path resolves a degenerate/ambiguous solution (the
mutex / "Bug J" simultaneous charge+discharge resolution), **every**
downstream field derived from that slot's energy flow — charge, discharge,
grid import, grid export — must come from the **same resolved decision**
and must be written in the same loop iteration.

**Never** re-read from raw, pre-resolution LP arrays (`ed_sol`,
`gi_sol`, `ge_sol`) in a separate pass. The raw LP values were
computed under the original (possibly now-invalid) ec/ed combination and
will not satisfy the energy balance once ec/ed are adjusted.

**Headroom-based net preservation (issue #662)**: When collapsing a
degenerate vertex, validate the net residual (ec - ed) against the
**actual resolved SoC headroom** at that slot in chronological order.
Maintain a running resolved SoC (`running_soc`) initialised to
`current_kwh` and updated by `resolved_charge - resolved_discharge`
after every slot. For a net-charge candidate (`net > 0`), clamp to
`min(net, usable_kwh - running_soc)`; for a net-discharge candidate
(`net < 0`), clamp to `min(-net, running_soc)`. If the clamped value
is <= `_MIN_ACTION_KWH`, zero both ec and ed — the vertex is solver
noise with no meaningful headroom.

**Warning**: The `net_charge_profit` expression
(`p_imp * (eta_dis - 1/eta_chg) - 2*cycle_cost`) is structurally
**always** <= 0 for any realistic `discharge_eff <= 1 <= 1/charge_eff`
and `cycle_cost_per_kwh >= 0`. It must **never** be used as a
discriminating signal for degenerate-vertex resolution — it cannot
distinguish a genuine economic signal from solver noise. Likewise,
the LP's `s_max_pen[t]` / `s_min_pen[t]` penalty variables are a
**per-slot, hard-bound-violation** signal, not a horizon-wide degeneracy
signal — they miss degenerate vertices where SoC is merely _near_
(not at) a bound, and must not be used for this resolution.

---

## Phase-Aware Power Formulas (issue #640)

Any future power/current-based formula in the planner that converts amps
to kWh/slot **must** be phase-aware. The hardcoded `3.0` multiplier was
replaced by `main_fuse_phases` (1 or 3) in:

- `milp_optimizer.py` — `solve_milp()` fuse constraint formula
- `engine_core.py` — post-hoc main fuse violation check

The canonical formula is:

```text
max_kwh = amps * 230 * phases / 1000 * (interval_minutes / 60)
```

Do **not** reintroduce a hardcoded `3.0` in new formulas that involve
phase-dependent power calculations.

---

## Per-EV Output Fields Must Come From Per-EV Data (issue #646/#655)

**Canonical rule**: per-EV output fields (`ev_charger_calculated_power`,
`ev_second_charger_calculated_power`) **must always** be derived from
per-EV data — never recompute a per-EV field from a combined/summed-across-
all-EVs total.

The slot energy fields (`ev_planned_load_kwh`, `ev_accounted_load_kwh`,
`ev_total_planned_load_kwh`) are the **sum** across both EVs (accumulated
via `combined_ev_inj` / `combined_ev_raw`). Using any of these to derive
a per-EV power value would write the combined total into a single EV's
field, corrupting the other EV's allocation.

Each EV's power must be computed from that EV's own `EVChargingPlan`
(`_compute_ev_charger_power()`) or directly by the MILP's per-EV power
computation. The post-candidate minimum-power floor check must use
each EV's own `charger_min_power_w` — never `max(min1, min2)`.

## EV Field Routing By Identity, Not List Position (issue #655)

In `milp_optimizer.py`'s EV power write-out loop and in
`engine_core.py`'s session-charge-power assignment, EV identity is
**always** determined by `EVConfig.is_second` — **never** by list
position (`ev_idx == 0`) in the `active_evs` list.

When the primary EV is disabled, `active_evs[0]` **is** the second EV.
Position-based routing (`ev_idx == 0 → ev_charger_calculated_power`) would
incorrectly write the second EV's power into the primary field.

- `EVConfig.is_second: bool` — set by `_build_ev_configs_for_milp()`
  based on which `PlannerInput` fields the config came from
  (primary vs. `ev_second_*`).
- MILP write-out: `if ev.is_second: write to ev_second_charger_calculated_power`
- Session power: iterates `configs` and routes by `cfg.is_second`

---

## MILP Solar Export Priority (issue #694)

The MILP objective function naturally prioritises exporting solar surplus
during expensive hours over charging the battery, because:

- Export revenue: `-p_exp[t]` — negative coefficient = profit, large
  when prices are high.
- Battery charge opportunity cost is physical: stored charge draws
  `ec/charge_efficiency` AC or consumes otherwise-exportable PV.

The LP is a global optimiser — it sees all future slots and will defer
battery charging to cheap slots when future solar is sufficient.

**When the LP may charge during expensive hours:** only when future cheap
slots lack enough solar surplus to fill the battery before it is needed
(e.g., a discharge window starts before cheap solar arrives). In that
case the LP correctly prioritises meeting the discharge commitment over
export revenue.

**Regression tests** in `tests/planner/test_milp_optimizer.py`:

- `test_milp_exports_solar_in_expensive_slots_charges_in_cheap` —
  basic 4-slot setup from the acceptance criteria.
- `test_milp_exports_solar_when_future_cheap_solar_sufficient` —
  battery starts partially full, replacement price active.
- `test_milp_charges_early_only_when_future_solar_insufficient` —
  verifies the LP only charges early when necessary.
- `test_milp_solar_export_with_house_load_and_replacement_price` —
  realistic scenario with house load and terminal-SoC incentive.

---

## EV Power Entity Unit Normalisation (issue #592)

HSEM expects every EV charger power entity in **Watts**. Users frequently
point HSEM at template sensors that emit kW (e.g. `3.6` instead of
`3600`), which silently disabled the EV discharge guard (the 3.6 kW
session looked like 3.6 W).

`state_collector._read_ev_power_w()` is the single read path for both
chargers' power entities:

- `unit_of_measurement='kW'` → value × 1000.
- value > 100 kW while charging → implausible, treated as unreadable.
- 0 < value < 50 W while charging (no kW unit) → suspiciously low; the
  value is kept but a warning is logged telling the user to fix the
  template or set `unit_of_measurement='kW'`.

Never read `cfg.ev.power_entity` / `cfg.ev_second.power_entity` through
the generic `_read(..., "float")` path — always use `_read_ev_power_w`.

---

## Live Injection Must Preserve Sub-Window Averages (issue #592)

`engine_population._inject_live_data_into_current_slot` overwrites the
current slot's `avg_house_consumption_kwh` with the live reading, but
must **not** touch `avg_house_consumption_1d/3d/7d/14d_kwh`. The EV
discharge-cap fallback in `applier.async_apply_battery_settings` picks
the _minimum_ of those windows to recover a clean house baseline; the
live-injected value can still be inflated by unmeasured EV load, so
overwriting the sub-windows destroys the fallback and lets polluted v5
history inflate the hardware discharge cap.

---

## Deferred-Export Charge Premium (issue #592) — removed in #1138

The #694 charge-credit cap and the #592 deferred-export correction
(`cost_helpers.compute_charge_premium`, `deferred_export_price_by_slot`, the
`CostWeights.battery_usable_capacity_kwh` / `max_charge_per_slot_kwh` fields)
are gone. They patched the per-slot terminal premiums, which were not
cycle-neutral (issue #1118). With one end value `V` on net stored energy,
charging from PV now and exporting now while a later surplus refills the
battery end at the same `E_end`, so the LP picks the cheaper path on cash
alone. The behaviour the old helpers existed for is still pinned by
`test_milp_defers_charging_to_cheap_slots_when_future_pv_exceeds_headroom`,
`test_milp_charges_now_when_no_future_surplus_exceeds_headroom` and the #694
tests in `tests/planner/test_milp_optimizer.py`, all unchanged.

**Guard tests for the terminal term** live in
`tests/planner/test_terminal_soc_grid_cycles.py` (#1118's fixtures, with
`V` from `terminal_end_value`) and
`tests/planner/test_terminal_soc_cycle_neutral.py` (neutrality of the MILP
coefficients and `score_plan`, both sides of `V`'s `min`). The profitable
2.06 / 1.644 evening/night cycle that #1118 left as a strict xfail now passes.

**Dynamic-floor interaction (#1138).** A cash-correct reference plan no longer
buys at a cheap night when the next day's PV refills the battery anyway, so the
dynamic floor (#1140) sees a solar refill and keeps its bridge reserve instead
of releasing. `test_cheap_night_releases_the_floor_on_the_first_replan` now
uses a cloudy tomorrow. The PV-refill case was fixed in #1156: an affordable
grid refill now ends the bridge too (see the #1156 entry below).

---

## EV Discharge Cap Must Not Feed Back Into the Planner (issue #592, beta7)

The applier's EV discharge cap writes a small value (e.g. 321 W) to the
`maximum_discharging_power` number entity. Reading that entity back as
`battery_max_discharge_power_w` in `coordinator_builder.build_planner_input`
created a feedback loop: the entire planning horizon was limited to the EV
cap (`discharge=0.073 kWh` per 15-min slot) and the battery could never
cover evening house load.

Canonical rule: **planner inputs must reflect physical capability, not
commanded entity state.** Use
`coordinator_builder._resolve_max_discharge_power_w(live)` — it always
derives the max from the rated capacity via
`get_max_discharge_power()`; the live entity read-back is only a
degraded fallback when the rated capacity is unknown. (Beta8 gated the
substitution on `any_ev_charging`, but a single EV-status flicker let
the still-capped entity poison an off-schedule run — the substitution is
now unconditional.)

`get_max_discharge_power()` covers single- and two-stack S0/S1
capacities explicitly (5000–30000 Wh) and takes the nearest entry within
5 % of the reported value (issue #1360: a LUNA2000-7-E1 reports 6900 Wh,
not 7000 Wh, and the exact match sent it to the fallback); capacities
further from every entry log a warning and fall back to 2500 W rather
than failing silently (issue #723).

The rated-capacity value is bounded by the number entity's `max`
**attribute** (issue #1291): the Huawei Solar integration sets that range
from what the hardware reports, and Home Assistant rejects a write above
it. A 10 kWh battery limited to 4400 W got a rejected 5000 W write every
cycle, so the entity stayed on the last lower cap. The attribute is a
capability and the state is not, so they live in separate `LiveState`
fields (`huawei_batteries_max_discharge_power_limit_w` vs
`huawei_batteries_max_discharge_power_w`). Both the applier and the
planner input go through `utils.misc.resolve_max_discharge_power()`;
never call `get_max_discharge_power()` directly for a value that is
written or planned.

## EV Discharge Cap Is the Historical Baseline — Live Never Moves It (issue #592)

`applier.compute_ev_discharge_cap_w()` is the single place that computes
the cap. Two opposite failures proved the live reading must not move the
cap at all when history exists:

- **beta8 ratchet:** `min(live, history)` let CT-clamp/EV-sensor drift
  pull the cap 363→40 W over one night (the battery's own capped
  discharge shrinks the CT reading further — a self-poisoning input).
- **v6.2.0-beta1 swings:** `max(history, min(live, 3×history))` let
  ordinary house noise (cooking, heat pump) swing the cap 652→1968→928 W
  for 5+ hours, draining the battery before the 06:00 scheduled plan.

Rules:

- history available → cap = historical baseline, live is ignored
- no EV power sensor → minimum positive sub-window average
- no history → trust live

**SoC guard (v6.2.0-beta1):** after computing the cap, if
`battery_current_capacity_kwh <= current_required_battery_kwh` (the
planner's reserve until the next solar surplus), the cap is forced to
0 W — the battery is preserved for its schedule and the house load is
served from the grid until the battery recovers.

Regression tests: `tests/test_coordinator_builder.py`,
`tests/sensors/test_applier.py::TestComputeEvDischargeCapW`.

> **⚠️ DEPRECATION NOTE (2026-08-25, issue #817):**
> Both "EV Discharge Cap" sections above describe `compute_ev_discharge_cap_w()`
> and the historical-baseline machinery. The `fix/797-ev-dispatch-authoritative-solar-aware`
> branch (issue #797) deletes this machinery outright — `force_max_discharge_power`
> becomes a permission gated on actual active/planned EV state, not a
> computed cap from live/readback values. **These two sections must be retired
> once #797 merges.** Until then they still accurately describe the current
> `main`-branch behaviour.

---

## Consumption Blend Peer-Median Clamp (issue #592, beta2)

The 1d/3d/7d/14d consumption blend has THREE layers, applied in order in
`slot_population.weighted_avg_consumption`:

1. `clamp_window_to_peer_median` — each window clamped to at most
   `max(3 × median of the other three, 0.15 kWh/h)`. Upward-only: a
   genuine consumption drop flows through immediately. Catches the
   stale-14d pollution pattern (three windows clean after a behavioural
   change, one long window still holding pre-change nights) that the IQR
   mask misses — with 4 points the median lands between the clusters and
   flags BOTH ends, zeroing the clean windows too.
2. `detect_outliers_iqr` weight redistribution (issue #301).
3. 7d/14d mutual caps + reliability scaling.

Never clamp the downward side — a real drop in house consumption must not
be inflated back up.

Regression tests: `tests/sensors/test_hourly_data_populator.py::TestPeerMedianClamp`.

---

## File Organization — By Responsibility, Not By Theme

## Price/Solcast Slot Matching — Floor to Source Interval, Not Hour (issue #720)

`hourly_data_populator/prices_solcast.py` matches sensor data points to
recommendation slots by timestamp. The original code truncated both sides
with `.replace(minute=0, second=0)`, which collapsed all four 15-min
price points of an hour onto one key — the last write won, and all
quarter-hour slots showed the same (hourly) price even when EDS published
96 distinct prices per day.

Canonical rule: **floor data points to the start of their enclosing
_source_ window** (`electricity_price_update_interval` for prices, 60 min
for Solcast) via `normalize_slot_start(dt, source_interval_minutes)`,
then match a slot when its start lies inside that source window
(`dt_key <= obj_start < dt_key + source_window`). This preserves both
fan-out directions:

- 15-min prices + 15-min slots → each point lands on exactly one slot
- 60-min prices + 15-min slots → the hourly point covers all four slots

Regression tests: `tests/test_15min_price_matching.py`.

**Stage 2 — planner input collapse (same issue):** even with population
fixed, `coordinator_builder.build_planner_input` deduplicated on
`(day_offset, hour)` and appended price points _inside_ that guard, so
only the first quarter of each hour survived (192 slots → 48 hourly
points), and `populate_prices` fanned the survivor back across the hour
via `align_hourly_prices`. Fix: `PricePoint` carries an optional
`slot_in_day`; price points are emitted per slot (consumption averages
and Solcast PV stay hour-deduplicated); `populate_prices` keys by
`(day_offset, slot_in_day)` with an hourly fallback when present.
Hour-granular callers (`slot_in_day=None`) are unaffected.

Regression tests: `tests/test_quarter_hourly_planner_input.py`.

**DST slot grid (issue #1160):** both slot grids (recommendations and
`TimeSeriesIndex`) come from `utils.datetime_utils.physical_slot_grid`,
which steps in UTC from local midnight: 92 × 15-min slots on the
spring-forward day, 100 on the fall-back day. Boundaries carry a fixed UTC
offset so they compare and subtract by physical instant (two datetimes that
share a `ZoneInfo` compare by wall clock and ignore `fold`). Use
`slot_position` for `(day_offset, slot_in_day)`; never derive
`slot_in_day` from `hour * 60 + minute`, and never build a grid with
`midnight + timedelta(...)`. Regression tests: `tests/test_dst_slot_grid.py`,
`tests/test_time_series_model.py::TestDstTransitions`.

**Past/live/future slot checks (issue #1167):** never order
`as_tz(slot.x, now.tzinfo)` against `now`. With the coordinator's `ZoneInfo`
`now` both sides share one `ZoneInfo`, so Python compares wall clock and
ignores `fold`, and in the fall-back hour the other occurrence's slots look
live/future (or past). Use `slot_contains(start, end, now)`,
`slot_is_future(end, now)`, `utc_key(a) <op> utc_key(b)`, or
`future_slot_indices` for LP alignment. `as_tz` stays fine for `.date()` /
`.hour` / `.month`. Guard test:
`tests/test_dst_slot_compare.py::test_no_as_tz_ordering_comparisons_remain`.

**Planner `now` carries the HA zone (issue #1169):** `now_iso` is a fixed
offset, so `run_planner` rebuilds `now` in `PlannerInput.time_zone`
(`_parse_now(now_iso, time_zone)`); `build_planner_input` fills it from
`now.tzinfo.key`. Before #1169 the planner's DST-day grid was 96 fixed-offset
slots, silently misaligned with the recommendation grid and the price keys.
Planner code therefore sees a `ZoneInfo` `now`: slot times (fixed offset)
vs `now` compare by instant, but `now` vs another `ZoneInfo` datetime
(deadlines, `now.replace(...)`) compares and subtracts by wall clock; use
`physical_elapsed` / `utc_key` there. DST tests that claim production
behaviour must go through `build_planner_input` → `run_planner`
(`tests/test_dst_planner_grid.py`).

---

## Avg Sensor Must Not Store Partial-Day Samples (issue #720 follow-up)

`HSEMAvgSensor._async_store_utility_meter_value` samples the daily
utility meter every 5 minutes. The meter resets at `hour_start` and
accumulates energy only during the `hour_start` → `hour_end` block
(the power sensor reports `unknown` outside that window). The original
code stored every sample under the current date, so a mid-day reading
recorded a **partial** day as if it were complete. For a new energy
sensor with limited history, partial days fill the rolling window and
inflate the forecast (reporter: 14.267 kWh sampled at 05:45 → ~4.7 kWh/h
forecast for a ~260 W house).

Canonical rule: **only persist the day's sample once the hour block is
complete** — `now.hour >= hour_end` for normal blocks; for the
overnight 23→00 block (`hour_end == 0`) any hour except 23 counts, and
post-midnight samples are attributed to the previous date.

Regression tests: `tests/test_avg_sensor_partial_day.py`.

---

## Avg Sensor Must Reject Negative/Non-Finite Utility-Meter Readings (issue #938)

`HSEMAvgSensor._async_store_utility_meter_value` and the `async_added_to_hass`
restore path never validated the tracked utility-meter's value before writing
it into `self._measurements`. A misconfigured net-consumption accounting mode
produced one negative reading; once persisted it became the sole "1d" sample
(the "1d" window holds only 1 entry) and kept `assess_load_forecast()`
(`coordinator_helpers.py`, ~line 436) fail-closed with
`reason="invalid_future_values"` — engaging `safety_hold` — even after the
source misconfiguration was corrected, because the window would not refresh
until that specific hour block completed again on a later day.

Canonical rule: **reject non-finite/negative readings before they ever reach
`self._measurements`**, both at write time (`_async_store_utility_meter_value`
— log a warning and skip storing, leaving any existing sample for that date
untouched) and at restore time (`async_added_to_hass` — drop bad entries out
of the restored `measurements` dict so a value persisted by a pre-fix version
is never replayed). A rejected sample leaves the sensor `unavailable` (never
a negative published average), so the very next completed block produces a
fresh valid sample instead of waiting out a multi-day window.

Regression tests: `tests/test_avg_sensor_negative_guard.py`.

---

## Avg Sensor Must Not Store Unobserved Blocks as Zero (issue #1101)

After HA downtime across an hour block, the daily utility meter fires its
overdue reset on restart (`last_reset` = restart time, value `0`). The old
clock-only `block_complete` check then stored `0.0` as a real sample. That
dragged the 1d/3d/7d/14d averages down for up to 14 days and broke the
missing-not-zero rule (#988/#1056).

Canonical rule: `block_observed(last_reset, unobserved, block_start, block_end)`
in `custom_sensors/block_observation.py` must be true before storing a sample.
Both of these must hold, within `BLOCK_RESET_TOLERANCE` (5 min):

- the tracked meter's `last_reset` attribute equals `block_start`
  (`measurement_date` @ `hour_start`, local tz)
- the sensor's **unobserved (downtime) intervals** overlap the block by at
  most the tolerance in total

The downtime check covers the case where the meter reset on time and HA then
crashed mid-block. A blocked sample is skipped with a debug log. Existing
measurements are never removed, and a genuine observed `0.0` is still stored.

**Issue #1110 — never use "session started before the block".** The first
#1101 fix did exactly that, and it discarded every block that a restart or
HSEM reload touched. That included restarts after the block but before the
5-min storage tick, and restarts lasting seconds. Reporter: 11.64 kWh (09-10)
and 2.15 kWh (17-18) metered with on-time resets, both skipped, and
`source_unavailable` for over 24 h. Downtime is measured instead:
`HSEMAvgSensor.extra_restore_state_data` persists `last_alive` + bounded
`unobserved` intervals (48 h, max 32). On `async_added_to_hass`,
`restore_unobserved()` adds `(last_alive, session_start)`. HA reads the
heartbeat on stop, on entity removal, and every 15 min, so a crash
overestimates the downtime by at most 15 min (fail-safe). No heartbeat
(upgrade, unreadable) means `[(epoch, session_start)]`, which is the old
strict rule.

The `Energy (Integral)` sensors are lifetime running totals and never reset.
Only the utility meter's per-block difference matters. Wiping the recorder DB
does not reset any of these sensors: they restore from
`.storage/core.restore_state` (see `docs/troubleshooting-guide.md` →
System recovery steps).

Regression tests: `tests/test_avg_sensor_unobserved_block.py`.

### Consumption backfill from long-term statistics (issue #1433)

A default recorder purges raw states after 10 days, so
`get_significant_states` can never return the 14 days the ML predictor needs.
Hourly long-term statistics are never purged. `ml/statistics_reader.py` reads
them (recorder executor) and is used in two places:

- `custom_sensors/consumption_backfill.py::async_consumption_profile()` builds
  `{(iso_date, hour): kWh}` from the hourly **mean** of the house power
  source, minus both EV chargers when the house power includes them. It
  mirrors the live path on purpose:

  - No unit conversion (`unit=None`): the live path reads raw states, so a
    converted backfill would put two scales in one window.
  - A charger hour without statistics is 0 W, but only from the charger's
    first statistics on (`_charger_known_from`, looks `CHARGER_LOOKBACK` = 90
    days before the window). Earlier hours are skipped: the car may have
    charged before the sensor existed. A charger with no statistics at all
    stops the backfill (info log, once).
  - The source comes from the config (`configured_house_power_entity`), not
    from `hass.states`, so start-up cannot pick the derived house load.
  - Nothing is read while the house source or a subtracted charger has no
    state with a unit (`_source_without_unit`, issue #1451). With no unit
    requested, `statistics_during_period` converts to the unit of the current
    state and returns the stored unit when there is no state, so a start-up
    read after a kW to W change is off by 1000. The empty result is not
    cached: the next update tries again. A test `hass` must give the sources
    a state with `unit_of_measurement`.
  - A failed read is caught, logged once and cached for the hour.
    `_async_handle_update` runs before `super().async_added_to_hass()`, so it
    must never raise.

  One read per config entry, cached for an hour.
  `HSEMAvgSensor._async_backfill_from_statistics()` fills only free places
  (`len(measurements) < average`), newest day first, never a date that has a
  measurement, and only days before `_backfill_before` (attribute
  `backfill_before`: the oldest of the first measured day, the day of the
  first run and `config_entry.created_at`, fixed once and restored; a test
  entry built from `MagicMock` needs a real `created_at`). Later gaps are blocks the #1101/#1110 guard
  rejected; their statistics cover part of the hour and must stay out.
  Backfilled dates live in `_backfilled` / the `backfilled_days` attribute.
  Tests that build a `MagicMock(spec=HSEMAvgSensor)` must set
  `_backfilled = set()`.

- `ml/history_cache.py::get_energy_history()`: when a full read is too short,
  `HistoryResult.partial` (the too-short raw samples) is extended with the
  hourly **sum** deltas for whole hours before the oldest raw sample, spread
  evenly over the slots (`hourly_energy_to_slots`). A failed statistics read
  is remembered for an hour (`_statistics_failed_at`). The share is published
  through `history_status.record_statistics_days()` as
  `ml_statistics_history_days`. The ML path subtracts no EV energy, raw or
  statistics. A statistics-only history has no raw `anchor`; it keeps
  `statistics_anchor` (end of the newest hour read) and a refresh reads only
  the hours after it through `_statistics_between()` (issue #1451). The daily
  full read is unchanged.

`tests/ml/conftest.py` makes `StatisticsReader.read_hourly_energy` return
nothing for every ML test; set `long_term_statistics.return_value` to give
the recorder statistics.

Tests: `tests/custom_sensors/test_consumption_backfill.py`,
`tests/ml/test_statistics_reader.py`,
`tests/ml/test_history_statistics_fallback.py`, and
`tests/ml/test_statistics_reader_recorder.py`, which runs a real recorder on
a temporary SQLite database (the fixture there shows how to start one
without `pytest-homeassistant-custom-component`).

### Missing hour blocks do not block the whole plan (issue #1110)

`populate_avg_house_consumption_from_snapshot()` returns a
`ConsumptionPopulation(ok, missing_hours, estimated_hours)`, never a bool. It
inspects all 24 hours. At most `MAX_ESTIMATED_LOAD_HOURS` (4) hours without
any value are filled by `estimate_missing_hours()`, which takes the per-window
**max** of the nearest measured hour on each side (circular day). That is
conservative, and never zero. More missing hours, an unregistered entity, or
unset/zero weights still fail closed (`source_unavailable`). The coordinator
mixin `coordinator_load_forecast.py` (extracted from `coordinator_cycle.py`)
publishes `data_quality.load_forecast_missing_hours` /
`load_forecast_estimated_hours` via `_published_data_quality()` (estimated
hours make `is_complete` false) and logs a `[load] No stored consumption
sample for hour block(s) …` warning once per change. Tests:
`tests/sensors/test_populator_bailouts.py::TestMissingHourEstimate`,
`tests/test_coordinator_load_forecast.py`.

---

## Recorder Footprint — Write on Change, Never Record Volatile Attributes (issue #1099)

HA's recorder inserts a `states` row **and** a new `state_attributes` row
whenever the state or _any_ attribute changes — including attributes listed
in `_unrecorded_attributes` (those are only stripped from the stored JSON).
The 96 `HSEMAvgSensor` instances used to write every 30 s poll with a fresh
`last_updated`, producing ~3,200 rows/day each for a value that changes about
once a day; `HSEMForecastAccuracySensor` recorded a ~9 KB
`_forecast_tracker_data` blob every cycle.

Canonical rules:

- **Write on change.** A sensor whose value changes rarely must skip
  `async_write_ha_state()` when the published values are unchanged (compare
  floats with an epsilon), and must only bump `last_updated` on a real write.
  `HSEMAvgSensor._async_handle_update` is the reference implementation.
- **Never record volatile timestamps or persistence blobs.** List
  `last_updated`-style timestamps and restore payloads
  (`_forecast_tracker_data`, `measurements`, …) in `_unrecorded_attributes`.
- **Restore does not need the recorder.** `RestoreEntity` stores the full
  state object in `.storage/core.restore_state`, independent of
  `_unrecorded_attributes`. Never justify recording an attribute with
  "it is needed for restore".
- **Do not poll** a sensor that already has a timer or state listener.
- **Record small scalars only.** Every coordinator sensor that publishes a
  list, dict, per-slot timestamp or restore blob lists it in
  `_unrecorded_attributes` (plan explanation, EV plans, EV SoC economics,
  EV current limit, solar confidence, forecast/prediction accuracy,
  savings, daily plan-vs-actual, financial, applier status, OCPP sessions).
  Sensors with dynamic attribute keys (OCPP status) and the working mode
  sensor use `MATCH_ALL`. Dashboards are unaffected: the plotly-graph
  `fn` filters read the live `hass.states[...].attributes`, never history.
  Shared sets live next to the primary sensor
  (`EV_PLAN_UNRECORDED_ATTRIBUTES`, `EV_SOC_ECONOMICS_UNRECORDED_ATTRIBUTES`)
  and are imported by the second-EV sensor.
- **`last_updated` has two meanings — keep them separate.** Sensor-owned
  timestamps (avg + power sensors) mean "published value last changed".
  The coordinator heartbeat (`CoordinatorData.last_updated`, shown on the
  working mode and next-update sensors and as the Last Updated sensor's
  state) means "last completed cycle" and must stay that way — it is the
  liveness signal. For value-change time use HA's native `last_changed`.

- **Bound every per-day history.** `FinancialTracker.daily_log` was never
  pruned and grew by one entry per day forever (also in the history file
  and all three financial sensors' `daily` attribute). It is now capped at
  `MAX_DAILY_LOG_DAYS = 366` (enough for `this_year`) on every rollover and
  in `from_dict`; the `daily` attribute publishes the newest
  `SENSOR_DAILY_DAYS = 90`. Tests:
  `tests/models/test_financial_tracker_retention.py`.

Regression tests: `tests/test_recorder_footprint.py`,
`tests/test_recorder_footprint_coordinator_sensors.py` (generic guard: the
recorded subset contains no list/dict/`_`-prefixed values and is < 2 KB).
User guidance: `docs/troubleshooting-guide.md` §8,
`docs/sensors-reference.md` §Recorder footprint.

---

## Solar-Charge Mislabel at Zero PV (issue #720 follow-up)

`apply_optimization_strategy` used `NEAR_ZERO_CONSUMPTION_THRESHOLD_KWH`
(0.1 kWh) to decide whether an unassigned summer slot should charge from
solar. A slot with a small positive house load (e.g. 0.08 kWh) and zero
PV would pass the `<= 0.1` check and get `BatteriesChargeSolar` even
though there was no PV surplus at all. The result was a grid-charging
slot masquerading as solar charging, which:

- Confused the `hourly_recommendations` output
- Caused the applier to write `MaximizeSelfConsumption` instead of
  `TimeOfUse` + charge TOU
- Made the plan look more fragmented than it actually was

**Canonical rule:** `BatteriesChargeSolar` is only assigned when there
is a genuine PV surplus (`estimated_net_consumption_kwh < 0`). A small
positive house load with zero PV must not be treated as a solar-charging
opportunity.

Regression tests: `tests/planner/test_zero_pv_solar_charge_mislabel.py`.

---

## Nordpool Price Format — raw_today/raw_tomorrow (issue #750)

`custom-components/nordpool` publishes `raw_today` / `raw_tomorrow`
attributes as `{"start": datetime, "end": datetime, "value": price}`.
HSEM's price populator (`custom_sensors/hourly_data_populator/prices_solcast.py`)
mapped those attributes as `{"k": "hour", "v": "price"}`, so every entry
was silently skipped and all planner slots got `import_price = 0.0`.

**Canonical rule:** the `data_sources` mapping for `raw_today` /
`raw_tomorrow` accepts both the legacy `hour`/`price` format and
the nordpool `start`/`value` format. The mapping is a list of
fallbacks — add new formats as additional `{"k": ..., "v": ...}`
entries rather than replacing existing ones.

Regression tests: `tests/test_15min_price_matching.py`
(`TestNordpoolRawFormat`).

**Observability rule:** when a configured price sensor yields zero matched
data points, the populator logs a `warning` naming the sensor. A
`debug` message is logged for Solcast sensors (PV forecast is optional).
This makes format mismatches visible instead of silently planning with
`import_price = 0.0` (issue #750).

---

## File Organization — By Responsibility, Not By Theme

AI agents naturally bucket related things together (e.g. "all planner inputs in one file").
This is an anti-pattern. **Organize files by responsibility — one file does one thing.**

What this means per layer:

- **`models/`**: One dataclass per file. Exception: tightly-coupled nested types that are
  never imported independently (e.g. `EVChargerConfig` lives in `sensor_config.py` because it
  only exists as a field of `SensorConfig`).
- **`planner/`**: One algorithm/strategy per file (already the case).
- **`utils/`**: One problem domain per file — a group of closely related functions
  (already the case with `prices.py`, `misc.py`, etc.).
- **`custom_sensors/`**: One sensor/coordinator per file.

Do **not** create files like `planner_inputs.py` (6 unrelated dataclasses) or
`planner_outputs.py` (7 unrelated dataclasses). Each dataclass is its own responsibility.

**Why**: Smaller, focused files give AI agents exactly the context they need.
Thematic bucketing loads irrelevant code into every prompt, reducing precision
and causing edit collisions between unrelated classes.

## EV Charger Power Must Be Slot-Stable (issue #738)

`ev_charger_calculated_power` and `ev_second_charger_calculated_power` are HSEM's
commands to the EV chargers. They must be published with matching EV energy,
grid import/export, net-load, cost, and EV-plan fields from the same accepted
snapshot. A replan may change the command, but production must never restore an
older watt value in isolation. Force-charge and negative-price Auto-Full use the
same coherent accounting path, respect aggregate fuse headroom, and suppress a
request when the corresponding EV is explicitly disconnected.

**Charger ceilings are whole-amp nameplates (issue #1112).** Turn a configured
`*_charger_power_kw` into a command ceiling only via
`utils/phase_power.charger_rated_power_w(kw * 1000, topology)`, never
`kw * 1000`. Raw 11.0 kW is 40 W under the 16 A three-phase nameplate, and
whole-amp flooring then publishes 15 A / 10 350 W. Used by the MILP EV config,
the heuristic `_build_and_inject_for_ev` (`phase_topology=`), the EV-only
fallback input, and `apply_current_ev_power_override` (force charge, Auto-Full).

---

## Wait Mode Self-Consumption with Reserve (issue #742)

`batteries_wait_mode` can now optionally allow normal household self-consumption
instead of keeping the battery strictly idle.

- Config key: `hsem_batteries_wait_mode_behavior`
- Values: `"strict"` (default) or `"self_consumption_with_reserve"`
- When set to `"self_consumption_with_reserve"`, the applier
  (`custom_components/hsem/custom_sensors/applier.py`) switches the inverter to
  `MaximizeSelfConsumption` and caps the discharge power so only surplus energy
  above the reserve can be used. Once the battery reaches the reserve, the
  applier falls back to strict TOU wait mode.
- PV surplus during wait-mode self-consumption is directed to charge the battery
  (`desired_excess = "charge"`), not exported to grid.
- **Discharge cap is an SoC-floor gate, not a rate cap (issue #942, fixed
  2026-09-08):** the original formula was `surplus_kwh / slot_hours`, spreading
  the reserved surplus evenly across the whole slot — this produced low,
  load-averaged wattages (e.g. 264–380 W) that ignored actual instantaneous
  house load, so a real load spike above that average pulled the extra power
  from the grid even though the battery still held usable surplus.
  `applier_caps._wait_mode_self_consumption_cap_w()` now returns the full
  rated/configured `max_discharge_power_w` whenever
  `battery_capacity_kwh > required_capacity_kwh` (material surplus), and `0`
  otherwise — a stop-discharge gate re-evaluated every apply cycle, not a
  slow-drain rate. Reserve protection and house-load support are thereby
  decoupled: the reserve stops discharge once reached, but never throttles
  discharge power while surplus remains. The EV-active cap
  (`_planned_ev_discharge_cap_w`) was deliberately left unchanged — it is a
  materially different formula (the planner's own solved per-slot discharge
  rate, clamped to per-EV ceilings) and reworking it to the same floor-gate
  model is tracked as a separate follow-up, not bundled into #942.
- EV-active slots keep their existing EV discharge cap logic; the wait-mode cap
  is not applied while an EV is charging.
- **Reserve source (issue #914):** the wait-mode reserve is `wait_mode_reserve_kwh`
  (`PlannerOutput`/`CoordinatorData.current_wait_mode_reserve`), computed by
  `calculate_required_battery_for_plan()` in `discharge_scheduler.py` from the
  _selected_ plan's own simulated SoC trajectory — how far it dips before its
  next actual solved charge — **not** `current_required_battery_kwh` (which
  is `calculate_required_battery_until_solar()`, unchanged, and still used
  for `apply_excess_export()` and the EV discharge-cap SoC guard). `None`
  means no reliable reserve could be derived; the applier then forces strict
  TOU wait instead of enabling self-consumption. See `docs/planner-spec.md`
  §"Wait-mode self-consumption reserve (issue #914)".
- **Never below the dynamic floor's reserve (issue #1200):** the trajectory
  reserve is ~0 while the dynamic floor holds the battery (flat trajectory), so
  `engine_core.run_planner` publishes
  `discharge_reserve.wait_mode_reserve_with_floor()` =
  `max(trajectory reserve, live slot's discharge_reserve_kwh)`. Both are kWh
  above the hardware floor, like the applier's `battery_current_capacity_kwh`,
  so the applier is unchanged. The #954 time decay is not applied to the
  floor's part. `None` stays `None`.
- **Published on the sensor (issue #1255):** the plan books no discharge on a
  wait slot, so its SoC estimate is flat while the battery self-consumes.
  `applier_caps.wait_mode_self_consumption_surplus_kwh()` is the one
  activation test (label, behaviour, reserve, held export, EV); the applier and
  the working-mode sensor's `wait_mode_self_consumption` attribute
  (`active`, `reserve_kwh`, `surplus_kwh`) both read it. Do not restate the
  test in either place.
- **Scan stops at the next discharge too, not just the next charge (issue
  #942 follow-up, fixed 2026-09-08):** the scan originally broke only on a
  genuine planned _charge_, so it accumulated through every future discharge
  slot up to that charge — often the plan's whole overnight total — and
  applied that sum as an immediate floor hours before it was needed. Since
  Wait-mode slots never discharge in the simulation (`soc_simulation.py`
  forces `discharge = 0.0` while `recommendation == BatteriesWaitMode`),
  this silently starved the #942 SoC-floor gate of any surplus for the
  entire Wait span (reserve ≈ current capacity), even though the fix had
  just landed. The loop now also breaks on `batteries_discharged_kwh > 1e-9`:
  the reserve protects only the plan's very next committed action (charge or
  discharge), trusting the next replan (interval tick, event-triggered, or
  the 10-second live-power monitor) to re-derive the reserve fresh from the
  then-current capacity before any later slot arrives.
- **Reserve-floor decision must run ahead of the plain hold check, not
  behind it (issue #954, fixed 2026-09-09):** a genuine `BatteriesWaitMode`
  slot always satisfies `_primary_battery_hold()` — `soc_simulation.py`
  forces `discharge = 0.0` for this recommendation, the same near-zero
  condition the hold check tests for. #949's reserve-floor gate was gated
  behind `not primary_battery_hold`, so it never actually overrode the
  hold's unconditional `0 W` default for a real Wait slot — it only ever
  ran in the test suite's synthetic non-held fixture (`_wait_rec()` used to
  set a material `batteries_discharged_kwh` specifically to dodge the hold
  check). Reproduced directly: battery at 100% SoC, reserve well below
  capacity, genuine held Wait slot → the applier still wrote `0 W`. Fixed
  by computing `wait_mode_reserve_active` (`recommendation ==
BatteriesWaitMode and not relevant_evs and not held_planned_export and
batteries_wait_mode_behavior == "self_consumption_with_reserve" and
wait_mode_reserve_kwh is not None`) and checking it _before_ the
  hold/EV/solar-charge-only branch in both the single cap-decision block
  and the `BatteriesWaitMode` match-statement case — so it applies
  regardless of hold status. `held_planned_export` and an active/planned EV
  still take priority, unchanged. This also removed the former second,
  independently-gated discharge-cap write block entirely (folded into the
  single cap decision), so the entity is now written at most once per apply
  cycle for every path, not just the hold/EV/solar-charge-only ones.
  `tests/test_batteries_wait_mode.py::_wait_rec()` now builds a genuinely
  held slot by default — the realistic case — with a separate inline
  override for the rarer unheld edge case.
- **Reserve must time-decay, not just stop at the next action (issue #956):**
  limiting the scan to the very next committed action (#950, above) was not
  enough — that one action can still be _far_ away and still lock up nearly
  the whole battery immediately. Reproduced directly: battery at 6.4 kWh, a
  discharge scheduled 5 hours away needing 5.9 kWh → reserve computed as
  `5.9 kWh` right now, leaving only `0.5 kWh` surplus for self-consumption
  for the entire 5-hour lead time — the exact symptom `tonnr` kept reporting
  even after #955. Fixed in `calculate_required_battery_for_plan()`
  (`planner/discharge_scheduler.py`) by tracking the `start` time of the
  slot that ends the scan and multiplying the full computed reserve by
  `max(0, min(1, 1 - hours_until_action / WAIT_MODE_RESERVE_DECAY_HOURS))`
  (`WAIT_MODE_RESERVE_DECAY_HOURS = 2.0`, an internal tuning constant, not
  user-configurable). At 0 hours away the action is fully protected; at or
  beyond 2 hours the reserve is 0. Applies uniformly to charge- and
  discharge-terminated scans; the "no action found anywhere in the horizon"
  case is unaffected (already naturally correct from min-tracking alone).
  `tests/planner/test_wait_mode_reserve_from_plan.py`'s existing scenarios
  were re-timed to sit inside the decay window so their original regression
  intent (no premature truncation at a small surplus; scan stops at the
  next action, not the cumulative overnight total) stays visible against a
  non-zero decayed value; `TestWaitModeReserveTimeDecay` covers the decay
  curve itself.

Files involved: `flows/batteries_wait_mode.py`, `config_flow.py`,
`options_flow.py`, `translations/en.json`, `const.py`,
`models/sensor_config.py`, `custom_sensors/config_reader.py`,
`custom_sensors/applier.py`, `planner/discharge_scheduler.py`,
`planner/engine_core.py`, `models/planner_output.py`,
`coordinator_planner_phase.py`, `coordinator_data.py`.

## GitHub Operations — `gh` CLI Is Available (Corrected 2026-08-30)

**The `gh` CLI IS installed and authenticated in the devcontainer** (`/usr/bin/gh`,
added via devcontainer features). The earlier "never use `gh`, MCP tools only" rule
was written when `gh` genuinely was absent; that premise no longer holds and the rule
has been inverted repo-wide (`AGENTS.md`, `CLAUDE.md`, `.github/copilot-instructions.md`,
`.claude/skills/hsem-pr-workflow/SKILL.md`).

**GitHub MCP tools are not present in every session.** Never assume they exist — check
first and fall back to `gh`, which is the reliable baseline. When both are available
either path is fine.

| Operation                      | `gh` command                                           | MCP tool (when available)       |
| ------------------------------ | ------------------------------------------------------ | ------------------------------- |
| Create a PR                    | `gh pr create --base main --title ... --body-file -`   | `create_pull_request`           |
| Update a PR (title/body)       | `gh pr edit <n> --title ... --body-file -`             | `update_pull_request`           |
| Read a PR / diff / comments    | `gh pr view <n> --json ...` / `gh pr diff <n>`         | `pull_request_read`             |
| Review a PR                    | `gh pr review <n>`                                     | `pull_request_review_write`     |
| Create / update / close issues | `gh issue create` / `gh issue edit` / `gh issue close` | `issue_write` / `issue_read`    |
| List / search issues & PRs     | `gh issue list` / `gh search issues`                   | `list_issues` / `search_issues` |
| Merge a PR                     | `gh pr merge <n>`                                      | `merge_pull_request`            |

**Multiline bodies must go through `--body-file`** (a path, or `-` with a piped
heredoc). Inlining a long markdown body as a shell argument invites quoting bugs.

**Prefer `rtk gh ...`** — RTK filters `gh` output and cuts 26-87 % of the tokens.

**Local `git` is unchanged** for `git add` / `git commit` / `git checkout` / `git push`
(the branch pushes over SSH to `origin` = `woopstar/hsem`).

## Fork Divergence — `Ambilights/hsem-ambilights` Is Not Back-Portable

The AGPL fork `Ambilights/hsem-ambilights` (v7.x) **diverged** from this repo at
commit `dd8db6ec` (2026-08-11). It is not a linear descendant, so its numbered
"fix" PRs cannot be cherry-picked onto `main` — they are layered on fork-only
architecture that does not exist here. Before re-attempting any port, remember:

| Fork PR          | Subject                                                     | Status for `main`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| ---------------- | ----------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| #2               | Complete standalone repository migration                    | **N/A** — fork-specific repo rename/metadata migration (manifest, ownership, CI workflows, release tooling). No planner or runtime code changes. Nothing to port.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| #3               | Update compatible dependencies for v7.0.2                   | **N/A** — fork-specific dependency bump (HA 2026.8.2, NumPy 2.5.2, Ruff 0.16.3). This repo manages its own dependencies independently via Dependabot.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| #5               | ENTSO-E published-price backup                              | **Feature**, not a fix; new provider. Not needed — no request. The orphaned `models/price_source.py` stub was removed in PR #783.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| #7               | Remove unused controls + embedded OCPP                      | **Removal** — explicitly rejected (upstream ships OCPP, schedules, charge-rate learner).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| #9 / #22         | PowMr site-attribution / control stability                  | **Feature** — `origin/main` has no PowMr/secondary-storage subsystem at all. N/A.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| #11              | ML history ↔ tracking time                                 | **Ported** (ML core + DST-fold `slot_key` prerequisite). The actual-price-interval half (`ActualPriceInterval`, `_compute_actual_charge_savings`) is deliberately out of scope.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| #13              | Bound terminal inventory at price boundary                  | Coupled to fork-only `future_value.py`/`_solver_execution.py`/`secondary_storage.py`/`price_forecast.py`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| #15              | Group export-reserve checkpoints                            | **Ported in PR #783** — `milp/_export_reserve.py` now exists here, and the run-grouping loop is exact. Supersedes the earlier "N/A".                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| #17              | Harden MILP bounds layout                                   | **Ported in PR #783** as `MilpBoundsBuilder` over a declared `MilpColumnLayout`: bounds are addressed by block name, and wrong offsets, overlaps, and unassigned columns all fail before the solve.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| #19              | Reject unavailable load + stale solves                      | **Ported in PR #783** (`292afe3f`, 2026-08-23) — a genuine, deliberate port that happened to land under different internal naming, not independently pre-existing code. `git log --oneline -S "_update_generation" -- custom_components/hsem/` shows `_update_generation` was introduced to `main` only in `292afe3f`; the intermediate branch commit implementing it is dated ~10 hours _after_ the fork's own PR #19 commit, ruling out the earlier "already complete... pre-existed" framing. Load fail-closed _and_ stale-solve rejection are both native: `_update_generation` is captured per cycle and re-checked mid-solve and before publication, with `_restore_accepted_plan_state` rollback. Do not look for the fork's `_forecast_authority_generation` name; the local equivalent uses different naming.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| #21              | Coalesce boundary price refreshes                           | **Mostly N/A; the one real gap fixed in PR #783.** This repo drives replans from a periodic interval timer, not slot-boundary timers, so there is no boundary to coalesce. Clearing the pending flag inside the update lock was already native. The portable remainder was retrying a _failed_ cycle when newer state is pending — previously the exception escaped and stranded `_event_update_pending`. Now bounded by `_MAX_FAILED_UPDATE_RETRIES`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| #23              | Stabilize storage economics                                 | **Mostly ported in PR #783** (`292afe3`, "harden planning safety, MILP bounds layout, and file limits"). The portable planner hunks (`cost_function.py`, `cost_types.py`, `engine_core.py`, `milp/_objective.py`, `milp/_diagnostics.py`, `utils/misc.py`) were extracted and landed. Fork-only files (`secondary_storage.py`, `future_value.py`, `secondary_storage_applier.py`, PowMr-coupled coordinator) are N/A. **Two real gaps were found and are now fixed**: issue #813 (price-availability gating in `FinancialTracker.accumulate()`, merged as PR #821) and issue #814 (EV `net_load` double-count when co-optimisation is active, merged as PR #820).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| #24              | Harden safety and economic accounting                       | **Mostly ported in PR #783** (`292afe3`, "harden planning safety, MILP bounds layout, and file limits"). The portable planner/tracking hunks (`financial_tracker.py`, `prediction_tracker.py`, planner files, tests) were extracted and landed. Fork-only entanglement (monolithic coordinator +2910 lines, PowMr-coupled applier) is N/A. **Two real gaps were found and are now fixed**: issue #813 (price-availability gating in `FinancialTracker.accumulate()`, merged as PR #821) and issue #814 (EV `net_load` double-count when co-optimisation is active, merged as PR #820).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| #26              | Model EV charger phase topology                             | **Ported** — tracked as issue #787, merged as PR #793 (`feat(ev): per-phase fuse constraints from charger phase topology`). File list matches almost exactly (`utils/phase_power.py`, `models/ev_config.py`, `flows/ev_planned_load_helpers.py`, `tests/planner/test_ev_charger_phase_topology.py`).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| #27              | Publish the charging ceiling and re-portion stranded energy | **Ported** — tracked as issue #788, merged as PR #794 (identical title).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| #28              | Make charging commands authoritative and executable         | **Ported** — tracked as issue #789, merged as PR #796 (near-identical title, same file set: `ev_delivered_energy.py`, `integration_version.py`, `phase_power.py`, `milp/_write_results.py`, `engine_ev_milp.py`, `services.py`, `diagnostics.py`).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| #29              | Stabilize current-slot live power                           | **Fully ported — tracked/closed as issue #792 (self-contained half) and issue #797 (coordinator wiring).** Self-contained half: `utils/live_power.py` (`LivePowerEstimate`/`LivePowerWindow`), `PlannerInput.live_house_consumption_available` tri-state, `engine_population.py` honoring it (legacy `> 1e-9` fallback when `None`), and hardened `coordinator_builder._resolve_live_solar_measurement` / `_resolve_live_house_measurement`. **Coordinator-level `LivePowerWindow` wiring landed on `main` via commit `5300956`** ("fix(ev): make charging dispatch authoritative and solar-aware (#806)") — a fresh reimplementation per `coordinator_live_power.py`'s module docstring, not a merge of the `fix/797-ev-dispatch-authoritative-solar-aware` branch (that branch's commit `fc353133` never landed; `git merge-base --is-ancestor fc353133 main` is false). The "unwired" gap is closed.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| #30 (`623269a2`) | Safely release current-slot SBU lock                        | **N/A — tracked/closed as issue #795, documented in PR #802.** Every hunk is cross-device Huawei/PowMr coordination: the `current_slot_sbu_allow_utility_escape` flag/MILP relaxation, `acquire_secondary_utility_authority`/`secondary_utility_authority_is_valid`, and the `working_mode_sensor.py` "stop PowMr Utility, then allow Huawei" resequencing all only mean something against a two-inverter setup this repo doesn't have. No self-contained half — re-verified 2026-08-24 directly against the live diff. Do not re-attempt without an explicit PowMr-support request.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| #31              | Make charging dispatch authoritative and solar-aware        | **Ported — landed on `main` via commit `5300956`** ("fix(ev): make charging dispatch authoritative and solar-aware (#806)"), superseding the earlier `fix/797-ev-dispatch-authoritative-solar-aware` branch (that branch's commits, including `fc353133`, never merged; #806 is a fresh reimplementation per `coordinator_live_power.py`'s module docstring). This was a genuine architectural improvement, not just a fix: it replaces the continuous-EV-variable-then-quantize-in-writeback approach (still native here, in `milp/_ev_quantize.py`/`_ev_power_writeout.py` from #796 — confirmed "pure move, no behaviour change" from the old heuristic) with solver-native semi-integer/semi-continuous MILP amp variables, eliminating the plan-vs-execution divergence class of bug by construction. Also includes a real discharge-cap-semantics fix (`force_max_discharge_power` becomes a permission gated on actual active/planned EV state, not a bare boolean override) and the coordinator live-power replan-budget wiring that **resolves the #29 coordinator-wiring prerequisite**. **`phase_charge_limiter.py` hunks are correctly out of scope** — fork-only PowMr runtime, no local equivalent (the Huawei-only equivalent shipped separately via issue #831). **Real risk** (unchanged): semi-integer variables are more expensive for HiGHS to solve than the LP relaxation, and the fork's own very next PR (#23, "separate solver and wall budgets") landed the day after this one — a strong signal they hit solve-time trouble from this exact change. |
| #32              | Throttle live charging current safely                       | **Investigated 2026-08-24 — tracked as issue #798, not started.** The full live-throttling feature is PowMr-only (adds `current_slot_charge_current_limit_a`, gated on `SECONDARY_MODE_CHARGE` lock) and stays deferred, matching #30's pattern. But #798 correctly identifies that some of the underlying _bug-fix patterns_ are hardware-agnostic and worth a design-review audit even without PowMr: (1) stop-before-reduce write ordering creating a self-defeating control-loop transient, (2) stale/missing telemetry falling through to a raw value instead of a monotonic never-increase fallback, (3) transition-reservation ordering when one device is written before another that shares fuse/phase headroom, (4) high-rate listener events routed to a lightweight path vs. dropped entirely. Correcting my earlier flat "N/A" verdict — #798's audit-vs-defer split is the right framing, not a blanket rejection. **Update 2026-08-27:** patterns (3) and, partially, (2) were independently addressed after this investigation by issue #816/PR #823 (phase-headroom write-ordering, 2026-08-25) and the #831 series (feedback-free floor + fail-closed deadline, 2026-08-25–27) — both Huawei-only, not #798 itself. The live-throttling feature (PowMr current limiting) is still genuinely not started; only part of the underlying audit's concern set remains open.                                                                                                                                                                                       |
| #33              | Dependabot: bump python-dependencies group                  | **N/A** — this repo runs its own independent Dependabot (see PRs #799/#800 bumping ruff/pytest-socket separately); the fork's dependency set and versions aren't a "port" target. No tracking issue, and none needed.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| #36              | Preserve charge lease across state echoes                   | **N/A** — investigated fresh 2026-08-25 (`git log --oneline -i --grep="powmr" origin/main` returns zero commits: PowMr support never existed here, not just currently absent). No PowMr/secondary-storage subsystem exists to hold a "charge lease" against. The underlying bug-fix pattern (stale telemetry echoes clobbering a just-issued command) is already addressed for real Huawei hardware via issue #816 / PR #823's phase-headroom write-ordering fix.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| #38              | Tolerate stale current echoes                               | **N/A** — same PowMr-only basis as #36/#39, confirmed by the same zero-hit grep. The stale-telemetry-fallback pattern it fixes is the same class addressed natively (Huawei-only) by issue #816 / PR #823.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| #39              | Stabilize charge transitions across replans                 | **N/A** — same PowMr-only basis as #36/#38, confirmed by the same zero-hit grep. The transition-stabilization pattern it fixes is the same class addressed natively (Huawei-only) by issue #831's `PhaseChargeTransitionMixin` (PRs #836/#838/#839).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |

**Fork PR dependency graph (2026-08-25, corrected 2026-08-27):** #26 → #27 → #28 form a chain ported in order (fork tags v7.2.0/v7.3.0/v7.3.1, tracked as #787/#788/#789, all merged). #29's self-contained core (#792) needs #26; its coordinator integration landed with #31. #30 (#795) needs #26 + #29 and is N/A regardless. #31 (#797) landed on `main` via commit `5300956` (PR #806) — this also resolves the #29 coordinator-wiring prerequisite. #23/#24 portable parts are in PR #783; the two gaps found (#813, #814) are fixed (PRs #821, #820). #32 (#798) needs #26 + #29 + #30 for its full feature; its bug-fix-pattern audit half does not. #36/#38/#39 are PowMr-only and N/A regardless of chain position; their bug-fix patterns are addressed natively via issue #816 (PR #823) and issue #831 (PRs #836/#838/#839).

**Decision:** `origin/main` remains the baseline. Port only self-contained,
upstream-relevant _fixes_; re-implement concrete bugs natively (with regression
tests), never import the fork's v7 planner/coordinator architecture. ENTSO-E and
PowMr are provider/hardware _features_ and stay out unless an explicit request
arrives.

**Embedded OCPP stays — reconfirmed 2026-08-22 (PR #783).** Fork PR #7 deletes
`ocpp_server.py`, `ocpp_sensors.py`, `utils/sensornames/ocpp.py`, and
`models/ocpp_session.py`. This repository ships OCPP as a supported product
feature, so removing it is a user-facing breaking change with no upstream
benefit. Treat OCPP's continued presence as a deliberate divergence, never as an
unfinished port. Only the dead seven-bucket charge-rate learner from #7 was taken.

**Fixed battery schedules — reversed 2026-08-31 (issue #860).** The
"keep fixed battery schedules" half of the line above no longer holds. Issue
#860 found the feature (`batteries_schedule_1/2/3` config, switches, time
entities, `BatterySchedule`/`BatteryScheduleInput`, and the
`apply_discharge_schedules`/`apply_charge_schedules`/`apply_arbitrage_grid_charge`
passes in `engine_core.py`) functionally inert whenever MILP is active — the
schedule-consuming heuristic candidates were commented out in MILP-only mode
(later deleted entirely in issue #897, since MILP is the sole active
optimisation authority), and both surviving candidates (`no_action`,
`passive`) discard schedule-derived recommendations before scoring. The
user explicitly chose full removal over
re-wiring it as a MILP-unavailable fallback or leaving it documented as inert,
consciously overriding the earlier "keep it" precedent. Do not resurrect
battery-schedule config/entities/code from this history as if it were still
the settled decision — check the removal PR for the current state instead.

**One OCPP server per EV (2026-08-23).** Each EV gets its own embedded OCPP
server on its own port (defaults 9000 / 9001): the primary plan drives the
primary server, the second-EV plan drives the second server. The second
server's config fields (`hsem_ocpp_second_enabled` / `_port` / `_cpid`) are only
shown in the ocpp flow step when the second EV is enabled, and the second set
of diagnostic sensors (`*_second`) only registers when both the second EV and
the second server are enabled. Sensor name helpers take a `charger_index`
argument (1 = primary, 2 = second); `CoordinatorData` carries
`ocpp_second_chargers` / `ocpp_second_sessions` alongside the primary fields.

## EV Charger Phase Topology (issue #787)

`utils/phase_power.py` is the single authority for EV charger phase topology:
`EV_PHASE_TOPOLOGIES`, `ev_phase_share()`, `normalize_ev_phase_topology()`,
plus `executable_ev_phase_kwh()` / `fixed_session_phase_ac_kwh()` /
`ev_phase_share_for_slot()` shared helpers. Never re-derive a per-phase EV
fraction inline.

- `single_phase` (σ=1) is the safe default everywhere; unknown/missing/stale
  stored values normalize to it — never relax a hard fuse constraint by
  accident.
- The hard per-phase rows live in `planner/milp/_phase_fuse.py`
  (`add_phase_fuse_constraints`) and are emitted from `_build_constraints`
  when `phase_fuse_active` (main fuse active AND active EVs). Envelope:
  `gi/3 - ge/3 + Σ(σ_e - 1/3)·ev_ac ≤ main_fuse_amps·230/1000·slot_hours`.
- Three sites must agree via `EVConfig.phase_share`: constraint rows, the
  EV fragment concentration in `_write_results.py` (clamps `room_dc` by
  per-phase headroom), and post-solve validation
  (`phase_envelope_from_published_slots` → `max_phase_import_kwh`
  diagnostic). A plan the solver accepts must never be erased by a
  validator assuming a different topology.
- Config key: `hsem_ev_planned_load_charger_phase_topology` (+ `ev_second_`
  variant), wired const → flows → translations (config AND options steps)
  → sensor_config → planner_input → engine_ev_milp → EVConfig.
- `three_phase_switchable` (issue #1001) models auto-phase-switching
  chargers: single-phase minimum (1380 W = 6 A), three-phase nameplate.
  MILP gets per-slot `ev_{i}_amps3` (semi-integer, 3-phase mode) +
  `ev_{i}_mode3` (binary); `ev_c = k1·a1 + k3·a3` with mode-exclusion rows.
  Per-phase fuse rows are exact via amp coefficients
  (`(2/3)·230·avail_h/1000` on `a1`, nothing on `a3`) — never a static
  share. Power-aware sites use `ev_phase_share_for_power_w()` /
  `switchable_power_to_current_and_power_w()` /
  `charger_power_to_current_a(..., rated_current_a=...)`; the mode boundary
  is `230 V × rated amps`. `charger_current_to_power_w(a, switchable)` is
  the **one-phase** basis (minimum-side semantics only); rated-side sites
  pass `EV_TOPOLOGY_THREE_PHASE_BALANCED` explicitly.

## OCPP Charging Rate Unit Negotiation (issue #1001)

Charging profiles are published in the unit the charger accepts: the
`GetConfiguration` reply after `BootNotification` already lands in
`ChargerSession.configuration_keys` — read
`ChargingScheduleAllowedChargingRateUnit` via
`supported_charging_rate_units()` in `ocpp_control.py` (token parser
mirrors lbbrhzn/ocpp; unreported/unknown → amps). `_effective_rate_unit()`
in `ocpp_profiles.py` resolves the config preference
(`hsem_ocpp_charging_rate_unit`: `auto`/`amps`/`watts`, default `auto`
prefers watts — phase-agnostic for auto-phase-switching chargers).
Amp profiles carry `numberPhases` (1/3, mode-derived for switchable via
`ocpp_charge_target()`'s third return value); watt profiles omit it.
`_last_sent_unit` participates in the anti-flap material-change filter so
a unit renegotiation at the same wattage re-publishes the profile.

## OCPP/Huawei Phase-Headroom Write Ordering (issue #816)

**Race confirmed and fixed (2026-08-25).** When the plan transitions from "EV charging" to "battery discharging", the OCPP anti-flap stop window (180s) means the charger hasn't stopped yet when the Huawei discharge cap is updated. The cap was computed from the **planned** EV power (0 kW), not accounting for the still-running EV draw (e.g., 7 kW), causing a transient phase-fuse overload.

**Fix:** `_ev_phase_headroom_reservation_w()` in `applier_caps.py` computes the reservation: when an EV is live charging but the planned power is 0 (or lower), the reservation is the difference between live and planned draw. The Huawei discharge cap in `applier.py` subtracts the total reservation from the planned cap, preventing the overload.

**Ownership boundary (issue #1086):** apply that reservation only when the corresponding built-in OCPP server is enabled and `ev_management_enabled()` says HSEM owns the charger command. An externally controlled EV with planned `0 W` is not ramping down from an HSEM command — HSEM has no command for it — so its live grid draw must not suppress the planner's battery discharge for house load. The broader EV discharge permission and configured ceiling still apply to every active/planned EV.

**Pattern:** Same class of race as Ambilights/hsem-ambilights#32 (PowMr-vs-Huawei), but locally between OCPP EV charger and Huawei battery. The upstream fix tracked `_active_secondary_slot` and `_active_secondary_current_retarget_downward`; the local fix uses live-vs-planned power difference, which is simpler and doesn't require cross-component state tracking.

**Key insight:** The MILP planner's per-phase fuse constraint already allocates headroom correctly, but the **hardware writes** don't happen instantaneously. The reservation bridges the gap between the planner's solved state and the live hardware state during transitions.

## OCPP Transaction ID Allocation + Stop-Retry Symmetry (issue #906)

**Real bug, not speculation — confirmed 2026-09-02.** `_handle_start_transaction()` echoed `payload.get("transactionId", 0)`. Per OCPP 1.6 §5.14, `StartTransaction.req` (charger → CS) has no `transactionId` field at all — allocating one is the CS's job, returned in `.conf`. Real chargers never send it, so every session silently got id `0`. A charger firmware treating `0` as an unset/sentinel value can then reject or ignore `RemoteStopTransaction` naming it — a plausible root cause for "the charger won't stop" reports. Fix: `OCPPServer._next_transaction_id` is a monotonic counter allocated in `_handle_start_transaction()`, never trusting the inbound field.

**Separately, the anti-flap stop-window guard was asymmetric with the start path.** The stop branch's outer condition was `if flap_state == "charging" or flap_state == "starting":` — missing `"stopping"` itself. Once the state machine entered `"stopping"`, the block became unreachable on every later cycle, so a failed-to-send or charger-ignored `RemoteStopTransaction` was attempted exactly once and never retried, despite a comment claiming otherwise. The start path's equivalent guard correctly includes its own in-progress state (`flap_state in ("idle", "stopping", "starting")`), which is why start retries always worked. Fixed to mirror start: guard now includes `"stopping"`, and the `"stopping" → "idle"` transition is gated on `session.transaction_id is None` (ground truth via the charger's own `StopTransaction` call) rather than on `_send_remote_stop()`'s return value, with a `_remote_stop_due()` cooldown mirroring `_remote_start_due()`.

**Also added:** `ChargerSession.pending_calls`/`last_call_status` — outbound `RemoteStartTransaction`/`SetChargingProfile`/`RemoteStopTransaction` CALLRESULTs were previously logged at debug level with their `status` field never read, so a charger silently rejecting a command was indistinguishable from acceptance in diagnostics. Now tracked and surfaced via `sensor.hsem_ocpp_charger_status_sensor`'s per-CPID `last_call_status` attribute; a rejected `SetChargingProfile` is retried on a cooldown without waiting for a material target change.

## OCPP Event-Driven Coordinator Refresh (issue #908)

**Gap confirmed 2026-09-02/03.** `sensor.hsem_ocpp_charger_status_sensor` and the other OCPP diagnostic sensors are `CoordinatorEntity` subclasses with `should_poll = False` and no override of `_handle_coordinator_update()` — the only path that pushes their state into HA (`async_write_ha_state()`) is the coordinator calling `async_set_updated_data()` from its own cycle. The embedded OCPP server mutates the live `ChargerSession` the instant a WebSocket message arrives (`_handle_status_notification`, `_handle_start_transaction`, `_handle_stop_transaction`, connect/disconnect in `_handle_charger`), but nothing in `ocpp_server.py`/`ocpp_message_handlers.py`/`ocpp_commands.py` ever told the coordinator to refresh. The coordinator has no HA-managed poll interval (`update_interval=None`, "Bronze rule: appropriate-polling") — it runs its own `async_track_time_interval` timer at `hsem_update_interval` minutes (default 5). Net effect: a car plugging in/out or a charge starting/stopping was invisible in the frontend for up to 5 minutes despite being recorded internally instantly.

**Fix:** mirrors the existing `async_options_updated()`/`_async_options_update_debounced()`/`_async_options_update_background()` debounce trio in `coordinator_lifecycle.py` (cancel-and-reschedule `asyncio.Task`, not HA's `Debouncer` helper — not used elsewhere in this codebase) — a new `async_ocpp_event()` trio with its own `OCPP_EVENT_DEBOUNCE_SECONDS` (2.0s, `coordinator_helpers.py`). `OCPPServer.__init__()` takes an optional `on_significant_event` async callback, wired to `coordinator.async_ocpp_event` for both the primary and second server in `async_setup()`. `OCPPServer._notify_significant_event()` awaits it directly from the WebSocket message loop (cheap — the callback only does task bookkeeping, doesn't block on the actual refresh) — called from connect/disconnect in `_handle_charger()`, and from `_handle_status_notification` (only on an actual status _change_, not a repeat), `_handle_start_transaction`, and `_handle_stop_transaction`. Deliberately **not** called from `MeterValues`/`Heartbeat`/`Authorize` — those arrive far more often and carry no transition information worth an out-of-band planner cycle. A burst of related messages around one connect/start (BootNotification + StatusNotification + StartTransaction, typically within ~1s of each other) coalesces into one refresh via the debounce window, not one per message.

**Pattern reuse note:** `_make_bare_coordinator()` in `tests/test_coordinator.py` needs `_ocpp_event_task`/`_ocpp_event_debounce_task` initialised alongside the existing `_options_update_task`/`_options_update_debounce_task`, or `async_ocpp_event()` raises `AttributeError` in tests that bypass `__init__`.

## Live Phase-Aware Grid-Charge Safety Limiter (issue #831, complete — 3 of 3 PRs merged)

**Built from scratch, Huawei-only — not a straight fork port.** Fork PR `Ambilights/hsem-ambilights#35`'s phase-limit feedback stabilization was originally judged "not applicable" (no `phase_charge_limiter.py`, no live per-phase read path, no write path for `hsem_huawei_solar_batteries_grid_charge_maximum_power` existed at all). On reflection this was the wrong call: the fork author hit a real hardware safety gap (an appliance load change between MILP solve time and the hardware write can push a phase over the fuse rating), and this repo's Huawei-only control path can benefit from the same protection without PowMr. Decision reversed 2026-08-27 — build the feature properly instead of declining it.

**Delivery was split into 3 PRs** (tracked in issue #831), all merged:

- **Part 1** (PR #836): foundation wiring only. New config toggle `hsem_phase_aware_charging_enabled` (default `False`), four new Huawei entity pickers (`hsem_huawei_solar_batteries_grid_charge_maximum_power`, `hsem_huawei_solar_batteries_charge_discharge_power`, `hsem_huawei_solar_power_meter_phase_{a,b,c}_active_power`), `SensorConfig`/`LiveState` fields, diagnostics exposure. No behaviour change.
- **Part 2** (PR #838): the limiter core. `utils/phase_power.py` gains `PhasePowers`, `PhaseChargeLimits`, `phase_powers_valid()`, `compute_phase_charge_limits()` — pure Huawei-only math (no PowMr delta/imbalance terms, unlike the fork). New `custom_sensors/phase_charge_limiter.py::build_phase_aware_charge_commands()` wraps it with recommendation-awareness and fail-closed gating. Wired into `applier.py::async_apply_battery_settings()` right after the `match recommendation` block: for a `batteries_charge_grid` slot with the feature enabled, writes the computed cap to the grid-charge-maximum-power entity before the existing wait-mode/TOU/working-mode writes.
- **Part 3** (this entry): the feedback-free floor for verified downward transitions + 45-second fail-closed deadline (the original #831 ask).

**Two-source data model, both already existed upstream but were unwired here:** `number.batteries_grid_charge_maximum_power` (the write target) and `sensor.batteries_charge_discharge_power` (`STORAGE_CHARGE_DISCHARGE_POWER`, signed: positive = charging, negative = discharging — required to remove the battery's own contribution from the live phase snapshot before computing headroom). Both are now documented in `docs/huawei_entities.md`.

**Canonical helper:** never re-derive the phase-headroom-minus-own-contribution math inline — always call `compute_phase_charge_limits()`. It floors the command to a 100 W step and always returns a `PhaseChargeLimits` object (never `None`). The fail-closed-to-`0.0`-on-unsafe-telemetry gate itself lives one layer up, in `build_phase_aware_charge_commands()` — that function returns `primary_charge_power_w=0.0` whenever the live inputs make the computation unsafe, and separately returns `primary_grid_charge_power_w=None` (no override, entity untouched) when the feature is disabled or the slot isn't a grid-charge slot — callers must distinguish `None` (leave alone) from `0.0` (write zero).

**Part 3 — transition/deadline safety.** New `custom_sensors/phase_charge_transition.py::PhaseChargeTransitionMixin`, mixed into `HSEMWorkingModeSensor` (which needed splitting out of `working_mode_sensor.py` to stay under the 30 KB/1000-line limit — the same mixin-extraction pattern the coordinator uses, see `coordinator_state.py`/`coordinator_live_power.py` etc.). Tracks exactly one `PrimaryGridChargeTransition` at a time, keyed by `(utc_key(rec.start), utc_key(rec.end))`:

- Arms only on a **verified downward** cap write (`_record_verified_primary_grid_charge_transition`); repeated verification of the same target never extends the 45 s deadline (`PRIMARY_GRID_CHARGE_TRANSITION_MAX_SECONDS`); a nested lower target keeps the original (higher) `previous_limit_w` reference.
- While unsettled, `_primary_grid_charge_transition_status()` hands `previous_limit_w` to `build_phase_aware_charge_commands(..., primary_grid_charge_transition_reference_w=...)`, which uses it only when the reference exceeds the live battery-power reading — it can only tighten the effective floor, never relax it below the raw live value.
- Clears once both the live cap (within 1 W) and live battery power (within 300 W) agree with the target; otherwise, after 45 s an entity-owned `asyncio.Task` (`_schedule_primary_grid_charge_deadline`) fires and forces a fresh `_async_apply_hardware_writes()` pass even with zero new telemetry, so a frozen echo cannot indefinitely defer the 0 W fail-close.
- Cancelled and cleared in `async_will_remove_from_hass()` — a config-entry reload can never strand a transition or leak its deadline task.

Tests: `tests/test_phase_charge_limiter.py` (limiter core + Part 2 applier integration), `tests/test_phase_charge_transition_safety.py` (Part 3 transition/deadline logic, 18 tests mirroring the fork's coverage style but Huawei-only).

**Issue #1119 update:** the limiter now compares in amps. `compute_phase_charge_limits()` takes `measured_phase: PhaseReadings` + `phase_voltages_v`, delegates the fuse comparison to `phase_fuse_headroom_a()`, and returns `predicted_phase_current_a` (was `predicted_phase_power_w`). `phase_powers_valid()` became `phase_readings_valid()`. With W readings and no voltage sensor the result is algebraically identical to the old Watts formula. Test builders for readings live in `tests/phase_fixtures.py` (`watts()`, `amps()`); #1119's own tests are `tests/test_phase_fuse_amps.py`.

## Error-Mode Grid-Charge Emergency Stop (issue #840, follow-up to #831)

**Gap left open by #831:** the Part 3 transition/deadline logic only runs while `hardware_writes_allowed()` is true. If `classify_degraded_mode()` escalates to `DegradedMode.Error` mid-cycle (e.g. a critical sensor goes unavailable) while HSEM itself is the one holding an armed grid-charge cap, `_async_apply_hardware_writes()` takes the `elif not writes_safe:` branch and simply skips all writes. The last HSEM-written cap is left live on the inverter with no further supervision until Error mode clears. #840 closes that gap with a narrow, downward-only exception that is allowed to run even in Error mode.

**New module:** `custom_sensors/applier_emergency_stop.py`, following the same applier extraction pattern as `applier_caps.py` / `applier_forcible_discharge.py`, mixed into `HSEMWorkingModeSensor` via `GridChargeEmergencyStopMixin` (same mixin-extraction pattern as `PhaseChargeTransitionMixin` from Part 3, required to keep `working_mode_sensor.py` under the 30 KB/1000-line limit).

**Ownership model, not a blanket safety net.** HSEM must never touch a grid-charge cap it did not itself arm; the emergency stop only fires when HSEM believes it currently owns an armed cap:

- Ownership (`self._primary_grid_charge_owned`) is set `True` only when HSEM successfully writes and verifies a `batteries_charge_grid` recommendation while writes are safe (i.e. it piggybacks on the existing Part 2/3 write path, never a new inference).
- Ownership is cleared as soon as `primary_grid_charge_is_known_disarmed()` confirms the live telemetry itself (cap <= 0 W, working mode not Time-Of-Use, or the current TOU period not in `DEFAULT_HSEM_TOU_MODES_FORCE_CHARGE`) shows no charge is armed -- this runs every cycle via `_release_primary_grid_charge_ownership_if_safe()`, independent of degraded mode, so ownership never outlives the condition that justified it.
- An externally-armed charge (ownership `False`) is never touched by the emergency stop, even in Error mode -- HSEM only ever un-arms what it itself armed.

**Downward-only, retry-safe write.** `huawei_grid_charge_emergency_needed()` is a pure gating function: fires only when `ownership_latched` is `True` and the current recommendation is no longer `batteries_charge_grid` (or degraded mode is `Error`) and telemetry has not already gone to `primary_grid_charge_is_known_disarmed()`. `async_emergency_disable_grid_charge()` writes `0` to `cfg.huawei_solar_batteries_grid_charge_maximum_power` via the existing `async_write_and_verify()` helper -- the same verified-write primitive Part 2/3 already use, so no new write path was introduced. On a failed/unverified write, ownership is deliberately **not** cleared, so the next cycle retries the same 0 W write until it verifies or the condition resolves itself via telemetry.

**Canonical helper:** never re-derive the "is a grid charge actually armed right now" check inline -- always call `primary_grid_charge_is_known_disarmed()`. Never gate the emergency stop on anything other than `huawei_grid_charge_emergency_needed()`; it already encodes the ownership + Error-mode + telemetry precedence correctly.

Tests: `tests/test_grid_charge_emergency_stop.py` (26 tests: disarmed-telemetry detection, ownership+gating logic, `CycleApplySummary` verification helper, the write helper itself, and full mixin lifecycle including the externally-armed-is-never-touched and failed-write-retains-ownership-for-retry cases).

## OCPP Manual Start/Stop Debug Services + Wire-Level Logging (issue #920)

**Reverses the deliberate #843 non-wiring, for diagnostics only.** `OCPPCommandsMixin.send_set_charging_profile()`/`send_remote_stop()` (`ocpp_commands.py`) existed as public anti-flap-bypassing methods since #843/#892 but were intentionally never wired to an HA service. With reports that OCPP still won't reliably start/stop a charger, #920 adds two services — `hsem.ocpp_debug_start_charging` and `hsem.ocpp_debug_stop_charging` (`services.py`) — that bypass the anti-flap state machine entirely to isolate a charger/protocol problem from a planner-timing problem. A new `OCPPCommandsMixin.send_remote_start(cpid)` public method was added (there was previously no bare, non-anti-flap-gated `RemoteStartTransaction` sender — only the internal `_send_remote_start()`). Both services resolve `coordinator._ocpp_server`/`_ocpp_second_server` via a `charger: "primary"/"second"` field, look up the sole entry in `OCPPServer.active_chargers`, and raise `ServiceValidationError` if OCPP isn't enabled or nothing is connected. These are explicitly not a substitute for normal operation — the planner's own anti-flap-gated target still applies next cycle and can immediately countermand a manual command.

**Wire-level visibility gap closed.** Neither `OCPPServer._handle_message()` (inbound) nor `OCPPCommandsMixin._send_call()` (outbound, the single chokepoint for every outbound CALL) logged the raw action+payload — only some individual handlers logged a short summary. Both now log at DEBUG from their single chokepoint, so enabling DEBUG logging for `custom_components.hsem.custom_sensors.ocpp_server`/`ocpp_commands` shows the exact wire conversation. `ChargerSession.pending_calls` (tracked since #906 but never surfaced) is now also exposed per-CPID on `sensor.hsem_ocpp_charger_status_sensor`, next to the existing `last_call_status`.

**Test gotcha: `caplog.at_level(logging.DEBUG)` with no `logger=` argument does not work for these loggers.** `HSEM_LOGGER` (`utils/logger.py`) calls `logging.getLogger("custom_components.hsem").setLevel(logging.WARNING)` at import time — an ancestor of `custom_components.hsem.custom_sensors.ocpp_server`/`ocpp_commands` with an explicit (non-`NOTSET`) level. Python's effective-level walk stops at the nearest ancestor with an explicit level, so raising only the _root_ logger's level (what bare `caplog.at_level(logging.DEBUG)` does) never reaches these modules — the ancestor's `WARNING` wins regardless of root. Tests must pass `logger="custom_components.hsem.custom_sensors.ocpp_server"` (or `ocpp_commands`) explicitly to `caplog.at_level()`/`caplog.set_level()` to actually capture DEBUG records from them.

**Follow-up finding, the same day: the wire-level logging immediately surfaced a real bug — and a wrong first fix, corrected by cross-checking a mature reference implementation.** Testing against a real go-e Charger V4 (firmware 60.6) with `hsem.ocpp_debug_start_charging`, the log showed `RemoteStartTransaction` and `SetChargingProfile` both `"Accepted"`, and the charger's own `StartTransaction` confirmed — yet the requested amperage was reportedly not actually enforced.

_First attempt (reverted):_ hypothesized that `chargingProfileKind: "Relative"` on `OCPPCommandsMixin._send_set_charging_profile()`'s `TxDefaultProfile` was OCPP 1.6 §3.11-invalid (claimed `"Relative"` is only valid with purpose `"TxProfile"`) and switched it to `"Absolute"`. **This was not supported by real-world evidence and was reverted.** Cloning [`lbbrhzn/ocpp`](https://github.com/lbbrhzn/ocpp) (a mature HA Central System integration tested against dozens of real charger models) showed it uses `ChargingProfileKindType.relative` universally — for `ChargePointMaxProfile`, `TxProfile`, and `TxDefaultProfile` alike — with zero uses of `"Absolute"` anywhere in its codebase. Don't trust a from-memory OCPP spec citation over a working reference implementation; verify against one before shipping a protocol "fix".

_Actual fix:_ cross-checking `lbbrhzn/ocpp`'s `ocppv16.py::set_charge_rate()` showed it sends **two** profiles: always a `TxDefaultProfile`, and — only once a transaction is confirmed active on that connector (`self._active_tx[cid] > 0`) — _also_ a `TxProfile` carrying `transactionId`, at an equal-or-higher `stackLevel`. HSEM's `_send_set_charging_profile()` only ever sent `TxDefaultProfile` (unavoidably so at the moment it's sent alongside `RemoteStartTransaction`, before the transaction ID is known — but never revisited once the ID _is_ known on later cycles). Some chargers (plausibly go-e) only actually throttle an _ongoing_ session via a transaction-scoped `TxProfile`, treating a bare `TxDefaultProfile` as a lower-priority default that doesn't override a session already running under the charger's own local decision. Fixed by also sending a `TxProfile` (kind `"Relative"`, `stackLevel: 1` vs. the default's `0`, carrying `transactionId`) whenever `ChargerSession.transaction_id is not None`, mirroring `lbbrhzn/ocpp`'s dual-profile strategy exactly.

**Logic-bug gotcha caught by tests, not by review:** the first draft of the dual-send used `tx_sent = True` as a "TxProfile wasn't attempted" sentinel (no active transaction), then computed `sent = default_sent or tx_sent`. Since `True` is `True` regardless of _why_, this made `sent` always `True` even when the sole actual attempt (`default_sent`) failed — `test_failed_profile_send_not_remembered_as_sent` caught it immediately. Fixed by using `tx_sent: bool | None = None` for "not attempted" and `sent = default_sent or bool(tx_sent)`. Lesson: a boolean sentinel for "nothing to do here" must be falsy, never `True`, when it's later combined with `or`.

**Separately, `RemoteStopTransaction` completed correctly at the protocol level in the same test session** — accepted, and the charger's own subsequent `StopTransaction` confirmed `transaction_id` cleared. If a charger still appears to keep delivering power after that, per this test session's evidence it is not an HSEM-side protocol bug — it points at charger firmware not actually cutting output on a confirmed remote stop, worth reporting to the charger vendor with the DEBUG log excerpt.

**Gap in the TxProfile fix, found on the very next retest: the new code path never actually fired.** `_send_set_charging_profile()` only attaches a `TxProfile` when `session.transaction_id is not None` at the moment it's called — but the debug service (and `update_charge_target()`'s own initial send) calls it in the same breath as `RemoteStartTransaction`, before the charger's own `StartTransaction` has confirmed the ID. The retest log showed exactly this: only one `SetChargingProfile` (TxDefaultProfile) was ever sent, no `TxProfile` followed, because nothing re-invoked `_send_set_charging_profile()` after the transaction confirmed. Fixed by having `OCPPMessageHandlersMixin._handle_start_transaction()` re-send the profile (reusing `_last_sent_current_a`/`_last_sent_target`, guarded on `_last_sent_current_a >= 0` so there's nothing to reapply when no profile was ever requested) immediately after assigning `session.transaction_id` — the first point at which a `TxProfile` can actually bind. This is the natural trigger point regardless of which caller (debug service or planner-driven `update_charge_target()`) initiated the start.

**Bigger finding from that same retest: the charger's connector status changed on its own timeline, disconnected from any OCPP command HSEM sent.** `StatusNotification` reported `"Charging"` ~36 seconds _after_ `RemoteStopTransaction` had already been accepted and `StopTransaction` confirmed the transaction closed — with zero `MeterValues` ever reporting non-zero power. This points at the go-e unit's own local charge-mode logic (cable/car presence, PV-surplus automation, etc.) driving the connector, largely independent of what HSEM's OCPP server told it. If future reports say a charger doesn't track Start/Stop/SetChargingProfile at all, check the charger's own local setting that hands charge-decision authority to the OCPP central system — this is charger-side configuration, not something fixable from HSEM's end of the protocol.

**Third follow-up: the StartTransaction-resend fix introduced a message-ordering hazard, found on self-review (no confirming log yet — flagged proactively after the user reported "nothing happens at all" post-deploy).** `OCPPServer._dispatch()` only sends a handler's returned dict to the charger as the CALLRESULT for that handler's request _after_ the handler coroutine fully returns. The original resend fix `await`ed `_send_set_charging_profile()` (two more `SetChargingProfile` CALLs) _inside_ `_handle_start_transaction()`, before it returned its response dict — meaning two unsolicited CALLs went out on the wire before the charger ever received the CALLRESULT answering its own still-pending `StartTransaction` request. Constrained embedded OCPP-J clients (plausibly go-e) can implement strict request/response expectations and may stop responding entirely — or never actually complete authorizing the session — if that ordering is violated, which would present as "nothing happens" (a worse regression than the previous test, where at least Accepted/StartTransaction confirmations were visible).

**Fix:** the profile resend now runs as a genuinely detached background task (`asyncio.create_task()`, referenced from a new `OCPPServer._background_tasks: set[asyncio.Task]` to prevent premature GC, self-removing via `add_done_callback`) instead of being awaited inline — mirrors `lbbrhzn/ocpp`'s own pattern of `hass.async_create_task(self.update(...))` scheduled _after_ computing the response in `on_start_transaction`, never blocking the response itself. Wrapped in `_resend_profile_after_start()` with its own try/except, since nothing else awaits or retrieves a detached task's result — an uncaught exception there would otherwise only surface via asyncio's default "exception was never retrieved" handler.

**ACTUAL ROOT CAUSE, found on the fourth log (2026-09-05): HSEM never learned about a transaction the charger already had open.** `ChargerSession` is recreated with `transaction_id = None` on every WebSocket connect, and only `_handle_start_transaction()` ever set it. `_handle_meter_values()` parsed power/energy out of the payload but **ignored the `transactionId` field entirely** — the one place a charger routinely tells the CS which transaction is live. So a transaction opened before an HSEM restart was invisible forever, and that deadlocks both directions at once: `_send_remote_stop()` sees `transaction_id is None`, logs "nothing to stop" and **never puts anything on the wire**, while the charger rejects every `RemoteStartTransaction` because that connector already has a transaction in progress. The go-e Charger V4 log showed `transactionId: 2` on every `MeterValues` from 08:42 to 09:29 while HSEM believed nothing was running — `'Rejected'` on each start, "no active transaction — skipping" on each stop. **This, not profile purpose/kind, was why start and stop "did nothing" the whole time.** The user's own instinct ("we need to fetch the current transaction id first") was right.

**Fix:** `_adopt_transaction_from_meter_values()` adopts the inbound `transactionId` whenever HSEM has none recorded — the same "Self-heal after restart: adopt incoming txId" branch `lbbrhzn/ocpp` has in its `on_meter_values`. Guarded against reviving a just-ended transaction (closing meter values arrive _after_ `StopTransaction`, so naive adoption would make every successful stop instantly undo itself) via both signals the reference uses: an explicit `Transaction.End` reading context, and the last transaction ID seen stopping. That marker lives in `OCPPServer._ended_transactions: dict[str, int]` keyed by **CPID, not on the session** — a session object is replaced on reconnect, so per-session storage would lose it exactly when a reconnect is what triggers re-adoption. `_handle_start_transaction()` pops the marker (a real new transaction supersedes it). `send_remote_start()` now also skips an already-open transaction instead of sending a request the charger will only reject.

**Confirmed working on the next retest (2026-09-05 09:46), and it exposed the _next_ layer.** The log shows adoption firing ("adopted charger's already-open transaction 2"), then `RemoteStopTransaction {transactionId: 2}` → charger's own `StopTransaction tx=2` → `Accepted`, then a clean `RemoteStartTransaction` → `StartTransaction` → tx=1 → `Accepted`, with both profiles accepted. **The entire OCPP conversation is now correct end to end** — and the charger _still_ delivers 0 W, going straight to `SuspendedEVSE` after every successful start. Note it was already in `SuspendedEVSE` at BootNotification, before HSEM sent anything, so that state is not caused by HSEM's profiles.

**Two further fixes from that same log:** (1) `_next_transaction_id` restarts at 1 on every HSEM restart, so right after adopting the charger's live tx=2 HSEM assigned tx=**1** to the next transaction — an ID going backwards, which leaves `RemoteStopTransaction` targeting an ambiguous value. Adoption now bumps the allocator past any ID the charger is already using. (2) `_send_call()` purged `pending_calls` entries by _action name_, which erased the TxDefaultProfile half of the TxDefault/TxProfile pair the instant the TxProfile was sent — its CALLRESULT then logged as `action=None`, unmatched to anything. Now every outbound action is tracked and the map is bounded by count (`_MAX_PENDING_CALLS = 8`) instead, so both halves stay resolvable; `last_call_status` stays restricted to the three command actions so retry logic is unchanged.

**New diagnostic service `hsem.ocpp_debug_diagnostics`** (issue #920), because at this point the remaining question is one only the charger can answer. Sends `GetConfiguration` (→ `SupportedFeatureProfiles`: does it implement SmartCharging at all? `ChargingScheduleAllowedChargingRateUnit`: amps or watts? HSEM hardcodes `"A"` where `lbbrhzn/ocpp` _queries_ this key first, and a watt-only charger can accept an amp profile as schema-valid then apply it as nothing) and `GetCompositeSchedule` (→ the limit the charger has actually computed from all installed profiles — the one question `"status": "Accepted"` cannot answer, distinguishing "accepted and applied" from "accepted and silently ignored/clamped to 0"). Replies are logged at warning level via `DIAGNOSTIC_ACTIONS` so they're readable without enabling DEBUG. Relevant because OCPP 1.6 defines `SuspendedEVSE` as the _EVSE_ withholding energy and explicitly lists "a smart charging restriction" as a cause.

**User's decisive observation (2026-09-05): pressing "stop charge" in the go-e app produces the _same_ `SuspendedEVSE` HSEM had been staring at all along.** So the charger has been sitting in a **locally-forced stop** the entire time, and that local state overrides everything OCPP says — which is why it "did not start, did not stop, did not change amps" in the app regardless of a now provably-correct OCPP conversation. Checking `lbbrhzn/ocpp`'s charge-control switch settles that this is not a missing HSEM command: its switch does exactly what HSEM now does (`RemoteStartTransaction`/`RemoteStopTransaction`, nothing more), so the reference integration would hit the same wall against a locally-stopped charger. What it _does_ have that HSEM lacked is a separate **Availability** switch (`ChangeAvailability`).

**Response — hand over the control surface instead of guessing again.** New `custom_sensors/ocpp_control.py` (`OCPPControlMixin`, split out because `ocpp_commands.py`/`ocpp_server.py` were both at ~29 KB against the 30 KB limit; the split is cohesive — `ocpp_commands` drives a charge, `ocpp_control` interrogates/administers the charger) with `GetConfiguration`, `GetCompositeSchedule`, `ChangeAvailability`, `ChangeConfiguration`, plus services `ocpp_debug_diagnostics`, `ocpp_debug_set_availability`, `ocpp_debug_set_configuration`. `ChangeConfiguration` is deliberately **generic (key/value)** so a vendor-specific key discovered via `GetConfiguration` can be flipped without a code change per charger model — the alternative was a fifth round of HSEM guessing which key a go-e wants.

**Do not spend more effort making HSEM send something new until `GetCompositeSchedule`/`GetConfiguration` have been read.** Four consecutive fixes (profile kind, TxProfile, resend ordering, transaction adoption) were aimed at what HSEM _sends_; only the last was the real blocker, and the remaining gap is charger-local state no central system can override.

**RESOLVED — the `GetConfiguration` reply (2026-09-05 15:41) named the actual blocker.** Two dumps taken minutes apart, before and after the user pressed "stop charge" in the go-e app:

| Key                                       | Value                                    | Meaning                                                                                                                                                                 |
| ----------------------------------------- | ---------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ForceState`                              | `Neutral` → **`Off`** after the app stop | **The lever.** Vendor-specific, **writable**. While `Off`, the charger accepts RemoteStart/RemoteStop/SetChargingProfile and obeys none of them.                        |
| `Station-MaxCurrent`                      | `12` (readonly)                          | HSEM was requesting **16 A** — above the station's own cap, so a no-op. This is why "it did not set the amps".                                                          |
| `ChargeProfileMaxStackLevel`              | `20`                                     | HSEM installed profiles at stack level **0/1** — the bottom. Higher wins, so anything already installed outranked HSEM. `lbbrhzn/ocpp` reads this key and uses the top. |
| `ChargingScheduleAllowedChargingRateUnit` | `Current`                                | Amps are correct — the earlier watt-only hypothesis is dead.                                                                                                            |
| `SupportedFeatureProfiles`                | includes `SmartCharging`                 | Profiles are supported in principle.                                                                                                                                    |
| `GetCompositeSchedule`                    | **CALLERROR `NotImplemented`**           | go-e advertises SmartCharging but doesn't implement this query.                                                                                                         |

**`ForceState` is the answer to "you need to take over the charger".** `ChangeAvailability` does not address it — that toggles Operative/Inoperative (connector status `Unavailable`), a different axis from `SuspendedEVSE`. Nothing in the OCPP core profile clears a vendor force-off; it has to be written back through the vendor key. `OCPPControlMixin.ensure_charging_allowed()` writes `ForceState=Neutral` before every remote start, gated on the charger actually reporting the key (so non-go-e chargers never see it) and on it actually being `Off` (so it is a no-op otherwise).

**Capability discovery replaces assumption (issue #920).** `_handle_boot_notification()` now schedules a `GetConfiguration` (detached background task — same ordering rule as the profile resend), and `absorb_configuration_reply()` caches the result on `ChargerSession.configuration_keys`. Charge-profile stack levels come from `ChargeProfileMaxStackLevel` (top of range, `TxProfile` one above `TxDefaultProfile`), and a request above `Station-MaxCurrent` is logged as the no-op it is. Do not hardcode charger capabilities here again — read them from the session.

**Confirmed working, and the stop half then needed the same key (2026-09-05 15:59).** With `ensure_charging_allowed()` in place the log shows `ForceState=Off` → `ChangeConfiguration(Neutral)` → `Accepted`, and 13 s later the charger went `SuspendedEV` → **`Charging`** — the first time it ever physically responded to HSEM. Profiles also now install at stack 19/20 and are accepted. **But stop still did not stop**: `RemoteStopTransaction` accepted, `StopTransaction` confirmed, charger kept charging. Cause: `Neutral` means "no local override — charge if the car asks", so the charger free-vends once the transaction ends, with no transaction open at all. `ensure_charging_blocked()` now writes `ForceState=Off` on stop (what the go-e app's own stop button does), called from `_send_remote_stop()` _before_ the transaction check so a stop still stops when there is nothing to close. Start clears it again, so the round-trip is self-healing — the objection to hard-stopping (leaving the charger blocked) only applies to starting from the charger's own app afterwards.

**Both take-over calls sit in the private senders** (`_send_remote_start`/`_send_remote_stop`), not only the public bypass API, so the planner's anti-flap path gets them too. They are idempotent no-ops when the key is absent or already at the target value, so calling them from both layers is harmless.

**Shutdown must not leave the charger held off (2026-09-05).** `ensure_charging_blocked()` parks the charger at `ForceState=Off` so a stop actually stops, and the next start lifts it — but only while HSEM is running. An HSEM that stopped a charge and was then unloaded/reconfigured/shut down would leave the charger locally blocked until cleared in its own app. `OCPPServer.stop()` now calls `release_force_state_holds()` first (before the sockets close, since it needs them). **Ownership-gated via `OCPPServer._force_state_owned: set[str]`** keyed by CPID — the same "never touch what HSEM did not itself arm" rule as the grid-charge emergency stop (issue #840): a user who stopped charging in the charger's own app is never silently overridden on shutdown. Failures are swallowed; teardown must not be blockable. An unclean crash is uncovered by design — the next start clears it regardless.

**Stop restructured as a generic-first ladder (2026-09-05).** The vendor key had been reached for _before_ the standard options were exhausted — a fair criticism, since two generic levers were implemented but never tried. `_send_remote_stop()` now runs: (1) `SetChargingProfile` at **0 A** — the idiomatic, fully generic way an EMS says "draw nothing", and all a compliant charger needs on top of (2) `RemoteStopTransaction`; (3) the `ForceState` vendor key last, only for a charger that ignores both. A compliant charger never sees a vendor key. `_charging_profiles()` is the shared builder behind both the real limit and the 0 A stop, so the two can never drift in stack level, profile ID or kind — the only difference is the number in the schedule.

**Two persistence hazards the 0 A profile introduces, both handled.** A `TxDefaultProfile` outlives its transaction, so: (a) the 0 A profile is only sent when `transaction_id is not None or status == "Charging"` — writing it at an idle connector HSEM never commanded would leave a lasting block and could silently stop the user charging by hand (a test asserting "nothing sent when nothing started" caught exactly this, and was right to); (b) `OCPPServer.stop()` calls `release_charging_profiles(HSEM_PROFILE_IDS)` alongside the force-state release, clearing **by `chargingProfileId`** (1 and 2) so only HSEM's own profiles go and nothing another system installed is disturbed.

**Test gotcha:** `_sent_actions()` reads `send_str.call_args_list`, which records a call even when the mock _raises_ — so it measures send **attempts**, not deliveries. Asserting `== []` after a failed write is wrong; count the action instead.

**OCPP subprotocol was never negotiated (found by the user, 2026-09-05).** `_handle_charger()` built `web.WebSocketResponse(heartbeat=...)` with no `protocols=`, so the server never selected the `ocpp1.6` subprotocol the charger offered. `home-assistant.log` carried `Client protocols ['ocpp1.6'] don't overlap server-known ones ()` on almost every connect from the very first log in this investigation — **it was visible the whole time and went unread**. OCPP-J 1.6 §3.1.2 requires the central system to select the offered subprotocol; a client that gets none back may close the connection outright. This go-e firmware tolerated it, so it never presented as a symptom. Fixed with `protocols=("ocpp1.6",)` plus a warning when negotiation yields anything else. The regression test drives a **real WebSocket** (`aiohttp.ClientSession().ws_connect(..., protocols=("ocpp1.6",))`) and asserts `ws.protocol` — the bug lives entirely in the handshake, so a unit test against the handler cannot see it. Verified by reverting the fix and watching it fail with the exact log line from production.

**Lesson: read the warnings already in the log before adding new ones.** Four fixes were built on top of a connection whose handshake was quietly non-conformant, and the evidence was in the first file read.

**OCPP module layout after the #920 size rebalance** (30 KB hard limit; `ocpp_server.py` and `ocpp_commands.py` were both pushed over during this work and had to be split):

| Module                     | Responsibility                                                           |
| -------------------------- | ------------------------------------------------------------------------ |
| `ocpp_server.py`           | Lifecycle, handshake, message routing/dispatch                           |
| `ocpp_anti_flap.py`        | `update_charge_target()` — continuous target → discrete start/stop       |
| `ocpp_commands.py`         | Transaction-level commands + raw CALL/CALLRESULT plumbing                |
| `ocpp_profiles.py`         | Charging-profile construction/dispatch (real limit _and_ the 0 A stop)   |
| `ocpp_control.py`          | Interrogation and administration (Get/ChangeConfiguration, availability) |
| `ocpp_message_handlers.py` | Charger-initiated message handlers                                       |

**MRO gotcha:** mixins that _define_ a sender must precede those carrying a `Callable` forward declaration of it, or mypy reports "Definition in base class X is incompatible with definition in base class Y". `ocpp_server.py` also re-exports `charger_appears_stalled`/`CHARGER_STALL_THRESHOLD_S` via `__all__`, because `ocpp_sensors.py` and `coordinator_data.py` document them at that path.

**`ForceState`-on-stop removed entirely, on the user's own test evidence (2026-09-07).** Isolated proof via `ocpp_debug_set_current(current_a=0)` — which sends _only_ the two `SetChargingProfile` CALLs at 0 A, no `RemoteStopTransaction`, no `ChangeConfiguration` at all — stopped a real go-e Charger V4, and the charger's own app reported "stopped by OCPP". This is more decisive than the 2026-09-05 finding: that test never isolated the 0 A profile alone (it always paired `RemoteStop` + `ForceState=Neutral`, no profile). `ensure_charging_blocked()`, `OCPPServer._force_state_owned`, and `release_force_state_holds()` are all deleted — `_send_remote_stop()` is now generic-only (0 A profile, then `RemoteStopTransaction`). `ensure_charging_allowed()` on the **start** side is unaffected and still called automatically — it solves a different, still-real problem (recovering from a block the _charger's own app_ set), which this test says nothing about. A charger that genuinely needs a vendor write to stop is still reachable manually via `ocpp_debug_set_configuration` — nothing was removed from the API, only from the automatic path.

**Root cause of "amp not set on start, but a second start sets it correctly" (2026-09-07): not an OCPP bug — the live planner races the very first profile.** Timeline from the log: `update_charge_target()` sends 6 A immediately on start; ~15-25 seconds later a fresh `SetChargingProfile` for **16 A** appears, with no user action in between. That 16 A is the coordinator's own debounced-refresh replan (issue #908) recalculating `ev_charger_calculated_power` for the slot now that `StartTransaction` confirmed a real session — legitimate planner behavior, not a stale resend. Confirmed the OCPP layer itself is correct: 9 A → measured 6014 W (9×230×3=6210 W theoretical) and 12 A → measured 8050 W (8280 W theoretical) both match to ~97% efficiency when nothing raced them. **Lesson: when debug-testing an amp value, the live planner is still running and can overwrite it within seconds of any charger event (StatusNotification, StartTransaction) via the significant-event debounced refresh — check the value 20-30s after settling, not immediately, or pin a stable mode via `hsem.set_temporary_override` first.** Planner recalculation logic itself was not touched (out of scope, and not requested).

**Diagnostic lesson worth keeping:** three fixes in a row (profile kind, TxProfile, resend ordering) were aimed at `SetChargingProfile` because that's where the visible symptom was ("amps don't apply"), while the actual blocker sat in an inbound message nobody was reading. The wire-level DEBUG logging from #920 is what eventually exposed it — the `'Rejected'` CALLRESULT and the `transactionId: 2` in `MeterValues` were both only visible because every inbound/outbound CALL is now logged in full. When a charger rejects a command, read what the charger is _telling you_ in its own messages before changing what HSEM sends.

**Test-timing gotcha:** a task from `asyncio.create_task()` does not run merely because the creating coroutine returns — it needs the event loop to get a turn. Since the mocked `websocket.send_str` (`AsyncMock`) never performs genuine suspension, a _single_ `await asyncio.sleep(0)` after the triggering call is enough to let the entire detached task run to completion before assertions — no need to loop or explicitly gather the task.

## Max-Discharge-Power Write-Then-Undo Every Cycle (issue #939)

**Real bug, confirmed via the physical register toggling 5000 W → 0 W every apply cycle (reported against #932's `safety_hold`).** `async_apply_battery_settings()` had two independent, unconditional writes to the same `cfg.huawei_solar_batteries_maximum_discharging_power` entity within a single call: an early block wrote the rated max (`get_max_discharge_power()`) unless the live EV was charging, then a later, separately-gated block computed the real `primary_battery_hold` / `relevant_evs` / `solar_charge_only` cap (often `0`) and wrote that too. Whenever a hold/cap condition was active, every cycle did write-rated-max → verify → write-0 → verify on real hardware before the cycle finished — plausibly explaining the reported overnight grid import alongside SoC decrease (the battery was briefly re-authorized to discharge at full power each cycle before being clamped back).

**Fix:** collapsed to a single `cap_w` computation per cycle, defaulting to the rated max and only overridden by the hold/EV/solar-charge-only/SoC-guard logic when a cap condition applies (same condition as before, `recommendation not in (ForceBatteriesDischarge, ForceExport)` still excluded) — followed by exactly one `async_write_and_verify()` call. **Note the surviving asymmetry, preserved on purpose:** if the discharge entity is unconfigured, the plain/uncapped default path still aborts the whole `async_apply_battery_settings()` call (matches the old block's stricter behavior, since normal battery-settings enforcement has nothing to fall back to), while a hold/cap path with no configured entity just skips the write and continues (matches the old block's behavior, since there is nothing to enforce the cap with either way). Discriminated by whether `cap_reason` is `None`.

**Separate, out-of-scope look-alike left untouched:** the wait-mode self-consumption surplus cap (`batteries_wait_mode` + `self_consumption_with_reserve`, further down the same function) computes and writes its own lower cap to the _same_ entity _after_ the working-mode `match` statement, independently of the block fixed here. This is structurally the same write-then-lower-write shape and predates #939, but issue #939 scoped the fix to `primary_battery_hold`/`relevant_evs`/`solar_charge_only` only — flag it if a future report describes toggling specifically during `self_consumption_with_reserve` wait slots.

Tests: `tests/test_safety_gates.py::TestDischargePowerSingleWritePerCycle` (5 tests: safety_hold, blocked EV, solar-charge-only, normal/uncapped, and already-at-target no-op — each asserting the exact list of writes to the entity, not just the final value, since the pre-fix bug still passed a final-value-only assertion).

## A Forced Working Mode Is Executed From Its Own Slot (issue #1551)

While `select.hsem_force_working_mode` is not `auto` the coordinator skips the planner phase and the load hold, so `CoordinatorData.hourly_recommendation` is `None`. `_async_apply_hardware_writes()` only called `async_apply_battery_settings()` for a recommendation, so a forced mode changed the published state and wrote nothing (applier status `skipped`, `total_writes: 0`). Reported for `batteries_charge_grid`; it held for every forced mode.

**Fix:** `recommendation_resolver.build_forced_recommendation()` returns a copy of the published slot that contains now, labelled with the forced mode, and the working-mode sensor executes that.

**Rules:**

- The forced slot is never stored on `CoordinatorData`: `hourly_recommendation` stays `None` in forced mode. The EV current-limit sensors are unavailable without it, and the coordinator's `_hourly_recommendation` behind it feeds the charge rate learner and the savings tracker.
- The applier sizes writes from the slot's energy, so the forced slot carries it: `planned_grid_charge_power_w()` × slot hours for `batteries_charge_grid`, bounded by `fuse_max_energy_per_slot_kwh()` minus the live house load (zero energy lands on the top-up floor, and on 0 W under the phase limiter), `LiveState.rated_max_discharge_power_w` × slot hours for `DISCHARGE_RECS` (only read by the EV-permission discharge cap of the two `batteries_discharge_*` labels), nothing for the rest (a hold: self-consumption with a 0 W discharge cap).
- A forced `force_batteries_discharge` with `battery_current_capacity_kwh` at 0 is executed as `batteries_wait_mode`: the planner relabels a zero-discharge forcible slot too, and a forcible discharge the inverter ends at once fails its verification every cycle.
- `resolve_current_recommendation()` is skipped and the applier gets a required battery energy of 0 and no wait-mode reserve: both describe the last plan, not the forced mode.
- The gates are the applier's own and unchanged: read-only, degraded mode `error`, the phase limiter, the EV discharge permission (which the applier does not apply to `force_batteries_discharge` and `force_export`, forced or planned). The Error-mode emergency stop gets the forced slot, so a forced grid charge counts as HSEM's own.
- The charge energy only reaches the inverter through the top-up charge power and the phase limiter; with both off a forced grid charge runs at the inverter's own power, like a planned one.
- `LiveState.rated_max_discharge_power_w` is the one place the applier's discharge maximum is derived; patch `models.live_state.resolve_max_discharge_power` in tests.
- Not done: the EV command stays 0 in every forced mode, as before (no planner phase, so no `apply_force_charge_overrides`).

Tests: `tests/sensors/test_forced_working_mode.py` (the builder, and a real forced coordinator cycle fed to the sensor's write pass for every member of `USER_SELECTABLE_RECS`).

## Hardware-Write Task Cancellation Race Could Strand a Working-Mode Transition (issue #951)

**Real bug, confirmed via a production log (2026-09-08, HSEM v6.2.4) showing the inverter stuck in `maximise_self_consumption` for a full 15-minute slot after the recommendation had already changed to `batteries_charge_grid`.** `HSEMWorkingModeSensor._handle_coordinator_update()` unconditionally cancelled the in-flight `_async_on_coordinator_update()` task on every coordinator push, including the ones the dedicated 10s live-power tick (`coordinator_live_power.py::async_monitor_live_power`) fires as bounded corrective replans. `async_apply_battery_settings()` issues up to ~5 sequential hardware writes per cycle, each gated by a `DEFAULT_SETTLE_SECONDS = 10.0` wait inside `async_write_and_verify` (with up to 3 retries) — so a full write sequence can easily outlast the 10s tick interval. The working-mode select write is last in the chain (`applier.py`), making it the most exposed: earlier writes (e.g. max discharge power) had already landed on real hardware while the cancelled task never reached the working-mode write. Cancellation is deliberately silent (`_on_update_task_done` ignores `task.cancelled()` with no log line), which is why no HSEM warning/error appeared for the incident.

**Fix:** mirrors the `_event_update_pending` coalescing pattern already used in `coordinator.py::_async_handle_update`, but applied one layer up, in the entity's task lifecycle rather than the coordinator's own cycle lock. `HSEMWorkingModeSensor._write_phase_active` is set for the full duration of `_async_apply_hardware_writes()` (via `try`/`finally`, so it clears on every exit path including cancellation). While set, `_handle_coordinator_update()` no longer calls `_cancel_update_task()` — it sets `_coordinator_update_pending = True` and returns, leaving the in-flight task alone. `_on_update_task_done()` checks that flag and starts exactly one follow-up task (against whatever is newest on `self.coordinator.data` by then) once the current sequence finishes, so the newer state is deferred, never dropped. Entity unload (`async_will_remove_from_hass`) is untouched — it still calls `_cancel_update_task()` directly and unconditionally, since that hard-cancel is a legitimate teardown safety path, not a routine replan.

**Secondary bug, same report: `sensor.hsem_applier_status_sensor` showed `pending`/`total_writes: 0` moments after a confirmed real write.** `data.apply_summary = combined_summary` is the last line of `_async_apply_hardware_writes()`, mutating whichever `CoordinatorData` object the task captured at start — but the coordinator replaces `coordinator.data` wholesale every cycle, including the bounded live-power-tick replans that fire independently of how long the entity's write task takes. Even with the cancellation race fixed, a newer `CoordinatorData` can still be published (and read by `HSEMApplierStatusSensor`) before the entity's own write task for _that_ cycle has run — its `apply_summary` field starts at the dataclass default of `None` until something writes to it. **Fix:** `coordinator_cycle.py::_async_run_update_cycle` now seeds each new `CoordinatorData`'s `apply_summary` from `self.data.apply_summary` (the previous, still-live snapshot) instead of leaving it implicitly `None`. This makes the field carry forward by reference until a write task actually completes against a live snapshot and overwrites it — the status sensor always reflects the last _real_ write outcome, never a spurious "nothing happened yet" during a window where a write is legitimately still in flight against an older object. No change to `HSEMApplierStatusSensor` itself was needed; it already treats `apply_summary is None` as the correct "never written yet" case, which after this fix is only ever true before the very first hardware-write cycle of an HA session.

**Test-design gotcha discovered while writing the e2e regression:** letting a coalesced follow-up task run to completion against the _same_ `CoordinatorData` object (unchanged `coordinator.data`) makes it a legitimate idempotent no-op pass — everything already matches, so it re-populates `data.apply_summary` with `SKIPPED` results and overwrites the original run's `OK` results (since the field is reassigned wholesale, not merged). A regression test asserting on `data.apply_summary` after also waiting for the follow-up task must capture the summary reference immediately after the _first_ task completes (synchronously, before the next `await` yields to the follow-up task) — see `tests/test_hardware_write_race_regression.py`.

Tests: `tests/test_working_mode_task_lifecycle.py::TestWritePhaseCoalescing` (4 tests: flag lifecycle, mid-write push does not cancel, coalesced push starts exactly one follow-up task, unload still hard-cancels mid-write-phase), `tests/sensors/test_applier_status_carry_forward.py` (4 tests: carry-forward at the `CoordinatorData` level and at the sensor's `state`/`extra_state_attributes` level), `tests/test_hardware_write_race_regression.py` (1 end-to-end test: `batteries_charge_grid` survives a mid-sequence coordinator push and still lands `time_of_use_luna2000` + the force-charge TOU schedule, with only the true HA service-call/state-read boundary faked — every applier function runs for real).

## Savings-Tracker Baseline Cost Is Now a Real Counterfactual, Not a Copy of Actual Import Cost (issue #962)

**`baseline_cost_delta` in `accumulate_savings()` (`coordinator_tracking.py`) used to be `import_cost_delta` — the actual grid-import cost delta from `daily_tracker.actual.grid_import_cost`, which already reflects HSEM's own optimisation (including any avoided import from battery discharge, issue #960).** That made `today_baseline`/`total_baseline` on `sensor.hsem_savings_tracker_sensor` collapse toward the actual cost instead of representing "what a passive, battery-less installation would have paid" — the meaning the docstring already claimed. Flagged in #732, explicitly deferred out of #960/#961's scope.

**Fix:** `baseline_cost_delta` is now computed independently, mirroring the exact elapsed-time-integration pattern used for `discharge_savings_delta` (#960) and `accumulate_forecast_actuals()` (`coordinator_tracking.py:111-118`): live `house_consumption_power_w` / `solar_production_power_w` integrated into kWh via `compute_accumulated_energy()` over the elapsed cycle time (own `SavingsTracker._last_baseline_sample_at` timestamp field, guarded with `math.isfinite` — first cycle after startup credits zero, matching the discharge pattern). `baseline_import_kwh = max(load_kwh − pv_kwh, 0)`, `baseline_export_kwh = max(pv_kwh − load_kwh, 0)`, `baseline_cost_delta = baseline_import_kwh × import_price − baseline_export_kwh × export_price` — unlike the old formula this **can go negative** (net PV-surplus revenue in the counterfactual), which is intentional per the issue's spec, not a clamp regression.

**Dead code removed as a consequence:** `import_cost_delta` and the `SavingsTracker._last_import_cost` field it fed existed _only_ to compute the old (wrong) baseline formula — nothing else read either, so both were deleted rather than left dangling (would otherwise trip `ruff`/`vulture`). `actual_savings`/`missed_savings` (export revenue + charge savings + discharge savings, in `models/savings_tracker.py::accumulate()`) are unrelated and untouched — this issue is scoped to `baseline_cost_delta` only.

**Test gotcha:** an existing persistence test (`tests/test_coordinator_tracking_savings.py::test_accumulate_savings_survives_simulated_restart`) called `accumulate_savings()` three times with an **identical** `now` timestamp and asserted `baseline_cost > 0.0` — that only worked under the old formula (driven by the daily tracker's cost delta, elapsed-time-independent). Under the real counterfactual, zero elapsed time between samples means zero baseline delta by construction, so the test had to start advancing `now` between cycles.

Tests: `tests/test_coordinator_tracking_savings_baseline.py` (baseline exceeds the discharge-discounted actual cost, baseline matches actual with no PV/battery activity, PV surplus goes negative at the export price, first-cycle no-op, missing/NaN house-load or solar-production readings credit zero).

## Solar-Corrector Cross-Restart Double-Counting Fixed by Gating on Its Own Persisted Watermark (issue #973)

**`accumulate_forecast_actuals()` (`coordinator_tracking.py`) used to guard re-learning a finalised forecast-tracker record with a plain in-memory `set[datetime]` (`coordinator.py`'s `_solar_corrector_processed`).** That set was created empty in `__init__` and never seeded from persisted state, so it reset on every Home Assistant restart. Meanwhile `SolarForecastCorrector.mark_processed()` — the only method that advances the corrector's own persisted `_processed_through` watermark — was never called from production code at all, despite the watermark already being fully wired into `to_dict()`/`load_from_dict()` and restored by `HSEMSolarConfidenceSensor.async_added_to_hass()` (`custom_sensors/solar_confidence_sensor.py`). Net effect: every restart re-fed every already-learned, still-finalised `ForecastSlotRecord` that survived in the restored `forecast_tracker` into `update_hour()`/`update_residual()` a second time, double-counting those samples in the per-hour PV correction factors.

**Fix (the "cleaner" option from the issue, not the minimal one):** dropped `_solar_corrector_processed` entirely — from `coordinator.py.__init__`, the `CoordinatorSharedState` protocol (`coordinator_state.py`), the `accumulate_forecast_actuals()` signature, and its `coordinator_cycle.py` call site. The loop in `accumulate_forecast_actuals()` now gates purely on `solar_corrector.processed_through` (`frec.start <= processed_through` → skip) and calls `solar_corrector.mark_processed(frec.start)` immediately after the `update_hour`/`update_residual` pair. Since `processed_through` is restored before the next update cycle runs, a restored corrector correctly skips every slot it already learned pre-restart — see `docs/forecast-accuracy-tracking.md` → "Reboot persistence" for the full restore chain.

Test: `tests/test_coordinator_tracking_solar_corrector.py::test_restored_solar_corrector_does_not_relearn_finalised_slot` — learns one finalised slot, persists+restores the corrector into a brand-new instance (simulating a restart) against the _same_ forecast tracker still holding that finalised record, then asserts the per-hour history length stays at 1 (not 2) after a second `accumulate_forecast_actuals()` call.

## `batteries_discharge_mode` Slot Capped to 0 W and Oscillating Against the Rated Max (issue #983)

**Real bug, reported against 6.3.0 with a register-level timeline** (#978 comments by AndersN76 and Extati): the Huawei `Maximum discharging power` register flipped 2500 W ↔ 0 W six times over ~2 h of an evening discharge window (~44 min at 0 W, ~0.56 kWh of avoidable grid import) while `sensor.hsem_workingmode_sensor` stayed on `batteries_discharge_mode` the whole time. **Explicitly not #939/#941:** that one wrote rated max then 0 W inside the _same_ apply cycle; here the writes are minutes apart and belong to separate replan/apply events, with the #941 single-write-per-cycle fix present and working.

**Root cause — a derivation that is only valid for some labels was applied to all of them.** `applier_caps._primary_battery_hold()` infers "the solved plan explicitly holds the primary battery" from a near-zero `(batteries_charged_kwh, batteries_discharged_kwh)` pair, and `applier.py` turns that into an unconditional 0 W cap. Two facts make that unsound for a schedule discharge window:

1. `planner/soc_simulation.py` relabels **only** `force_batteries_discharge` / `force_export` to `batteries_wait_mode` when the simulated discharge is zero — `batteries_discharge_mode` deliberately keeps its label because it is the user's configured window, not a forced action. So a discharge window whose re-solved `batteries_discharged_kwh` rounds below `PLANNED_ENERGY_ROUNDING_KWH` (0.001 kWh) keeps the discharge label _and_ satisfies the derived hold, without the plan ever having decided to hold.
2. `batteries_discharge_mode` executes as `MaximizeSelfConsumption`, where this cap is a **ceiling the firmware ramps within** from live house load — not a setpoint. Writing 0 W there disables the exact behaviour the mode exists for and contradicts the `Recommendations` enum's own contract for it ("discharge battery to cover house load").

**Why nothing damped it:** the published recommendation never changed, and both existing hysteresis layers key off a _recommendation_ change — plan-level hysteresis (#372) stabilises candidate selection and window hysteresis (#315/#1075) holds current-slot label changes, including strict wait-mode transitions. Nothing guarded this final actuator boundary because the label itself did not change.

**Fix:** new `applier_caps._primary_battery_cap_hold(rec)` — `_primary_battery_hold(rec)` **and** the recommendation is not `batteries_discharge_mode` — used for the discharge-cap decision in `applier.py` only. `_primary_battery_hold()` itself is unchanged and keeps its meaning for `_held_planned_export_is_authoritative()` and the `batteries_wait_mode` working-mode branch (where the two are identical anyway, so that branch is untouched). Every other 0 W path is independent of the hold and keeps immediate precedence: EV permission gating (#797), the planned-EV rate cap and phase-headroom reservation (#816), the solar-charge-only cap (#922), the wait-mode reserve floor (#954), the `current_required_battery_kwh` SoC guard (#592), and the read-only/degraded gates. `force_batteries_discharge` / `force_export` already bypassed this branch entirely.

**Two alternatives considered and rejected, worth knowing if this resurfaces:**

- _Relabel `batteries_discharge_mode` → `batteries_wait_mode` when the solved discharge is zero_ (the reporter's third suggestion, and the symmetrical-looking change to `soc_simulation.py`). Issue #1075 later made strict wait-mode transitions subject to window hysteresis, but this alternative still changes planner semantics and ripples into the charge/discharge schedulers rather than fixing the invalid cap-hold derivation at its source.
- _A slot-scoped actuator latch_ (freeze the current slot's hold decision at slot entry, mirroring `_ev_held_slot_start` / `coordinator_ev_command_stability.py`). Works, but adds cross-cycle state to the applier to damp the output of a mis-derivation instead of removing the wrong input. Keep this option in mind only if a future report shows oscillation on a slot whose _recommendation_ genuinely changes each replan — that is the case the latch would cover and this fix does not.

**`applier.py` size gotcha:** the file was at 29 859 bytes against the 30 KB hard limit, so the helper and its full rationale live in `applier_caps.py` (8.5 KB) and `applier.py` carries a one-line comment plus the call. It is now 29 915 bytes — anything further in that file needs a split first.

Tests: `tests/test_discharge_mode_cap_oscillation.py` (16 tests: `_primary_battery_cap_hold()` unit coverage including the `ev_smart_charging` relabel and wait-mode cases; no 0 W write on a near-zero discharge slot; a hardware cap left at 0 W restored to rated max; the slot still runs `MaximizeSelfConsumption`; an 8-cycle replay of the reporter's timeline with the solved discharge flipping across the materiality boundary asserting **exactly one** cap write; and precedence regressions for unpermitted EV, permitted-EV rate cap, SoC reserve guard, solar-charge-only, and a genuine held Wait slot). Like #939's tests these assert the exact list of writes to the entity, not just the final value — the pre-fix behaviour passes a final-value-only assertion.

## An Idle EV Charger's Standby Draw Held the Discharge Cap at 0 W (issue #1251)

**Bug, reported on 6.3.10 as "the #941/#984 issue is back":** `batteries_discharge_mode`, a planned discharge, and HSEM still wrote `Maximum discharging power` back to 0 W every cycle. It is neither of those two. `applier_caps._ev_is_active_or_planned()` counted any positive `live.ev.power_w` as an active EV, and the reporter's idle charger reads 4 W. An EV without `force_max_discharge_power` then takes the "Huawei discharge disabled while EV active/planned" branch, which is 0 W whatever the slot's label or planned energy. The bug dates from #806 (issue #797, first stable release 6.3.0) and stayed hidden while the reporter's evenings were held in `batteries_wait_mode` by the dynamic floor (#1125, #1227), where the cap is 0 W anyway.

**Rule:** a live EV power reading is a session only above `EV_STANDBY_POWER_W` (50 W, `applier_caps.py`). `live.ev.is_charging` and a positive planned charger command still make the EV relevant on their own, so a session that has not ramped up yet and a command HSEM is about to send are both still gated (#797).

**Known gap:** a charger with no status entity whose power sensor reports kW without a `kW` unit reads as 1.4-22 "W" and is no longer recognised by its draw. `normalize_ev_power_w()` only warns about that while the charging flag is set.

**Triage:** for a "0 W in a discharge slot" report, read the applier's debug line first: it names the cap reason. Then check the EV power entity's idle reading and the EV's discharge permission before looking at the planner.

Tests: `tests/test_ev_standby_power_discharge_cap.py`.

## Entity Gating Needs a Targeted Reload, Never a Blanket One (issue #1139)

**Entity creation is gated at platform setup (issue #859).** `switch.py`, `number.py`, `time.py` and `sensor.py` only create EV/OCPP entities when `hsem_ev_planned_load_enabled`, `hsem_ev_second_planned_load_enabled`, `hsem_ocpp_enabled` or `hsem_ocpp_second_enabled` is on. The options update listener used to only call `coordinator.async_options_updated()`, so flipping one of these in the options flow left the entity set unchanged until a manual reload (reported on 6.3.7 in #1120).

**Rule:** the canonical list is `ENTITY_GATING_CONFIG_KEYS` in `__init__.py`. `async_setup_entry` stores a snapshot on `HSEMRuntimeData.entity_gating`. `async_update_options` compares the current values with it and calls `hass.config_entries.async_schedule_reload(entry.entry_id)` only when one differs. Otherwise it keeps the in-place coordinator refresh. **If you add a new platform gate, add its key to `ENTITY_GATING_CONFIG_KEYS`**, or the new entities have the same bug. `tests/test_init_options_reload.py::test_gating_keys_cover_every_platform_gate` pins the list.

**Never reload on every options update.** HSEM's own switches, numbers, times and the Solcast likelihood selector save their state via `async_update_entry(options=...)`, which fires the same listener. A blanket reload would restart the integration, including the OCPP servers, on every toggle. The snapshot is also updated before scheduling the reload, so a second options write that arrives before the reload runs does not schedule another one.

**Registry entries of a disabled feature are left as unavailable** (not removed like the #979 orphan clean-up), so users keep entity customisations if they re-enable. Revisit only if users ask for them to disappear.

Tests: `tests/test_init_options_reload.py` (each flag on→off and off→on schedules a reload with no in-place refresh; entity-driven writes and unrelated options refresh in place; explicit default is not a change; no double reload; setup snapshot reads options→data→defaults).

## Dynamic Floor Safety Margin Learns Per Day, Against the Floor In Force (issue #1141)

**Bug:** `DynamicDischargeFloor.correct_margin()` is called on every coordinator cycle (`coordinator_planner_phase.py`), but it counted each call as a "day" (`_DAYS_BELOW_FLOOR_TRIGGER = 2`). It also compared the live SoC with the raw, uncapped floor. On any evening where the floor exceeded the live SoC (#1125 / #1140), the margin climbed from 1.15 to 1.50 in 14 calls (~70 min) and then walked back down during the day.

**Rule:** `correct_margin(soc, floor, now=now)` files evidence under `now.date()` and classifies a day only on the first call of a later day. Each call is judged against the **previous call's floor**, which is the floor in force. A shortfall means the SoC was at/above that floor and is now more than `_SHORTFALL_TOLERANCE_PCT` (1 point) below it. A floor the battery was already below is **not** evidence, because #1094 caps it at the live SoC. A gap between observed days breaks the chain. The margin is in memory only and resets to 1.15 on restart or reload; that is documented, not persisted.

**Test gotcha:** a fixture day that ends with the SoC below the floor makes the next day's first call an "unreachable" interval, so that day can't count as well above. Let fixture days recover before midnight.

Tests: `tests/utils/test_dynamic_floor.py::TestMarginCorrection` (288 cycles/day move the margin once, on the day boundary; unreachable floor and a floor jumping above the SoC never ratchet; 1-point tolerance; neutral day and gap reset the chain; clamps).

## Dynamic Floor Releases at an Affordable Grid Refill (issue #1156)

**Bug:** since #1138 the floor-free reference plan does not buy at a cheap night when tomorrow's PV refills the battery anyway. The refill scan credited only planned grid charges, so it ran to the solar surplus and held a 77.5 % floor in the #1125 fixture (0.03 night, full PV). The final plan then imported the evening and cost 0.917 against 0.097 for the reference plan.

**Rule:** `compute_floor()` scans twice. The first pass credits planned charges only; when it leaves no reserve it stands. Otherwise a second pass also credits every _affordable_ slot with `max_grid_charge_kw × hours`. A covering credit ends the bridge as `grid_available` with reserve 0. A planned charge credited to a slot that is not affordable ends the second pass too (#1220). If that pass does not cover the bridge, the first result stands, so the change can only release the floor. Affordable means `price ≤ cheap_refill_price() = min(look-ahead prices) + cycle_cost`, with `None` when no price is finite or the spread is ≤ the cycle cost (flat prices). Prices come from the **reference plan's** slots (`nan` when a slot is not covered). The cycle cost comes from `resolve_cycle_cost()` over the reference input, and the charge power from `battery_max_charge_power_w`.

**Why not break-even or `V`:** both pass the 0.15 night, which must keep the floor. With the fixture at η 0.97 and cycle cost 0.0079, the round trip costs 0.167 against a 0.19 evening, and the `V` test passes any night slot at or below the last day's night mean of 0.163. The min is over the whole 48 h window: a 0.15 night before a 0.12 day is not cheap.

**Gotcha:** coordinator test plans use default `SlotPrice(0.0, 0.0)`, which is flat, so there is no cheap refill. Use `_plan(..., cheap_night=True)` to exercise it.

Tests: `tests/utils/test_dynamic_floor.py::TestCheapRefillPrice` and `::TestAffordableGridRefill`. Also `tests/test_dynamic_floor_reference_plan.py`: `test_cheap_night_without_a_charge_is_the_refill` (coordinator wiring) and `test_cheap_night_with_a_pv_refill_releases_the_floor` (real planner; cost within 0.01 of the reference).

## The Seasonal Fill Books No Energy on the MILP Candidate (issue #1158)

**Bug:** `apply_optimization_strategy(..., unassigned_slots_are_lp_decisions=True)` gated only the discharge-window branch (#1041). Its per-day solar-charge step still labelled every PV-surplus slot the LP left idle (`ec = ed = 0`, `ge > 0`) as `batteries_charge_solar` and wrote the surplus into `batteries_charged_kwh`. `simulate_soc(milp_prepopulated=True)` kept the LP's `grid_export_kwh` beside it, so the published slot counted the same PV as stored **and** exported. The SoC trajectory rose by energy that had been sold, later LP charges were clipped against a battery that filled too early, and the applier drove `MaximizeSelfConsumption` against a planned export. On the stock fixtures up to 4.6 kWh was counted twice in one slot, on `main` and on `v6.3.0-hotfix` alike.

**Rule:** under the flag the fill writes no energy. Step 2 (per-day solar charge) is skipped, and every remaining slot is `batteries_wait_mode` (a held planned export at the applier, #797). `tests/planner/test_seasonal_fill_lp_idle.py::TestLabelOnlyChange` now asserts this directly: every energy field the LP wrote reaches the published MILP plan unchanged. Don't "restore" a solar charge on an LP-idle surplus slot: the LP chose to export there, and #1138's end value `V` already prices stored energy.

**Energy-balance gate:** `plan_consistency.energy_balance_deficit()` computes `(house + ev + ge + ec/η_chg) − (pv + gi + ed·η_dis)`, and `check_plan_self_consistency(..., now=, charge_eff=, discharge_eff=)` reports future slots above `ENERGY_BALANCE_TOLERANCE_KWH` (5 Wh). It is one-sided because curtailed PV is not a slot field. Without efficiencies the gate stays label-only, which is what the synthetic tests in `test_plan_consistency.py` rely on.

**Test gotcha:** `tests/planner/test_solar_charge_no_double_count.py` used a flat 0.20/0.18 import/export price, where storing PV loses money against the cycle cost. Its charge labels only existed because of this bug; the fixture now exports at 0.02.

Tests: `tests/planner/test_milp_fill_no_double_pv.py` (the issue's four-slot reproduction; non-MILP fill unchanged; every published future slot balances within 1e-3 kWh across the stock fixtures × SoC 10/50/100; the gate reports a deficit and ignores unused supply, past slots and a missing efficiency).

## House-Battery Target SoC Is a Two-Stage Solve (issue #1109)

**Feature:** opt-in (`hsem_batteries_target_soc_{enabled,pct,time}`, in the `batteries_excess_export` flow step). Build a reserve towards a target SoC by a daily time using **only PV the normal plan would otherwise export**. Semantics were agreed with the reporter and must not be reinterpreted: no extra grid import, no reduced or replaced grid import, existing discharge unchanged, a deadline and not "charge ASAP", next occurrence only.

**Why two stages:** `ec[t]` mixes grid- and PV-sourced energy (same limitation as #1015). A penalty high enough to outbid export also outbids cheap grid, so a single solve would grid-charge for the target and hold back morning discharge.

**Rule:** `candidate_generator.py` calls `milp/_battery_target.py::solve_milp_with_battery_target`. Stage 1 is the unchanged `solve_milp_with_past_target_reservation`. Stage 2 runs only when stage 1 misses the target at slot `T`, and re-solves with `BatteryTargetRows`: one slack row `−Σ_{k≤T}(ec−ed) − pen ≤ E_0 − E_target` priced at `P`, and grid import **pinned** to stage 1 for `t ≤ T` and **capped** at stage 1 after. `P = min(max_{t≤T} p_exp/η_chg + cycle_cost + ε, P_ev − ε)`. A failed stage 2 returns stage 1 with a warning.

**The pin is exact, not a ±1e-6 band.** The issue text specified a tolerance band. It turns every slot that imported nothing into a `gi[t] ≤ 1e-6·z[t]` grid-direction row, a coefficient at HiGHS's feasibility tolerance. Measured over 300 random days, HiGHS aborted stage 2 with "Solve error" in 23 of 183 solves; the exact pin (`floor == cap == gi_stage1[t]`, and exactly 0 where stage 1 imported ≤ 1e-6) failed in 0 of those and 0 of 569 more. Don't reintroduce a band.

**Pin against the LP column, not the published slot.** `solve_milp` now writes `diagnostics["lp_grid_import_kwh"]` (the raw `gi[t]` solution). The published `grid_import_kwh` is rounded to 3 decimals and re-derived after mutex resolution; pinning to it can make a fully determined slot infeasible.

**Battery export is kept too (issue #1203).** Pinning import is not enough: with `batteries_enable_excess_export` on, stage 2 could raise `soc[T]` by cancelling a sale of battery energy (no PV needed; 4.61 kWh and +1.26 plan cost in the issue's probe). `BatteryTargetRows.grid_export_floor` now lower-bounds `ge[t]` for `t ≤ T` at the stage-1 battery-origin export, read from `diagnostics["lp_battery_export_ac_kwh"]` = `min(ge, η_dis · primary_battery_export)` of the LP solution (`_battery_target_rows.lp_pin_flows`). Bound `ge[t]`, not the `primary_battery_export` column: that column is only an upper bound on the battery's share, so pinning it lets the real export fall by the house-covering discharge. When stage 2 solves without raising `soc[T]`, the stage-1 result is returned unchanged (`stage2_status: no_gain`). 1,000 random days with export on: 0 of 625 stage-2 solves failed, battery export cancelled on 0 days (432 before).

**One spec, two consumers.** `planner/battery_target.py::resolve_battery_target` builds one `BatteryTargetSpec` in `engine_core.run_planner`; it is stored on `CostWeights.battery_target` and passed to `generate_candidates`. `score_plan` adds `battery_target_penalty = P × shortfall` to `score` for every candidate (never `total_cost`), read from `estimated_battery_capacity_kwh` at slot `T` with a 1e-3 kWh tolerance (that field is rounded to 3 decimals).

**Charge-past-target EVs: house battery first** (Option A, agreed on the issue). Stage 2 first solves with those EVs removed, then re-solves with their `past_target_reserved_ac_kwh` taken from that house-first plan. Up to four solves per cycle when both features are active and the target is missed.

**Diagnostics path:** MILP `diagnostics["battery_target"]` → `PlannerOutput.battery_target` (`summarize_battery_target`) → coordinator `_battery_target_diagnostics` (part of the accepted-plan rollback state) → `CoordinatorData.battery_target` → working-mode sensor attribute `battery_target`.

**Test gotchas:** the whole-amp EV lattice delivers slightly more than the bare deadline need, so compare EV energy with `>=`. `make_bare_coordinator` bypasses `__init__`; every new coordinator attribute must be set there too. `no_action` includes PV self-consumption, so on a sunny day it meets the target and carries no penalty.

Tests: `tests/planner/test_battery_target_milp.py` (every acceptance scenario, a 20-seed import-pin property test, bounds capture, EV priority), `tests/planner/test_battery_target_spec.py` (occurrence rollover incl. DST, target kWh, `P`, score, rows), `tests/planner/test_battery_target_engine.py` (disabled is bit-identical; reporter's 63 % day; MILP beats `passive`), `tests/test_battery_target_coordinator.py`.

## Dynamic Floor Credits Planned Charges by Price, Not by Slot (issue #1198)

**Bug:** `_scan_bridge` tested each planned grid charge against the consumption bridged up to the charge's own slot. With several equally priced night slots the floor-free reference solve puts its charge in a different one on each replan, so the floor flipped between the configured minimum and a 24-30 % reserve on consecutive replans (5.0 / 29.8 / 5.0 / 24.0 / 5.0 / 26.6 %), and the executed slot alternated between hold and discharge.

**Rule:** `utils/dynamic_floor_bridge.py::_planned_grid_charges()` credits every planned `batteries_charge_grid` slot at the **earliest bridge slot priced within one cycle cost of it** (the tolerance `cheap_refill_price` uses). The bridge is every slot before the first solar surplus. Charges of one price add up in its first slot; a charge without a finite price is not moved. `next_refill_slot` reports the slot the credit is counted in, not the slot the plan charges in. Do not solve this with a tie-break in the MILP objective or with state from the previous replan (#1140).

**Tests:** `tests/planner/test_dynamic_floor_closed_loop.py` (nine hourly replans through the real `run_planner`; a 48-replan loop takes ~25 s, too close to the 30 s test timeout), `tests/utils/test_dynamic_floor.py::TestPlannedChargePlacement`. Hand-built plans with flat prices now credit their charge in the live slot: price the plan (`_plan(cheap_night=True)`) when a test asserts the refill slot.

## A Planned Grid Charge Ends the Dynamic Floor's Bridge (issue #1214)

**Bug:** a planned grid charge too small to cover the bridge was subtracted from the reserve and the scan ran on to the PV surplus (`reserve = consumption to the surplus − charge`). The reference plan buys what its battery will be short of after the charge, so a battery the floor had kept fuller made the next reference plan buy less: the credit shrank and the floor rose within one bridge (44.9 / 35.3 / 43.4 / 43.7 / 44.8 %), holding the battery in wait mode for five hours.

**Rule:** `_scan_bridge()` ends the planned-charge pass at the **first credited slot**. `_BridgeScan.covered` says whether the credit is at least the consumption before it: covered → reserve 0 (unchanged); not covered → reserve = the consumption before that slot. `refill_type` is `grid_charge` in both cases. The size of a non-covering charge never enters the reserve, and no bridge has a credit inside it, so the profile only declines. The affordable pass (#1156) runs whenever the first pass is not covered, and still adds credits up.

**Why this and not the others:** the reserve must be consumed before the planned charge, or holding it shrinks that charge on the next replan. Dropping the credit but keeping the bridge to the PV surplus pins a 68 % battery under a 77.7 % floor through an export price. Exempting slots priced like the planned charge keeps the dependency (the charge disappears once the floor holds enough: 43.8 → 59.6 %).

**Changed by #1220:** the covered → reserve 0 half of this rule is gone; a planned charge leaves the consumption before it as the reserve at any size (see _The Planned Charge's Size Does Not Release the Floor_ below).

**Follow-ups filed:** #1220 (the covering test is still a step: at 15-minute replans the floor is released and re-armed within one bridge), #1221 (the floor % counts the energy below the hardware floor as reserve, so small bridges are under-reserved), #1222 (a battery below its reserve is held through the bridge's first, dearest hours).

**Gotchas:** whether the reference plan charges at all still depends on the SoC; a battery that can carry the bridge has no planned charge and keeps the full solar bridge (the #1125 0.15-night fixture, unchanged). Count a rise as "within a bridge" only when it starts above the configured minimum; a rise from the minimum is a bridge start (afternoon, or the slot after a grid refill).

**Tests:** `tests/planner/test_dynamic_floor_closed_loop.py::TestFloorDoesNotRiseWithinABridge` (first evening, 12 hourly replans through the real `run_planner`), `tests/planner/test_dynamic_floor_reserve_profile.py::TestFloorProfile` (size of a partial charge does not change the floor), `tests/utils/test_dynamic_floor.py::TestPlannedChargePlacement`.

## Dynamic Floor Bridge Reads Load and PV From the Reference Plan (issue #1187)

**Bug:** `build_dynamic_floor_bridge_slots()` computed `rec.avg_house_consumption_kwh - rec.solcast_pv_estimate_kwh` on the regenerated recommendations. The load there is kWh per slot, but the PV is the **unscaled hourly** Solcast value: `hourly_data_populator/prices_solcast.py` stores it raw on purpose, the planner splits it per slot, and `_apply_planner_output()` copies the per-slot value back only after the final solve. PV was overstated 4× at 15-minute slots and 2× at 30, so the scan found a `solar_surplus` refill hours early (08:30 against the plan's 10:00 in #1125's log) and reserved too little. Hourly slots were right.

**Rule:** the bridge's net load is `plan_slot.avg_house_consumption_kwh - plan_slot.solcast_pv_estimate_kwh` from the reference plan (per slot, corrected, decayed, live-injected; house only, never `estimated_net_consumption_kwh`, which adds planned EV load). A recommendation without a plan slot scales its raw PV by `slot_duration_hours()`. Never subtract `rec.solcast_pv_estimate_kwh` from a per-slot quantity before the final plan is applied.

**Gotcha:** hand-built reference plans in tests must carry `avg_house_consumption_kwh` / `solcast_pv_estimate_kwh` on their slots, or the bridge sees zero load (`_plan()` in `tests/test_dynamic_floor_reference_plan.py` does). The fix raises floors at sub-hourly slots; the #1156 affordable refill is what keeps a cheap night from pinning the battery, so do not ship one without the other.

Tests: `tests/test_dynamic_floor_reference_plan.py::TestBuildBridgeSlots::test_unplanned_slot_scales_the_hourly_pv_to_the_slot` (real populator, 15/30/60 min), `::test_load_pv_and_charge_come_from_the_plan_slot`, and `TestRealPlanner::test_quarter_hour_bridge_ends_at_the_plans_first_surplus` / `::test_quarter_hour_cheap_night_still_releases_the_floor`.

## Price History Fills Missing Prices and Outages (issue #1434)

**Rule:** `models/price_history_tracker.py` (`PriceHistoryTracker`, `.storage/hsem_price_history.json`, 56 days) records the real price pair of every slot that has **started**, as the import and export price sensor themselves published it (`ForecastCoverage.published_import` / `published_export`, never a forecast sensor's overlay), plus the last published prices per side (_held_). `coordinator_price_history.py::async_apply_price_history` runs right after the populator in `_async_collect_and_populate`. The planner gets `PlannerInput.price_profile` (`models/price_profile.py`, pure, 15-minute grid in local time, median per bucket, 6 days minimum since issue #1452, every-weekday fallback).

**Published or prediction (issue #1452):** `raw_today` / `raw_tomorrow` are always published (`PUBLISHED_ATTRIBUTES`); the sensor-state rules in `_published_until` only apply to the other attributes. A predictions-only price sensor is logged once per sensor (`log_latched_warning` in `async_apply_price_history`) and shown per side in the diagnostics dump as `price_sensors` (`ForecastCoverage.price_sensor_content()`).

**Fill order per side** (`planner/slot_price_population.py::_fill_side`): published, profile shifted to the published level (needs 240 minutes of overlap), nearest earlier day, profile with the last known level shift (`PriceProfile.import_level` / `export_level`, kept by `PriceHistoryTracker.anchor_level`, only for a slot that starts within 24 h of the last published slot, issue #1452), profile as recorded, median level, `0.0`. The order, the 6 days and the 24 h come from `scripts/score_price_estimates.py` on a year of real prices; rerun it before changing any of them. The slot stays in `tsi.missing_price_slots`. Never use the profile's absolute level while prices are published.

**Outage:** a side whose price sensor publishes no slot. Its held prices are written to the recommendations; the other side keeps its live prices (`ForecastCoverage.single_sided_prices`, `PricePoint` with `None` on one side). The cause goes to `LiveState.add_degraded_reason` (not `add_missing_entity`, which stops the planner). After `PRICE_OUTAGE_MAX_HOURS` (48) it does become a missing entity. `in_control` in `coordinator_performance.py` is `not missing_entities`, so a reason-only cycle counts.

**Predictions (`PREDICTION_ATTRIBUTES`):** `forecast` (Energi Data Service, Carnot), `predictions` (Open Spot Forecast) and `forecasts` (Amber) are predictions also on the main price sensor. They price slots as before, never enter `published_*` (so never recorded or held), and a sensor that publishes only them is alive, not an outage (`ForecastCoverage.import_predictions_only`). `prices`, `prices_today`, `prices_tomorrow` and `data` hold either, depending on the integration (`docs/price-attributes.md`): `_published_until` in `prices_solcast.py` decides per sensor (`forecast_data: true`, `known_until`, or a series that reaches 60 h past the first slot). Do not move one of them to `PREDICTION_ATTRIBUTES`: that stops the history for Strømligning. In an outage a failed side is covered on its held slots only, so a forecast sensor's prediction there is estimated by the planner and reported missing.

**Gotchas:** never record a future slot, a held price, a forecast sensor value or an estimate. The store is bound to the price entities and units (`set_source`) and dropped when they change. The tracker only writes when something changed (`_dirty`). An empty history must plan exactly as before.

Tests: `tests/test_price_history.py`.

## Uncovered Price/PV Slots Are Missing, Not 0.0 (issue #1196)

**Bug:** `generate_recommendation_intervals` creates every slot with price and PV at `0.0`, the populator only writes covered slots, and `build_planner_input` emitted a `PricePoint` / PV entry for **every** slot. No key was ever absent in the planner, so the #1002 missing-price estimate and the `DataQuality` missing-hour fields never ran in production: until the day-ahead prices publish, tomorrow was planned at `0.0` and `is_complete` was true. The #1002 tests built `PricePoint` lists by hand and never went through the builder.

**Rule:** `populate_price_and_solcast_from_snapshot` returns a `ForecastCoverage` (`models/forecast_coverage.py`: UTC slot starts per field plus `pv_source_configured`). The coordinator stores it as `_forecast_coverage` and passes it to `build_planner_input(forecast_coverage=...)`, which skips the `PricePoint` of a slot without **both** prices and the PV entry of an uncovered slot. `None` (hand-built recommendations, tests) means every slot is covered. Never put the flag on `HourlyRecommendation`: that list is a sensor attribute (#1099). Never default the fields to NaN: the recommendations are read before the plan is applied (dynamic floor, load hold, JSON attributes).

**Gotchas:**

- A published `0.0` or negative price and a `0.0 kW` forecast are data. Test with them.
- PV: no sensor configured means "covered", or every hour is reported on every cycle.
- A price sensor with a numeric state and no recognised forecast attribute (a flat tariff) covers every slot; one with a forecast attribute, even an empty one, keeps its gaps. Read the raw state from `StateSnapshot.sensor_states`, not `LiveState` (3 decimals) (issue #978).
- Hour-granular `SolcastSlot`s that all lie on day 0 make `populate_solcast` use hour-only keys, which reuse today's forecast for every day. With any PV gap the builder therefore emits per-slot entries (`slot_in_day`), which are day-specific. Prices do not have this problem: the builder always sets `slot_in_day`.
- The planner's `missing_inputs` labels do **not** set the degraded mode; that comes from missing HA entities only. `is_complete` is false every morning on a 36/48 h horizon until tomorrow's prices arrive.
- The recommendation's own `import_price` stays `0.0` on an uncovered slot; only the plan uses the estimate.

Tests: `tests/test_uncovered_forecast_slots.py` (real populator -> builder -> `run_planner`).

## Half-Hourly Solcast Data and the Hour's PV (issue #1191, stage 1)

**Bug:** the Solcast sensor can expose `detailedHourly` and the half-hourly `detailedForecast`, both average power in kW. `_populate_from_attributes()` read both, the half-hourly values overwrote the hourly ones, and a slot only took the point whose window contained the slot start (a 60-minute slot never saw the `:30` point). `build_planner_input()` then kept the first slot of each `(day_offset, hour)`. An hour averaging 0.4 kW then 0.8 kW reached the planner as 0.4 kWh instead of 0.6, at every slot interval. Hourly-only sensors were right.

**Rule:** PV population passes `mean_over_slot=True`, so a slot holds the overlap-weighted mean of the source points covering it (a single covering point is stored as is). The builder emits each hour's `SolcastSlot.pv_estimate` as the `math.fsum` mean over the hour's slots. Prices keep start-in-window matching. The planner still receives PV per hour; carrying sub-hourly PV through is stage 2 of #1191.

**Gotcha:** never take "the first slot of the hour" for a quantity a finer source may have written. On affected installs the solar corrector's per-hour factors were learned against the biased forecast and relearn within its four-sample history.

Tests: `tests/test_solcast_subhourly_source.py` (real `populate_price_and_solcast_from_snapshot` and `build_planner_input`; both attributes, half-hourly only, hourly only, attribute order, 15/30/60-minute slots).

## Sub-Hourly PV Reaches the Planner Per Slot (issue #1191, stage 2)

**Unit:** `SolcastSlot.pv_estimate` is **average power in kW** over the entry's period; the docstring on `SolcastSlot` is the one definition. Slot energy = kW × slot hours. For an hourly entry kW and kWh are the same number, which is why the old "hourly kWh" wording worked.

**Rule:** `SolcastSlot` has an optional `slot_in_day` (as `PricePoint` since #720). `coordinator_builder._build_solcast_slots()` emits hour-granular entries when every hour's slots hold one value (hourly source, or 60-minute slots) and one entry per slot when any hour's slots differ. `populate_solcast()` routes per-slot entries through `TimeSeriesIndex.align_slot_pv()` (`(day_offset, slot_in_day)` key, hour-granular fallback, missing slots into `missing_pv_slots`) and hour-granular ones through `align_hourly_pv()` as before. The corrector's factor is still looked up by `slot.start.hour`.

**Gotchas:**

- An hourly source must keep producing `slot_in_day=None` entries: that is what makes its planner input and plan identical to before. Do not "simplify" the builder to always emit per slot.
- Anything that reads `inp.solcast_slots` as `{(day_offset, hour): value}` now takes the last slot of the hour with a sub-hourly source. Take the mean of the hour's entries instead (`tests/test_solcast_subhourly_source.py::_planner_pv_by_hour`).
- The builder cannot tell "no PV data" from "zero PV": uncovered slots still arrive as `0.0`, for prices too. That is issue #1196, not solved here.

Tests: `tests/test_solcast_subhourly_planner.py` (real populator → `build_planner_input` → `run_planner`: 30- and 15-minute sources at 15/30/60-minute slots, energy per hour, both DST days, missing slots, corrector, forecast tracker), `tests/test_time_series_model.py::TestAlignSlotPv`.

## Dynamic Floor Is a Per-Slot Reserve, Not the Model Origin (issue #1188)

**Bug:** the planner held the dynamic floor constant for the whole horizon by moving the battery model's origin up to it (`usable_capacity(rated, soc, effective_floor, max)`). The reserve shrinks every slot and is gone after the refill, so the published plan showed `batteries_wait_mode` with grid import all night while each replan lowered the floor and the battery kept discharging (#1125), and the day after the refill was planned inside `[floor, max]`. A floor at or above the maximum SoC with a full battery also left `usable_kwh = 0`: the MILP was skipped and the passive fallback executed.

**Rule:** the origin is always the hardware floor. `DynamicDischargeFloor.compute_floor_profile()` returns the floor at the start of every look-ahead slot (suffix sums of the same bridge; the first entry is the scalar; the configured minimum from the refill slot on). It reaches the planner as `PlannerInput.dynamic_floor_profile` (`(slot start ISO, floor %)`, matched by UTC instant) and `planner/discharge_reserve.py::apply_discharge_reserve()` writes `PlannedSlot.discharge_reserve_kwh`: the kWh above the hardware floor the plan must hold at the **end** of the slot, which is the **next** slot's floor. Two rules keep it satisfiable without charging: never above the energy held now (the #1094 cap), never rising along the horizon.

**Every consumer reads the slot field:** the MILP as the RHS of its existing lower SoC rows (`b_ub[m + t] = current_kwh - reserve[t]`, no new row or column), `simulate_soc()` as the level greedy discharge stops at, `_validate_candidate()`, the write-out clamps in `milp/_write_results.py` and `validate_primary_inventory()`. The applier reads the live slot's value through `wait_mode_reserve_kwh` (issue #1200), so wait-mode `self_consumption_with_reserve` cannot go below it.

**Gotchas:**

- Do not give the reserve a penalised slack. `p_soc` is 100 x the highest import price, so the solver would grid-charge at any price to climb back to a reserve the battery is below.
- `resolve_soc_bounds_pct()` still returns an "effective floor" (the floor in force now, capped at the live SoC). It is not the origin any more. `battery_target.target_kwh_for_pct` and `_forecast_export_reserve_kwh` measure from the hardware floor.
- `estimated_battery_capacity_kwh` is kWh above the **hardware** floor, with or without the dynamic floor.
- The margin learner must be fed `floor_required_at_slot_end()` (the next slot's floor), not the scalar. The plan follows the reserve down within a slot, so against the slot-start floor every slot of planned self-consumption is a shortfall and the margin walks to 1.50.
- The sensor still shows the floor at the start of the live slot; the live SoC can read slightly below it until the next replan.
- A scalar-only caller (`dynamic_discharge_floor_pct` without a profile) gets a constant reserve, capped at the energy held.
- `planner/milp_optimizer.py` is at 30,485 B.
- The floor itself still flips between replans when the reference plan's night charge moves among equally priced slots (issue #1198, pre-existing).

Tests: `tests/planner/test_dynamic_floor_reserve_profile.py` (profile, per-slot bound, every consumer, real planner at 60 and 15 minutes, export spike, battery below the reserve, all candidates, margin learning), `tests/planner/test_dynamic_floor_reserve_replay.py` (closed loop).

## The Planned Charge's Size Does Not Release the Floor (issue #1220)

**Bug:** a planned grid charge at least as large as the consumption before it released the floor (reserve 0, the #1140 decision); a slightly smaller one reserved all of that consumption (#1214). The reference plan buys what its battery is short of, so the amount depends on the live SoC the floor produced one replan earlier. At 15-minute replans the floor went 30.6 / 5.0 / 5.0 / 24.6 %: released at 22:30, the battery was sold, and the floor was re-armed above an empty battery.

**Rule:** `_scan_bridge()` returns at the first credited planned-charge slot **without comparing the credit**: reserve = the consumption before that slot, `refill_type: grid_charge`. Reserve 0 only when the charge is credited to the live slot. In the affordable pass a planned charge credited to a non-affordable slot ends the scan (returns `none`, so the first scan stands); only affordable slots collect capacity credit and release as `grid_available`.

**Measured (108 hourly scenarios):** release-and-re-arm 14 → 0; cash equal in 93, 0.2–0.5 worse in 15 (all export spike + 0.15 night: the reserve in front of the charge is no longer sold); nothing changes without an export spike.

**Rejected:** judging "covered" by what the battery could take at the plan's own charge price (capacity, not amount). It removes the step at no cost, but any planned charge then releases the floor, and a plan that exports the battery always has one: the MILP export reserve makes it buy its buffer back before the PV surplus. The floor would never block a battery export.

**Gotchas:** `refill_type` for a plan that charges in a cheapest-price night is now `grid_available` (the affordable pass releases it), not `grid_charge`. The floor still alternates between the minimum and the solar bridge inside the charge window at 15-minute replans, when the reference plan's last small charge comes and goes (same published plan either way).

## Dynamic Floor: Conversion and Shortfall Placement (issues #1221, #1222)

**Conversion (#1221):** the floor is the configured minimum **plus** the reserve's share of the span to the maximum SoC: `utils/soc_bounds.py::reserve_floor_pct(reserve_kwh × margin, usable_kwh, min, max)` = `min + reserve / rated × 100`. `apply_discharge_reserve()` reads it back as `rated × (floor − hardware) / 100`, so both directions share the hardware-floor origin. Never convert a reserve as `reserve / usable × 100` read as an absolute SoC: that counts the energy below the hardware floor as reserve (a 1.7 kWh bridge was held as 1.56 kWh) and can exceed 100 %.

**Scalar capped, profile not (#1222):** `effective_floor_pct` (the sensor) is capped at the maximum SoC. Profile entries are **not**: they state the whole reserve, and `apply_discharge_reserve()` needs it to place a shortfall. `min(profile[0], max) == effective_floor_pct`.

**Shortfall placement (#1222):** a battery that holds less than the reserve cannot bridge every slot. `planner/discharge_reserve.py::reserve_bounds_kwh(need, prices, held)` assigns what it holds to the bridge's dearest slots first (each up to `need[t] − need[t + 1]`), and the bound of a slot is what the later slots were assigned. Unassigned (cheapest) slots keep the bound flat: battery held, house imports. Equal prices are assigned latest first, which reproduces the old `min(held, reserve)` bound. A battery holding the whole reserve is bound exactly as before. `apply_discharge_reserve()` therefore runs **after** `_populate_slots` in `engine_core.run_planner` (it reads `slot.price.import_price`).

**Gotchas:**

- Do not cap the per-slot need at the maximum SoC or at the energy held before assigning: a capped profile is flat in its first slots, so a full battery under a long bridge was held through the evening peak.
- The bound is still a lower bound for every candidate (never above the energy held, never rising, no slack), so export and EV charging from the battery below it stay blocked.
- `utils/dynamic_floor.py` is at 28 KB and `planner/engine_core.py` at 29.5 KB of the 30 KB limit; the conversion lives in `soc_bounds.py` and the placement in `discharge_reserve.py` for that reason.
- A test that wants a battery **held** by the floor needs a bridge whose slots cost the same (the #1125 fixture at 25 %: 0.19 until the planned 02:00 charge). At 68 % the live slot is dearer than the night and is served.

Tests: `tests/utils/test_soc_bounds.py::TestReserveFloorPct`, `tests/planner/test_dynamic_floor_reserve_profile.py::TestReserveIsHeldAboveTheHardwareFloor`, `tests/planner/test_dynamic_floor_shortfall_placement.py`.

## When the Dynamic-Floor Reference Solve Keeps the Battery Target (issues #1186, #1207)

**Rule:** `coordinator_dynamic_floor.py::reference_solve_input()` drops the house-battery target from the floor's reference solve when **no EV feature is enabled** (`ev_planned_load_enabled` and `ev_second_planned_load_enabled` both false), and keeps it otherwise. The published plan always has the target as configured.

**Why it is safe without an EV:** since #1203 the target's stage 2 can only hold back PV the normal plan exports, i.e. in a slot with a PV surplus, and the bridge scan never reads past the first such slot. 700 random days (400 hourly, 300 at 15 minutes): floor, diagnostics and profile identical on all. It saves a median 0.44 s (mean 0.77 s) per replan at 15-minute slots with battery export on, 60 ms with it off.

**Why not with an EV:** the import pin fixes `gi[t]`, not its split. On 1 of 400 days with a deadline EV, stage 2 gave the EV 3.45 instead of 3.68 kWh in the live slot and the battery 0.22 kWh; that `batteries_charge_grid` slot was read as a covering refill and a 41.5 % floor went to 5 %. Pinned in `tests/test_dynamic_floor_reference_target.py::TestWhyTheEvCaseKeepsTheTarget`.

**History:** #1186 proposed the same and was rejected (floor 77.72 % with the target, 44.93 % without) by a counterexample that was itself the bug #1203 fixed.

**How to apply:** do not strip another feature from the reference input without a sweep of a few hundred random days that shows the floor unchanged, and build the counterexample from where the invariant's scope ends. A new MILP feature that can move a `batteries_charge_grid` slot in front of the first PV surplus needs the same check.

The planner-phase floor steps live in `CoordinatorDynamicFloorMixin` (`coordinator_dynamic_floor.py`): `_sync_dynamic_floor_enabled()`, `_async_apply_dynamic_floor()`, `_learn_dynamic_floor_margin()`. `CoordinatorPlannerPhaseMixin` inherits it.

Tests: `tests/test_dynamic_floor_reference_target.py`, `tests/test_dynamic_floor_reference_plan.py::TestReferenceSolveKeepsTheBatteryTarget`, `tests/test_coordinator_planner_phase.py::TestFreshPlan::test_reference_solve_drops_the_battery_target_without_an_ev` and `::test_reference_solve_keeps_the_battery_target_with_an_ev`.

## Battery-Target Preference Cost Is a Report, Scored by `score_plan` (issue #1185)

When the house-battery target's stage 2 solves, `milp/_battery_target.py::preference_cost()` scores the stage-1 and stage-2 slots with `score_plan` and the selector's own `CostWeights`, and writes `stage1_cost`, `stage2_cost`, `preference_cost`, `preference_cost_per_kwh` and `terminal_soc_value_delta` into `diagnostics["battery_target"]`. `summarize_battery_target` carries the record to `PlannerOutput.battery_target`, the diagnostics dump and the working-mode sensor attribute.

**Rules:**

- Use `score_plan`, not `cost_helpers.grid_cash_flow_cost`: `score_plan` blocks battery export below `battery_export_min_price` only on no-PV slots, the helper zeroes any export below `export_min_price`. Only `score_plan` makes `stage2_cost` equal the published plan's `total_cost`.
- The weights reach the wrapper as `cost_weights=` / `slot_duration_hours=` through `generate_candidates`; `V` comes from `solve_kwargs["replacement_price_per_kwh"]`. Nothing was added to `milp_optimizer.py`.
- The figure is horizon-wide and recomputed every replan. Never sum it into a daily total; a daily figure needs realised energy.
- `terminal_soc_value_delta` is the selector's terminal-SoC term, not cash. Report it next to the cost; do not net it.
- Coerce to plain `float` before publishing: slot flows can be `numpy.float64`.
- All five keys are `None` unless stage 2 solved and weights were supplied.

Tests: `tests/planner/test_battery_target_milp.py::TestPreferenceCost` (hand-computed: forgone export + cycle cost), `tests/planner/test_battery_target_engine.py` (equals the published `total_cost`; replacing the figure changes no slot and no cost).

## Performance Sensors Score the Last 24 Hours Against Hindsight (issue #1182)

`sensor.hsem_performance_savings_capture`, `..._actual_benefit` and `..._missed_opportunity` are stage 1 of a KPI dashboard. Stages 2 (battery and solar utilisation) and 3 (EV charging efficiency) add KPIs to the same record.

**Layout:**

- `planner/hindsight_scoring.py` holds the definitions and is the only copy: `tests/backtest/scoring.py` imports it. Never re-define regret, potential, savings or capture anywhere else.
- `models/performance_record.py` (`PerformanceSample`, `PerformanceSlot`, `PerformanceScore`) and `models/performance_tracker.py` (accumulation, retention, period rollups, persistence).
- `models/performance_charger.py` (`ChargerSample`, `ChargerRecord`, `ChargerPiece`): one EV charger per cycle and per slot, split out of the record module for the file-size limit.
- `utils/performance_scoring.py` turns slots into a `RealizedWindow` and applies the guards. `coordinator_performance.py` feeds the tracker and runs `evaluate_performance` in the executor.

**Rules:**

- **Battery flows come from SoC deltas, not from battery power or energy meters.** The default cycle is 5 minutes, too coarse to integrate a power reading, and the signed battery power entity is optional and only read with phase-aware charging on. `battery_flows_from_soc` inverts the hindsight battery model, so the realized trajectory equals the measured SoC and a window ends exactly where the battery was. On the committed days the capture differs from the energy-meter backtest by about 7 points; `scripts/backtest_score.py --battery-flows soc` reproduces the device's numbers exactly.
- **Actuals sample a price at the middle of the slot, SoC at its start.** `tests/backtest/actuals.py::slot_prices_from_readings`. In recorded HA history the price sensors change one to two seconds after the slot boundary (6011 of 6114 changes), so a start-of-slot sample returned the previous slot's price and every realized price was one slot late. The committed actuals and all pinned backtest numbers were rebuilt from raw history when this was fixed.
- **The oracle respects the user's export settings.** `SiteLimits.battery_export_enabled` (`excess_export_enabled`) and `battery_export_min_price` (max of `export_min_price` and `battery_export_min_price`, against the raw price) cap grid export at the slot's PV surplus. The depreciation-based export threshold is HSEM policy and stays out. This changed the backtest too: a site with battery export off no longer shows the forbidden arbitrage as planner error.
- **Limits are widened to the realized flows, never tightened**, including the export cap on a blocked slot. That is what makes regret ≥ 0 by construction.
- **The evaluation never touches a cycle.** `async_track_performance` is the last statement of `_async_run_update_cycle`, swallows every exception, and starts the solve with `hass.async_create_background_task`; the executor gets a detached `PerformanceRequest`. Do not call `async_update_listeners()` from the task: it would re-run the applier. The sensors pick the result up on the next cycle.
- **A period is a ratio of sums** over the persisted daily scores (`sum_scores` over `SUMMED_FIELDS`), never a mean of percentages. A new KPI adds its additive quantities to `SUMMED_FIELDS`.
- **Missing is not zero.** An interval lacking a grid meter, the SoC or the left-endpoint prices adds no coverage; a slot needs 90 % coverage and a window every slot. A day unscored only for `no_site_limits` is not stored, so it is retried.
- **Persistence.** Saved at most every 120 s plus after each evaluation; the last sample is part of the file, so a restart shorter than the 10-minute gap tolerance minus that loses nothing.

**Stage 2, the battery / solar split (issue #1270):** one more solve, `RealizedWindow.oracle(end, pv_as_realized=True)`, holds the PV surplus handling of every slot as it happened (`pv_charge_bounds()`: surplus partly stored → charge fixed to what was stored; stored in full → charge at least the surplus; no curtailment) and optimises grid charging and discharging. Its feasible set contains the realized run and is contained in the oracle's, so `oracle ≤ pv_as_realized ≤ realized` and `battery_loss = realized − pv_as_realized`, `solar_loss = pv_as_realized − oracle` are both ≥ 0 and sum to the regret exactly. Both utilisations are `1 − loss ÷ potential` with the stage-1 potential, so their shortfalls add up to the capture's.

- A further attribution must keep that shape: a restricted oracle between two existing ones, never a free-standing counterfactual, or the parts stop adding up.
- `pv_as_realized_cost` is `None` on scores from before the split and when only its solve failed (`breakdown_reason: breakdown_unsolved`); the stage-1 figures are published regardless. Period figures for the split are summed over the days that carry it (`breakdown_days`), with those days' own potential.
- `solve_hindsight_oracle(min_charge_kwh=...)` exists for this: a lower bound on the per-slot charge, which also forbids discharging in that slot.

**Stage 3, EV charging timing (issue #1271):** `planner/hindsight_ev.py`. Per charger, a session is a run of consecutive slots that are plugged in, managed (EV planning on, smart charging on, "force charge now" off) and have observed energy, cut at charge deadlines; `ev_sessions()` builds them from the per-charger `ChargerRecord`s (`models/performance_charger.py`). `score_ev()` solves two more oracles with the battery optimal and the same end energy: the **joint oracle** (session energy as `ShiftableLoad`s, which `solve_hindsight_oracle(shiftable=...)` places itself) and **plug-and-charge** (every session at full power from its first slot). `ev_missed = oracle − joint ≥ 0`, `ev_potential = plug − joint`, `ev_efficiency = 1 − missed ÷ potential`.

- The EV figure is on top of the stage-1 missed opportunity, which keeps the EV as fixed load: `realized − joint = battery_loss + solar_loss + ev_missed`. Do not fold it into `missed_opportunity`.
- The EV is scored against an optimal battery, not the realized one. That is what keeps the parts additive.
- The window's net load already contains the EV energy; the joint solve subtracts the session energy and hands it to the oracle as loads. Never add a shiftable load without removing it from the net load.
- Sessions need `live.ev.is_connected` (the raw connected sensor), not `live.ev_planned_load_connected`, which is `True` when no connected sensor is configured and would make the whole day one session.
- The plug-and-charge run widens the import cap by what it adds per slot, so a fuse limit cannot make the baseline infeasible.
- `sensor.hsem_performance_ev_charging_efficiency` is only created when `hsem_ev_planned_load_enabled` or `hsem_ev_second_planned_load_enabled` is set; both are entity-gating keys (#1139), so toggling them reloads the entry.
- Not validated on a real installation: the committed days have no EV series.

**Test harness:** `tests/conftest.py` replaces the cycle's `async_track_performance` with an `AsyncMock` for every test. Cycle tests run on a `MagicMock` Home Assistant, where the real function wrote `MagicMock/mock.config.config_dir/.../hsem_performance_history.json` into the working tree. Test the real function through `tests/test_coordinator_performance.py`.

Tests: `tests/planner/test_hindsight_scoring.py`, `tests/models/test_performance_tracker.py`, `tests/utils/test_performance_scoring.py`, `tests/test_coordinator_performance.py`, `tests/custom_sensors/test_performance_sensors.py`.

## `hsem.what_if` Replays Recorded Days With Another Battery (issue #1432)

- The performance tracker keeps slots for 50 hours and only a score per day after that. A replay needs the slots, so `models/what_if_history.py` (`RecordedDay`, `WhatIfHistory`) keeps the meter readings of each complete local day for 90 days in `.storage/hsem_what_if_history.json`. `coordinator_what_if.async_record_days` fills it from the same `PerformanceRequest` that scores the day; it is saved only when a day is new or changed, so an evaluation that keeps failing does not rewrite the file every slot.
- `utils/what_if.py::run_what_if` is pure and blocking. Per day: `RecordedDay.performance_slots()` → `realized_slots` → `realized_window` → `meter_contradiction`, then `solve_hindsight_oracle` once for the configured battery and once per scenario. Never write a second simulator or a second load reconstruction for this.
- A scenario is a `SiteLimits` derived from the configured one (`WhatIfScenario.site`). Usable capacity scales `rated_kwh`, the SoC limits stay.
- Start and end energy are carried over counted from the end-of-discharge floor and capped at the scenario's capacity. Extra capacity starts each day empty.
- Battery wear enters through `solve_hindsight_oracle(throughput_cost_per_kwh=...)`. `HindsightRun.cost` stays the grid cost; the what-if adds wear itself. Scores never pass a wear.
- A day counts only when every scenario of the call solved, so all rows cover the same days.
- Single flight is process-wide: `coordinator_what_if._Flight.cancel` (a `threading.Event`, `None` when idle), not a coordinator attribute, so a reload cannot start a second replay. `async_run_what_if` shields the executor job, sets the event when the caller is cancelled, and frees the slot in the job's done-callback: only when the thread has returned. Teardown calls `shutdown_what_if()`. The run checks the event before each day and before each solve.
- The replay has its own single-worker `ThreadPoolExecutor` (`_Flight.executor`, issue #1454), never `hass.async_add_executor_job`: a run of minutes must not hold a worker of the shared pool the planner jobs use. `_executor(hass)` makes it on first use and listens once for `EVENT_HOMEASSISTANT_STOP`, because a stop does not unload the entry. `shutdown_what_if()` cancels, removes the listener and shuts down without waiting. If the submit raises, `async_run_what_if` frees the slot itself: no job means no done-callback.
- `async_record_days` compares days with `RecordedDay.matches`, never with the dataclass `==`: a day loaded from disk is rounded, a fresh one is not. `matches` allows one unit of the last stored decimal per reading.
- Payback is `investment ÷ grid_savings_per_year`. Never divide by a wear-inclusive figure: `resolve_cycle_cost` is the purchase price spread over the battery's life, so that charges the battery twice. `savings_after_wear` is reported next to `grid_savings`. No yearly figure below `MIN_DAYS_FOR_YEARLY` compared days.
- A scenario's per-slot power cap is its own limit plus what the meter read above the configured limit (`_power_caps`), for both sides. An identical scenario must save exactly nothing.
- `RecordedDay` stores `rated_kwh` and both efficiencies of its day; `replay_day` rebuilds the load with them and solves both sides with the day's limits (below). A day is not recorded before `PerformanceRequest.site` is known.
- Since issue #1455 a `RecordedDay` also holds `limits: DayLimits | None` (end-of-discharge SoC, max SoC, charge and discharge power). `replay_day` solves every side with `WhatIfScenario.site_on(day, request.site)`: the scenario's rated capacity is scaled against today's site, then both sides get the day's SoC window, so a moved SoC limit is never credited as capacity and `extra_capacity_kwh` (today's terms) stays consistent with the solves. Never apply an absolute `usable_kwh` to the day's window. `limits is None` (a version 1 day, or a rebuilt day) means today's limits and is counted in `days_on_todays_limits`. History schema is 2; `READABLE_SCHEMAS` keeps version 1 readable.
- Days without a measured record are rebuilt per call from hourly statistics (`utils/what_if_rebuild.py`, `coordinator_what_if.async_rebuild_days`), never stored. A rebuilt day is a `RecordedDay` with `from_statistics=True`, flat SoC at the floor and the grid flows the load and PV leave, so the same replay code derives the statistics' load. Do not add a second replay path for it.
- A day is rebuilt only with a real price for every hour: `WhatIfHistory.prices` (hourly, UTC, kept `MAX_HISTORY_DAYS` = 365 days, filled in `async_record_days` from `PriceHistoryTracker.hourly_prices()` for hours before today so the file is written once a day) plus the live price history. Skips are `price_incomplete` and `statistics_incomplete`. Statistics come from `coordinator_energy_backfill.async_read_house_and_pv` (house and PV only), shared with the energy backfill. With a PV source configured, a day with no PV hour, or a gap between its first and last PV hour, is skipped; only the hours outside them count as zero (Huawei inverters are unavailable at night). The kept prices carry `price_source` and are dropped by `price_history_tracker.price_source_differs`, the one rule shared with `PriceHistoryTracker`.
- `run_what_if` replays measured days first, newest first, then rebuilt days, and sorts the compared days by date for the response, so the time limit cuts the weakest data.
- The response splits each row into `measured` and `from_statistics` and lists `months_compared`. The headline figures and the payback cover both groups.
- A run is bounded: `RUN_TIME_LIMIT_S`, checked before every solve through `replay_day(out_of_time=...)` so a run passes it by one solve at most (days not reached or not finished are `run_time_limit`), `oracle_timeout` is told apart from `oracle_unsolved` by the solve's elapsed time, and `PAUSE_BETWEEN_DAYS_S` sleeps between days. scipy's HiGHS releases the GIL during a solve.
- The service lives in `services_what_if.py` and is read-only: no hardware write, no planner cycle, no tracker write.

Tests: `tests/models/test_what_if_history.py`, `tests/utils/test_what_if.py`, `tests/test_coordinator_what_if.py`, `tests/test_services_what_if.py`, `tests/utils/test_what_if_rebuild.py`.

## Battery Power Is Read Without the Phase Limiter Too (issue #1266)

`LiveState.huawei_batteries_charge_discharge_power_w` used to be collected only under `cfg.phase_aware_charging_enabled`, so `accumulate_savings()`'s discharge savings (issue #960) were always zero on every installation without the limiter. `state_collector.py` now reads the entity on every cycle: with the limiter on through `_read` (a failed read is a missing entity, as before), otherwise through `_read_optional` (unconfigured or unavailable is `None` and degrades nothing).

**Rules:**

- A reading that is required by one opt-in feature and merely useful to another is read with `_read` or `_read_optional` depending on the feature flag. Do not gate the read itself on the flag.
- The other consumers (`phase_charge_limiter.py`, `phase_charge_transition.py`, the applier's debug line) check `cfg.phase_aware_charging_enabled` themselves; a non-`None` reading with the limiter off changes nothing for them.
- A test that sets a `LiveState` field by hand does not prove production fills it. `tests/test_coordinator_tracking_savings_discharge.py` now goes through `async_collect_live_state`.

## Meter-Based Trackers Are Fed Every Cycle, Not Only When Planning (issue #1267)

`accumulate_daily_plan_actuals`, `accumulate_financials` and `accumulate_savings` used to be called from inside `_run_planner_phase`, which the cycle only enters when the force mode is `auto`, no entity is missing and the load forecast is ready. In any other cycle the trackers were not fed: `FinancialTracker` then dropped the whole period as a stale gap (grid cost of a forced afternoon missing from `sensor.hsem_import_cost`), and `SavingsTracker`'s `missed` side (`switch_on=False`) was unreachable, so `today_missed` was always 0.

**Fix:** `coordinator_meter_tracking.py::async_accumulate_meter_trackers` is called from `_async_run_update_cycle` right after the planner-phase branch, with `planner_output_to_commit` (which is `None` when the phase did not run). `accumulate_daily_plan_actuals` and `accumulate_savings` take `output: PlannerOutput | None`: without a plan the daily tracker's plan side and the charge savings are skipped, everything else accumulates.

**Rules:**

- Anything that only needs the meters, the prices or the battery belongs in the cycle, not in the planner phase. Before adding an accumulator to `_run_planner_phase`, ask whether it should stop when a mode is forced.
- Each tracker keeps its own `try/except`; one failing must not starve the others or fail the cycle.
- The call is inside the cycle's `try`, before publication, so the published `CoordinatorData` carries this cycle's totals. A stale or failed cycle feeds nothing, as before.
- "Missed" savings are export revenue and discharge savings booked while the force mode is not `auto`. That is the definition in `SavingsTracker.accumulate`; whether it is the most useful one is a separate question.

**Test harness:** `tests/coordinator_fixtures.py::use_temp_config_dir` points a mock `hass.config.config_dir` at a throwaway directory; `make_real_coordinator` applies it. Without it every full-cycle test now writes `MagicMock/mock.config.config_dir/<id>/.storage/hsem_financial_history.json` into the working tree.

Tests: `tests/test_coordinator_meter_tracking.py` (forced periods, missed savings, regression against the old call sequence, failure isolation, and two tests through the real `_async_run_update_cycle`).

## One Atomic JSON Writer for Every History File (issue #1269)

`FinancialTracker`, `SavingsTracker`, `DailyPlanVsActualTracker` and `PredictionTracker` each carried a private copy of the same write (temp file in the target directory, `os.replace`, unlink on failure). They now all call `utils/persistence.py::write_json_history_file(path, data, indent=...)` through `asyncio.to_thread`, as `PerformanceTracker` does.

**Rules:**

- A new history file is written with `write_json_history_file` and restored with `async_load_history` (see the next section). Do not add another `mkstemp` to the code base: `grep -rn mkstemp custom_components` must only find `utils/persistence.py`.
- The on-disk format did not change: financial, savings and daily history pass `indent=2`, the prediction and performance history are compact.
- The directory is created inside the writer, in the thread. A directory that cannot be created is now a `False` from `save_history()` (logged by `persist_all_trackers`), where it used to raise out of the tracker.
- Tests patch `tempfile.mkstemp` / `json.dump` / `os.replace` globally, so they keep working whichever module does the write.

Tests: `tests/test_tracker_history_writers.py::TestOneSharedWriter`, `tests/utils/test_persistence.py::TestWriteJsonHistoryFile`.

## A History File That Failed to Load Is Never Overwritten (issue #1446)

`read_json_history_file` returned `None` for a missing file and for a failed read alike. A tracker then started empty with its path set, and the next save replaced the file.

**Rules:**

- A tracker restores its own file with `await async_load_history(Path(self.history_file), restore)` from `utils/persistence.py`. `restore` takes the parsed dict. Do not call `read_json_history_file` from a tracker: it is the read-only reader for the backup and the debug export.
- Missing file: empty tracker, no warning.
- `OSError` on stat, open or read: the file stays, the path goes into `_PENDING_LOADS`, and `write_json_history_file` returns `False` for it. `ensure_history_loaded(tracker)` retries `tracker.load_history()`; `persist_all_trackers` calls it before every save and skips the tracker silently while the file is still unreadable. `DailyPlanVsActualTracker._save_record_to_history` calls it before it appends.
- Invalid JSON, not an object, not a regular file, too large, or a `restore` that raises: the file is moved to `<name>.corrupt-<UTC timestamp>` by `set_aside_history_file`, then a new one may be written. If the move fails the path is pending.
- One warning per file, from `utils/persistence.py` through `HSEM_LOGGER`. The logger does not propagate, so tests patch `persistence._LOGGER.warning` instead of using `caplog`.
- Every tracker in `TRACKER_REGISTRY` needs `history_file` and `load_history()` (the `Persistable` protocol). Guard `load_history()` with `if not self.history_file: return`: `Path("")` is the working directory.
- A late successful load: `DailyPlanVsActualTracker` keeps the records added while the file was unreadable (the file wins for a day in both), `SavingsTracker` adds the file's totals and days to what it collected (it counts from zero until loaded, so `_restore` adds), `WhatIfHistory` merges. The `restore_from` trackers and the learner replace the in-memory state with the file, as a restart would.
- `accumulate_daily_plan_actuals` calls `ensure_history_loaded` every cycle: the daily tracker is not in the registry and saves once a day.
- The `.corrupt-` stamp has microseconds. HSEM does not delete these files.

Tests: `tests/test_history_load_failure.py`.

## `utils/dynamic_floor.py` Split Into State and Bridge Arithmetic (issue #1274)

`utils/dynamic_floor.py` had grown to 35 KB. The stateless functions (`cheap_refill_price`, `_cycle_cost_tolerance`, `_export_buffer_buy_back_kwh`, `_planned_grid_charges`, `_cheap_window_slots`, `_BridgeScan`, `_scan_bridge`, `_floor_profile`) moved byte-for-byte into `utils/dynamic_floor_bridge.py` (17 KB); `DynamicDischargeFloor` and the margin-learning constants stay in `utils/dynamic_floor.py` (19 KB) and import what they call.

- A new bridge rule goes into `dynamic_floor_bridge.py`; anything that touches the learned safety margin goes into `dynamic_floor.py`.
- Sections above that say "`utils/dynamic_floor.py`" for one of the moved functions predate the split.

## The Bundled Dashboard Has a Performance View (issue #1284)

`dashboards/dashboard_en.yaml` has a second view, **Performance** (`path: performance`): the performance tiles, a Status card, a Periods table (24 h / yesterday / 7 d / 30 d), and two Plotly Graph cards fed from the sensors' `daily` attribute (the newest 30 completed days, `DAILY_ATTRIBUTE_DAYS`, unrecorded). `hsem.create_dashboard` copies the whole file, so a view needs no service change.

**Rules:**

- The dashboard cannot be rendered in the test environment. `tests/test_dashboard_performance_view.py` is the substitute: it renders both Markdown templates with a sandboxed Jinja environment against the attributes a real `PerformanceTracker` publishes, and checks every `day.<field>` a chart's `fn` filter reads against the keys of a `daily` entry. A card added to the view must be covered there.
- Markdown templates use plain Jinja plus `state_attr` only (no `as_timestamp`, `states.sensor.x`, …), so that test can render them without Home Assistant.
- Every reason code the sensors can publish needs an entry in the Status card's `why` map; `test_every_reason_the_sensors_publish_is_put_in_words` fails when a new `REASON_*` constant has none.
- `docs/dashboard-setup.md` embeds the full YAML for a manual import. It had silently drifted from the bundled file (a whole series was missing); `test_the_docs_carry_the_same_dashboard` now compares the two as parsed YAML. After editing the dashboard, copy the file into the docs' code block.
- A period with no scored day publishes amounts of `0.0`; the table blanks those columns itself (`week if week.get('scored_days') else {}`).

## `vol` Comes From `utils/schema.py`, Not From `voluptuous` (issue #1289)

Home Assistant 2026.10 replaced voluptuous with probatio (a drop-in with the same API). Its signatures name `probatio.Schema`, and `homeassistant/__init__.py` calls `probatio.compat.install_as_voluptuous()`, which aliases `voluptuous` to probatio in `sys.modules` for integrations that still import it. So HSEM kept working at runtime, but mypy reported every schema handed to Home Assistant as the wrong type: 35 errors, and `main`'s quality gate was red from the dependabot bump (#1287) on.

**Rules:**

- Import `vol` with `from custom_components.hsem.utils.schema import vol`. Never `import voluptuous` or `import probatio` in another module; `tests/utils/test_schema_compat.py` fails if one does.
- `utils/schema.py` imports **voluptuous at runtime** and **probatio under `TYPE_CHECKING`**. Do not import probatio at runtime: `hacs.json` on `main` declares 2026.10.0 since #1354 because of this alias, so the Marketplace never offers a `main` release to an older core, and a runtime import would gain nothing while coupling the module to probatio's import path. (The frozen 6.3.x line allowed cores without probatio, which is where the rule came from.)
- A dependabot bump of `homeassistant` can turn the gate red without touching HSEM's code. Its "Quality gates" check must be green before it is merged; #1287 was merged red and every later commit on `main` inherited it.
- The devcontainer image can be behind the pinned requirements (it had Home Assistant 2026.8.3 while `requirements.txt` pinned 2026.10.0). When CI and a local run disagree, build an isolated environment from the requirements files (`uv venv /tmp/...`, `uv pip install -r requirements.txt -r requirements_test.txt -r requirements_lint.txt`) and run `./scripts/quality.sh` with it first on `PATH`. Do not upgrade the shared container from inside a session.
- An "INTERNAL ERROR" from mypy right after switching interpreters or mypy versions is a stale cache: clear `/tmp/hsem-cache/mypy/<worktree>`.

## Core `homeassistant.util.ssl` Server Helpers Changed in 2026.11 (issue #1370)

Home Assistant 2026.11 (home-assistant/core#183916) removed `server_context_modern()` and `server_context_intermediate()` from `homeassistant/util/ssl.py` and replaced them with `server_context(profile: SSLProfile)` (`MODERN_V4`, `INTERMEDIATE_V4`, `MODERN_V6`, `INTERMEDIATE_V6`), with no shim for the old names. HSEM imported the old name at module level in `utils/ocpp_tls.py`, and because `__init__.py` reaches that module through the coordinator mixins, the whole integration failed to import on 2026.11.0 even with OCPP disabled. CI did not see it: `requirements.txt` pinned 2026.10.4.

**Rules:**

- Build the OCPP server context through `ocpp_tls.modern_server_context()`. It calls `server_context(SSLProfile.MODERN_V4)` when the core has it and falls back to `server_context_modern()` on 2026.10 (the `hacs.json` floor). `MODERN_V4` is the same configuration as the old helper (TLS 1.2 floor, server cipher preference, identical cipher list); `MODERN_V6` is TLS 1.3 only and would lock out embedded charger TLS stacks.
- The helper reads the core module untyped (`core_ssl: Any = ha_ssl`), so mypy passes on whichever core is pinned; drop the fallback when `hacs.json` and `OLDEST_SUPPORTED_HOMEASSISTANT` move past 2026.10.
- The same release made `device_class` a required keyword-only parameter of `IntegrationSensor.__init__` (home-assistant/core#174545); earlier cores reject the keyword. `custom_sensors/integration_sensor.py` inspects the parent signature and passes `device_class=None` only when it exists (None keeps deriving the class from the source sensor), the same way it drops `hass` for 2026.8+. Both were found by running the suite against 2026.11.0; the pinned CI run cannot see either.
- `DeviceInfo` became a dataclass with dict-style access in 2026.11 (`info["identifiers"]` and `"name" in info` still work, `isinstance(info, dict)` does not). Tests check membership, never the type.
- `.github/workflows/next-core.yml` (issue #1372) runs mypy and the suite daily against the newest core pre-release (`pip install --pre --upgrade homeassistant`); it never runs on a pull request, so it cannot be a required check. On failure `scripts/next_core_report.py` builds the body and the job opens or comments on one issue per core version titled `chore(ci): test suite fails on Home Assistant <version>`. When that issue appears, fix HSEM before the stable release and keep both cores working.
- A core release can remove a name HSEM imports at module level without any HSEM change. When a new monthly core ships, run the full suite once against it in an isolated environment (`python -m venv /tmp/ha<ver>` + `pip install homeassistant==<ver> -r requirements_test.txt`, then `/tmp/ha<ver>/bin/python -m pytest -o addopts="" tests/`) before relying on the pinned CI run.

## Home Assistant Marketplace Replaces HACS (issue #1354)

Home Assistant 2026.11 ships HACS in core as the **Marketplace** (Settings → Marketplace). Existing HACS installs migrate on the first start; HSEM is not in the hacs/default catalog, so new users add it with **Add from link**. The maintainer decides on the catalog PR (it must come from the owner's personal account).

**What the Marketplace reads, verified against `homeassistant/components/marketplace` on 2026-11-03:**

- `hacs.json` is downloaded **from the release tag** (`raw.githubusercontent.com/<repo>/<tag>/hacs.json`) for every install, and the release is refused when `homeassistant` is newer than the running core (`_check_minimum_version`, AwesomeVersion comparison). `main` declares `2026.10.0` (probatio alias, `utils/schema.py`), `v6.3.0-hotfix` declares `2026.9.0` (the line was released against 2026.9.1 and never tested below it). The tests in `tests/test_marketplace_metadata.py` pin each branch's floor; bump it when the code starts needing a newer core.
- The version shown and compared is the **release `tag_name`** (`v7.0.0`), never the manifest `version`. The manifest `version` only has to be loadable (CalVer/SemVer/SimpleVer/BuildVer/PEP 440); `7.0.0-beta7` is. So a tag with a leading `v` and a manifest without one is fine.
- With `zip_release`, the files come from the `hsem.zip` asset, but `manifest.json` is also read **from the tagged tree** for `domain`, `name`, `codeowners` and `config_flow`. `release.yml` commits the version bump after the tag, so the tagged tree's manifest carries the previous version; that is harmless because the version is not read from it. Do not "fix" the release flow for this.
- Dashboard resources move from `/hacsfiles/` to `/local/community/`; the old path still loads, with a repair. Docs use the new path.

**HACS action (`hacs-validate.yml`):** the `brands` check passes with `custom_components/hsem/brand/icon.png` (256 px) and `icon@2x.png` (512 px), copied from `home-assistant/brands`; the `ignore: "brands"` is gone, and the catalog does not accept ignored checks. `manifest.json` carries `categories: ["energy.solar_batteries", "energy.ev_charging"]` (one to three known categories). hassfest rejects a parent category next to its subcategory (`energy` with `energy.ev_charging`), so never add the parent.

## Sub-Slot Planned Energy Executed Proportionally (issue #1364)

A planned charge or discharge smaller than one slot used to execute as a
full slot at rated power: `batteries_charge_grid` only set the TOU
force-charge window and left `maximum_charging_power` at the user's value,
and `batteries_discharge_mode` runs MaximizeSelfConsumption at live house
load whatever the planned amount. On 2026-11-03 that turned a planned
1.02 / 0.05 / 0.28 kWh sequence into +1.16 / −0.51 / +1.09 kWh and three
replans of flapping before the evening peak.

Rules now:

- **Charge:** `custom_sensors/applier_charge_power.py` writes
  `maximum_charging_power = clamp(planned_kwh / slot_hours, floor, max)` for
  the live `batteries_charge_grid` slot and restores `max` on every other
  label. `max` is the number entity's `max` **attribute**
  (`LiveState.huawei_batteries_max_charge_power_limit_w`), never the
  commanded state — the same feedback-loop rule as the discharge cap
  (#592). `coordinator_builder._resolve_max_charge_power_w()` plans against
  that attribute while the scaling is on. Floor =
  `hsem_batteries_topup_min_power_pct` (default 10 %, 0 = off, HSEM never
  touches the entity). Slot-average rate on purpose: a remaining-time rate
  would amplify the integer-percent SoC noise in the re-solved amount.
- **Discharge:** `planner/executable_minimum.py` clears a live-slot
  `batteries_discharge_mode` / `_window_mode` discharge below
  `EXECUTABLE_DISCHARGE_FRACTION` (0.25) × what self-consumption would
  deliver — `min(net load, max_discharge_per_slot, current_kwh)` — and
  relabels it `batteries_wait_mode`, in `candidate_generator` right after
  the MILP write-out and before the SoC simulation, so the energy balance
  and cost identity hold. The bound is the deliverable amount, **not** the
  slot maximum: a first draft used `0.25 × max_discharge_per_slot` and
  cleared every normal discharge of a low-load house (0.2 kWh/slot against
  a 1.25 kWh slot maximum), which showed up as a recorded-day attribution
  flipping sign and the dynamic-floor night tests losing their discharge
  label. Not a config option: it would need a `PlannerInput` field and a
  corpus refresh. Keeps the #983 exemption: no 0 W ceiling on a
  discharge-mode slot.
- **Hysteresis:** `CoordinatorData.current_slot_held` (published on the
  working-mode sensor) is `True` when the window hold kept the previous
  label against the latest solve; the energy fields are the latest
  solve's, so a held `batteries_charge_grid` with 0 kWh charges at the
  floor.

`applier.py` was at 29 923 bytes: the stale forcible-charge stop moved to
`applier_charge_power.py` to make room for the two calls.

## Monthly Energy Sensors Are Built From a Daily Energy Record (issue #1435)

`sensor.hsem_monthly_self_sufficiency`, `..._battery_cycles`, `..._battery_wear_cost` and `..._round_trip_loss` report the current calendar month; `this_month`, `previous_month` and `monthly` (12 months) are unrecorded attributes. The bundled dashboard has a third view, **Energy**.

**Layout:**

- `models/energy_tracker.py` (`EnergySample`, `BatterySite`, `EnergyDayEntry`, `EnergyTracker`): one record per local day, 366 days, in `.storage/hsem_energy_history.json`. It is a sibling of `FinancialTracker` with a file of its own, so the financial history format is untouched.
- `coordinator_energy.py` builds the sample and is called from `async_accumulate_meter_trackers`, so it runs every cycle, plan or not. It loads its file lazily and saves at most every 120 s through `persist_all_trackers`.
- `utils/metering.py` holds `meter_delta` and `mean_power_kwh`, moved out of `models/performance_tracker.py`. Use them for any new per-cycle meter arithmetic.
- `custom_sensors/monthly_energy_sensors.py`, `utils/sensornames/monthly_energy.py`.

**Rules:**

- **A period is a ratio of sums.** A new monthly figure adds its additive quantities to `SUMMED_FIELDS` and is computed in `month_summary`. Never store a daily percentage.
- **Missing is not zero.** A quantity is booked only when both of its readings exist, and its `*_hours` field counts the hours it was measured: a month publishes `None` for a quantity with no hours. `LiveState` holds `0.0` for an unavailable house or PV power sensor (`or 0.0` in `state_collector.py`, which the planner relies on), so `coordinator_energy._measured()` takes those two readings only while their entity has a numeric state and a unit that is a power unit or no unit: `normalize_to_unit` hands the planner the raw number of a `kVA` or `kWh` sensor as watts (issue #1449). The sensors left out are named in `EnergyTracker.unit_not_power` (the `unit_not_power` attribute of the monthly sensors, a comma-separated string or `None`, since it is recorded) and warned about once, when the set changes. `unit_is_convertible()` in `utils/unit_normalize.py` is the one place that decides whether a unit belongs to a canonical unit's family. Both normalizers call it. It is `False` for a missing unit, and the caller decides what that means: house and PV power take it as watts (as the planner does), the AC-side battery sensor and the phase inputs reject it. Self-sufficiency uses `paired_consumption_kwh` and `paired_import_kwh`, which only count intervals where both the house power and the import meter were read.
- **Consumption includes the EV.** With `hsem_house_power_includes_ev_charger_power` off, `consumption_power_w()` adds the EV charger power, since the grid meter counts it. Self-sufficiency is not clamped blindly: import above consumption plus battery charge is `import_exceeds_consumption`.
- **Interval length is elapsed time** (`timestamp()` difference). Two datetimes of the same `ZoneInfo` subtract as wall-clock times, which is wrong across a DST shift.
- **Battery flows come from the battery power reading here**, not from SoC deltas as in the performance tracker. SoC-derived flows equal the configured efficiencies by construction, so they cannot measure a round-trip loss. Without a power reading the flows fall back to the SoC change (enough for cycles and wear) and the loss is `battery_power_not_measured`.
- **Round-trip loss = 1 − (discharged + Δstored) ÷ charged** over the intervals that have both a power reading and a SoC change. It is battery-side (inverter loss excluded). It is unknown below `max(20 kWh, 5 × rated capacity)` charged, and while the SoC term's possible error (15 % of it) exceeds 1.5 % of the charged energy; the published `round_trip_loss_uncertainty` is that error.
- **Wear cost uses `resolve_cycle_cost()` on charge plus discharge**, as the planner's cost function does. `hsem_batteries_cycle_cost` alone is only the user's floor and is 0 by default. A cycle cost of 0 is unknown (`BatterySite.cycle_cost_per_kwh = None`), and the month's wear cost is then `cycle_cost_unknown`, not 0.
- `as_sensor_attributes()` is memoised per recorded interval and day (`_revision`), since four sensors ask for the same tables.
- Every `REASON_*` constant needs an entry in the Energy view's Status card; `tests/test_dashboard_energy_view.py` fails otherwise. `docs/dashboard.yaml` and the YAML in `docs/dashboard-setup.md` carry the same view.

- **Days before the first measured one come from statistics, once (issue #1450).** `coordinator_energy_backfill.async_backfill_energy_history()` runs from `async_track_energy` until `EnergyTracker.backfill_complete` is set (persisted; a file without the key is backfilled on the next start). It reads through `StatisticsReader` with explicit units (W, kWh), `models/energy_backfill.build_backfill_days()` turns the hours into `EnergyDayEntry(backfilled=True)`, and `EnergyTracker.apply_backfill()` is the only way in: it takes a day only when it is before the first non-backfilled day, before today and not in the log. Never write a backfilled day any other way. The backfill never runs, and `backfill_complete` is never set, while a configured source has no numeric state (a day is filled once): checked every cycle for `SOURCE_GRACE_S`, then every `RETRY_INTERVAL_S`, missing sources logged once at info. `build_backfill_days()` drops hourly values above `MAX_HOUR_KWH` (`MAX_METER_KW` × 1 h) through `drop_implausible_hours()`, because a meter that reset to 0 and returned makes the statistics `sum` jump by the whole reading. Backfilled battery flows are hourly nets (a lower bound) and add nothing to `measured_*`, so they never enter the round-trip loss. `models/energy_tracker.py` is close to the 30 KiB limit: new logic goes into `models/energy_backfill.py` or a new module.
- **No AC-side round-trip loss.** HSEM has no AC-side battery sensor: `hsem_huawei_solar_inverter_active_power` is the whole inverter (PV and battery together), so the battery's AC flow cannot be separated from it. The second figure asked for in issue #1450 was left out for that reason.

Tests: `tests/models/test_energy_tracker.py`, `tests/models/test_energy_tracker_inputs.py`, `tests/test_coordinator_energy.py`, `tests/custom_sensors/test_monthly_energy_sensors.py`, `tests/test_dashboard_energy_view.py`, `tests/utils/test_metering.py`, `tests/models/test_energy_backfill.py`, `tests/test_coordinator_energy_backfill.py`, `tests/test_coordinator_energy_backfill_recorder.py`.

## ML Forecast Goes to the Planner per Slot, the Windows Keep the Rolling Averages (issues #1485, #1490)

**Bug 1 (#1485):** with ML consumption on, `ml/populator.py` wrote the ML forecast into `avg_house_consumption_kwh` **and** all four `avg_house_consumption_{1,3,7,14}d_kwh` fields. That was how the forecast reached the planner: `build_planner_input` built `HourlyConsumptionAverage` from the four windows and `populate_consumption` blended them, and four equal values blend to that value. The working-mode sensor and the dashboard's consumption chart showed five identical curves.

**Bug 2 (#1490):** the planner input held one load value per hour, taken from the **first** slot of the hour. At 15-minute slots all four quarters were planned with the first quarter's ML forecast (0.375 kWh for an hour the sensor showed as 0.69 kWh).

**Rules:**

- The ML populator writes `avg_house_consumption_kwh` only, and only after every slot has a value. Never write the window fields from a forecast source.
- `CoordinatorLoadForecastMixin._populate_consumption` runs the rolling-average populator first in ML mode too. ML then replaces the forecast. An ML success returns `ConsumptionPopulation(ok=True, direct_forecast=True)`; an ML miss returns the averages result it already has (no second call).
- `direct_forecast` goes to `build_planner_input(direct_load_forecast=...)`, which fills `PlannerInput.load_forecast_slots` through `models/load_forecast_slot.build_load_forecast_slots()`: one `LoadForecastSlot(hour, day_offset, slot_in_day, load_kwh)` per recommendation slot, `load_kwh` for the slot (not the hour). The helper lives in the model module because `coordinator_builder.py` is at the 30 KiB limit.
- `populate_consumption(..., tsi, load_forecast_slots)` keys the entries by `(day_offset, slot_in_day)`, the same key as `PricePoint`. A slot with an entry gets `round(load_kwh, 3)` and skips `weighted_avg_consumption`; a slot without one blends. The windows on `PlannedSlot` are display only then. The hour-keyed path (`tsi=None`) has no slot axis and always blends.
- `consumption_averages` stays hour-granular (one entry per `(day_offset, hour)`). Do not put per-slot data in it: `tests/backtest/attribution.py` and the planner-phase log count on one entry per hour.
- `assess_load_forecast(direct_forecast=True)` validates and signs the forecast only (window places are `0.0`), so a window change forces no replan.
- A new `PlannerInput` field needs `python3 scripts/backtest_harvest.py --refresh-corpus` (done for `load_forecast_slots = []`) and, for a nested dataclass list, an entry in `utils/planner_input_codec.py::_NESTED` (it moved there from `tests/backtest/replay.py` with issue #1530).
- `tests/backtest/attribution.py::with_realized_forecasts` drops the forecast entries of a metered hour. Otherwise an ML forecast would replace the realized load.

**What changes in a plan:** nothing in legacy mode (empty `load_forecast_slots`) and nothing at 60-minute slots. With ML at sub-hourly slots the planned house load now follows the forecast of each slot. Four equal windows blend to their value when the weights sum to 100, which the options flow enforces, so the old representation is a valid reference for a forecast that is flat within the hour.

Tests: `tests/test_ml_per_slot_forecast.py` (quarter-hour values, hourly slots unchanged, DST fall-back), `tests/test_ml_window_averages.py`, `tests/planner/test_direct_load_forecast.py`, `tests/test_coordinator_load_forecast.py::TestMLReplacesTheForecastOnly`, `tests/test_load_forecast_readiness.py` (direct signature), `tests/ml/test_populator_time_alignment.py::test_only_the_forecast_is_written_and_only_when_complete`, `tests/backtest/test_attribution.py::TestRealizedForecasts::test_realized_hours_drop_the_per_slot_load_forecast`.

---

## ML Slots Without History Keep the Rolling Average (issue #1494)

**Bug:** with ML on, 24 night slots in a row were planned at 0.0011 kWh per quarter (about 4 W). `0.0011` is the predictor's floor `0.001` plus the 10 % buffer of a group with fewer than two samples. The ML history drops every slot with a zero delta (`slot_deltas.py`, `hourly_energy_to_slots`), so an energy entity that stands still at the same hours every day (grid import while the battery carries the night) leaves those slots without samples. `_fit` gave an empty (DOW, slot) group the floor.

**Rules:**

- `ConsumptionPredictor._fit`: an empty (DOW, slot) group takes the slot's weighted mean over the other weekdays. Only a slot no weekday has a sample for stays on `MIN_PREDICTION_KWH`.
- `ConsumptionPredictor.has_slot_data(slot)` says whether the last fit had a sample for the slot. A test double of the predictor needs it too.
- `ml/average_fallback.py::average_fallback_kwh()` decides per future slot in `ml/populator.py`: no slot data, or a prediction on the floor, keeps `rec.avg_house_consumption_kwh` as the rolling-average populator wrote it, with no safety buffer. An average that is not finite or not above the floor is not used. This depends on the averages running first in ML mode (issue #1485).
- Do not start feeding zero deltas to the model to fix this. A flat meter and a recorder gap look the same in the states.
- `ml/populator.py` is at the 30 KiB limit. New logic goes in its own module.

Tests: `tests/ml/test_average_fallback.py`, `tests/ml/test_consumption_predictor.py::TestConsumptionPredictor::test_weekday_without_samples_takes_the_slot_mean`, `::test_slot_without_any_sample_reports_no_data`.

---

## ML Needs a House Consumption Sensor, Grid Import Is Not a Fallback (issue #1497)

**Bug:** `ml/populator.py` and `ml/history_status.py::history_cache_key` used `cfg.ml_consumption_energy_entity or cfg.grid_import_energy_entity`. With the field empty, ML trained on grid import without telling the user. Import stands still while a battery or PV covers the house, so the model learned a load that was too low (the source behind #1494).

**Rules:**

- ML reads `cfg.ml_consumption_energy_entity` only. Never add a fallback to another meter.
- Without the sensor the populator returns `(False, None)` and reads nothing. `last_history_status()` returns `MLHistoryState.NO_CONSUMPTION_SENSOR` (`ml_status: no_consumption_sensor`), which is neither a wait nor a failure.
- `flows/energy_and_ml.py::validate_energy_and_ml_input` rejects ML enabled without the sensor (`ml_consumption_sensor_required`, on the sensor field). It serves the config flow and the options flow.
- `ml/consumption_sensor_issue.py::sync_ml_sensor_issue()` raises the repair issue `ml_consumption_sensor_missing_<entry_id>` and removes it. `CoordinatorLoadForecastMixin._populate_consumption` calls it every cycle and keeps the result in `_ml_sensor_issue_raised`. The flag starts as `None`: an options change reloads the entry, so a new coordinator must clear the issue its predecessor raised.
- `hsem_ml_consumption_net_consumption` (import minus export) was made for the grid import source. Removed in issue #1501.
- This is a behaviour change for an install that had ML on with the field empty: it plans with the averages until a sensor is selected. Add it to the _What changed since 6.3_ section of #1377 at the release.

Tests: `tests/ml/test_consumption_sensor_required.py`, `tests/ml/test_history_status.py::TestStatusStore::test_no_consumption_sensor_has_its_own_state`, `::test_grid_import_is_not_a_fallback`, `tests/test_coordinator_load_forecast.py::TestMLHistoryStatusLogging::test_no_consumption_sensor_keeps_the_averages`.

---

## Grid Charge Stops at the Huawei Grid Charge Cutoff SoC (issue #1496)

**Bug:** the planner knew one charge ceiling, the end-of-charge SoC (`battery_max_soc_pct`). The grid charge cutoff SoC was read into `live.huawei_batteries_grid_charge_cutoff_soc_pct` and only shown as a sensor attribute. With a cutoff of 30 % and an end-of-charge SoC of 100 % the plan grid-charged to 100 %, the inverter stopped at 30 %, and every replan planned the same charge again.

**Rules:**

- `PlannerInput.battery_grid_charge_cutoff_soc_pct` (`float | None`, default `None`) carries the cutoff. `build_planner_input` copies it from the live state as it is.
- `planner/milp/_grid_charge_cutoff.py::grid_charge_cutoff_kwh()` is the only place that decides whether the limit is on and converts it to model kWh. `None`, non-finite, negative, or at or above the end-of-charge SoC is off, and then the MILP has no extra block and no extra row.
- The limit is in the MILP only: blocks `above_cutoff_kwh` (`h[t]`) and `above_cutoff_mode` (`u[t]`, binary), four rows per slot. The row that limits is `h[t] − h[t−1] ≤ η_chg · pv_avail[t]`. See `docs/planner-spec.md`, "Grid charge cutoff SoC".
- Do not go back to one binary per slot with a big-M on the cumulative SoC row ("grid charge allowed in this slot"). It was tried first: HiGHS stopped at the time limit with a gap of 10 to 50 % on a 48-hour horizon. The `h[t]` form closes to under 0.5 %.
- HSEM never writes the cutoff to the inverter. It is the user's setting.
- `milp_optimizer.py` and `coordinator_builder.py` are at the 30 KiB limit. Both needed docstring trims for this change. New logic goes in its own module.
- A new `PlannerInput` field needs `python3 scripts/backtest_harvest.py --refresh-corpus`. Done here.
- The grid charge maximum power has the same gap (`_resolve_max_charge_power_w` reads it only with phase-aware charging on). Not fixed here.

Tests: `tests/planner/test_milp_grid_charge_cutoff.py`.

---

## The ML Net Consumption Option Is Gone (issue #1501)

**Bug:** with `hsem_ml_consumption_net_consumption` on, `ml/populator.py` subtracted grid export from the ML history and from today's actuals. Since #1497 that history is the house consumption sensor, so the model learned a load that was too low on every slot with export.

**Rules:**

- ML history and today's actuals are the house consumption energy sensor as it is. Never subtract or add another meter.
- `HistoryCacheKey` is `(id(hass), energy entity, slot minutes, minimum days)`. The predictor's training context lost the export entity and the net flag too. A test double that builds either tuple must match.
- The stored key is dropped in a **minor** config entry step, 4.1 to 4.2 (`HSEMConfigFlow.MINOR_VERSION = 2`, `flows/migrations.py::_drop_minor_2_keys`). A major step would make the configuration of every existing backup unrestorable, because `utils/backup.py::check_configuration_version` wants the same entry version and accepts an older minor version. Use a minor step when a key is only removed or added.
- `HSEMConfigFlow.async_migrate_entry` runs the minor step after the major steps. An entry that came from an older major version always takes it, whatever minor version it stored.
- A 4.1 backup restored on 4.2 brings the key back in the options. Nothing reads it.
- The grid export meter keeps its other uses.

Tests: `tests/test_config_flow_migrate_unique_ids.py::test_minor_2_drops_the_ml_net_consumption_option`, `::test_older_major_version_also_takes_the_minor_step`, `tests/ml/test_populator_time_alignment.py::test_grid_export_is_never_subtracted_from_house_consumption`.

---

## Grid Charge Is Planned Within the Huawei Grid Charge Maximum Power (issue #1500)

**Bug:** the planner knew one charge power limit, the maximum charging power. The grid charge maximum power was read only with phase-aware charging on, and no planner code used it. With a grid limit of 2000 W and a charging power of 5000 W the plan put 1.25 kWh into a 15-minute grid charge slot that delivers 0.5 kWh.

**Rules:**

- `LiveState.huawei_batteries_grid_charge_setting_w` is the planner's reading. It is its own field. Do not reuse `huawei_batteries_grid_charge_max_power_w`: the phase-aware limiter and the emergency stop act on that one, and it is only filled with phase-aware charging on.
- `custom_sensors/discharge_power_inputs.py::_grid_charge_setting_w` reads it. With `cfg.phase_aware_charging_enabled` on it returns `None`, because HSEM writes the entity every cycle then and reading it back is a feedback loop (the lesson of #592). The entity is optional: unconfigured or unreadable is `None` and never a missing entity.
- `PlannerInput.battery_max_grid_charge_power_w` (`float | None`, default `None`) carries it. `planner/milp/_grid_charge_power.py::grid_charge_limit_per_slot_kwh()` is the only place that decides whether the limit is on. `None`, non-finite, zero, negative, or at or above the maximum charging power is off.
- The limit is a per-slot upper bound on `ec[t]`: `min(max_charge_per_slot, η_chg · pv_avail[t] + G)`. No row, no column, no binary. Do not turn it into a row.
- Zero is no limit, not "no grid charging". A user who wants no grid charging has other options.
- `state_collector.py`, `milp_optimizer.py` and `coordinator_builder.py` are at the 30 KiB limit. The read went into `discharge_power_inputs.py` for that reason.
- A new `PlannerInput` field needs `python3 scripts/backtest_harvest.py --refresh-corpus` and a refresh of `tests/fixtures/cycle-2026-10-15-0346.json` (copy it to an empty folder, run `tests.backtest.harvest.refresh_corpus` on the folder, copy it back).

Tests: `tests/planner/test_milp_grid_charge_power.py`, `tests/sensors/test_grid_charge_setting.py`.

---

## Dashboard Charts Use Plotly Graph Card

The chart card the dashboards used before was archived on 4 December 2026 after its chart library changed licence, so it gets no more fixes. Every chart in `dashboards/dashboard_en.yaml`, `docs/dashboard.yaml` and the YAML embedded in `docs/dashboard-setup.md` is a `custom:plotly-graph` card (dbuezas/lovelace-plotly-graph-card, v4). The same conversion was made on a live installation first.

**Rules:**

- Plotly Graph Card is the only chart card. `tests/test_dashboard_performance_view.py::test_the_charts_are_plotly_graph_cards` pins the set of custom card types in the bundled dashboard and in `docs/dashboard.yaml`, so a new custom card type there must be added to it on purpose.
- A chart that reads an HSEM attribute is a trace with `entity: ""` and one `fn` filter: `({ hass }) => { ...; return { xs, ys }; }`. It reads `hass.states["sensor.x"]?.attributes?.attr ?? []`, never the recorder.
- Such cards need a numeric `refresh_interval` (seconds, `300` for the planner charts). `auto` only refreshes on state changes of a real `entity`. Cards that plot real entity history use `auto`.
- Step lines return each slot twice, at `start` and `end`. Recommendation bands are `type: bar` traces with `width` from `$fn` (`end - start` in ms), `offset: 0`, `barmode: overlay`, `bargap: 0` and a hidden y axis fixed to `[0, 1]`.
- The now-line is an `entity: ""` trace on `yaxis: y9` with `x: $ex [new Date(), new Date()]`, `y: [0, 1]`; `layout.yaxis9` is hidden, fixed and `overlaying: y`.
- The 48-hour planner charts show 12 hours back and 36 ahead: `hours_to_show: 48h`, `time_offset: 36h`. The consumption breakdown is `current_day`. The Performance charts use `hours_to_show: 31d` (the 30 days of `daily` plus today), so the oldest column at local midnight stays in view.
- Plotly.js 3+ drops plain-string titles. Axis titles are `title: { text: ... }` inside `layout`. The card-level `title:` is the card header and stays a string.
- History averages over 5 minutes are `statistic: mean`, `period: 5minute`. That needs a sensor with a `state_class`.
- The rejected plans chart has no time axis: `raw_plotly_config: true`, horizontal bars with `x`/`y` from `$ex`.

## Hourly Utility Meters Always Report a Native Unit (issue #1515)

`HSEMUtilityMeterSensor` pins its display unit (`unit_of_measurement`) to kWh, but core's `UtilityMeterSensor` starts with `native_unit_of_measurement = None` and only learns it from the first valid source reading. A value can exist before that: a restored state saved without a unit, or a scheduled reset that sets the meter to 0. `SensorEntity.state` then converts `None` -> kWh and raises `None is not a recognized energy unit` from `add_to_platform_finish`, so all 24 meters failed on every start and `load_forecast_ready` stayed false. The unit-less value lives in `core.restore_state`, not the entity registry, so deleting registry entries does not clear it; an add that fails also leaves the entity's source listeners behind (`'NoneType' object has no attribute 'states'`).

**Rules:**

- A wrapper that overrides `unit_of_measurement` must also return a valid native unit for every state that can hold a value. `HSEMUtilityMeterSensor.native_unit_of_measurement` falls back to kWh (the source is always HSEM's kWh integral sensor) until the source reports its own unit; the next restore-state save then writes kWh and heals the stored state.
- HSEM appends each meter to `hass.data[DATA_UTILITY][source][DATA_TARIFF_SENSORS]` itself, so the meter removes itself from that list in `async_will_remove_from_hass`; otherwise a reload leaves removed meters there and the first source reading calls `start()` on an entity without `hass`.
- Test wrappers of core sensor classes through the real `state` property (`tests/test_utility_meter_unit_fallback.py`), not only the constructor: a unit mismatch only shows up when HA computes the state.

---

## External Load Forecast Replaces the Load's Usual Share (issue #1524)

A heat pump scheduled by price runs at other hours every day. The rolling averages and the ML forecast put its energy on the hours it ran before, so the battery was reserved for the wrong hours. An optional sensor (`hsem_external_load_forecast_entity`) now publishes the load's expected energy in a `forecast` attribute (`start`, `end`, `energy_kwh` per interval), and an optional power sensor of the same load (`hsem_external_load_power_entity`) says how much of the house history is the load's own.

**Rules:**

- The planner is not changed. `CoordinatorLoadForecastMixin._async_apply_external_load` runs after `_populate_consumption` and before `assess_load_forecast`, so readiness and the load signature see the load the planner plans with. It is skipped when the house population failed.
- `models/external_load_forecast.py` (HA-free) parses the attribute and gives the energy of a slot. A slot has a value only when the intervals cover it from start to end. `energy_kwh = 0` is a forecast, never "missing". Invalid and overlapping entries are left out and counted, never repaired.
- `custom_sensors/hourly_data_populator/external_load.py::apply_external_load_forecast` writes `rec.avg_house_consumption_kwh = house_without_load + external` and `rec.external_load_kwh = external` for covered slots only. It never writes the window fields.
- The house history is not changed, and the hour-block sensors do not subtract the load (unlike the EV chargers). The load's share is taken out at forecast time: per window before the blend in a window-blend cycle, the 14-day average in an ML cycle. That way an uncovered slot, or a forecast sensor that is gone, falls back to the whole-house forecast with the load still in it, and nothing has to be relearned when the feature is added or removed. Do not move the subtraction into `HSEMHouseConsumptionPowerSensor`.
- The load's windows come from the power sensor's hourly statistics (`ExternalLoadForecaster._async_device_windows`, 15 days, asked for in W, cached for an hour per entity). They are read only while the sensor's state has a power unit; a failed read is cached empty until the next refresh. No history for an hour means the external forecast is added on top for that hour.
- `HourlyRecommendation.external_load_kwh` (`None` = not covered) is what `build_load_forecast_slots(..., every_slot=...)` selects on in a window-blend cycle: covered slots get a `LoadForecastSlot`, the rest is blended by the planner. An ML cycle still sends every slot. No `PlannerInput` field was added, so the backtest corpus did not need a refresh.
- The feature never fails closed and never raises a missing-entity state. `ExternalLoadForecaster.async_apply` catches every exception and reports `error`; the parser also turns values Python cannot hold (a date at the edge of the calendar, an integer too large for a float, both `OverflowError`) into rejected entries. The outcome is `ExternalLoadReport`, attached to `DataQuality` in `_published_data_quality` (`external_load_forecast_status/_slots/_kwh`, `external_load_replaced_kwh`) and logged when the status or the number of rejected entries changes. It does not affect `is_complete`.
- Both options are optional and clearable in the **Energy & ML** step. `flows/energy_and_ml.py::CLEARABLE_ENTITY_KEYS` lists the fields the options flow stores `""` for when the form leaves them out; add a new clearable entity of that step there.
- One load (or one sum) per installation. Several loads are summed outside HSEM.

Tests: `tests/models/test_external_load_forecast.py`, `tests/test_external_load_population.py` (windows, both modes, planner input and plan), `tests/test_coordinator_external_load.py` (report, statistics, logging, cycle), `tests/test_flow_step_routing.py` (clearable fields).

---

## Capacity Tariff: the Monthly Grid Import Peak Has a Price (issue #1535)

Opt-in, default off (`hsem_capacity_tariff_enabled`, **Prices** step). For tariffs that bill the highest average grid import power of a calendar month (Flanders: quarter-hour average, 2.5 kW minimum). Nothing priced a peak before this: the main-fuse limit (#567, #1119) is a ceiling, not a cost.

**Rules:**

- `planner/capacity_tariff.py::resolve_capacity_tariff()` is the only place that decides whether the tariff is on and builds the `CapacityTariffSpec`: `price_per_kw = yearly tariff / 12`, and per calendar month of the horizon a free import level `F = max(max(measured peak, minimum billable) − margin, 0)`. The measured peak applies to the month that contains `now` only. A later month starts at the minimum billable capacity.
- MILP: block `capacity_peak_excess`, one column `x[k]` per month (kW, no upper bound), one row per future slot `gi[t] − h[t]·x[k] ≤ F[k]·h[t]`, objective coefficient `price_per_kw`, undiscounted. The block is declared after the grid-charge-cutoff blocks and only with a spec. Never make the row hard: a house load above `F` must stay feasible.
- The spec travels as `CostWeights.capacity_tariff`. `candidate_generator.py` hands it to the MILP and `score_plan` adds `PlanCostBreakdown.capacity_tariff_cost` to `score`, never to `total_cost`, for every candidate.
- `SCORE_TOLERANCE_KWH = 0.01`: the score ignores a slot less than that above the free level. Published flows are rounded to 3 decimals and a battery that runs empty takes the rounding of the slots before it in its last discharge, so a plan held at the free level is published 1–4 Wh above it. With `1e-3` such a plan was scored 0.2 at 50 per kW.
- Peak tests must not assert an exact peak. Equal-priced slots give the solver equal-cost vertices, and which one it returns is not stable. Assert `<= free level + tolerance` or `> a level the plan cannot reach without the tariff`.
- HA side in `utils/capacity_tariff.py`: `apply_capacity_tariff_config()` (options → `SensorConfig`), `read_month_peak_kw()` (peak sensor, W or kW → kW, called from `coordinator_planner_phase.py`), `MonthPeakMemory` (last reading of the running month, in memory only: a restart forgets it), `capacity_tariff_input()` (the five `PlannerInput` fields).
- The peak sensor is optional and clearable: `options_flow.py` stores `""` for it when the prices form leaves it out. `entity_availability.py` tracks it only while the tariff is on.
- The summary is `PlannerOutput.capacity_tariff` and `PlanExplanation.capacity_tariff` (plan explanation attribute and diagnostics). There is no sensor entity for it.
- Not done: no control inside a running interval (no quarter-hour budget, no reactive discharge). A slot is the meter's quarter hour only with a 15-minute interval.
- `suggested_entity()` moved from `flows/energy_and_ml.py` to `utils/misc.py` when the prices step needed it too.
- `milp_optimizer.py`, `engine_core.py`, `coordinator_builder.py`, `coordinator_planner_phase.py` and `config_reader.py` are within a few hundred bytes of the 30 KiB limit. To make room, the fixed-EV net load moved to `milp/_ev_net_load.py::fixed_ev_net_load()` and the MILP violation warning to `engine_explanation.py::milp_violation_warning()`.
- Five new `PlannerInput` fields: the backtest corpus, the recorded day and `tests/fixtures/cycle-2026-10-15-0346.json` were refreshed (`scripts/backtest_harvest.py --refresh-corpus`; the fixture by hand).

Tests: `tests/planner/test_capacity_tariff.py` (spec, cost, summary, MILP rows, `build_planner_input → run_planner`), `tests/test_capacity_tariff_config.py` (options, peak memory, sensor read, flows, availability).

---

## Nightly Settings Replay Recommends Planner Settings (issue #1530)

Opt-in, default off (`hsem_settings_replay_enabled`, **Battery Economics** step). Every completed local day is replayed through the real planner with each value of each evaluated setting, and `sensor.hsem_settings_recommendation` (diagnostic, ENUM) reports which value would have been cheaper. Nothing changes a setting.

**Rules:**

- `utils/settings_replay.py::SETTINGS` is the only list of evaluated settings (`load_reserve`, `terminal_price_tail`). A setting belongs there only when the `PlannerInput` carries it whole, so `ReplaySetting.write` is a faithful replan. The solar forecast percentile is not: an input holds the chosen percentile's forecast only.
- `utils/settings_replay.py::replay_day` is pure and blocking (no HA imports). Per `(setting, value)`: `run_planner` once per recorded hour from the hour's start with the replay's own SoC, each slot executed with `planner/replay_execution.py::execute_decision` against the measured load, scored as cost minus `RealizedWindow.oracle(end_kwh)`. Never compare raw costs of two runs: they end the day with different stored energy.
- Runs with equal settings in every slot are replayed once (`_variants`, keyed by the settings each input ends up with). Keep that when adding a setting, or the run count doubles.
- `planner/replay_execution.py` (`Decision`, `execute_decision`) and `utils/planner_input_codec.py` (`planner_input_from_json`, `DecodedPlannerInput`, `_NESTED`, `DATETIME_FIELDS`) moved into the integration from `tests/backtest/attribution.py` and `tests/backtest/replay.py`, which import them. Do not write a second execution model or a second decoder.
- `models/settings_replay_history.py::SettingsReplayHistory` keeps the cycles (first planner input of each UTC clock hour, `RETAIN_CYCLE_HOURS` = 50) and the day results (`MAX_DAYS` = 60) in `.storage/hsem_settings_replay.json`, registered in `coordinator_persistence.py` and `utils/backup.py::HISTORY_FILES`. `recommendations()` sums regrets over `WINDOW_DAYS` = 14, needs `MIN_DAYS` = 7 and a gain of `MIN_GAIN_SHARE` = 5 % of the current value's regret.
- `coordinator_settings_replay.py`: `async_record_cycle` is called from `async_track_performance` every cycle and stores `load_error_profile` also when the reserve is off (built from the prediction tracker), with `solar_corrector` nulled. `start_settings_replay` is called from `_async_evaluate` with the same `PerformanceRequest` that scores the day; it starts a background task with its own single-worker `ThreadPoolExecutor`, never `hass.async_add_executor_job`. `cancel_settings_replay` runs in the coordinator's teardown. The stop predicate is checked before each planner run; the budget is `RUN_TIME_LIMIT_S` = 600 s per day.
- A day is replayed once. A day with a `reason` (`insufficient_cycles`, `run_time_limit`, ...) is stored and not retried.
- `_decode_cycles` drops a cycle whose `now_iso` is on another local day than the replayed one (UTC+5:30 and the like: the first plan of the day's first UTC hour is yesterday's). An input replanned on another day reads every `day_offset` forecast one day off.
- `_run` makes its decisions from the start energy clamped into the limits and returns the end energy counted from the measured start, as `tests/backtest/attribution.py::rolling_run` does: the oracle starts at the measured one.
- `_async_replay` adds and saves a result under `coordinator._update_lock`. `hsem.import_data` holds that lock while it unloads the entry, which cancels the task, so a replay can never write over an imported file. `async_record_cycle` never raises.
- `_recommend` keeps the current value when its summed regret is zero or below, and `record_cycle` expires cycles counted from the cycle being added, not from the newest key.
- The sensor's `settings` and `note` attributes are in `_unrecorded_attributes` (issue #1099).
- `config_reader.py` is at 29.9 KiB after this option. The next option read there needs room made first.

Tests: `tests/utils/test_settings_replay.py` (engine, plus one real-planner replay of the recorded day), `tests/models/test_settings_replay_history.py`, `tests/test_coordinator_settings_replay.py`, `tests/custom_sensors/test_settings_recommendation_sensor.py` (figures from the real `replay_day` through the coordinator), `tests/test_settings_replay_config.py`, `tests/utils/test_planner_input_codec.py`; the synthetic day lives in `tests/utils/settings_replay_days.py`.

---

## Battery Runtime Sensors: Lasts Until and Planned Minimum (issue #1533)

`sensor.hsem_battery_lasts_until` (timestamp) and `sensor.hsem_battery_planned_minimum` (%), diagnostic, Battery & Energy device. Both are worked out in the sensors from `CoordinatorData.hourly_recommendations` and `coordinator._last_planner_input`, so nothing was added to the coordinator cycle and there is no solver work.

**Rules:**

- `utils/battery_runtime.py` is the only walk (pure, no HA imports). `battery_runtime()` uses load minus PV with **no grid**; `planned_minimum()` reads the plan's `estimated_battery_soc_pct`. They answer different questions and must not be merged.
- A slot is planned only when its `recommendation` is not `None` (`planned_slots()`). Before `_apply_planner_output` a slot's `solcast_pv_estimate_kwh` still holds the source's **kW** and its SoC is the default, so an unplanned slot must never be walked. The plan ends at the first unplanned slot.
- A hold without a load forecast labels the slot now and plans nothing (`coordinator_load_hold.py`). The sensors return `no_plan` when `data_quality.load_forecast_ready` is false; without that check the walk would cover one slot and report "lasts past the horizon".
- House load is `avg_house_consumption_kwh - max(ev_accounted_load_kwh, 0)`. Planned EV charging is left out on purpose.
- The walk ends before the first slot `ForecastCoverage.has_pv()` rejects: its PV would count as zero.
- Limits come from `SiteLimits.from_planner_input()` (rated capacity, end-of-discharge and cut-off SoC, power, efficiencies). The dynamic discharge floor is HSEM's policy and is not the walk's floor.
- The walk runs in UTC and uses `slot_is_future`, `utc_key`, `hours_ahead`, `slot_duration_hours` and `remaining_slot_fraction`; the slot now counts for its remaining part only.
- "Lasts past the horizon" is `unknown` with the reason `lasts_past_horizon` (kind `waiting`) and the attribute `lasts_at_least_until`. A timestamp sensor has no other honest state for it.
- The state is rounded down to five minutes (`ROUND_MINUTES`); `hours_remaining`, `hours_until` and `soc_at_horizon_end_pct` are in `_unrecorded_attributes` (issue #1099).
- Not done: no backup power limit, no partial backup circuits, no margin on the forecast.

Tests: `tests/utils/test_battery_runtime.py` (walk, minimum, the fall-back night on the coordinator's own grid), `tests/custom_sensors/test_battery_runtime_sensors.py` (a whole coordinator cycle with the real populator, `build_planner_input` and `run_planner` feeds both sensors). The cycle test's load stand-in must fill all five `avg_house_consumption_*` fields: the planner reads the four window fields, and with only `avg_house_consumption_kwh` set it plans a house without load.

## `RemoteStartTransaction` Names Connector 1 (issue #1550)

`OCPPCommandsMixin._send_remote_start()` (`ocpp_commands.py`) sends `{"connectorId": 1, "idTag": "HSEM"}`. `connectorId` is optional in OCPP 1.6, but an EVBox Elvi (G4E-WBO, one connector) answered `Rejected` to the request without it and `Accepted` with it, same `idTag` both times.

**Rules:**

- Connector 1 is the only connector HSEM drives: every `SetChargingProfile` in `ocpp_profiles.py` carries `connectorId: 1`. The start names the same connector (`_REMOTE_START_CONNECTOR_ID`), so a charger cannot place the transaction on a connector HSEM's profile does not cover.
- Both start paths go through `_send_remote_start()`: the anti-flap start and the `ocpp_debug_start_charging` service.
- Not done: no connector option, and a charger with several connectors is still driven on connector 1 only.

Tests: `tests/custom_sensors/test_ocpp_server.py` (`test_payload_names_the_profile_connector`, `test_send_remote_start_bypasses_anti_flap`).
