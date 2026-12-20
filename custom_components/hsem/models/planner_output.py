"""Dataclass for the complete output of one HSEM planning run."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from custom_components.hsem.models.charge_window import ChargeWindow
from custom_components.hsem.models.data_quality import DataQuality
from custom_components.hsem.models.discharge_window import DischargeWindow
from custom_components.hsem.models.plan_explanation import PlanExplanation
from custom_components.hsem.models.planned_slot import PlannedSlot

if TYPE_CHECKING:
    from custom_components.hsem.planner.cost_function import PlanCostBreakdown
    from custom_components.hsem.planner.ev_planner import EVChargingPlan
    from custom_components.hsem.planner.terminal_tail import TerminalPriceTail


@dataclass
class PlannerOutput:
    """Complete output of one HSEM planning run.

    Attributes:
        slots:
            Ordered list of per-slot decisions covering the full planning
            horizon.  Ordered chronologically by ``start``.
        charge_windows:
            High-level view of charging windows derived from ``slots``.
        discharge_windows:
            High-level view of discharging windows derived from ``slots``.
        current_recommendation:
            Recommendation that would be applied *right now* (i.e. for the
            slot whose ``start <= now < end``), or ``None`` if no matching
            slot is found.
        battery_soc_at_end:
            Estimated battery SoC (%) at the end of the planning horizon.
        required_capacity_kwh:
            Energy required until the first forecast solar-surplus slot
            (``calculate_required_battery_until_solar``).  Used by the
            excess-export scheduling pass and the applier's EV discharge-cap
            SoC guard.  Not used to gate wait-mode self-consumption — see
            ``wait_mode_reserve_kwh``.
        wait_mode_reserve_kwh:
            Reserve derived from the *selected* plan's own simulated SoC
            trajectory (``calculate_required_battery_for_plan``): how far the
            plan's battery capacity dips below its current level before the
            plan's next slot with an actual solved charge.  Gates whether the
            battery may discharge during a ``batteries_wait_mode`` slot under
            ``self_consumption_with_reserve`` (issue #914).  ``None`` when no
            reliable reserve could be derived — callers must fall back to
            strict Wait behaviour in that case.
        missing_inputs:
            Names / identifiers of any inputs that were absent or invalid
            during planning.  An empty list means all inputs were present.
        warnings:
            Human-readable warning strings emitted during planning.
        plan_consistency_violations:
            Slots of the *selected* plan whose recommendation contradicts their
            energy fields (issue #1035), one string per offending slot.  Always
            empty in a correct plan; a non-empty list is an HSEM bug, never a
            reason to stop controlling the battery, so it is reported here and
            summarised into ``warnings`` rather than raised or auto-corrected.
        data_quality:
            Structured diagnostics about the completeness of price, PV, and
            load-forecast inputs for today and tomorrow.  Exposes which hours are missing
            so dashboards and logs can display the gap explicitly rather
            than silently treating missing slots as zero.
        explanation:
            Human-readable explanation of why the selected plan was chosen,
            including rejected alternatives, price spread, forecast summary,
            SoC status, and active constraints.
    """

    slots: list[PlannedSlot] = field(default_factory=list)
    charge_windows: list[ChargeWindow] = field(default_factory=list)
    discharge_windows: list[DischargeWindow] = field(default_factory=list)
    current_recommendation: str | None = None
    battery_soc_at_end: float = 0.0
    required_capacity_kwh: float = 0.0
    wait_mode_reserve_kwh: float | None = None
    missing_inputs: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: Label/energy contract violations in the selected plan (issue #1035).
    plan_consistency_violations: list[str] = field(default_factory=list)
    #: Structured data-quality report for price, PV, and load-forecast inputs.
    data_quality: DataQuality = field(default_factory=DataQuality)
    #: Human-readable explanation of why the selected plan was chosen and what
    #: alternatives were considered.  Populated by the planner engine.
    explanation: PlanExplanation = field(default_factory=PlanExplanation)
    #: Full cost breakdown for the selected plan, computed by the cost function.
    #: ``None`` when the planner produced no slots (e.g. missing inputs).
    plan_cost: PlanCostBreakdown | None = field(default=None, repr=False)
    #: All candidate plans that were evaluated during this planning run, in the
    #: order they were generated.  The first entry (name ``"baseline"``) always
    #: represents the current HSEM scheduling output.  Each candidate carries
    #: ``is_valid`` and ``rejection_reason`` set by the selector.
    #: Empty when the planner produced no slots (missing inputs).
    candidates: list[Any] = field(default_factory=list, repr=False)
    #: EV charging plan for the primary EV.  ``None`` when disabled.
    ev_charging_plan: EVChargingPlan | None = field(default=None, repr=False)
    #: EV charging plan for the second EV.  ``None`` when disabled.
    ev_second_charging_plan: EVChargingPlan | None = field(default=None, repr=False)
    #: Name of the winning candidate plan from the selector (e.g. ``"baseline"``,
    #: ``"aggressive"``).  Used by the coordinator to persist the active plan
    #: name across cycles for hysteresis (issue #372).
    winner_name: str = ""
    #: Current-slot EV charger power hold state (issue #957): the rate held
    #: for the current slot after this solve, to be persisted by the
    #: coordinator and fed back into the next solve's ``PlannerInput`` so the
    #: engine can hold the rate for the rest of the slot instead of
    #: re-deriving it from the live clock on every re-solve. ``None`` means
    #: nothing is held (no charge planned for the current slot).
    ev_held_slot_start: datetime | None = None
    ev_held_power_w: float = 0.0
    #: Same as ev_held_slot_start/ev_held_power_w, for the second EV.
    ev_second_held_slot_start: datetime | None = None
    ev_second_held_power_w: float = 0.0
    #: House-battery target diagnostics for the next occurrence (issue #1109),
    #: from ``planner.battery_target.summarize_battery_target``.  ``None``
    #: when the target is disabled or has no occurrence in the horizon.
    battery_target: dict[str, Any] | None = None
    #: Where the battery efficiencies of this run came from (issue #1431):
    #: ``PlannerInput.battery_efficiency_basis`` unchanged.  ``None`` while
    #: the planner uses the configured values with the option off.
    battery_efficiency: dict[str, Any] | None = None
    #: Estimated prices past the horizon that the terminal end value used
    #: (issue #1453).  They price no slot of the plan.  ``None`` when the end
    #: value came from the horizon's last day alone.
    terminal_price_tail: TerminalPriceTail | None = None
    #: Pre-peak reserve for load-forecast uncertainty (issue #1361), from
    #: ``planner.load_reserve.summarize_load_reserve``: the reserve in kWh,
    #: the spread it was sized from and the reason when none is held.
    #: ``None`` when the option is off.
    load_reserve: dict[str, Any] | None = None
    #: Capacity tariff record (issue #1535), from
    #: ``planner.capacity_tariff.summarize_capacity_tariff``: the price per kW
    #: and, per calendar month of the horizon, the billable peak, the free
    #: import level, the planned peak and the cost the plan adds.  ``None``
    #: when the option is off.
    capacity_tariff: dict[str, Any] | None = None
