"""Tests for the settings replay history and its recommendations (issue #1530).

The history turns replayed days into a recommendation per setting.  These
tests pin when it gives one — never from fewer than seven compared days, and
never for a gain within the noise — that the figures it publishes are sums
over the same days for every value, and that the recorded cycles and the
replayed days survive the trip to disk and stay bounded.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from custom_components.hsem.models.settings_replay_history import (
    MAX_DAYS,
    MIN_DAYS,
    MIN_GAIN_SHARE,
    REASON_GAIN_BELOW_THRESHOLD,
    REASON_NOT_ENOUGH_DAYS,
    RETAIN_CYCLE_HOURS,
    SCHEMA_VERSION,
    STATE_CHANGE_RECOMMENDED,
    STATE_COLLECTING,
    STATE_DISABLED,
    STATE_NO_CHANGE,
    WINDOW_DAYS,
    SettingRecommendation,
    SettingsReplayHistory,
    day_replay_as_dict,
    day_replay_from_dict,
    sensor_state,
)
from custom_components.hsem.utils.settings_replay import (
    SETTINGS,
    VALUE_OFF,
    VALUE_ON,
    DayReplay,
)

_TODAY = date(2026, 6, 20)
_HOUR = datetime(2026, 6, 19, 10, tzinfo=UTC)
_CURRENT = {"load_reserve": VALUE_OFF, "terminal_price_tail": VALUE_OFF}


def _day(
    offset: int,
    off: float = 2.0,
    on: float = 1.0,
    *,
    settings: tuple[str, ...] = ("load_reserve", "terminal_price_tail"),
) -> DayReplay:
    """Return the replay of the day *offset* days before today."""
    return DayReplay(
        day=(_TODAY - timedelta(days=offset)).isoformat(),
        cycles=24,
        regrets={key: {VALUE_OFF: off, VALUE_ON: on} for key in settings},
        recorded=dict.fromkeys(settings, VALUE_OFF),
        seconds=42.0,
    )


def _history(*days: DayReplay) -> SettingsReplayHistory:
    history = SettingsReplayHistory()
    for day in days:
        history.add(day)
    return history


def _reserve(
    history: SettingsReplayHistory, current: str = VALUE_OFF
) -> SettingRecommendation:
    """Return the load reserve's recommendation."""
    found = history.recommendations(_TODAY, {**_CURRENT, "load_reserve": current})
    return found[0]


