"""Tests for the replay of a recorded day with other settings (issue #1530).

The replay answers "what would this day have cost with the other value of a
setting?".  These tests pin how it gets there: one planner run per recorded
cycle and distinct run, each plan executed against the measured load, every
run scored as its cost above the oracle that ends the day with the same stored
energy.  And they pin when it gives no answer: too few recorded cycles, a day
with a gap, meters that contradict each other, a run that is cancelled or out
of time.

Most tests plan with :class:`~tests.utils.settings_replay_days.FakePlanner`,
whose plan depends on one setting only, so the expected cost can be worked out
by hand.  One replays the committed recorded day through the real planner.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.hsem.models.performance_record import (
    REASON_ENERGY_BALANCE_RESIDUAL,
    REASON_INSUFFICIENT_COVERAGE,
    REASON_ORACLE_UNSOLVED,
    REASON_SCIPY_UNAVAILABLE,
    PerformanceSlot,
)
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.planner.hindsight_scoring import (
    RealizedWindow,
    SiteLimits,
    realized_window,
)
from custom_components.hsem.planner.milp_optimizer import is_scipy_available
from custom_components.hsem.planner.terminal_tail import TERMINAL_TAIL_WEIGHT
from custom_components.hsem.utils import settings_replay
from custom_components.hsem.utils.diagnostics import planner_input_to_dict
from custom_components.hsem.utils.performance_scoring import realized_slots
from custom_components.hsem.utils.planner_input_codec import planner_input_from_json
from custom_components.hsem.utils.settings_replay import (
    MIN_CYCLE_COVERAGE,
    REASON_INSUFFICIENT_CYCLES,
    REASON_RUN_TIME_LIMIT,
    SETTINGS,
    VALUE_OFF,
    VALUE_ON,
    hour_key,
    replay_day,
)
from tests.backtest.recorded_day import load_recorded_day, recorded_days
from tests.backtest.scoring import day_slot_keys
from tests.utils.settings_replay_days import (
    DAY,
    KEYS,
    LOAD_KWH,
    SITE,
    START_SOC_PCT,
    FakePlanner,
    cycles,
    planner_input,
    price,
    request,
    slots,
)

pytestmark = pytest.mark.skipif(not is_scipy_available(), reason="scipy not available")


@pytest.fixture
def planner(monkeypatch: pytest.MonkeyPatch) -> FakePlanner:
    """Plan with the fake planner and count its runs."""
    fake = FakePlanner()
    monkeypatch.setattr(settings_replay, "run_planner", fake)
    return fake


def _window() -> RealizedWindow:
    """Return the synthetic day as the scoring sees it."""
    recorded = [slots()[key] for key in KEYS]
    return realized_window(
        realized_slots(recorded, SITE), SITE.rated_kwh * START_SOC_PCT / 100.0, SITE
    )


class TestSettings:
    def test_every_setting_reads_back_what_was_written(self) -> None:
        """A forced value is the value the setting then reads."""
        for setting in SETTINGS:
            for value in setting.values:
                assert setting.read(setting.write(PlannerInput(), value)) == value

    def test_the_writes_set_the_fields_the_planner_reads(self) -> None:
        """On and off are the planner's own switches, not a copy of them."""
        by_key = {setting.key: setting for setting in SETTINGS}
        reserve = by_key["load_reserve"].write(PlannerInput(), VALUE_ON)
        tail = by_key["terminal_price_tail"]

        assert reserve.load_reserve_enabled is True
        assert tail.write(
            PlannerInput(), VALUE_ON
        ).terminal_price_tail_weight == pytest.approx(TERMINAL_TAIL_WEIGHT)
        assert tail.write(
            replace(PlannerInput(), terminal_price_tail_weight=0.5), VALUE_OFF
        ).terminal_price_tail_weight == pytest.approx(0.0)

    def test_every_setting_names_a_config_option_that_exists(self) -> None:
        """The current value is read from the option named here."""
        cfg = SensorConfig()
        for setting in SETTINGS:
            assert setting.option.startswith("hsem_")
            assert isinstance(getattr(cfg, setting.option.removeprefix("hsem_")), bool)

    def test_an_hour_key_is_the_utc_start_of_the_clock_hour(self) -> None:
        """Cycles are kept one per clock hour, whatever zone they are built in."""
        built = datetime(2026, 6, 10, 14, 37, 12, tzinfo=ZoneInfo("Europe/Copenhagen"))

        assert hour_key(built) == KEYS[12]


