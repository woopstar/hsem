"""Replay a recorded day with other planner settings (issue #1530).

Some planner settings have no obvious right value for a given home.  This
module answers, for one completed day, "what would the day have cost with the
other value?".

For each value of each setting in :data:`SETTINGS` the day is replayed through
the real planner: at every recorded planner cycle (one per clock hour) the
planner input HSEM built then is planned again from the start of the hour,
with the setting forced to the value and the battery the replay has left, and
the plan's slots are executed against the load the meters recorded
(``planner/replay_execution.py``).  A replay that ends the day with other
stored energy than another is not cheaper for that reason alone: each
replay is scored as its *regret*, its cost above the perfect-foresight oracle
that ends the day with the same stored energy
(``planner/hindsight_scoring.py``).  Regrets of the same day are comparable,
and only their difference is meaningful.

What the replay cannot see:

- The planner is run once per recorded hour, HSEM replans every cycle.  All
  values of a setting are replayed the same way, so this cancels to first
  order.
- The solar forecast correction and everything else learned at run time is
  left out of a recorded input, and floors and learned values that depend on
  the battery's real course stay as they were recorded.
- EV charging is taken as it happened: only the battery is replayed.
- The MILP runs under the recorded solver time limit, so two replays of the
  same day can differ slightly.

Pure functions with no Home Assistant imports: the coordinator runs
:func:`replay_day` in the executor.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from custom_components.hsem.models.performance_record import (
    REASON_INSUFFICIENT_COVERAGE,
    REASON_ORACLE_UNSOLVED,
    REASON_SCIPY_UNAVAILABLE,
    PerformanceSlot,
)
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.planner._scipy_probe import is_scipy_available
from custom_components.hsem.planner.engine_core import run_planner
from custom_components.hsem.planner.hindsight_oracle import grid_cost
from custom_components.hsem.planner.hindsight_scoring import (
    RealizedWindow,
    SiteLimits,
    realized_window,
)
from custom_components.hsem.planner.replay_execution import (
    Decision,
    execute_decision,
)
from custom_components.hsem.planner.terminal_tail import TERMINAL_TAIL_WEIGHT
from custom_components.hsem.utils.datetime_utils import slot_key, utc_key
from custom_components.hsem.utils.performance_scoring import (
    meter_contradiction,
    realized_slots,
    unexplained_energy_kwh,
    usable_slots,
)
from custom_components.hsem.utils.planner_input_codec import planner_input_from_json

#: The two values of an on/off setting, as published and stored.
VALUE_OFF = "off"
VALUE_ON = "on"

#: Why a day has no comparison: fewer than :data:`MIN_CYCLE_COVERAGE` of its
#: hours have a recorded planner cycle.
REASON_INSUFFICIENT_CYCLES = "insufficient_cycles"
#: Why a day has no comparison: the run ran out of time before two values of
#: any setting were replayed.
REASON_RUN_TIME_LIMIT = "run_time_limit"

#: Least share of a day's hours that must have a recorded planner cycle.
#: Below it most of the day would be planned from forecasts HSEM did not have
#: at the time.
MIN_CYCLE_COVERAGE = 0.5


def hour_key(value: datetime) -> datetime:
    """Return the UTC start of the clock hour *value* is in.

    Args:
        value: A timezone-aware instant.
    """
    return utc_key(value).replace(minute=0, second=0, microsecond=0)


@dataclass(frozen=True)
class ReplaySetting:
    """One planner setting the replay evaluates.

    Attributes:
        key: Name of the setting in results and on the sensor.
        option: The config option that holds it.
        read: Returns the setting's value in a planner input.
        write: Returns a planner input with the setting forced to a value.
        values: Every value that is replayed.
    """

    key: str
    option: str
    read: Callable[[PlannerInput], str]
    write: Callable[[PlannerInput, str], PlannerInput]
    values: tuple[str, ...] = (VALUE_OFF, VALUE_ON)


def _on_off(enabled: bool) -> str:
    return VALUE_ON if enabled else VALUE_OFF


#: The settings that are replayed.  Both are carried whole by the planner
#: input, so another value is a faithful replan.  The solar forecast
#: percentile is not here: an input holds the forecast of the chosen
#: percentile only.
SETTINGS: tuple[ReplaySetting, ...] = (
    ReplaySetting(
        key="load_reserve",
        option="hsem_load_reserve_enabled",
        read=lambda inp: _on_off(inp.load_reserve_enabled),
        write=lambda inp, value: replace(inp, load_reserve_enabled=value == VALUE_ON),
    ),
    ReplaySetting(
        key="terminal_price_tail",
        option="hsem_terminal_price_tail_enabled",
        read=lambda inp: _on_off(inp.terminal_price_tail_weight > 1e-9),
        write=lambda inp, value: replace(
            inp,
            terminal_price_tail_weight=(
                TERMINAL_TAIL_WEIGHT if value == VALUE_ON else 0.0
            ),
        ),
    ),
)


@dataclass(frozen=True)
class SettingsReplayRequest:
    """Everything the replay of one day needs, detached from the coordinator.

    Attributes:
        day: The local day as an ISO date.
        keys: UTC starts of the day's slots, consecutive and in order.
        slots: The recorded slots by UTC start.
        slot_minutes: Slot width.
        site: The installation's hard limits.
        cycles: The serialised planner input recorded in each clock hour, by
            the hour's UTC start.
        oracle_time_limit_s: Wall-clock limit for each oracle solve.
        budget_s: Wall-clock limit for the whole day.  Values it does not
            reach are left out, so the run passes it by one solve at most.
        pause_s: Sleep after each planner run.
    """

    day: str
    keys: tuple[datetime, ...]
    slots: Mapping[datetime, PerformanceSlot]
    slot_minutes: int
    site: SiteLimits
    cycles: Mapping[datetime, Mapping[str, Any]]
    oracle_time_limit_s: float | None = None
    budget_s: float | None = None
    pause_s: float = 0.0


@dataclass(frozen=True)
class DayReplay:
    """What one day would have cost with each value of each setting.

    Attributes:
        day: The local day as an ISO date.
        reason: Why the day has no comparison at all, else ``None``.
        cycles: Recorded planner cycles the replay planned from.
        regrets: Setting → value → the replay's cost above the oracle that
            ends the day with the same stored energy.  A setting is present
            only when every one of its values was replayed.
        recorded: Setting → the value HSEM ran with on that day.
        seconds: How long the replay took.
    """

    day: str
    reason: str | None = None
    cycles: int = 0
    regrets: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    recorded: Mapping[str, str] = field(default_factory=dict)
    seconds: float = 0.0


class _Stop(Exception):
    """The replay was cancelled, or ran out of time."""

    def __init__(self, cancelled: bool) -> None:
        super().__init__()
        self.cancelled = cancelled


def _decode_cycles(
    request: SettingsReplayRequest, hours: Sequence[datetime]
) -> dict[datetime, PlannerInput]:
    """Return the planner inputs recorded in *hours* that can be replayed.

    A cycle that cannot be rebuilt, or that planned in another slot width
    than the day was recorded in, is left out.  So is one built on another
    local day: where the UTC offset is not a whole hour, the first clock hour
    of a day starts on the day before, and an input replanned on another day
    than it was built on reads every forecast one day off.
    """
    inputs: dict[datetime, PlannerInput] = {}
    for hour in hours:
        raw = request.cycles.get(hour)
        if raw is None:
            continue
        try:
            inp = planner_input_from_json(raw).planner_input
        except TypeError, ValueError:
            continue
        if inp.interval_minutes != request.slot_minutes:
            continue
        built = datetime.fromisoformat(inp.now_iso)
        if built.astimezone(_zone(inp)).date().isoformat() == request.day:
            inputs[hour] = inp
    return inputs


def _cycle_per_slot(
    hours: Sequence[datetime], recorded: Mapping[datetime, PlannerInput]
) -> list[datetime]:
    """Return the hour whose cycle each slot is planned from.

    The cycle recorded in the slot's own hour when there is one; otherwise
    the latest earlier one of the day, which is the input HSEM was still
    acting on; otherwise, at the very start of the day, the first later one.

    Args:
        hours: Each slot's clock hour, in slot order.
        recorded: The recorded cycles by hour; not empty.
    """
    first = min(recorded)
    chosen: list[datetime] = []
    latest: datetime | None = None
    for hour in hours:
        if hour in recorded:
            latest = hour
        chosen.append(first if latest is None else latest)
    return chosen


def _zone(inp: PlannerInput) -> tzinfo | None:
    """Return the zone *inp* was planned in: its site's, else its own offset."""
    if inp.time_zone:
        return ZoneInfo(inp.time_zone)
    return datetime.fromisoformat(inp.now_iso).tzinfo