class TestRecommendation:
    def test_a_cheaper_value_is_recommended_from_seven_days_on(self) -> None:
        """The gain per day is the mean difference over the compared days."""
        history = _history(*(_day(offset) for offset in range(1, MIN_DAYS + 1)))

        found = _reserve(history)

        assert found.key == "load_reserve"
        assert found.option == "hsem_load_reserve_enabled"
        assert found.current == VALUE_OFF
        assert found.recommended == VALUE_ON
        assert found.changes
        assert found.days == MIN_DAYS
        assert found.estimated_gain_per_day == pytest.approx(1.0)
        assert found.regret_per_day == pytest.approx({VALUE_OFF: 2.0, VALUE_ON: 1.0})
        assert (found.days_better, found.days_worse) == (MIN_DAYS, 0)
        assert found.reason is None

    def test_fewer_than_seven_days_give_no_recommendation(self) -> None:
        """Six days are reported, not acted on."""
        history = _history(*(_day(offset) for offset in range(1, MIN_DAYS)))

        found = _reserve(history)

        assert found.recommended is None
        assert not found.changes
        assert found.reason == REASON_NOT_ENOUGH_DAYS
        assert found.days == MIN_DAYS - 1
        assert found.regret_per_day == pytest.approx({VALUE_OFF: 2.0, VALUE_ON: 1.0})
        assert found.estimated_gain_per_day == pytest.approx(0.0)

    def test_no_day_at_all(self) -> None:
        """Nothing replayed yet is the same reason, with no figures."""
        found = _reserve(SettingsReplayHistory())

        assert found.recommended is None
        assert found.reason == REASON_NOT_ENOUGH_DAYS
        assert found.days == 0
        assert found.regret_per_day == {}

    def test_the_current_value_is_kept_when_it_is_the_cheapest(self) -> None:
        """A setting that is already right is a recommendation too."""
        history = _history(*(_day(offset) for offset in range(1, 10)))

        found = _reserve(history, current=VALUE_ON)

        assert found.recommended == VALUE_ON
        assert not found.changes
        assert found.reason is None
        assert found.estimated_gain_per_day == pytest.approx(0.0)
        assert (found.days_better, found.days_worse) == (0, 9)

    def test_a_tie_keeps_the_current_value(self) -> None:
        """Equal regrets are no reason to change anything."""
        history = _history(*(_day(offset, 2.0, 2.0) for offset in range(1, 10)))

        found = _reserve(history)

        assert found.recommended == VALUE_OFF
        assert found.reason is None
        assert (found.days_better, found.days_worse) == (0, 0)

    def test_a_gain_within_the_noise_is_not_recommended(self) -> None:
        """Less than the threshold share of the current regret is named, not acted on."""
        gain = 2.0 * MIN_GAIN_SHARE * 0.9
        history = _history(*(_day(offset, 2.0, 2.0 - gain) for offset in range(1, 10)))

        found = _reserve(history)

        assert found.recommended == VALUE_OFF
        assert not found.changes
        assert found.reason == REASON_GAIN_BELOW_THRESHOLD
        assert found.estimated_gain_per_day == pytest.approx(0.0)
        assert found.regret_per_day[VALUE_ON] == pytest.approx(2.0 - gain)

    @pytest.mark.parametrize(("off", "on"), [(0.0, -0.001), (-0.02, -0.021)])
    def test_a_current_value_with_nothing_left_to_recover_is_kept(
        self, off: float, on: float
    ) -> None:
        """A share of a regret that is zero or below is no threshold."""
        history = _history(*(_day(offset, off, on) for offset in range(1, 10)))

        found = _reserve(history)

        assert found.recommended == VALUE_OFF
        assert not found.changes
        assert found.reason == REASON_GAIN_BELOW_THRESHOLD

    def test_a_gain_just_above_the_threshold_is_recommended(self) -> None:
        """The threshold is a share of what the current value left on the table."""
        gain = 2.0 * MIN_GAIN_SHARE * 1.1
        history = _history(*(_day(offset, 2.0, 2.0 - gain) for offset in range(1, 10)))

        found = _reserve(history)

        assert found.recommended == VALUE_ON
        assert found.estimated_gain_per_day == pytest.approx(gain)

    def test_the_figures_are_sums_not_a_mean_of_days_won(self) -> None:
        """One expensive day can outweigh several cheap ones."""
        days = [_day(offset, 1.0, 1.2) for offset in range(1, 8)]
        days.append(_day(8, 10.0, 1.0))
        history = _history(*days)

        found = _reserve(history)

        assert found.recommended == VALUE_ON
        assert (found.days_better, found.days_worse) == (1, 7)
        assert found.estimated_gain_per_day == pytest.approx((17.0 - 9.4) / 8)

    def test_only_the_window_before_today_counts(self) -> None:
        """Today and days older than the window are left out."""
        history = _history(
            _day(0, 100.0, 0.0),
            *(_day(offset) for offset in range(1, WINDOW_DAYS + 1)),
            _day(WINDOW_DAYS + 1, 100.0, 0.0),
        )

        found = _reserve(history)

        assert found.days == WINDOW_DAYS
        assert found.estimated_gain_per_day == pytest.approx(1.0)

    def test_a_day_without_the_setting_is_not_counted_for_it(self) -> None:
        """A replay that ran out of time compares what it finished."""
        history = _history(
            *(_day(offset) for offset in range(1, 7)),
            _day(7, settings=("load_reserve",)),
        )

        reserve, tail = history.recommendations(_TODAY, _CURRENT)

        assert reserve.days == 7
        assert reserve.recommended == VALUE_ON
        assert tail.days == 6
        assert tail.recommended is None

    def test_a_day_without_a_comparison_is_not_counted(self) -> None:
        """A reason is not a zero."""
        history = _history(
            *(_day(offset) for offset in range(1, 7)),
            DayReplay(day=(_TODAY - timedelta(days=7)).isoformat(), reason="x"),
        )

        assert _reserve(history).days == 6

    def test_a_value_the_days_do_not_know_gives_no_recommendation(self) -> None:
        """The current value must be one that was replayed."""
        history = _history(*(_day(offset) for offset in range(1, 10)))

        found = _reserve(history, current="auto")

        assert found.recommended is None
        assert found.reason == REASON_NOT_ENOUGH_DAYS

    def test_one_entry_per_setting_that_has_a_current_value(self) -> None:
        """Settings follow the order of the replay's registry."""
        history = SettingsReplayHistory()

        assert [one.key for one in history.recommendations(_TODAY, _CURRENT)] == [
            setting.key for setting in SETTINGS
        ]
        assert [
            one.key
            for one in history.recommendations(_TODAY, {"terminal_price_tail": "off"})
        ] == ["terminal_price_tail"]


