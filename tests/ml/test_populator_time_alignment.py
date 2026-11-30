"""Regression tests for ML populator source, cache, and physical-time safety."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from homeassistant.const import UnitOfEnergy, UnitOfTemperature
from homeassistant.core import HomeAssistant

from custom_components.hsem.ml import (
    history_cache,
    history_status,
    populator,
    weather_features,
)
from custom_components.hsem.ml.consumption_predictor import ConsumptionPredictor
from custom_components.hsem.ml.history_reader import (
    INSUFFICIENT_HISTORY_RETRY,
    HistoryReader,
    HistoryResult,
)
from custom_components.hsem.ml.history_status import MLHistoryState
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.datetime_utils import slot_key, utc_key

STOCKHOLM = ZoneInfo("Europe/Stockholm")
NOW = datetime(2026, 8, 20, 12, 0, tzinfo=STOCKHOLM)

type _HistorySample = tuple[datetime, int, float]
type _TrainingContext = tuple[
    str, str | None, bool, int, int, str | None, str | None, float | None
]


class _FakeUnits:
    def __init__(self, wind_speed_unit: str) -> None:
        self.wind_speed_unit = wind_speed_unit


class _FakeConfig:
    def __init__(self, wind_speed_unit: str) -> None:
        self.units = _FakeUnits(wind_speed_unit)


class _FakeStates:
    def __init__(self, states: dict[str, Any]) -> None:
        self._states = states

    def get(self, entity_id: str) -> Any | None:
        return self._states.get(entity_id)


class _FakeHass:
    def __init__(
        self,
        *,
        states: dict[str, Any] | None = None,
        wind_speed_unit: str = "km/h",
    ) -> None:
        self.states = _FakeStates(states or {})
        self.config = _FakeConfig(wind_speed_unit)

    async def async_add_executor_job(
        self,
        target: Callable[..., Any],
        *args: Any,
    ) -> Any:
        return target(*args)


class _FakeReader:
    def __init__(
        self,
        histories: dict[str, list[_HistorySample]],
        *,
        actuals: dict[str, dict[datetime, float]] | None = None,
        temperatures: dict[str, list[tuple[datetime, float]]] | None = None,
        wind_speeds: dict[str, list[tuple[datetime, float]]] | None = None,
    ) -> None:
        self.histories = histories
        self.actuals = actuals or {}
        self.temperatures = temperatures or {}
        self.wind_speeds = wind_speeds or {}
        # Entity -> ``ready_at`` reported alongside an insufficient read.
        self.ready_at: dict[str, datetime] = {}
        # Entity -> unit reported by ``resolve_unit`` (``None`` = unit-less).
        self.units: dict[str, str | None] = {}
        self.unit_calls: list[str] = []
        self.energy_calls: list[str] = []
        self.energy_call_kwargs: list[dict[str, object]] = []
        self.actual_calls: list[str] = []
        self.actual_call_kwargs: list[dict[str, object]] = []
        self.temperature_calls: list[str] = []
        self.temperature_call_kwargs: list[dict[str, object]] = []
        self.wind_calls: list[tuple[str, str]] = []

    async def resolve_unit(self, entity_id: str) -> str | None:
        self.unit_calls.append(entity_id)
        return self.units.get(entity_id, UnitOfEnergy.KILO_WATT_HOUR)

    async def read_energy_history(
        self,
        entity_id: str,
        **kwargs: object,
    ) -> HistoryResult[_HistorySample]:
        self.energy_calls.append(entity_id)
        self.energy_call_kwargs.append(kwargs)
        samples = list(self.histories.get(entity_id, []))
        since = kwargs.get("since")
        if isinstance(since, datetime):
            # Like the real reader: only slots after the anchor's slot.
            samples = [s for s in samples if utc_key(s[0]) > slot_key(since, 15)]
        anchor = (samples[-1][0], samples[-1][2]) if samples else None
        return HistoryResult(samples, self.ready_at.get(entity_id), anchor)

    async def read_today_actuals(
        self,
        entity_id: str,
        **kwargs: object,
    ) -> dict[datetime, float]:
        self.actual_calls.append(entity_id)
        self.actual_call_kwargs.append(kwargs)
        return dict(self.actuals.get(entity_id, {}))

    async def read_instantaneous_history(
        self,
        entity_id: str,
        **kwargs: object,
    ) -> HistoryResult[tuple[datetime, float]]:
        self.temperature_calls.append(entity_id)
        self.temperature_call_kwargs.append(kwargs)
        return HistoryResult(
            list(self.temperatures.get(entity_id, [])), self.ready_at.get(entity_id)
        )

    async def read_instantaneous_attribute_history(
        self,
        entity_id: str,
        attribute: str,
        **_kwargs: object,
    ) -> HistoryResult[tuple[datetime, float]]:
        self.wind_calls.append((entity_id, attribute))
        return HistoryResult(
            list(self.wind_speeds.get(entity_id, [])), self.ready_at.get(entity_id)
        )


class _FakePredictor:
    def __init__(
        self,
        decay_days: float = 7.0,
        alpha: float = 1.0,
        slots_per_day: int = 96,
        retrain_min_new_samples: int = 4,
        use_temperature: bool = False,
        use_sequential: bool = False,
        use_wind_chill: bool = False,
        wind_chill_reference_temperature: float = 18.0,
        *,
        trained: bool = False,
        remain_untrained: bool = False,
    ) -> None:
        del alpha, retrain_min_new_samples
        self.decay_days = decay_days
        self.slots_per_day = slots_per_day
        self.use_temperature = use_temperature
        self.use_sequential = use_sequential
        self.use_wind_chill = use_wind_chill
        self.wind_chill_reference_temperature = wind_chill_reference_temperature
        self.trained = trained
        self.remain_untrained = remain_untrained
        self.training_context: _TrainingContext | None = None
        self.actual_history_days = 0.0
        self.last_fit_samples = 0
        self.group_count = 0
        self.last_fit_time: datetime | None = NOW if trained else None
        self._raw_groups: dict[tuple[int, int], list[tuple[float, float]]] = {}
        self.training_histories: list[list[_HistorySample]] = []
        self.training_temperatures: list[dict[datetime, float] | None] = []
        self.training_wind_speeds: list[dict[datetime, float] | None] = []
        self.prediction_temperatures: list[float | None] = []
        self.prediction_wind_speeds: list[float | None] = []
        self.prediction_requests: list[tuple[int, int]] = []
        self.sequential_requests: list[list[datetime]] = []
        self.sequential_temperature_requests: list[dict[datetime, float] | None] = []
        self.sequential_wind_requests: list[dict[datetime, float] | None] = []
        self.forecast_temperature_slots_used = 0
        self.fallback_temperature_slots_used = 0
        self.forecast_wind_slots_used = 0
        self.fallback_wind_slots_used = 0

    def train(
        self,
        history: list[_HistorySample],
        reference_time: datetime,
        temperatures: dict[datetime, float] | None,
        wind_speeds: dict[datetime, float] | None = None,
    ) -> None:
        self.training_histories.append(list(history))
        self.training_temperatures.append(
            dict(temperatures) if temperatures is not None else None
        )
        self.training_wind_speeds.append(
            dict(wind_speeds) if wind_speeds is not None else None
        )
        if self.remain_untrained:
            return
        self.trained = True
        self.last_fit_samples = len(history)
        self.group_count = len(
            {(timestamp.weekday(), slot) for timestamp, slot, _ in history}
        )
        self.last_fit_time = reference_time

    def predict_with_std(
        self,
        _slot: int,
        _day_offset: int,
        _reference_time: datetime,
        temperature: float | None,
        wind_speed: float | None = None,
    ) -> tuple[float, float]:
        self.prediction_temperatures.append(temperature)
        self.prediction_wind_speeds.append(wind_speed)
        self.prediction_requests.append((_slot, _day_offset))
        return 0.5, 0.0

    def predict_sequential(
        self,
        slot_starts: list[datetime],
        temperatures: dict[datetime, float] | None,
        wind_speeds: dict[datetime, float] | None = None,
    ) -> dict[datetime, float]:
        self.sequential_requests.append(list(slot_starts))
        self.sequential_temperature_requests.append(
            dict(temperatures) if temperatures is not None else None
        )
        self.sequential_wind_requests.append(
            dict(wind_speeds) if wind_speeds is not None else None
        )
        return {
            utc_key(start): (index + 1) / 10 for index, start in enumerate(slot_starts)
        }

    @staticmethod
    def _weighted_std(_samples: list[tuple[float, float]]) -> float:
        return 0.0

    @staticmethod
    def has_slot_data(_slot: int) -> bool:
        return True


@pytest.fixture(autouse=True)
def _ha_local_timezone():
    def as_stockholm(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=STOCKHOLM)
        return value.astimezone(STOCKHOLM)

    with patch(
        "custom_components.hsem.utils.datetime_utils.dt_util.as_local",
        side_effect=as_stockholm,
    ):
        yield


@pytest.fixture(autouse=True)
def _clear_ml_caches():
    _reset_ml_caches()
    yield
    _reset_ml_caches()


def _reset_ml_caches() -> None:
    populator._processed_history_cache.clear()
    populator._insufficient_history_cache.clear()
    history_status._status_by_key.clear()
    history_cache._energy_history_cache.clear()
    weather_features._temperature_history_cache.clear()
    weather_features._wind_history_cache.clear()
    weather_features._forecast_cache.clear()


def _history(now: datetime, base: float = 1.0) -> list[_HistorySample]:
    return [
        (now - timedelta(days=15), 0, base),
        (now - timedelta(days=14, minutes=15), 1, base + 0.2),
    ]


def _cfg(
    *,
    energy_entity: str = "sensor.import",
    export_entity: str | None = None,
    net: bool = False,
    temperature_entity: str | None = None,
    history_days: int = 14,
    sequential: bool = False,
) -> SensorConfig:
    cfg = SensorConfig()
    cfg.recommendation_interval_minutes = 15
    cfg.ml_consumption_energy_entity = energy_entity
    cfg.grid_export_energy_entity = export_entity
    cfg.ml_consumption_net_consumption = net
    cfg.ml_consumption_temperature_entity = temperature_entity
    cfg.ml_consumption_history_days = history_days
    cfg.ml_consumption_sequential = sequential
    return cfg


def _training_context(
    cfg: SensorConfig,
    *,
    use_temperature: bool,
    use_wind: bool = False,
) -> _TrainingContext:
    energy_entity = cfg.ml_consumption_energy_entity or cfg.grid_import_energy_entity
    assert energy_entity is not None
    return (
        energy_entity,
        cfg.grid_export_energy_entity if cfg.ml_consumption_net_consumption else None,
        cfg.ml_consumption_net_consumption,
        cfg.recommendation_interval_minutes,
        cfg.ml_consumption_history_days,
        cfg.ml_consumption_temperature_entity if use_temperature else None,
        cfg.ml_consumption_weather_forecast_entity if use_wind else None,
        cfg.ml_consumption_wind_chill_reference_temperature if use_wind else None,
    )


def _recommendation(start: datetime, consumption: float = 9.9) -> HourlyRecommendation:
    return HourlyRecommendation(
        start=start,
        end=start + timedelta(minutes=15),
        avg_house_consumption_kwh=consumption,
        avg_house_consumption_1d_kwh=consumption,
        avg_house_consumption_3d_kwh=consumption,
        avg_house_consumption_7d_kwh=consumption,
        avg_house_consumption_14d_kwh=consumption,
        batteries_charged_kwh=0.0,
        batteries_discharged_kwh=0.0,
        estimated_battery_capacity_kwh=0.0,
        estimated_battery_soc_pct=0.0,
        estimated_cost_currency=0.0,
        estimated_net_consumption_kwh=0.0,
        export_price=0.0,
        grid_export_kwh=0.0,
        grid_import_kwh=0.0,
        import_price=0.0,
        recommendation=None,
        solcast_pv_estimate_kwh=0.0,
    )


async def _populate(
    hass: _FakeHass,
    reader: _FakeReader,
    cfg: SensorConfig,
    recommendations: list[HourlyRecommendation],
    *,
    now: datetime = NOW,
    predictor: _FakePredictor | None = None,
) -> tuple[bool, _FakePredictor | None]:
    with (
        patch.object(populator, "HistoryReader", return_value=reader),
        patch.object(populator, "ConsumptionPredictor", _FakePredictor),
        patch.object(populator, "hsem_now", return_value=now),
    ):
        result = await populator.populate_ml_house_consumption(
            cast(HomeAssistant, hass),
            recommendations,
            cfg,
            cast(ConsumptionPredictor | None, predictor),
        )
    return cast(tuple[bool, _FakePredictor | None], result)


@pytest.mark.asyncio
async def test_processed_cache_is_config_keyed_and_predictor_resets_with_source() -> (
    None
):
    hass = _FakeHass()
    reader = _FakeReader(
        {
            "sensor.import": [
                *_history(NOW, 1.0),
                (NOW - timedelta(days=1), 2, 3.0),
            ],
            "sensor.export": _history(NOW, 0.2),
            "sensor.other": _history(NOW, 2.0),
        }
    )
    net_cfg = _cfg(export_entity="sensor.export", net=True)

    success, net_predictor = await _populate(hass, reader, net_cfg, [])

    assert success is True
    assert net_predictor is not None
    assert [sample[2] for sample in net_predictor.training_histories[-1]] == [
        0.8,
        0.8,
    ]
    assert reader.energy_calls == ["sensor.import", "sensor.export"]

    success, cached_predictor = await _populate(
        hass,
        reader,
        net_cfg,
        [],
        predictor=net_predictor,
    )

    assert success is True
    assert cached_predictor is net_predictor
    assert cached_predictor is not None
    assert [sample[2] for sample in cached_predictor.training_histories[-1]] == [
        0.8,
        0.8,
    ]
    assert reader.energy_calls == ["sensor.import", "sensor.export"]

    gross_cfg = _cfg()
    success, gross_predictor = await _populate(
        hass,
        reader,
        gross_cfg,
        [],
        predictor=net_predictor,
    )

    assert success is True
    assert gross_predictor is not None
    assert gross_predictor is not net_predictor
    assert [sample[2] for sample in gross_predictor.training_histories[-1]] == [
        1.0,
        1.2,
        3.0,
    ]
    assert reader.energy_calls == [
        "sensor.import",
        "sensor.export",
        "sensor.import",
    ]

    other_cfg = _cfg(energy_entity="sensor.other")
    success, other_predictor = await _populate(
        hass,
        reader,
        other_cfg,
        [],
        predictor=gross_predictor,
    )

    assert success is True
    assert other_predictor is not None
    assert other_predictor is not gross_predictor
    assert [sample[2] for sample in other_predictor.training_histories[-1]] == [
        2.0,
        2.2,
    ]
    assert reader.energy_calls[-1] == "sensor.other"


@pytest.mark.asyncio
async def test_net_mode_fails_closed_when_export_history_is_unavailable() -> None:
    cfg = _cfg(export_entity="sensor.export", net=True)
    reader = _FakeReader({"sensor.import": _history(NOW)})
    recommendation = _recommendation(NOW + timedelta(minutes=15))

    success, predictor = await _populate(
        _FakeHass(),
        reader,
        cfg,
        [recommendation],
    )

    assert success is False
    assert predictor is None
    assert recommendation.avg_house_consumption_kwh == 9.9
    assert reader.energy_calls == ["sensor.import", "sensor.export"]
    assert reader.actual_calls == []


@pytest.mark.asyncio
async def test_net_mode_fails_closed_without_export_entity_configuration() -> None:
    cfg = _cfg(net=True)
    reader = _FakeReader({"sensor.import": _history(NOW)})

    success, predictor = await _populate(_FakeHass(), reader, cfg, [])

    assert success is False
    assert predictor is None
    assert reader.energy_calls == []


@pytest.mark.asyncio
async def test_temperature_history_is_used_for_training_and_inference() -> None:
    temperature_history = [
        (NOW - timedelta(days=15), 4.0),
        (NOW - timedelta(minutes=5), 11.5),
    ]
    reader = _FakeReader(
        {"sensor.import": _history(NOW)},
        temperatures={"sensor.temperature": temperature_history},
    )
    cfg = _cfg(temperature_entity="sensor.temperature")
    recommendation = _recommendation(NOW + timedelta(minutes=15))

    success, predictor = await _populate(
        _FakeHass(),
        reader,
        cfg,
        [recommendation],
    )

    assert success is True
    assert predictor is not None
    assert predictor.use_temperature is True
    assert predictor.training_temperatures[-1] == {
        utc_key(timestamp): value for timestamp, value in temperature_history
    }
    assert predictor.prediction_temperatures == [11.5]
    assert recommendation.avg_house_consumption_kwh == 0.5


@pytest.mark.asyncio
async def test_missing_temperature_history_disables_feature_safely() -> None:
    reader = _FakeReader({"sensor.import": _history(NOW)})
    cfg = _cfg(temperature_entity="sensor.temperature")
    recommendation = _recommendation(NOW + timedelta(minutes=15))

    success, predictor = await _populate(
        _FakeHass(),
        reader,
        cfg,
        [recommendation],
    )

    assert success is True
    assert predictor is not None
    assert predictor.use_temperature is False
    assert predictor.training_temperatures[-1] is None
    assert predictor.prediction_temperatures == [None]


@pytest.mark.asyncio
async def test_untrained_predictor_falls_back_without_mutating_recommendations() -> (
    None
):
    cfg = _cfg()
    reader = _FakeReader({"sensor.import": _history(NOW)})
    predictor = _FakePredictor(remain_untrained=True)
    predictor.training_context = _training_context(cfg, use_temperature=False)
    recommendation = _recommendation(NOW + timedelta(minutes=15))

    success, returned_predictor = await _populate(
        _FakeHass(),
        reader,
        cfg,
        [recommendation],
        predictor=predictor,
    )

    assert success is False
    assert returned_predictor is None
    assert recommendation.avg_house_consumption_kwh == 9.9
    assert len(predictor.training_histories) == 1
    assert reader.actual_calls == []


@pytest.mark.asyncio
async def test_today_actuals_match_each_autumn_fold_by_physical_slot() -> None:
    now = datetime(2026, 10, 25, 3, 0, tzinfo=STOCKHOLM)
    fold_zero = datetime(2026, 10, 25, 2, 0, tzinfo=STOCKHOLM, fold=0)
    fold_one = datetime(2026, 10, 25, 2, 0, tzinfo=STOCKHOLM, fold=1)
    cfg = _cfg()
    reader = _FakeReader(
        {"sensor.import": _history(now)},
        actuals={
            "sensor.import": {
                slot_key(fold_zero, 15): 0.4,
                slot_key(fold_one, 15): 0.9,
            }
        },
    )

    recommendations = [_recommendation(fold_zero), _recommendation(fold_one)]
    success, _predictor = await _populate(
        _FakeHass(),
        reader,
        cfg,
        recommendations,
        now=now,
    )

    assert success is True
    assert fold_zero.utcoffset() != fold_one.utcoffset()
    assert [
        recommendation.avg_house_consumption_kwh for recommendation in recommendations
    ] == [0.4, 0.9]


@pytest.mark.asyncio
async def test_cache_expires_by_physical_time_across_autumn_fold() -> None:
    fold_zero_now = datetime(2026, 10, 25, 2, 45, tzinfo=STOCKHOLM, fold=0)
    fold_one_now = datetime(2026, 10, 25, 2, 45, tzinfo=STOCKHOLM, fold=1)
    cfg = _cfg()
    reader = _FakeReader({"sensor.import": _history(fold_zero_now)})
    hass = _FakeHass()

    success, predictor = await _populate(
        hass,
        reader,
        cfg,
        [],
        now=fold_zero_now,
    )
    assert success is True
    assert predictor is not None

    success, returned_predictor = await _populate(
        hass,
        reader,
        cfg,
        [],
        now=fold_one_now,
        predictor=predictor,
    )

    assert success is True
    assert returned_predictor is predictor
    assert reader.energy_calls == ["sensor.import", "sensor.import"]


def test_predictor_uses_physical_age_and_temperature_identity_across_fold() -> None:
    fold_zero = datetime(2026, 10, 25, 2, 0, tzinfo=STOCKHOLM, fold=0)
    fold_one = datetime(2026, 10, 25, 2, 0, tzinfo=STOCKHOLM, fold=1)
    reference = datetime(2026, 10, 25, 3, 0, tzinfo=STOCKHOLM)
    temperatures = {utc_key(fold_zero): 10.0, utc_key(fold_one): 20.0}
    assert len(temperatures) == 2
    predictor = ConsumptionPredictor(
        retrain_min_new_samples=1,
        use_temperature=True,
    )

    predictor.train(
        [(fold_zero, 8, 1.0), (fold_one, 8, 1.1)],
        reference,
        temperatures,
    )

    ages = [age for age, _energy in predictor._raw_groups[(6, 8)]]
    assert ages == pytest.approx([2 / 24, 1 / 24])
    assert predictor.last_fit_time == reference


@pytest.mark.asyncio
async def test_partially_misaligned_net_history_falls_back_and_is_not_cached() -> None:
    """Misaligned history never becomes a usable cached history (#780).

    The insufficient outcome is remembered for the retry window only, so
    the recorder is not queried again on every cycle (#1302).
    """
    import_history = _history(NOW)
    export_history = [
        (import_history[0][0], import_history[0][1], 0.2),
        (NOW - timedelta(days=13), 3, 0.3),
    ]
    cfg = _cfg(export_entity="sensor.export", net=True)
    reader = _FakeReader(
        {
            "sensor.import": import_history,
            "sensor.export": export_history,
        }
    )
    hass = _FakeHass()

    first_success, first_predictor = await _populate(hass, reader, cfg, [])
    second_success, second_predictor = await _populate(
        hass, reader, cfg, [], now=NOW + timedelta(minutes=1)
    )

    assert first_success is False
    assert first_predictor is None
    assert second_success is False
    assert second_predictor is None
    assert reader.energy_calls == ["sensor.import", "sensor.export"]
    assert populator._processed_history_cache == {}

    retry_success, _retry_predictor = await _populate(
        hass,
        reader,
        cfg,
        [],
        now=NOW + INSUFFICIENT_HISTORY_RETRY,
    )

    assert retry_success is False
    assert reader.energy_calls == [
        "sensor.import",
        "sensor.export",
        "sensor.import",
        "sensor.export",
    ]
    assert populator._processed_history_cache == {}


@pytest.mark.asyncio
async def test_insufficient_history_is_fetched_once_per_retry_window() -> None:
    """A site still accumulating history pays one recorder fetch per window."""
    cfg = _cfg(history_days=40)
    reader = _FakeReader({"sensor.import": []})
    hass = _FakeHass()

    for minute in range(15):
        success, predictor = await _populate(
            hass, reader, cfg, [], now=NOW + timedelta(minutes=minute)
        )
        assert success is False
        assert predictor is None

    assert reader.energy_calls == ["sensor.import"]
    assert reader.actual_calls == []

    await _populate(hass, reader, cfg, [], now=NOW + timedelta(minutes=15))

    assert reader.energy_calls == ["sensor.import", "sensor.import"]


@pytest.mark.asyncio
async def test_insufficient_history_is_keyed_by_effective_configuration() -> None:
    """Lowering the required history days must re-check immediately."""
    reader = _FakeReader({"sensor.import": []})
    hass = _FakeHass()

    await _populate(hass, reader, _cfg(history_days=40), [])
    await _populate(hass, reader, _cfg(history_days=14), [])

    assert reader.energy_calls == ["sensor.import", "sensor.import"]


@pytest.mark.asyncio
async def test_history_that_becomes_sufficient_is_used_after_the_retry_window() -> None:
    """Recovery waits at most one retry window and clears the marker."""
    cfg = _cfg()
    reader = _FakeReader({"sensor.import": []})
    hass = _FakeHass()

    first_success, _first_predictor = await _populate(hass, reader, cfg, [])
    reader.histories["sensor.import"] = _history(NOW)
    later = NOW + INSUFFICIENT_HISTORY_RETRY
    later_success, later_predictor = await _populate(hass, reader, cfg, [], now=later)

    assert first_success is False
    assert later_success is True
    assert later_predictor is not None
    assert populator._insufficient_history_cache == {}
    assert len(populator._processed_history_cache) == 1


@pytest.mark.asyncio
async def test_net_today_actuals_require_both_physical_meter_slots() -> None:
    missing_export_slot = NOW - timedelta(minutes=30)
    aligned_slot = NOW - timedelta(minutes=15)
    recommendations = [
        _recommendation(missing_export_slot),
        _recommendation(aligned_slot),
    ]
    cfg = _cfg(export_entity="sensor.export", net=True)
    reader = _FakeReader(
        {
            "sensor.import": _history(NOW, 1.0),
            "sensor.export": _history(NOW, 0.2),
        },
        actuals={
            "sensor.import": {
                slot_key(missing_export_slot, 15): 0.4,
                slot_key(aligned_slot, 15): 0.8,
            },
            "sensor.export": {
                slot_key(aligned_slot, 15): 0.2,
            },
        },
    )

    success, predictor = await _populate(
        _FakeHass(),
        reader,
        cfg,
        recommendations,
    )

    assert success is True
    assert predictor is not None
    assert [rec.avg_house_consumption_kwh for rec in recommendations] == [0.5, 0.6]
    assert reader.actual_calls == ["sensor.import", "sensor.export"]


@pytest.mark.asyncio
async def test_history_window_change_replaces_predictor_with_same_sample_count() -> (
    None
):
    hass = _FakeHass()
    # Long enough for both windows; the cached samples are checked against
    # the new window without a full re-read (#1355).
    reader = _FakeReader(
        {"sensor.import": [(NOW - timedelta(days=22), 0, 1.0), *_history(NOW)]}
    )
    initial_cfg = _cfg(history_days=14)

    initial_success, initial_predictor = await _populate(
        hass,
        reader,
        initial_cfg,
        [],
    )
    assert initial_success is True
    assert initial_predictor is not None

    changed_cfg = _cfg(history_days=21)
    changed_success, changed_predictor = await _populate(
        hass,
        reader,
        changed_cfg,
        [],
        predictor=initial_predictor,
    )

    assert changed_success is True
    assert changed_predictor is not None
    assert changed_predictor is not initial_predictor
    assert reader.energy_calls == ["sensor.import", "sensor.import"]


@pytest.mark.asyncio
async def test_temperature_history_preserves_both_autumn_fold_keys() -> None:
    fold_zero = datetime(2026, 10, 25, 2, 0, tzinfo=STOCKHOLM, fold=0)
    fold_one = datetime(2026, 10, 25, 2, 0, tzinfo=STOCKHOLM, fold=1)
    reader = _FakeReader(
        {},
        temperatures={"sensor.temperature": [(fold_zero, 10.0), (fold_one, 20.0)]},
    )

    temperatures = await weather_features.get_temperature_history(
        cast(HomeAssistant, _FakeHass()),
        cast(HistoryReader, reader),
        "sensor.temperature",
        14,
        NOW,
    )

    assert temperatures == {
        utc_key(fold_zero): 10.0,
        utc_key(fold_one): 20.0,
    }
    assert len(temperatures) == 2


@pytest.mark.asyncio
async def test_get_temperature_history_requests_celsius_normalization() -> None:
    """The temperature read must request Celsius normalization (#945).

    Without this, a °F-reporting or unit-less template sensor configured as
    ``hsem_ml_consumption_temperature_entity`` would silently corrupt the
    temperature and wind-chill ML features.
    """
    reader = _FakeReader(
        {},
        temperatures={"sensor.temperature": [(NOW, 21.0)]},
    )

    await weather_features.get_temperature_history(
        cast(HomeAssistant, _FakeHass()),
        cast(HistoryReader, reader),
        "sensor.temperature",
        14,
        NOW,
    )

    assert reader.temperature_call_kwargs
    assert reader.temperature_call_kwargs[-1].get("expected_unit") == (
        UnitOfTemperature.CELSIUS
    )


@pytest.mark.asyncio
async def test_populate_requests_kwh_normalization_for_energy_reads() -> None:
    """Energy history/actuals reads must request kWh normalization (#946).

    Without this, a Wh-reporting or unit-less template sensor configured as
    ``hsem_grid_import_energy_entity`` / ``hsem_grid_export_energy_entity``
    / ``hsem_ml_consumption_energy_entity`` could silently corrupt the ML
    consumption model by a factor of 1000.
    """
    hass = _FakeHass()
    reader = _FakeReader(
        {
            "sensor.import": [
                *_history(NOW, 1.0),
                (NOW - timedelta(days=1), 2, 3.0),
            ],
            "sensor.export": _history(NOW, 0.2),
        },
        actuals={
            "sensor.import": {NOW: 1.0},
            "sensor.export": {NOW: 0.2},
        },
    )
    net_cfg = _cfg(export_entity="sensor.export", net=True)

    await _populate(hass, reader, net_cfg, [])

    assert reader.energy_call_kwargs
    assert all(
        kwargs.get("expected_unit") == UnitOfEnergy.KILO_WATT_HOUR
        for kwargs in reader.energy_call_kwargs
    )
    assert reader.actual_call_kwargs
    assert all(
        kwargs.get("expected_unit") == UnitOfEnergy.KILO_WATT_HOUR
        for kwargs in reader.actual_call_kwargs
    )


@pytest.mark.asyncio
async def test_recommendation_calendar_features_are_ha_local_not_source_timezone() -> (
    None
):
    # 22:15 UTC is 00:15 on the next HA-local day during CEST.
    source_timestamp = datetime(2026, 8, 20, 22, 15, tzinfo=UTC)
    reader = _FakeReader({"sensor.import": _history(NOW)})

    success, predictor = await _populate(
        _FakeHass(),
        reader,
        _cfg(),
        [_recommendation(source_timestamp)],
    )

    assert success is True
    assert predictor is not None
    assert predictor.prediction_requests == [(1, 1)]


@pytest.mark.asyncio
async def test_sequential_predictions_follow_real_spring_slots() -> None:
    now = datetime(2026, 3, 29, 1, 30, tzinfo=STOCKHOLM)
    starts = [
        datetime(2026, 3, 29, 3, 15, tzinfo=STOCKHOLM),
        datetime(2026, 3, 29, 1, 45, tzinfo=STOCKHOLM),
        datetime(2026, 3, 29, 3, 0, tzinfo=STOCKHOLM),
    ]
    recommendations = [_recommendation(start) for start in starts]
    reader = _FakeReader({"sensor.import": _history(now)})

    success, predictor = await _populate(
        _FakeHass(),
        reader,
        _cfg(sequential=True),
        recommendations,
        now=now,
    )

    assert success is True
    assert predictor is not None
    request = predictor.sequential_requests[-1]
    assert [(start.hour, start.minute) for start in request] == [
        (1, 45),
        (3, 0),
        (3, 15),
    ]
    assert [utc_key(start) for start in request] == sorted(
        utc_key(start) for start in request
    )
    populated = {
        slot_key(rec.start, 15): rec.avg_house_consumption_kwh
        for rec in recommendations
    }
    assert populated == {
        slot_key(datetime(2026, 3, 29, 1, 45, tzinfo=STOCKHOLM), 15): 0.11,
        slot_key(datetime(2026, 3, 29, 3, 0, tzinfo=STOCKHOLM), 15): 0.22,
        slot_key(datetime(2026, 3, 29, 3, 15, tzinfo=STOCKHOLM), 15): 0.33,
    }


@pytest.mark.asyncio
async def test_sequential_predictions_keep_autumn_folds_distinct() -> None:
    now = datetime(2026, 10, 25, 1, 30, tzinfo=STOCKHOLM)
    first_fold = [
        datetime(2026, 10, 25, 2, minute, tzinfo=STOCKHOLM, fold=0)
        for minute in (0, 15, 30, 45)
    ]
    second_fold_start = datetime(2026, 10, 25, 2, 0, tzinfo=STOCKHOLM, fold=1)
    starts = [second_fold_start, *reversed(first_fold)]
    recommendations = [_recommendation(start) for start in starts]
    reader = _FakeReader({"sensor.import": _history(now)})

    success, predictor = await _populate(
        _FakeHass(),
        reader,
        _cfg(sequential=True),
        recommendations,
        now=now,
    )

    assert success is True
    assert predictor is not None
    request = predictor.sequential_requests[-1]
    assert [(start.hour, start.minute, start.fold) for start in request] == [
        (2, 0, 0),
        (2, 15, 0),
        (2, 30, 0),
        (2, 45, 0),
        (2, 0, 1),
    ]
    populated = {
        slot_key(rec.start, 15): rec.avg_house_consumption_kwh
        for rec in recommendations
    }
    assert len(populated) == 5
    assert populated[slot_key(first_fold[0], 15)] == 0.11
    assert populated[slot_key(second_fold_start, 15)] == 0.55


@pytest.mark.asyncio
async def test_nonfinite_temperature_history_disables_feature_safely() -> None:
    reader = _FakeReader(
        {"sensor.import": _history(NOW)},
        temperatures={
            "sensor.temperature": [
                (NOW - timedelta(days=15), float("nan")),
                (NOW - timedelta(minutes=5), float("inf")),
            ]
        },
    )

    success, predictor = await _populate(
        _FakeHass(),
        reader,
        _cfg(temperature_entity="sensor.temperature"),
        [_recommendation(NOW + timedelta(minutes=15))],
    )

    assert success is True
    assert predictor is not None
    assert predictor.use_temperature is False
    assert predictor.training_temperatures[-1] is None
    assert predictor.prediction_temperatures == [None]


@pytest.mark.asyncio
async def test_nonfinite_today_actual_is_replaced_by_finite_prediction() -> None:
    completed_slot = NOW - timedelta(minutes=15)
    reader = _FakeReader(
        {"sensor.import": _history(NOW)},
        actuals={"sensor.import": {slot_key(completed_slot, 15): float("nan")}},
    )
    recommendation = _recommendation(completed_slot)

    success, predictor = await _populate(_FakeHass(), reader, _cfg(), [recommendation])

    assert success is True
    assert predictor is not None
    assert recommendation.avg_house_consumption_kwh == 0.5
    assert reader.actual_calls == ["sensor.import"]


@pytest.mark.asyncio
async def test_reused_predictor_refreshes_decay_as_history_grows() -> None:
    hass = _FakeHass()
    reader = _FakeReader({"sensor.import": _history(NOW)})
    cfg = _cfg()

    first_success, predictor = await _populate(
        hass,
        reader,
        cfg,
        [],
        now=NOW,
    )

    assert first_success is True
    assert predictor is not None
    assert predictor.decay_days == pytest.approx(7.5)

    # A longer span only shows up on the daily full read (#1355).
    later = NOW + history_cache.FULL_READ_INTERVAL + timedelta(minutes=1)
    reader.histories["sensor.import"] = [
        (later - timedelta(days=30), 0, 1.0),
        (later - timedelta(days=14), 1, 1.2),
    ]

    second_success, reused_predictor = await _populate(
        hass,
        reader,
        cfg,
        [],
        now=later,
        predictor=predictor,
    )

    assert second_success is True
    assert reused_predictor is predictor
    assert reused_predictor is not None
    assert reused_predictor.decay_days == pytest.approx(15.0)
    assert reused_predictor.actual_history_days == pytest.approx(30.0)
    assert reader.energy_calls == ["sensor.import", "sensor.import"]


@pytest.mark.asyncio
async def test_insufficient_temperature_history_is_read_once_per_retry_window() -> None:
    """An empty temperature read is not repeated on every cycle (#1306)."""
    reader = _FakeReader({}, temperatures={})
    hass = cast(HomeAssistant, _FakeHass())

    async def read(now: datetime) -> dict[datetime, float]:
        return await weather_features.get_temperature_history(
            hass, cast(HistoryReader, reader), "sensor.temperature", 14, now
        )

    assert await read(NOW) == {}
    assert await read(NOW + timedelta(minutes=14)) == {}
    assert reader.temperature_calls == ["sensor.temperature"]

    reader.temperatures["sensor.temperature"] = [(NOW, 21.0)]
    recovered = await read(NOW + INSUFFICIENT_HISTORY_RETRY)

    assert recovered == {utc_key(NOW): 21.0}
    assert reader.temperature_calls == ["sensor.temperature"] * 2
    # Usable history keeps the longer refresh window.
    await read(NOW + INSUFFICIENT_HISTORY_RETRY + timedelta(minutes=30))
    assert len(reader.temperature_calls) == 2


@pytest.mark.asyncio
async def test_insufficient_wind_history_is_read_once_per_retry_window() -> None:
    """The wind-speed history shares the same retry window (#1306)."""
    reader = _FakeReader({}, wind_speeds={})
    hass = cast(HomeAssistant, _FakeHass())

    for minute in (0, 5, 14):
        assert (
            await weather_features.get_wind_history(
                hass,
                cast(HistoryReader, reader),
                "weather.home",
                14,
                NOW + timedelta(minutes=minute),
            )
            == {}
        )

    assert len(reader.wind_calls) == 1


class _FailingTemperatureReader(_FakeReader):
    """A reader whose temperature query always raises."""

    async def read_instantaneous_history(
        self,
        entity_id: str,
        **kwargs: object,
    ) -> HistoryResult[tuple[datetime, float]]:
        self.temperature_calls.append(entity_id)
        raise RuntimeError("recorder not ready")


@pytest.mark.asyncio
async def test_failed_temperature_read_is_retried_after_the_window() -> None:
    """A read that raises is remembered like an empty one, not cached forever."""
    reader = _FailingTemperatureReader({})
    hass = cast(HomeAssistant, _FakeHass())

    for now in (NOW, NOW + timedelta(minutes=1), NOW + INSUFFICIENT_HISTORY_RETRY):
        assert (
            await weather_features.get_temperature_history(
                hass, cast(HistoryReader, reader), "sensor.temperature", 14, now
            )
            == {}
        )

    assert reader.temperature_calls == ["sensor.temperature"] * 2


@pytest.mark.asyncio
async def test_insufficient_temperature_history_is_keyed_by_required_days() -> None:
    """Lowering the required history days re-checks immediately."""
    reader = _FakeReader({}, temperatures={})
    hass = cast(HomeAssistant, _FakeHass())

    for min_days in (40, 14):
        await weather_features.get_temperature_history(
            hass, cast(HistoryReader, reader), "sensor.temperature", min_days, NOW
        )

    assert len(reader.temperature_calls) == 2


@pytest.mark.asyncio
async def test_insufficient_history_is_not_reread_before_it_can_be_enough() -> None:
    """One recorder read per insufficient span, however long it takes (#1355)."""
    cfg = _cfg(history_days=40)
    reader = _FakeReader({"sensor.import": []})
    ready_at = NOW + timedelta(days=2, hours=3)
    reader.ready_at["sensor.import"] = ready_at
    hass = _FakeHass()

    for now in (
        NOW,
        NOW + INSUFFICIENT_HISTORY_RETRY,
        NOW + timedelta(hours=1),
        NOW + timedelta(days=1),
        ready_at - timedelta(minutes=1),
    ):
        success, predictor = await _populate(hass, reader, cfg, [], now=now)
        assert success is False
        assert predictor is None

    assert reader.energy_calls == ["sensor.import"]
    assert list(populator._insufficient_history_cache.values()) == [
        (NOW, timedelta(days=2, hours=3))
    ]

    reader.histories["sensor.import"] = _history(ready_at)
    success, predictor = await _populate(hass, reader, cfg, [], now=ready_at)

    assert success is True
    assert predictor is not None
    assert reader.energy_calls == ["sensor.import", "sensor.import"]
    assert populator._insufficient_history_cache == {}


@pytest.mark.asyncio
async def test_ready_date_inside_the_retry_floor_keeps_the_floor() -> None:
    """A span that is nearly long enough is still re-read no sooner than the floor."""
    cfg = _cfg()
    reader = _FakeReader({"sensor.import": []})
    reader.ready_at["sensor.import"] = NOW + timedelta(minutes=5)
    hass = _FakeHass()

    for minute in (0, 5, 14):
        await _populate(hass, reader, cfg, [], now=NOW + timedelta(minutes=minute))

    assert reader.energy_calls == ["sensor.import"]

    await _populate(hass, reader, cfg, [], now=NOW + INSUFFICIENT_HISTORY_RETRY)

    assert reader.energy_calls == ["sensor.import", "sensor.import"]


@pytest.mark.asyncio
async def test_short_export_history_postpones_the_next_read_to_its_ready_date() -> None:
    """The export channel's ready date is honoured like the import channel's (#1355)."""
    cfg = _cfg(export_entity="sensor.export", net=True)
    reader = _FakeReader({"sensor.import": _history(NOW), "sensor.export": []})
    ready_at = NOW + timedelta(days=1)
    reader.ready_at["sensor.export"] = ready_at
    hass = _FakeHass()

    for now in (NOW, NOW + INSUFFICIENT_HISTORY_RETRY, ready_at - timedelta(hours=1)):
        success, _predictor = await _populate(hass, reader, cfg, [], now=now)
        assert success is False

    assert reader.energy_calls == ["sensor.import", "sensor.export"]

    await _populate(hass, reader, cfg, [], now=ready_at)

    assert reader.energy_calls == ["sensor.import", "sensor.export"] * 2


@pytest.mark.asyncio
async def test_short_aligned_net_history_postpones_the_next_read() -> None:
    """Both channels are long enough but their overlap is not: wait for the overlap."""
    cfg = _cfg(export_entity="sensor.export", net=True)
    import_history = [
        (NOW - timedelta(days=15), 0, 1.0),
        (NOW - timedelta(days=13), 1, 1.2),
        (NOW - timedelta(days=12), 2, 1.1),
    ]
    export_history = [
        (NOW - timedelta(days=13), 1, 0.2),
        (NOW - timedelta(days=12), 2, 0.3),
    ]
    reader = _FakeReader(
        {"sensor.import": import_history, "sensor.export": export_history}
    )
    hass = _FakeHass()

    # The overlap starts 13 days ago, so it is 14 days long in one day.
    ready_at = NOW + timedelta(days=1)
    for now in (NOW, NOW + INSUFFICIENT_HISTORY_RETRY, ready_at - timedelta(minutes=1)):
        success, _predictor = await _populate(hass, reader, cfg, [], now=now)
        assert success is False

    assert reader.energy_calls == ["sensor.import", "sensor.export"]
    assert list(populator._insufficient_history_cache.values()) == [
        (NOW, timedelta(days=1))
    ]

    await _populate(hass, reader, cfg, [], now=ready_at)

    assert reader.energy_calls == ["sensor.import", "sensor.export"] * 2


@pytest.mark.asyncio
async def test_insufficient_temperature_history_waits_for_its_ready_date() -> None:
    """The temperature feature skips the recorder until enough history exists (#1355)."""
    reader = _FakeReader({}, temperatures={})
    ready_at = NOW + timedelta(days=1)
    reader.ready_at["sensor.temperature"] = ready_at
    hass = cast(HomeAssistant, _FakeHass())

    async def read(now: datetime) -> dict[datetime, float]:
        return await weather_features.get_temperature_history(
            hass, cast(HistoryReader, reader), "sensor.temperature", 14, now
        )

    for now in (NOW, NOW + INSUFFICIENT_HISTORY_RETRY, ready_at - timedelta(hours=1)):
        assert await read(now) == {}

    assert reader.temperature_calls == ["sensor.temperature"]

    reader.temperatures["sensor.temperature"] = [(ready_at, 21.0)]
    assert await read(ready_at) == {utc_key(ready_at): 21.0}
    assert reader.temperature_calls == ["sensor.temperature"] * 2


@pytest.mark.asyncio
async def test_insufficient_wind_history_waits_for_its_ready_date() -> None:
    """The ready date survives the wind-speed unit conversion wrapper (#1355)."""
    reader = _FakeReader({}, wind_speeds={})
    ready_at = NOW + timedelta(days=1)
    reader.ready_at["weather.home"] = ready_at
    hass = cast(HomeAssistant, _FakeHass(wind_speed_unit="m/s"))

    async def read(now: datetime) -> dict[datetime, float]:
        return await weather_features.get_wind_history(
            hass, cast(HistoryReader, reader), "weather.home", 14, now
        )

    for now in (NOW, NOW + INSUFFICIENT_HISTORY_RETRY, ready_at - timedelta(hours=1)):
        assert await read(now) == {}

    assert len(reader.wind_calls) == 1

    reader.wind_speeds["weather.home"] = [(ready_at, 10.0)]
    assert await read(ready_at) == {utc_key(ready_at): pytest.approx(36.0)}
    assert len(reader.wind_calls) == 2


@pytest.mark.asyncio
async def test_temperature_unit_change_switches_to_attribute_reads() -> None:
    """A unit change between reads forces per-state attributes (#1355)."""
    reader = _FakeReader({}, temperatures={"sensor.temperature": [(NOW, 21.0)]})
    reader.units["sensor.temperature"] = "°C"
    hass = cast(HomeAssistant, _FakeHass())

    async def read(now: datetime) -> dict[datetime, float]:
        return await weather_features.get_temperature_history(
            hass, cast(HistoryReader, reader), "sensor.temperature", 14, now
        )

    await read(NOW)
    reader.units["sensor.temperature"] = "°F"
    await read(NOW + timedelta(minutes=61))
    await read(NOW + timedelta(hours=2, minutes=2))

    assert [
        (kwargs["with_attributes"], kwargs["source_unit"])
        for kwargs in reader.temperature_call_kwargs
    ] == [(False, "°C"), (True, "°F"), (True, "°F")]
    assert reader.unit_calls == ["sensor.temperature"] * 3


@pytest.mark.asyncio
async def test_insufficient_history_status_reports_the_measured_span() -> None:
    """A short span is published as days-so-far plus ready-at, not as 0.0 (#1365)."""
    cfg = _cfg(history_days=40)
    reader = _FakeReader({"sensor.import": []})
    ready_at = NOW + timedelta(days=1, hours=12)
    reader.ready_at["sensor.import"] = ready_at
    hass = _FakeHass()

    success, predictor = await _populate(hass, reader, cfg, [])

    assert success is False
    assert predictor is None
    status = history_status.last_history_status(cast(HomeAssistant, hass), cfg)
    assert status.state is MLHistoryState.INSUFFICIENT_HISTORY
    assert status.available_history_days == pytest.approx(38.5)
    assert status.ready_at == ready_at
    assert status.reason == "sensor.import"

    # The negative cache keeps the status while the recorder is not re-read.
    success, _ = await _populate(hass, reader, cfg, [], now=NOW + timedelta(hours=2))
    assert success is False
    assert (
        history_status.last_history_status(cast(HomeAssistant, hass), cfg).state
        is MLHistoryState.INSUFFICIENT_HISTORY
    )


@pytest.mark.asyncio
async def test_empty_recorder_status_is_recorder_empty() -> None:
    """No samples and no ready date means the recorder holds nothing usable."""
    cfg = _cfg(history_days=40)
    reader = _FakeReader({"sensor.import": []})
    hass = _FakeHass()

    success, _ = await _populate(hass, reader, cfg, [])

    assert success is False
    status = history_status.last_history_status(cast(HomeAssistant, hass), cfg)
    assert status.state is MLHistoryState.RECORDER_EMPTY
    assert status.available_history_days == pytest.approx(0.0)
    assert status.ready_at is None


@pytest.mark.asyncio
async def test_successful_populate_status_is_ready_with_the_span() -> None:
    """A trained predictor reports ``ready`` and the real history span."""
    cfg = _cfg(history_days=14)
    reader = _FakeReader({"sensor.import": _history(NOW)})
    hass = _FakeHass()

    success, predictor = await _populate(hass, reader, cfg, [])

    assert success is True
    assert predictor is not None
    status = history_status.last_history_status(cast(HomeAssistant, hass), cfg)
    assert status.state is MLHistoryState.READY
    assert status.available_history_days == pytest.approx(15.0)
    assert status.available_history_days == pytest.approx(predictor.actual_history_days)
    assert status.ready_at is None


@pytest.mark.asyncio
async def test_only_the_forecast_is_written_and_only_when_complete() -> None:
    """The window averages are not the ML populator's to write (issue #1485)."""
    cfg = _cfg()
    reader = _FakeReader({"sensor.import": _history(NOW)})
    starts = [NOW + timedelta(minutes=15 * index) for index in range(1, 4)]

    def recommendations() -> list[HourlyRecommendation]:
        recs = [_recommendation(start) for start in starts]
        for rec in recs:
            rec.avg_house_consumption_1d_kwh = 0.41
            rec.avg_house_consumption_3d_kwh = 0.39
            rec.avg_house_consumption_7d_kwh = 0.36
            rec.avg_house_consumption_14d_kwh = 0.33
        return recs

    recs = recommendations()
    success, predictor = await _populate(_FakeHass(), reader, cfg, recs)

    assert success is True
    assert predictor is not None
    for rec in recs:
        assert rec.avg_house_consumption_kwh == pytest.approx(0.5)
        assert rec.avg_house_consumption_1d_kwh == pytest.approx(0.41)
        assert rec.avg_house_consumption_3d_kwh == pytest.approx(0.39)
        assert rec.avg_house_consumption_7d_kwh == pytest.approx(0.36)
        assert rec.avg_house_consumption_14d_kwh == pytest.approx(0.33)

    # A prediction that fails part-way leaves every slot as it was, so the
    # rolling-average forecast written before it stays whole.
    calls = 0

    def failing_predict(*_args: object) -> tuple[float, float]:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise RuntimeError("predictor broke")
        return 0.5, 0.0

    untouched = recommendations()
    with (
        patch.object(predictor, "predict_with_std", failing_predict),
        pytest.raises(RuntimeError, match="predictor broke"),
    ):
        await _populate(_FakeHass(), reader, cfg, untouched, predictor=predictor)

    assert [rec.avg_house_consumption_kwh for rec in untouched] == pytest.approx(
        [9.9] * 3
    )
