"""Pure data-mapping functions extracted from :mod:`coordinator`.

Responsibility
--------------
Build typed dataclass instances (``PlannerInput``, ``HourlyRecommendation``, …)
from raw coordinator state.  **No HA runtime dependencies** — all functions
here accept plain Python values and return plain dataclasses, making them
independently unit-testable.

Usage
-----
These functions are called by :class:`HSEMDataUpdateCoordinator` during the
update cycle.
"""

from __future__ import annotations

import math
from datetime import datetime

from custom_components.hsem.models.energy_tracker import EnergyTracker
from custom_components.hsem.models.forecast_coverage import ForecastCoverage
from custom_components.hsem.models.hourly_consumption_average import (
    HourlyConsumptionAverage,
)
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.load_error_profile import LoadErrorProfile
from custom_components.hsem.models.load_forecast_slot import build_load_forecast_slots
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.price_point import PricePoint
from custom_components.hsem.models.price_profile import PriceProfile
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.models.solcast_slot import SolcastSlot
from custom_components.hsem.planner.terminal_tail import TERMINAL_TAIL_WEIGHT
from custom_components.hsem.utils.capacity_learner import CapacityLearner
from custom_components.hsem.utils.conversion import convert_to_float, convert_to_int
from custom_components.hsem.utils.datetime_utils import (
    now as hsem_now,
    physical_slot_grid,
    slot_position,
)
from custom_components.hsem.utils.efficiency_learner import EfficiencyLearner
from custom_components.hsem.utils.ev_accounting import normalized_baseline_includes_ev
from custom_components.hsem.utils.live_power import LivePowerEstimate
from custom_components.hsem.utils.misc import (
    calculate_recommended_threshold,
    resolve_max_discharge_power,
    solver_time_limit_s,
)
from custom_components.hsem.utils.planning_efficiency import (
    resolve_planning_efficiency,
)
from custom_components.hsem.utils.soc_bounds import finite_or


def _resolve_max_charge_power_w(cfg: SensorConfig, live: LiveState) -> float:
    """Return the charging power the planner may schedule, in watts.

    While the top-up charge power scaling is on (issue #1364) HSEM owns the
    commanded ``maximum_charging_power`` and writes slot-sized values to it,
    so the planner must plan against the entity's ``max`` attribute — the
    hardware capability — or a scaled write would become the next cycle's
    ceiling (the discharge-side lesson of issue #592).  With the scaling off
    the commanded value is the user's setting and is honoured as before.

    Args:
        cfg: Current sensor configuration.
        live: Live state snapshot.

    Returns:
        The planning limit in watts, defaulting to 5000 when nothing is known.
    """
    if float(cfg.batteries_topup_min_power_pct or 0.0) > 0.0:
        limit = convert_to_float(live.huawei_batteries_max_charge_power_limit_w)
        if limit is not None and limit > 0.0:
            return limit
    return convert_to_float(live.huawei_batteries_max_charge_power_w) or 5000.0


def _resolve_max_discharge_power_w(live: LiveState) -> float | None:
    """Return the battery's physical max discharge power for the planner.

    The planner input must reflect the battery's *capability*, not the
    currently commanded value of the ``maximum_discharging_power`` number
    entity.  The applier writes that entity in two situations:

    - the rated-capacity maximum (normal operation), and
    - the EV discharge cap (issue #592) — a much smaller value (e.g. ~321 W)
      that protects the battery from feeding an actively charging EV.

    Reading the entity back while the EV cap is active feeds the capped
    value into the planner as the horizon-wide discharge limit — the
    classic feedback loop observed in the beta7 logs where every slot was
    limited to ``discharge=0.073 kWh`` (321 W × 15 min) and the battery
    could never cover evening house load.  Beta8 narrowed the substitution
    to ``any_ev_charging`` cycles only, but a single EV-status flicker let
    the capped value slip through on an off-schedule run.

    The physical capability is therefore **always** derived from the rated
    capacity (same formula the applier uses for the uncapped write) — never
    from the live entity read-back.  The read-back is a *commanded* value,
    not a capability: besides the EV cap, a brief EV-status flicker (boolean
    sensor bouncing off for one cycle) would otherwise let a still-capped
    entity poison an off-schedule planner run (observed in beta8: one
    irregular cycle planned the whole horizon at ``max_discharge/slot
    =0.010`` after the EV boolean dropped out for a single poll).

    The number entity's ``max`` attribute is a capability too: the highest
    value the hardware accepts.  It bounds the rated-capacity value, so the
    planner never plans more discharge than the applier can command
    (issue #1291).  Only the attribute is used for this, never the state.

    Args:
        live: Live state snapshot.

    Returns:
        Max discharge power in Watts, or ``None`` when the rated capacity
        is unavailable.
    """
    rated_wh = convert_to_int(live.huawei_batteries_rated_capacity_wh)
    if rated_wh is not None and rated_wh > 0:
        return float(
            resolve_max_discharge_power(
                rated_wh, live.huawei_batteries_max_discharge_power_limit_w
            )
        )
    # Degraded fallback: no rated capacity known — use the live read-back.
    return convert_to_float(live.huawei_batteries_max_discharge_power_w) or None


