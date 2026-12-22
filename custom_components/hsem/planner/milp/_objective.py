"""Build the MILP objective vector (cost terms per decision variable).

Extracted from ``solve_milp`` so the orchestrator remains under 30 KB.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

import numpy as np

from custom_components.hsem.planner.cost_helpers import (
    charge_timing_cost,
    charge_timing_rate,
    pv_above_house_load_kwh,
    terminal_discount_factor,
    terminal_soc_value,
)
from custom_components.hsem.utils.units import hours_ahead

if TYPE_CHECKING:
    from custom_components.hsem.models.ev_config import EVConfig
    from custom_components.hsem.models.planned_slot import PlannedSlot

# Resolve source-attribution degeneracy without materially changing economics.
_BATTERY_EXPORT_SOURCE_TIEBREAK = 1e-7

# Resolve otherwise free PV/zero-price deadline allocations toward the
# smallest executable whole-amp energy above the target (issue #797).
_EV_TARGET_ENERGY_TIEBREAK_COST = 1e-7

# When even max-power charging can't reach the margined deadline target
# (EVConfig.deadline_escalated), steepen the deadline penalty so the LP
# treats closing the gap as more urgent than its already-high baseline
# priority (issue #845).
_EV_DEADLINE_ESCALATION_PENALTY_MULTIPLIER = 5.0


def ev_deadline_penalty_per_kwh(ev: EVConfig, p_imp_max: float, m: int) -> float | None:
    """Return the EV's deadline-shortfall cost per kWh, or ``None`` if inactive.

    Penalty per kWh shortfall: proportional to the energy needed, not the full
    capacity, so the MILP prioritises the EV when it needs significant energy
    but does not force a small top-up (e.g. 90% -> 100%) at the expense of a
    critically low house battery.  Shared with the house-battery target
    (issue #1109), whose penalty must stay below every active EV's.

    Args:
        ev: EV configuration.
        p_imp_max: Highest objective import price over the LP horizon.
        m: Number of LP slots (for the escalation check).
    """
    if (
        ev.deadline_slot is None
        or ev.target_kwh <= ev.initial_soc_kwh + 1e-9
        or ev.charge_past_target
    ):
        return None
    energy_needed = ev.effective_deadline_target_kwh - ev.initial_soc_kwh
    penalty = max(p_imp_max, 0.1) * max(energy_needed, 1.0) * 10.0
    if ev.deadline_escalated(m):
        penalty *= _EV_DEADLINE_ESCALATION_PENALTY_MULTIPLIER
    return penalty


def _build_objective(
    slots: list[PlannedSlot],
    future_idx: list[int],
    now: datetime,
    m: int,
    n_vars: int,
    ec_off: int,
    ed_off: int,
    gi_off: int,
    ge_off: int,
    battery_export_off: int,
    m_off: int,
    s_max_off: int,
    s_min_off: int,
    gi_pen_off: int,
    ev_var_offsets: list[int],
    ev_pen_offsets: list[int],
    active_evs: list[EVConfig],
    p_imp_obj: np.ndarray,  # type: ignore[name-defined]
    p_exp: np.ndarray,  # type: ignore[name-defined]
    p_soc: float,
    cycle_cost_per_kwh: float,
    charge_eff: float,
    time_discount_rate: float,
    replacement_price_per_kwh: float | None,
    fuse_active: bool,
    usable_kwh: float = 0.0,
    max_charge_per_slot: float = 0.0,
    current_kwh: float = 0.0,
    pv_avail: np.ndarray | None = None,  # type: ignore[name-defined]
    base_load: np.ndarray | None = None,  # type: ignore[name-defined]
    export_fee_per_kwh: float = 0.0,
) -> np.ndarray:  # type: ignore[name-defined]
    """Build the linear objective vector for the MILP.

    Args:
        export_fee_per_kwh: Retailer margin/balancing fee per kWh exported
            (issue #925). Netted out of ``p_exp`` for the export-revenue
            term below, so the LP itself prefers
            curtailment (``curt[t]``, zero objective cost) over an export
            whose net revenue is negative — without any new hard
            constraint. Does not affect ``p_exp`` used elsewhere (e.g. the
            battery-export floor mask), only this function's own economics.

    Returns:
        Numpy array ``c_obj`` of length ``n_vars``.
    """
    import numpy as np

    c_obj = np.zeros(n_vars)

    # Net export price for this objective's own economics only (issue #925).
    # The battery-export floor mask (computed upstream in sanitize_prices)
    # intentionally stays on the raw price — only economic terms here use
    # the fee-adjusted value.
    p_exp_net = p_exp - export_fee_per_kwh if export_fee_per_kwh > 1e-9 else p_exp

    # Terminal-SoC term (issue #1138): one end value V on net stored energy,
    # weighed by the time discount of the horizon end, the point in time it
    # values (issue #1542).  The weight is the same for every slot.
    # ec/ed are DC-side and soc[t] = soc[0] + Σ(ec − ed), so the objective
    # gains −V × (E_end − E_0): a cycle inside the horizon that leaves the
    # end energy unchanged nets to zero and is decided on cash and cycle
    # cost alone.  Per-slot premiums (#638/#655, #694, #592) did not cancel
    # across a cycle (issue #1118).  Shared with score_plan via
    # terminal_soc_value so the selector scores what the LP optimised.
    end_weight = terminal_discount_factor(slots, now, time_discount_rate)
    terminal_charge_coef = end_weight * terminal_soc_value(
        1.0, 0.0, replacement_price_per_kwh
    )
    terminal_discharge_coef = end_weight * terminal_soc_value(
        0.0, 1.0, replacement_price_per_kwh
    )

    p_imp_max = float(np.max(p_imp_obj)) if m > 0 else 0.1
    use_discount = time_discount_rate < 1.0 - 1e-9

    # Charge-timing term (issue #1420): cancels the discount's preference for
    # exporting PV now and charging from forecast PV later.  Only in slots
    # with PV above the house load, so a grid charge is not taxed (issue
    # #1439).  Shared with score_plan via charge_timing_cost.
    timing_rate = charge_timing_rate(
        cycle_cost_per_kwh, float(np.max(p_exp_net)) if m > 0 else 0.0
    )

    for t in range(m):
        discount = 1.0
        slot = slots[future_idx[t]]
        if use_discount:
            # Compute hours from now for this slot's midpoint
            slot_mid = slot.start + (slot.end - slot.start) / 2
            ha = hours_ahead(now, slot_mid)
            discount = time_discount_rate**ha

        # Conversion losses are already physical in the site balance:
        # charging draws ec/charge_eff AC and discharging delivers
        # ed*discharge_eff AC. The gi/ge money coefficients therefore price
        # those losses exactly once; no separate ec/ed loss coefficient applies.
        # Cycle cost through auxiliary variable m[t] (= max(ec, ed))
        c_obj[m_off + t] = cycle_cost_per_kwh * discount
        c_obj[gi_off + t] = p_imp_obj[t] * discount  # grid import cost
        c_obj[ge_off + t] = -p_exp_net[t] * discount  # export revenue (negative = gain)
        c_obj[battery_export_off + t] = _BATTERY_EXPORT_SOURCE_TIEBREAK
        # pv[t] has zero objective cost
        # curt[t] has zero objective cost (curtailment is free)

        c_obj[ec_off + t] += terminal_charge_coef
        c_obj[ec_off + t] += charge_timing_cost(
            1.0, timing_rate, discount, pv_above_house_load_kwh(slot)
        )
        c_obj[ed_off + t] += terminal_discharge_coef

        # Penalty costs: high enough that penalties are zero when SoC is
        # within bounds, but absorb violations when the initial SoC is
        # outside [0, usable_kwh] (e.g., overcharged battery).
        c_obj[s_max_off + t] = p_soc * discount
        c_obj[s_min_off + t] = p_soc * discount

    # --- EV deadline penalty (undiscounted — deadline is a hard commitment) ---
    # Must be high enough that the MILP always prefers meeting the target
    # when it is physically possible within the available slots.
    for ev_idx, ev in enumerate(active_evs):
        ev_penalty_cost = ev_deadline_penalty_per_kwh(ev, p_imp_max, m)
        if ev_penalty_cost is not None:
            # No direct per-kWh benefit is placed on ev_c[t] (issue #797):
            # the slack penalty alone already prices meeting the deadline at
            # ev_penalty_cost per kWh shortfall, which is almost always far
            # above any real p_imp[t], so the LP already prefers charging
            # over paying the penalty without an additional coefficient.
            # Charging still pays its own real grid/PV opportunity cost.  A
            # tiny per-kWh tiebreak cost nudges the LP toward the smallest
            # executable (whole-amp) energy that clears the target-cap
            # constraint, rather than leaving it indifferent among
            # cost-equivalent solutions above the target.
            c_obj[ev_pen_offsets[ev_idx]] = ev_penalty_cost

            ev_off = ev_var_offsets[ev_idx]
            # Non-None whenever a penalty is returned; ``or 0`` narrows the type.
            d = max(0, min(ev.deadline_slot or 0, m - 1))
            for t in range(d + 1):
                c_obj[ev_off + t] += _EV_TARGET_ENERGY_TIEBREAK_COST

    # --- EV charge-past-target benefit ---
    # When an EV is already at its user-configured target SoC but
    # charge_past_target is enabled, EV charging is valued at
    # ev.future_value_per_kwh — the avoided cost of importing that same
    # energy later (see ev_future_charge_value_per_kwh in
    # candidate_selector.py), so it competes fairly against export revenue
    # (p_exp) and house battery charging on real currency terms.
    #
    # When no future price data is available (future_value_per_kwh is
    # None), fall back to a tiny fixed tiebreaker benefit (0.0001 per kWh
    # AC) so surplus PV still prefers the EV over being wastefully
    # curtailed/exported at near-zero or negative prices.
    #
    # Battery-first priority (issue #775): the house battery must take its
    # share of a slot's PV surplus BEFORE a charge-past-target EV absorbs
    # any.  The EV's avoided-future-import value is a *speculative* benefit
    # (it assumes the EV will need that energy later), whereas the battery's
    # charge credit is a *concrete* one (the battery has a scheduled
    # discharge window).  Without a guard, the speculative EV value can
    # outrank the battery's charge credit and divert surplus the battery
    # needs — the EV and battery then oscillate for the same surplus across
    # replans.  To enforce battery-first, the EV's per-kWh benefit is capped
    # at the battery's charge-side cost (the magnitude of the battery's
    # charge credit, ``abs(c_obj[ec_off + t])``) whenever the battery has
    # headroom to absorb surplus.  This makes the battery weakly preferred
    # for the first ``max_charge_per_slot`` kWh of surplus (its absorption
    # limit); once the battery is saturated, the EV's full value applies to
    # the remaining surplus.  The shared surplus budget is enforced by the
    # battery-first constraint in ``_constraints.py``.
    _charge_eff_frac = charge_eff
    for ev_idx, ev in enumerate(active_evs):
        if ev.charge_past_target:
            ev_off = ev_var_offsets[ev_idx]
            ev_value = (
                ev.future_value_per_kwh
                if ev.future_value_per_kwh is not None
                else 0.0001
            )
            for t in range(m):
                discount = 1.0
                if use_discount:
                    slot = slots[future_idx[t]]
                    slot_mid = slot.start + (slot.end - slot.start) / 2
                    ha = hours_ahead(now, slot_mid)
                    discount = time_discount_rate**ha
                # Battery-first cap (issue #775): the EV's benefit is capped
                # at the battery's charge credit ONLY when the battery can
                # absorb the full slot surplus.  The battery's per-slot
                # absorption is ``min(max_charge_per_slot, usable_kwh -
                # current_kwh)``.  When that is >= the slot's PV surplus, the
                # battery takes it all and the EV should get nothing — so the
                # EV's (speculative) benefit is capped at the battery's
                # (concrete) charge credit.  When the battery cannot absorb
                # the full surplus (e.g. a tiny battery, or the battery is
                # nearly full), the EV keeps its full benefit for the
                # remainder the battery cannot take.
                slot_surplus = 0.0
                if pv_avail is not None and base_load is not None:
                    slot_surplus = max(float(pv_avail[t]) - float(base_load[t]), 0.0)
                battery_absorption = min(
                    max_charge_per_slot, max(usable_kwh - current_kwh, 0.0)
                )
                battery_takes_all = battery_absorption >= slot_surplus - 1e-9
                # Not in reservation mode (issue #1015): the EV is then already
                # confined to PV the no-past-target plan left unused, so the
                # battery has had its pick and this cap would only price that
                # leftover below export.
                if (
                    battery_takes_all
                    and slot_surplus > 1e-9
                    and ev.past_target_reserved_ac_kwh is None
                ):
                    # Magnitude of the battery's charge credit at this slot
                    # (c_obj[ec] is negative = a credit).  Capping the EV
                    # benefit at this value makes the battery weakly
                    # preferred for the surplus it can absorb.
                    #
                    # The cap must account for the AC-side efficiency
                    # difference between the battery and the EV.  The LP
                    # compares AC-side costs: the battery consumes
                    # ``1/charge_eff`` AC per 1 DC stored, while the EV
                    # consumes ``1/charger_eff`` AC per 1 DC.  When
                    # ``charge_eff < charger_eff`` (the common case), the
                    # battery's AC cost is higher, so equal coefficients
                    # still favour the EV.  Subtracting the efficiency
                    # difference (``p_imp_obj[t] * (1/charge_eff -
                    # 1/charger_eff)``) from the cap ensures the battery is
                    # weakly preferred for the surplus it can absorb.
                    battery_credit = abs(c_obj[ec_off + t])
                    eff_adj = p_imp_obj[t] * (
                        1.0 / _charge_eff_frac - 1.0 / ev.charger_efficiency
                    )
                    ev_value_t = min(ev_value, max(battery_credit - eff_adj, 0.0))
                else:
                    ev_value_t = ev_value
                # Negative coefficient = reduces objective = benefit.
                c_obj[ev_off + t] -= (ev_value_t / ev.charger_efficiency) * discount

    # --- Fuse penalty cost (same magnitude as SOC penalties) ---
    # P_fuse = max(p_imp) * 100 — high enough that the solver only exceeds
    # the fuse limit when physically unavoidable.
    if fuse_active:
        p_fuse = max(p_imp_max, 0.1) * 100.0
        for t in range(m):
            discount = 1.0
            if use_discount:
                slot = slots[future_idx[t]]
                slot_mid = slot.start + (slot.end - slot.start) / 2
                ha = hours_ahead(now, slot_mid)
                discount = time_discount_rate**ha
            c_obj[gi_pen_off + t] = p_fuse * discount

    return c_obj
