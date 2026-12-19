"""Dataclass representing a single planning slot recommendation.

Each :class:`HourlyRecommendation` captures the planner's decision for one
time slot: the recommended working mode, all energy flows (consumption,
production, battery, EV, grid), and the resulting cost estimate.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class HourlyRecommendation:
    """A single time-slot planning decision produced by the HSEM planner.

    All numeric energy fields are in kWh for the slot duration.

    Attributes:
        start: Timezone-aware start of the slot.
        end: Timezone-aware end of the slot.
        recommendation: Working-mode recommendation string (or None).
        import_price: Spot import price (local currency/kWh).
        export_price: Spot export price (local currency/kWh).
        avg_house_consumption_kwh: House load the planner uses (kWh): the
            weighted spike-aware window blend, or the ML forecast in ML mode.
        avg_house_consumption_1d_kwh: 1-day rolling average (kWh).  The four
            windows are for reference only in ML mode (issue #1485).
        avg_house_consumption_3d_kwh: 3-day rolling average (kWh).
        avg_house_consumption_7d_kwh: 7-day rolling average (kWh).
        avg_house_consumption_14d_kwh: 14-day rolling average (kWh).
        solcast_pv_estimate_kwh: Forecast PV production (kWh) for the slot
            once the plan is applied.  Between population and the planner
            run it holds the source's average power in kW instead (see
            :class:`~custom_components.hsem.models.solcast_slot.SolcastSlot`).
        estimated_net_consumption_kwh: avg_consumption + ev_planned_load_kwh - pv_estimate (kWh).
        ev_planned_load_kwh: Extra EV AC load added to net consumption (kWh, ≥ 0).
            ev_planned_load_kwh:
            Combined primary/second-EV AC load not embedded in the normalized
            planner house baseline. Added to net consumption.
        ev_accounted_load_kwh: EV AC load still embedded in the normalized
            planner house baseline (kWh, ≥ 0). Subtracted once to recover
            pure-house demand and not added again to net consumption.
        ev_total_planned_load_kwh: Total EV AC load planned for this slot
            (kWh, ≥ 0).  Equals ``ev_planned_load_kwh + ev_accounted_load_kwh``.
            Use this for diagnostics and UI — it is non-zero whenever EV
            charging is planned regardless of the ``base_load_includes_ev`` flag.
        ev_charger_calculated_power: Target AC power (W) for the primary EV
            charger during this slot.  Zero when no charging is planned.
        ev_second_charger_calculated_power: Target AC power (W) for the
            second EV charger during this slot.  Zero when no charging is planned.
        estimated_cost_currency: Estimated grid cost for the slot (local currency).
        batteries_charged_kwh: Energy scheduled to be charged into battery (kWh).
        batteries_discharged_kwh: Energy drawn from battery by the SoC simulation (kWh).
        estimated_battery_capacity_kwh: Remaining usable battery energy above the
            hardware discharge floor at the end of the slot (kWh), with or
            without the dynamic discharge floor (issue #1188);
            ``estimated_battery_soc_pct`` is that floor plus this energy.
        estimated_battery_soc_pct: Simulated absolute battery SoC (0-100 %) at the
            end of the slot, relative to the rated capacity.  Populated by
            :func:`~planner.soc_simulation.simulate_soc` and suitable for
            plotting in a dashboard chart time-series.
        grid_import_kwh: Energy imported from the grid during this slot (kWh).
        grid_export_kwh: Energy exported to the grid during this slot (kWh).
        external_load_kwh: Energy the external load forecast puts in this slot
            (kWh), already part of ``avg_house_consumption_kwh``.  ``None``
            when the forecast does not cover the slot (issue #1524).
    """

    start: datetime
    end: datetime
    avg_house_consumption_kwh: float
    avg_house_consumption_1d_kwh: float
    avg_house_consumption_3d_kwh: float
    avg_house_consumption_7d_kwh: float
    avg_house_consumption_14d_kwh: float
    batteries_charged_kwh: float
    batteries_discharged_kwh: float
    estimated_battery_capacity_kwh: float
    estimated_battery_soc_pct: float
    estimated_cost_currency: float
    estimated_net_consumption_kwh: float
    export_price: float
    grid_export_kwh: float
    grid_import_kwh: float
    import_price: float
    recommendation: Any | None
    solcast_pv_estimate_kwh: float
    primary_battery_export_kwh: float = 0.0
    pv_export_kwh: float = 0.0
    ev_planned_load_kwh: float = 0.0
    ev_accounted_load_kwh: float = 0.0
    ev_total_planned_load_kwh: float = 0.0
    ev_charger_calculated_power: float = 0.0
    ev_second_charger_calculated_power: float = 0.0
    external_load_kwh: float | None = None