def _resolve_live_solar_measurement(
    cfg: SensorConfig,
    live: LiveState,
) -> tuple[float, bool]:
    """Return live solar power and whether that reading is authoritative."""
    value = convert_to_float(live.solar_production_power_w)
    missing = any(
        "solar_production_power" in item for item in live.missing_entities_list
    )
    available = (
        bool(cfg.solar_production_power)
        and value is not None
        and math.isfinite(value)
        and value >= 0.0
        and not missing
    )
    return (float(value) if value is not None and available else 0.0), available


def _resolve_live_house_measurement(
    cfg: SensorConfig,
    live: LiveState,
) -> tuple[float, bool]:
    """Return live house power and whether that reading is authoritative."""
    value = convert_to_float(live.house_consumption_power_w)
    missing = any(
        "house_consumption_power" in item for item in live.missing_entities_list
    )
    available = (
        bool(cfg.house_consumption_power)
        and value is not None
        and math.isfinite(value)
        and value >= 0.0
        and not missing
    )
    return (float(value) if value is not None and available else 0.0), available


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def _build_solcast_slots(
    pv_by_day_hour: dict[tuple[int, int], list[tuple[int, float]]],
    *,
    has_gap: bool = False,
) -> list[SolcastSlot]:
    """Build the planner's PV forecast entries from the populated slots.

    The populator leaves the source's average power (kW) on every slot it
    covers.  An hourly source therefore leaves one value on all slots of an
    hour, and a finer source (half-hourly ``detailedForecast``, or a
    15-minute forecast) leaves different ones.

    - When every hour's slots agree, one hour-granular entry per
      ``(day_offset, hour)`` is emitted, as before issue #1191.
    - When any hour's slots differ, the source is finer than an hour and one
      entry per slot is emitted with its ``slot_in_day``, so the planner sees
      the forecast at the source's resolution.
    - With *has_gap* one entry per slot is emitted as well (issue #1196).
      Hour-granular entries that all lie on day 0 are read by the planner as
      "the same forecast every day", so a forecast that is missing for
      tomorrow would be planned with today's values and not reported.
      Per-slot entries are matched by ``(day_offset, slot_in_day)``: a slot
      without one is planned with zero PV and recorded as missing.  The
      energy of the covered slots is the same either way.

    Args:
        pv_by_day_hour: ``(slot_in_day, average kW)`` of every slot that has
            PV data, grouped by ``(day_offset, hour)`` in chronological order.
        has_gap: Whether the PV source left any slot of the horizon
            uncovered.

    Returns:
        The ``SolcastSlot`` entries for :class:`PlannerInput`.
    """
    sub_hourly = any(
        max(value for _, value in slots) - min(value for _, value in slots) > 1e-9
        for slots in pv_by_day_hour.values()
    )
    if sub_hourly or has_gap:
        return [
            SolcastSlot(
                hour=hour,
                pv_estimate=round(value, 3),
                day_offset=day_offset,
                slot_in_day=slot_in_day,
            )
            for (day_offset, hour), slots in pv_by_day_hour.items()
            for slot_in_day, value in slots
        ]
    # fsum keeps the mean of identical values exact, so an hourly source gives
    # the planner the same number as its first slot did.
    return [
        SolcastSlot(
            hour=hour,
            pv_estimate=round(math.fsum(value for _, value in slots) / len(slots), 3),
            day_offset=day_offset,
        )
        for (day_offset, hour), slots in pv_by_day_hour.items()
    ]


