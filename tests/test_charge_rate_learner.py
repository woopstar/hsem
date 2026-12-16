"""Tests for the grid charge power learner (issue #1513).

The learner turns the ``batteries_charge_grid`` slots HSEM ran into one
average charge power per slot, filed under the battery temperature at the
start of the slot.  The cases below are built from the report in the issue:
a 10 kWh LUNA2000 at 16.4 °C ramped 0.34 → 1.2 kW over half an hour while the
planner assumed 5 kW.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.hsem.utils.charge_rate_learner import (
    MAX_SAMPLE_AGE,
    MAX_SAMPLES,
    MIN_SAMPLES,
    STORAGE_VERSION,
    ChargeRateLearner,
    ChargeRateObservation,
    ChargeRateSample,
    band_index,
    band_label,
)

_T0 = datetime(2026, 12, 11, 4, 15, tzinfo=UTC)
_SLOT = timedelta(minutes=15)
_GAP_S = 600.0


def _obs(
    slot_start: datetime,
    power_w: float | None,
    *,
    grid_charging: bool = True,
    temperature_c: float | None = 16.4,
    soc_pct: float | None = 20.0,
    soc_cutoff_pct: float = 100.0,
    commanded_w: float | None = 5000.0,
    planned_w: float = 5000.0,
) -> ChargeRateObservation:
    """Return one reading of the 15-minute slot starting at *slot_start*."""
    return ChargeRateObservation(
        slot_start=slot_start,
        slot_end=slot_start + _SLOT,
        grid_charging=grid_charging,
        power_w=power_w,
        temperature_c=temperature_c,
        soc_pct=soc_pct,
        soc_cutoff_pct=soc_cutoff_pct,
        commanded_w=commanded_w,
        planned_w=planned_w,
    )


def _run_slot(
    learner: ChargeRateLearner,
    slot_start: datetime,
    power_w: float,
    *,
    minutes: range = range(0, 15),
    **kwargs: object,
) -> None:
    """Feed one reading per minute of a slot at a constant *power_w*."""
    for minute in minutes:
        learner.update(
            slot_start + timedelta(minutes=minute),
            _obs(slot_start, power_w, **kwargs),  # type: ignore[arg-type]
            max_gap_seconds=_GAP_S,
        )


def _close(learner: ChargeRateLearner, slot_start: datetime) -> None:
    """Start the next slot, which finishes *slot_start*'s."""
    nxt = slot_start + _SLOT
    learner.update(nxt, _obs(nxt, 0.0, grid_charging=False), max_gap_seconds=_GAP_S)


def _sample_count(learner: ChargeRateLearner) -> int:
    return sum(len(v) for v in learner.samples.values())


class TestBands:
    """Seven bands, an edge belongs to the band above it."""

    @pytest.mark.parametrize(
        ("temperature_c", "index"),
        [
            (-10.0, 0),
            (-0.1, 0),
            (0.0, 1),
            (4.9, 1),
            (5.0, 2),
            (14.9, 3),
            (16.4, 4),
            (20.0, 5),
            (23.1, 5),
            (25.0, 6),
            (60.0, 6),
        ],
    )
    def test_band_index(self, temperature_c: float, index: int) -> None:
        assert band_index(temperature_c) == index

    def test_band_labels(self) -> None:
        assert [band_label(i) for i in range(7)] == [
            "< 0 °C",
            "0–5 °C",
            "5–10 °C",
            "10–15 °C",
            "15–20 °C",
            "20–25 °C",
            "≥ 25 °C",
        ]

    def test_the_two_nights_of_the_report_fall_in_different_bands(self) -> None:
        assert band_index(16.4) != band_index(23.1)


