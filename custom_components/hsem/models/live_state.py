"""Pure-Python dataclass representing a live snapshot of all HA entity states.

This module captures everything that :func:`state_collector.async_collect_live_state`
reads from Home Assistant at the start of each update cycle.  The dataclass carries
**no** Home Assistant imports and can be constructed freely in unit tests.

All numeric fields default to ``None`` rather than ``0.0`` so that callers can
distinguish "entity unavailable" from "entity reported zero".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from custom_components.hsem.utils.conversion import convert_to_float, convert_to_int
from custom_components.hsem.utils.degraded_mode import (
    DegradedMode,
    classify_degraded_mode,
)
from custom_components.hsem.utils.misc import (
    combined_discharge_limit_w,
    resolve_max_discharge_power,
)

if TYPE_CHECKING:
    from custom_components.hsem.utils.phase_power import PhaseReading


@dataclass
class EVLiveState:
    """Live state snapshot for a single EV charger.

    Captures the charger's current operating state (charging status, power,
    SoC, connection state) and user-configured limits such as target SoC
    and maximum discharge power.
    """

    is_charging: bool = False
    """True when the charger reports an active charging session."""

    power_w: float | None = None
    """Current charging power in Watts, or None if unavailable."""

    soc_pct: float | None = None
    """Vehicle battery state-of-charge as a percentage, or None if unavailable."""

    soc_target_pct: float | None = None
    """Target SoC configured by the user, or None if unavailable."""

    effective_soc_pct: float | None = None
    """Reported SoC plus bounded delivered-energy credit, or None when inactive."""

    delivered_energy_credit_kwh: float = 0.0
    """Measured battery energy not yet reflected in reported SoC."""

    is_connected: bool | None = None
    """True when a vehicle is physically plugged in, or None if unknown."""

    force_max_discharge_power: bool = False
    """True when the charger is configured to force max discharge power."""

    max_discharge_power_w: int = 0
    """Maximum configured discharge power in Watts."""


@dataclass
class TouPeriodsState:
    """Live state of the Huawei TOU charging/discharging periods entity.

    Captures the raw TOU period string from the inverter and the parsed
    list of period entries used by the planner.
    """

    raw_state: str | None = None
    """String state of the TOU entity (e.g. ``"active"``)."""

    periods: list[Any] = field(default_factory=list)
    """List of period dicts extracted from the entity attributes (Period 1…10)."""


@dataclass
class LiveState:
    """Complete live snapshot of every HA entity read during one update cycle.

    Populated by :func:`~custom_sensors.state_collector.async_collect_live_state`.
    All HA I/O is isolated to that function; this dataclass is a plain carrier.

    Attributes:
        missing_entities: True when one or more required entities were absent or
            returned an unparseable value.
        missing_entities_list: Human-readable list of which entities were missing.
        degraded_reasons: Causes that put the cycle in ``Degraded`` mode while
            every required entity is readable (issue #1434).
        force_working_mode: Resolved entity_id of the force-mode select, or None.
        force_working_mode_state: Current value of the force-mode select
            (``"auto"`` when not overriding).

        ev: Live state for the primary EV charger.
        ev_second: Live state for the secondary EV charger.

        house_consumption_power_w: Instantaneous house load in Watts.
        solar_production_power_w: Instantaneous PV production in Watts.
        net_consumption_w: Computed net consumption (house − solar − EV if separate).
        net_consumption_with_ev_w: Net consumption including EV draw.
        grid_phase_readings: Live per-phase grid readings ``(a, b, c)``,
            power or current (issues #831, #1119); any element is ``None``
            when unavailable or in a unit HSEM cannot interpret.
        grid_phase_voltage_v: Live per-phase voltage ``(a, b, c)`` in volts;
            any element is ``None`` when unconfigured or unavailable.

        huawei_batteries_working_mode: Working mode string (e.g. ``"TimeOfUse"``).
        huawei_batteries_soc_pct: Battery state-of-charge in percent.
        huawei_batteries_end_of_discharge_soc_pct: Configured minimum SoC.
        huawei_batteries_charging_cutoff_capacity_pct: Max SoC during charging (general cutoff).
        huawei_batteries_grid_charge_cutoff_soc_pct: Grid charge cutoff SoC.
        huawei_batteries_max_charge_power_w: Commanded maximum charging power
            in Watts (the number entity's state).
        huawei_batteries_max_charge_power_limit_w: Highest charging power the
            number entity accepts, in Watts (its ``max`` attribute); the
            rated reference for the top-up charge power (issue #1364).
        huawei_batteries_max_discharge_power_w: Commanded maximum discharging
            power in Watts (the number entity's state).
        huawei_batteries_max_discharge_power_limit_w: Highest discharging power
            the number entity accepts, in Watts (its ``max`` attribute).
        huawei_batteries_2_max_discharge_power_w: Commanded maximum discharging
            power of the second stack's number entity (issue #1521).
        huawei_batteries_2_max_discharge_power_limit_w: ``max`` attribute of
            the second stack's discharging-power number entity.
        huawei_batteries_2_max_discharge_power_configured: Whether a second
            stack's discharging-power number entity is configured.
        huawei_batteries_grid_charge_max_power_w: Live grid-charge maximum-power
            ceiling in Watts (issue #831), or ``None`` if unconfigured.
        huawei_batteries_grid_charge_setting_w: The user's grid-charge
            maximum power in Watts, for the planner (issue #1500).  ``None``
            while phase-aware charging is on, because HSEM writes the entity
            then, and when the entity is unconfigured or unreadable.
        huawei_batteries_charge_discharge_power_w: Live signed battery
            charge/discharge power in Watts (issue #831); positive = charging.
        battery_temperature_c: Battery (BMS) temperature in °C (issue #1513),
            or ``None`` when unconfigured or unreadable.
        huawei_batteries_rated_capacity_wh: Nameplate capacity in Watt-hours.
        huawei_batteries_excess_pv_use_in_tou: Current excess PV use mode string.
        huawei_inverter_active_power_control: Active power control state string.

        tou_periods: TOU period entity state.

        import_electricity_price: Current spot import price (currency/kWh).
        export_electricity_price: Current spot export price (currency/kWh).
        import_electricity_price_available: True when the import price sensor
            returned an authoritative reading (not a 0.0 fallback).
        export_electricity_price_available: True when the export price sensor
            returned an authoritative reading (not a 0.0 fallback).

        # Derived battery capacities (computed by state_collector)
        battery_usable_capacity_kwh: Usable kWh (rated minus reserve).
        battery_current_capacity_kwh: Currently available kWh above discharge floor.
        battery_rated_capacity_min_kwh: Reserve kWh that must not be discharged.
    """

    # Validation
    missing_entities: bool = False
    missing_entities_list: list[str] = field(default_factory=list)
    # Causes that degrade the cycle without a missing entity, e.g. a price
    # sensor outage planned from held and stored prices (issue #1434).
    degraded_reasons: list[str] = field(default_factory=list)

    # Degraded-mode health state — computed lazily via the property below.
    # Stored as a plain field so it can be overridden in unit tests.
    _degraded_mode: DegradedMode | None = field(default=None, repr=False)

    # Force working mode
    force_working_mode: str | None = None
    force_working_mode_state: str = "auto"

    # EV chargers
    ev: EVLiveState = field(default_factory=EVLiveState)
    ev_second: EVLiveState = field(default_factory=EVLiveState)

    # Power readings
    house_consumption_power_w: float | None = None
    solar_production_power_w: float = 0.0
    net_consumption_w: float = 0.0
    net_consumption_with_ev_w: float = 0.0

    #: Live per-phase grid readings ``(phase_a, phase_b, phase_c)``, each a
    #: power (W) or current (A) reading (issues #831, #1119).  Any element is
    #: ``None`` when its entity is unconfigured, its reading is
    #: unavailable/invalid, or its unit is missing or unrecognised — both
    #: live fuse checks fail closed rather than guessing a missing phase.
    grid_phase_readings: tuple[
        PhaseReading | None, PhaseReading | None, PhaseReading | None
    ] = (None, None, None)

    #: Live per-phase voltage in volts (issue #1119), used to turn power into
    #: current.  ``None`` falls back to the 230 V nominal.
    grid_phase_voltage_v: tuple[float | None, float | None, float | None] = (
        None,
        None,
        None,
    )

    # Huawei Solar battery state
    huawei_batteries_working_mode: str | None = None
    huawei_batteries_soc_pct: float | None = None
    huawei_batteries_end_of_discharge_soc_pct: float = 5.0
    huawei_batteries_charging_cutoff_capacity_pct: float | None = None
    huawei_batteries_grid_charge_cutoff_soc_pct: float | None = None
    huawei_batteries_max_charge_power_w: float | None = None
    huawei_batteries_max_charge_power_limit_w: float | None = None
    huawei_batteries_max_discharge_power_w: float | None = None
    #: ``max`` attribute of the discharging-power number entity in Watts
    #: (issue #1291), or ``None`` when unavailable.  A capability, unlike the
    #: state above, which is the value HSEM last commanded.
    huawei_batteries_max_discharge_power_limit_w: float | None = None
    #: The second stack's discharging-power number entity (issue #1521).
    huawei_batteries_2_max_discharge_power_w: float | None = None
    huawei_batteries_2_max_discharge_power_limit_w: float | None = None
    huawei_batteries_2_max_discharge_power_configured: bool = False
    #: Live Huawei grid-charge maximum-power ceiling in Watts (issue #831),
    #: or ``None`` when unconfigured/unavailable.
    huawei_batteries_grid_charge_max_power_w: float | None = None
    huawei_batteries_grid_charge_setting_w: float | None = None
    #: Live signed battery charge/discharge power in Watts (issue #831).
    #: Positive = charging, negative = discharging.  ``None`` when
    #: unconfigured/unavailable — the phase-aware charging limiter fails
    #: closed rather than assuming the battery is idle.
    huawei_batteries_charge_discharge_power_w: float | None = None
    battery_temperature_c: float | None = None
    huawei_batteries_rated_capacity_wh: float | None = None
    huawei_batteries_excess_pv_use_in_tou: str | None = None
    huawei_batteries_forcible_charge_state: str | None = None
    huawei_inverter_active_power_control: str | None = None

    # BMS-reported remaining energy (kWh).  Populated by state_collector
    # from the inverter or computed from SoC × rated capacity as a fallback.
    # Used by CapacityLearner for auto-detecting the true usable capacity.
    bms_kwh_remaining: float | None = None

    # TOU periods
    tou_periods: TouPeriodsState = field(default_factory=TouPeriodsState)

    # Cumulative energy meter readings (kWh) for daily plan-vs-actual tracking.
    # These are the raw cumulative meter values read from HA energy entities.
    grid_import_energy_kwh: float | None = None
    grid_export_energy_kwh: float | None = None
    pv_energy_kwh: float | None = None

    # Electricity prices
    import_electricity_price: float = 0.0
    export_electricity_price: float = 0.0
    import_electricity_price_available: bool = False
    export_electricity_price_available: bool = False

    # Derived battery capacities (set by state_collector after computing them)
    battery_usable_capacity_kwh: float = 0.0
    battery_current_capacity_kwh: float = 0.0
    battery_rated_capacity_min_kwh: float = 0.0

    # EV planned load live state — primary EV
    ev_planned_load_connected: bool = False
    ev_planned_load_smart_charging_enabled: bool = True
    #: ``None`` when the SoC entity is unavailable/unknown — never fabricate
    #: 0 %, which the planner would read as an empty battery (issue #988).
    ev_planned_load_current_soc_pct: float | None = None
    ev_planned_load_target_soc_pct: float = 80.0
    ev_planned_load_deadline: Any = (
        None  # datetime | None, typed as Any to avoid import
    )
    # EV planned load live state — second EV
    ev_second_planned_load_connected: bool = False
    ev_second_planned_load_smart_charging_enabled: bool = True
    #: ``None`` when the SoC entity is unavailable/unknown (issue #988).
    ev_second_planned_load_current_soc_pct: float | None = None
    ev_second_planned_load_target_soc_pct: float = 80.0
    ev_second_planned_load_deadline: Any = None  # datetime | None

    @property
    def huawei_batteries_max_discharge_power_total_limit_w(self) -> float | None:
        """Return the highest total discharging power the entities accept.

        The first entity's ``max`` without a second entity; with one, the sum
        of both maxima, or ``None`` when either is unknown (issue #1521).
        """
        return combined_discharge_limit_w(
            self.huawei_batteries_max_discharge_power_limit_w,
            self.huawei_batteries_2_max_discharge_power_limit_w,
            second_configured=self.huawei_batteries_2_max_discharge_power_configured,
        )

    @property
    def rated_max_discharge_power_w(self) -> int:
        """Return the highest discharge power the battery can be commanded to.

        The rated-capacity table value bounded by the discharging-power
        entities' ``max`` (issue #1291), in Watts.  A capability, never the
        commanded value.
        """
        rated_wh = convert_to_int(self.huawei_batteries_rated_capacity_wh)
        return resolve_max_discharge_power(
            rated_wh if rated_wh is not None else 0,
            self.huawei_batteries_max_discharge_power_total_limit_w,
        )

    @property
    def is_forced_mode(self) -> bool:
        """Return True when a manual working mode override is active."""
        return self.force_working_mode_state != "auto"

    @property
    def any_ev_charging(self) -> bool:
        """Return True if at least one EV charger reports an active session."""
        return self.ev.is_charging or self.ev_second.is_charging

    def ev_planning_soc_pct(self, *, is_second: bool) -> float | None:
        """Return the EV SoC that planning and EV overrides act on.

        The bounded delivered-energy-credited SoC wins over the raw reported
        value, so a vehicle API that updates SoC far less often than charger
        power does not stall HSEM's view of progress (issue #789). An unknown
        SoC stays ``None`` — never a fabricated 0 % (issue #988).

        Args:
            is_second: ``True`` for the second EV, ``False`` for the primary.

        Returns:
            The SoC in percent, or ``None`` when neither value is known.
        """
        ev = self.ev_second if is_second else self.ev
        soc = convert_to_float(ev.effective_soc_pct)
        if soc is not None:
            return soc
        return convert_to_float(
            self.ev_second_planned_load_current_soc_pct
            if is_second
            else self.ev_planned_load_current_soc_pct
        )

    @property
    def degraded_mode(self) -> DegradedMode:
        """Return the current health-state classification.

        The result is computed from ``missing_entities`` and
        ``missing_entities_list`` on first access and cached until
        :meth:`add_missing_entity` is called again (which invalidates the
        cache so the next read re-classifies).
        """
        if self._degraded_mode is None:
            self._degraded_mode = classify_degraded_mode(
                self.missing_entities,
                self.missing_entities_list,
                self.degraded_reasons,
            )
        return self._degraded_mode

    def add_missing_entity(self, label: str) -> None:
        """Mark an entity as missing and record its label.

        Invalidates the cached :attr:`degraded_mode` so the next access
        re-classifies with the updated entity list.
        """
        self.missing_entities = True
        self.missing_entities_list.append(label)
        self._degraded_mode = None  # invalidate cached classification

    def add_degraded_reason(self, reason: str) -> None:
        """Record a cause that degrades this cycle without blocking the planner.

        Unlike :meth:`add_missing_entity` this does not set
        ``missing_entities``, so the planner still runs.  Invalidates the
        cached :attr:`degraded_mode`.
        """
        self.degraded_reasons.append(reason)
        self._degraded_mode = None