class TestSensorState:
    def test_the_state_follows_the_recommendations(self) -> None:
        """Disabled, collecting, no change, change recommended."""
        collecting = _history(_day(1)).recommendations(_TODAY, _CURRENT)
        full = _history(*(_day(offset) for offset in range(1, 10)))
        change = full.recommendations(_TODAY, _CURRENT)
        settled = full.recommendations(_TODAY, dict.fromkeys(_CURRENT, VALUE_ON))

        assert sensor_state(False, change) == STATE_DISABLED
        assert sensor_state(True, []) == STATE_COLLECTING
        assert sensor_state(True, collecting) == STATE_COLLECTING
        assert sensor_state(True, change) == STATE_CHANGE_RECOMMENDED
        assert sensor_state(True, settled) == STATE_NO_CHANGE

    def test_one_setting_with_enough_days_is_enough(self) -> None:
        """The other may still be collecting."""
        history = _history(
            *(_day(offset, settings=("load_reserve",)) for offset in range(1, 10))
        )

        found = history.recommendations(_TODAY, {**_CURRENT, "load_reserve": VALUE_ON})

        assert sensor_state(True, found) == STATE_NO_CHANGE


class TestAttributes:
    def test_the_attributes_carry_every_setting_and_the_latest_replay(self) -> None:
        """What the sensor publishes is JSON-ready."""
        history = _history(*(_day(offset) for offset in range(1, 10)))
        history.record_cycle(_HOUR, {"now_iso": _HOUR.isoformat()})

        attributes = history.as_sensor_attributes(_TODAY, _CURRENT)

        json.dumps(attributes)
        assert attributes["settings"]["load_reserve"] == {
            "option": "hsem_load_reserve_enabled",
            "current": VALUE_OFF,
            "recommended": VALUE_ON,
            "estimated_gain_per_day": 1.0,
            "days": 9,
            "days_better": 9,
            "days_worse": 0,
            "regret_per_day": {VALUE_OFF: 2.0, VALUE_ON: 1.0},
            "reason": None,
        }
        assert attributes["window_days"] == WINDOW_DAYS
        assert attributes["min_days"] == MIN_DAYS
        assert attributes["min_gain_share"] == pytest.approx(MIN_GAIN_SHARE)
        assert attributes["days_replayed"] == 9
        assert (
            attributes["last_replayed_day"] == (_TODAY - timedelta(days=1)).isoformat()
        )
        assert attributes["last_replay_reason"] is None
        assert attributes["last_replay_seconds"] == pytest.approx(42.0)
        assert attributes["recorded_cycles"] == 1

    def test_an_empty_history_has_no_latest_replay(self) -> None:
        """Before the first night nothing is invented."""
        attributes = SettingsReplayHistory().as_sensor_attributes(_TODAY, _CURRENT)

        assert attributes["days_replayed"] == 0
        assert attributes["last_replayed_day"] is None
        assert attributes["last_replay_reason"] is None
        assert attributes["last_replay_seconds"] is None

    def test_the_latest_replay_may_be_one_without_a_comparison(self) -> None:
        """Its reason is published; it is not a replayed day."""
        history = _history(DayReplay(day="2026-06-19", reason="insufficient_cycles"))

        attributes = history.as_sensor_attributes(_TODAY, _CURRENT)

        assert attributes["last_replay_reason"] == "insufficient_cycles"
        assert attributes["days_replayed"] == 0