class TestSampling:
    """Which slots become samples, and what they record."""

    def test_constant_power_slot_records_that_power(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0)
        _close(learner, _T0)
        assert learner.samples[band_index(16.4)] == [
            ChargeRateSample(_T0, pytest.approx(1200.0), 16.4)  # type: ignore[arg-type]
        ]
        assert learner.dirty

    def test_ramp_is_part_of_the_average(self) -> None:
        """A ramp 0.34 → 1.2 kW averages well below the 5 kW assumed."""
        learner = ChargeRateLearner()
        for minute in range(15):
            power = 340.0 + (1200.0 - 340.0) * minute / 14.0
            learner.update(
                _T0 + timedelta(minutes=minute),
                _obs(_T0, power),
                max_gap_seconds=_GAP_S,
            )
        _close(learner, _T0)
        sample = learner.samples[band_index(16.4)][0]
        # 14 trapezoid minutes of the linear ramp plus the last reading
        # held for the final minute.
        expected = (14 * (340.0 + 1200.0) / 2.0 + 1200.0) / 15.0
        assert sample.power_w == pytest.approx(expected)

    def test_temperature_is_the_one_at_the_start_of_the_slot(self) -> None:
        learner = ChargeRateLearner()
        learner.update(
            _T0, _obs(_T0, 900.0, temperature_c=14.0), max_gap_seconds=_GAP_S
        )
        for minute in range(1, 15):
            learner.update(
                _T0 + timedelta(minutes=minute),
                _obs(_T0, 900.0, temperature_c=17.0),
                max_gap_seconds=_GAP_S,
            )
        _close(learner, _T0)
        assert list(learner.samples) == [band_index(14.0)]

    def test_not_grid_charging_records_nothing(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0, grid_charging=False)
        _close(learner, _T0)
        assert _sample_count(learner) == 0
        assert not learner.dirty

    def test_label_change_inside_the_slot_discards_it(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0, minutes=range(0, 10))
        learner.update(
            _T0 + timedelta(minutes=10),
            _obs(_T0, 0.0, grid_charging=False),
            max_gap_seconds=_GAP_S,
        )
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    def test_missing_power_discards_the_slot(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0, minutes=range(0, 5))
        learner.update(
            _T0 + timedelta(minutes=5), _obs(_T0, None), max_gap_seconds=_GAP_S
        )
        _run_slot(learner, _T0, 1200.0, minutes=range(6, 15))
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    @pytest.mark.parametrize("field", [{"power_w": None}, {"temperature_c": None}])
    def test_no_slot_starts_without_power_or_temperature(
        self, field: dict[str, None]
    ) -> None:
        learner = ChargeRateLearner()
        kwargs = {"power_w": 1200.0, "temperature_c": 16.4, **field}
        power = kwargs.pop("power_w")
        learner.update(_T0, _obs(_T0, power, **kwargs), max_gap_seconds=_GAP_S)  # type: ignore[arg-type]
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    def test_soc_near_the_cutoff_discards_the_slot(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0, soc_pct=96.0, soc_cutoff_pct=100.0)
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    def test_unknown_soc_discards_the_slot(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0, soc_pct=None)
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    def test_too_little_coverage_is_not_a_sample(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0, minutes=range(10, 14))
        # Three observed minutes plus the last reading held for the final
        # two: 5 of 15 minutes, below the required half.
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    def test_gap_longer_than_allowed_discards_the_slot(self) -> None:
        learner = ChargeRateLearner()
        learner.update(_T0, _obs(_T0, 1200.0), max_gap_seconds=60.0)
        learner.update(
            _T0 + timedelta(minutes=5), _obs(_T0, 1200.0), max_gap_seconds=60.0
        )
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    def test_gap_to_the_end_of_the_slot_discards_it(self) -> None:
        learner = ChargeRateLearner()
        learner.update(_T0, _obs(_T0, 1200.0), max_gap_seconds=_GAP_S)
        learner.update(
            _T0 + timedelta(minutes=1), _obs(_T0, 1200.0), max_gap_seconds=_GAP_S
        )
        nxt = _T0 + _SLOT
        learner.update(nxt, _obs(nxt, 0.0, grid_charging=False), max_gap_seconds=60.0)
        assert _sample_count(learner) == 0

    def test_repeated_reading_at_the_same_time_adds_nothing(self) -> None:
        learner = ChargeRateLearner()
        learner.update(_T0, _obs(_T0, 1200.0), max_gap_seconds=_GAP_S)
        learner.update(_T0, _obs(_T0, 9000.0), max_gap_seconds=_GAP_S)
        _run_slot(learner, _T0, 1200.0, minutes=range(1, 15))
        _close(learner, _T0)
        assert learner.samples[band_index(16.4)][0].power_w == pytest.approx(1200.0)

    def test_no_charge_is_not_a_sample(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 50.0)
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    def test_slot_set_by_a_lower_command_is_not_a_sample(self) -> None:
        """Top-up scaling wrote 1.0 kW and the battery took it all."""
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1000.0, commanded_w=1000.0)
        _close(learner, _T0)
        assert _sample_count(learner) == 0

    def test_slot_below_a_lower_command_is_a_sample(self) -> None:
        """The command was 3 kW, but the cold battery took 1.2 kW."""
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0, commanded_w=3000.0)
        _close(learner, _T0)
        assert _sample_count(learner) == 1

    def test_unknown_command_is_not_a_cap(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0, commanded_w=None)
        _close(learner, _T0)
        assert _sample_count(learner) == 1

    def test_lowest_command_of_the_slot_is_kept(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 2000.0, minutes=range(0, 5), commanded_w=4000.0)
        _run_slot(learner, _T0, 2000.0, minutes=range(5, 10), commanded_w=2000.0)
        _run_slot(learner, _T0, 2000.0, minutes=range(10, 15), commanded_w=4000.0)
        _close(learner, _T0)
        assert _sample_count(learner) == 0


