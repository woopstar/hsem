"""Tests for the coordinator side of the nightly settings replay (issue #1530).

Three promises are pinned here.  With the option on, the first planner input
of each clock hour is kept and saved, with what the replay needs to switch a
setting on that was off.  The evaluation that scores a completed day starts
that day's replay once, in a worker thread of its own, and the result reaches
the history and its file.  And the replay only reads: it is never awaited by a
cycle, stops when the integration unloads or Home Assistant stops, and with
the option off nothing is recorded, replayed or written.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

import homeassistant.util.dt as dt_util

from custom_components.hsem import coordinator_performance, coordinator_settings_replay
from custom_components.hsem.coordinator_performance import async_track_performance
from custom_components.hsem.coordinator_settings_replay import (
    EXECUTOR_THREAD_NAME,
    HISTORY_FILE,
    ORACLE_TIME_LIMIT_S,
    PAUSE_BETWEEN_RUNS_S,
    RUN_TIME_LIMIT_S,
    async_record_cycle,
    build_replay_requests,
    cancel_settings_replay,
    current_settings,
    init_settings_replay_history,
    start_settings_replay,
)
from custom_components.hsem.coordinator_state import CoordinatorSharedState
from custom_components.hsem.models.load_error_profile import LoadErrorProfile
from custom_components.hsem.models.performance_tracker import PerformanceTracker
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.models.settings_replay_history import (
    SettingsReplayHistory,
)
from custom_components.hsem.models.what_if_history import WhatIfHistory
from custom_components.hsem.planner.milp_optimizer import is_scipy_available
from custom_components.hsem.utils import settings_replay
from custom_components.hsem.utils.performance_scoring import PerformanceRequest
from custom_components.hsem.utils.planner_input_codec import planner_input_from_json
from custom_components.hsem.utils.prediction_tracker import PredictionTracker
from custom_components.hsem.utils.settings_replay import (
    VALUE_OFF,
    VALUE_ON,
    DayReplay,
    SettingsReplayRequest,
)
from tests.test_coordinator_performance import _FakeHass, _live
from tests.utils.settings_replay_days import (
    DAY,
    KEYS,
    SITE,
    FakePlanner,
    cycles,
    planner_input,
    slots,
)

needs_scipy = pytest.mark.skipif(
    not is_scipy_available(), reason="scipy not available in this environment"
)

_TZ = ZoneInfo("Europe/Copenhagen")
_BUILT = KEYS[9] + timedelta(minutes=3)


@pytest.fixture(autouse=True)
def _copenhagen() -> Iterator[None]:
    """Run every test with Home Assistant's zone set to Europe/Copenhagen."""
    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(_TZ)
    try:
        yield
    finally:
        dt_util.set_default_time_zone(previous)


class _Hass(_FakeHass):
    """Home Assistant that can be stopping."""

    def __init__(self, config_dir: Path) -> None:
        super().__init__(config_dir)
        self.is_stopping = False


def _coordinator_state(
    tmp_path: Path,
    planner_input_: PlannerInput | None = None,
    *,
    enabled: bool = True,
) -> CoordinatorSharedState:
    """Return the slice of the coordinator the settings replay uses."""
    return cast(
        CoordinatorSharedState,
        SimpleNamespace(
            hass=_Hass(tmp_path),
            _cfg=SensorConfig(settings_replay_enabled=enabled),
            _performance_tracker=PerformanceTracker(),
            _performance_task=None,
            _prediction_tracker=PredictionTracker(),
            _what_if_history=WhatIfHistory(),
            _settings_replay_history=SettingsReplayHistory(),
            _settings_replay_task=None,
            _settings_replay_cancel=None,
            _update_lock=asyncio.Lock(),
            _last_planner_input=planner_input_,
        ),
    )


def _history_file(tmp_path: Path) -> Path:
    return tmp_path / ".storage" / HISTORY_FILE


def _day_request(**changes: Any) -> PerformanceRequest:
    """Return the evaluation request that completes the synthetic day."""
    return replace(
        PerformanceRequest(
            slots=slots(),
            slot_minutes=60,
            window=KEYS,
            days=((DAY, KEYS),),
            site=SITE,
        ),
        **changes,
    )


def _with_cycles(coordinator: CoordinatorSharedState) -> None:
    """Give the coordinator one recorded cycle per hour of the synthetic day."""
    for hour, cycle in cycles().items():
        coordinator._settings_replay_history.record_cycle(hour, cycle)


