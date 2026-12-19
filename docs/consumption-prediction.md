# HSEM Consumption Prediction

This document explains how HSEM predicts house load (consumption) for the
planning horizon — the weighted-average model, outlier detection, spike
suppression, and reliability weighting.

---

## Overview

HSEM predicts house load using a **multi-window weighted average** of historical
consumption data. The prediction feeds the planner's net consumption calculation:

$$
net\\_consumption[t] = load\\_forecast[t] + ev\\_load[t] - pv\\_forecast[t]
$$

Accurate load prediction is critical: over-prediction leads to unnecessary grid
imports; under-prediction leads to insufficient battery charging for peak hours.

HSEM supports two prediction modes, toggled via `hsem_ml_consumption_enabled`:

- **Legacy** (default): Four-window weighted average using HSEM custom sensors
- **ML** (new): Ridge regression on recorder history with DOW + seasonality + temperature

Both modes start from Home Assistant's hourly long-term statistics when HSEM
has no history of its own yet. See
[Backfill from long-term statistics](#backfill-from-long-term-statistics-issue-1433).

Both modes can also take the hours of an independently controlled load, such
as a heat pump with a price-driven schedule, from the integration that
controls it. See [External load forecast](#external-load-forecast-issue-1524).

---

## ML mode (ridge regression)

When enabled, the ML predictor queries the HA recorder directly for historical
energy data from the configured energy sensor. No custom sensor entities are required.

### Model formulation

Weighted ridge regression solves:

$$
\hat{\beta} = (X^\mathsf{T} W X + \alpha I)^{-1} X^\mathsf{T} W y
$$

where:

- $X$ is the $n \times k$ design matrix ($n$ observations, $k$ features)
- $W = \mathrm{diag}(w_1, \ldots, w_n)$ weights recent observations higher
- $\alpha = 1.0$ is the L2 regularization strength
- $y$ is the vector of observed per-slot energy (kWh)

Time-decay sample weights:

$$
w_i = \exp\left(-\frac{a_i}{\tau}\right)
$$

where $a_i$ is the age of observation $i$ in days and $\tau$ is the decay
half-life (default: half the configured history window).

### Feature layout

For 15-minute slots ($S = 96$):

| Index range     | Count | Feature                              | Description                                 |
| --------------- | ----- | ------------------------------------ | ------------------------------------------- |
| $0 \ldots 6S-1$ | 672   | one-hot $(\text{DOW}, \text{slot})$  | Day-of-week × 15-min slot                   |
| $6S$, $6S+1$    | 2     | $\sin(\text{DOY}), \cos(\text{DOY})$ | Day-of-year seasonality                     |
| $6S+2$          | 1     | $T$                                  | Outdoor temperature (°C), optional          |
| $6S+3$          | 1     | $W$                                  | Wind-chill index, optional (requires $T$)   |
| $6S+4$          | 1     | $E_{t-1}$                            | Previous slot energy (sequential mode only) |

Total: 674 (none of the optional features), up to 677 when temperature,
wind chill, and sequential are all enabled. Wind chill cannot be enabled
without temperature — see "Forecast wind" below.

### Prediction (independent mode)

For a target slot $(\text{DOW} = d, \text{slot} = s)$ on day-of-year $\delta$:

$$
\hat{E}_{d,s} = \beta_{d,s} + \beta_{\sin} \cdot \sin\left(\frac{2\pi\delta}{365}\right) +
\beta_{\cos} \cdot \cos\left(\frac{2\pi\delta}{365}\right) +
\beta_T \cdot T + \beta_W \cdot W + \beta_{\text{lag}} \cdot E_{t-1}
$$

where $\beta_{d,s}$ is the fitted coefficient for that (DOW, slot) pair,
and $W = w \cdot \max(0, T_{\text{ref}} - T)$ is the wind-chill index
(wind speed $w$ in km/h, reference temperature $T_{\text{ref}}$ — see
"Forecast wind" below). The intercept term is zero (absorbed by the
one-hot encoding).

### Prediction (sequential mode)

When sequential prediction is enabled, slots within a day are predicted in
order and each output is fed as the lag input to the next slot:

$$
\begin{aligned}
\hat{E}_0 &= f(d, 0, \delta, T_0, 0) \\
\hat{E}_1 &= f(d, 1, \delta, T_1, \hat{E}_0) \\
\hat{E}_2 &= f(d, 2, \delta, T_2, \hat{E}_1) \\
&\\;\vdots
\end{aligned}
$$

where $f(\cdot)$ is the prediction function above and $E_{-1} = 0$.
This captures intra-day momentum — a cooking spike at 08:00 naturally
elevates 08:15's prediction.

### Forecast temperature (optional, issue #918)

By default, $T$ for every future slot is the single measured reading
nearest to "now" (`hsem_ml_consumption_temperature_entity`), broadcast
across the whole prediction horizon — the configured sensor supplies
history, not a future weather forecast, so persisting the newest nearby
reading is the safe default.

When an optional `hsem_ml_consumption_weather_forecast_entity` (a HA
`weather` entity) is also configured, each future slot instead uses a
per-slot forecast temperature, linearly interpolated from the entity's
hourly (or daily, as a fallback) forecast points to the planning slot's
exact start time — including 15-minute slots. A genuine forecast value of
$0\\,^\circ\text{C}$ is valid data, never treated as missing. A slot falls
back to the broadcast measured reading above when:

- no weather forecast entity is configured, or the measured-temperature
  feature itself is inactive (no `hsem_ml_consumption_temperature_entity`
  or insufficient history) — forecast $T$ has no coefficient to feed in
  that case;
- the slot's start time falls outside the forecast's covered range (before
  the earliest or after the latest forecast point — no extrapolation); or
- the two forecast points bracketing the slot are more than 3 hours apart
  (sparse/stale forecast data).

This is purely an inference-time enhancement — historical training always
uses the measured-temperature entity, unchanged. Forecast-vs-fallback
per-slot usage counts are exposed as `ml_forecast_temperature_slots_used`
and `ml_forecast_temperature_fallback_slots` attributes on
`sensor.hsem_plan_explanation_sensor`.

### Forecast wind (optional, issue #943)

Wind speed independently drives heat loss through the building envelope,
but only relative to how cold it already is — a warm windy day does not
increase heating load. Enabling `hsem_ml_consumption_wind_chill_enabled`
adds a single wind-chill index feature to the model:

$$
W = w \cdot \max(0, T_{\text{ref}} - T)
$$

where $T_{\text{ref}}$ (`hsem_ml_consumption_wind_chill_reference_temperature`,
default 18 °C) is the balance-point temperature above which wind no longer
matters. The $\max(0, \ldots)$ clamp means a warm+windy slot contributes
exactly zero, regardless of wind speed.

Wind chill requires the temperature feature to be active — the index
cannot be computed without $T$ — and is deliberately **not** configured
via a separate wind sensor. Both wind history (for training) and wind
forecast (for future slots) are derived from the _same_
`hsem_ml_consumption_weather_forecast_entity` already used for forecast
temperature:

- **History**: read from the weather entity's `wind_speed` attribute via
  the recorder (most HA weather integrations update this attribute on
  every poll, giving an ordinary attribute-history time series — no
  dedicated anemometer sensor is required).
- **Forecast**: the `wind_speed` field already present in each
  `weather.get_forecasts` point, fetched in the same service call as
  forecast temperature (no extra request), linearly interpolated to each
  future slot's exact start time using the identical interpolation and
  3-hour max-gap rules as forecast temperature above.
- **Fallback**: a slot outside forecast coverage falls back to the nearest
  historical wind reading, exactly mirroring the temperature fallback.

Wind chill silently stays inactive (no error, coefficients simply never
fit) whenever a dependency is missing: the flag is off, the temperature
feature is inactive, no weather entity is configured, or the weather
entity's wind-speed history is unavailable. Forecast-vs-fallback per-slot
usage counts are exposed as `ml_forecast_wind_slots_used` and
`ml_forecast_wind_fallback_slots` attributes on
`sensor.hsem_plan_explanation_sensor`.

#### Choosing the reference temperature

`hsem_ml_consumption_wind_chill_reference_temperature` is the single most
important tuning knob for this feature — it sets the outdoor temperature
above which wind stops contributing to the model at all (the `max(0, …)`
clamp). Get it roughly right and the feature captures real heat-loss
behaviour; get it badly wrong and it either never fires (set too low) or
fires on mild, windy-but-comfortable days (set too high).

What it represents physically: your home's **balance point** — the
outdoor temperature at which internal heat gains (occupants, appliances,
solar gain through windows) roughly offset heat loss through the
envelope, so no active heating is needed yet. Below it, the home is
losing net heat, and wind-driven infiltration makes that loss worse
proportional to wind speed. Above it, wind has no meaningful effect on
heating-related consumption (and this model does not distinguish a
cooling/AC-driven wind effect — the clamp assumes wind never _reduces_
consumption).

Three ways to set it, roughly in order of effort:

1. **Use the default (18 °C / 65 °F)** — the standard base temperature
   used for heating-degree-day calculations in most temperate climates.
   A reasonable starting point for a typical, moderately insulated home.
2. **Adjust for your home's insulation** — well-insulated modern homes
   with good airtightness typically don't need heating until it's colder
   outside, so a _lower_ reference (e.g. 15–16 °C) fits better; older or
   draughtier homes usually need heating earlier, so a _higher_ reference
   (e.g. 19–20 °C) fits better.
3. **Use your own empirical threshold** — if you already have a personal
   rule of thumb for "it's cold enough that wind makes a difference"
   (for example, a heating-boost automation that only activates below a
   certain outdoor temperature, the way the discussion in issue #943
   describes), that threshold is a good starting point — it is exactly
   the same quantity this setting represents, calibrated by your own
   experience living in the house.

There's no in-app way to auto-detect the "right" value, but there is a
concrete way to validate a choice after the fact: `sensor.hsem_prediction_accuracy_sensor`
exposes a `load_mae_kwh` attribute (`utils/prediction_tracker.py`) — a
rolling mean absolute error between predicted and actual house load. To
tune the reference temperature:

1. Note the current `load_mae_kwh` before changing the setting.
2. Leave it running through a stretch of weather that actually includes
   both cold-and-calm and cold-and-windy slots — you can't learn anything
   from a mild week, since the feature has nothing to correct for.
3. Compare `load_mae_kwh` afterward. A lower value means the setting fits
   your home's heat-loss behaviour better; a higher (or unchanged) value
   means it isn't helping — try a different reference temperature or
   check whether your weather entity's wind-speed history is actually
   populated (`ml_forecast_wind_slots_used` / `ml_forecast_wind_fallback_slots`
   on `sensor.hsem_plan_explanation_sensor`).

This is directional evidence, not a controlled experiment — `load_mae_kwh`
reflects the whole load model, not the wind-chill term in isolation, so
other sources of noise (occupancy changes, appliance use) are mixed in
too. Give it more than a few days before drawing a conclusion.

### Unit safety (issue #945)

`hsem_ml_consumption_temperature_entity` accepts any `sensor`-domain
entity, including template sensors with no `device_class` (so Home
Assistant cannot auto-convert their state). Historical reads via
`HistoryReader.read_instantaneous_history()` normalize each state's
declared `unit_of_measurement` to °C using Home Assistant's own
`TemperatureConverter`, so a °F-reporting sensor is converted rather than
silently treated as Celsius. A sensor with no declared unit is assumed to
already report in °C (logged, not rejected) — this matches the historical
behaviour for entities that were already correctly configured. Since the
wind-chill index above multiplies wind speed by a temperature difference,
this also protects wind-chill predictions from a mis-unit temperature
sensor, not just the plain temperature feature.

### Fitting

The normal equation is solved via Cholesky decomposition
(`numpy.linalg.solve`). For $k \leq 676$, this takes ~40 ms.
A retrain gate skips the solve when fewer than 4 new samples have arrived
since the last fit. The predictor instance is cached on the coordinator
across cycles.

### Adaptive safety buffer

Each slot gets a per-slot safety margin based on the weighted standard
deviation of its (DOW, slot) group:

$$
\sigma_{d,s} = \sqrt{
    \frac{\sum_i w_i (E_i - \bar{E}_w)^2}{\sum_i w_i}
}
$$

where $\bar{E}_w$ is the time-decay weighted mean. The buffer multiplies
$\sigma$ by an adaptive factor based on relative uncertainty:

| $\sigma / \mu$ | Safety factor | Meaning                               |
| -------------- | ------------- | ------------------------------------- |
| $< 0.1$        | $0.0$         | Prediction is reliable — trust it     |
| $< 0.3$        | $0.5$         | Moderate uncertainty — small buffer   |
| $\geq 0.3$     | $1.0$         | Sparse or variable data — full buffer |

The MILP receives $\mu + f \cdot \sigma$ as the consumption estimate,
naturally building headroom in uncertain slots. As history accumulates
and $\sigma$ shrinks, the buffer converges to zero automatically.

### Today's actuals

For slots that have already passed today, the predictor uses actual meter
readings from the energy sensor instead of predictions. This anchors
the battery SoC simulation to reality.

### Slots without history (issue #1494)

The history holds only slots with energy above zero. A slot whose meter did
not move is left out, because a flat reading cannot be told from a recorder
gap. Two cases follow from that.

**A weekday without samples for a slot.** The (DOW, slot) group is empty. Its
coefficient is the slot's weighted mean over the other weekdays, the same
prior the shrinkage uses for a sparse group.

**A slot without samples on any weekday.** The model has nothing to predict
from, and its prediction is the floor of 0.001 kWh per slot. This happens when
the energy entity stands still at the same hours every day, for example a
meter with a gap in its history at those hours. For
such a slot the planner keeps the blended rolling average (the value legacy
mode would have used), without a safety buffer. The same applies when weather
or season terms push a prediction down to the floor.

Before this fix both cases gave 0.0011 kWh per 15-minute slot (the floor plus
a 10 % buffer), about 4 W, and the planner saw a house without load.

The log line `ML populator: populated N slots (... of which M from the rolling
average ...)` counts the slots that kept the average. A high count every night
means the energy entity does not measure house consumption at those hours.
Point `hsem_ml_consumption_energy_entity` at a house consumption meter then.

### The energy source (issue #1497)

ML trains on one entity: the **house consumption energy sensor**
(`hsem_ml_consumption_energy_entity`, step **Energy & ML**). It must be a
cumulative energy meter for what the house uses, without battery charging and
without EV charging.

ML does not run without it. Up to 7.1.1 an empty field made ML train on the
grid import meter. Grid import is not house consumption: it stands still while
the battery or PV covers the house, those slots drop out of the history, and
the model learns a load that is too low. Issue #1494 was a night forecast of
about 4 W for a house that drew 2 kW.

With ML on and no sensor selected:

- The planner uses the rolling averages, as in legacy mode.
- `ml_status` is `no_consumption_sensor`.
- Home Assistant shows a repair issue that names the step to open. It clears
  itself when a sensor is selected or ML is turned off.
- The config flow and the options flow reject the combination, with the error
  on the sensor field.

The grid import meter keeps its other uses: daily plan-vs-actual and the
energy tracking.

The option **Use net consumption (import - export)** is gone (issue #1501).
It was made for the grid import source. With a house consumption sensor it
subtracted grid export from a value that already was house consumption, so
the model learned a load that was too low on slots with export. The sensor
is now used as it is. A stored value of the option is removed from the
config entry when HSEM loads (config entry version 4.2).

### Slot fields in ML mode (issue #1485)

Each slot of `hourly_recommendations` has five consumption fields. In ML mode
they mean:

| Field                                   | Value in ML mode                                 |
| --------------------------------------- | ------------------------------------------------ |
| `avg_house_consumption_kwh`             | The ML forecast (or the actual for a past slot). |
| `avg_house_consumption_{1,3,7,14}d_kwh` | The rolling window averages, as in legacy mode.  |

The planner plans with `avg_house_consumption_kwh` only, slot by slot: at
15-minute slots every quarter is planned with its own forecast (issue #1490).
The four window fields are for comparison: they show what the legacy blend would have been
built from, and they are the curves next to the forecast in the dashboard's
consumption chart. Before issue #1485 all five fields held the ML forecast,
so the five curves lay on top of each other.

The rolling-average sensors are read first in every cycle, also in ML mode.
ML then replaces the forecast field. While the average sensors are not ready,
the window fields stay at `0.0` and the ML forecast is used as normal.

### Advantages over legacy mode

- **15-min resolution**: matches Nord Pool spot market
- **Day-of-week awareness**: Monday ≠ Saturday
- **Seasonality**: winter mornings get higher predictions than summer
- **Temperature**: cold/hot outdoor temps → higher heating/cooling load
- **Wind chill (optional)**: cold _and_ windy slots predict higher than
  equally cold but calm ones
- **No custom sensors**: reads directly from recorder database

### Diagnostics (issue #1365)

`sensor.hsem_plan_explanation_sensor` says whether the ML forecast is in use:

| Attribute                    | Meaning                                                                                                                             |
| ---------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `ml_status`                  | `disabled`, `pending` (no cycle yet), `no_consumption_sensor`, `insufficient_history`, `recorder_empty`, `ready` or `failed`        |
| `ml_days_of_history`         | The configured minimum (`hsem_ml_consumption_history_days`)                                                                         |
| `ml_available_history_days`  | The span the populator measured in the recorder, also while it is still short of the minimum; `null` if unmeasured                  |
| `ml_history_ready_at`        | When the span is expected to reach the minimum (`insufficient_history` only)                                                        |
| `ml_statistics_history_days` | Days of the history that came from hourly long-term statistics instead of raw states; `0.0` when none, `null` before the first read |

While `ml_status` is `insufficient_history` the legacy weighted averages are
used by design, and the recorder is not re-read before `ml_history_ready_at`
(the negative cache from issue #1355). The per-cycle debug log carries the
same summary, e.g.
`[ml] ML consumption skipped: insufficient_history, 38.6/40 days, next check 2026-11-04T21:45:00+01:00, sensor.energy_house — using legacy avg sensors until then.`

A populate that raises is logged at error level as
`[ml] populate_ml_house_consumption raised ... — falling back to legacy avg sensors for this cycle.`
and the cycle uses the legacy averages. While Home Assistant is stopping the
same line is written at debug level: the executor is already shut down and the
cycle's result is thrown away (issue #1475).

---

## Legacy mode (weighted average)

Four overlapping historical windows are maintained per clock-hour (0–23):

| Window     | Span           | Default weight | Purpose                                         |
| ---------- | -------------- | -------------- | ----------------------------------------------- |
| **1-day**  | Last 24 hours  | 25 %           | Captures yesterday's pattern (weather, routine) |
| **3-day**  | Last 72 hours  | 30 %           | Short-term trend (weekday pattern)              |
| **7-day**  | Last 168 hours | 30 %           | Weekly rhythm (same weekday last week)          |
| **14-day** | Last 336 hours | 15 %           | Long-term baseline (weather-independent)        |

Default weights sum to 100 %. Configurable via the options flow.

### Hourly averages

Each `HourlyConsumptionAverage` carries per-window averages for one clock-hour:

```python
@dataclass
class HourlyConsumptionAverage:
    hour: int           # 0-23
    avg_1d: float       # kWh average over the last 24 h for this hour
    avg_3d: float       # kWh average over the last 72 h
    avg_7d: float       # kWh average over the last 168 h
    avg_14d: float      # kWh average over the last 336 h
    day_offset: int     # 0 = today, 1 = tomorrow, ...
```

In ML mode the planner also gets `PlannerInput.load_forecast_slots`, one
`LoadForecastSlot` per slot with the ML forecast of that slot in kWh. A slot
with an entry is planned with it and the windows are not blended (issues
#1485, #1490). The rest of this section describes the blend, which applies to
a slot without an entry.

### Forecast computation

The raw forecast for hour `h` is:

$$
\mathrm{forecast}[h] = \frac{w_1 \cdot avg_1 + w_3 \cdot avg_3 + w_7 \cdot avg_7 + w_{14} \cdot avg_{14}}{w_1 + w_3 + w_7 + w_{14}}
$$

Before this weighted average, the weights undergo three transformations:

1. **IQR outlier detection** — flag anomalous windows
2. **Spike detection and redistribution** — suppress sudden jumps
3. **Reliability weighting** — down-weight windows that disagree

And the raw window values first pass through one clamp:

0. **Peer-median clamp** (issue #592) — no window may exceed
   `max(3 × median of the other three windows, 0.15 kWh/h)`. This catches
   the pattern the IQR mask structurally misses: with only four points,
   three windows agreeing low and one stale window 10–100× higher puts the
   median _between_ the clusters, flagging both ends and zeroing the clean
   recent windows too. Only the upward side is clamped — a genuine
   consumption drop flows through immediately.

---

## IQR outlier detection (issue #301)

Replaces the old ratio-based spike detection with the standard Tukey fence.

### Method

For each clock-hour, the four window values form a set of four data points.
The interquartile range (IQR) is computed, and values outside

$$
[Q_1 - k \cdot \mathrm{IQR}, Q_3 + k \cdot \mathrm{IQR}]
$$

are flagged as outliers, where $k = 1.5$ (standard Tukey fence).

### Weight redistribution

When a window is flagged as an outlier, its weight is redistributed to the
remaining non-outlier windows **proportionally**. If ALL windows are outliers
(degenerate case), no redistribution occurs — all weights are kept unchanged.

---

## Spike detection caps

Even after IQR filtering, the planner applies additional capping to prevent
short-term spikes from dominating the forecast.

### Caps between 7-day and 14-day

| Cap          | Value | Meaning                                             |
| ------------ | ----- | --------------------------------------------------- |
| `CAP7_DOWN`  | 0.85  | 7-day avg cannot be < 85 % of 14-day avg            |
| `CAP7_UP`    | 1.15  | 7-day avg cannot be > 115 % of 14-day avg           |
| `CAP14_DOWN` | 0.90  | 14-day avg cannot be < 90 % of 7-day effective avg  |
| `CAP14_UP`   | 1.10  | 14-day avg cannot be > 110 % of 7-day effective avg |

### Spike detection (ratio-based)

When a short window is significantly higher than a longer window, it is
flagged as a spike:

| Comparison | Ratio range | Max weight reduction | Redistribution                   |
| ---------- | ----------- | -------------------- | -------------------------------- |
| 1d vs 7d   | 1.30 – 2.00 | 50 % of 1d weight    | 20 % → 3d, 55 % → 7d, 25 % → 14d |
| 3d vs 7d   | 1.20 – 1.80 | 30 % of 3d weight    | 60 % → 7d, 40 % → 14d            |
| 7d vs 14d  | 1.20 – 1.60 | 20 % of 7d weight    | 100 % → 14d                      |
| 14d vs 7d  | 1.15 – 1.50 | 15 % of 14d weight   | 100 % → 7d                       |

**Severity scaling:** The fraction of weight actually removed interpolates
between 0 at the `_MIN` ratio and the maximum at the `_MAX` ratio:

$$
reduced\\_fraction = \frac{\mathrm{ratio} - ratio\\_min}{ratio\\_max - ratio\\_min} \cdot max\\_reduction
$$

### Baseline capping

Short windows (1-day, 3-day) are also capped against a blended baseline:

$$
\mathrm{baseline} = 0.70 \cdot avg_7 + 0.30 \cdot avg_{14}
$$

$$
capped\\_value = \mathrm{clamp}(value, 0.80 \cdot \mathrm{baseline}, 1.20 \cdot \mathrm{baseline})
$$

The 3-day uses slightly looser bounds (0.85 – 1.15) to avoid removing legitimate
multi-day trends.

---

## Reliability weighting

After spike suppression, each window's weight is further scaled by its
agreement with the other windows:

$$
w_i' = w_i \cdot \frac{1}{\epsilon + |avg_i - \mathrm{median}|}
$$

Where $\epsilon = 0.05$ kWh (prevents division by zero and over-sensitivity).

The scale strength is configurable via `RELIABILITY_SCALE_STRENGTH` (default 1.0).
Setting it to 0 disables reliability weighting entirely.

Weights are normalised after scaling so they still sum to the original total.

---

## Backfill from long-term statistics (issue #1433)

Home Assistant purges raw states after the recorder's `purge_keep_days`
(10 by default). It keeps hourly long-term statistics for every sensor with a
`state_class`, and most sites have months of them from before HSEM was
installed. Both prediction modes use them for the days HSEM has no data of
its own. All reads run in the recorder executor.

### Legacy mode: seeding the hour-block averages

Each `sensor.hsem_house_consumption_energy_avg_*` window (1, 3, 7 or 14 days)
fills its free places from statistics on every update:

- The source is the configured house power sensor
  (`hsem_house_consumption_power`), or the derived house load when none is
  configured. It is taken from the configuration, not from the current
  states, so a sensor that has no state yet during start-up is still the
  source. The hourly `mean` in W is the energy of that hour in Wh.
- Nothing is read while the house power sensor, or an EV charger sensor that
  is subtracted, has no state with a unit (issue #1451). Home Assistant
  returns statistics in the unit of the current state. Without a state it
  returns the unit they are stored in. After a unit change, for example from
  kW to W, a read at start-up would give days that are wrong by a factor of 1000. The read is tried again on the next update. An unavailable sensor
  still has its unit, so it does not stop the backfill.
- Values are read in the sensor's own unit, without conversion, exactly as
  the live path reads the states. Measured and backfilled days in one window
  are always on the same scale.
- When `hsem_house_power_includes_ev_charger_power` is on, the hourly mean of
  both EV charger power sensors is subtracted, as in the live path. A charger
  hour without statistics counts as 0 W, as an unavailable charger does live,
  but only from the charger's first statistics on. An hour before that is
  left out: the car may have charged before the charger sensor existed, and
  that energy cannot be told from house load. The first statistics are looked
  for up to 90 days before the 15-day read window, so a charger that reports
  nothing while idle is still known. A charger sensor without any statistics
  (for example one without a `state_class`) cannot be subtracted, so nothing
  is backfilled and an info line is logged once.
- An hour is left out when the house sensor has no statistics for it or when
  the result is negative. That hour block stays unavailable: up to four such
  hours are estimated from their neighbours, more are reported in
  `missing_hours` and the load forecast is not ready (issue #1110).
- Only days without a measurement are added, newest first, and only until the
  window holds its number of days. A day HSEM measured is never replaced and
  never pushed out by a backfilled day.
- Only days before HSEM started measuring the block are added. That date is
  fixed the first time the sensor runs: the oldest of the first measured day,
  the day of that run and the day the HSEM config entry was created. It is
  kept across restarts and shown in the `backfill_before` attribute. An
  install that has run for longer than the read window is therefore never
  backfilled, also when a window is empty because every day was rejected or
  the restored state was lost. A later day without a measurement was
  rejected by the unobserved-block guard (issues #1101 and #1110) or lost to
  downtime. Its statistics cover only part of the hour, so it stays missing.
  The current day is never backfilled.
- The backfilled dates are listed in the sensor's `backfilled_days` attribute.

A fresh install with statistics for the house power sensor has a load
forecast after the first update. Without statistics (a new sensor, or one
without a `state_class`) nothing changes: the windows fill one day at a time.

The 96 average sensors share one statistics read per config entry, repeated
at most once an hour and only while a window has a free place. A failed read
is logged once as a warning with its traceback and shared the same way: the
sensors keep updating and the recorder is asked again an hour later.

On upgrade the forecast shifts on an install whose config entry is younger
than the windows: every hour block whose window holds fewer measured days
than its length gets its free places filled with days from before HSEM was
installed, so the 3, 7 and 14-day averages of that block change on the first
update after the upgrade. A window that is already full does not change, and
neither does an install older than the 15-day read window.

Limits:

- The Home Assistant time zone must be a whole number of hours from UTC.
  Statistics hours are UTC hours and would not line up with the hour blocks
  otherwise, so nothing is backfilled.
- Home Assistant fills statistics for an hour it was down with the last value
  it knew. A backfilled hour from before HSEM was installed can be such a
  value, not a measurement. HSEM cannot tell from the statistics.
- A charger whose only statistics are more than 90 days older than the read
  window counts as unknown before its first hour inside the window. Those
  hours are left out.
- On the day the clocks go back, both passes of the repeated hour are summed
  into one block. The utility meter resets once a day and does the same.

### ML mode: days with purged raw states

When the raw states of the energy sensor span fewer days than
`hsem_ml_consumption_history_days`, the time before the oldest raw sample is
filled from the hourly `sum` statistics of the same sensor, back to the
90-day window.

- The energy of an hour is the difference between two consecutive hourly
  sums. An hour after a gap in the statistics is skipped, so a gap never
  becomes one large hour.
- Each hour is spread evenly over its 15-minute slots. Statistics hold no
  shape inside the hour, so the model learns the hourly level for those days
  and the 15-minute shape from the days with raw states.
- EV charging is not subtracted. The ML mode predicts from one energy
  accumulator and does not subtract EV energy from raw states either.
- With enough statistics `ml_status` is `ready` on the first cycle, also when
  the recorder holds no raw states for the sensor.
- With some statistics but not enough, `ml_history_ready_at` moves forward by
  the days they cover.
- Without statistics the read behaves as before.
- A failed statistics read is logged as a warning with its traceback. The raw
  read stands, and the statistics are tried again an hour later.
- A history built from statistics alone is read in full once a day. In
  between, a refresh reads only the hours after the newest one it holds
  (issue #1451). Raw states that appear later are picked up by the daily
  read.

`ml_statistics_history_days` on `sensor.hsem_plan_explanation_sensor` shows
how many days of the history came from statistics. The share shrinks as raw
states accumulate, and is 0 once `purge_keep_days` covers the configured
days.

---

## External load forecast (issue #1524)

Some loads follow a schedule of their own. A heat pump controlled by a
price-optimising integration may run reduced from 10:00 to 14:00 one day and
increased from 09:00 to 11:00 the next. HSEM's forecast is built from the
last days, so it can get the daily energy right and still put it in the wrong
hours. Four hours of a 1.5 kW compressor are 6 kWh, which is a large part of
a 10 kWh battery.

The integration that controls the load knows the schedule. It can tell HSEM
through a sensor, and HSEM then plans those hours with the published forecast
in place of the load's usual consumption.

### Setup

Both fields are in the **Energy & ML** step and both are optional.

| Field                  | Key                                  | What it is                                                                  |
| ---------------------- | ------------------------------------ | --------------------------------------------------------------------------- |
| External load forecast | `hsem_external_load_forecast_entity` | A sensor with a `forecast` attribute (format below). Its state is not used. |
| External load power    | `hsem_external_load_power_entity`    | The measured power of the same load (W or kW), with long-term statistics.   |

The forecast sensor alone is enough when the load is new or is not part of
your house consumption sensor. When the load has been running behind the
house meter, also set the power sensor. Otherwise the load is counted twice:
once in the house history and once in the forecast.

One load, or one sum of loads, is supported. For several devices, publish
one forecast that adds them up and one power sensor that adds up their power.

### The `forecast` attribute

```yaml
forecast:
  - start: "2026-12-19T09:00:00+02:00"
    end: "2026-12-19T10:00:00+02:00"
    energy_kwh: 1.5
  - start: "2026-12-19T10:00:00+02:00"
    end: "2026-12-19T14:00:00+02:00"
    energy_kwh: 0
```

- `start` and `end` are ISO 8601 times. A time without a UTC offset is taken
  as Home Assistant local time.
- `energy_kwh` is the electrical energy the load is expected to use in the
  interval. `0` is a valid forecast: the load is expected to be off.
- An interval can have any length up to 24 hours. The energy is spread evenly
  inside it, so an hourly interval gives each quarter-hour slot a quarter of
  its energy. Intervals shorter than a slot are added up.
- Intervals must not overlap. Of two that do, the one that starts first is
  used.
- An entry is left out when a key is missing, a time cannot be read, the end
  is not after the start, the interval is longer than 24 hours, the energy is
  negative or not a number, or the energy means more than 50 kW on average.

A template sensor is enough to try it:

```yaml
template:
  - sensor:
      - name: Heat pump forecast
        state: "{{ now().isoformat() }}"
        attributes:
          forecast: >
            {{ [
              {"start": today_at("09:00").isoformat(),
               "end": today_at("11:00").isoformat(),
               "energy_kwh": 3.0},
              {"start": today_at("11:00").isoformat(),
               "end": today_at("15:00").isoformat(),
               "energy_kwh": 0}
            ] }}
```

### What HSEM does with it

For every planning slot the forecast covers from start to end:

$$
load[t] = house\\_without\\_load[t] + external[t]
$$

- **Without a power sensor**, or for an hour the power sensor has no
  statistics for, `house_without_load` is the normal house forecast and the
  external forecast is added on top.
- **With a power sensor and the rolling averages**, each of the four house
  windows (1, 3, 7 and 14 days) of the slot's hour loses the load's average
  over the same window. The four results are blended with the configured
  weights and the outlier handling described below. This is the forecast the
  average sensors would give for a house without the load.
- **With a power sensor and ML**, the slot's ML forecast loses the load's
  14-day average of the slot's hour. The ML energy sensor keeps measuring the
  whole house, the load included.

No value goes below zero.

A slot the forecast does not cover, or covers only in part, keeps the normal
whole-house forecast, which still contains the load's usual consumption. The
same holds for every slot when the sensor is unavailable or the attribute is
missing or invalid. The external forecast can only add information: it can
never make the load forecast "not ready" or hold the plan.

The slot that is running is planned with the live house power, as always, so
the external forecast acts on the slots after it.

Intervals are absolute times, so a forecast that is no longer updated runs
out by itself: once its last interval has passed, every slot is back on the
normal forecast. Until then HSEM uses what the sensor last published.

### The load's history

The load's averages come from the hourly long-term statistics of the power
sensor, read once an hour for the last 15 days. The windows hold the newest
days that have a value, like the house average sensors do. A sensor that is
one day old already gives a first average, and nothing has to be relearned
when you add or remove the feature: the house history itself is not changed.

The power sensor needs a `state_class` (so Home Assistant keeps statistics)
and a power unit. Without a power unit its history is not used, and a warning
names the sensor once.

### Checking the result

The `data_quality` attribute of `sensor.hsem_workingmode_sensor` reports
every cycle:

| Key                             | Meaning                                                                                                          |
| ------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `external_load_forecast_status` | `ok`, `sensor_unavailable`, `invalid_forecast`, `no_forecast`, `error`, or `null` when no forecast sensor is set |
| `external_load_forecast_slots`  | Number of planning slots that use the external forecast                                                          |
| `external_load_forecast_kwh`    | External forecast energy in those slots                                                                          |
| `external_load_replaced_kwh`    | Energy of the load's own history taken out of the house forecast                                                 |

`no_forecast` means the attribute is missing or empty, or no interval covers
a whole slot of the plan. `invalid_forecast` means the attribute holds
entries and none of them is valid. `error` means reading or applying the
forecast failed unexpectedly; the log names the error and the plan goes on
with the normal forecast.

A change of status is written to the log, as info when the forecast is used
and as a warning when it is not. The planned house load per slot
(`avg_house_consumption_kwh`) already includes the external forecast, so the
dashboard's consumption chart and the forecast accuracy sensors show the
effect.

---

## Assumptions and limitations

### ML mode limitations

1. **Linear relationship**: The model assumes linear relationships between
   features and consumption. Non-linear effects (e.g. U-shaped heating/cooling
   curve vs temperature) are approximated but not fully captured.

2. **Minimum history**: Requires at least 14 days of history for the energy
   sensor: raw recorder states, extended with hourly long-term statistics
   for the days whose raw states are purged (see
   [Backfill from long-term statistics](#backfill-from-long-term-statistics-issue-1433)).
   Falls back to legacy mode below this threshold. While
   history is insufficient, the read reports the date on which the recorded
   span reaches the configured days (earliest sample plus the required days),
   and the recorder is not queried again before that date, never sooner than
   15 minutes after the last read. The log line that reports the shortfall
   names that date. When the recorder holds no states at all, the next check
   is 15 minutes later. ML mode therefore takes over on the next coordinator
   cycle after enough history has accumulated. Sufficient history is kept for
   60 minutes; a refresh then reads only the states since the last completed
   slot and appends the new slots, and the whole window is read again once a
   day, after a restart and when the sensor's unit changes. The temperature
   and wind-speed histories follow the same insufficient-history rules:
   without enough history the model fits without that feature until the
   recorder is expected to hold enough.

   History reads skip the state-attributes join: the sensor's unit is taken
   from its live state (or from its newest recorded state while it is
   unavailable) and applied to every state in the window. After a unit
   change, reads join the attributes again for 90 days so the older states
   keep their own unit.

3. **Single energy source**: The model predicts from one energy accumulator.
   It cannot combine signals from multiple meters (e.g. import + solar).

4. **No external events**: Holidays, parties, or unusual appliance usage are
   not explicitly modeled — they appear as unexplained variance.

### Legacy mode limitations

1. **Stationarity**: The model assumes consumption patterns are relatively stable
   over the 14-day window. Major lifestyle changes (new EV, heat pump, home
   renovation) require 14 days to be fully reflected. Days backfilled from
   statistics describe the house before HSEM was installed.

2. **Weather dependence**: The model has no weather inputs. Weather-driven
   consumption (AC, heating) appears as unexplained variance unless correlated
   with the same-day-previous-week pattern (7-day window).

3. **No day-of-week distinction**: All windows are rolling and do not distinguish
   weekdays from weekends. A Monday forecast uses the same weights as a Saturday
   forecast, relying on the 7-day window to capture the weekly rhythm.

4. **Zero-consumption hours**: Hours with consistently zero consumption (e.g.
   night-time) produce zero forecasts, which is correct for most installations.

5. **Outlier detection limitations**: With only four data points (1d, 3d, 7d, 14d)
   per hour, the IQR method has limited statistical power. The spike caps act as
   a second line of defence.

---

## Future improvements

The ML mode (ridge regression) addresses several legacy limitations and is the
forward path. Remaining improvements include:

- **Prediction-vs-actual diagnostics**: Rolling MAE to measure model accuracy
- **Multi-modal decomposition**: Separate models for weather-driven, EV-driven,
  and baseline load
- **Configurable alpha and decay**: Expose regularization and time-decay as
  user-tunable parameters