class TestReplay:
    def test_each_value_of_each_setting_gets_a_regret(
        self, planner: FakePlanner
    ) -> None:
        """Both values of both settings are compared on the same day."""
        result = replay_day(request())

        assert result is not None
        assert result.day == DAY
        assert result.reason is None
        assert result.cycles == 24
        assert set(result.regrets) == {"load_reserve", "terminal_price_tail"}
        for values in result.regrets.values():
            assert set(values) == {VALUE_OFF, VALUE_ON}
        assert result.recorded == {
            "load_reserve": VALUE_OFF,
            "terminal_price_tail": VALUE_OFF,
        }

    def test_a_setting_that_changes_the_plan_changes_the_regret(
        self, planner: FakePlanner
    ) -> None:
        """Charging in the cheap night beats waiting; the tail changes nothing."""
        result = replay_day(request())

        assert result is not None
        reserve = result.regrets["load_reserve"]
        tail = result.regrets["terminal_price_tail"]
        assert reserve[VALUE_ON] < reserve[VALUE_OFF] - 1.0
        assert tail[VALUE_ON] == pytest.approx(tail[VALUE_OFF])
        assert tail[VALUE_OFF] == pytest.approx(reserve[VALUE_OFF])

    def test_a_regret_is_the_cost_above_the_oracle_with_the_same_end(
        self, planner: FakePlanner
    ) -> None:
        """A waiting battery pays the load at each hour's price and ends as it began."""
        window = _window()
        cost = sum(LOAD_KWH * price(key.hour) for key in KEYS)
        oracle = window.oracle(window.start_kwh, time_limit_s=10.0)
        assert oracle is not None

        result = replay_day(request())

        assert result is not None
        assert result.regrets["load_reserve"][VALUE_OFF] == pytest.approx(
            cost - oracle.cost
        )
        assert result.regrets["load_reserve"][VALUE_OFF] > 0.0

    def test_a_charging_replay_is_scored_against_its_own_end_energy(
        self, planner: FakePlanner
    ) -> None:
        """Six hours of 2 kWh AC in the night, then self-consumption all day."""
        window = _window()
        stored = window.start_kwh
        cost = 0.0
        for key in KEYS:
            if price(key.hour) < 1.0:
                charge = min(2.0, (10.0 - stored) / 0.95)
                stored += charge * 0.95
                cost += (LOAD_KWH + charge) * price(key.hour)
            else:
                discharge = min(LOAD_KWH, (stored - 1.0) * 0.95)
                stored -= discharge / 0.95
                cost += (LOAD_KWH - discharge) * price(key.hour)
        oracle = window.oracle(stored, time_limit_s=10.0)
        assert oracle is not None

        result = replay_day(request())

        assert result is not None
        assert result.regrets["load_reserve"][VALUE_ON] == pytest.approx(
            cost - oracle.cost
        )

    def test_the_planner_runs_once_per_cycle_and_distinct_run(
        self, planner: FakePlanner
    ) -> None:
        """The recorded value of both settings is one run, not two."""
        replay_day(request())

        assert len(planner.inputs) == 3 * 24

    def test_a_plan_starts_at_the_hour_with_the_battery_the_replay_has_left(
        self, planner: FakePlanner
    ) -> None:
        """A cycle built two minutes into its hour is replanned from its start."""
        replay_day(request())

        charging = [inp for inp in planner.inputs if inp.load_reserve_enabled]
        assert [datetime.fromisoformat(inp.now_iso) for inp in charging] == list(KEYS)
        assert charging[0].battery_soc_pct == pytest.approx(START_SOC_PCT)
        # One hour of 2 kWh AC at 95 % is 1.9 kWh into a 10 kWh battery.
        assert charging[1].battery_soc_pct == pytest.approx(START_SOC_PCT + 19.0)

    def test_a_plan_is_made_in_the_zone_of_its_input(
        self, planner: FakePlanner
    ) -> None:
        """A DST day must not be planned in the fixed offset of one cycle."""
        zone = "Europe/Copenhagen"

        replay_day(request(cycles=cycles(time_zone=zone)))

        first = datetime.fromisoformat(planner.inputs[0].now_iso)
        assert first == KEYS[0]
        assert first.utcoffset() == timedelta(hours=2)

    def test_an_hour_without_a_cycle_keeps_the_plan_before_it(
        self, planner: FakePlanner
    ) -> None:
        """HSEM was still acting on the earlier input."""
        result = replay_day(request(cycles=cycles(range(0, 24, 2))))

        assert result is not None
        assert result.cycles == 12
        assert len(planner.inputs) == 3 * 12
        assert (
            result.regrets["load_reserve"][VALUE_ON]
            < (result.regrets["load_reserve"][VALUE_OFF])
        )

    def test_the_first_hours_without_a_cycle_use_the_first_later_one(
        self, planner: FakePlanner
    ) -> None:
        """The day still starts with a plan."""
        result = replay_day(request(cycles=cycles(range(6, 24))))

        assert result is not None
        assert result.cycles == 18
        assert datetime.fromisoformat(planner.inputs[0].now_iso) == KEYS[0]
        # Slots 0-6 are planned from the cycle of hour 6: one run for seven slots.
        assert len(planner.inputs) == 3 * 18

    def test_a_cycle_built_on_another_day_is_not_replayed(
        self, planner: FakePlanner
    ) -> None:
        """Replanned a day later, it would read every forecast one day off."""
        stale = planner_input_to_dict(planner_input(KEYS[0] - timedelta(minutes=5)))

        result = replay_day(request(cycles={**cycles(), KEYS[0]: stale}))

        assert result is not None
        assert result.cycles == 23
        assert len(planner.inputs) == 3 * 23

    def test_a_day_that_starts_inside_a_clock_hour_drops_yesterdays_cycle(
        self, planner: FakePlanner
    ) -> None:
        """At UTC+5:30 the first plan of the day's first UTC hour is yesterday's."""
        zone = "Asia/Kolkata"
        shift = timedelta(hours=5, minutes=30)
        keys = tuple(key - shift for key in KEYS)
        recorded = {
            key - shift: replace(slot, start=key - shift)
            for key, slot in slots().items()
        }
        hourly = {
            hour_key(key): planner_input_to_dict(
                planner_input(hour_key(key) + timedelta(minutes=2), time_zone=zone)
            )
            for key in keys
        }
        assert len(hourly) == 24

        result = replay_day(request(keys=keys, slots=recorded, cycles=hourly))

        assert result is not None
        assert result.reason is None
        # 18:02 UTC is 23:32 on the day before; the 23 later cycles are the day's.
        assert result.cycles == 23
        first = datetime.fromisoformat(planner.inputs[0].now_iso)
        assert first == keys[0]
        assert first.astimezone(ZoneInfo(zone)).date().isoformat() == DAY

    def test_the_end_energy_is_counted_from_the_measured_start(
        self, planner: FakePlanner
    ) -> None:
        """A battery read just under its floor is not handed the difference."""
        low = slots(soc_start_pct=9.0, soc_end_pct=9.0)
        window = realized_window(
            realized_slots([low[key] for key in KEYS], SITE),
            SITE.rated_kwh * 0.09,
            SITE,
        )
        assert window.start_kwh < window.configured.min_stored_kwh
        cost = sum(LOAD_KWH * price(key.hour) for key in KEYS)
        oracle = window.oracle(window.start_kwh, time_limit_s=10.0)
        floor = window.oracle(window.configured.min_stored_kwh, time_limit_s=10.0)
        assert oracle is not None
        assert floor is not None
        assert floor.cost > oracle.cost + 1e-6

        result = replay_day(request(slots=low))

        # The waiting battery ends where the meters started it, not at the floor.
        assert result is not None
        assert result.regrets["load_reserve"][VALUE_OFF] == pytest.approx(
            cost - oracle.cost
        )

    def test_a_slot_the_plan_does_not_cover_leaves_the_battery_idle(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A plan without the slot is no decision, not a guess."""
        fake = FakePlanner()

        def one_slot(inp: PlannerInput) -> Any:
            plan = fake(inp)
            plan.slots = plan.slots[:1]
            return plan

        monkeypatch.setattr(settings_replay, "run_planner", one_slot)

        covered = replay_day(request(cycles=cycles(range(0, 24, 2))))
        monkeypatch.setattr(settings_replay, "run_planner", fake)
        full = replay_day(request(cycles=cycles(range(0, 24, 2))))

        assert covered is not None and full is not None
        # Only the even hours carry a decision: the battery charges and
        # discharges in half of them, so the day ends differently.
        assert covered.regrets["load_reserve"][VALUE_ON] != pytest.approx(
            full.regrets["load_reserve"][VALUE_ON]
        )
        assert covered.regrets["load_reserve"][VALUE_OFF] == pytest.approx(
            full.regrets["load_reserve"][VALUE_OFF]
        )

    def test_a_setting_changed_during_the_day_is_forced_for_the_whole_day(
        self, planner: FakePlanner
    ) -> None:
        """Each value is one run of the whole day; the other setting stays as recorded."""
        changed = {
            **cycles(range(12)),
            **cycles(range(12, 24), load_reserve_enabled=True),
        }

        result = replay_day(request(cycles=changed))

        assert result is not None
        assert result.recorded["load_reserve"] == VALUE_ON
        # Reserve off, reserve on, and the tail's two values on the mixed day.
        assert len(planner.inputs) == 4 * 24
        tail = result.regrets["terminal_price_tail"]
        assert tail[VALUE_ON] == pytest.approx(tail[VALUE_OFF])
        assert tail[VALUE_OFF] > result.regrets["load_reserve"][VALUE_ON]

    def test_the_pause_is_taken_after_each_planner_run(
        self, planner: FakePlanner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The replay yields the processor between its runs."""
        pauses: list[float] = []
        monkeypatch.setattr(settings_replay.time, "sleep", pauses.append)

        replay_day(request(pause_s=0.02))

        assert pauses == [pytest.approx(0.02)] * len(planner.inputs)


class TestNoComparison:
    def test_too_few_recorded_cycles(self, planner: FakePlanner) -> None:
        """Most of the day would be planned from forecasts HSEM did not have."""
        few = int(MIN_CYCLE_COVERAGE * 24) - 1

        result = replay_day(request(cycles=cycles(range(few))))

        assert result is not None
        assert result.reason == REASON_INSUFFICIENT_CYCLES
        assert result.cycles == few
        assert result.regrets == {}
        assert planner.inputs == []

    def test_a_cycle_of_another_slot_width_is_not_replayed(
        self, planner: FakePlanner
    ) -> None:
        """Its plan would not line up with the recorded slots."""
        result = replay_day(request(cycles=cycles(interval_minutes=15)))

        assert result is not None
        assert result.reason == REASON_INSUFFICIENT_CYCLES
        assert result.cycles == 0

    def test_a_cycle_that_cannot_be_rebuilt_is_left_out(
        self, planner: FakePlanner
    ) -> None:
        """One damaged cycle costs one cycle, not the day."""
        damaged = cycles()
        damaged[KEYS[3]] = {**damaged[KEYS[3]], "price_points": [{"unknown": 1}]}

        result = replay_day(request(cycles=damaged))

        assert result is not None
        assert result.reason is None
        assert result.cycles == 23

    def test_a_day_with_a_missing_slot(self, planner: FakePlanner) -> None:
        """A gap is never read as zero."""
        recorded = slots()
        del recorded[KEYS[5]]

        result = replay_day(request(slots=recorded))

        assert result is not None
        assert result.reason == REASON_INSUFFICIENT_COVERAGE
        assert planner.inputs == []

    def test_a_day_without_slots(self, planner: FakePlanner) -> None:
        """Nothing to replay is not an error."""
        result = replay_day(request(keys=(), slots={}))

        assert result is not None
        assert result.reason == REASON_INSUFFICIENT_COVERAGE

    def test_meters_that_contradict_each_other(self, planner: FakePlanner) -> None:
        """A house that exports without PV is a metering fault, not a day."""
        result = replay_day(
            request(slots=slots(grid_import_kwh=0.0, grid_export_kwh=2.0))
        )

        assert result is not None
        assert result.reason == REASON_ENERGY_BALANCE_RESIDUAL
        assert planner.inputs == []

    def test_without_scipy(
        self, planner: FakePlanner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The oracle needs it."""
        monkeypatch.setattr(settings_replay, "is_scipy_available", lambda: False)

        result = replay_day(request())

        assert result is not None
        assert result.reason == REASON_SCIPY_UNAVAILABLE

    def test_an_oracle_that_does_not_solve(
        self, planner: FakePlanner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A replay without its oracle has no regret."""
        monkeypatch.setattr(RealizedWindow, "oracle", lambda *args, **kwargs: None)

        result = replay_day(request())

        assert result is not None
        assert result.reason == REASON_ORACLE_UNSOLVED
        assert result.regrets == {}


class TestStopping:
    def test_a_cancelled_run_returns_nothing(self, planner: FakePlanner) -> None:
        """Asked before each planner run; a half-replayed day is not kept."""
        result = replay_day(request(), lambda: len(planner.inputs) >= 30)

        assert result is None
        assert len(planner.inputs) == 30

    def test_a_run_out_of_time_keeps_the_settings_it_finished(
        self, planner: FakePlanner, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The budget ends the run before the third replay: one setting is done."""
        monkeypatch.setattr(
            settings_replay.time, "monotonic", lambda: float(len(planner.inputs))
        )

        result = replay_day(request(budget_s=48.0))

        assert result is not None
        assert result.reason is None
        assert set(result.regrets) == {"load_reserve"}
        assert len(planner.inputs) == 48

    def test_a_run_out_of_time_before_any_setting_is_done(
        self, planner: FakePlanner
    ) -> None:
        """No budget at all leaves the day without a comparison."""
        result = replay_day(request(budget_s=0.0))

        assert result is not None
        assert result.reason == REASON_RUN_TIME_LIMIT
        assert result.regrets == {}
        assert planner.inputs == []


def _recorded_day_request() -> Any:
    """Return the committed recorded day as a replay request, every other hour."""
    day, directory = next(iter(recorded_days().items()))
    payloads, actuals = load_recorded_day(directory)
    first = planner_input_from_json(payloads[0]["planner_input"]).planner_input
    zone = ZoneInfo(first.time_zone or "Europe/Copenhagen")
    step = timedelta(minutes=actuals.slot_minutes)
    keys = tuple(day_slot_keys(day, zone, actuals.slot_minutes))
    recorded = {
        key: PerformanceSlot(
            start=key,
            minutes=actuals.slot_minutes,
            grid_import_kwh=actuals._lookup("grid_import", key) or 0.0,
            grid_export_kwh=actuals._lookup("grid_export", key) or 0.0,
            soc_start_pct=actuals._lookup("battery_soc_pct", key),
            soc_end_pct=actuals._lookup("battery_soc_pct", key + step),
            import_price=actuals._lookup("import_price", key) or 0.0,
            export_price=actuals._lookup("export_price", key) or 0.0,
            coverage_seconds=step.total_seconds(),
            pv_kwh=actuals._lookup("pv_produced", key),
            ev_kwh=None,
        )
        for key in keys
    }
    recorded_cycles: dict[datetime, dict[str, Any]] = {}
    for payload in payloads:
        raw = payload["planner_input"]
        built = datetime.fromisoformat(raw["now_iso"])
        if (
            built.astimezone(zone).date() == day
            and built.astimezone(zone).hour % 2 == 0
        ):
            recorded_cycles.setdefault(hour_key(built), raw)
    return request(
        day=day.isoformat(),
        keys=keys,
        slots=recorded,
        slot_minutes=actuals.slot_minutes,
        site=SiteLimits.from_planner_input(first),
        cycles=recorded_cycles,
    )


def test_a_recorded_day_replays_through_the_real_planner() -> None:
    """The committed day and its cycles give a comparison for every setting.

    The cycles predate the price profile and the load error history, so
    neither setting can act on them: every value is the same plan, and what
    is pinned is that the real planner, the execution model and the oracle
    work together on real data and leave a regret that is not negative.
    """
    replay = _recorded_day_request()

    result = replay_day(replay)

    assert result is not None
    assert result.reason is None
    assert result.cycles == len(replay.cycles) >= 12
    for setting in SETTINGS:
        values = result.regrets[setting.key]
        assert values[VALUE_ON] == pytest.approx(values[VALUE_OFF])
        assert values[VALUE_OFF] > -1e-6


def test_the_synthetic_cycles_are_planner_inputs() -> None:
    """The fake day's cycles round-trip through the codec the replay uses."""
    decoded = planner_input_from_json(cycles()[KEYS[4]])

    assert (decoded.dropped, decoded.missing) == ((), ())
    assert not decoded.dropped_nested
    assert not decoded.malformed_datetimes
    assert decoded.planner_input == replace(
        planner_input(KEYS[4] + timedelta(minutes=2)), solar_corrector=None
    )