async def _finish(coordinator: CoordinatorSharedState) -> None:
    """Wait for the replay the last call started, if any."""
    task = coordinator._settings_replay_task
    if task is not None:
        await task


def _result(day: str = DAY) -> DayReplay:
    return DayReplay(
        day=day,
        cycles=24,
        regrets={"load_reserve": {VALUE_OFF: 2.0, VALUE_ON: 1.0}},
        recorded={"load_reserve": VALUE_OFF},
        seconds=1.0,
    )


class TestCurrentSettings:
    def test_the_values_come_from_the_configuration(self) -> None:
        """On is the option being exactly True."""
        cfg = SensorConfig(load_reserve_enabled=True)

        assert current_settings(cfg) == {
            "load_reserve": VALUE_ON,
            "terminal_price_tail": VALUE_OFF,
        }
        assert current_settings(SensorConfig(terminal_price_tail_enabled=True)) == {
            "load_reserve": VALUE_OFF,
            "terminal_price_tail": VALUE_ON,
        }


class TestHistoryFile:
    @pytest.mark.asyncio
    async def test_it_is_restored_once_from_storage(self, tmp_path: Path) -> None:
        """The file under .storage is read on the first use only."""
        stored = SettingsReplayHistory(history_file=str(_history_file(tmp_path)))
        stored.add(_result())
        await stored.save_history()
        hass = cast(Any, _Hass(tmp_path))
        history = SettingsReplayHistory()

        await init_settings_replay_history(history, hass)
        history.days.clear()
        await init_settings_replay_history(history, hass)

        assert history.history_file == str(_history_file(tmp_path))
        assert history.days == {}