def _local_iso(inp: PlannerInput, start: datetime) -> str:
    """Return *start* as the planner's ``now_iso``, in the input's own zone."""
    return start.astimezone(_zone(inp)).isoformat()


def _house_net_kwh(slot: PerformanceSlot, net_load_kwh: float) -> float:
    """Return the house's own load minus PV: the slot's net load without the EV."""
    return net_load_kwh - (slot.ev_kwh or 0.0)


def _run(
    request: SettingsReplayRequest,
    window: RealizedWindow,
    recorded: Sequence[PerformanceSlot],
    inputs: Sequence[PlannerInput],
    check: Callable[[], None],
) -> tuple[float, float]:
    """Replay the day from one planner input per slot.

    The planner runs whenever the input changes from one slot to the next,
    which is once per recorded cycle.

    Args:
        request: The day being replayed.
        window: The day as the meters recorded it.
        recorded: The day's recorded slots, in order.
        inputs: The planner input each slot is planned from.
        check: Called before each planner run; raises to stop the replay.

    Returns:
        The replay's grid cost and the stored energy it ends the day with.
    """
    site = request.site
    battery = window.configured
    # The decisions are made inside the configured limits, the energy is
    # counted from the measured start: the oracle starts there too.
    stored = min(max(window.start_kwh, battery.min_stored_kwh), battery.max_stored_kwh)
    outside_kwh = window.start_kwh - stored
    grid_import: list[float] = []
    grid_export: list[float] = []
    planned_from: PlannerInput | None = None
    plan: dict[datetime, Any] = {}
    for key, slot, measured, inp in zip(
        request.keys, window.slots, recorded, inputs, strict=True
    ):
        if inp is not planned_from:
            check()
            planned_from = inp
            output = run_planner(
                replace(
                    inp,
                    now_iso=_local_iso(inp, key),
                    battery_soc_pct=stored / site.rated_kwh * 100.0,
                )
            )
            plan = {
                slot_key(planned.start, request.slot_minutes): planned
                for planned in output.slots
            }
            if request.pause_s > 0.0:
                time.sleep(request.pause_s)
        planned = plan.get(key)
        # The plan's battery energies are on the battery side.
        decision = (
            Decision(recommendation=None)
            if planned is None
            else Decision(
                recommendation=planned.recommendation,
                charged_kwh=planned.batteries_charged_kwh / site.charge_efficiency,
                discharged_kwh=planned.batteries_discharged_kwh
                * site.discharge_efficiency,
            )
        )
        charge, discharge = execute_decision(
            decision,
            net_load_kwh=slot.net_load_kwh,
            house_net_kwh=_house_net_kwh(measured, slot.net_load_kwh),
            stored_kwh=stored,
            battery=battery,
            hours=slot.hours,
        )
        stored += charge * battery.charge_efficiency
        stored -= discharge / battery.discharge_efficiency
        net = slot.net_load_kwh + charge - discharge
        grid_import.append(max(net, 0.0))
        grid_export.append(max(-net, 0.0))
    return grid_cost(window.slots, grid_import, grid_export), stored + outside_kwh