def build_planner_input(
    *,
    cfg: SensorConfig,
    live: LiveState,
    hourly_recommendations: list[HourlyRecommendation],
    previous_winner_name: str | None,
    previous_winner_score: float,
    ev_session_kw: dict[str, float] | None = None,
    capacity_learner: CapacityLearner | None = None,
    dynamic_discharge_floor_pct: float | None = None,
    live_power_estimate: LivePowerEstimate | None = None,
    ev_held_slot_start: datetime | None = None,
    ev_held_power_w: float = 0.0,
    ev_second_held_slot_start: datetime | None = None,
    ev_second_held_power_w: float = 0.0,
    forecast_coverage: ForecastCoverage | None = None,
    price_profile: PriceProfile | None = None,
    load_error_profile: LoadErrorProfile | None = None,
    efficiency_learner: EfficiencyLearner | None = None,
    energy_tracker: EnergyTracker | None = None,
    direct_load_forecast: bool = False,
) -> PlannerInput:
    """Assemble a :class:`PlannerInput` from the coordinator's current pipeline state.

    Args:
        cfg: Current sensor configuration.
        live: Live HA entity state snapshot.
        hourly_recommendations: Recommendation slots generated by
            :func:`generate_recommendation_intervals`.
        previous_winner_name: Winning candidate name from the previous
            planner run, or ``None`` for the first run.
        previous_winner_score: Score of the winning candidate from the
            previous planner run.
        forecast_coverage: Which slots the price and PV sources covered, from
            the populator (issue #1196).  A slot without a price pair gets no
            ``PricePoint`` and a slot without PV data no PV entry, so the
            planner estimates the price, plans the PV as zero and reports
            both gaps.  ``None`` treats every slot as covered.
        price_profile: Weekday and time-of-day profile of real prices from
            the price history, used by the planner for slots without a
            published price (issue #1434).
        load_error_profile: Load forecast error per finished slot, for the
            pre-peak reserve (issue #1361).  ``None`` while that is off.
        efficiency_learner: Source of the measured round-trip efficiency,
            read only while the user has turned that on (issue #1431).
        energy_tracker: Source of the AC-side monthly round trip, which
            goes before the learner's battery-side one.
        direct_load_forecast: The slots' load is the ML forecast, which the
            planner uses per slot, not the window blend (issues #1485, #1490).

    Returns:
        A fully populated :class:`PlannerInput` ready for the planner engine.
    """
    now = hsem_now()
    efficiency = resolve_planning_efficiency(
        cfg, efficiency_learner, now, energy_tracker
    )

    # Dedup key is (day_offset, hour) so that tomorrow's slots are kept
    # separately from today's even when they share the same wall-clock hour.
    seen_day_hours: set[tuple[int, int]] = set()
    consumption_averages: list[HourlyConsumptionAverage] = []
    price_points: list[PricePoint] = []
    # Every slot's (slot_in_day, PV value) per (day_offset, hour), in
    # first-seen order.
    pv_by_day_hour: dict[tuple[int, int], list[tuple[int, float]]] = {}
    pv_has_gap = False

    # slots_per_hour is used to up-scale per-slot consumption averages to
    # hourly totals for the planner engine.  Prices and Solcast PV are now
    # stored at face value by the populator (no divide/multiply round-trip),
    # so slots_per_hour is only needed for the consumption averages below.
    slots_per_hour = 60.0 / cfg.recommendation_interval_minutes

    # Midnight of the planning day — used to compute per-slot day_offset.
    planning_midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)

    for rec in hourly_recommendations:
        h = rec.start.hour
        # Compute day_offset: number of whole calendar days between
        # planning midnight and this slot's date.  This preserves the
        # distinction between today's hour-3 and tomorrow's hour-3 for
        # multi-day planning horizons (e.g. 48 h or 72 h).
        #
        # Prices are per-slot: 15-min price data must survive to the planner
        # as distinct quarter-hourly points (issue #720).  slot_in_day counts
        # real steps since local midnight, so both occurrences of the DST
        # fall-back hour keep their own price (issue #1160).  Consumption
        # averages are hour-granular and stay deduplicated below.  Solcast PV
        # is collected per slot and emitted by _build_solcast_slots: per hour
        # for an hourly source, per slot for a finer one (issue #1191).
        day_offset, slot_in_day = slot_position(
            rec.start, planning_midnight, int(cfg.recommendation_interval_minutes)
        )
        # Prices are stored at face value by the populator (no scaling).  A
        # slot no source covered still reads 0.0 there; it is left out, so the
        # planner estimates its price and reports the gap (issue #1196).
        # In a price sensor outage a slot with one side only keeps that side
        # and the planner estimates the other (issue #1434).
        has_import = has_export = (
            forecast_coverage is None or forecast_coverage.has_price(rec.start)
        )
        if forecast_coverage is not None and forecast_coverage.single_sided_prices:
            has_import = forecast_coverage.has_import_price(rec.start)
            has_export = forecast_coverage.has_export_price(rec.start)
        if has_import or has_export:
            price_points.append(
                PricePoint(
                    hour=h,
                    import_price=round(rec.import_price, 5) if has_import else None,
                    export_price=round(rec.export_price, 5) if has_export else None,
                    day_offset=day_offset,
                    slot_in_day=slot_in_day,
                )
            )

        day_hour_key = (day_offset, h)
        if forecast_coverage is None or forecast_coverage.has_pv(rec.start):
            pv_by_day_hour.setdefault(day_hour_key, []).append(
                (slot_in_day, rec.solcast_pv_estimate_kwh)
            )
        else:
            pv_has_gap = True
        if day_hour_key in seen_day_hours:
            continue
        seen_day_hours.add(day_hour_key)

        consumption_averages.append(
            HourlyConsumptionAverage(
                hour=h,
                avg_1d=round(rec.avg_house_consumption_1d_kwh * slots_per_hour, 3),
                avg_3d=round(rec.avg_house_consumption_3d_kwh * slots_per_hour, 3),
                avg_7d=round(rec.avg_house_consumption_7d_kwh * slots_per_hour, 3),
                avg_14d=round(rec.avg_house_consumption_14d_kwh * slots_per_hour, 3),
                day_offset=day_offset,
            )
        )

    solcast_slots = _build_solcast_slots(pv_by_day_hour, has_gap=pv_has_gap)

    _cycles = convert_to_int(cfg.batteries_expected_cycles)
    _w1d = convert_to_int(cfg.house_consumption_energy_weight_1d)
    _w3d = convert_to_int(cfg.house_consumption_energy_weight_3d)
    _w7d = convert_to_int(cfg.house_consumption_energy_weight_7d)
    _w14d = convert_to_int(cfg.house_consumption_energy_weight_14d)

    # Delivered-energy-credited SoC, else the raw reported value (issue #789).
    ev_soc_pct = live.ev_planning_soc_pct(is_second=False)
    ev_second_soc_pct = live.ev_planning_soc_pct(is_second=True)

    live_solar_w, live_solar_available = _resolve_live_solar_measurement(cfg, live)
    live_house_w, live_house_available = _resolve_live_house_measurement(cfg, live)
    # The rolling median window (issue #797) is a strictly better estimate
    # than the single boundary sample above when it has enough fresh
    # evidence — a short appliance spike or cloud edge cannot invert it.
    # Each channel is overridden independently; an unavailable channel
    # keeps the single-sample fallback rather than losing that channel's
    # planner authority entirely.
    if live_power_estimate is not None:
        if live_power_estimate.house_power_w is not None:
            live_house_w = live_power_estimate.house_power_w
            live_house_available = True
        if live_power_estimate.solar_power_w is not None:
            live_solar_w = live_power_estimate.solar_power_w
            live_solar_available = True

    excess_export_buffer_pct = convert_to_float(
        cfg.batteries_excess_export_discharge_buffer
    )
    forecast_reserve_pct = convert_to_float(cfg.batteries_forecast_reserve_pct)
    battery_soc_pct = convert_to_float(live.huawei_batteries_soc_pct)
    battery_end_of_discharge_soc_pct = convert_to_float(
        live.huawei_batteries_end_of_discharge_soc_pct
    )

    return PlannerInput(
        now_iso=now.isoformat(),
        time_zone=getattr(now.tzinfo, "key", None),
        interval_minutes=cfg.recommendation_interval_minutes,
        interval_length_hours=cfg.recommendation_interval_length,
        battery_soc_pct=battery_soc_pct if battery_soc_pct is not None else 50.0,
        battery_rated_capacity_kwh=(
            convert_to_float(live.huawei_batteries_rated_capacity_wh) or 0.0
        )
        / 1000.0,
        battery_end_of_discharge_soc_pct=(
            battery_end_of_discharge_soc_pct
            if battery_end_of_discharge_soc_pct is not None
            else 5.0
        ),
        battery_max_soc_pct=convert_to_float(
            live.huawei_batteries_charging_cutoff_capacity_pct
        )
        or 100.0,
        battery_grid_charge_cutoff_soc_pct=(
            live.huawei_batteries_grid_charge_cutoff_soc_pct
        ),
        battery_max_charge_power_w=_resolve_max_charge_power_w(cfg, live),
        battery_max_discharge_power_w=_resolve_max_discharge_power_w(live),
        battery_charge_efficiency_pct=efficiency.charge_pct,
        battery_discharge_efficiency_pct=efficiency.discharge_pct,
        battery_efficiency_basis=efficiency.basis,
        battery_purchase_price=convert_to_float(cfg.batteries_purchase_price) or 0.0,
        battery_expected_cycles=_cycles if _cycles is not None else 6000,
        battery_cycle_cost_per_kwh=convert_to_float(cfg.batteries_cycle_cost) or 0.0,
        battery_capacity_loss_pct=cfg.batteries_capacity_loss_pct,
        weight_1d=_w1d if _w1d is not None else 25,
        weight_3d=_w3d if _w3d is not None else 30,
        weight_7d=_w7d if _w7d is not None else 30,
        weight_14d=_w14d if _w14d is not None else 15,
        consumption_averages=consumption_averages,
        load_forecast_slots=build_load_forecast_slots(
            hourly_recommendations,
            planning_midnight,
            cfg.recommendation_interval_minutes,
        )
        if direct_load_forecast
        else [],
        price_points=price_points,
        price_profile=price_profile,
        load_reserve_enabled=cfg.load_reserve_enabled is True,
        load_error_profile=load_error_profile,
        price_published_until=(
            forecast_coverage.import_published_until if forecast_coverage else None
        ),
        solcast_slots=solcast_slots,
        excess_export_enabled=bool(cfg.batteries_enable_excess_export),
        excess_export_discharge_buffer_pct=(
            excess_export_buffer_pct if excess_export_buffer_pct is not None else 10.0
        ),
        excess_export_price_threshold=calculate_recommended_threshold(
            purchase_price=convert_to_float(cfg.batteries_purchase_price) or 0.0,
            expected_cycles=_cycles if _cycles is not None else 6000,
            usable_capacity=(
                capacity_learner.learned_capacity_kwh
                if capacity_learner is not None
                and capacity_learner.learned_capacity_kwh is not None
                else live.battery_usable_capacity_kwh
            ),
        ),
        # Per-slot hard floor for intentional battery-to-grid export (issue #752).
        battery_export_min_price=(
            convert_to_float(cfg.batteries_export_min_price) or 0.0
        ),
        battery_forecast_reserve_pct=(
            forecast_reserve_pct if forecast_reserve_pct is not None else 0.0
        ),
        battery_target_soc_enabled=bool(cfg.batteries_target_soc_enabled),
        battery_target_soc_pct=finite_or(cfg.batteries_target_soc_pct, 100.0),
        battery_target_soc_time=str(cfg.batteries_target_soc_time),
        export_min_price=convert_to_float(cfg.export_electricity_min_price) or 0.0,
        export_fee_per_kwh=convert_to_float(cfg.export_fee_per_kwh) or 0.0,
        main_fuse_amps=(float(cfg.main_fuse_amps) if cfg.main_fuse_amps > 0 else None),
        main_fuse_phases=cfg.main_fuse_phases,
        max_grid_export_power_kw=(
            float(cfg.max_grid_export_power_kw)
            if cfg.max_grid_export_power_kw > 0
            else None
        ),
        months_winter=list(cfg.months_winter or []),
        house_power_includes_ev=bool(cfg.house_power_includes_ev_charger_power),
        live_solar_production_w=live_solar_w,
        live_solar_production_available=live_solar_available,
        live_house_consumption_w=live_house_w,
        live_house_consumption_available=live_house_available,
        # EV planned load
        ev_planned_load_enabled=bool(cfg.ev_planned_load_enabled),
        ev_planned_load_connected=bool(live.ev_planned_load_connected),
        ev_planned_load_smart_charging_enabled=bool(
            live.ev_planned_load_smart_charging_enabled
        ),
        ev_planned_load_current_soc_pct=ev_soc_pct,
        ev_planned_load_target_soc_pct=convert_to_float(
            live.ev_planned_load_target_soc_pct
        )
        or 80.0,
        ev_planned_load_battery_capacity_kwh=convert_to_float(
            cfg.ev_planned_load_battery_capacity_kwh
        )
        or 0.0,
        ev_planned_load_charger_power_kw=convert_to_float(
            cfg.ev_planned_load_charger_power_kw
        )
        or 0.0,
        ev_planned_load_charger_efficiency_pct=convert_to_float(
            cfg.ev_planned_load_charger_efficiency_pct
        )
        or 100.0,
        ev_planned_load_charger_min_power_w=convert_to_float(
            cfg.ev_planned_load_charger_min_power_w
        )
        or 1380.0,
        ev_planned_load_deadline=live.ev_planned_load_deadline,
        ev_planned_load_base_load_includes_ev=normalized_baseline_includes_ev(
            raw_house_meter_includes_ev=bool(cfg.house_power_includes_ev_charger_power),
            ev_power_entity=cfg.ev.power_entity,
        ),
        ev_planned_load_charger_phase_topology=(
            cfg.ev_planned_load_charger_phase_topology
        ),
        ev_planned_allow_charge_past_target_soc=bool(
            cfg.ev.allow_charge_past_target_soc
        ),
        ev_past_target_confidence_factor=convert_to_float(
            cfg.ev.past_target_confidence_factor
        )
        or 0.9,
        ev_planned_load_force_max_discharge_power=bool(
            cfg.ev.force_max_discharge_power
        ),
        ev_planned_load_max_discharge_power_w=convert_to_float(
            cfg.ev.max_discharge_power
        )
        or 0.0,
        ev_planned_load_deadline_safety_margin_pct=convert_to_float(
            cfg.ev_planned_load_deadline_safety_margin_pct
        )
        or 0.0,
        # Second EV planned load
        ev_second_planned_load_enabled=bool(cfg.ev_second_planned_load_enabled),
        ev_second_planned_load_connected=bool(live.ev_second_planned_load_connected),
        ev_second_planned_load_smart_charging_enabled=bool(
            live.ev_second_planned_load_smart_charging_enabled
        ),
        ev_second_planned_load_current_soc_pct=ev_second_soc_pct,
        ev_second_planned_load_target_soc_pct=convert_to_float(
            live.ev_second_planned_load_target_soc_pct
        )
        or 80.0,
        ev_second_planned_load_battery_capacity_kwh=convert_to_float(
            cfg.ev_second_planned_load_battery_capacity_kwh
        )
        or 0.0,
        ev_second_planned_load_charger_power_kw=convert_to_float(
            cfg.ev_second_planned_load_charger_power_kw
        )
        or 0.0,
        ev_second_planned_load_charger_efficiency_pct=convert_to_float(
            cfg.ev_second_planned_load_charger_efficiency_pct
        )
        or 100.0,
        ev_second_planned_load_charger_min_power_w=convert_to_float(
            cfg.ev_second_planned_load_charger_min_power_w
        )
        or 1380.0,
        ev_second_planned_load_deadline=live.ev_second_planned_load_deadline,
        ev_second_planned_load_base_load_includes_ev=normalized_baseline_includes_ev(
            raw_house_meter_includes_ev=bool(cfg.house_power_includes_ev_charger_power),
            ev_power_entity=cfg.ev_second.power_entity,
        ),
        ev_second_planned_load_charger_phase_topology=(
            cfg.ev_second_planned_load_charger_phase_topology
        ),
        ev_second_allow_charge_past_target_soc=bool(
            cfg.ev_second.allow_charge_past_target_soc
        ),
        ev_second_past_target_confidence_factor=convert_to_float(
            cfg.ev_second.past_target_confidence_factor
        )
        or 0.9,
        ev_second_planned_load_force_max_discharge_power=bool(
            cfg.ev_second.force_max_discharge_power
        ),
        ev_second_planned_load_max_discharge_power_w=convert_to_float(
            cfg.ev_second.max_discharge_power
        )
        or 0.0,
        ev_second_planned_load_deadline_safety_margin_pct=convert_to_float(
            cfg.ev_second_planned_load_deadline_safety_margin_pct
        )
        or 0.0,
        time_discount_rate=0.995,
        # Planner hysteresis (issue #372)
        planner_hysteresis_enabled=bool(cfg.planner_hysteresis_enabled),
        planner_hysteresis_absolute=(
            convert_to_float(cfg.planner_hysteresis_absolute) or 0.0
        ),
        planner_hysteresis_percentage=(
            convert_to_float(cfg.planner_hysteresis_percentage) or 0.0
        ),
        planner_solver_time_limit_s=solver_time_limit_s(
            cfg.planner_solver_time_limit_s
        ),
        terminal_price_tail_weight=(
            TERMINAL_TAIL_WEIGHT if cfg.terminal_price_tail_enabled is True else 0.0
        ),
        previous_winner_name=previous_winner_name,
        previous_winner_score=previous_winner_score,
        ev_session_charge_kw=(ev_session_kw.get("ev") if ev_session_kw else None),
        ev_second_session_charge_kw=(
            ev_session_kw.get("ev_second") if ev_session_kw else None
        ),
        dynamic_discharge_floor_pct=dynamic_discharge_floor_pct,
        ev_held_slot_start=ev_held_slot_start,
        ev_held_power_w=ev_held_power_w,
        ev_second_held_slot_start=ev_second_held_slot_start,
        ev_second_held_power_w=ev_second_held_power_w,
    )