class TestRecordingCycles:
    @pytest.mark.asyncio
    async def test_the_first_input_of_an_hour_is_kept_and_saved(
        self, tmp_path: Path
    ) -> None:
        """One planner input per clock hour reaches the file."""
        coordinator = _coordinator_state(tmp_path, planner_input(_BUILT))

        await async_record_cycle(coordinator, coordinator._cfg)

        history = coordinator._settings_replay_history
        assert list(history.cycles) == [KEYS[9]]
        stored = json.loads(_history_file(tmp_path).read_text())
        assert [row[0] for row in stored["cycles"]] == [KEYS[9].isoformat()]

    @pytest.mark.asyncio
    async def test_a_later_input_of_the_same_hour_is_not_written(
        self, tmp_path: Path
    ) -> None:
        """The file changes once an hour, not once a cycle."""
        coordinator = _coordinator_state(tmp_path, planner_input(_BUILT))
        await async_record_cycle(coordinator, coordinator._cfg)
        written = _history_file(tmp_path).stat().st_mtime_ns
        coordinator._last_planner_input = planner_input(
            _BUILT + timedelta(minutes=20), battery_soc_pct=77.0
        )

        with patch.object(
            coordinator_settings_replay, "persist_all_trackers"
        ) as persist:
            await async_record_cycle(coordinator, coordinator._cfg)

        persist.assert_not_called()
        assert _history_file(tmp_path).stat().st_mtime_ns == written
        kept = coordinator._settings_replay_history.cycles[KEYS[9]]
        assert kept["now_iso"] == _BUILT.isoformat()

    @pytest.mark.asyncio
    async def test_the_kept_cycle_rebuilds_the_planner_input(
        self, tmp_path: Path
    ) -> None:
        """What is replayed is what was planned, without the runtime corrector."""
        built = planner_input(
            _BUILT, battery_soc_pct=64.0, time_zone="Europe/Copenhagen"
        )
        built.solar_corrector = object()
        coordinator = _coordinator_state(tmp_path, built)

        await async_record_cycle(coordinator, coordinator._cfg)

        kept = coordinator._settings_replay_history.cycles[KEYS[9]]
        decoded = planner_input_from_json(kept)
        assert (decoded.dropped, decoded.missing) == ((), ())
        assert not decoded.dropped_nested
        assert not decoded.malformed_datetimes
        assert decoded.planner_input == replace(
            built, solar_corrector=None, load_error_profile=LoadErrorProfile()
        )
        assert built.solar_corrector is not None

    @pytest.mark.asyncio
    async def test_the_load_error_history_is_kept_while_the_reserve_is_off(
        self, tmp_path: Path
    ) -> None:
        """The replay must be able to plan with the reserve switched on."""
        coordinator = _coordinator_state(tmp_path, planner_input(_BUILT))
        profile = LoadErrorProfile(errors={600: 0.25, 615: -0.1})

        with patch.object(LoadErrorProfile, "from_records", return_value=profile):
            await async_record_cycle(coordinator, coordinator._cfg)

        kept = coordinator._settings_replay_history.cycles[KEYS[9]]
        assert planner_input_from_json(kept).planner_input.load_error_profile == profile

    @pytest.mark.asyncio
    async def test_an_input_that_has_its_load_error_history_keeps_it(
        self, tmp_path: Path
    ) -> None:
        """With the reserve on, the planner's own profile is the one recorded."""
        profile = LoadErrorProfile(errors={600: 0.5})
        coordinator = _coordinator_state(
            tmp_path, planner_input(_BUILT, load_error_profile=profile)
        )

        with patch.object(LoadErrorProfile, "from_records") as rebuilt:
            await async_record_cycle(coordinator, coordinator._cfg)

        rebuilt.assert_not_called()
        kept = coordinator._settings_replay_history.cycles[KEYS[9]]
        assert planner_input_from_json(kept).planner_input.load_error_profile == profile

    @pytest.mark.asyncio
    async def test_a_failure_to_record_is_logged_and_does_not_raise(
        self, tmp_path: Path
    ) -> None:
        """The cycle goes on to schedule the performance evaluation."""
        coordinator = _coordinator_state(tmp_path, planner_input(_BUILT))

        with (
            patch.object(
                coordinator_settings_replay,
                "planner_input_to_dict",
                side_effect=RuntimeError("boom"),
            ),
            patch.object(coordinator_settings_replay, "async_log") as log,
        ):
            await async_record_cycle(coordinator, coordinator._cfg)

        assert log.call_args.args[0] == "error"
        assert coordinator._settings_replay_history.cycles == {}

    @pytest.mark.asyncio
    async def test_nothing_is_kept_while_the_option_is_off(
        self, tmp_path: Path
    ) -> None:
        """Off means no record and no file."""
        coordinator = _coordinator_state(tmp_path, planner_input(_BUILT), enabled=False)

        await async_record_cycle(coordinator, coordinator._cfg)

        assert coordinator._settings_replay_history.cycles == {}
        assert coordinator._settings_replay_history.history_file == ""
        assert not _history_file(tmp_path).exists()

    @pytest.mark.asyncio
    async def test_nothing_is_kept_before_the_first_plan(self, tmp_path: Path) -> None:
        """There is no planner input yet."""
        coordinator = _coordinator_state(tmp_path)

        await async_record_cycle(coordinator, coordinator._cfg)

        assert coordinator._settings_replay_history.cycles == {}

    @pytest.mark.asyncio
    async def test_an_input_without_a_time_zone_is_not_kept(
        self, tmp_path: Path
    ) -> None:
        """Its hour cannot be placed."""
        coordinator = _coordinator_state(
            tmp_path, replace(PlannerInput(), now_iso="2026-06-10T09:03:00")
        )

        await async_record_cycle(coordinator, coordinator._cfg)

        assert coordinator._settings_replay_history.cycles == {}

    @pytest.mark.asyncio
    async def test_a_coordinator_without_a_history_is_left_alone(
        self, tmp_path: Path
    ) -> None:
        """Older test doubles and a half-built coordinator do not fail a cycle."""
        coordinator = _coordinator_state(tmp_path, planner_input(_BUILT))
        del coordinator._settings_replay_history

        await async_record_cycle(coordinator, coordinator._cfg)

    @pytest.mark.asyncio
    async def test_a_coordinator_cycle_records_its_planner_input(
        self, tmp_path: Path
    ) -> None:
        """The cycle's performance step is what feeds the record."""
        coordinator = _coordinator_state(tmp_path, planner_input(_BUILT))
        cfg = coordinator._cfg

        await async_track_performance(coordinator, _BUILT.astimezone(_TZ), _live(), cfg)

        assert list(coordinator._settings_replay_history.cycles) == [KEYS[9]]


