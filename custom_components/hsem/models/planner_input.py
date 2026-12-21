"""Dataclass for the complete set of inputs required to run the HSEM planner."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, cast

from custom_components.hsem.const import DEFAULT_CONFIG_VALUES
from custom_components.hsem.models.hourly_consumption_average import (
    HourlyConsumptionAverage,
)
from custom_components.hsem.models.load_error_profile import LoadErrorProfile
from custom_components.hsem.models.load_forecast_slot import LoadForecastSlot
from custom_components.hsem.models.price_point import PricePoint
from custom_components.hsem.models.price_profile import PriceProfile
from custom_components.hsem.models.solcast_slot import SolcastSlot


@dataclass
class PlannerInput:
    """Complete set of inputs required to run the HSEM planner.

    All fields are plain Python types with no Home Assistant imports.

    Attributes:
        now_iso:
            ISO-8601 timestamp of the planning moment (e.g.
            ``"2024-06-15T14:00:00+02:00"``).  Must be timezone-aware.
        time_zone:
            IANA name of the Home Assistant time zone (e.g.
            ``"Europe/Copenhagen"``).  The ISO string only carries a fixed
            UTC offset, which has no DST rules; the planner uses this zone
            to build the local-day slot grid, so a DST day gets its real
            23 or 25 hours (issue #1169).  ``None`` (older dumps, hand-built
            inputs) plans in the fixed offset of ``now_iso``.
        interval_minutes:
            Planning slot width in minutes.  Typical values: 15 or 60.
        interval_length_hours:
            How far into the future to generate recommendations.  Together
            with ``interval_minutes`` this determines the total number of
            slots: ``slots = (interval_length_hours * 60) // interval_minutes``.
        battery_soc_pct:
            Current battery state-of-charge as a percentage (0-100).
        battery_rated_capacity_kwh:
            Nameplate capacity of the battery pack in kWh.
        battery_end_of_discharge_soc_pct:
            Minimum allowed SoC during discharge (0-100).
        battery_max_soc_pct:
            Maximum allowed SoC during charging (0-100).  Defaults to 100 %
            (no upper restriction beyond nameplate capacity).
        battery_grid_charge_cutoff_soc_pct:
            SoC at which the inverter stops charging from the grid (0-100).
            PV still charges above it.  ``None`` means no limit (issue #1496).
        battery_max_charge_power_w:
            Maximum charging power in Watts.
        battery_max_grid_charge_power_w:
            Maximum power in Watts when charging from the grid.  ``None``
            means no limit beyond ``battery_max_charge_power_w`` (issue #1500).
        battery_max_discharge_power_w:
            Maximum discharging power in Watts.  ``None`` means unlimited /
            use the inverter default.
        battery_charge_efficiency_pct:
            Charge-side efficiency as a percentage (0-100).  Energy stored in
            the battery equals input energy × (charge_efficiency_pct / 100).
            Defaults to 97 % (3 % charge-side loss).
        battery_discharge_efficiency_pct:
            Discharge-side efficiency as a percentage (0-100).  Energy delivered
            to the house equals battery energy removed × (discharge_efficiency_pct / 100).
            Defaults to 97 % (3 % discharge-side loss).
        battery_purchase_price:
            Purchase price of the battery pack (local currency).  Used for
            depreciation-based threshold calculation.
        battery_expected_cycles:
            Expected total lifetime cycles of the battery.  Used for
            depreciation-based threshold calculation.
        weight_1d:
            Weight (0-100, integer percent) assigned to the 1-day average.
        weight_3d:
            Weight (0-100, integer percent) assigned to the 3-day average.
        weight_7d:
            Weight (0-100, integer percent) assigned to the 7-day average.
        weight_14d:
            Weight (0-100, integer percent) assigned to the 14-day average.
        consumption_averages:
            Per-hour historical averages.  Should cover hours 0-23; missing
            hours default to zero consumption.
        load_forecast_slots:
            House-load forecast per slot from a source that predicts the load
            itself (the ML predictor).  A slot with an entry is planned with
            it as is and the window averages are informational there; a slot
            without one blends the windows (issues #1485, #1490).  Empty
            (default) blends every slot.
        price_points:
            Import / export prices.  Should cover every planned slot; missing
            slots are filled from ``price_profile``, then from the nearest
            earlier day, and only then default to zero.
        price_profile:
            Weekday and time-of-day profile of real prices (issue #1434), or
            ``None``.
        solcast_slots:
            PV production forecast.  Should cover every planned slot; missing
            slots default to zero.
        excess_export_enabled:
            Whether the excess-export feature is active.
        excess_export_discharge_buffer_pct:
            Safety buffer kept in the battery before forced export (0-100).
        battery_forecast_reserve_pct:
            Extra SoC percentage points above the hardware discharge floor that
            intentional battery export must retain immediately after each
            export slot. Ordinary self-consumption may use this reserve.
        battery_target_soc_enabled:
            Opt-in house-battery target SoC by a daily deadline, funded only
            by PV the normal plan would otherwise export (issue #1109).
        battery_target_soc_pct:
            Target absolute SoC in percent (0-100).
        battery_target_soc_time:
            Daily target time as ``HH:MM[:SS]`` local time.
        excess_export_price_threshold:
            Minimum export price required to trigger forced export.
        battery_export_min_price:
            Per-slot hard floor on the export price below which intentional
            battery-to-grid discharge is forbidden (issue #752).  ``0.0``
            (default) disables the guard.  When ``> 0`` and a slot's
            ``export_price`` is strictly below this value, the MILP caps
            the discharge variable so the battery can only serve house
            load (no grid export) for that slot.  Reaching the threshold
            does NOT automatically trigger export — the optimizer still
            decides.  Applies only to intentional battery-to-grid export
            (``force_batteries_discharge``); does not affect normal battery
            self-consumption, PV export, or PV charging of the battery.
        export_min_price:
            Per-slot battery-export floor (issue #767): below this raw
            export price, intentional battery-to-grid discharge is
            forbidden, but PV surplus export is unrestricted. Does NOT
            throttle the inverter connection point — only a negative export
            price does that (see ``export_fee_per_kwh`` below).
        export_fee_per_kwh:
            Retailer margin/balancing-fee cost per kWh exported (issue
            #925). Netted out of the export price everywhere export
            profitability is decided — the applier's physical
            connection-point block, the MILP objective, and the cost
            function — so a raw price that is positive but net-negative
            after fees is correctly treated like a negative price (PV
            surplus gets curtailed instead of exported). Does NOT change
            ``export_min_price``/``battery_export_min_price`` floor
            comparisons, which stay on the raw price. ``0.0`` (default) is
            fully backward compatible.
        months_winter:
            Month numbers (1-12) classified as winter.
        house_power_includes_ev:
            Whether the raw live house meter includes EV charger power. Used
            only to reconcile instantaneous current-slot measurements; it does
            not describe the normalized historical planner baseline.
    """

    # --- temporal context ---
    now_iso: str = "2024-06-15T00:00:00+02:00"
    time_zone: str | None = None
    interval_minutes: int = 60
    interval_length_hours: int = 24

    # --- battery hardware ---
    battery_soc_pct: float = 50.0
    battery_rated_capacity_kwh: float = 10.0
    battery_end_of_discharge_soc_pct: float = 10.0
    battery_max_soc_pct: float = 100.0
    #: Huawei grid charge cutoff SoC (0-100): the inverter stops charging
    #: from the grid at this SoC, PV still charges above it (issue #1496).
    #: ``None``, or a value at or above ``battery_max_soc_pct``, is no limit.
    battery_grid_charge_cutoff_soc_pct: float | None = None
    battery_max_charge_power_w: float = 5000.0
    #: Huawei grid charge maximum power in Watts: the inverter charges from
    #: the grid at no more than this, PV still charges at up to
    #: ``battery_max_charge_power_w`` (issue #1500).  ``None``, or a value at
    #: or above ``battery_max_charge_power_w``, is no limit.
    battery_max_grid_charge_power_w: float | None = None
    battery_max_discharge_power_w: float | None = None
    battery_charge_efficiency_pct: float = 97.0
    battery_discharge_efficiency_pct: float = 97.0
    #: Where the two efficiencies above came from (issue #1431), from
    #: ``utils.planning_efficiency.resolve_planning_efficiency``: source
    #: (``configured`` or ``learned``), reason and numbers.  The planner
    #: copies it to its output and never computes with it.  ``None`` while
    #: ``hsem_batteries_learned_efficiency_enabled`` is off.
    battery_efficiency_basis: dict[str, Any] | None = None

    # --- battery economics ---
    battery_purchase_price: float = 0.0
    battery_expected_cycles: int = 6000
    #: Per-kWh lower limit for the cycle cost, not added to the
    #: auto-calculated one.  The effective cycle cost used by the planner
    #: is returned by ``resolve_cycle_cost()`` in ``utils/misc.py`` — the
    #: single source of truth.  Set to 0.0 for depreciation alone.
    battery_cycle_cost_per_kwh: float = 0.0

    #: Expected battery capacity loss at end-of-life as a percentage (0-100).
    #: LiFePO4 EOL is typically 20 % (80 % retained).  Default 30 % includes
    #: margin for calendar ageing.
    battery_capacity_loss_pct: float = field(
        default_factory=lambda: cast(
            float, DEFAULT_CONFIG_VALUES["hsem_batteries_capacity_loss_pct"]
        )
    )

    # --- consumption weights (must sum to 100) ---
    weight_1d: int = 25
    weight_3d: int = 30
    weight_7d: int = 30
    weight_14d: int = 15

    # --- time-series inputs ---
    consumption_averages: list[HourlyConsumptionAverage] = field(default_factory=list)
    load_forecast_slots: list[LoadForecastSlot] = field(default_factory=list)
    price_points: list[PricePoint] = field(default_factory=list)
    solcast_slots: list[SolcastSlot] = field(default_factory=list)
    #: Weekday and time-of-day profile of real prices, used for a slot with
    #: no published price before the nearest-earlier-day estimate (issue
    #: #1434).  ``None`` or an empty profile keeps the estimate unchanged.
    price_profile: PriceProfile | None = None

    # --- excess export ---
    excess_export_enabled: bool = False
    excess_export_discharge_buffer_pct: float = 10.0
    excess_export_price_threshold: float = 0.10

    #: Extra SoC percentage points above the hardware end-of-discharge limit
    #: protected only from intentional battery-to-grid export. This is not a
    #: global floor: local demand may consume it when the forecast is wrong.
    battery_forecast_reserve_pct: float = 0.0

    # --- house-battery target SoC by deadline (issue #1109) ---
    #: Opt-in; ``False`` (default) keeps plans bit-for-bit unchanged.
    battery_target_soc_enabled: bool = False
    battery_target_soc_pct: float = 100.0
    battery_target_soc_time: str = "17:00:00"

    # --- per-slot hard floor for intentional battery-to-grid export (issue #752) ---
    #: Per-slot hard floor on the export price below which intentional
    #: battery-to-grid discharge is forbidden.  ``0.0`` (default) disables
    #: the guard — fully backward compatible.  When ``> 0`` and a slot's
    #: ``export_price`` is strictly below this floor, the MILP caps
    #: ``ed[t]`` so the battery can only serve house load (no grid export)
    #: for that slot.  The guard applies ONLY to intentional battery-to-grid export (``force_batteries_discharge``); it does NOT restrict
    #: normal battery self-consumption, battery discharge for house load,
    #: direct PV export, or PV charging of the battery.  Above the floor
    #: the optimizer continues to decide freely — reaching the threshold
    #: does NOT automatically trigger export.
    battery_export_min_price: float = 0.0

    # --- grid export control ---
    export_min_price: float = 0.0
    export_fee_per_kwh: float = 0.0

    # --- main fuse / tariff protection ---
    #: Main fuse/breaker rating in amps (0 or None = disabled).  The MILP
    #: optimizer uses this as a soft constraint on total grid import power.
    main_fuse_amps: float | None = None
    #: Electrical phase count (1 or 3).  The MILP optimizer uses this to
    #: compute the correct per-phase grid import power limit.  Single-phase
    #: installations MUST set this to 1 — using 3 on a single-phase install
    #: makes the fuse constraint 3× too permissive.
    main_fuse_phases: int = 3

    # --- grid export power cap (issue #726) ---
    #: Maximum grid export power in kW (0 or None = disabled).  DNO/inverter
    #: export cap for export-limited connections.  The MILP optimizer uses
    #: this as a hard bound on per-slot grid export energy.
    max_grid_export_power_kw: float | None = None

    # --- seasonal / mode config ---
    months_winter: list[int] = field(default_factory=lambda: [1, 2, 3, 4, 10, 11, 12])
    house_power_includes_ev: bool = True

    #: Live solar production power in Watts from the inverter's input power
    #: sensor.  Injected into the current slot's solcast_pv_estimate_kwh so
    #: the MILP and all candidates use measured (not forecast) PV for the
    #: partially-elapsed slot.
    live_solar_production_w: float = 0.0

    #: Whether ``live_solar_production_w`` came from an available live
    #: measurement. ``None`` preserves the legacy direct-caller convention:
    #: positive power is authoritative and the default 0 W means absent. Runtime
    #: coordinator inputs set an explicit boolean, allowing a measured 0 W
    #: (e.g. genuine cloud cover) to remain authoritative (issue #792).
    live_solar_production_available: bool | None = None

    #: Live house consumption power in Watts from the house power meter.
    #: Injected into the current slot's avg_house_consumption_kwh so the
    #: MILP and all candidates use measured (not forecast) load for the
    #: partially-elapsed slot.
    live_house_consumption_w: float = 0.0

    #: Whether ``live_house_consumption_w`` came from an available live
    #: measurement. ``None`` preserves the legacy direct-caller convention:
    #: positive power is authoritative and the default 0 W means absent. Runtime
    #: coordinator inputs set an explicit boolean, allowing a measured 0 W to
    #: remain authoritative.
    live_house_consumption_available: bool | None = None

    # --- time discount for selector score ---
    #: Per-hour exponential discount factor applied to the selector score
    #: (not to total_cost).  A value of 1.0 disables the discount entirely.
    #: Default 0.995 means a saving 48 hours from now is worth ~79% of a
    #: saving right now in the selector's eyes.
    time_discount_rate: float = 0.995

    # --- estimated price tail for the terminal end value (issue #1453) ---
    #: Share (0-1) of the terminal end value ``V`` that comes from profile
    #: prices for the 24 hours after the horizon.  ``0.0`` disables the tail
    #: and keeps ``V`` as it was.  Needs ``price_profile``.
    terminal_price_tail_weight: float = 0.0
    #: End of the last real import price the price sensor has published,
    #: also when that is past the horizon.  The tail is only used when the
    #: horizon ends at or after it, so it never estimates a published price.
    #: ``None`` when unknown or nothing is published.
    price_published_until: datetime | None = None

    # --- pre-peak reserve for load-forecast uncertainty (issue #1361) ---
    #: When True the MILP may hold a reserve at the end of the next expensive
    #: window, sized from ``load_error_profile``.  Off: the plan is unchanged.
    load_reserve_enabled: bool = False
    #: Load forecast error per finished slot.  ``None`` when the reserve is
    #: off or no history exists; the reserve is then not applied.
    load_error_profile: LoadErrorProfile | None = None

    # --- capacity tariff: cost of a higher monthly import peak (issue #1535) ---
    #: When True the planner prices every kW by which a plan raises a calendar
    #: month's grid import peak.  Off: the plan is unchanged.
    capacity_tariff_enabled: bool = False
    #: Tariff per kW of monthly peak and year, in the price currency.  One
    #: month's peak is billed a twelfth of it.  Zero prices nothing.
    capacity_tariff_per_kw_year: float = 0.0
    #: Capacity billed whatever the peak, in kW.  Import up to it is free.
    capacity_tariff_min_billable_kw: float = 0.0
    #: Planned import stays this many kW below the billable peak for free,
    #: as room for load the forecast does not show.
    capacity_tariff_margin_kw: float = 0.0
    #: The running month's grid import peak from the meter, in kW.  ``None``
    #: without a peak sensor or a reading; the month then counts from the
    #: minimum billable capacity.
    capacity_tariff_month_peak_kw: float | None = None

    # --- EV planned load integration — primary EV (optional, disabled by default) ---
    #: When True, the primary EV planned load feature is active.
    ev_planned_load_enabled: bool = False
    ev_planned_load_connected: bool = False
    ev_planned_load_smart_charging_enabled: bool = True
    #: ``None`` when the EV SoC is unavailable/unknown (issue #988). The
    #: planner must treat an unknown SoC as a reason to refuse EV charging
    #: decisions — never as an empty battery.
    ev_planned_load_current_soc_pct: float | None = None
    ev_planned_load_target_soc_pct: float = 80.0
    ev_planned_load_battery_capacity_kwh: float = 0.0
    ev_planned_load_charger_power_kw: float = 0.0
    ev_planned_load_charger_efficiency_pct: float = 100.0
    ev_planned_load_charger_min_power_w: float = 1380.0
    #: Electrical topology of the primary charger (see ``utils/phase_power``).
    ev_planned_load_charger_phase_topology: str = "single_phase"
    ev_planned_load_deadline: datetime | None = None
    #: Whether primary-EV draw remains embedded in the normalized historical
    #: planner baseline after HSEM preprocessing.
    ev_planned_load_base_load_includes_ev: bool = False
    #: When True, the EV may continue charging past its target SoC using
    #: surplus PV that would otherwise be curtailed (e.g. battery full,
    #: negative export prices).
    ev_planned_allow_charge_past_target_soc: bool = False
    #: Confidence multiplier (0.0-1.0) applied to the avoided-future-import
    #: valuation of charge-past-target EV charging (see
    #: ``ev_future_charge_value_per_kwh`` in ``candidate_selector.py``).
    #: Lower values make the EV less competitive against exporting surplus
    #: PV, to account for uncertainty in whether the EV will actually need
    #: the extra energy.
    ev_past_target_confidence_factor: float = 0.9
    #: Permission for the Huawei house battery to discharge while the
    #: primary EV charges (issue #797).  Never creates discharge on its own
    #: — it only lifts the MILP's fail-closed discharge cap for this EV.
    ev_planned_load_force_max_discharge_power: bool = False
    #: Huawei discharge ceiling (W) while the primary EV charges.  Only
    #: meaningful when ``ev_planned_load_force_max_discharge_power`` is True.
    ev_planned_load_max_discharge_power_w: float = 0.0
    #: Percentage of the deadline shortfall budgeted as extra safety margin
    #: above the target SoC, so execution-layer friction doesn't turn an
    #: exact plan into a missed deadline (issue #845).
    ev_planned_load_deadline_safety_margin_pct: float = 0.0

    # --- EV planned load integration — second EV (optional, disabled by default) ---
    #: When True, the second EV planned load feature is active.
    ev_second_planned_load_enabled: bool = False
    ev_second_planned_load_connected: bool = False
    ev_second_planned_load_smart_charging_enabled: bool = True
    #: ``None`` when the second EV's SoC is unavailable/unknown (issue #988).
    ev_second_planned_load_current_soc_pct: float | None = None
    ev_second_planned_load_target_soc_pct: float = 80.0
    ev_second_planned_load_battery_capacity_kwh: float = 0.0
    ev_second_planned_load_charger_power_kw: float = 0.0
    ev_second_planned_load_charger_efficiency_pct: float = 100.0
    ev_second_planned_load_charger_min_power_w: float = 1380.0
    #: Electrical topology of the second charger (see ``utils/phase_power``).
    ev_second_planned_load_charger_phase_topology: str = "single_phase"
    ev_second_planned_load_deadline: datetime | None = None
    #: Whether second-EV draw remains embedded in the normalized historical
    #: planner baseline after HSEM preprocessing.
    ev_second_planned_load_base_load_includes_ev: bool = False
    #: Same as ev_planned_allow_charge_past_target_soc, for the second EV.
    ev_second_allow_charge_past_target_soc: bool = False
    #: Same as ev_past_target_confidence_factor, for the second EV.
    ev_second_past_target_confidence_factor: float = 0.9
    #: Same as ev_planned_load_force_max_discharge_power, for the second EV.
    ev_second_planned_load_force_max_discharge_power: bool = False
    #: Same as ev_planned_load_max_discharge_power_w, for the second EV.
    ev_second_planned_load_max_discharge_power_w: float = 0.0
    #: Same as ev_planned_load_deadline_safety_margin_pct, for the second EV.
    ev_second_planned_load_deadline_safety_margin_pct: float = 0.0

    # --- Current-slot EV charger power hold (issue #957) — the rate held
    # for the current slot from the previous solve's ``PlannerOutput``, fed
    # back in so the engine can tell "still the same current slot" from "a
    # new current slot" without recomputing the rate from the live clock.
    # ``None`` slot_start means nothing is currently held. ---
    ev_held_slot_start: datetime | None = None
    ev_held_power_w: float = 0.0
    #: Same as ev_held_slot_start/ev_held_power_w, for the second EV.
    ev_second_held_slot_start: datetime | None = None
    ev_second_held_power_w: float = 0.0

    # --- planner hysteresis — keep the active plan unless the new plan
    # is materially better (anti-flapping, issue #372). ---
    #: When True, hysteresis is active.  The previous winner's strategy
    #: is kept unless a new candidate improves score by more than the
    #: configured threshold.
    planner_hysteresis_enabled: bool = True
    #: Absolute hysteresis threshold in local currency.  The previous plan
    #: is kept unless the new winner's score is lower (better) by at least
    #: this amount.  0.0 disables the absolute threshold.
    planner_hysteresis_absolute: float = 0.0
    #: Percentage hysteresis threshold.  The previous plan is kept unless
    #: the new winner's score is at least this percentage lower (better).
    #: 0.0 disables the percentage threshold.
    planner_hysteresis_percentage: float = 5.0
    #: Window-level hysteresis — minimum hold time (minutes) before
    #: allowing any recommendation change.  0 disables the feature.
    planner_window_hysteresis_minutes: int = 10
    #: HiGHS time limit for each MILP solve, in seconds (issue #1309).  A
    #: solve that reaches it returns the best plan found so far.
    planner_solver_time_limit_s: float = 2.0
    #: Name of the winning candidate from the previous planner run.
    #: ``None`` on the first run (no active plan to preserve).
    previous_winner_name: str | None = None
    #: Score of the winning candidate from the previous planner run.
    #: 0.0 when there is no previous run.
    previous_winner_score: float = 0.0

    # --- session-aware EV demand (issue #615) ---
    #: Current session charge power for the primary EV in kW, or None when
    #: the EV is not actively charging.  When set, the MILP treats the first
    #: 2 hours of EV slots as certain demand at this power level.
    ev_session_charge_kw: float | None = None
    #: Same as above for the second EV.
    ev_second_session_charge_kw: float | None = None

    # --- solar forecast auto-correction (issue #602) ---
    #: Optional :class:`~custom_components.hsem.utils.solar_corrector.SolarForecastCorrector`
    #: instance for per-hour PV forecast accuracy correction.  When ``None`` the
    #: raw Solcast forecast is used unchanged.
    solar_corrector: Any = field(default=None, repr=False)

    # --- dynamic discharge floor (issue #600) ---
    #: Effective discharge floor SoC percentage computed by
    #: :class:`~custom_components.hsem.utils.dynamic_floor.DynamicDischargeFloor`.
    #: When ``None`` the feature is disabled and the configured minimum is used.
    #: When set, it is the floor in force now.  The battery model keeps its
    #: origin at ``battery_end_of_discharge_soc_pct``; the floor becomes a
    #: per-slot lower bound on stored energy (issue #1188, see
    #: ``planner/discharge_reserve.py``).  Without ``dynamic_floor_profile``
    #: the bound is this value for the whole horizon.
    dynamic_discharge_floor_pct: float | None = None
    #: The floor at the start of every look-ahead slot, as
    #: ``(slot start ISO-8601, floor SoC %)`` pairs matched to planner slots
    #: by UTC instant (issue #1188).  The reserve declines as the bridge to
    #: the next refill gets shorter and is the hardware floor from the refill
    #: slot on.  ``None`` means no profile is known.
    dynamic_floor_profile: list[tuple[str, float]] | None = None