def _variants(
    inputs: Sequence[PlannerInput],
) -> dict[tuple[str, str], tuple[PlannerInput, ...]]:
    """Return the planner inputs of every value of every setting.

    Runs that plan from equal settings in every slot share one tuple of
    inputs, so they are replayed once: with nothing changed during the day,
    the recorded value of every setting is the same run.

    Args:
        inputs: The recorded planner input each slot is planned from.

    Returns:
        ``(setting, value)`` → the input each slot is planned from.
    """
    distinct = list({id(inp): inp for inp in inputs}.values())
    runs: dict[tuple[tuple[str, ...], ...], tuple[PlannerInput, ...]] = {}
    variants: dict[tuple[str, str], tuple[PlannerInput, ...]] = {}
    for setting in SETTINGS:
        for value in setting.values:
            forced = {id(inp): setting.write(inp, value) for inp in distinct}
            signature = tuple(
                tuple(other.read(forced[id(inp)]) for other in SETTINGS)
                for inp in distinct
            )
            variants[setting.key, value] = runs.setdefault(
                signature, tuple(forced[id(inp)] for inp in inputs)
            )
    return variants


def replay_day(
    request: SettingsReplayRequest, cancelled: Callable[[], bool] = lambda: False
) -> DayReplay | None:
    """Return what *request*'s day would have cost with each setting value.

    Blocking: one planner run per recorded cycle and replayed value, and one
    oracle solve per replay.  Call it from the executor.

    Args:
        request: The day, its recorded planner cycles and the site's limits.
        cancelled: Asked before each planner run.

    Returns:
        The day's comparison, a result whose ``reason`` says why there is
        none, or ``None`` when the run was cancelled.
    """
    started = time.monotonic()

    def done(**fields_: Any) -> DayReplay:
        return DayReplay(day=request.day, seconds=time.monotonic() - started, **fields_)

    if not is_scipy_available():
        return done(reason=REASON_SCIPY_UNAVAILABLE)
    recorded = usable_slots(
        [request.slots.get(key) for key in request.keys], request.slot_minutes
    )
    if not request.keys or len(recorded) != len(request.keys):
        return done(reason=REASON_INSUFFICIENT_COVERAGE)
    site = request.site
    realized = realized_slots(recorded, site)
    window = realized_window(
        realized, site.rated_kwh * (recorded[0].soc_start_pct or 0.0) / 100.0, site
    )
    contradiction = meter_contradiction(
        window, realized, unexplained_energy_kwh(realized)
    )
    if contradiction is not None:
        return done(reason=contradiction)

    hours = [hour_key(key) for key in request.keys]
    cycles = _decode_cycles(request, sorted(set(hours)))
    if len(cycles) < MIN_CYCLE_COVERAGE * len(set(hours)):
        return done(reason=REASON_INSUFFICIENT_CYCLES, cycles=len(cycles))
    inputs = [cycles[hour] for hour in _cycle_per_slot(hours, cycles)]

    def check() -> None:
        if cancelled():
            raise _Stop(cancelled=True)
        if (
            request.budget_s is not None
            and time.monotonic() - started >= request.budget_s
        ):
            raise _Stop(cancelled=False)

    regret_of: dict[int, float | None] = {}
    regrets: dict[str, dict[str, float]] = {}
    unsolved = False
    try:
        for (setting, value), run in _variants(inputs).items():
            if id(run) not in regret_of:
                cost, end_kwh = _run(request, window, recorded, run, check)
                oracle = window.oracle(
                    end_kwh, time_limit_s=request.oracle_time_limit_s
                )
                regret_of[id(run)] = None if oracle is None else cost - oracle.cost
            regret = regret_of[id(run)]
            if regret is None:
                unsolved = True
            else:
                regrets.setdefault(setting, {})[value] = regret
    except _Stop as stop:
        if stop.cancelled:
            return None
    complete = {
        setting.key: regrets[setting.key]
        for setting in SETTINGS
        if len(regrets.get(setting.key, {})) == len(setting.values)
    }
    reason = None
    if not complete:
        reason = REASON_ORACLE_UNSOLVED if unsolved else REASON_RUN_TIME_LIMIT
    return done(
        reason=reason,
        cycles=len(cycles),
        regrets=complete,
        recorded={setting.key: setting.read(inputs[-1]) for setting in SETTINGS},
    )
