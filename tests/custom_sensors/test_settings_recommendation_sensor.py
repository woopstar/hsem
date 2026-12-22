"""Tests for ``sensor.hsem_settings_recommendation`` (issue #1530).

The sensor reports what the nightly settings replay found.  Its figures here
come from the real producer: the synthetic day is replayed by
``replay_day`` through the coordinator, exactly as a completed day is at
night, and the sensor reads the history that run filled.  Only the planner is
a stand-in, so the expected regrets can be worked out by hand.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo

import pytest

from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.const import EntityCategory

from custom_components.hsem.coordinator_settings_replay import start_settings_replay
from custom_components.hsem.custom_sensors import settings_recommendation_sensor
from custom_components.hsem.custom_sensors.settings_recommendation_sensor import (
    NOTE,
    SETTINGS_RECOMMENDATION_STATES,
    HSEMSettingsRecommendationSensor,
)
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.models.settings_replay_history import (
    MIN_DAYS,
    REASON_NOT_ENOUGH_DAYS,
    STATE_CHANGE_RECOMMENDED,
    STATE_COLLECTING,
    STATE_DISABLED,
    STATE_NO_CHANGE,
    SettingsReplayHistory,
)
from custom_components.hsem.planner.milp_optimizer import is_scipy_available
from custom_components.hsem.utils import settings_replay
from custom_components.hsem.utils.settings_replay import VALUE_OFF, VALUE_ON, DayReplay
from tests.test_coordinator_settings_replay import (
    _coordinator_state,
    _day_request,
    _finish,
    _with_cycles,
)
from tests.utils.settings_replay_days import DAY, FakePlanner

pytestmark = pytest.mark.skipif(not is_scipy_available(), reason="scipy not available")

_TZ = ZoneInfo("Europe/Copenhagen")
_TODAY = date.fromisoformat(DAY) + timedelta(days=1)


@pytest.fixture(autouse=True)
def _today() -> Any:
    """Fix the sensor's clock on the day after the replayed day."""
    now = datetime.combine(_TODAY, datetime.min.time(), tzinfo=_TZ).replace(hour=8)
    with patch.object(settings_recommendation_sensor, "hsem_now", return_value=now):
        yield