class TestRequests:
    def test_a_completed_day_gets_its_slots_and_its_cycles(
        self, tmp_path: Path
    ) -> None:
        """Only the cycles of the day's own hours go with it."""
        coordinator = _coordinator_state(tmp_path)
        _with_cycles(coordinator)
        history = coordinator._settings_replay_history
        history.record_cycle(KEYS[-1] + timedelta(hours=1), {"next": "day"})

        (request,) = build_replay_requests(history, _day_request())

        assert request.day == DAY
        assert request.keys == KEYS
        assert set(request.slots) == set(KEYS)
        assert request.slot_minutes == 60
        assert request.site == SITE
        assert set(request.cycles) == set(KEYS)
        assert request.oracle_time_limit_s == pytest.approx(ORACLE_TIME_LIMIT_S)
        assert request.budget_s == pytest.approx(RUN_TIME_LIMIT_S)
        assert request.pause_s == pytest.approx(PAUSE_BETWEEN_RUNS_S)

    def test_a_day_that_was_replayed_is_not_replayed_again(self) -> None:
        """Also when it ended without a comparison."""
        history = SettingsReplayHistory()
        history.add(DayReplay(day=DAY, reason="insufficient_cycles"))

        assert build_replay_requests(history, _day_request()) == []

    def test_nothing_is_replayed_before_the_limits_are_known(self) -> None:
        """Without the battery's limits there is nothing to execute a plan on."""
        assert (
            build_replay_requests(SettingsReplayHistory(), _day_request(site=None))
            == []
        )

    def test_a_slot_that_was_never_recorded_is_left_out_of_the_request(self) -> None:
        """The replay itself names the gap."""
        recorded = slots()
        del recorded[KEYS[3]]

        (request,) = build_replay_requests(
            SettingsReplayHistory(), _day_request(slots=recorded)
        )

        assert KEYS[3] not in request.slots
        assert request.cycles == {}