class TestLearnedPower:
    """The median of a band's recent samples, once there are enough."""

    def _learner(
        self, powers: list[float], *, temperature_c: float = 16.4
    ) -> ChargeRateLearner:
        learner = ChargeRateLearner()
        index = band_index(temperature_c)
        learner.samples[index] = [
            ChargeRateSample(_T0 - timedelta(days=len(powers) - i), p, temperature_c)
            for i, p in enumerate(powers)
        ]
        return learner

    def test_needs_min_samples(self) -> None:
        learner = self._learner([1000.0] * (MIN_SAMPLES - 1))
        assert learner.learned_power_w(16.4, _T0) is None

    def test_median(self) -> None:
        learner = self._learner([800.0, 1200.0, 3000.0])
        assert learner.learned_power_w(16.4, _T0) == pytest.approx(1200.0)

    def test_other_band_is_not_used(self) -> None:
        learner = self._learner([800.0, 1200.0, 3000.0])
        assert learner.learned_power_w(23.1, _T0) is None

    @pytest.mark.parametrize("temperature", [None, float("nan"), float("inf")])
    def test_unknown_temperature(self, temperature: float | None) -> None:
        learner = self._learner([800.0, 1200.0, 3000.0])
        assert learner.learned_power_w(temperature, _T0) is None

    def test_old_samples_are_ignored(self) -> None:
        learner = self._learner([800.0, 1200.0, 3000.0])
        later = _T0 + MAX_SAMPLE_AGE
        assert learner.learned_power_w(16.4, later) is None

    def test_band_keeps_the_newest_samples(self) -> None:
        learner = ChargeRateLearner()
        start = _T0
        for i in range(MAX_SAMPLES + 2):
            slot = start + i * _SLOT
            _run_slot(learner, slot, 1000.0 + i)
        _close(learner, start + (MAX_SAMPLES + 1) * _SLOT)
        band = learner.samples[band_index(16.4)]
        assert len(band) == MAX_SAMPLES
        assert band[0].power_w == pytest.approx(1002.0)

    def test_stale_samples_are_dropped_when_a_new_one_arrives(self) -> None:
        learner = self._learner([800.0, 1200.0])
        later = _T0 + MAX_SAMPLE_AGE + timedelta(days=5)
        _run_slot(learner, later, 1500.0)
        _close(learner, later)
        assert [s.power_w for s in learner.samples[band_index(16.4)]] == [
            pytest.approx(1500.0)
        ]

    def test_bands_summary(self) -> None:
        learner = self._learner([800.0, 1200.0, 3000.0])
        bands = learner.bands(_T0)
        assert len(bands) == 7
        assert bands[4] == {
            "band": "15–20 °C",
            "samples": 3,
            "learned_power_w": 1200,
            "last_sample_at": (_T0 - timedelta(days=1)).isoformat(),
        }
        assert bands[5] == {
            "band": "20–25 °C",
            "samples": 0,
            "learned_power_w": None,
            "last_sample_at": None,
        }

    def test_bands_summary_below_min_samples(self) -> None:
        learner = self._learner([800.0])
        assert learner.bands(_T0)[4]["learned_power_w"] is None


