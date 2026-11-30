"""Slots the ML model has no data for keep their rolling average (issue #1494)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

from custom_components.hsem.ml.average_fallback import average_fallback_kwh
from custom_components.hsem.ml.consumption_predictor import MIN_PREDICTION_KWH
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.utils.datetime_utils import utc_key
from tests.ml.test_populator_time_alignment import (
    NOW,
    _cfg,
    _FakeHass,
    _FakePredictor,
    _FakeReader,
    _ha_local_timezone,  # noqa: F401 -- autouse fixture, activated by import
    _history,
    _populate,
    _recommendation,
    _reset_ml_caches,
)

__all__ = ["_ha_local_timezone"]

# Slots 01:00-07:00 at 15 minutes: the night the issue reports.
NIGHT_SLOTS = range(4, 28)


@pytest.fixture(autouse=True)
def _clear_ml_caches() -> Iterator[None]:
    _reset_ml_caches()
    yield
    _reset_ml_caches()


class _Predictor:
    def __init__(self, slots_with_data: set[int]) -> None:
        self._slots = slots_with_data

    def has_slot_data(self, slot: int) -> bool:
        return slot in self._slots


class TestAverageFallbackKwh:
    """The rule that picks the rolling average over the prediction."""

    def test_a_prediction_from_data_stands(self) -> None:
        assert average_fallback_kwh(_Predictor({4}), 4, 0.08, 0.11) is None

    def test_a_slot_without_data_takes_the_average(self) -> None:
        result = average_fallback_kwh(_Predictor(set()), 4, MIN_PREDICTION_KWH, 0.11)
        assert result == pytest.approx(0.11)

    def test_a_prediction_on_the_floor_takes_the_average(self) -> None:
        """Weather or season terms can push a slot with data down to the floor."""
        result = average_fallback_kwh(_Predictor({4}), 4, MIN_PREDICTION_KWH, 0.11)
        assert result == pytest.approx(0.11)

    @pytest.mark.parametrize("average", [0.0, MIN_PREDICTION_KWH, float("nan"), -0.2])
    def test_an_unusable_average_is_not_used(self, average: float) -> None:
        assert average_fallback_kwh(_Predictor(set()), 4, 0.001, average) is None


def _night_recommendations(average: float) -> list[HourlyRecommendation]:
    midnight = (NOW + timedelta(days=1)).replace(hour=0, minute=0)
    return [
        _recommendation(midnight + timedelta(minutes=15 * slot), average)
        for slot in range(32)
    ]


def _floor_at_night(
    _self: _FakePredictor, slot: int, *_args: object
) -> tuple[float, float]:
    """Predict like a model without night data: floor plus 20 % uncertainty."""
    if slot in NIGHT_SLOTS:
        return MIN_PREDICTION_KWH, MIN_PREDICTION_KWH * 0.2
    return 0.3, 0.0


@pytest.mark.asyncio
async def test_night_slots_without_data_keep_the_rolling_average() -> None:
    """01:00-07:00 must not be planned at 0.0011 kWh per quarter (issue #1494)."""
    recs = _night_recommendations(0.085)

    with (
        patch.object(_FakePredictor, "predict_with_std", _floor_at_night),
        patch.object(
            _FakePredictor,
            "has_slot_data",
            staticmethod(lambda slot: slot not in NIGHT_SLOTS),
        ),
    ):
        success, _predictor = await _populate(
            _FakeHass(), _FakeReader({"sensor.import": _history(NOW)}), _cfg(), recs
        )

    assert success is True
    for slot, rec in enumerate(recs):
        expected = 0.085 if slot in NIGHT_SLOTS else 0.3
        assert rec.avg_house_consumption_kwh == pytest.approx(expected), slot


@pytest.mark.asyncio
async def test_sequential_mode_keeps_the_rolling_average_too() -> None:
    recs = _night_recommendations(0.085)

    def floor_at_night(
        _self: _FakePredictor, slot_starts: list[datetime], *_args: object
    ) -> dict[datetime, float]:
        return {
            utc_key(start): (
                MIN_PREDICTION_KWH
                if (start.hour * 60 + start.minute) // 15 in NIGHT_SLOTS
                else 0.3
            )
            for start in slot_starts
        }

    with (
        patch.object(_FakePredictor, "predict_sequential", floor_at_night),
        patch.object(
            _FakePredictor,
            "has_slot_data",
            staticmethod(lambda slot: slot not in NIGHT_SLOTS),
        ),
    ):
        success, _predictor = await _populate(
            _FakeHass(),
            _FakeReader({"sensor.import": _history(NOW)}),
            _cfg(sequential=True),
            recs,
        )

    assert success is True
    assert recs[4].avg_house_consumption_kwh == pytest.approx(0.085)
    assert recs[27].avg_house_consumption_kwh == pytest.approx(0.085)


@pytest.mark.asyncio
async def test_without_a_usable_average_the_prediction_stays() -> None:
    """No average to fall back on: the floor with its buffer is all there is."""
    recs = _night_recommendations(0.0)

    with (
        patch.object(_FakePredictor, "predict_with_std", _floor_at_night),
        patch.object(
            _FakePredictor, "has_slot_data", staticmethod(lambda _slot: False)
        ),
    ):
        success, _predictor = await _populate(
            _FakeHass(), _FakeReader({"sensor.import": _history(NOW)}), _cfg(), recs
        )

    assert success is True
    assert recs[4].avg_house_consumption_kwh == pytest.approx(0.0011)