def generate_recommendation_intervals(
    interval_minutes: int, total_hours: int
) -> list[HourlyRecommendation]:
    """Generate empty recommendation slots from midnight for ``total_hours`` hours.

    ``total_hours`` is local wall-clock time, so a DST day yields 23 or 25
    real hours of slots (see
    :func:`~custom_components.hsem.utils.datetime_utils.physical_slot_grid`).

    Args:
        interval_minutes: Width of each slot in minutes.
        total_hours: Planning horizon in local wall-clock hours.

    Returns:
        A list of :class:`HourlyRecommendation` objects with all numeric
        fields initialised to ``0.0``.
    """
    intervals = []
    # Same physical grid as the planner's TimeSeriesIndex (issue #1160), so
    # recommendation and planner slots match 1:1 by UTC instant on DST days.
    for t_start, t_end in physical_slot_grid(hsem_now(), interval_minutes, total_hours):
        intervals.append(
            HourlyRecommendation(
                avg_house_consumption_kwh=0.0,
                avg_house_consumption_1d_kwh=0.0,
                avg_house_consumption_3d_kwh=0.0,
                avg_house_consumption_7d_kwh=0.0,
                avg_house_consumption_14d_kwh=0.0,
                batteries_charged_kwh=0.0,
                batteries_discharged_kwh=0.0,
                end=t_end,
                estimated_battery_capacity_kwh=0.0,
                estimated_battery_soc_pct=0,
                estimated_cost_currency=0.0,
                estimated_net_consumption_kwh=0.0,
                ev_planned_load_kwh=0.0,
                export_price=0.0,
                grid_export_kwh=0.0,
                grid_import_kwh=0.0,
                import_price=0.0,
                recommendation=None,
                solcast_pv_estimate_kwh=0.0,
                start=t_start,
            )
        )
    return intervals