class TestPersistence:
    """Samples survive a restart; a broken file is not trusted."""

    def test_round_trip(self) -> None:
        learner = ChargeRateLearner()
        _run_slot(learner, _T0, 1200.0)
        _close(learner, _T0)
        _run_slot(learner, _T0 + 2 * _SLOT, 2900.0, temperature_c=23.1)
        _close(learner, _T0 + 2 * _SLOT)
        restored = ChargeRateLearner()
        restored.restore(json.loads(json.dumps(learner.as_dict())))
        assert restored.samples == {
            band_index(16.4): [ChargeRateSample(_T0, 1200.0, 16.4)],
            band_index(23.1): [ChargeRateSample(_T0 + 2 * _SLOT, 2900.0, 23.1)],
        }
        assert not restored.dirty

    def test_invalid_entries_are_skipped(self) -> None:
        learner = ChargeRateLearner()
        learner.restore(
            {
                "version": STORAGE_VERSION,
                "samples": [
                    "nonsense",
                    {"at": "not a time", "power_w": 1000, "temperature_c": 10},
                    {"at": _T0.isoformat(), "power_w": 10, "temperature_c": 10},
                    {"at": _T0.isoformat(), "power_w": 1000, "temperature_c": "x"},
                    {"at": _T0.isoformat(), "power_w": 1000, "temperature_c": 10},
                ],
            }
        )
        assert _sample_count(learner) == 1

    def test_restore_keeps_the_newest_per_band(self) -> None:
        learner = ChargeRateLearner()
        learner.restore(
            {
                "version": STORAGE_VERSION,
                "samples": [
                    {
                        "at": (_T0 + timedelta(hours=i)).isoformat(),
                        "power_w": 1000 + i,
                        "temperature_c": 10,
                    }
                    for i in reversed(range(MAX_SAMPLES + 3))
                ],
            }
        )
        band = learner.samples[band_index(10.0)]
        assert len(band) == MAX_SAMPLES
        assert band[0].power_w == pytest.approx(1003.0)

    @pytest.mark.parametrize(
        "data",
        [
            {"version": STORAGE_VERSION + 1, "samples": []},
            {"version": STORAGE_VERSION, "samples": "x"},
            {},
        ],
    )
    def test_unusable_file_starts_empty(self, data: dict) -> None:
        learner = ChargeRateLearner()
        learner.samples = {1: [ChargeRateSample(_T0, 1000.0, 3.0)]}
        learner.restore(data)
        assert learner.samples == {}

    @pytest.mark.asyncio
    async def test_save_and_load(self, tmp_path: Path) -> None:
        path = tmp_path / "charge_rate.json"
        learner = ChargeRateLearner(history_file=str(path))
        _run_slot(learner, _T0, 1200.0)
        _close(learner, _T0)
        assert await learner.save_history()
        assert not learner.dirty
        restored = ChargeRateLearner(history_file=str(path))
        await restored.load_history()
        assert _sample_count(restored) == 1

    @pytest.mark.asyncio
    async def test_no_file_no_io(self) -> None:
        learner = ChargeRateLearner()
        await learner.load_history()
        assert await learner.save_history() is False