class TestCycles:
    def test_the_first_cycle_of_an_hour_is_kept(self) -> None:
        """One planner input per clock hour."""
        history = SettingsReplayHistory()
        late = _HOUR + timedelta(minutes=40)

        assert not history.has_cycle(late)
        assert history.record_cycle(_HOUR + timedelta(minutes=3), {"n": 1})
        assert history.has_cycle(late)
        assert not history.record_cycle(late, {"n": 2})
        assert history.cycles == {_HOUR: {"n": 1}}

    def test_cycles_expire(self) -> None:
        """Two days and a little are enough to replay the day that just ended."""
        history = SettingsReplayHistory()
        for hours in range(RETAIN_CYCLE_HOURS + 10):
            history.record_cycle(_HOUR + timedelta(hours=hours), {"n": hours})

        assert len(history.cycles) == RETAIN_CYCLE_HOURS + 1
        assert min(history.cycles) == _HOUR + timedelta(hours=9)

    def test_a_cycle_stamped_in_the_future_does_not_expire_the_ones_after_it(
        self,
    ) -> None:
        """A clock that was wrong once must not cost every later cycle."""
        history = SettingsReplayHistory()
        ahead = _HOUR + timedelta(days=30)
        history.record_cycle(ahead, {"n": 0})

        assert history.record_cycle(_HOUR, {"n": 1})
        assert history.record_cycle(_HOUR + timedelta(hours=1), {"n": 2})

        assert sorted(history.cycles) == [_HOUR, _HOUR + timedelta(hours=1), ahead]
        assert history.has_cycle(_HOUR)

    def test_replayed_days_are_bounded(self) -> None:
        """The oldest day goes first."""
        history = _history(*(_day(offset) for offset in range(MAX_DAYS + 5)))

        assert len(history.days) == MAX_DAYS
        assert min(history.days) == (_TODAY - timedelta(days=MAX_DAYS - 1)).isoformat()


