# EV Charge Plan Setup Guide

This guide explains how to configure the **EV Planned Load** feature in HSEM so that
the home battery planner correctly accounts for upcoming EV charging demand before
deciding how to use solar surplus and battery capacity.

> **See also:** `docs/planner-guide.md` — the technical reference explaining how
> the EV planner integrates with the home battery planner, the net-load formula, and the
> solar surplus bug fix.

---

## Table of contents

1. [What this feature does](#what-this-feature-does)
2. [Before you start](#before-you-start)
3. [Configuration steps](#configuration-steps)
4. [Field reference](#field-reference)
5. [Double-counting — when to enable base_load_includes_ev](#double-counting)
6. [Second EV](#second-ev)
7. [How the EV planner works](#how-the-ev-planner-works)
8. [Securing the OCPP connection (TLS)](#securing-the-ocpp-connection-tls)
9. [Sensor entities](#sensor-entities)
10. [Troubleshooting](#troubleshooting)

---

## What this feature does

Without this feature, HSEM does not know that the EV is about to charge. When the EV
starts drawing power from the charger, the house consumption sensor suddenly reads much
higher than normal. If solar panels are producing, HSEM may have already allocated that
solar energy to the home battery — so the EV ends up importing from the grid while the
battery charges for free. This is the wrong priority.

With EV Planned Load enabled, HSEM:

1. Reads the current EV battery SoC and calculates how much energy is needed to reach
   the target SoC before the configured deadline.
2. Allocates that energy into planner slots — **solar-surplus slots first**, then
   cheapest grid-import slots.
3. Injects the per-slot EV load into the home battery planner **before** it calculates
   solar surplus and battery recommendations.
4. The home battery planner then sees zero (or reduced) net solar surplus in those slots
   and correctly avoids charging the home battery from solar that the EV will consume.

---

## Before you start

You need the following entities available in Home Assistant:

| What you need                             | Example entity                       |
| ----------------------------------------- | ------------------------------------ |
| Binary sensor: EV plugged in              | `binary_sensor.ev_charger_connected` |
| Sensor: EV battery SoC (%)                | `sensor.ev_battery_soc`              |
| (Optional) Input for target SoC           | `input_number.ev_target_soc`         |
| (Optional) Input for charge deadline      | `input_datetime.ev_charge_deadline`  |
| (Optional) Switch: smart charging on/off  | `input_boolean.ev_smart_charging`    |
| (Optional) Sensor: actual EV charge power | `sensor.ev_charger_power`            |

> **Unit note (Watts expected):** HSEM expects EV charge power in **Watts**.
> If your sensor reports kW (e.g. a template sensor showing `3.6` for a
> 3.6 kW session), either change the template to Watts or set
> `unit_of_measurement: kW` on the sensor — HSEM then converts it
> automatically. A kW value without the unit attribute is treated as Watts
> and triggers a "suspiciously low EV power" warning in the log (issue #592).

If your EV integration does not expose all of these, you can use `input_number`,
`input_boolean`, and `input_datetime` helpers as manual overrides.

---

## Configuration steps

Go to **Settings → Devices & Services → HSEM → Configure** to open the options flow.

The EV charge plan step appears after the EV charger setup steps:

```
init → prices → months → solcast
     → huawei_solar → power
     → ev (force-discharge charger) → [ev_second]
     → ev_planned_load               ← you are here
     → [ev_second_planned_load]
     → ocpp → batteries_wait_mode → batteries_excess_export
     → weighted_values
```

### Step: EV Optimal Charging Plan (primary EV)

Fill in the fields described in the [Field reference](#field-reference) section below.

At minimum you must:

- Set **Enable EV Planned Load Integration** to `on`
- Set **EV Battery Capacity** to your car's usable battery size (e.g. `86` kWh)
- Set **EV Charger Power** to your charger's AC output (e.g. `11` kW)
- Select your **EV Connected Binary Sensor**
- Select your **EV Battery SoC Sensor**

All other fields have sensible defaults (target SoC 80 %, deadline 07:00, efficiency
100 %, min charger power 1380 W).

The EV switches, target-SoC number, deadline time and EV sensors only exist
while **Enable EV Planned Load Integration** is `on` (issue #859). Changing
that flag, or the OCPP enable flags, makes HSEM reload itself on save, so the
entities appear or go away without a manual reload (issue #1139).

---

## Field reference

| Field                                          | Required   | Default        | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| ---------------------------------------------- | ---------- | -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| **Enable EV Planned Load Integration**         | Yes        | `off`          | Master switch. Must be `on` for any planning to occur.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| **EV Connected Binary Sensor**                 | Optional\* | —              | Binary sensor that is `on` when the EV is physically plugged into the charger.                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| **EV Battery SoC Sensor**                      | Optional\* | —              | Sensor reporting the current EV battery state of charge (0–100 %).                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| **EV Target SoC Entity**                       | Optional   | —              | Entity whose state is the target SoC. Overrides the fixed target when set. Accepts `sensor`, `input_number`, `number`.                                                                                                                                                                                                                                                                                                                                                                                                                           |
| **EV Target SoC (fixed fallback)**             | Yes        | `80`           | Target SoC to use when no entity is configured. Range 0–100 %.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| **EV Charge Deadline Entity**                  | Optional   | —              | Entity whose state is a time string (`HH:MM`) representing when the EV must be charged. Accepts `input_datetime`, `sensor`, `input_text`.                                                                                                                                                                                                                                                                                                                                                                                                        |
| **EV Charge Deadline (fixed HH:MM fallback)**  | Yes        | `07:00`        | Deadline to use when no entity is configured. The planner will not schedule EV load after this time.                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| **EV Smart Charging Enabled Entity**           | Optional   | —              | Boolean entity (`binary_sensor`, `input_boolean`, `switch`) that enables/disables smart charging at runtime. When this entity is `off`, the sensor shows `smart_charging_disabled` and no EV load is allocated.                                                                                                                                                                                                                                                                                                                                  |
| **EV Battery Capacity (kWh)**                  | Yes        | `0`            | EV battery nameplate capacity. Range 1–200 kWh, step 0.5 kWh.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| **EV Charger Power (kW)**                      | Yes        | `0`            | Approximate AC nameplate. Snapped to the nearest executable whole amp by the configured phase topology when publishing a command — `11.0 kW` single-phase becomes `13 A / 2.99 kW`; `11.0 kW` balanced three-phase becomes `16 A / 11.04 kW`. Range 0.1–50 kW, step 0.1 kW.                                                                                                                                                                                                                                                                      |
| **EV Charger Phase Topology**                  | Yes        | `single_phase` | Safe default for single-phase or unknown wiring — every hard per-phase check assumes the whole command lands on one phase. Select `three_phase_balanced` only after confirming the charger draws balanced current across all three phases. Select `three_phase_switchable` for an auto-phase-switching charger (starts at 6 A on one phase, switches to balanced three-phase automatically) — its **Charger Min Power** is then the single-phase figure (e.g. `1380` W) and its **EV Charger Power** the three-phase nameplate (e.g. `11.0` kW). |
| **EV Charger Efficiency**                      | Yes        | `100` %        | Fraction of AC energy delivered to the EV battery. Most AC chargers are 95–100 %. Range 50–100 %, step 1 %.                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| **Charger Min Power (W)**                      | Yes        | `1380`         | Physical start threshold, rounded up to the first executable whole amp for the configured topology (`1380 W` single-phase → `6 A`). Below this, the slot is zeroed out (or re-portioned into another slot) by engine post-processing. Range 0–22000 W, step 10 W.                                                                                                                                                                                                                                                                                |
| **Base House Load Already Includes EV**        | Yes        | `off`          | See [Double-counting](#double-counting).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| **EV Actual Charging Power Sensor (optional)** | Optional   | —              | Sensor for real-time EV charge power. Used for diagnostics only — not fed into the planner.                                                                                                                                                                                                                                                                                                                                                                                                                                                      |

> \* Strongly recommended. Without a connected sensor the EV is always assumed connected.
> Without a SoC sensor the current SoC defaults to `0 %`, which will over-plan charging.

---

## Double-counting

`hsem_house_power_includes_ev_charger_power` describes the **raw live house
meter** and is still configured from the CT position. The planner separately
derives, per EV, whether that EV remains in the **normalized historical house
baseline**. You do **not** configure this internal baseline flag separately.

When an EV power entity is configured, HSEM subtracts that EV before its
utility-meter/history sensors accumulate rolling house averages. That EV is
therefore separate planner demand even if the raw meter includes it. If a
configured power entity is temporarily unavailable, HSEM pauses history
accumulation rather than treating the missing reading as 0 W.

**How your CT clamp position determines the setting in the EV step:**

```mermaid
flowchart TD
    A{Where is your CT clamp?}
    B[Scenario A — upstream of charger]
    C[Scenario B — downstream of charger]
    D[Set includes_ev = True\nHSEM does NOT add EV load again]
    E[Set includes_ev = False\nHSEM adds EV load to net consumption]

    A -->|Measures house + EV| B --> D
    A -->|Measures house only| C --> E
```

### Net load formula

The planner classifies each EV contribution as either separate/planned or still
embedded/accounted:

$$
\mathrm{pure\\_house}[t]
= \mathrm{avg\\_house}[t] - \mathrm{ev\\_accounted}[t]
$$

$$
\mathrm{net\\_load}[t]
= \mathrm{avg\\_house}[t] + \mathrm{ev\\_planned}[t] - \mathrm{pv}[t]
$$

With two EVs, one contribution may be planned while the other is accounted.
For the current slot, HSEM records removal per EV when an authoritative live
reading has already been normalized. It never subtracts that session again and
does not clamp a negative inferred house load to hide an accounting error.

### Quick test

If you are unsure, plug the EV in and watch the house consumption sensor. If it rises
by the charger power when charging starts, set `hsem_house_power_includes_ev_charger_power`
to `True` in the EV charger step. If it stays flat, set it to `False`.

---

## Second EV

If you have a second EV and have enabled it in the EV charger step, a second identical
step — **EV 2 Optimal Charging Plan** — will appear immediately after the first.
All fields are the same; just use the second car's sensors and config values.

The two EV plans are independent. Their per-slot loads are summed into
`ev_total_planned_load_kwh`; each contribution lands in `ev_planned_load_kwh` or
`ev_accounted_load_kwh` according to that EV's normalized-baseline contract.

---

## How the EV planner works

```mermaid
flowchart TD
    A[Read EV state: SoC, connected, deadline, target]
    B{EV connected AND\nsmart charging enabled?}
    C[Calculate energy needed:\ncapacity × target% − current%]
    D[Sensor shows not_connected\nor smart_charging_disabled]
    E{Energy needed > 0?}
    F[Build EVConfig with deadline_slot,\ntarget_kwh, charge_past_target]
    G[MILP co-optimises EV + battery:\npre-deadline benefit forces charging,\nPV surplus used first, grid import when needed]
    H[Post-deadline: ev_c=0 unless\ncharge_past_target=True\nthen surplus-PV-only]
    I[Write EV decisions to output slots:\nev_planned_load_kwh, ev_charger_power]

    A --> B
    B -->|No| D
    B -->|Yes| C --> E
    E -->|No| D
    E -->|Yes| F --> G --> H --> I
```

### Inputs

| Input                         | Source                                           | Description                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| ----------------------------- | ------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Current EV SoC                | `hsem_ev_soc` sensor                             | Percentage (0–100 %). If the sensor is `unavailable`/`unknown`, HSEM refuses to plan EV charging until it reports again — an unknown SoC is never treated as 0 % (issue #988)                                                                                                                                                                                                                                                                                                                                       |
| Target SoC                    | `hsem_ev_soc_target` entity or 80 % default      | Target percentage                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Deadline                      | `time.hsem_ev_deadline_time` entity or `"07:00"` | Time-of-day by which EV must be charged                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Battery capacity              | `hsem_ev_planned_load_battery_capacity_kwh`      | Nameplate kWh                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| Charger AC power              | `hsem_ev_planned_load_charger_power_kw`          | AC kW output                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| Charger efficiency            | `hsem_ev_planned_load_charger_efficiency`        | Percent (50–100)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Charger min power             | `hsem_ev_planned_load_charger_min_power_w`       | Watts (default 1380)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Ceiling deadband              | `hsem_ev_planned_load_command_deadband_a`        | Amps (0–5, default 3). Smallest reduction in the published ceiling that is applied; increases always pass through                                                                                                                                                                                                                                                                                                                                                                                                   |
| Slot-tail stop suppression    | `hsem_ev_planned_load_stub_floor_minutes`        | Minutes (0–10, default 2). Suppresses a 0 W command in the slot tail while need remains                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Economics table deadlines     | `hsem_ev_planned_load_economics_deadlines`       | Times of day (`HH:MM`, up to 3, default 08:00 and 17:00) for `sensor.hsem_ev_soc_economics`. The EV's own deadline is always added as an extra column                                                                                                                                                                                                                                                                                                                                                               |
| Connected sensor              | `hsem_ev_connected` binary sensor                | Plug status                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| Smart charging switch         | `switch.hsem_ev_smart_charging`                  | Enable/disable                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Force charge now              | `switch.hsem_ev_force_charge_now`                | Immediate charge                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| Allow past target             | `hsem_ev_allow_charge_past_target_soc`           | Surplus charging past target, valued against export by avoided future import cost. The EV only absorbs PV the plan without it would not have stored in the house battery, and never stops the battery grid-charging (issues #775, #1015). Its charger ceiling follows the surplus down immediately — it is exempt from the ceiling deadband and from the slot-entry power hold. Governs **only** the at-or-above-target regime — below target, charging stays deadline-driven and may import from grid (issue #988) |
| Past-target confidence factor | `hsem_ev_past_target_confidence_factor`          | Discount (0.0–1.0, default 0.9) applied to the avoided-future-import valuation                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| Base load includes EV         | `hsem_house_power_includes_ev_charger_power`     | CT clamp position                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Charge below minimum SoC      | `switch.hsem_ev_min_soc_charge_enabled`          | Charge at full power while SoC < `number.hsem_ev_min_soc_charge_soc`                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Charge at a cheap price       | `switch.hsem_ev_cheap_price_charge_enabled`      | Charge at full power while import price ≤ `number.hsem_ev_cheap_price_charge_max_price`                                                                                                                                                                                                                                                                                                                                                                                                                             |
| Auto-Full on negative price   | `hsem_ev_auto_full_negative_price`               | Max-charge EV when price ≤ 0                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |

### Auto-Full EV on negative electricity prices

When `hsem_ev_auto_full_negative_price` is enabled (off by default), HSEM
overrides the **current slot** of the primary EV to its full fuse-limited
whole-amp nameplate whenever the import electricity price is ≤ 0 (including
negative prices). It is the same override Force Charge Now uses
(`apply_current_ev_power_override`), so the slot's EV energy, grid import and
cost are rewritten together, both EVs share the main-fuse headroom, and an
explicitly disconnected EV is never energised. No charging mode is switched:
the override is re-evaluated every cycle, and the normal smart-charging plan
applies again on the first cycle after the price rises above 0.

- **Unavailable price:** HSEM stores `0.0` for an unavailable or non-numeric
  import price. That reading never triggers auto-full; only a price the sensor
  actually reports does (issue #1325).
- **Load-forecast hold:** auto-full is applied after the hold, on both the
  planner path and the non-planner hold path, exactly like Force Charge Now.
  The house battery stays held; only the EV charges (issue #1325).
- **Primary EV only.** The second EV is not affected.
- Enabling auto-full and Force Charge Now together gives the same full-power
  command as either alone.

This feature is especially useful in markets with frequent negative-price
periods (e.g. Nordpool, Amber Electric) where charging the EV at full power
can be profitable or free.

**Configuration:**

- Toggle `hsem_ev_auto_full_negative_price` in the EV charger config step
  of the config/options flow, or at runtime via
  `switch.hsem_ev_auto_full_negative_price`.
- No additional entities are required — it uses the import price sensor
  already configured for the planner.

### Charge immediately at or below a price

Smart charging charges only what the target SoC needs, in the slots the
planner picks. To charge whenever power is cheap enough for you, enable
`switch.hsem_ev_cheap_price_charge_enabled` (or
`switch.hsem_ev_second_cheap_price_charge_enabled`) and set the price with
`number.hsem_ev_cheap_price_charge_max_price` (or
`number.hsem_ev_second_cheap_price_charge_max_price`). Both are also in the EV
charger step of the config/options flow, and are off by default with a 0.00
threshold (issue #1324).

**The threshold is in your import price sensor's unit.** HSEM compares it with
the current value of `hsem_import_electricity_price_sensor`, the same price the
planner uses, so for a sensor in DKK/kWh enter `0.50` to charge at or below
0.50 DKK/kWh. It can be negative (range −10 to 10).

While the import price is **at or below** the threshold, HSEM overrides the
current slot to the charger's fuse-limited whole-amp nameplate, like Force
Charge Now:

- **Whatever the deadline, target SoC or smart-charging switch.** There is no
  HSEM SoC limit; the car's own charge limit ends the session.
- **Stops when the price rises.** The override is re-evaluated every cycle, and
  the normal plan takes over on the first cycle with a price above the
  threshold.
- **Never on an unavailable price** (HSEM reads an unavailable price as `0.0`,
  which would otherwise always look cheap) and **never on an explicitly
  disconnected EV.** Debug logging says why it did not fire.
- **Needs the EV's planned load enabled.** The switch and number only exist
  then, because the override commands the planned-load charger nameplate.
- **Survives the load-forecast hold** on both the planner and the non-planner
  hold path. The home battery stays held.
- **Both EVs share the main-fuse headroom**, each with its own threshold.
- **Battery protection is unchanged.** While the EV charges, the house battery
  discharge cap is 0 W unless `hsem_ev_charger_force_max_discharge_power` (or
  the second-EV equivalent) is enabled, so the charge comes from PV and the
  grid, not the house battery.

**How it differs from Auto-Full on a negative price.** Auto-full answers "the
grid pays me to consume": it is fixed at a price ≤ 0 and only drives the
primary EV. The cheap-price charge answers "power is cheap enough for me": the
threshold is yours, normally positive, and works for either EV. Both can be on
together; when both conditions hold the result is the same full-power command.

### Force Charge Now

Toggling `switch.hsem_ev_force_charge_now` (or
`switch.hsem_ev_second_force_charge_now` for the second EV) immediately
overrides the current slot to charge the EV at its maximum configured AC
power (`hsem_ev_planned_load_charger_power_kw`), snapped to the charger's
whole-amp nameplate for its phase topology: `11.0 kW` balanced three-phase
charges at `16 A / 11.04 kW`, not `15 A / 10.35 kW` (issue #1112). The live
main-fuse headroom can still lower it.

**Force charge works even when smart charging is disabled.** When
`switch.hsem_ev_smart_charging` is off the EV planner normally returns
`smart_charging_disabled` with no slot allocation — but the force-charge
switch bypasses this and issues the charge command anyway. The plan sensor
(`sensor.hsem_ev_optimal_charging_plan`) flips to `charging` so dashboards
reflect the forced session.

Use this for ad-hoc "charge now" scenarios (e.g. unexpected trip) without
enabling the full smart-charging schedule.

**Force charge works while the house-load forecast is not ready (issue
#1103).** If the load forecast is unavailable (for example after the
`sensor.hsem_house_consumption_energy_avg_*` restore state is lost), HSEM
publishes a strict storage hold and a managed EV normally gets an enforced
0 A OCPP profile. Force charge is applied _after_ that hold, so the current
slot still commands the charger's maximum power (fuse-limited) and the OCPP
target stays above 0 A. The home battery stays held (no plan-derived
charge or discharge).

**Smart charging keeps working while the load forecast is not ready (issue
#1106).** During that hold HSEM builds an EV-only fallback plan for each EV
with smart charging on. Because the house load is unknown, the fallback is
**grid-only**: it charges in the cheapest import slots before your deadline and
assumes no solar surplus, so it may miss free PV but never counts on solar the
house is already using. Slots without a published price yet are estimated from
the same time on an earlier day, never treated as free. The home battery stays
held throughout. `sensor.hsem_ev_optimal_charging_plan` shows the fallback plan
with `data_quality.mode: ev_only_fallback` and the `load_forecast` reason. The
normal co-optimised plan takes over as soon as the forecast recovers. An unknown
EV SoC still means no charging, and force charge still overrides the fallback.

**The switch auto-disables when the EV disconnects (issue #900).** If the
EV is unplugged while force-charge-now is on, HSEM resets the switch to off
as soon as the disconnect is detected, instead of leaving it armed. This
prevents forced full-power charging from silently resuming the next time
the EV is plugged in — you must re-enable the switch explicitly for another
forced session.

### Charge immediately below a minimum SoC

Smart charging is deadline-driven: an EV at 5 % with a 07:00 deadline normally
waits for the cheap night slots. To keep a minimum range available at all
times, enable `switch.hsem_ev_min_soc_charge_enabled` (or
`switch.hsem_ev_second_min_soc_charge_enabled`) and set the threshold with
`number.hsem_ev_min_soc_charge_soc` (or
`number.hsem_ev_second_min_soc_charge_soc`, 1–100 %, default 20 %). Both are
also in the EV charger step of the config/options flow, and are off by default
(issue #1323).

While the EV's SoC is **below** the threshold, HSEM overrides the current slot
to the charger's fuse-limited whole-amp nameplate, like Force Charge Now:

- **Whatever the price, deadline, target SoC or smart-charging switch.**
- **Stops at the threshold.** The override is re-evaluated every cycle. Once
  the SoC is at or above the threshold, the normal plan takes over again on
  that cycle. The SoC is the one the planner uses: the delivered-energy-credited
  estimate when it is available, so a slow car API does not keep it charging
  past the threshold, otherwise the reported SoC.
- **Never on an unknown SoC** (unavailable sensor) and **never on an explicitly
  disconnected EV.** Debug logging says why it did not fire.
- **Needs the EV's planned load enabled.** The switch and number only exist
  then, because the override commands the planned-load charger nameplate.
- **Survives the load-forecast hold** on both the planner and the non-planner
  hold path. The home battery stays held.
- **Both EVs share the main-fuse headroom.** When both are below their minimum,
  the primary EV gets its nameplate first and the second EV gets what is left.
- **Battery protection is unchanged.** While the EV charges, the house battery
  discharge cap is 0 W unless `hsem_ev_charger_force_max_discharge_power`
  (or the second-EV equivalent) is enabled, as for any other EV session, so
  the charge comes from PV and the grid.

The current slot's EV energy, grid import and cost are rewritten together
(planner-spec invariant 13), and the EV plan sensor shows the slot as charging.

### Session-aware EV demand

When an EV is actively drawing power, HSEM distinguishes demand it can
command from demand it can only observe (issue #789). This prevents a
running charger from reserving hours it does not need, or from authorising
itself after Smart Charging has been turned off.

**How it works:**

1. The coordinator reads `live.ev.is_charging` and `live.ev.power_w`.
2. For a **managed** session (smart charging enabled and connected), only the
   remaining minutes of the current slot are fixed to the observed power,
   capped by the EV's own remaining target. Later slots stay controllable
   and are selected by price/PV like any other flexible allocation.
3. For an **unmanaged** session (smart charging disabled, disconnected, or
   incompletely configured — HSEM never emits a command for it), up to two
   hours of future slots are fixed as physical demand (slot count is
   resolution-dependent: 8 slots at 15-minute, 4 at 30-minute, 2 at
   60-minute), but no `ev_smart_charging` label or charger command is
   published for it.
4. Primary and second EV certainty windows are tracked independently — an
   unmanaged second EV's window can never make a different, managed first
   EV's flexible slots look session-fixed.
5. A grid-charge prevention constraint blocks battery grid-charging during
   the union of every EV's fixed slots.

**Conditions:**

- Activates only when `live.ev.is_charging == True` AND `live.ev.power_w > 0`.
- Applies independently to the second EV if configured.
- With a configured EV Actual Charging Power Sensor, measured session energy
  is also credited against a stale vehicle SoC reading until its own
  telemetry catches up; disconnecting or restarting the integration clears
  that in-memory credit (`utils/ev_delivered_energy.py`).

See [planner-spec.md](planner-spec.md) _Session EV invariant_ for the exact
per-slot energy bounds.

---

## Securing the OCPP connection (TLS)

By default the built-in OCPP servers speak plain `ws://`: traffic is
unencrypted and any device on the LAN can connect under any charge point ID.
`hsem_ocpp_tls_mode` (OCPP step of the options flow) adds the certificate
side of the OCPP 1.6 Security Whitepaper to **both** OCPP servers (issue
#1341):

| Mode   | Charger URL                     | What the charger must do                                                                                      |
| ------ | ------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| `off`  | `ws://<ha-host>:<port>/<cpid>`  | Nothing (default, unchanged behaviour)                                                                        |
| `tls`  | `wss://<ha-host>:<port>/<cpid>` | Trust the CA that signed the server certificate (security profile 2, without HTTP Basic auth)                 |
| `mtls` | `wss://<ha-host>:<port>/<cpid>` | Also present a client certificate signed by the client CA, with its CN equal to `<cpid>` (security profile 3) |

If the certificates cannot be loaded or generated, **neither OCPP server
starts** and HSEM logs `OCPP TLS setup failed, OCPP server(s) not started`.
HSEM never falls back to plain `ws://`, because that would turn encryption off
without telling you.

### Certificates HSEM generates

Leave the three path fields empty and HSEM creates what it needs on the next
start, in Home Assistant's SSL folder:

- `/ssl/hsem/ocpp/` on HA OS and Supervised installs, where `/ssl` is the
  folder the `http:` integration and the Let's Encrypt add-on also use;
- `<config>/ssl/hsem/ocpp/` on Container and Core installs, which usually have
  no `/ssl`.

HSEM only writes inside its own `hsem/ocpp/` subfolder, never directly into
`/ssl`, so files such as `fullchain.pem` and `privkey.pem` are never touched.
Private keys are written readable by the owner only (`0600`).

| File                          | What it is                                                                                                                      |
| ----------------------------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `ca.crt` / `ca.key`           | HSEM's private CA (RSA 3072, 10 years). Install `ca.crt` in the charger's trust store. Never overwritten.                       |
| `server.crt` / `server.key`   | Server certificate (RSA 2048, 1 year) signed by the CA. Its SANs are Home Assistant's LAN IPs, host name and internal URL host. |
| `clients/<cpid>.crt` / `.key` | Client certificates issued by `hsem.ocpp_generate_client_certificate` (2 years).                                                |

The server certificate is reissued automatically on start-up when it expires
within 30 days, when Home Assistant's IPs or host name change, or when it was
not signed by the current CA. The CA is kept, so chargers keep trusting the
new certificate. To start over with a new CA, delete both `ca.crt` and
`ca.key`: chargers then need the new `ca.crt`. A CA with only one of the two
files left is reported as an error rather than replaced.

### Using your own certificates

Set `hsem_ocpp_tls_server_cert_path` and `hsem_ocpp_tls_server_key_path` to
PEM files you manage (both or neither). For `mtls`, set
`hsem_ocpp_tls_client_ca_path` to the CA that signs your chargers'
certificates; leave it empty to use HSEM's CA. A certificate you supply is
never rotated by HSEM, which logs a warning when it expires within 30 days.

### Setting up mutual TLS

1. Set `hsem_ocpp_tls_mode` to `mtls` and save. Any TLS setting change
   reloads HSEM, which restarts the OCPP servers and creates the CA and server
   certificate if needed.
2. If the charger needs a certificate uploaded, call
   `hsem.ocpp_generate_client_certificate` with `cpid` set to the charge point
   ID the charger connects with. Upload the returned `certificate_path` and
   `key_path` files to the charger, and `ca_certificate_path` as its trusted
   CA. See [the services reference](services-reference.md).
3. Set the charger's backend URL to `wss://<ha-host>:<port>/<cpid>`.

The certificate's CN must equal the **last segment** of the URL path. A
charger configured as `wss://<ha-host>:9000/ocpp/` that appends its own ID
connects on `/ocpp/<id>`, so its CN must be `<id>`. A valid certificate with a
different CN is refused with HTTP 403 before the connection is accepted, so a
charger cannot take over another charger's session with its own certificate.

Some chargers come with a certificate named after their serial number rather
than the charge point ID they connect with. For those, turn on
`hsem_ocpp_tls_allow_cn_mismatch`. The certificate must still be signed by the
client CA, but the name check is skipped: **any** certificate from that CA can
then connect under **any** charge point ID, and could displace another
charger's session. HSEM logs a warning on every such connection. Only turn it
on when the client CA signs certificates for your own chargers alone.

Diagnostics (`hsem.export_diagnostics` and _Download diagnostics_) include an
`ocpp_tls` block: mode, certificate source, server certificate expiry, SANs,
the CA's SHA-256 fingerprint and whether CN mismatches are allowed, or the setup
error. Key material never appears
in diagnostics, logs or service responses.

---

## Sensor entities

After setup, plan and executable-current sensor entities are created:

| Entity                                        | States     | Meaning                                                                                                            |
| --------------------------------------------- | ---------- | ------------------------------------------------------------------------------------------------------------------ |
| `sensor.hsem_ev_optimal_charging_plan`        | see below  | Primary EV plan state                                                                                              |
| `sensor.hsem_ev_second_optimal_charging_plan` | see below  | Second EV plan state                                                                                               |
| `sensor.hsem_ev_charger_current_limit`        | whole amps | Primary current ceiling for the active slot; unavailable and `0` until a successful live plan owns it (issue #789) |
| `sensor.hsem_ev_second_charger_current_limit` | whole amps | Second-EV current ceiling with the same fail-closed semantics                                                      |

### Sensor states

| State                     | Meaning                                                                                                                                  |
| ------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `not_connected`           | EV is not plugged in (connected sensor is `off`)                                                                                         |
| `smart_charging_disabled` | Feature is disabled, or the smart charging entity is `off`                                                                               |
| `fully_charged`           | EV is already at or above target SoC — nothing to plan                                                                                   |
| `charging`                | EV is scheduled to charge in the current slot                                                                                            |
| `waiting`                 | EV is connected, energy is needed, but current slot has no planned load (e.g. slot is after the deadline or all load is in future slots) |
| `unavailable`             | Feature is not configured or `battery_capacity_kwh`/`charger_power_kw` is zero                                                           |

### Sensor attributes

Both sensors expose full plan details as attributes:

```yaml
battery_capacity_kwh: 86.0
charge_power_kw: 11.0
current_soc: 32.0
target_soc: 80.0
ev_connected: true
total_kwh_needed: 41.3
deadline: "2026-05-15T07:00:00+02:00"
current_slot_planned_load_kwh: 9.2
planned_load_by_slot:
  "2026-05-15T10:00:00+02:00": 9.2
  "2026-05-15T11:00:00+02:00": 11.04
  "2026-05-15T01:00:00+02:00": 11.04
  "2026-05-15T02:00:00+02:00": 10.1
charging_slots:
  - start: "2026-05-15T10:00:00+02:00"
    end: "2026-05-15T11:00:00+02:00"
    estimated_charged_kwh: 9.2
    solar_surplus_kwh: 10.5
    import_needed_kwh: 0.0
    import_price: 1.25
    estimated_cost: 0.0
data_quality: {}
```

---

### How well was the charging timed?

With EV planning enabled, `sensor.hsem_performance_ev_charging_efficiency`
(on the HSEM Financial device) scores the last 24 hours of charging against
perfect hindsight: 100 % means the energy was delivered at the cheapest times
the plug-in window and the deadline allowed, 0 % means no better than plugging
in and charging at full power. It needs the charger's power sensor and its
connected sensor. See
[EV charging efficiency](sensors-reference.md#ev-charging-efficiency).

## Troubleshooting

### Sensor shows `unavailable`

The most common cause is that the feature has not been configured yet, or the
`battery_capacity_kwh`/`charger_power_kw` fields are still at their default of `0`.

**Fix:** Go to **Settings → Devices & Services → HSEM → Configure** and complete the
EV Optimal Charging Plan step. Make sure battery capacity and charger power are both
set to non-zero values.

### Sensor shows `not_connected` but the car is plugged in

The connected binary sensor is reporting `off`. Check:

- The entity ID is correct in HSEM config.
- The binary sensor is actually `on` in HA Developer Tools → States.
- If you have no connected sensor configured, HSEM assumes the EV is always connected.

### Sensor shows `smart_charging_disabled`

Either:

- `hsem_ev_planned_load_enabled` is `False` — toggle it to `on` in the config.
- The smart charging entity (if configured) is currently `off`. This is intentional
  — it lets you temporarily disable smart EV scheduling without changing HSEM config.

### EV is charging but home battery also charges from solar

Check the raw CT-position setting and the configured EV power entity. With an
upstream CT, HSEM needs authoritative per-EV power telemetry to normalize live
and historical house demand. The internal `base_load_includes_ev` value is
derived automatically per EV; it should not be edited or inferred directly from
the CT position.

### EV always charges from grid, never from solar

This was a bug fixed in PR #397. The EV planner was computing solar surplus from
`estimated_net_consumption` which is `0.0` at planning time. It is now computed from
raw `pv - house_load` fields.

If you are on a version before this fix, update HSEM.

### Starts and stops from the charger app or an RFID card (issue #1393)

HSEM keeps control of the charger while smart charging is on. A start or stop
from the charger app or an RFID card does not change the plan. If you stop
charging from the app during the day, HSEM still starts the planned charge at
night.

`transaction_started_by` on `sensor.hsem_ocpp_charger_status_sensor` shows who
started the open transaction:

- `hsem`: HSEM's own `RemoteStartTransaction` (idTag `HSEM`)
- `local`: any other idTag, for example an RFID card, the vendor app, or a
  charger in free-vend mode, which starts a transaction on every plug-in
- `unknown`: a transaction HSEM adopted from `MeterValues` after a restart

A local start is logged at info level. The idTag itself is logged at debug
level only, since it can be an RFID card number.

To take control back yourself, turn smart charging off. To charge now, use
Force Charge Now.

### How real chargers follow HSEM's ceiling

HSEM publishes a **ceiling**, not a setpoint. `sensor.hsem_ev_charger_calculated_power`
and `sensor.hsem_ev_charger_current_limit` are diagnostic entities: HSEM owns the
_economics_ (how many amps are worth drawing this slot) while the charger or an
external controller keeps _final authority_ and may only ramp within that ceiling.
The one exception is the built-in OCPP server — when `hsem_ocpp_enabled` is on,
HSEM dispatches `SetChargingProfile` and the value is a real setpoint (with its own
anti-flap start/stop windows and a 50 W material-change filter). While a managed
OCPP charger ramps down toward a lower command, HSEM temporarily reserves its
still-live draw from the Huawei battery discharge cap to avoid a phase-fuse
transient. This reservation never applies to an externally controlled charger:
for that charger, a planned `0 W` means HSEM has no command, so its grid draw
must not suppress planned battery discharge for house load (issue #1086).
The requested amperage is derived from the same command and phase topology backing
`sensor.hsem_ev_charger_current_limit` — never a flat default — via
`coordinator_helpers.ocpp_charge_target()` (issue #886), and is exposed for
diagnostics as `requested_current_a` on `sensor.hsem_ocpp_charger_status_sensor`.

**Start and stop window timing (issue #1381).** A positive target waits
`hsem_ocpp_start_window_s` in `"starting"`, and a zero target waits
`hsem_ocpp_stop_window_s` in `"stopping"`. On entering either wait, HSEM arms
a timer for the rest of the window. When it fires, HSEM re-applies the latest
target, so `RemoteStartTransaction` + `SetChargingProfile` (or the stop) go out
at window expiry, not on the next coordinator cycle. The timer is cancelled
when the target flips, the state machine leaves the wait, or HSEM unloads.
Force charge now (`switch.hsem_ev_force_charge_now`, and the second-EV
switch) is an explicit command and skips the start window: the start commands
go out on the cycle the switch triggers. The minimum-SoC charge, negative-price
auto-full and cheap-price charge are automatic, threshold-driven overrides and
keep the start window.

**Charger device handlers and blocked starts (issue #1383).** Charger-specific
behaviour lives in `custom_sensors/ocpp_devices/`, one module per brand. HSEM
picks the handler from the `BootNotification` vendor and model and shows it as
`handler` on `sensor.hsem_ocpp_charger_info_sensor` (`go-e` or `generic`).

- **go-e:** before every `RemoteStartTransaction`, HSEM writes `ForceState=Neutral`
  with `ChangeConfiguration`. go-e sets `ForceState=Off` when charging is stopped
  in its own app, and while it is `Off` the charger accepts every OCPP command and
  delivers no power. HSEM no longer trusts the value it read at boot, since it
  goes stale as soon as the app changes it.
- **Blocked start:** when HSEM has started the charger with a positive profile and
  the connector stays `SuspendedEVSE` for more than 90 s, HSEM runs the handler's
  recovery every 5 minutes. The generic handler sends `GetConfiguration` and
  `TriggerMessage` (`StatusNotification`). The go-e handler writes `ForceState`
  first. After 3 failed attempts HSEM raises a Home Assistant repair issue, which
  clears itself once the charger leaves `SuspendedEVSE` or the plan drops to zero.
- `ChangeAvailability` is not used for recovery. It controls Operative/Inoperative
  (connector `Unavailable`), not `SuspendedEVSE`, and cycling it can interrupt a
  session.

**Charging rate unit (issue #1001).** Charging profiles are published in the
unit the charger actually accepts: after `BootNotification` HSEM reads the
charger's reported `ChargingScheduleAllowedChargingRateUnit` from its
`GetConfiguration` reply. With the default `hsem_ocpp_charging_rate_unit: auto`,
a charger reporting watt support (`Power`/`W`) receives the ceiling in **watts**
— phase-agnostic, so an auto-phase-switching charger maps the wattage to its
own 1/3-phase decision with no amp ambiguity. Amp-only chargers receive amps
with `numberPhases` set to the intended phase mode (1 or 3; mode-derived for
`three_phase_switchable`), so even an amp profile states whether the limit is
a one-phase or three-phase command. Set the option to `amps` or `watts` to
force a unit when a charger misreports its support. A unit renegotiation
(e.g. the capability reply arriving after the first send) re-publishes the
profile in the new unit even at an unchanged wattage.

When starting a session, HSEM also sends `RemoteStartTransaction` (fixed
`idTag: "HSEM"`, `connectorId: 1`) alongside `SetChargingProfile` if the
charger has no active transaction yet (`transaction_id` unset) — a charging
profile alone only configures a ceiling, it does not authorize or start a
session. The request names connector 1, the connector every HSEM charging
profile targets: `connectorId` is optional in OCPP 1.6, but an EVBox Elvi
rejects a remote start without it (issue #1550). If your
charger requires local authorization (RFID/app) before it will accept a
remote start, configure it for free-vending / no-authorization-required, or
`RemoteStartTransaction` will be rejected and the charger stays in
`SuspendedEVSE` regardless (issue #892).

The final confirmation that a session actually started is still the
charger's own, separately-initiated `StartTransaction` message, not a
CALLRESULT reply. While a session stays unconfirmed (`transaction_id` still
unset) after a start attempt, HSEM retries `RemoteStartTransaction` roughly
once a minute rather than giving up after a single attempt, so a rejected,
dropped, or unanswered start request is retried automatically. It stops
retrying the moment `StartTransaction` arrives.

HSEM allocates the transaction ID itself when `StartTransaction` arrives — it
does not trust a `transactionId` in the charger's request (issue #906). Per
OCPP 1.6 §5.14, that field doesn't exist on `StartTransaction.req` in the
first place; assigning one is the central system's job. Before this fix,
every session's transaction ID silently defaulted to `0`, and a charger
firmware that treats `0` as an unset/sentinel value could then reject or
ignore a subsequent `RemoteStopTransaction` naming it.

Transaction IDs are unique across HSEM restarts (issue #1404). The counter
restarts at 1 when HSEM restarts, so HSEM takes the current Unix time as a
floor: the next ID is the larger of the counter and the clock in seconds.
No ID is stored. After January 2038, when the clock passes the int32
range, the counter is used alone.

Because IDs only rise, HSEM can recognise a stale stop:

| Charger sends                                            | HSEM does                                                                                                    |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------ |
| `StopTransaction` with the open ID, a higher ID, or none | Ends the open transaction, as before                                                                         |
| `StopTransaction` with a lower ID than the open one      | Answers `Accepted`, logs a warning, and keeps the open transaction and its session energy                    |
| `StatusNotification` `Available` while HSEM holds an ID  | Treats the transaction as ended, zeroes power, logs a warning, and blocks MeterValues from adopting it again |

A connector in `Available` has no transaction in the OCPP 1.6 state
machine, so the last rule also covers firmware that numbers transactions
itself.

**CALLRESULT status is now tracked for the three commands HSEM sends**
(`RemoteStartTransaction`, `SetChargingProfile`, `RemoteStopTransaction`,
issue #906). A `"Rejected"`/`"NotSupported"` response is logged as a warning
and recorded per charger as `last_call_status` on
`sensor.hsem_ocpp_charger_status_sensor`'s CPID attribute — so if your charger
rejects a requested amperage (e.g. it keeps charging at whatever was set
locally in its own app instead of HSEM's `requested_current_a`), that
rejection is now visible instead of silently assumed successful. A rejected
`SetChargingProfile` is retried on the same roughly-once-a-minute cadence as
a rejected start, without waiting for the target to change materially.

**`SetChargingProfile` accepted but the amp limit may never actually apply
(issue #920 follow-up).** Found on a go-e Charger V4 (firmware 60.6, OCPP
1.6) via `hsem.ocpp_debug_start_charging` plus the new wire-level DEBUG
logging: `RemoteStartTransaction` and `SetChargingProfile` were both
accepted (`"status": "Accepted"`) and `StartTransaction` confirmed, but the
requested amperage was not enforced. An initial attempt at the root cause —
switching `chargingProfileKind` from `"Relative"` to `"Absolute"` on the
theory that OCPP 1.6 §3.11 restricts `"Relative"` to `TxProfile`-purpose
profiles only — turned out to be unsupported by real-world evidence: the
mature [`lbbrhzn/ocpp`](https://github.com/lbbrhzn/ocpp) Home Assistant
integration uses `"Relative"` universally, across `ChargePointMaxProfile`,
`TxProfile`, and `TxDefaultProfile` alike, tested against a very wide range
of real charger models. That change was reverted.

The more likely real cause, found by cross-checking `lbbrhzn/ocpp`'s
`ocppv16.py::set_charge_rate()`: HSEM only ever sent a `TxDefaultProfile`
(transaction-agnostic — necessary because it's sent immediately after
`RemoteStartTransaction`, before the transaction ID is even confirmed).
Some chargers only actually throttle an _ongoing_ session via a
transaction-scoped `TxProfile`, treating a bare `TxDefaultProfile` as a
lower-priority default that doesn't override a session already running
under the charger's own local decision. HSEM now also sends a `TxProfile`
carrying the confirmed `transactionId` once
`ChargerSession.transaction_id` is known (at a higher `stackLevel` than the
`TxDefaultProfile`) — matching `lbbrhzn/ocpp`'s dual-profile strategy.
Note the initial `SetChargingProfile` sent alongside `RemoteStartTransaction`
is necessarily `TxDefaultProfile`-only, since the transaction ID isn't known
until the charger's own `StartTransaction` arrives — HSEM now re-sends the
profile from `_handle_start_transaction()` at that point specifically so the
`TxProfile` companion gets a chance to bind to the now-known transaction.
That resend runs as a **detached background task**, not awaited inline —
`OCPPServer._dispatch()` only sends the `StartTransaction` CALLRESULT after
the handler returns, so awaiting two more `SetChargingProfile` CALLs first
would put unsolicited messages on the wire before the charger gets the
response to its own still-pending request. Some charger firmware handles
messages strictly request/response and can stop responding altogether if
that ordering is violated.

**A transaction the charger opened before HSEM restarted used to be
invisible to HSEM, deadlocking start _and_ stop (issue #920 follow-up).**
`ChargerSession` is recreated with `transaction_id = None` on every
WebSocket connect, and only `StartTransaction` ever set it — so if the
charger still had a transaction open from before an HSEM restart (or a
reconnect), HSEM never learned about it. That deadlocks both directions at
once:

- **Stop did nothing at all.** `_send_remote_stop()` sees
  `transaction_id is None`, logs "no active transaction — skipping
  RemoteStopTransaction (nothing to stop)", and never puts anything on the
  wire. The charger's transaction stays open forever.
- **Start was rejected.** A charger rejects `RemoteStartTransaction` when
  that connector already has a transaction in progress — so the stale
  transaction blocks every new one.

Observed exactly this way against a go-e Charger V4, which reported
`transactionId: 2` on every `MeterValues` for 45 minutes while HSEM
believed nothing was running, rejecting each `RemoteStartTransaction` and
silently skipping each stop.

`MeterValues` is the only inbound message that routinely carries the live
`transactionId`, which makes it the natural recovery point. HSEM now adopts
it whenever it has none recorded — the same "self-heal after restart"
approach [`lbbrhzn/ocpp`](https://github.com/lbbrhzn/ocpp) uses. Adoption
is guarded against reviving a transaction that has just ended (a charger's
closing meter values arrive _after_ its `StopTransaction`): both an
explicit `Transaction.End` reading context and the last transaction ID seen
stopping on that CPID are checked, and that per-CPID marker is stored on
the server so it survives the reconnect that replaces the session object.
`send_remote_start()` also now skips re-authorizing an already-open
transaction rather than sending a request the charger will only reject.

**A charger-local "don't charge" state overrides every OCPP command
(issue #920).** Confirmed against a go-e Charger V4 (firmware 60.6) by
dumping `GetConfiguration` before and after pressing "stop charge" in the
go-e app:

| Key                                       | Value                        | Why it matters                                                                                                                      |
| ----------------------------------------- | ---------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `ForceState`                              | `Neutral` → `Off` after stop | Vendor-specific and **writable**. While `Off`, the charger accepts every OCPP command and obeys none, sitting in `SuspendedEVSE`.   |
| `Station-MaxCurrent`                      | `12` (read-only)             | The charger's own physical cap. Requesting more (HSEM defaulted to 16 A) is valid but cannot raise it — so nothing visibly changes. |
| `ChargeProfileMaxStackLevel`              | `20`                         | Higher stack levels win. HSEM used to install at 0/1 — the bottom — so any pre-existing profile outranked it.                       |
| `ChargingScheduleAllowedChargingRateUnit` | `Current`                    | Amps are the right unit for this charger.                                                                                           |
| `GetCompositeSchedule`                    | CALLERROR `NotImplemented`   | Advertised under `SmartCharging`, but not actually implemented.                                                                     |

`ChangeAvailability` does **not** address this: it toggles
Operative/Inoperative (connector status `Unavailable`), a different axis
from `SuspendedEVSE`. Nothing in the OCPP core profile clears a vendor
force-off — it has to be written back through the vendor key. HSEM now
writes `ForceState=Neutral` before every remote start, gated on the charger
actually reporting the key (so other brands never see it) and on it
actually being `Off` (a no-op otherwise).

**Stopping is standard OCPP only — no vendor key.** HSEM sends:

1. **`SetChargingProfile` with a `0 A` limit** — the idiomatic, fully
   generic way an energy-management system says "draw nothing". Same
   mechanism as any other limit, just at zero.
2. **`RemoteStopTransaction`** — the correct protocol action for ending
   the transaction itself.

Nothing vendor-specific is written. An earlier version of this also wrote
the `ForceState` vendor key on every stop, on the theory that ending the
transaction alone wasn't enough — but isolated testing (sending _only_ the
0 A profile, nothing else) proved it stops a go-e Charger V4 on its own,
confirmed by the charger's own app reporting "stopped by OCPP". Writing a
vendor key when the generic mechanism already works would leave the
charger locally forced off after every single stop for no reason, so that
step was removed. A charger that genuinely needs a vendor write to
actually stop can still be reached manually via `hsem.ocpp_debug_set_configuration`
(see [Services Reference](services-reference.md)) — nothing was removed
from the API, only from the automatic path.

Step 1 runs even when no transaction is open, because a charger can
free-vend with power flowing and no transaction at all. It is skipped when
nothing looks like it is charging, though: a `TxDefaultProfile` **persists
on the charger**, so writing 0 A at an idle connector HSEM never commanded
would leave a lasting block — and could silently stop you charging by hand.
For the same reason HSEM clears its own charging profiles (IDs 1 and 2, by
ID, so nothing another system installed is touched) when the OCPP server
shuts down.

**The `ForceState` recovery on _start_ is unaffected and still automatic.**
A go-e parks `ForceState` at `Off` when charging is stopped from its own
app — a completely different scenario from HSEM's own stop above, and one
the 0 A-profile test says nothing about. While `Off`, the charger accepts
every OCPP command and obeys none of them. HSEM clears it back to `Neutral`
before every remote start, gated on the charger actually reporting the key
(so other brands never see it) and on it actually being `Off` (a no-op
otherwise) — so if you stop a charge from the go-e app, HSEM's next
`RemoteStartTransaction` still works without you needing to clear anything
yourself.

**If you request an amp value and it doesn't seem to apply, wait before
concluding it didn't work.** HSEM's own coordinator re-solves the plan
within a few seconds of a charger reporting `StartTransaction` (the
debounced refresh from issue #908), and that re-solve can legitimately
compute a _different_ target than whatever you just set — this is the
live planner doing its job, not a stale or ignored command. Check the
requested amperage 20–30 seconds after it settles, not immediately, or use
`hsem.set_temporary_override` to pin a stable mode while testing manually.

More generally, HSEM now **asks** rather than assumes: a `GetConfiguration`
is issued when a charger boots, and the reply drives charge-profile stack
levels, the station current cap, and both take-over steps. Use
`hsem.ocpp_debug_diagnostics` to see the same dump yourself.

**If the requested amps never seem to apply,** check `Station-MaxCurrent`
in that dump first. Requesting _above_ the station's own cap is accepted
but cannot raise it, so nothing changes — HSEM logs a warning naming both
numbers when this happens. To verify amp control is working at all, request
a value comfortably below the cap (and at or above `MinChargingCurrent`).

**A charger's connector status can change independently of any OCPP command
HSEM sent — this is not necessarily a bug.** In one test session against the
same go-e Charger V4, `StatusNotification` reported `"Charging"` roughly 36
seconds _after_ a `RemoteStopTransaction` had already been accepted and
`StopTransaction` confirmed the transaction closed, with no `MeterValues`
reporting non-zero power at any point. A charger's connector status reflects
what's physically happening at the plug, which is driven by the charger's
own local logic (cable/car presence, its own charge-mode setting, PV-surplus
automation, etc.) as much as by the OCPP central system's authorization.
If a charger doesn't track HSEM's `RemoteStartTransaction`/
`RemoteStopTransaction`/`SetChargingProfile` at all — starting or stopping on
its own schedule regardless of what HSEM sent — check the charger's own
local configuration for whatever setting hands charging-decision authority to
the OCPP central system (often labelled something like "remote"/"neutral"/
"OCPP-controlled" mode, as opposed to the charger's own automatic/PV-surplus/
scheduled modes). This is a charger-configuration issue, not something
fixable from the CS side of the OCPP link.

**A `RemoteStopTransaction` that completes at the protocol level does not
guarantee the charger actually stopped delivering power.** Testing against
the same go-e Charger V4, `RemoteStopTransaction` was accepted and the
charger's own subsequent `StopTransaction` confirmed the transaction closed
(`transaction_id` cleared) — the OCPP exchange itself completed exactly as
specced. If a charger still appears to keep charging after that, it points
to charger-side firmware behavior (the relay/output not actually being cut
on remote stop) rather than an HSEM-side protocol bug, and is worth
reporting to the charger vendor with the DEBUG log excerpt as evidence.

The charge point ID (`hsem_ocpp_cpid`) must match the path segment your
charger connects with — HSEM derives it from the WebSocket connection path
(`ws://host:port/` → `"default"`, `ws://host:port/222819` → `"222819"`),
not from anything in `BootNotification`. Leave `hsem_ocpp_cpid` empty only
if your charger connects to the bare root path. The diagnostic `url`
attribute on `sensor.hsem_ocpp_charger_status_sensor` already includes the
configured CPID, so pointing your charger at exactly that URL is always
correct.

**Further stability hardening (issue #892):**

- A failed send (e.g. the WebSocket write itself throws) is never mistaken
  for success — the anti-flap state machine only commits a start/stop
  transition once the command actually reaches the socket, and retries on
  the next cycle otherwise.
- The anti-flap state machine's current state (`"idle"`, `"starting"`,
  `"charging"`, `"stopping"`) is exposed as `anti_flap_state` on
  `sensor.hsem_ocpp_charger_status_sensor` for diagnostics.
- A disconnect resets all anti-flap bookkeeping, so a reconnecting charger
  goes through a clean start window rather than inheriting stale state
  from before the drop.
- A reconnect under the same CPID closes any still-open previous
  WebSocket first, so a stale connection is never silently orphaned.
- The embedded WebSocket server pings every 30 seconds
  (aiohttp's `heartbeat`) and closes the connection if a charger stops
  responding, detecting a dead connection faster than waiting on OCPP's
  own application-level `Heartbeat` interval.

To stop, HSEM sends `RemoteStopTransaction` with the transaction's
`transactionId` — mandatory per OCPP 1.6. If the anti-flap target drops back
to zero before a session ever started (no `RemoteStartTransaction` was sent
yet), there is nothing to stop and HSEM skips the call rather than sending an
invalid, schema-violating request (issue #892).

Sending the stop request is not the end of it: the ground-truth confirmation
that the charger actually stopped is its own subsequent `StopTransaction`
call clearing `transaction_id`, mirroring how `StartTransaction` confirms a
start (issue #906). If `transaction_id` is still set once the stop window
has elapsed, HSEM retries `RemoteStopTransaction` roughly once a minute
instead of assuming a single attempt worked — a charger that silently
ignores or rejects the first stop request no longer gets stuck charging.

### OCPP messages HSEM answers (issue #1390)

Every message the charger sends gets a reply, as OCPP-J 1.6 requires.

| Charger message                                                                                                          | HSEM reply                                                                          |
| ------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------- |
| `BootNotification`, `Heartbeat`, `StatusNotification`, `MeterValues`, `Authorize`, `StartTransaction`, `StopTransaction` | Handled, see the sections above                                                     |
| `DataTransfer`                                                                                                           | `UnknownVendorId`. HSEM implements no vendor extensions                             |
| `FirmwareStatusNotification`, `DiagnosticsStatusNotification`                                                            | Empty reply. The status is logged at info level                                     |
| `SecurityEventNotification`                                                                                              | Empty reply. Type, timestamp and techInfo are logged at warning level (issue #1406) |
| Anything else                                                                                                            | CALLERROR `NotImplemented`                                                          |

If a handler fails, the charger gets CALLERROR `InternalError` and the error is
logged. Before, HSEM sent nothing in both cases, and some chargers waited for
their own timeout or held back later messages.

### Preventing free-vend on fresh connect (issue #969)

Some OCPP chargers (confirmed: go-e Charger V4) authorize and start a
transaction **locally**, on cable insert, without ever waiting for HSEM's
`RemoteStartTransaction` — the charger's own `StatusNotification`/
`StartTransaction` arrive with no preceding command from HSEM at all. Since
HSEM deliberately does **not** maintain a standing 0 A block while idle (see
above — that was removed as part of the issue #920 follow-up, because it
could silently prevent a user's manual/local charging whenever HSEM has no
plan at all, e.g. smart charging disabled), a car plugged into a
free-vending charger would draw power at the charger's own default rate for
however long it takes the planner's next cycle to catch up and compute a
real target.

HSEM closes that gap with a **transient** gate, scoped to exactly this
narrow window rather than reintroducing a general idle-time block:

- **Armed** the instant a charger's own `StatusNotification` reports its
  status leaving `"Available"` (cable/car connected) while HSEM's anti-flap
  state is still `"idle"` — i.e. HSEM has not itself already started this
  charge. This is the earliest signal available, ahead of a self-authorizing
  charger's own `StartTransaction`. Arming immediately installs a 0 A
  `SetChargingProfile`, reusing the same generic zero-current mechanism the
  stop path uses.
- **Resolved** the moment `update_charge_target()` is next called for this
  connector — which happens on the very next coordinator cycle, itself
  triggered promptly by the same debounced out-of-cycle refresh issue #908
  wired for OCPP events (typically within a couple of seconds of the
  connect, not the full ~5 minute polling interval). If the planner's first
  decision allocates real power, the normal start path installs it,
  replacing the transient 0 A profile. If the first decision is still zero,
  what happens depends on whether the EV is _managed_ (planned-load feature
  enabled, car connected, smart charging on) — issue #990:
  - **Managed EV:** the zero is an _enforced_ zero — HSEM holds the 0 A
    profile. "HSEM wants zero" must never actuate identically to "HSEM has
    no opinion", which is what clearing the profile would do.
  - **Unmanaged EV** (smart charging disabled, feature off): the zero
    carries no intent, so HSEM actively clears its own 0 A profile via
    `ClearChargingProfile` rather than leaving it standing — otherwise the
    gate itself would become the exact issue #920 regression it exists to
    prevent.
- **Released** immediately if the car is unplugged (connector-level status
  returns to `"Available"`), whether the planner had already decided or was
  still holding an enforced zero — nothing is left gated with no connection
  behind it. If an EV later _becomes_ unmanaged while held at an enforced
  zero (smart charging switched off mid-hold), the next coordinator cycle
  releases the profile exactly once.

### MeterValues HSEM asks for (issue #1391)

After the charger's `GetConfiguration` reply, HSEM writes two keys with
`ChangeConfiguration`. It writes a key only when the charger reports it, it is
not read-only, and its value is not good enough already:

- `MeterValueSampleInterval` = `60`, when it is `0`, missing a number, or
  slower than 60 s. A charger that already samples faster keeps its setting.
- `MeterValuesSampledData` =
  `Energy.Active.Import.Register,Power.Active.Import,Current.Import`, when one
  of them is missing. If the charger reports a shorter
  `MeterValuesSampledDataMaxLength`, HSEM writes only the first ones.

`Current.Import` per phase is shown as `phase_currents_a` and `active_phases`
on `sensor.hsem_ocpp_charger_status_sensor`. A charger that rejects the write
keeps its own setting. HSEM tries again only after the next `GetConfiguration`
reply.

### What a planned zero guarantees (issue #990)

When the plan allocates **0 W** to a managed, plugged-in EV, HSEM guarantees
the charger is actively held at zero: a 0 A charging profile is installed
(or retained), and any active transaction is stopped — including a
**charger-initiated** (free-vend) session HSEM never started. A charger that
opens its own `StartTransaction` is driven to zero via the same stop path
(0 A profile plus `RemoteStopTransaction`) once the anti-flap stop window
elapses.

HSEM **deliberately relinquishes control** — clearing its own profiles —
only when the EV is genuinely unmanaged: the planned-load feature is off,
smart charging is switched off, or the car is unplugged. While unmanaged,
HSEM neither enforces a zero nor stops a locally started session.

**Switching smart charging off hands the charger back immediately, even
mid-session (issue #1105).** If HSEM is charging the car when you turn
`switch.hsem_ev_smart_charging` (or the second-EV switch, or the planned-load
feature) off, HSEM clears its own charging profiles on the next cycle. It
does **not** send a 0 A limit or `RemoteStopTransaction` first, and it does
not wait for the stop window. The session keeps running under the charger's
own control (typically full power from grid). Force charge still commands the
charger while smart charging is off; HSEM releases it once force charge ends.

**"Unplugged" is decided by the charger, not by a single Home Assistant
reading** (issue #1018). The car-connected entity can blip to `False` for one
cycle while the car stays plugged in. While the feature and smart charging
are on and the charger itself reports a car on the connector (`Preparing`,
`Charging`, `SuspendedEVSE`, `SuspendedEV` or `Finishing`), the EV stays
managed and its zero stays enforced. A real unplug is released as soon as the
connector reports `Available`. Previously a one-cycle blip cleared the 0 A
profile, and the car immediately charged at full power from grid.

Two further safeguards keep a lost limit from going unnoticed:

- **Re-armed when missing.** If a managed EV with a car plugged in has no
  enforced 0 A profile while the plan allocates zero, HSEM installs it again
  on the next cycle, exactly once — without waiting for the stop window,
  which damps HSEM's own sessions rather than one it never started. It is
  never written onto a connector with no car, which would be the issue #920
  standing block.
- **Charging without a transaction.** Some chargers resume `Charging` with no
  `StartTransaction` at all. A connector reporting `Charging` now counts as a
  session for the free-vend path, so it is driven to zero like any other.

`StatusNotification` handling respects `connectorId` per OCPP 1.6:
`connectorId: 0` is the _charge point itself_, not the car. Charge-point
level statuses are tracked separately
(`ChargerSession.charge_point_status`) and never arm or release the connect
gate — only connector-level (`connectorId >= 1`) statuses do.

The gate is per-connection state on `ChargerSession.gate_pending_plan`, so a
disconnect (which recreates the session) always starts the next connection
ungated until it is next armed.

**Charger-stall diagnostics (issue #894):** an open transaction and a valid
`SetChargingProfile` do not guarantee current is actually flowing — the
charger can report `StatusNotification` status `"SuspendedEVSE"`,
`"Faulted"`, or `"Unavailable"` indefinitely instead of `"Charging"`. HSEM
tracks when a session's status last actually changed
(`ChargerSession.status_changed_at`, exposed per connector as
`status_changed_at` under `sensor.hsem_ocpp_charger_status_sensor`'s CPID
attribute) and, once the anti-flap state machine has reached `"charging"`,
flags the session as stalled if it has been stuck in one of those three
statuses for more than 5 minutes. The result is exposed as `stalled` on
`sensor.hsem_ocpp_charger_status_sensor` (and its second-EV variant) and logged
once as a warning when first detected — this is diagnostics-only, no
retry or corrective OCPP call is triggered. `"SuspendedEV"` is excluded on
purpose: it means the _EV_ decided to pause (e.g. battery full, car-side
scheduled charging), which is normal and never counts as a stall.

This distinction drives the asymmetric ceiling deadband: a _reduction_ can force a
charger to throttle, an _increase_ only offers headroom it may or may not take.
A charge-past-target EV is exempt (issue #1015): its ceiling already _is_ the PV
surplus, so holding a higher one would make up the difference from the grid.

**Sensor update latency (issue #908).** `sensor.hsem_ocpp_charger_status_sensor` and
the other OCPP diagnostic sensors are coordinator-driven
(`should_poll = False`) — Home Assistant only re-renders them when the
coordinator publishes a fresh snapshot. HSEM's own regular cycle runs on
`hsem_update_interval` minutes (default 5), so without an out-of-band trigger
a car plugging in, unplugging, or a charge starting/stopping would be
recorded internally the instant the OCPP message arrives but stay invisible
in the frontend/history/logbook/templates for up to that full interval.

HSEM now schedules a debounced coordinator refresh — typically within about
2 seconds — whenever a charger connects, disconnects, its
`StatusNotification` status changes, or `StartTransaction`/`StopTransaction`
confirms a start/stop. A burst of related messages around one event (e.g.
`BootNotification` + `StatusNotification` + `StartTransaction`, which
usually arrive within about a second of each other on connect) coalesces
into a single refresh instead of one per message. `MeterValues` and
`Heartbeat` deliberately do **not** trigger a refresh — they arrive far more
often and carry no state-transition information worth an out-of-band
planner cycle.

**Manually debugging a charger that won't start/stop (issue #920).** Two
diagnostics-only services bypass the anti-flap state machine entirely and
talk directly to whichever charger is currently connected:
`hsem.ocpp_debug_start_charging` (optional `charger`: `"primary"`/`"second"`,
default `"primary"`; optional `max_current_a`, default 16) sends
`RemoteStartTransaction` + `SetChargingProfile`, and
`hsem.ocpp_debug_stop_charging` (same `charger` field) sends
`RemoteStopTransaction`. Both raise an error if OCPP isn't enabled for the
selected EV or nothing is currently connected. Because these bypass the
anti-flap window, the planner's own target still applies on the next
coordinator cycle and can immediately countermand a manual start/stop — use
them to isolate whether the charger itself accepts a bare OCPP command, not
as a substitute for normal operation.

For full wire-level visibility, every incoming and outgoing OCPP `CALL` is
logged at `DEBUG` with its action and full payload (`custom_components.hsem.custom_sensors.ocpp_server`
for inbound, `custom_components.hsem.custom_sensors.ocpp_commands` for
outbound) — enable debug logging for those loggers in
`configuration.yaml` to see the exact conversation between HSEM and the
charger. `pending_calls` (outbound commands still awaiting a CALLRESULT) is
also exposed per CPID on `sensor.hsem_ocpp_charger_status_sensor`, alongside the
existing `last_call_status`, so a command that never got acknowledged is
visible without reading the log.

**go-e Charger.** The V2 API exposes `ama` (max ampere) for dynamic load balancing.
go-e have confirmed setting it frequently is safe, but the community convention is
still to apply hysteresis of roughly 0.5–1 A before moving the limit — for example
only stepping up at 7.1 A and down at 6.9 A — with load-balancing automations
typically recalculating every ~5 s. HSEM's default 3 A ceiling deadband is the
coarser equivalent for a planner that re-solves every ~2 minutes on an integer
lattice, rather than a continuous controller reacting every few seconds.

**Huawei SmartCharger (SCharger-7KS-S0 / 22KT-S0).** Adjusts charging power
dynamically against solar irradiance and other household load, and supports
three-phase to single-phase switchover to reach as low as 1.4 kW. Huawei recommend
wiring the charger's L1 to the least-loaded phase so that switching does not
overload a single phase — relevant if you set `..._charger_phase_topology`, since a
charger that drops to single-phase no longer spreads its command across three
phases.

**Phase switching (`three_phase_switchable`).** An auto-phase-switching
charger (go-e, Zaptec, Easee, Huawei SmartCharger in switchover mode, …)
starts a session at 6 A on one phase (1380 W) and switches to balanced
three-phase once the command exceeds what one phase can carry. HSEM models
both modes exactly: the planner's amp lattice contains the one-phase steps
(`a × 230 V`) and the three-phase steps (`a × 690 V`), never the
unexecutable gap between them (e.g. 3681–4139 W for a 16 A charger), and
the hard per-phase fuse rows check the one-phase mode as a full single-phase
load and the three-phase mode as a balanced third per phase.

During an active, managed session below target, HSEM avoids crossing this mode
boundary for a negligible optimisation because chargers such as go-e implement
the change as a brief simulated unplug/replug. Instead it publishes the closest
non-increasing executable command in the current mode: for example, a planned
`1.84 kW / 8 A / 1φ` reduction from `11.04 kW / 16 A / 3φ` is held at the
three-phase minimum (`4.14 kW / 6 A / 3φ`) when safe. The inverse boundary is
stabilised too, preventing repeated one-/three-phase flapping.

Safety and charging intent always win. HSEM follows the fresh phase transition
when the same-mode command would exceed the remaining target energy, cannot be
recovered by the accepted plan's executable future commands before the deadline,
exceed live fuse headroom or the charger rating, or lose a material price benefit
(including free/negative-price opportunities). An inverse one-phase hold also
requires complete live per-phase readings (power or current, `power` config
step) proving in amps that the retained ceiling is fuse-safe on every phase;
HSEM collects these automatically for an enabled `three_phase_switchable` EV
because aggregate Watts alone are not enough. A phase sensor with no unit or
an unsupported one rejects the hold (issue #1119).
Disconnection, disabled smart
charging, a stopped session, and charge-past-target PV-only charging also bypass
the hold immediately. The published Watts, whole amps, OCPP `numberPhases`, EV
slot energy, grid flow, and cost are then rewritten from that one final command,
so diagnostics and accounting remain coherent.

The published amp ceiling converts mode-aware: at or below
`230 V × rated amps` it is a one-phase command, above it a three-phase command.
Configure **Charger Min Power** as the single-phase minimum (`1380` W) and
**EV Charger Power** as the three-phase nameplate (`11.0` kW → `16 A`).

> Sources: [go-eCharger API v2 discussion #137](https://github.com/goecharger/go-eCharger-API-v2/discussions/137),
> [Huawei SCharger product page](https://solar.huawei.com/en/products/scharger-7ks-s0-22kt-s0/),
> [Huawei PV+ESS+Charger three-phase system manual](https://support.huawei.com/enterprise/en/doc/EDOC1100280349/c8c88135/three-phase-system).
> No manufacturer-published _minimum interval_ between ampere changes was found for
> either charger; the deadband default is derived from HSEM's own measured churn,
> not from a vendor limit.

### EV charging slots show zero power

HSEM converts each EV's configured minimum power into the first executable
whole amp at or above that physical start threshold (default 1380 W per EV,
configurable via `hsem_ev_planned_load_charger_min_power_w` and
`hsem_ev_second_planned_load_charger_min_power_w`). For a single-phase
charger, 1380 W becomes 6 A. For a balanced three-phase charger, configure the
minimum near the intended per-phase current — a 6 A minimum should be
configured around 3.6 kW and becomes 6 A / 4.14 kW; leaving the 1380 W default
would only mean 2 A per phase. For an auto-phase-switching charger
(`three_phase_switchable`), configure the single-phase minimum — 1380 W
becomes 6 A on one phase.

Sub-minimum fragments are first concentrated or re-portioned into another
actionable slot before the deadline. If no safe whole-amp command fits
anywhere, HSEM publishes `0` for that slot and reports the residue as unmet
instead of asking the charger to run below its minimum. Each EV is checked
independently against its own minimum — a higher minimum on one EV does not
affect the other.

### Deadline is in the past

If the deadline (fixed or from entity) is earlier than the current time, there are no
valid candidate slots and the sensor will show `waiting` with a `data_quality` warning:
`"No candidate slots before deadline"`.

The deadline is interpreted as a **time-of-day** and automatically advanced to the
next occurrence if needed:

- If it is currently 15:00 and the deadline is `07:00`, it is treated as 07:00
  **tomorrow**.
- If it is currently 06:00 and the deadline is `07:00`, it is treated as today.
