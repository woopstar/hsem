# HSEM Dashboard Setup

Step-by-step guide for setting up the HSEM Plotly dashboard in Home Assistant.

---

## Prerequisites

- **[Plotly Graph Card](https://github.com/dbuezas/lovelace-plotly-graph-card) v4.0.0 or newer** installed via the Marketplace or HACS (all charts)
- **[Multiple Entity Row](https://github.com/benct/lovelace-multiple-entity-row) v4.11.1 or newer** installed via the Marketplace or HACS (used by the EV charging economics cards)
- **HSEM integration** configured and running (the `sensor.hsem_workingmode_sensor` entity must be available)
- The `hourly_recommendations` attribute must be populated (wait for the first planner cycle to complete)

When Lovelace resources are managed in YAML instead of automatically by the Marketplace or HACS, also add:

```yaml
lovelace:
  resources:
    - url: /local/community/lovelace-plotly-graph-card/plotly-graph-card.js
      type: module
    - url: /local/community/lovelace-multiple-entity-row/multiple-entity-row.js
      type: module
```

**Upgrading from an older HSEM dashboard?** Its charts used a chart card that is no longer maintained (archived in December 2026). Install Plotly Graph Card, then run `hsem.create_dashboard` (or copy the YAML below) to get the new charts. The old chart card can be removed once no other dashboard uses it.

The Marketplace (Home Assistant 2026.11 and newer) serves installed resources from `/local/community/`. The old `/hacsfiles/` path still loads, but the Marketplace raises a repair asking you to change it.

---

## Setup instructions

### Option A — Use the `hsem.create_dashboard` service (recommended)

1. In Home Assistant, go to **Developer Tools** → **Services**.
2. Run `hsem.create_dashboard`.
3. The service creates `<config>/hsem_dashboard.yaml` and registers a new
   sidebar dashboard called **HSEM**.
4. Open the new dashboard and replace `sensor.batteries_state_of_capacity` and
   `sensor.power_import` with your own battery SoC and grid import power entities.
5. Save and refresh your dashboard.

You can also call the service from a script or automation:

```yaml
service: hsem.create_dashboard
response_variable: dashboard_result
```

Or write the YAML to a custom path:

```yaml
service: hsem.create_dashboard
data:
  dashboard_path: /config/ui_lovelace_minimalist/hsem.yaml
response_variable: dashboard_result
```

### Option B — Manual import

1. In Home Assistant, go to **Settings** → **Dashboards**.
2. Click the three-dot menu in the top-right corner and select **Raw configuration editor**.
3. Paste the YAML below into your dashboard.
4. Replace `sensor.batteries_state_of_capacity` and `sensor.power_import` with your own battery SoC and grid import power entities.
5. Save and refresh your dashboard.

> **Tip:** Start in **Read-Only** mode (`switch.hsem_read_only` on) to safely review planner recommendations before enabling hardware writes.

---

## Full dashboard YAML

```yaml
views:
  - title: HSEM
    type: sections
    max_columns: 2
    cards: []
    badges: []
    sections:
      - type: grid
        cards:
          - type: heading
            heading: HSEM Status & Control
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: tile
            entity: sensor.hsem_workingmode_sensor
            name: Working Mode
            icon: mdi:robot
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_degraded_mode_sensor
            name: System Health
            icon: mdi:heart-pulse
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: switch.hsem_read_only
            name: Read-Only
            icon: mdi:lock
            color: state
            features:
              - type: toggle
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_plan_explanation_sensor
            name: Plan Strategy
            icon: mdi:strategy
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: select.hsem_force_working_mode
            name: Force Mode
            icon: mdi:hand-back-right
            color: state
            features:
              - type: select-options
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_next_update_sensor
            name: Next Update
            icon: mdi:update
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_applier_status_sensor
            name: Inverter Apply
            icon: mdi:transmission-tower
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_hardware_writes_sensor
            name: Hardware Writes
            icon: mdi:pencil-off
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_pv_curtailment_sensor
            name: PV Curtailment
            icon: mdi:solar-power
            color: state
            grid_options:
              columns: 2
      - type: grid
        cards:
          - type: heading
            heading: Financial Insights
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: tile
            entity: sensor.hsem_export_income
            name: Export Income
            icon: mdi:cash-plus
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_import_cost
            name: Import Cost
            icon: mdi:cash-minus
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_net_grid_balance
            name: Net Grid Balance
            icon: mdi:scale-balance
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_savings_tracker_sensor
            name: Savings Tracker
            icon: mdi:piggy-bank
            color: state
            grid_options:
              columns: 2
      - type: grid
        cards:
          - type: heading
            heading: Performance
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: tile
            entity: sensor.hsem_performance_savings_capture
            name: Savings Capture (24 h)
            icon: mdi:bullseye-arrow
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_performance_actual_benefit
            name: Actual Benefit (24 h)
            icon: mdi:cash-check
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_performance_missed_opportunity
            name: Missed Opportunity (24 h)
            icon: mdi:cash-remove
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_performance_battery_utilisation
            name: Battery Utilisation (24 h)
            icon: mdi:battery-charging-high
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_performance_solar_utilisation
            name: Solar Utilisation (24 h)
            icon: mdi:solar-power-variant
            color: state
            grid_options:
              columns: 2
          - type: conditional
            conditions:
              - entity: sensor.hsem_performance_ev_charging_efficiency
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: sensor.hsem_performance_ev_charging_efficiency
              name: EV Charging Efficiency (24 h)
              icon: mdi:ev-station
              color: state
      - type: grid
        cards:
          - type: heading
            heading: Forecast Quality
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: tile
            entity: sensor.hsem_forecast_accuracy_sensor
            name: Forecast Accuracy
            icon: mdi:chart-line
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_prediction_accuracy_sensor
            name: Prediction Accuracy
            icon: mdi:target
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_solar_confidence_sensor
            name: Solar Confidence
            icon: mdi:solar-power
            color: state
            grid_options:
              columns: 2
      - type: grid
        cards:
          - type: heading
            heading: EV Charging
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: conditional
            conditions:
              - entity: sensor.hsem_ev_optimal_charging_plan
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: sensor.hsem_ev_optimal_charging_plan
              name: EV Plan
              icon: mdi:ev-station
              color: state
          - type: conditional
            conditions:
              - entity: sensor.hsem_ev_charging_sensor
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: sensor.hsem_ev_charging_sensor
              name: EV Charging Active
              icon: mdi:lightning-bolt
              color: state
          - type: conditional
            conditions:
              - entity: switch.hsem_ev_smart_charging
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: switch.hsem_ev_smart_charging
              name: EV Smart Charging
              icon: mdi:brain
              color: state
              features:
                - type: toggle
          - type: conditional
            conditions:
              - entity: switch.hsem_ev_force_charge_now
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: switch.hsem_ev_force_charge_now
              name: EV Force Charge
              icon: mdi:lightning-bolt-outline
              color: state
              features:
                - type: toggle
          - type: conditional
            conditions:
              - entity: sensor.hsem_ev_soc
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: sensor.hsem_ev_soc
              name: EV SoC
              icon: mdi:car-battery
              color: state
          - type: conditional
            conditions:
              - entity: number.hsem_ev_target_soc
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: number.hsem_ev_target_soc
              name: EV Target SoC
              icon: mdi:battery-charging
              color: state
          - type: conditional
            conditions:
              - entity: time.hsem_ev_deadline_time
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: time.hsem_ev_deadline_time
              name: EV Deadline
              icon: mdi:clock-end
              color: state
          - type: conditional
            conditions:
              - entity: sensor.hsem_ev_soc_economics
                state: ready
            grid_options:
              columns: full
            card:
              type: entities
              title: EV Charging Economics
              show_header_toggle: false
              entities:
                - type: custom:multiple-entity-row
                  entity: sensor.hsem_ev_soc_economics
                  name: Cost by deadline
                  icon: mdi:clock-outline
                  show_state: false
                  column: true
                  wrap: true
                  entities:
                    - name: Target · cost (Δ) · feasible
                      template: >-
                        {% set points = state_attr(entity, 'points') or [] -%}
                        {% if points | length == 0 -%}
                          No target above current SoC
                        {% else -%}
                          {% for deadline in points | map(attribute='deadline') | unique -%}
                            {% set rows = points | selectattr('deadline', 'eq', deadline) | list -%}
                            {% set label = ('★ Deadline ' if rows[0].is_target_deadline | default(false) else 'Next ') ~ rows[0].deadline_label -%}
                            {{- ('  |  ' if not loop.first else '') ~ label ~ ': ' -}}
                            {% for p in rows -%}
                              {% set delta = ' (' ~ ('+' if p.delta_from_previous >= 0 else '') ~ (p.delta_from_previous | round(2)) ~ ')' if p.delta_from_previous is not none else '' -%}
                              {% set status = '✓' if p.feasible else '⚠' -%}
                              {{- ('  ·  ' if not loop.first else '') ~ p.target_soc_pct ~ '%: ' ~ p.total_cost ~ delta ~ ' ' ~ status -}}
                            {%- endfor %}
                          {%- endfor %}
                        {%- endif %}
          - type: conditional
            conditions:
              - entity: sensor.hsem_ev_second_optimal_charging_plan
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: sensor.hsem_ev_second_optimal_charging_plan
              name: EV 2 Plan
              icon: mdi:ev-station
              color: state
          - type: conditional
            conditions:
              - entity: switch.hsem_ev_second_smart_charging
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: switch.hsem_ev_second_smart_charging
              name: EV 2 Smart Charging
              icon: mdi:brain
              color: state
              features:
                - type: toggle
          - type: conditional
            conditions:
              - entity: switch.hsem_ev_second_force_charge_now
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: switch.hsem_ev_second_force_charge_now
              name: EV 2 Force Charge
              icon: mdi:lightning-bolt-outline
              color: state
              features:
                - type: toggle
          - type: conditional
            conditions:
              - entity: sensor.hsem_ev_second_soc
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: sensor.hsem_ev_second_soc
              name: EV 2 SoC
              icon: mdi:car-battery
              color: state
          - type: conditional
            conditions:
              - entity: number.hsem_ev_second_target_soc
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: number.hsem_ev_second_target_soc
              name: EV 2 Target SoC
              icon: mdi:battery-charging
              color: state
          - type: conditional
            conditions:
              - entity: time.hsem_ev_second_deadline_time
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: time.hsem_ev_second_deadline_time
              name: EV 2 Deadline
              icon: mdi:clock-end
              color: state
          - type: conditional
            conditions:
              - entity: sensor.hsem_ev_second_soc_economics
                state: ready
            grid_options:
              columns: full
            card:
              type: entities
              title: EV 2 Charging Economics
              show_header_toggle: false
              entities:
                - type: custom:multiple-entity-row
                  entity: sensor.hsem_ev_second_soc_economics
                  name: Cost by deadline
                  icon: mdi:clock-outline
                  show_state: false
                  column: true
                  wrap: true
                  entities:
                    - name: Target · cost (Δ) · feasible
                      template: >-
                        {% set points = state_attr(entity, 'points') or [] -%}
                        {% if points | length == 0 -%}
                          No target above current SoC
                        {% else -%}
                          {% for deadline in points | map(attribute='deadline') | unique -%}
                            {% set rows = points | selectattr('deadline', 'eq', deadline) | list -%}
                            {% set label = ('★ Deadline ' if rows[0].is_target_deadline | default(false) else 'Next ') ~ rows[0].deadline_label -%}
                            {{- ('  |  ' if not loop.first else '') ~ label ~ ': ' -}}
                            {% for p in rows -%}
                              {% set delta = ' (' ~ ('+' if p.delta_from_previous >= 0 else '') ~ (p.delta_from_previous | round(2)) ~ ')' if p.delta_from_previous is not none else '' -%}
                              {% set status = '✓' if p.feasible else '⚠' -%}
                              {{- ('  ·  ' if not loop.first else '') ~ p.target_soc_pct ~ '%: ' ~ p.total_cost ~ delta ~ ' ' ~ status -}}
                            {%- endfor %}
                          {%- endfor %}
                        {%- endif %}
      - type: grid
        cards:
          - type: heading
            heading: HSEM Working Mode Recommendation
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: custom:plotly-graph
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            grid_options:
              columns: full
            layout_options:
              grid_columns: 3
              grid_rows: 1
            entities:
              - entity: ""
                name: Batteries Charge From Grid
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        const hit = rows.filter((r) => r.recommendation === "batteries_charge_grid");
                        return { xs: hit.map((r) => new Date(r.start)), ys: hit.map(() => 1) };
                      }
                width: |-
                  $fn ({ hass }) => {
                    const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                      .sort((a, b) => new Date(a.start) - new Date(b.start));
                    return rows
                      .filter((r) => r.recommendation === "batteries_charge_grid")
                      .map((r) => new Date(r.end) - new Date(r.start));
                  }
                offset: 0
                marker:
                  color: "#ef4444"
                hovertemplate: Batteries Charge From Grid<br>%{x|%H:%M}<extra></extra>
              - entity: ""
                name: Batteries Charge From Solar
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        const hit = rows.filter((r) => r.recommendation === "batteries_charge_solar");
                        return { xs: hit.map((r) => new Date(r.start)), ys: hit.map(() => 1) };
                      }
                width: |-
                  $fn ({ hass }) => {
                    const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                      .sort((a, b) => new Date(a.start) - new Date(b.start));
                    return rows
                      .filter((r) => r.recommendation === "batteries_charge_solar")
                      .map((r) => new Date(r.end) - new Date(r.start));
                  }
                offset: 0
                marker:
                  color: "#22c55e"
                hovertemplate: Batteries Charge From Solar<br>%{x|%H:%M}<extra></extra>
              - entity: ""
                name: Batteries Discharge Mode
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        const hit = rows.filter((r) => r.recommendation === "batteries_discharge_mode");
                        return { xs: hit.map((r) => new Date(r.start)), ys: hit.map(() => 1) };
                      }
                width: |-
                  $fn ({ hass }) => {
                    const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                      .sort((a, b) => new Date(a.start) - new Date(b.start));
                    return rows
                      .filter((r) => r.recommendation === "batteries_discharge_mode")
                      .map((r) => new Date(r.end) - new Date(r.start));
                  }
                offset: 0
                marker:
                  color: "#f97316"
                hovertemplate: Batteries Discharge Mode<br>%{x|%H:%M}<extra></extra>
              - entity: ""
                name: Batteries Discharge Window Mode
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        const hit = rows.filter((r) => r.recommendation === "batteries_discharge_window_mode");
                        return { xs: hit.map((r) => new Date(r.start)), ys: hit.map(() => 1) };
                      }
                width: |-
                  $fn ({ hass }) => {
                    const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                      .sort((a, b) => new Date(a.start) - new Date(b.start));
                    return rows
                      .filter((r) => r.recommendation === "batteries_discharge_window_mode")
                      .map((r) => new Date(r.end) - new Date(r.start));
                  }
                offset: 0
                marker:
                  color: "#fdba74"
                hovertemplate: Batteries Discharge Window Mode<br>%{x|%H:%M}<extra></extra>
              - entity: ""
                name: Batteries Wait Mode
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        const hit = rows.filter((r) => r.recommendation === "batteries_wait_mode");
                        return { xs: hit.map((r) => new Date(r.start)), ys: hit.map(() => 1) };
                      }
                width: |-
                  $fn ({ hass }) => {
                    const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                      .sort((a, b) => new Date(a.start) - new Date(b.start));
                    return rows
                      .filter((r) => r.recommendation === "batteries_wait_mode")
                      .map((r) => new Date(r.end) - new Date(r.start));
                  }
                offset: 0
                marker:
                  color: "#8b5cf6"
                hovertemplate: Batteries Wait Mode<br>%{x|%H:%M}<extra></extra>
              - entity: ""
                name: EV Smart Charging
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        const hit = rows.filter((r) => r.recommendation === "ev_smart_charging");
                        return { xs: hit.map((r) => new Date(r.start)), ys: hit.map(() => 1) };
                      }
                width: |-
                  $fn ({ hass }) => {
                    const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                      .sort((a, b) => new Date(a.start) - new Date(b.start));
                    return rows
                      .filter((r) => r.recommendation === "ev_smart_charging")
                      .map((r) => new Date(r.end) - new Date(r.start));
                  }
                offset: 0
                marker:
                  color: "#06b6d4"
                hovertemplate: EV Smart Charging<br>%{x|%H:%M}<extra></extra>
              - entity: ""
                name: Time Passed
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        const hit = rows.filter((r) => r.recommendation === "time_passed");
                        return { xs: hit.map((r) => new Date(r.start)), ys: hit.map(() => 1) };
                      }
                width: |-
                  $fn ({ hass }) => {
                    const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                      .sort((a, b) => new Date(a.start) - new Date(b.start));
                    return rows
                      .filter((r) => r.recommendation === "time_passed")
                      .map((r) => new Date(r.end) - new Date(r.start));
                  }
                offset: 0
                marker:
                  color: "#64748b"
                hovertemplate: Time Passed<br>%{x|%H:%M}<extra></extra>
              - entity: ""
                name: Force Batteries Discharge
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        const hit = rows.filter((r) => r.recommendation === "force_batteries_discharge");
                        return { xs: hit.map((r) => new Date(r.start)), ys: hit.map(() => 1) };
                      }
                width: |-
                  $fn ({ hass }) => {
                    const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                      .sort((a, b) => new Date(a.start) - new Date(b.start));
                    return rows
                      .filter((r) => r.recommendation === "force_batteries_discharge")
                      .map((r) => new Date(r.end) - new Date(r.start));
                  }
                offset: 0
                marker:
                  color: "#ec4899"
                hovertemplate: Force Batteries Discharge<br>%{x|%H:%M}<extra></extra>
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 170
              showlegend: true
              legend:
                orientation: h
                y: -0.25
              xaxis:
                tickformat: "%H"
              barmode: overlay
              bargap: 0
              yaxis:
                visible: false
                range: [0, 1]
                fixedrange: true
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
          - type: tile
            entity: sensor.hsem_workingmode_sensor
            features_position: bottom
            vertical: false
            grid_options:
              columns: 24
              rows: 1
          - type: heading
            heading: Battery
            heading_style: title
          - type: custom:plotly-graph
            hours_to_show: 24h
            refresh_interval: auto
            entities:
              - entity: sensor.batteries_state_of_capacity
                show_value: true
                mode: lines
                line:
                  color: "#eab308"
                  width: 2
              - entity: sensor.power_import
                yaxis: y2
                statistic: mean
                period: 5minute
                show_value: true
                mode: lines
                line:
                  color: "#ef4444"
                  width: 1
                fill: tozeroy
                fillcolor: rgba(239, 68, 68, 0.3)
            layout:
              height: 170
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis:
                range: [0, 100]
              yaxis2:
                rangemode: tozero
          - type: custom:plotly-graph
            title: batteries_charged_kwh
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: batteries_charged_kwh
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.batteries_charged_kwh, r.batteries_charged_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#22c55e"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
          - type: custom:plotly-graph
            hours_to_show: current_day
            refresh_interval: 60
            grid_options:
              columns: full
            layout_options:
              grid_columns: 3
              grid_rows: 1
            entities:
              - entity: ""
                name: avg_house_consumption_kwh
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.avg_house_consumption_kwh, r.avg_house_consumption_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#f97316"
                  width: 2
                fill: tozeroy
                fillcolor: rgba(249, 115, 22, 0.3)
              - entity: ""
                name: avg_house_consumption_1d_kwh
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.avg_house_consumption_1d_kwh, r.avg_house_consumption_1d_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#3b82f6"
                  width: 2
              - entity: ""
                name: avg_house_consumption_3d
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.avg_house_consumption_3d_kwh, r.avg_house_consumption_3d_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#eab308"
                  width: 2
              - entity: ""
                name: avg_house_consumption_7d_kwh
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.avg_house_consumption_7d_kwh, r.avg_house_consumption_7d_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#8b5cf6"
                  width: 2
              - entity: ""
                name: avg_house_consumption_14d_kwh
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.avg_house_consumption_14d_kwh, r.avg_house_consumption_14d_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#22c55e"
                  width: 2
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 550
              showlegend: true
              legend:
                orientation: h
                y: -0.25
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
        column_span: 2
      - type: grid
        cards:
          - type: custom:plotly-graph
            title: estimated_net_consumption_kwh
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: estimated_net_consumption_kwh
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.estimated_net_consumption_kwh, r.estimated_net_consumption_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#06b6d4"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
          - type: custom:plotly-graph
            title: estimated_cost
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: estimated_cost_currency
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.estimated_cost_currency, r.estimated_cost_currency]),
                        };
                      }
                mode: lines
                line:
                  color: "#22c55e"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
          - type: custom:plotly-graph
            title: avg_house_consumption_kwh
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: Estimated consumption
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.avg_house_consumption_kwh, r.avg_house_consumption_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#ef4444"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
          - type: custom:plotly-graph
            title: export_price
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: export_price
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.export_price, r.export_price]),
                        };
                      }
                mode: lines
                line:
                  color: "#22c55e"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
      - type: grid
        cards:
          - type: custom:plotly-graph
            title: estimated_battery_capacity_kwh
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: estimated_battery_capacity_kwh
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.estimated_battery_capacity_kwh, r.estimated_battery_capacity_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#06b6d4"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
          - type: custom:plotly-graph
            title: estimated_battery_soc_pct
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: estimated_battery_soc_pct
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.estimated_battery_soc_pct, r.estimated_battery_soc_pct]),
                        };
                      }
                mode: lines
                line:
                  color: "#eab308"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
          - type: custom:plotly-graph
            title: solcast_pv_estimate_kwh
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: solcast_pv_estimate_kwh
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.solcast_pv_estimate_kwh, r.solcast_pv_estimate_kwh]),
                        };
                      }
                mode: lines
                line:
                  color: "#f59e0b"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
          - type: custom:plotly-graph
            title: import_price
            hours_to_show: 48h
            time_offset: 36h
            refresh_interval: 300
            entities:
              - entity: ""
                name: import_price
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
                          .sort((a, b) => new Date(a.start) - new Date(b.start));
                        return {
                          xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
                          ys: rows.flatMap((r) => [r.import_price, r.import_price]),
                        };
                      }
                mode: lines
                line:
                  color: "#ef4444"
                  width: 1
              - entity: ""
                name: Now
                yaxis: y9
                showlegend: false
                hoverinfo: skip
                line:
                  width: 1
                  dash: dot
                  color: red
                x: $ex [new Date(), new Date()]
                y: [0, 1]
            layout:
              height: 200
              showlegend: false
              xaxis:
                tickformat: "%H"
              yaxis9:
                visible: false
                fixedrange: true
                overlaying: y
                range: [0, 1]
  - title: Performance
    path: performance
    type: sections
    max_columns: 2
    cards: []
    badges: []
    sections:
      - type: grid
        cards:
          - type: heading
            heading: Last 24 Hours
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: tile
            entity: sensor.hsem_performance_savings_capture
            name: Savings Capture
            icon: mdi:bullseye-arrow
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_performance_actual_benefit
            name: Actual Benefit
            icon: mdi:cash-check
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_performance_missed_opportunity
            name: Missed Opportunity
            icon: mdi:cash-remove
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_performance_battery_utilisation
            name: Battery Utilisation
            icon: mdi:battery-charging-high
            color: state
            grid_options:
              columns: 2
          - type: tile
            entity: sensor.hsem_performance_solar_utilisation
            name: Solar Utilisation
            icon: mdi:solar-power-variant
            color: state
            grid_options:
              columns: 2
          - type: conditional
            conditions:
              - entity: sensor.hsem_performance_ev_charging_efficiency
                state_not: unavailable
            grid_options:
              columns: 2
            card:
              type: tile
              entity: sensor.hsem_performance_ev_charging_efficiency
              name: EV Charging Efficiency
              icon: mdi:ev-station
              color: state
          - type: markdown
            title: Status
            grid_options:
              columns: full
            content: |
              {%- set s = 'sensor.hsem_performance_savings_capture' -%}
              {%- set why = {
                'not_evaluated': 'nothing has been scored yet.',
                'insufficient_coverage': 'part of the last 24 hours was not observed. A new installation needs 24 hours of data.',
                'no_site_limits': 'HSEM has not planned yet, so the battery limits are not known.',
                'potential_below_threshold': 'almost nothing could have been saved, so a share cannot be given. The amounts are still valid.',
                'stored_energy_outside_limits': 'the battery SoC ran outside the configured SoC limits.',
                'energy_balance_residual': 'the energy meters contradict each other.',
                'scipy_unavailable': 'the solver library is not installed.',
                'oracle_unsolved': 'the best possible day could not be computed in time.',
                'evaluation_failed': 'the scoring failed; see the HSEM log.',
                'breakdown_unsolved': 'it could not be computed in time.',
                'ev_unsolved': 'it could not be computed in time.'
              } -%}
              {%- set start = state_attr(s, 'window_start') -%}
              {%- set end = state_attr(s, 'window_end') -%}
              {%- set coverage = state_attr(s, 'coverage') -%}
              {%- set control = state_attr(s, 'control_coverage') -%}
              {%- set reason = state_attr(s, 'reason') -%}
              {%- set split = state_attr(s, 'breakdown_reason') -%}
              {%- set ev = state_attr(s, 'ev_reason') -%}
              **Window:** {% if start and end %}{{ start[:16] | replace('T', ' ') }} to {{ end[:16] | replace('T', ' ') }}{% else %}nothing scored yet{% endif %}

              **Observed:** {{ '–' if coverage is none else '%.0f %%' | format(coverage * 100) }} · **HSEM in control:** {{ '–' if control is none else '%.0f %%' | format(control * 100) }}

              {% if reason %}**Savings figures unknown:** {{ why.get(reason, reason) }}

              {% endif -%}
              {%- if split and split != reason %}**Battery / solar split unknown:** {{ why.get(split, split) }}

              {% endif -%}
              {%- if ev and ev != reason and ev != 'no_ev_session' %}**EV charging efficiency unknown:** {{ why.get(ev, ev) }}

              {% endif -%}
              {%- if control is not none and control < 0.95 %}HSEM was not in control for part of this window (a forced mode, read-only, or missing entities), so the score is not the planner's alone.

              {% endif -%}
              {%- if not reason and not split %}All figures of the last 24 hours are available.{% endif %}
      - type: grid
        cards:
          - type: heading
            heading: Periods
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: markdown
            grid_options:
              columns: full
            content: |
              {%- set s = 'sensor.hsem_performance_savings_capture' -%}
              {%- set now = {
                'savings_capture': state_attr(s, 'savings_capture'),
                'actual_benefit': state_attr(s, 'actual_benefit'),
                'missed_opportunity': state_attr(s, 'missed_opportunity'),
                'potential': state_attr(s, 'potential'),
                'battery_utilisation': state_attr(s, 'battery_utilisation'),
                'battery_loss': state_attr(s, 'battery_loss'),
                'solar_utilisation': state_attr(s, 'solar_utilisation'),
                'solar_loss': state_attr(s, 'solar_loss'),
                'ev_charging_efficiency': state_attr(s, 'ev_charging_efficiency'),
                'ev_missed_opportunity': state_attr(s, 'ev_missed_opportunity')
              } -%}
              {%- set week = state_attr(s, 'last_7_days') or {} -%}
              {%- set month = state_attr(s, 'last_30_days') or {} -%}
              {%- set cols = [
                now,
                state_attr(s, 'yesterday') or {},
                week if week.get('scored_days') else {},
                month if month.get('scored_days') else {}
              ] -%}
              {%- set ev = namespace(any=false) -%}
              {%- for c in cols -%}{%- if c.get('ev_missed_opportunity') is not none -%}{%- set ev.any = true -%}{%- endif -%}{%- endfor -%}
              {%- macro pct(key) -%}{%- for c in cols %} {{ '–' if c.get(key) is none else '%.0f %%' | format(c.get(key)) }} |{%- endfor -%}{%- endmacro -%}
              {%- macro money(key) -%}{%- for c in cols %} {{ '–' if c.get(key) is none else '%.2f' | format(c.get(key)) }} |{%- endfor -%}{%- endmacro -%}
              | | 24 h | Yesterday | 7 days | 30 days |
              |:--|--:|--:|--:|--:|
              | **Savings capture** |{{ pct('savings_capture') }}
              | Actual benefit |{{ money('actual_benefit') }}
              | Missed opportunity |{{ money('missed_opportunity') }}
              | Potential |{{ money('potential') }}
              | **Battery utilisation** |{{ pct('battery_utilisation') }}
              | Battery loss |{{ money('battery_loss') }}
              | **Solar utilisation** |{{ pct('solar_utilisation') }}
              | Solar loss |{{ money('solar_loss') }}
              {%- if ev.any %}
              | **EV charging efficiency** |{{ pct('ev_charging_efficiency') }}
              | EV missed opportunity |{{ money('ev_missed_opportunity') }}
              {%- endif %}

              Days scored: {{ week.get('scored_days', 0) }} of 7 and {{ month.get('scored_days', 0) }} of 30. Battery loss and solar loss add up to the missed opportunity; the EV figure is on top of it. Perfect hindsight is an upper bound: 100 % is not reachable.
      - type: grid
        column_span: 2
        cards:
          - type: heading
            heading: Where It Was Lost
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: custom:plotly-graph
            title: Missed opportunity per day
            hours_to_show: 31d
            refresh_interval: 900
            grid_options:
              columns: full
            entities:
              - entity: ""
                name: Battery dispatch
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const days = hass.states["sensor.hsem_performance_missed_opportunity"]?.attributes?.daily ?? [];
                        return {
                          xs: days.map((day) => new Date(day.date + "T00:00:00")),
                          ys: days.map((day) => day.battery_loss),
                        };
                      }
                marker:
                  color: "#3b82f6"
              - entity: ""
                name: PV surplus
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const days = hass.states["sensor.hsem_performance_missed_opportunity"]?.attributes?.daily ?? [];
                        return {
                          xs: days.map((day) => new Date(day.date + "T00:00:00")),
                          ys: days.map((day) => day.solar_loss),
                        };
                      }
                marker:
                  color: "#eab308"
              - entity: ""
                name: EV timing
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const days = hass.states["sensor.hsem_performance_missed_opportunity"]?.attributes?.daily ?? [];
                        return {
                          xs: days.map((day) => new Date(day.date + "T00:00:00")),
                          ys: days.map((day) => day.ev_missed_opportunity),
                        };
                      }
                marker:
                  color: "#22c55e"
              - entity: ""
                name: Not split
                type: bar
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const days = hass.states["sensor.hsem_performance_missed_opportunity"]?.attributes?.daily ?? [];
                        return {
                          xs: days.map((day) => new Date(day.date + "T00:00:00")),
                          ys: days.map((day) => day.battery_loss === null ? day.missed_opportunity : null),
                        };
                      }
                marker:
                  color: "#9ca3af"
            layout:
              height: 290
              showlegend: true
              legend:
                orientation: h
                y: -0.25
              xaxis:
                tickformat: "%d %b"
              barmode: relative
      - type: grid
        column_span: 2
        cards:
          - type: heading
            heading: Trend
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: custom:plotly-graph
            title: Daily shares (%)
            hours_to_show: 31d
            refresh_interval: 900
            grid_options:
              columns: full
            entities:
              - entity: ""
                name: Savings capture
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const days = hass.states["sensor.hsem_performance_savings_capture"]?.attributes?.daily ?? [];
                        return {
                          xs: days.map((day) => new Date(day.date + "T00:00:00")),
                          ys: days.map((day) => day.savings_capture),
                        };
                      }
                mode: lines+markers
                line:
                  color: "#ef4444"
                  width: 2
              - entity: ""
                name: Battery utilisation
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const days = hass.states["sensor.hsem_performance_savings_capture"]?.attributes?.daily ?? [];
                        return {
                          xs: days.map((day) => new Date(day.date + "T00:00:00")),
                          ys: days.map((day) => day.battery_utilisation),
                        };
                      }
                mode: lines+markers
                line:
                  color: "#3b82f6"
                  width: 2
              - entity: ""
                name: Solar utilisation
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const days = hass.states["sensor.hsem_performance_savings_capture"]?.attributes?.daily ?? [];
                        return {
                          xs: days.map((day) => new Date(day.date + "T00:00:00")),
                          ys: days.map((day) => day.solar_utilisation),
                        };
                      }
                mode: lines+markers
                line:
                  color: "#eab308"
                  width: 2
              - entity: ""
                name: EV charging efficiency
                filters:
                  - fn: |-
                      ({ hass }) => {
                        const days = hass.states["sensor.hsem_performance_savings_capture"]?.attributes?.daily ?? [];
                        return {
                          xs: days.map((day) => new Date(day.date + "T00:00:00")),
                          ys: days.map((day) => day.ev_charging_efficiency),
                        };
                      }
                mode: lines+markers
                line:
                  color: "#22c55e"
                  width: 2
            layout:
              height: 290
              showlegend: true
              legend:
                orientation: h
                y: -0.25
              xaxis:
                tickformat: "%d %b"
  - title: Energy
    path: energy
    type: sections
    max_columns: 2
    cards: []
    badges: []
    sections:
      - type: grid
        cards:
          - type: heading
            heading: This Month
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: tile
            entity: sensor.hsem_monthly_self_sufficiency
            name: Self-Sufficiency
            icon: mdi:home-lightning-bolt
            color: state
            grid_options:
              columns: 3
          - type: tile
            entity: sensor.hsem_monthly_battery_cycles
            name: Battery Cycles
            icon: mdi:battery-sync
            color: state
            grid_options:
              columns: 3
          - type: tile
            entity: sensor.hsem_monthly_battery_wear_cost
            name: Battery Wear Cost
            icon: mdi:battery-clock
            color: state
            grid_options:
              columns: 3
          - type: tile
            entity: sensor.hsem_monthly_round_trip_loss
            name: Round-Trip Loss (Battery)
            icon: mdi:battery-arrow-down
            color: state
            grid_options:
              columns: 3
          - type: tile
            entity: sensor.hsem_monthly_ac_round_trip_loss
            name: Round-Trip Loss (AC)
            icon: mdi:transmission-tower-export
            color: state
            grid_options:
              columns: 3
            visibility:
              - condition: state
                entity: sensor.hsem_monthly_ac_round_trip_loss
                state_not: unknown
              - condition: state
                entity: sensor.hsem_monthly_ac_round_trip_loss
                state_not: unavailable
          - type: markdown
            title: Status
            grid_options:
              columns: full
            content: |
              {%- set s = 'sensor.hsem_monthly_self_sufficiency' -%}
              {%- set why = {
                'no_data': 'nothing has been recorded this month yet.',
                'consumption_not_measured': 'the house consumption power sensor gave no readings, or its unit is not a power unit.',
                'consumption_below_minimum': 'the house consumption recorded so far is too small for a share.',
                'import_exceeds_consumption': 'more was imported than the house consumption and the battery charging can explain. Check whether the house power sensor leaves out a load, such as an EV charger.',
                'battery_not_measured': 'neither the battery power nor the SoC gave readings.',
                'cycle_cost_unknown': 'the cycle cost cannot be worked out. Set the battery purchase price and expected cycles, or a cycle cost.',
                'soc_change_too_large': 'the SoC differs too much between the start and now, against the energy charged so far.',
                'grid_import_not_measured': 'no grid import energy sensor is configured, or it gave no readings.',
                'capacity_unknown': 'the usable battery capacity is not known yet.',
                'battery_power_not_measured': 'the battery power sensor gave no readings, so there is nothing to measure the loss with.',
                'ac_battery_power_not_configured': 'no AC-side battery power sensor is configured.',
                'ac_battery_power_unit_not_power': 'the AC-side battery power sensor has no power unit (W or kW), so its readings are not used.',
                'ac_battery_power_no_readings': 'the AC-side battery power sensor gave no usable readings.',
                'ac_soc_or_capacity_missing': 'the AC-side battery power sensor gave readings, but the SoC or the rated capacity was missing.',
                'throughput_below_minimum': 'too little energy has been charged so far (20 kWh, and five times the rated capacity). On the AC side the same holds for the energy discharged.',
                'implausible_ratio': 'the battery power readings and the SoC contradict each other. On the AC side also: less than half came out again, as with a sensor that reports the power without a sign.'
              } -%}
              {%- set names = {
                'self_sufficiency': 'Self-sufficiency',
                'battery_cycles': 'Battery cycles',
                'battery_wear_cost': 'Battery wear cost',
                'round_trip_loss': 'Round-trip loss (battery)',
                'ac_round_trip_loss': 'Round-trip loss (AC)'
              } -%}
              {%- set m = state_attr(s, 'this_month') or {} -%}
              {%- set known = namespace(all=true) -%}
              **Month:** {{ m.get('month', '–') }} · **Days recorded:** {{ m.get('days', 0) }} · **Hours observed:** {{ '%.0f' | format(m.get('observed_hours') or 0) }}

              {% for key, name in names.items() -%}
              {%- set reason = m.get(key ~ '_reason', 'no_data') -%}
              {%- if reason and reason != 'ac_battery_power_not_configured' %}{% set known.all = false %}**{{ name }} unknown:** {{ why.get(reason, reason) }}

              {% endif -%}
              {%- endfor -%}
              {%- if known.all %}All figures of this month are available.{% endif %}
      - type: grid
        cards:
          - type: heading
            heading: Last 12 Months
            heading_style: title
            grid_options:
              columns: full
              rows: 2
          - type: markdown
            grid_options:
              columns: full
            content: |
              {%- set s = 'sensor.hsem_monthly_self_sufficiency' -%}
              {%- set months = state_attr(s, 'monthly') or [] -%}
              {%- set ac = namespace(show=(state_attr(s, 'this_month') or {}).get('ac_round_trip_loss_reason') != 'ac_battery_power_not_configured') -%}
              {%- for m in months %}{% if m.get('ac_round_trip_loss') is not none %}{% set ac.show = true %}{% endif %}{% endfor -%}
              {%- macro num(value, pattern) -%}{{ '–' if value is none else pattern | format(value) }}{%- endmacro -%}
              | Month | Used | Import | Export | PV | Charged | Discharged | Self-sufficiency | Cycles | Wear cost | Loss (battery) |{% if ac.show %} Loss (AC) |{% endif %}
              |:--|--:|--:|--:|--:|--:|--:|--:|--:|--:|--:|{% if ac.show %}--:|{% endif %}
              {%- for m in months | reverse %}
              | {{ m.get('month') }} | {{ num(m.get('house_consumption_kwh'), '%.0f') }} | {{ num(m.get('grid_import_kwh'), '%.0f') }} | {{ num(m.get('grid_export_kwh'), '%.0f') }} | {{ num(m.get('pv_kwh'), '%.0f') }} | {{ num(m.get('battery_charged_kwh'), '%.0f') }} | {{ num(m.get('battery_discharged_kwh'), '%.0f') }} | {{ num(m.get('self_sufficiency'), '%.0f %%') }} | {{ num(m.get('battery_cycles'), '%.1f') }} | {{ num(m.get('battery_wear_cost'), '%.2f') }} | {{ num(m.get('round_trip_loss'), '%.1f %%') }} |{% if ac.show %} {{ num(m.get('ac_round_trip_loss'), '%.1f %%') }} |{% endif %}
              {%- endfor %}

              Energy in kWh, newest month first. Every figure is computed from the month's summed energy, not from daily percentages. A dash means the figure is unknown for that month; the Status card says why for the current one. Loss (battery) is the round-trip loss measured at the battery, so it leaves out the inverter.{% if ac.show %} Loss (AC) is measured on the AC side and includes it.{% endif %}
```

---

## Dashboard layout

The dashboard has three views. The **HSEM** view uses an eight-section layout:

| Section                         | Column span | Cards | Description                                                                                                                                              |
| ------------------------------- | ----------- | ----- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Status & Control**            | 1 column    | 10    | Working mode, system health, read-only toggle, plan strategy, force mode, next update, inverter apply, hardware writes, PV curtailment                   |
| **Financial Insights**          | 1 column    | 5     | Export income, import cost, net grid balance, savings tracker                                                                                            |
| **Performance**                 | 1 column    | 7     | Savings capture, actual benefit, missed opportunity, where it was lost (battery, solar) and EV charging efficiency (conditional), over the last 24 hours |
| **Forecast Quality**            | 1 column    | 4     | Forecast accuracy, prediction accuracy, solar confidence                                                                                                 |
| **EV Charging**                 | 1 column    | 16    | EV plan, active status, smart charging, force charge, SoC, target SoC, deadline, SoC economics table (primary + secondary, conditional)                  |
| **Working Mode Recommendation** | 2 columns   | 7     | Recommendation timeline, battery status, charged kWh, consumption breakdown                                                                              |
| **Planner Output (left)**       | 1 column    | 4     | Net consumption, estimated cost, consumption, export price                                                                                               |
| **Planner Output (right)**      | 1 column    | 4     | Battery capacity, simulated SoC, PV forecast, import price                                                                                               |

The **Performance** view (`/hsem/performance`) shows how good the last days of
control turned out to be, scored against perfect hindsight:

| Section               | Column span | Cards | Description                                                                           |
| --------------------- | ----------- | ----- | ------------------------------------------------------------------------------------- |
| **Last 24 Hours**     | 1 column    | 8     | The performance tiles and a status card: what was scored, how much of it was observed |
| **Periods**           | 1 column    | 2     | Every figure for 24 h, yesterday, 7 days and 30 days                                  |
| **Where It Was Lost** | 2 columns   | 2     | Missed opportunity per day, stacked by battery dispatch, PV surplus and EV timing     |
| **Trend**             | 2 columns   | 2     | Savings capture, battery and solar utilisation and EV charging efficiency per day     |

The **Energy** view (`/hsem/energy`) shows the month in energy figures:

| Section            | Column span | Cards | Description                                                                                      |
| ------------------ | ----------- | ----- | ------------------------------------------------------------------------------------------------ |
| **This Month**     | 1 column    | 7     | Self-sufficiency, battery cycles, battery wear cost, the two round-trip losses and a status card |
| **Last 12 Months** | 1 column    | 2     | One row per month: energy totals and the five figures                                            |

---

## Cards reference

### Status & Control tiles

The top section uses built-in `tile` cards to surface the most important HSEM
state at a glance and to provide quick controls:

| Card            | Entity                                | Purpose                                |
| --------------- | ------------------------------------- | -------------------------------------- |
| Working Mode    | `sensor.hsem_workingmode_sensor`      | Current planner recommendation         |
| System Health   | `sensor.hsem_degraded_mode_sensor`    | `ok` / `degraded` / `error` state      |
| Read-Only       | `switch.hsem_read_only`               | Toggle hardware write protection       |
| Plan Strategy   | `sensor.hsem_plan_explanation_sensor` | Why the planner chose the current plan |
| Force Mode      | `select.hsem_force_working_mode`      | Override the planner working mode      |
| Next Update     | `sensor.hsem_next_update_sensor`      | Countdown to the next planner cycle    |
| Inverter Apply  | `sensor.hsem_applier_status_sensor`   | Last hardware write result             |
| Hardware Writes | `sensor.hsem_hardware_writes_sensor`  | Whether writes are currently blocked   |
| PV Curtailment  | `sensor.hsem_pv_curtailment_sensor`   | `curtailed` when PV is being throttled |

### Financial Insights tiles

Quick visibility into the financial impact of the planner:

| Card             | Entity                               | Purpose                              |
| ---------------- | ------------------------------------ | ------------------------------------ |
| Export Income    | `sensor.hsem_export_income`          | Cumulative revenue from grid exports |
| Import Cost      | `sensor.hsem_import_cost`            | Cumulative cost of grid imports      |
| Net Grid Balance | `sensor.hsem_net_grid_balance`       | Export income minus import cost      |
| Savings Tracker  | `sensor.hsem_savings_tracker_sensor` | Actual savings vs missed savings     |

### Performance tiles

How good the last 24 hours of control turned out to be, scored against perfect
hindsight (see
[Performance sensors](sensors-reference.md#performance-sensors)):

| Card                          | Entity                                           | Purpose                                                                                                           |
| ----------------------------- | ------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------- |
| Savings Capture (24 h)        | `sensor.hsem_performance_savings_capture`        | Share of the achievable savings that HSEM actually achieved                                                       |
| Actual Benefit (24 h)         | `sensor.hsem_performance_actual_benefit`         | What HSEM's control was worth against plain self-consumption                                                      |
| Missed Opportunity (24 h)     | `sensor.hsem_performance_missed_opportunity`     | What perfect hindsight would have saved on top of that                                                            |
| Battery Utilisation (24 h)    | `sensor.hsem_performance_battery_utilisation`    | Share of the potential not lost through battery dispatch                                                          |
| Solar Utilisation (24 h)      | `sensor.hsem_performance_solar_utilisation`      | Share of the potential not lost through PV surplus handling                                                       |
| EV Charging Efficiency (24 h) | `sensor.hsem_performance_ev_charging_efficiency` | Share of what the best charging times save over plug-and-charge that was realized (only with EV planning enabled) |

The 7- and 30-day figures and yesterday's are attributes of each sensor
(`last_7_days`, `last_30_days`, `yesterday`); the **Performance** view shows
them. The EV tile is a conditional card: it is hidden when EV planning is not
enabled for any charger.

### Performance view

A second tab of the dashboard, for the questions the six tiles cannot answer:
how the last week and month went, where what was missed was lost, and whether
it is getting better. The figures are defined in
[Performance sensors](sensors-reference.md#performance-sensors).

| Card                       | Type     | What it shows                                                                                                   |
| -------------------------- | -------- | --------------------------------------------------------------------------------------------------------------- |
| Tiles                      | Tile     | The trailing-24-hour value of each performance sensor                                                           |
| Status                     | Markdown | The scored window, the share of it that was observed, the share HSEM was in control, and why a value is unknown |
| Periods                    | Markdown | One row per figure, columns for 24 h, yesterday, 7 days and 30 days; EV rows only when there are EV figures     |
| Missed opportunity per day | Plotly   | One stacked column per day: battery dispatch, PV surplus, EV timing ("Not split" for a day without the split)   |
| Daily shares (%)           | Plotly   | Savings capture, battery utilisation, solar utilisation and EV charging efficiency per day                      |

**Already have the HSEM dashboard?** `hsem.create_dashboard` does not change a
dashboard that exists: it only rewrites `<config>/hsem_dashboard.yaml`, so that
your own edits to the dashboard are not overwritten. To add the view:

1. Run `hsem.create_dashboard` once, to refresh `<config>/hsem_dashboard.yaml`.
2. Open the HSEM dashboard, choose **Edit dashboard**, then the three-dot menu
   and **Raw configuration editor**.
3. From `hsem_dashboard.yaml` (or the YAML above), copy the block that starts
   with `- title: Performance` and paste it at the end, as a second entry
   under `views:`.
4. Save.

Reading it:

- A **new installation** shows "nothing scored yet" and dashes for the first
  24 hours, and the charts stay empty until the first full local day has been
  scored.
- The **period columns** are ratios of sums over the scored days, not averages
  of the daily percentages; "Days scored" under the table says how many days
  that is.
- The **stacked column** is the day's missed opportunity (battery plus solar)
  with the EV figure on top. The EV figure is not part of the missed
  opportunity sensor.
- When **HSEM in control** is well below 100 %, a forced mode, read-only mode
  or missing entities were steering part of the window, and a poor score is
  not the planner's alone.

Both Markdown cards and all eight chart series read attributes of the
performance sensors (the charts read `daily`, the newest 30 completed days).
`tests/test_dashboard_performance_view.py` renders the Markdown templates
against the attributes the integration really publishes, so a renamed
attribute fails the test suite instead of showing a dash.

### Energy view

A third tab of the dashboard, with the energy figures of the calendar month.
The figures are defined in
[Monthly energy sensors](sensors-reference.md#monthly-energy-sensors).

| Card           | Type     | What it shows                                                                                                                             |
| -------------- | -------- | ----------------------------------------------------------------------------------------------------------------------------------------- |
| Tiles          | Tile     | Self-sufficiency, battery cycles, battery wear cost and the two round-trip losses (battery side and AC side) for the current month so far |
| Status         | Markdown | The month, the days and hours recorded, and why a figure is unknown                                                                       |
| Last 12 Months | Markdown | One row per month, newest first: house consumption, import, export, PV, charged, discharged and the figures                               |

**Already have the HSEM dashboard?** Add the view the same way as the
Performance view above: copy the block that starts with `- title: Energy`
and paste it at the end, as a further entry under `views:`.

Reading it:

- A **new installation**, and one that just upgraded, starts with an empty
  record: the table has one row and it fills from then on.
- The **current month** is the month so far, so its cycles and wear cost grow
  through the month.
- The **round-trip loss** is measured at the battery and leaves out the
  inverter. It shows a dash until enough energy has been charged in the month
  (20 kWh, and five times the rated capacity) and the SoC is close enough to
  where the month started. In a winter month with an idle battery it can stay
  unknown.
- The **AC-side round-trip loss** needs an AC-side battery power sensor
  (step _Energy & ML_). Without one the view shows nothing about it: the
  `Loss (AC)` column and its Status line are left out, and so is the tile. A
  Huawei hybrid inverter has no such sensor. With a sensor the column and the
  Status line appear at once, and the tile once the figure has a value. Until
  then the Status card says why it is unknown.
- The months **before the upgrade** are not filled in. The existing financial
  history holds money only, so there is no energy to build them from.
- A dash in an older row means the figure was unknown for that month.

Both Markdown cards read attributes of
`sensor.hsem_monthly_self_sufficiency` (`this_month` and `monthly`).
`tests/test_dashboard_energy_view.py` renders them against the attributes the
integration really publishes.

### Forecast Quality tiles

Visibility into how well the planner's forecasts match reality:

| Card                | Entity                                   | Purpose                                   |
| ------------------- | ---------------------------------------- | ----------------------------------------- |
| Forecast Accuracy   | `sensor.hsem_forecast_accuracy_sensor`   | PV and load forecast MAE                  |
| Prediction Accuracy | `sensor.hsem_prediction_accuracy_sensor` | SoC prediction MAE over 7/30 days         |
| Solar Confidence    | `sensor.hsem_solar_confidence_sensor`    | Learned per-hour solar correction factors |

### EV Charging tiles

All EV cards are wrapped in `conditional` cards so they only appear when the
corresponding EV entity is available. The section covers the primary EV and a
secondary EV when configured:

| Card                    | Entity                                        | Purpose                                                                                                   |
| ----------------------- | --------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| EV Plan                 | `sensor.hsem_ev_optimal_charging_plan`        | Current EV charging plan state                                                                            |
| EV Charging Active      | `sensor.hsem_ev_charging_sensor`              | Whether an EV is currently charging                                                                       |
| EV Smart Charging       | `switch.hsem_ev_smart_charging`               | Enable/disable smart EV charging                                                                          |
| EV Force Charge         | `switch.hsem_ev_force_charge_now`             | Override and start charging now                                                                           |
| EV SoC                  | `sensor.hsem_ev_soc`                          | SoC HSEM plans with: effective SoC while charging, otherwise the reported SoC                             |
| EV Target SoC           | `number.hsem_ev_target_soc`                   | Target state of charge for smart charging                                                                 |
| EV Deadline             | `time.hsem_ev_deadline_time`                  | Deadline by which the EV must reach target SoC                                                            |
| EV Charging Economics   | `sensor.hsem_ev_soc_economics`                | Multiple Entity Row: cost per target SoC × deadline, columns in time order, ★ marks the EV's own deadline |
| EV 2 Plan               | `sensor.hsem_ev_second_optimal_charging_plan` | Second EV charging plan state                                                                             |
| EV 2 Smart Charging     | `switch.hsem_ev_second_smart_charging`        | Enable/disable smart charging for second EV                                                               |
| EV 2 Force Charge       | `switch.hsem_ev_second_force_charge_now`      | Override and start second EV charging now                                                                 |
| EV 2 SoC                | `sensor.hsem_ev_second_soc`                   | SoC HSEM plans with for the second EV                                                                     |
| EV 2 Target SoC         | `number.hsem_ev_second_target_soc`            | Target SoC for second EV                                                                                  |
| EV 2 Deadline           | `time.hsem_ev_second_deadline_time`           | Deadline for second EV                                                                                    |
| EV 2 Charging Economics | `sensor.hsem_ev_second_soc_economics`         | Multiple Entity Row: cost per target SoC × deadline, columns in time order, ★ marks the EV's own deadline |

### Recommendation timeline chart

The top chart shows the planner's recommendations from 12 hours back to 36 hours
ahead. Each recommendation type is a color-coded band: one bar per slot, as wide
as the slot (`width` from `end - start`, `offset: 0`). A dotted red line marks
now.

| Series                      | Color              | Recommendation string       |
| --------------------------- | ------------------ | --------------------------- |
| Batteries Charge From Grid  | `#ef4444` (red)    | `batteries_charge_grid`     |
| Batteries Charge From Solar | `#22c55e` (green)  | `batteries_charge_solar`    |
| Batteries Discharge Mode    | `#f97316` (orange) | `batteries_discharge_mode`  |
| Batteries Wait Mode         | `#8b5cf6` (purple) | `batteries_wait_mode`       |
| EV Smart Charging           | `#06b6d4` (cyan)   | `ev_smart_charging`         |
| Time Passed                 | `#64748b` (slate)  | `time_passed`               |
| Force Batteries Discharge   | `#ec4899` (pink)   | `force_batteries_discharge` |

### Battery status chart

Dual-axis chart combining live battery SoC (`sensor.batteries_state_of_capacity`)
with 5-minute averaged grid import power (`sensor.power_import`). The average
comes from Home Assistant's 5-minute statistics (`statistic: mean`,
`period: 5minute`), so the import sensor needs a `state_class`.

> **Customize:** Replace `sensor.batteries_state_of_capacity` and `sensor.power_import`
> with your own entity IDs. These come from your inverter/sensor integrations.

### Planner output charts

The remaining charts each plot a field from `hourly_recommendations` as a step
line, from 12 hours back to 36 hours ahead (`hours_to_show: 48h`,
`time_offset: 36h`). The consumption breakdown shows the current day:

| Chart title                      | Field                                               | Unit         |
| -------------------------------- | --------------------------------------------------- | ------------ |
| `batteries_charged_kwh`          | `batteries_charged_kwh`                             | kWh          |
| Consumption breakdown (5 series) | `avg_house_consumption_kwh`, `..._1d/3d/7d/14d_kwh` | kWh          |
| `estimated_net_consumption_kwh`  | `estimated_net_consumption_kwh`                     | kWh          |
| `estimated_cost`                 | `estimated_cost_currency`                           | Currency     |
| `avg_house_consumption_kwh`      | `avg_house_consumption_kwh`                         | kWh          |
| `export_price`                   | `export_price`                                      | Currency/kWh |
| `estimated_battery_capacity_kwh` | `estimated_battery_capacity_kwh`                    | kWh          |
| `estimated_battery_soc_pct`      | `estimated_battery_soc_pct`                         | %            |
| `solcast_pv_estimate_kwh`        | `solcast_pv_estimate_kwh`                           | kWh          |
| `import_price`                   | `import_price`                                      | Currency/kWh |

---

## Chart data pattern

The charts read the live state, not the history: every trace is a
Plotly Graph Card trace with `entity: ""` and a `fn` filter that reads
`hass.states[...]` and returns `{ xs, ys }`:

1. Read the attribute with optional chaining and fall back to `[]`.
2. Sort slots chronologically by `start` timestamp.
3. For a step line, return each slot twice, at `start` and at `end`, so the
   value is flat across the slot and changes sharply at the boundary.

Because nothing is fetched from the recorder, `refresh_interval` is a fixed
number of seconds (`300`). `auto` only refreshes on state changes of the
trace's own entity, and these traces have none.

Example for a single-field step line:

```yaml
- entity: ""
  name: Import price
  filters:
    - fn: |-
        ({ hass }) => {
          const rows = [...(hass.states["sensor.hsem_workingmode_sensor"]?.attributes?.hourly_recommendations ?? [])]
            .sort((a, b) => new Date(a.start) - new Date(b.start));
          return {
            xs: rows.flatMap((r) => [new Date(r.start), new Date(r.end)]),
            ys: rows.flatMap((r) => [r.import_price, r.import_price]),
          };
        }
  mode: lines
```

Plotly Graph Card 4 uses Plotly.js 3 or newer, which only accepts titles in
object form. An axis title is `title: { text: kWh }` inside `layout`, never
`title: kWh`. The card's own top-level `title:` is unchanged.

---

## Troubleshooting

| Problem                            | Solution                                                                                           |
| ---------------------------------- | -------------------------------------------------------------------------------------------------- |
| "Custom element doesn't exist"     | Install Plotly Graph Card v4 and reload the browser                                                |
| Axis titles are missing            | Use the object form `title: { text: ... }`; Plotly.js 3 and newer ignore a plain string            |
| Charts show no data                | Verify `sensor.hsem_workingmode_sensor` exists and `hourly_recommendations` attribute is populated |
| All bands are gray (`time_passed`) | The planner hasn't run a new cycle yet — wait for the next update interval                         |
| Charts are offset by one hour      | Check your Home Assistant timezone matches your local time                                         |
| Battery SoC chart is empty         | Replace `sensor.batteries_state_of_capacity` with your actual battery SoC entity                   |
| Grid import chart is empty         | Replace `sensor.power_import` with your grid import power entity; it needs a `state_class`         |
