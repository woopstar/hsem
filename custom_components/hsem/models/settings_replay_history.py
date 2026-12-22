"""Recorded planner cycles and the settings replays made from them (issue #1530).

The history keeps two things and persists them together:

- **cycles** — the planner input of the first plan of each clock hour, for
  the last two days.  A completed day is replayed from them once
  (``utils/settings_replay.py``) and they are then left to expire;
- **days** — the result of each replayed day: what the day would have cost
  above perfect hindsight with each value of each setting.

:meth:`SettingsReplayHistory.recommendations` sums those results over the
last :data:`WINDOW_DAYS` days.  A setting gets a recommendation only from
:data:`MIN_DAYS` compared days on, and a change is recommended only when it
would have recovered at least :data:`MIN_GAIN_SHARE` of what the current value
left on the table: two replays of one day differ slightly on their own, and a
gain inside that noise is not a reason to change a setting.

No Home Assistant imports.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from custom_components.hsem.utils.persistence import (
    async_load_history,
    aware_datetime_from_iso,
    finite_float,
    write_json_history_file,
)
from custom_components.hsem.utils.settings_replay import (
    SETTINGS,
    DayReplay,
    hour_key,
)

#: Version of the history file.  A file of another version is not read.
SCHEMA_VERSION = 1

#: How long a recorded cycle is kept.  Two days and a little, as the
#: performance tracker keeps its slots: a completed local day is at most 25
#: hours long and may only be replayed some hours after it ended.
RETAIN_CYCLE_HOURS = 50

#: Replayed days kept.
MAX_DAYS = 60

#: Completed local days before today a recommendation is summed over.
WINDOW_DAYS = 14

#: Fewest compared days a recommendation is given from.
MIN_DAYS = 7

#: Least share of the current value's regret a change must recover before it
#: is recommended.
MIN_GAIN_SHARE = 0.05

#: Why a setting has no recommendation: too few compared days.
REASON_NOT_ENOUGH_DAYS = "not_enough_days"
#: Why the cheaper value is not recommended: the gain is within the noise, or
#: the current value left nothing to recover.
REASON_GAIN_BELOW_THRESHOLD = "gain_below_threshold"

#: The sensor's states.
STATE_DISABLED = "disabled"
STATE_COLLECTING = "collecting"
STATE_NO_CHANGE = "no_change"
STATE_CHANGE_RECOMMENDED = "change_recommended"

_MONEY_DIGITS = 4


@dataclass(frozen=True)
class SettingRecommendation:
    """What the replayed days say about one setting.

    Attributes:
        key: The setting's name.
        option: The config option that holds it.
        current: The value in use now.
        recommended: The value to use, ``None`` without enough days.  Equal to
            ``current`` when no change is worth making.
        days: Compared days behind the figures.
        regret_per_day: Value → mean cost above perfect hindsight per day.
        estimated_gain_per_day: What the recommended value would have saved
            per day against the current one; 0 when they are the same.
        days_better: Days on which the cheapest other value beat the current
            one.
        days_worse: Days on which it was dearer.
        reason: Why there is no recommendation, or why the cheaper value is
            not recommended; else ``None``.
    """

    key: str
    option: str
    current: str
    recommended: str | None = None
    days: int = 0
    regret_per_day: Mapping[str, float] = field(default_factory=dict)
    estimated_gain_per_day: float = 0.0
    days_better: int = 0
    days_worse: int = 0
    reason: str | None = None

    @property
    def changes(self) -> bool:
        """Return whether another value than the current one is recommended."""
        return self.recommended is not None and self.recommended != self.current

    def as_dict(self) -> dict[str, Any]:
        """Return the recommendation as sensor attributes."""
        return {
            "option": self.option,
            "current": self.current,
            "recommended": self.recommended,
            "estimated_gain_per_day": round(self.estimated_gain_per_day, _MONEY_DIGITS),
            "days": self.days,
            "days_better": self.days_better,
            "days_worse": self.days_worse,
            "regret_per_day": {
                value: round(regret, _MONEY_DIGITS)
                for value, regret in self.regret_per_day.items()
            },
            "reason": self.reason,
        }


def _regrets_from_dict(raw: Any) -> dict[str, dict[str, float]]:
    """Rebuild stored regrets, leaving out anything that is not a number."""
    regrets: dict[str, dict[str, float]] = {}
    if not isinstance(raw, dict):
        return regrets
    for setting, values in raw.items():
        if not isinstance(values, dict):
            continue
        numbers = {str(value): finite_float(regret) for value, regret in values.items()}
        if numbers and None not in numbers.values():
            regrets[str(setting)] = {
                value: regret for value, regret in numbers.items() if regret is not None
            }
    return regrets


def day_replay_as_dict(result: DayReplay) -> dict[str, Any]:
    """Return a replayed day as a plain dict for JSON serialisation."""
    return {
        "day": result.day,
        "reason": result.reason,
        "cycles": result.cycles,
        "regrets": {
            setting: {value: round(regret, 6) for value, regret in values.items()}
            for setting, values in result.regrets.items()
        },
        "recorded": dict(result.recorded),
        "seconds": round(result.seconds, 1),
    }


def day_replay_from_dict(raw: Any) -> DayReplay | None:
    """Rebuild a stored replayed day, or ``None`` when it is not usable."""
    if not isinstance(raw, dict):
        return None
    day = raw.get("day")
    try:
        date.fromisoformat(str(day))
    except ValueError:
        return None
    reason = raw.get("reason")
    recorded = raw.get("recorded")
    return DayReplay(
        day=str(day),
        reason=reason if isinstance(reason, str) else None,
        cycles=int(finite_float(raw.get("cycles")) or 0),
        regrets=_regrets_from_dict(raw.get("regrets")),
        recorded=(
            {str(key): str(value) for key, value in recorded.items()}
            if isinstance(recorded, dict)
            else {}
        ),
        seconds=finite_float(raw.get("seconds")) or 0.0,
    )


@dataclass
class SettingsReplayHistory:
    """Recorded planner cycles and replayed days, with their own history file.

    Attributes:
        cycles: The serialised planner input of the first plan of each clock
            hour, by the hour's UTC start.
        days: Replayed days by ISO date.
        history_file: Path of the JSON history file.
    """

    cycles: dict[datetime, dict[str, Any]] = field(default_factory=dict)
    days: dict[str, DayReplay] = field(default_factory=dict)
    history_file: str = ""

    def has_cycle(self, at: datetime) -> bool:
        """Return whether the clock hour *at* is in already has its cycle."""
        return hour_key(at) in self.cycles

    def record_cycle(self, at: datetime, planner_input: dict[str, Any]) -> bool:
        """Keep the planner input built at *at* when its hour has none yet.

        Cycles older than :data:`RETAIN_CYCLE_HOURS` are dropped.

        Args:
            at: When the planner input was built (timezone-aware).
            planner_input: The serialised planner input.

        Returns:
            Whether the cycle was kept.
        """
        key = hour_key(at)
        if key in self.cycles:
            return False
        self.cycles[key] = planner_input
        # Counted from this cycle, not from the newest: one stamped in the
        # future by a wrong clock must not expire every cycle after it.
        cutoff = key - timedelta(hours=RETAIN_CYCLE_HOURS)
        for old in [hour for hour in self.cycles if hour < cutoff]:
            del self.cycles[old]
        return True

    def add(self, result: DayReplay) -> None:
        """Keep a replayed day, dropping the oldest beyond :data:`MAX_DAYS`."""
        self.days[result.day] = result
        for old in sorted(self.days)[:-MAX_DAYS]:
            del self.days[old]

    def recommendations(
        self, today: date, current: Mapping[str, str]
    ) -> list[SettingRecommendation]:
        """Return what the replayed days say about each setting.

        Args:
            today: The current local day; it is not part of the window.
            current: Setting → the value in use now.

        Returns:
            One entry per setting in *current*, in the order of
            :data:`~custom_components.hsem.utils.settings_replay.SETTINGS`.
        """
        first = (today - timedelta(days=WINDOW_DAYS)).isoformat()
        window = [
            result
            for day, result in sorted(self.days.items())
            if first <= day < today.isoformat()
        ]
        found: list[SettingRecommendation] = []
        for setting in SETTINGS:
            value = current.get(setting.key)
            if value is None:
                continue
            compared = [
                result.regrets[setting.key]
                for result in window
                if set(result.regrets.get(setting.key, ())) == set(setting.values)
            ]
            found.append(_recommend(setting.key, setting.option, value, compared))
        return found

    def as_sensor_attributes(
        self, today: date, current: Mapping[str, str]
    ) -> dict[str, Any]:
        """Return the recommendations and the latest replay as attributes.

        Args:
            today: The current local day.
            current: Setting → the value in use now.
        """
        latest = self.days[max(self.days)] if self.days else None
        return {
            "settings": {
                found.key: found.as_dict()
                for found in self.recommendations(today, current)
            },
            "window_days": WINDOW_DAYS,
            "min_days": MIN_DAYS,
            "min_gain_share": MIN_GAIN_SHARE,
            "days_replayed": sum(1 for result in self.days.values() if result.regrets),
            "last_replayed_day": None if latest is None else latest.day,
            "last_replay_reason": None if latest is None else latest.reason,
            "last_replay_seconds": None if latest is None else round(latest.seconds, 1),
            "recorded_cycles": len(self.cycles),
        }

    def as_dict(self) -> dict[str, Any]:
        """Return the history as a plain dict for JSON serialisation."""
        return {
            "schema": SCHEMA_VERSION,
            "days": [day_replay_as_dict(self.days[day]) for day in sorted(self.days)],
            "cycles": [
                [hour.isoformat(), self.cycles[hour]] for hour in sorted(self.cycles)
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SettingsReplayHistory:
        """Create a history from a deserialised file, leaving out bad entries."""
        history = cls()
        if data.get("schema") != SCHEMA_VERSION:
            return history
        for raw in data.get("days") or []:
            result = day_replay_from_dict(raw)
            if result is not None:
                history.add(result)
        for row in data.get("cycles") or []:
            if not isinstance(row, list) or len(row) != 2:
                continue
            hour = aware_datetime_from_iso(row[0])
            if hour is not None and isinstance(row[1], dict):
                history.record_cycle(hour, row[1])
        return history

    async def save_history(self) -> bool:
        """Persist the history to disk atomically.

        Returns:
            ``True`` if the state was written.
        """
        if not self.history_file:
            return False
        return await asyncio.to_thread(
            write_json_history_file, Path(self.history_file), self.as_dict()
        )

    async def load_history(self) -> None:
        """Restore the history from its file, if there is one."""
        if not self.history_file:
            return
        await async_load_history(Path(self.history_file), self._merge_loaded)

    def _merge_loaded(self, data: dict[str, Any]) -> None:
        """Merge a loaded history file into what is already held."""
        # What was added while the file was being read is newer than the file.
        loaded = SettingsReplayHistory.from_dict(data)
        self.days = {**loaded.days, **self.days}
        for hour, cycle in loaded.cycles.items():
            self.record_cycle(hour, cycle)


def _recommend(
    key: str, option: str, current: str, compared: list[Mapping[str, float]]
) -> SettingRecommendation:
    """Return the recommendation for one setting from its compared days.

    Args:
        key: The setting's name.
        option: The config option that holds it.
        current: The value in use now.
        compared: Per day, value → regret, for the days that have every value.
    """
    days = len(compared)
    if days == 0 or current not in compared[0]:
        return SettingRecommendation(
            key=key, option=option, current=current, reason=REASON_NOT_ENOUGH_DAYS
        )
    totals = {
        value: sum(regrets[value] for regrets in compared) for value in compared[0]
    }
    per_day = {value: total / days for value, total in totals.items()}
    # The cheapest of the other values; the current one wins a tie.
    other = min((value for value in totals if value != current), key=totals.__getitem__)
    described = SettingRecommendation(
        key=key,
        option=option,
        current=current,
        days=days,
        regret_per_day=per_day,
        days_better=sum(1 for r in compared if r[other] < r[current] - 1e-9),
        days_worse=sum(1 for r in compared if r[other] > r[current] + 1e-9),
    )
    if days < MIN_DAYS:
        return replace(described, reason=REASON_NOT_ENOUGH_DAYS)
    gain = totals[current] - totals[other]
    if gain <= 1e-9:
        return replace(described, recommended=current)
    # A share of nothing is no threshold: a current value at or below the
    # oracle left nothing to recover, whatever the other value scored.
    if totals[current] <= 1e-9 or gain < MIN_GAIN_SHARE * totals[current]:
        return replace(
            described, recommended=current, reason=REASON_GAIN_BELOW_THRESHOLD
        )
    return replace(described, recommended=other, estimated_gain_per_day=gain / days)


def sensor_state(enabled: bool, found: list[SettingRecommendation]) -> str:
    """Return the recommendation sensor's state.

    Args:
        enabled: Whether the nightly replay is switched on.
        found: The recommendations per setting.
    """
    if not enabled:
        return STATE_DISABLED
    if any(one.changes for one in found):
        return STATE_CHANGE_RECOMMENDED
    if any(one.recommended is not None for one in found):
        return STATE_NO_CHANGE
    return STATE_COLLECTING