async def _replayed_day(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DayReplay:
    """Return the synthetic day as the nightly replay stores it."""
    monkeypatch.setattr(settings_replay, "run_planner", FakePlanner())
    coordinator = _coordinator_state(tmp_path)
    _with_cycles(coordinator)
    await start_settings_replay(coordinator, _day_request())
    await _finish(coordinator)
    return coordinator._settings_replay_history.days[DAY]


def _sensor(
    history: SettingsReplayHistory | None,
    *,
    settings_replay_enabled: bool = True,
    load_reserve_enabled: bool = False,
) -> HSEMSettingsRecommendationSensor:
    """Return the sensor on a coordinator that holds *history*."""
    coordinator = MagicMock()
    coordinator._settings_replay_history = history
    coordinator._cfg = SensorConfig(
        settings_replay_enabled=settings_replay_enabled,
        load_reserve_enabled=load_reserve_enabled,
    )
    coordinator.hass.config.currency = "DKK"
    entry = MagicMock()
    entry.entry_id = "test_entry_id"
    entry.options = {}
    entry.data = {}
    return HSEMSettingsRecommendationSensor(entry, coordinator)


def _nights(result: DayReplay, count: int) -> SettingsReplayHistory:
    """Return a history in which *result* was the outcome of *count* nights."""
    history = SettingsReplayHistory()
    for offset in range(count):
        history.add(
            replace(
                result,
                day=(date.fromisoformat(DAY) - timedelta(days=offset)).isoformat(),
            )
        )
    return history


class TestIdentity:
    def test_it_is_a_diagnostic_enum_sensor(self) -> None:
        """Every state it can take is declared."""
        sensor = _sensor(SettingsReplayHistory())

        assert sensor.entity_id == "sensor.hsem_settings_recommendation"
        assert sensor.unique_id == "hsem_test_entry_id_settings_recommendation_sensor"
        assert sensor.translation_key == "settings_recommendation"
        assert sensor.device_class == SensorDeviceClass.ENUM
        assert sensor.entity_category == EntityCategory.DIAGNOSTIC
        assert sensor.options == list(SETTINGS_RECOMMENDATION_STATES)
        assert sensor.options is not None
        assert set(sensor.options) == {
            STATE_DISABLED,
            STATE_COLLECTING,
            STATE_NO_CHANGE,
            STATE_CHANGE_RECOMMENDED,
        }
        assert sensor.should_poll is False

    def test_the_per_setting_figures_stay_out_of_the_recorder(self) -> None:
        """Only the state and the scalar attributes are recorded (issue #1099)."""
        assert HSEMSettingsRecommendationSensor._unrecorded_attributes == frozenset(
            {"settings", "note"}
        )


class TestStates:
    @pytest.mark.asyncio
    async def test_one_replayed_night_is_collecting(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The first night's figures are shown, not acted on."""
        result = await _replayed_day(tmp_path, monkeypatch)
        sensor = _sensor(_nights(result, 1))

        attributes = sensor.extra_state_attributes
        assert attributes is not None
        reserve = attributes["settings"]["load_reserve"]

        assert sensor.native_value == STATE_COLLECTING
        assert reserve["current"] == VALUE_OFF
        assert reserve["recommended"] is None
        assert reserve["reason"] == REASON_NOT_ENOUGH_DAYS
        assert reserve["days"] == 1
        assert reserve["regret_per_day"][VALUE_OFF] == pytest.approx(
            result.regrets["load_reserve"][VALUE_OFF], abs=1e-4
        )
        assert attributes["last_replayed_day"] == DAY
        assert attributes["days_replayed"] == 1

    @pytest.mark.asyncio
    async def test_seven_nights_recommend_the_cheaper_value(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The gain per day is the replayed difference between the two values."""
        result = await _replayed_day(tmp_path, monkeypatch)
        regrets = result.regrets["load_reserve"]
        sensor = _sensor(_nights(result, MIN_DAYS))

        attributes = sensor.extra_state_attributes
        assert attributes is not None
        reserve = attributes["settings"]["load_reserve"]
        tail = attributes["settings"]["terminal_price_tail"]

        assert sensor.native_value == STATE_CHANGE_RECOMMENDED
        assert reserve["option"] == "hsem_load_reserve_enabled"
        assert reserve["recommended"] == VALUE_ON
        assert reserve["estimated_gain_per_day"] == pytest.approx(
            regrets[VALUE_OFF] - regrets[VALUE_ON], abs=1e-4
        )
        assert reserve["days"] == MIN_DAYS
        assert (reserve["days_better"], reserve["days_worse"]) == (MIN_DAYS, 0)
        # The stand-in planner ignores the price tail: no change there.
        assert tail["recommended"] == VALUE_OFF
        assert tail["estimated_gain_per_day"] == pytest.approx(0.0)
        assert attributes["currency"] == "DKK"
        assert attributes["note"] == NOTE

    @pytest.mark.asyncio
    async def test_a_setting_already_at_the_cheaper_value_needs_no_change(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The same nights with the reserve switched on."""
        result = await _replayed_day(tmp_path, monkeypatch)
        sensor = _sensor(_nights(result, MIN_DAYS), load_reserve_enabled=True)

        attributes = sensor.extra_state_attributes
        assert attributes is not None

        assert sensor.native_value == STATE_NO_CHANGE
        assert attributes["settings"]["load_reserve"]["current"] == VALUE_ON
        assert attributes["settings"]["load_reserve"]["recommended"] == VALUE_ON

    @pytest.mark.asyncio
    async def test_switched_off_it_says_so_and_keeps_what_it_has(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Earlier nights stay readable after the option is turned off."""
        result = await _replayed_day(tmp_path, monkeypatch)
        sensor = _sensor(_nights(result, MIN_DAYS), settings_replay_enabled=False)

        attributes = sensor.extra_state_attributes
        assert attributes is not None

        assert sensor.native_value == STATE_DISABLED
        assert attributes["settings"]["load_reserve"]["recommended"] == VALUE_ON

    def test_before_the_first_night(self) -> None:
        """Nothing replayed yet is collecting, with no figures invented."""
        sensor = _sensor(SettingsReplayHistory())

        attributes = sensor.extra_state_attributes
        assert attributes is not None

        assert sensor.native_value == STATE_COLLECTING
        assert attributes["days_replayed"] == 0
        assert attributes["settings"]["load_reserve"]["regret_per_day"] == {}

    def test_a_coordinator_without_a_history(self) -> None:
        """A half-built coordinator gives a state and no attributes."""
        sensor = _sensor(None)

        assert sensor.native_value == STATE_DISABLED
        assert sensor.extra_state_attributes is None
