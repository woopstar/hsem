"""Recommendation resolver for HSEMWorkingModeSensor.

Single responsibility: apply post-planner adjustments to the **current**
time-slot recommendation based on real-time state that the planner engine
cannot observe (e.g. live EV charging status, remaining battery versus
upcoming scheduled discharge windows).

It also builds the recommendation a forced working mode executes
(:func:`build_forced_recommendation`): the planner does not run while a mode
is forced, so there is no planned slot to apply (issue #1551).

This module is purely decisional — no I/O, no hardware writes.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import datetime

from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.charge_power_limit import planned_grid_charge_power_w
from custom_components.hsem.utils.conversion import convert_to_float
from custom_components.hsem.utils.datetime_utils import slot_contains
from custom_components.hsem.utils.logger import HSEM_LOGGER
from custom_components.hsem.utils.recommendations import (
    DISCHARGE_RECS,
    USER_SELECTABLE_RECS,
    Recommendations,
)
from custom_components.hsem.utils.units import (
    fuse_max_energy_per_slot_kwh,
    slot_duration_hours,
)


def _fmt_live_w(power_w: float | None) -> str:
    """Format a live power reading for log lines (``None`` → ``n/a``)."""
    if power_w is None:
        return "n/a"
    return f"{int(power_w)}W"


def resolve_current_recommendation(
    rec: HourlyRecommendation,
    live: LiveState,
    cfg: SensorConfig,
) -> None:
    """Adjust the current-interval recommendation based on live runtime state.

    The planner engine produces recommendations using static forecasts and
    cannot know, for example, whether a car just plugged in.  This function
    applies the final layer of real-time overrides in priority order:

    1. **Negative import price** → force export, but only when exporting is
       itself economically viable and permitted by the user's configuration.
    2. **Grid charge active** → grid charging takes priority over EV smart charge.
    3. **EV actively charging** → switch to EV smart charging mode.

    The recommendation is modified **in-place** on ``rec``.

    Args:
        rec: The :class:`HourlyRecommendation` for the current time slot.
        live: Live state snapshot at call time.
        cfg: Current sensor configuration (excess-export toggle and export
            price floors).
    """
    if rec is None:
        return

    original_recommendation = rec.recommendation

    # 1. Negative import price → force export.
    #
    # A negative import price alone does not make exporting profitable — the
    # export price can be negative too (issue #732).  Only override when the
    # user has opted into excess battery export AND the live export price is
    # authoritative AND non-negative AND at/above the configured floor
    # (the higher of the general and battery-specific export minimums).
    import_price = convert_to_float(live.import_electricity_price)
    export_price = convert_to_float(live.export_electricity_price)
    export_floor = max(
        cfg.export_electricity_min_price, cfg.batteries_export_min_price, 0.0
    )
    export_is_profitable = (
        live.export_electricity_price_available
        and export_price is not None
        and export_price >= export_floor
    )

    if import_price is not None and import_price < 0:
        if cfg.batteries_enable_excess_export and export_is_profitable:
            rec.recommendation = Recommendations.ForceExport.value
            HSEM_LOGGER.debug(
                "[resolver] negative import price (%.4f) with profitable export "
                "(%.4f >= floor %.4f) → overriding %s to force_export",
                import_price,
                export_price,
                export_floor,
                original_recommendation,
            )
            return
        HSEM_LOGGER.debug(
            "[resolver] negative import price (%.4f) but export not viable "
            "(excess_export_enabled=%s export_price=%s export_available=%s "
            "floor=%.4f) → not forcing export",
            import_price,
            cfg.batteries_enable_excess_export,
            export_price,
            live.export_electricity_price_available,
            export_floor,
        )

    # 2. Grid charging in progress → preserve, do not override
    if rec.recommendation == Recommendations.BatteriesChargeGrid.value:
        HSEM_LOGGER.debug(
            "[resolver] batteries_charge_grid active → keeping recommendation unchanged"
        )
        return

    # 3. Any EV is actively charging AND the planner allocated EV load for
    #    this slot → override with EV smart charging.
    #
    # The planner's ``ev_charger_calculated_power`` is HSEM's *command* to the
    # charger, not a reflection of what the charger is doing.  If the planner
    # set it to 0, that means "stop charging" (e.g. target SoC reached, no
    # surplus PV, expensive grid power).  In that case we must NOT override
    # the recommendation to ``ev_smart_charging`` — the planner's original
    # recommendation (e.g. ``batteries_wait_mode``) should stand.
    #
    # We only override when the planner actually allocated EV load for this
    # slot (``ev_charger_calculated_power > 0`` or ``ev_total_planned_load_kwh > 0``).
    planner_allocated_ev = (
        rec.ev_charger_calculated_power > 1e-9
        or rec.ev_second_charger_calculated_power > 1e-9
        or rec.ev_total_planned_load_kwh > 1e-9
    )
    ev_actively_charging = live.ev.is_charging or live.ev_second.is_charging

    if ev_actively_charging and planner_allocated_ev:
        rec.recommendation = Recommendations.EVSmartCharging.value
        HSEM_LOGGER.debug(
            "[resolver] EV actively charging + planner_allocated_ev=True "
            "(planned_ev_power=%dW planned_ev2_power=%dW ev_total_load=%.3fkWh "
            "live_ev_power=%s live_ev2_power=%s) "
            "→ overriding %s to ev_smart_charging",
            rec.ev_charger_calculated_power,
            rec.ev_second_charger_calculated_power,
            rec.ev_total_planned_load_kwh,
            _fmt_live_w(live.ev.power_w),
            _fmt_live_w(live.ev_second.power_w),
            original_recommendation,
        )
        return

    if ev_actively_charging and not planner_allocated_ev:
        HSEM_LOGGER.debug(
            "[resolver] EV actively charging but planner_allocated_ev=False "
            "(planned_ev_power=%dW planned_ev2_power=%dW ev_total_load=%.3fkWh "
            "live_ev_power=%s live_ev2_power=%s) "
            "→ keeping original recommendation %s",
            rec.ev_charger_calculated_power,
            rec.ev_second_charger_calculated_power,
            rec.ev_total_planned_load_kwh,
            _fmt_live_w(live.ev.power_w),
            _fmt_live_w(live.ev_second.power_w),
            original_recommendation,
        )


def _forced_grid_charge_kwh(
    cfg: SensorConfig,
    live: LiveState,
    slot_hours: float,
) -> float:
    """Return the energy a forced grid charge may take in one slot, in kWh.

    The power the planner plans grid charging with before temperature — the
    lower of the maximum charging power and the user's grid charge maximum
    power — bounded by what the main fuse leaves above the live house load.
    The planner bounds a planned charge by the same fuse limit, against the
    forecast load.

    Args:
        cfg: Current sensor configuration.
        live: Live state snapshot.
        slot_hours: Length of the live slot in hours.
    """
    charge_kwh = planned_grid_charge_power_w(cfg, live) / 1000.0 * slot_hours
    fuse_kwh = fuse_max_energy_per_slot_kwh(
        float(cfg.main_fuse_amps), cfg.main_fuse_phases, slot_hours
    )
    if fuse_kwh <= 0.0:
        return charge_kwh
    house_w = live.house_consumption_power_w
    house_kwh = (
        max(house_w, 0.0) / 1000.0 * slot_hours
        if house_w is not None and math.isfinite(house_w)
        else 0.0
    )
    return min(charge_kwh, max(fuse_kwh - house_kwh, 0.0))


def build_forced_recommendation(
    recommendations: list[HourlyRecommendation],
    live: LiveState,
    cfg: SensorConfig,
    now: datetime,
) -> HourlyRecommendation | None:
    """Return the recommendation a forced working mode executes right now.

    While ``select.hsem_force_working_mode`` is not ``auto`` the planner does
    not run, so the coordinator publishes no current-slot recommendation and
    the applier had nothing to write: the forced mode changed the published
    state and nothing else (issue #1551).  This builds that recommendation
    from the live slot instead.

    The applier sizes its writes from a slot's planned energy, so the forced
    slot carries the energy its label stands for, at full rate:

    - ``batteries_charge_grid`` charges at :func:`_forced_grid_charge_kwh`.
      The phase limiter still caps it to the live per-phase headroom, and
      the inverter stops at its grid charge cut-off SoC.
    - The discharge labels discharge at the rated maximum.  Only the
      discharge cap of ``batteries_discharge_mode`` and
      ``batteries_discharge_window_mode`` reads it, and only while an EV is
      active: the cap is then the planned rate bounded by that EV's own
      permission and ceiling.
    - Every other label carries no battery energy, which the applier
      executes as a hold.

    ``force_batteries_discharge`` with nothing left above the discharge floor
    is executed as ``batteries_wait_mode``: the planner relabels such a slot
    the same way, and a forcible discharge the inverter ends at once cannot
    be verified.

    The result is a copy; the published slot is left untouched.

    Args:
        recommendations: The published slots of this cycle.
        live: Live state snapshot.
        cfg: Current sensor configuration.
        now: Current time (timezone-aware).

    Returns:
        The slot to execute, or ``None`` when no mode is forced, the forced
        value is not a mode a user can select, or no slot contains *now*.
    """
    forced = str(live.force_working_mode_state).strip().lower()
    if forced not in USER_SELECTABLE_RECS:
        return None
    current = next(
        (rec for rec in recommendations if slot_contains(rec.start, rec.end, now)),
        None,
    )
    if current is None:
        return None

    if (
        forced == Recommendations.ForceBatteriesDischarge.value
        and live.battery_current_capacity_kwh <= 1e-9
    ):
        forced = Recommendations.BatteriesWaitMode.value

    hours = slot_duration_hours(current.start, current.end)
    charged_kwh = 0.0
    discharged_kwh = 0.0
    if forced == Recommendations.BatteriesChargeGrid.value:
        charged_kwh = _forced_grid_charge_kwh(cfg, live, hours)
    elif forced in DISCHARGE_RECS:
        discharged_kwh = live.rated_max_discharge_power_w / 1000.0 * hours
    return replace(
        current,
        recommendation=forced,
        batteries_charged_kwh=charged_kwh,
        batteries_discharged_kwh=discharged_kwh,
        grid_export_kwh=0.0,
    )