class TestPersistence:
    def test_a_replayed_day_survives_the_round_trip(self) -> None:
        """Regrets, recorded values and the reason come back."""
        result = _day(1, 2.123456789, 1.0)

        restored = day_replay_from_dict(
            json.loads(json.dumps(day_replay_as_dict(result)))
        )

        assert restored is not None
        assert restored.day == result.day
        assert restored.cycles == 24
        assert restored.recorded == result.recorded
        assert restored.seconds == pytest.approx(42.0)
        assert restored.regrets["load_reserve"] == pytest.approx(
            {VALUE_OFF: 2.123457, VALUE_ON: 1.0}
        )

    @pytest.mark.parametrize(
        "raw",
        [None, [], {"day": "not a date"}, {"reason": "x"}],
    )
    def test_a_damaged_day_is_left_out(self, raw: Any) -> None:
        """Without a date there is no day."""
        assert day_replay_from_dict(raw) is None

    def test_damaged_parts_of_a_day_are_left_out(self) -> None:
        """A regret that is not a number costs its setting, not the day."""
        restored = day_replay_from_dict(
            {
                "day": "2026-06-19",
                "reason": 7,
                "cycles": "many",
                "regrets": {
                    "load_reserve": {VALUE_OFF: "nan", VALUE_ON: 1.0},
                    "terminal_price_tail": {VALUE_OFF: 2.0, VALUE_ON: 1.5},
                    "broken": [1, 2],
                    "empty": {},
                },
                "recorded": ["off"],
            }
        )

        assert restored is not None
        assert restored.reason is None
        assert restored.cycles == 0
        assert restored.recorded == {}
        assert restored.regrets == {
            "terminal_price_tail": {VALUE_OFF: 2.0, VALUE_ON: 1.5}
        }
        assert day_replay_from_dict({"day": "2026-06-19", "regrets": 5}) == DayReplay(
            day="2026-06-19"
        )

    @pytest.mark.asyncio
    async def test_the_history_survives_the_trip_to_disk(self, tmp_path: Path) -> None:
        """Days and cycles are both restored."""
        path = tmp_path / "hsem_settings_replay.json"
        history = _history(_day(1), _day(2))
        history.history_file = str(path)
        history.record_cycle(_HOUR, {"now_iso": _HOUR.isoformat(), "nested": [1, 2]})

        assert await history.save_history()
        restored = SettingsReplayHistory(history_file=str(path))
        await restored.load_history()

        assert json.loads(path.read_text())["schema"] == SCHEMA_VERSION
        assert set(restored.days) == set(history.days)
        assert restored.cycles == history.cycles
        assert _reserve(restored).regret_per_day == pytest.approx(
            _reserve(history).regret_per_day
        )

    @pytest.mark.asyncio
    async def test_nothing_is_read_or_written_without_a_file(self) -> None:
        """Before setup the history has no file."""
        history = _history(_day(1))

        assert not await history.save_history()
        await history.load_history()

        assert set(history.days) == {(_TODAY - timedelta(days=1)).isoformat()}

    @pytest.mark.asyncio
    async def test_what_was_added_during_the_load_wins(self, tmp_path: Path) -> None:
        """The file is older than what the running integration holds."""
        path = tmp_path / "hsem_settings_replay.json"
        stored = _history(_day(1, 9.0, 9.0), _day(2))
        stored.history_file = str(path)
        stored.record_cycle(_HOUR, {"from": "disk"})
        stored.record_cycle(_HOUR - timedelta(hours=1), {"from": "disk"})
        await stored.save_history()

        running = _history(_day(1))
        running.history_file = str(path)
        running.record_cycle(_HOUR, {"from": "memory"})
        await running.load_history()

        assert set(running.days) == set(stored.days)
        assert running.days[_day(1).day].regrets["load_reserve"][VALUE_OFF] == (
            pytest.approx(2.0)
        )
        assert running.cycles == {
            _HOUR: {"from": "memory"},
            _HOUR - timedelta(hours=1): {"from": "disk"},
        }

    def test_a_file_of_another_schema_is_not_read(self) -> None:
        """An unknown layout is not guessed at."""
        data = _history(_day(1)).as_dict()
        data["schema"] = SCHEMA_VERSION + 1

        assert SettingsReplayHistory.from_dict(data).days == {}

    def test_damaged_entries_cost_only_themselves(self) -> None:
        """A bad day or cycle row is skipped."""
        data = _history(_day(1)).as_dict()
        data["days"].append({"day": "nonsense"})
        data["cycles"] = [
            [_HOUR.isoformat(), {"ok": True}],
            ["not a time", {"ok": False}],
            [_HOUR.isoformat()],
            "row",
            [(_HOUR + timedelta(hours=1)).isoformat(), "not a dict"],
            ["2026-06-19T10:00:00", {"naive": True}],
        ]

        restored = SettingsReplayHistory.from_dict(data)

        assert len(restored.days) == 1
        assert restored.cycles == {_HOUR: {"ok": True}}
