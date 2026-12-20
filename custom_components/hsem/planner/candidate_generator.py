"""Candidate plan generator for the HSEM planner (issues #296, #416).

This module generates multiple independent charge/discharge strategy candidates
from the same baseline slot population, so the selector can compare them and
pick the best valid plan.

Design principles
-----------------
- **Pure Python, no Home Assistant imports** — testable with plain pytest.
- Each candidate is built from a *deep copy* of the pre-populated slots so
  strategies cannot interfere with each other.
- The generator only mutates ``recommendation`` and ``batteries_charged``; the
  full SoC simulation (``simulate_soc``) must be called by the caller after
  receiving the slots in order to populate ``grid_import_kwh``,
  ``grid_export_kwh``, and ``estimated_battery_soc``.

Candidates produced
-------------------
A validated MILP is the sole active optimisation authority (issue #897).
Only the three required production candidates from
``docs/planner-spec.md`` "Candidate plans" are generated:

1. ``no_action`` — all recommendations cleared; battery is completely idle.
                   Diagnostic floor only — never eligible to win selection.
2. ``passive``   — solar charging where PV surplus exists; no grid charge or
                   forced discharge. Models the inverter default behaviour.
                   Also the selector's fail-closed fallback when no
                   candidate passes SoC validation.
3. ``milp``      — globally-optimal LP solution (when scipy is available);
                   skipped gracefully if the solver fails.

MILP-only mode (issue #483) retired the older heuristic candidates
(``baseline``, ``grid_charge``, ``solar_only``, ``discharge_only``,
``aggressive``, and the partial-SoC ``soc_plan_*`` family): the MILP finds
the globally optimal solution directly, making them permanently redundant.
Their implementations were removed as dead code in issue #967, and their
``CANDIDATE_*`` name constants (and ``_SOC_FRACTIONS``) were removed as
unused in issue #897.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from custom_components.hsem.models.ev_config import EVConfig
from custom_components.hsem.models.planned_slot import PlannedSlot
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.planner.battery_target import BatteryTargetSpec
from custom_components.hsem.planner.candidates._mutations import (
    _apply_passive_solar,
    _clear_all_charge_discharge,
    _copy_slots,
)
from custom_components.hsem.planner.cost_function import (
    CostWeights,
    PlanCostBreakdown,
)
from custom_components.hsem.planner.executable_minimum import (
    apply_executable_discharge_minimum,
)
from custom_components.hsem.planner.milp._battery_target import (
    solve_milp_with_battery_target,
)
from custom_components.hsem.planner.milp._grid_charge_cutoff import (
    grid_charge_cutoff_kwh,
)
from custom_components.hsem.planner.milp._grid_charge_power import (
    grid_charge_limit_per_slot_kwh,
)
from custom_components.hsem.planner.milp_optimizer import (
    CANDIDATE_MILP,
    is_scipy_available,
)
from custom_components.hsem.utils.logger import log_planner
from custom_components.hsem.utils.misc import (
    calculate_recommended_threshold,
    clamp_efficiency,
    resolve_cycle_cost,
)
from custom_components.hsem.utils.recommendations import (
    CHARGE_RECS as _CHARGE_RECS,
    DISCHARGE_RECS as _DISCHARGE_RECS,
)
from custom_components.hsem.utils.soc_bounds import finite_or, resolve_soc_bounds_pct

# ---------------------------------------------------------------------------
# Candidate name constants — shared with selector so both sides speak the
# same identifiers without re-defining strings.
# ---------------------------------------------------------------------------

CANDIDATE_NO_ACTION = "no_action"
CANDIDATE_PASSIVE = "passive"

# Re-export MILP candidate name so callers only need to import from here
__all__ = [
    "CANDIDATE_NO_ACTION",
    "CANDIDATE_PASSIVE",
    "CANDIDATE_MILP",
    "CandidatePlan",
    "generate_candidates",
]


def _forecast_export_reserve_kwh(inp: PlannerInput, usable_kwh: float) -> float:
    """Return model kWh protected from deliberate battery export.

    The configured percentage is expressed as absolute SoC points above the
    Huawei hardware end-of-discharge limit, which is also the MILP inventory
    origin (issue #1188). The dynamic discharge floor is a separate per-slot
    bound on stored energy (``PlannedSlot.discharge_reserve_kwh``); the two
    protect the same absolute SoC range, so the higher one binds.
    """
    model_usable_kwh = max(finite_or(usable_kwh, 0.0), 0.0)
    rated_kwh = max(finite_or(inp.battery_rated_capacity_kwh, 0.0), 0.0)
    if model_usable_kwh <= 1e-9 or rated_kwh <= 1e-9:
        return 0.0

    hardware_floor_pct, _, maximum_soc_pct = resolve_soc_bounds_pct(
        inp.battery_end_of_discharge_soc_pct, inp.battery_max_soc_pct
    )
    configured_pct = min(
        max(finite_or(inp.battery_forecast_reserve_pct, 0.0), 0.0), 50.0
    )
    target_soc_pct = min(hardware_floor_pct + configured_pct, maximum_soc_pct)
    reserve_kwh = rated_kwh * max(target_soc_pct - hardware_floor_pct, 0.0) / 100.0
    return min(reserve_kwh, model_usable_kwh)


# ---------------------------------------------------------------------------
# Public dataclass
# ---------------------------------------------------------------------------


@dataclass
class CandidatePlan:
    """A single candidate plan ready for scoring.

    Attributes:
        name:
            Short, machine-readable identifier for this candidate strategy.
        slots:
            Fully populated :class:`PlannedSlot` list.  ``batteries_charged``
            and ``recommendation`` have been written by the generator;
            ``batteries_discharged``, ``grid_import_kwh``, ``grid_export_kwh``,
            and ``estimated_battery_soc`` are written by :func:`simulate_soc`
            **after** the caller receives this object.
        is_valid:
            ``True`` once the plan has passed validity checks (e.g. SoC never
            drops below the end-of-discharge floor).  Set by the selector after
            the SoC simulation runs.
        rejection_reason:
            Human-readable reason when ``is_valid`` is ``False``.
        diagnostics:
            Optional diagnostics dict from the candidate generator (e.g., MILP
            penalty violations).  Set by the generator during candidate creation.
    """

    name: str
    slots: list[PlannedSlot]
    is_valid: bool = True
    rejection_reason: str = ""
    diagnostics: dict | None = field(default=None, repr=False, compare=False)
    _cost: PlanCostBreakdown | None = field(default=None, repr=False, compare=False)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def generate_candidates(
    baseline_slots: list[PlannedSlot],
    inp: PlannerInput,
    now: datetime,
    max_charge_per_slot: float,
    current_kwh: float = 0.0,
    usable_kwh: float = 0.0,
    max_discharge_per_slot: float | None = None,
    replacement_price_per_kwh: float | None = None,
    ev_configs: list[EVConfig] | None = None,
    battery_target: BatteryTargetSpec | None = None,
    cost_weights: CostWeights | None = None,
    slot_duration_hours: float = 1.0,
) -> list[CandidatePlan]:
    """Generate all candidate plans from the already-populated baseline slots.

    The *baseline_slots* list must have been fully processed by the normal
    scheduling pipeline (prices, consumption, net consumption, discharge
    windows, charge windows, excess export, optimisation) **before** this
    function is called.  The SoC simulation has **not** yet been applied —
    it will be run separately by the selector for each candidate.

    Args:
        baseline_slots:
            Fully scheduled slots (pre-SoC-simulation) representing the
            current HSEM planning output.  This list is **not** mutated; each
            candidate receives its own deep copy.
        inp:
            The planner input for this run.  Used to derive MILP price
            thresholds and export floors.
        now:
            Timezone-aware current datetime.
        max_charge_per_slot:
            Maximum energy (kWh) storable per slot after conversion losses.
            Passed through to the MILP optimizer.
        current_kwh:
            Current battery energy above the discharge floor (kWh).  Passed
            through to the MILP optimizer.
        usable_kwh:
            Maximum usable battery capacity (kWh).  Passed through to the
            MILP optimizer.
        max_discharge_per_slot:
            Maximum energy dischargeable per slot (kWh) passed through to the
            MILP optimizer.  ``None`` means unlimited.
        replacement_price_per_kwh:
            Terminal-SoC end value ``V`` (currency per DC kWh, issue #1138)
            passed through to the MILP optimizer.  ``None`` disables the
            terminal-SoC term.
        ev_configs:
            Optional list of :class:`EVConfig` objects (one per EV).  When
            provided, the MILP co-optimises EV charging alongside the battery.
            The engine computes the deadline slot mapping before passing the
            configs here.  ``None`` means no EV co-optimisation
            (backward-compatible behaviour).
        battery_target:
            Next house-battery target occurrence (issue #1109), or ``None``
            when the target is disabled.  Adds the stage-2 solve described
            in ``planner/milp/_battery_target.py``.
        cost_weights:
            The selector's cost weights.  Only used to report the battery
            target's preference cost (issue #1185); never changes a plan.
        slot_duration_hours:
            Slot width in hours, for the same report.

    Returns:
        Ordered list of :class:`CandidatePlan` objects: ``no_action``,
        ``passive``, and (when scipy is available and the solve succeeds)
        ``milp``.
    """
    candidates: list[CandidatePlan] = []

    # MILP-only mode (issue #897): a validated MILP is the sole active
    # optimisation authority; only the diagnostic/fallback candidates and
    # the MILP itself are generated.

    # 1. No-action — battery completely idle (diagnostic floor).
    no_action = _copy_slots(baseline_slots)
    _clear_all_charge_discharge(no_action)
    candidates.append(CandidatePlan(name=CANDIDATE_NO_ACTION, slots=no_action))

    # 2. Passive — solar charging only, no grid charge/discharge.
    passive = _copy_slots(baseline_slots)
    _apply_passive_solar(passive, now)
    candidates.append(CandidatePlan(name=CANDIDATE_PASSIVE, slots=passive))

    # Baseline / grid-charge-only / solar-only / discharge-only / aggressive /
    # partial-SoC heuristic candidates were retired when MILP-only mode
    # shipped (#483) — the MILP finds the globally optimal solution directly,
    # making the heuristics permanently redundant. Their implementations
    # (`_apply_aggressive_strategy`, `_remove_solar_charge`,
    # `_remove_grid_charge`, `_remove_all_charge`, `_apply_soc_plan`) were
    # removed as dead code in issue #967; the leftover `CANDIDATE_*` name
    # constants and `_SOC_FRACTIONS` (never referenced after #967) were
    # removed as unused in issue #897.

    # 3. MILP — globally-optimal LP solution (requires scipy, falls back gracefully)
    if is_scipy_available():
        # Use the canonical resolve_cycle_cost() — same as engine_core and
        # cost_helpers.py — so the MILP optimises against the same value.
        effective_cycle_cost = resolve_cycle_cost(
            purchase_price=inp.battery_purchase_price,
            usable_kwh=usable_kwh,
            expected_cycles=inp.battery_expected_cycles,
            capacity_loss_pct=inp.battery_capacity_loss_pct,
            user_margin=inp.battery_cycle_cost_per_kwh,
        )

        depreciation_export_floor = calculate_recommended_threshold(
            purchase_price=inp.battery_purchase_price,
            expected_cycles=inp.battery_expected_cycles,
            usable_capacity=usable_kwh,
            capacity_loss_pct=inp.battery_capacity_loss_pct,
        )
        effective_battery_export_floor = max(
            inp.battery_export_min_price,
            depreciation_export_floor,
        )
        forecast_export_reserve_kwh = _forecast_export_reserve_kwh(inp, usable_kwh)

        milp_result = solve_milp_with_battery_target(
            baseline_slots,
            now,
            battery_target=battery_target,
            cost_weights=cost_weights,
            slot_duration_hours=slot_duration_hours,
            current_kwh=current_kwh,
            usable_kwh=usable_kwh,
            max_charge_per_slot=max_charge_per_slot,
            max_discharge_per_slot=max_discharge_per_slot,
            cycle_cost_per_kwh=effective_cycle_cost,
            charge_efficiency_pct=inp.battery_charge_efficiency_pct,
            discharge_efficiency_pct=inp.battery_discharge_efficiency_pct,
            time_discount_rate=inp.time_discount_rate,
            replacement_price_per_kwh=replacement_price_per_kwh,
            min_export_price=inp.export_min_price,
            ev_configs=ev_configs,
            no_export=not inp.excess_export_enabled,
            main_fuse_amps=inp.main_fuse_amps,
            main_fuse_phases=inp.main_fuse_phases,
            max_grid_export_power_kw=inp.max_grid_export_power_kw,
            battery_export_min_price=effective_battery_export_floor,
            battery_export_forecast_reserve_kwh=forecast_export_reserve_kwh,
            excess_export_discharge_buffer_pct=(inp.excess_export_discharge_buffer_pct),
            export_fee_per_kwh=inp.export_fee_per_kwh,
            solver_time_limit_s=inp.planner_solver_time_limit_s,
            load_reserve=cost_weights.load_reserve if cost_weights else None,
            grid_charge_cutoff_kwh=grid_charge_cutoff_kwh(inp, usable_kwh),
            grid_charge_limit_kwh=grid_charge_limit_per_slot_kwh(inp),
            capacity_tariff=cost_weights.capacity_tariff if cost_weights else None,
        )
        log_planner(
            "debug",
            "[gen] MILP solve called  cycle_cost=%.6f  no_export=%s  "
            "excess_export_enabled=%s  min_export_price=%.4f  "
            "battery_export_min_price=%.4f  forecast_export_reserve=%.3fkWh  ev_configs=%d",
            effective_cycle_cost,
            not inp.excess_export_enabled,
            inp.excess_export_enabled,
            inp.export_min_price,
            effective_battery_export_floor,
            forecast_export_reserve_kwh,
            len(ev_configs) if ev_configs else 0,
        )
        if milp_result is not None:
            milp_slots, milp_diag = milp_result
            # A live-slot discharge too small to execute as a full
            # self-consumption slot is cleared before the SoC simulation
            # (issue #1364), and its load moved to the grid (issue #1474).
            apply_executable_discharge_minimum(
                milp_slots,
                now,
                max_discharge_per_slot_kwh=max_discharge_per_slot or 0.0,
                available_kwh=current_kwh,
                discharge_eff=clamp_efficiency(inp.battery_discharge_efficiency_pct),
                export_min_price=inp.export_min_price,
                export_fee_per_kwh=inp.export_fee_per_kwh,
            )
            candidates.append(
                CandidatePlan(
                    name=CANDIDATE_MILP, slots=milp_slots, diagnostics=milp_diag
                )
            )
            log_planner(
                "debug",
                "[gen] MILP candidate added (scipy available and solver succeeded)"
                "  penalty_violations=%s  total_violation=%.4f",
                milp_diag.get("has_violations", False),
                milp_diag.get("total_violation_kwh", 0.0),
            )
        else:
            log_planner(
                "debug",
                "[gen] MILP candidate skipped — solver returned None (infeasible or timeout)",
            )
    else:
        log_planner("debug", "[gen] MILP candidate skipped — scipy not available")

    # Log candidate slot-level recommendations for debugging
    log_planner(
        "debug",
        "[gen] Generated %d candidates: %s",
        len(candidates),
        ", ".join(c.name for c in candidates),
    )
    for cand in candidates:
        charge_slots = [
            s.start.strftime("%d %H:%M")
            for s in cand.slots
            if s.recommendation in _CHARGE_RECS
        ]
        discharge_slots = [
            s.start.strftime("%d %H:%M")
            for s in cand.slots
            if s.recommendation in _DISCHARGE_RECS
        ]
        total_charge = sum(s.batteries_charged_kwh for s in cand.slots)
        log_planner(
            "debug",
            "[gen] %s: charge_slots=%d (%s)  discharge_slots=%d (%s)  "
            "total_charge=%.3f kWh",
            cand.name,
            len(charge_slots),
            ", ".join(charge_slots) if charge_slots else "—",
            len(discharge_slots),
            ", ".join(discharge_slots) if discharge_slots else "—",
            total_charge,
        )

    return candidates