class TestReplay:
    @pytest.mark.asyncio
    async def test_a_completed_day_is_replayed_in_its_own_thread(
        self, tmp_path: Path
    ) -> None:
        """The result reaches the history and the file; no pool worker is used."""
        coordinator = _coordinator_state(tmp_path)
        _with_cycles(coordinator)
        threads: list[str] = []
        seen: list[SettingsReplayRequest] = []

        def fake(
            request: SettingsReplayRequest, cancelled: Callable[[], bool]
        ) -> DayReplay:
            threads.append(threading.current_thread().name)
            seen.append(request)
            assert not cancelled()
            return _result(request.day)

        with patch.object(coordinator_settings_replay, "replay_day", fake):
            await start_settings_replay(coordinator, _day_request())
            await _finish(coordinator)

        assert [request.day for request in seen] == [DAY]
        assert threads[0].startswith(EXECUTOR_THREAD_NAME)
        assert cast(Any, coordinator.hass).executor_threads == []
        assert coordinator._settings_replay_history.days[DAY] == _result()
        stored = json.loads(_history_file(tmp_path).read_text())
        assert [day["day"] for day in stored["days"]] == [DAY]

    @needs_scipy
    @pytest.mark.asyncio
    async def test_the_evaluation_of_a_day_starts_its_replay(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """From the performance evaluation to a regret per value, nothing mocked but the planner."""
        monkeypatch.setattr(settings_replay, "run_planner", FakePlanner())
        coordinator = _coordinator_state(tmp_path)
        _with_cycles(coordinator)

        await coordinator_performance._async_evaluate(coordinator, _day_request())
        await _finish(coordinator)

        result = coordinator._settings_replay_history.days[DAY]
        assert result.reason is None
        assert result.cycles == 24
        reserve = result.regrets["load_reserve"]
        assert reserve[VALUE_ON] < reserve[VALUE_OFF]
        assert DAY in coordinator._performance_tracker.days

    @pytest.mark.asyncio
    async def test_a_replay_that_cannot_start_does_not_fail_the_evaluation(
        self, tmp_path: Path
    ) -> None:
        """The day is still scored and recorded for the what-if."""
        coordinator = _coordinator_state(tmp_path)

        with (
            patch.object(
                coordinator_performance,
                "start_settings_replay",
                side_effect=RuntimeError("boom"),
            ),
            patch.object(coordinator_performance, "async_log") as log,
        ):
            await coordinator_performance._async_evaluate(coordinator, _day_request())

        assert DAY in coordinator._performance_tracker.days
        assert log.call_args.args[:2] == (
            "error",
            "Starting the settings replay failed: %s",
        )

    @pytest.mark.asyncio
    async def test_several_days_are_replayed_one_after_the_other(
        self, tmp_path: Path
    ) -> None:
        """A restart can leave two completed days to catch up on."""
        coordinator = _coordinator_state(tmp_path)
        order: list[str] = []

        def fake(request: SettingsReplayRequest, cancelled: Any) -> DayReplay:
            order.append(request.day)
            return _result(request.day)

        request = _day_request(days=(("2026-06-09", KEYS), (DAY, KEYS)))
        with patch.object(coordinator_settings_replay, "replay_day", fake):
            await start_settings_replay(coordinator, request)
            await _finish(coordinator)

        assert order == ["2026-06-09", DAY]
        assert set(coordinator._settings_replay_history.days) == {"2026-06-09", DAY}

    @pytest.mark.asyncio
    async def test_nothing_starts_while_the_option_is_off(self, tmp_path: Path) -> None:
        """Off means no thread, no solve and no file."""
        coordinator = _coordinator_state(tmp_path, enabled=False)
        _with_cycles(coordinator)

        with patch.object(coordinator_settings_replay, "replay_day") as replay:
            await start_settings_replay(coordinator, _day_request())

        replay.assert_not_called()
        assert coordinator._settings_replay_task is None
        assert not _history_file(tmp_path).exists()

    @pytest.mark.asyncio
    async def test_nothing_starts_without_a_day_to_replay(self, tmp_path: Path) -> None:
        """Most evaluations complete no day."""
        coordinator = _coordinator_state(tmp_path)

        await start_settings_replay(coordinator, _day_request(days=()))

        assert coordinator._settings_replay_task is None

    @pytest.mark.asyncio
    async def test_a_coordinator_without_a_configuration_is_left_alone(
        self, tmp_path: Path
    ) -> None:
        """Older test doubles do not fail an evaluation."""
        coordinator = _coordinator_state(tmp_path)
        del coordinator._cfg

        await start_settings_replay(coordinator, _day_request())

        assert coordinator._settings_replay_task is None

    @pytest.mark.asyncio
    async def test_a_second_replay_does_not_start_while_one_runs(
        self, tmp_path: Path
    ) -> None:
        """One replay at a time per coordinator."""
        coordinator = _coordinator_state(tmp_path)
        running = threading.Event()
        finish = threading.Event()
        calls: list[str] = []

        def slow(request: SettingsReplayRequest, cancelled: Any) -> DayReplay:
            calls.append(request.day)
            running.set()
            finish.wait(timeout=10.0)
            return _result(request.day)

        with patch.object(coordinator_settings_replay, "replay_day", slow):
            await start_settings_replay(coordinator, _day_request())
            first = coordinator._settings_replay_task
            await asyncio.to_thread(running.wait, 10.0)
            await start_settings_replay(
                coordinator, _day_request(days=(("2026-06-11", KEYS),))
            )
            assert coordinator._settings_replay_task is first
            finish.set()
            await _finish(coordinator)

        assert calls == [DAY]

    @pytest.mark.asyncio
    async def test_a_result_is_stored_under_the_update_lock(
        self, tmp_path: Path
    ) -> None:
        """While a data import holds the lock, the replay writes nothing."""
        coordinator = _coordinator_state(tmp_path)
        _with_cycles(coordinator)

        def fake(request: SettingsReplayRequest, cancelled: Any) -> DayReplay:
            return _result(request.day)

        with patch.object(coordinator_settings_replay, "replay_day", fake):
            async with coordinator._update_lock:
                await start_settings_replay(coordinator, _day_request())
                task = coordinator._settings_replay_task
                assert task is not None
                await asyncio.wait([task], timeout=0.3)
                assert not task.done()
                assert coordinator._settings_replay_history.days == {}
                assert not _history_file(tmp_path).exists()
            await _finish(coordinator)

        assert list(coordinator._settings_replay_history.days) == [DAY]

    @pytest.mark.asyncio
    async def test_an_unload_while_the_lock_is_held_discards_the_result(
        self, tmp_path: Path
    ) -> None:
        """The import unloads inside its hold: the waiting replay never writes."""
        coordinator = _coordinator_state(tmp_path)
        _with_cycles(coordinator)

        def fake(request: SettingsReplayRequest, cancelled: Any) -> DayReplay:
            return _result(request.day)

        with patch.object(coordinator_settings_replay, "replay_day", fake):
            async with coordinator._update_lock:
                await start_settings_replay(coordinator, _day_request())
                task = coordinator._settings_replay_task
                assert task is not None
                await asyncio.wait([task], timeout=0.3)
                cancel_settings_replay(coordinator)
                await asyncio.wait([task])

        assert task.cancelled()
        assert coordinator._settings_replay_history.days == {}
        assert not _history_file(tmp_path).exists()

    @pytest.mark.asyncio
    async def test_a_replay_that_fails_is_logged_and_leaves_no_day(
        self, tmp_path: Path
    ) -> None:
        """A failure here must never reach a cycle."""
        coordinator = _coordinator_state(tmp_path)

        def broken(request: SettingsReplayRequest, cancelled: Any) -> DayReplay:
            raise RuntimeError("boom")

        with (
            patch.object(coordinator_settings_replay, "replay_day", broken),
            patch.object(coordinator_settings_replay, "async_log") as log,
        ):
            await start_settings_replay(coordinator, _day_request())
            await _finish(coordinator)

        assert coordinator._settings_replay_history.days == {}
        assert log.call_args.args[0] == "error"


class TestStopping:
    @pytest.mark.asyncio
    async def test_unloading_stops_the_replay_before_its_next_run(
        self, tmp_path: Path
    ) -> None:
        """The thread is told to stop; a half-replayed day is not kept."""
        coordinator = _coordinator_state(tmp_path)
        running = threading.Event()
        finish = threading.Event()
        seen: list[bool] = []

        def slow(request: SettingsReplayRequest, cancelled: Callable[[], bool]) -> None:
            running.set()
            finish.wait(timeout=10.0)
            seen.append(cancelled())

        with patch.object(coordinator_settings_replay, "replay_day", slow):
            await start_settings_replay(coordinator, _day_request())
            task = coordinator._settings_replay_task
            assert task is not None
            await asyncio.to_thread(running.wait, 10.0)

            cancel_settings_replay(coordinator)

            assert coordinator._settings_replay_task is None
            assert coordinator._settings_replay_cancel is not None
            assert coordinator._settings_replay_cancel.is_set()
            with pytest.raises(asyncio.CancelledError):
                await task
            finish.set()
            for _ in range(1000):
                if seen:
                    break
                await asyncio.sleep(0.01)

        assert seen == [True]
        assert coordinator._settings_replay_history.days == {}

    @pytest.mark.asyncio
    async def test_a_cancelled_replay_keeps_the_days_it_finished(
        self, tmp_path: Path
    ) -> None:
        """The run ends at the first day that returns nothing."""
        coordinator = _coordinator_state(tmp_path)

        def fake(request: SettingsReplayRequest, cancelled: Any) -> DayReplay | None:
            return _result(request.day) if request.day == "2026-06-09" else None

        request = _day_request(
            days=(("2026-06-09", KEYS), (DAY, KEYS), ("2026-06-11", KEYS))
        )
        with patch.object(coordinator_settings_replay, "replay_day", fake):
            await start_settings_replay(coordinator, request)
            await _finish(coordinator)

        assert set(coordinator._settings_replay_history.days) == {"2026-06-09"}

    @pytest.mark.asyncio
    async def test_home_assistant_stopping_stops_the_replay(
        self, tmp_path: Path
    ) -> None:
        """The thread must not keep the process alive for the rest of its run."""
        coordinator = _coordinator_state(tmp_path)
        seen: list[bool] = []

        def fake(request: SettingsReplayRequest, cancelled: Callable[[], bool]) -> None:
            seen.append(cancelled())
            cast(Any, coordinator.hass).is_stopping = True
            seen.append(cancelled())

        with patch.object(coordinator_settings_replay, "replay_day", fake):
            await start_settings_replay(coordinator, _day_request())
            await _finish(coordinator)

        assert seen == [False, True]

    def test_stopping_without_a_replay_does_nothing(self, tmp_path: Path) -> None:
        """Unload runs whether or not a replay was ever started."""
        coordinator = _coordinator_state(tmp_path)

        cancel_settings_replay(coordinator)

        assert coordinator._settings_replay_task is None
        assert coordinator._settings_replay_cancel is None

    @pytest.mark.asyncio
    async def test_stopping_after_a_replay_finished_is_harmless(
        self, tmp_path: Path
    ) -> None:
        """A finished task is not cancelled."""
        coordinator = _coordinator_state(tmp_path)
        with patch.object(
            coordinator_settings_replay, "replay_day", lambda request, cancelled: None
        ):
            await start_settings_replay(coordinator, _day_request())
            await _finish(coordinator)

        cancel_settings_replay(coordinator)

        assert coordinator._settings_replay_task is None


def test_the_start_of_a_day_is_a_recorded_hour() -> None:
    """The synthetic day's keys are whole UTC hours, as the cycle record keys them."""
    assert KEYS[0] == datetime(2026, 6, 10, tzinfo=UTC)
