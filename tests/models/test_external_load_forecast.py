"""The external load forecast attribute is read strictly (issue #1524).

An independently controlled load (a heat pump with a price-driven schedule)
publishes its expected consumption as a list of intervals.  The planner
slots take their energy from it, and only a slot the forecast covers from
start to end gets a value: everything else keeps HSEM's own forecast.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.hsem.models.external_load_forecast import (
    ExternalLoadForecast,
    ExternalLoadInterval,
    external_load_in_slot,
    parse_external_load_forecast,
)

_TALLINN = ZoneInfo("Europe/Tallinn")


def _entry(start: Any, end: Any, energy: Any = 1.5) -> dict[str, Any]:
    return {"start": start, "end": end, "energy_kwh": energy}


def _interval(start_hour: int, end_hour: int, energy: float) -> ExternalLoadInterval:
    return ExternalLoadInterval(
        datetime(2026, 12, 19, start_hour, tzinfo=UTC),
        datetime(2026, 12, 19, end_hour, tzinfo=UTC),
        energy,
    )


class TestParse:
    """Only complete, plausible, non-overlapping intervals are kept."""

    def test_the_format_of_the_issue_is_read(self) -> None:
        forecast = parse_external_load_forecast(
            [_entry("2026-12-19T09:00:00+02:00", "2026-12-19T10:00:00+02:00")],
            UTC,
        )

        assert forecast == ExternalLoadForecast(
            intervals=(
                ExternalLoadInterval(
                    datetime(2026, 12, 19, 7, tzinfo=UTC),
                    datetime(2026, 12, 19, 8, tzinfo=UTC),
                    1.5,
                ),
            )
        )

    def test_a_time_without_offset_is_local_time(self) -> None:
        forecast = parse_external_load_forecast(
            [_entry("2026-12-19T09:00:00", "2026-12-19 10:00")], _TALLINN
        )

        assert forecast.intervals[0].start == datetime(2026, 12, 19, 7, tzinfo=UTC)
        assert forecast.intervals[0].end == datetime(2026, 12, 19, 8, tzinfo=UTC)

    def test_datetime_objects_and_numeric_strings_are_read(self) -> None:
        start = datetime(2026, 12, 19, 9, tzinfo=timezone(timedelta(hours=2)))
        forecast = parse_external_load_forecast(
            ({"start": start, "end": start + timedelta(hours=1), "energy_kwh": "2"},),
            UTC,
        )

        assert forecast.rejected == 0
        assert forecast.intervals[0].energy_kwh == pytest.approx(2.0)

    def test_an_explicit_zero_is_a_forecast(self) -> None:
        forecast = parse_external_load_forecast(
            [_entry("2026-12-19T10:00:00+02:00", "2026-12-19T14:00:00+02:00", 0)],
            UTC,
        )

        assert forecast.rejected == 0
        assert forecast.intervals[0].energy_kwh == pytest.approx(0.0)

    def test_intervals_are_ordered_by_start(self) -> None:
        forecast = parse_external_load_forecast(
            [
                _entry("2026-12-19T11:00:00+00:00", "2026-12-19T12:00:00+00:00", 2),
                _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", 1),
            ],
            UTC,
        )

        assert [i.energy_kwh for i in forecast.intervals] == pytest.approx([1.0, 2.0])

    @pytest.mark.parametrize(
        "entry",
        [
            "not a mapping",
            {"end": "2026-12-19T10:00:00+00:00", "energy_kwh": 1},
            {"start": "2026-12-19T09:00:00+00:00", "energy_kwh": 1},
            {"start": "2026-12-19T09:00:00+00:00", "end": "2026-12-19T10:00:00+00:00"},
            _entry("yesterday", "2026-12-19T10:00:00+00:00"),
            _entry(1797670800, "2026-12-19T10:00:00+00:00"),
            # The end is not after the start.
            _entry("2026-12-19T10:00:00+00:00", "2026-12-19T10:00:00+00:00"),
            _entry("2026-12-19T10:00:00+00:00", "2026-12-19T09:00:00+00:00"),
            # Longer than a day: no information about the hours.
            _entry("2026-12-19T00:00:00+00:00", "2026-12-20T00:15:00+00:00"),
            _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", -0.1),
            _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", "nan"),
            _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", "inf"),
            _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", None),
            _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", True),
            _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", "much"),
            # 60 kWh in one hour is above the 50 kW a house meter can show.
            _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", 60),
            # Values Python cannot hold: a time that leaves the calendar when
            # moved to UTC, and an integer too large for a float.
            _entry("0001-01-01T00:00:00+01:00", "0001-01-01T01:00:00+01:00"),
            _entry("9999-12-31T22:30:00-05:00", "9999-12-31T23:30:00-05:00"),
            _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", 10**400),
        ],
    )
    def test_an_invalid_entry_is_left_out_and_counted(self, entry: object) -> None:
        good = _entry("2026-12-19T12:00:00+00:00", "2026-12-19T13:00:00+00:00", 0.4)

        forecast = parse_external_load_forecast([entry, good], UTC)

        assert forecast.rejected == 1
        assert [i.energy_kwh for i in forecast.intervals] == pytest.approx([0.4])

    def test_a_local_time_at_the_edge_of_the_calendar_is_left_out(self) -> None:
        """Without offset it is local time, and 00:00 in Tallinn is before year 1."""
        forecast = parse_external_load_forecast(
            [_entry("0001-01-01T00:00:00", "0001-01-01T01:00:00")], _TALLINN
        )

        assert forecast == ExternalLoadForecast(rejected=1)

    def test_of_two_overlapping_intervals_the_first_is_kept(self) -> None:
        forecast = parse_external_load_forecast(
            [
                _entry("2026-12-19T09:30:00+00:00", "2026-12-19T10:30:00+00:00", 2),
                _entry("2026-12-19T09:00:00+00:00", "2026-12-19T10:00:00+00:00", 1),
                _entry("2026-12-19T10:00:00+00:00", "2026-12-19T11:00:00+00:00", 3),
            ],
            UTC,
        )

        assert forecast.rejected == 1
        assert [i.energy_kwh for i in forecast.intervals] == pytest.approx([1.0, 3.0])

    def test_a_missing_attribute_is_an_empty_forecast(self) -> None:
        assert parse_external_load_forecast(None, UTC) == ExternalLoadForecast()

    @pytest.mark.parametrize("raw", ["[]", b"[]", 12, {"start": "x"}])
    def test_a_value_that_is_not_a_list_is_rejected(self, raw: object) -> None:
        assert parse_external_load_forecast(raw, UTC) == ExternalLoadForecast(
            rejected=1
        )

    def test_an_empty_list_is_an_empty_forecast(self) -> None:
        assert parse_external_load_forecast([], UTC) == ExternalLoadForecast()


class TestEnergyInSlot:
    """A slot has a value only when the forecast covers all of it."""

    def test_an_hourly_interval_is_spread_over_its_quarters(self) -> None:
        intervals = [_interval(9, 10, 1.5)]

        quarters = [
            external_load_in_slot(
                intervals,
                datetime(2026, 12, 19, 9, minute, tzinfo=UTC),
                datetime(2026, 12, 19, 9, minute, tzinfo=UTC) + timedelta(minutes=15),
            )
            for minute in (0, 15, 30, 45)
        ]

        assert quarters == pytest.approx([0.375] * 4)

    def test_quarter_intervals_add_up_to_an_hourly_slot(self) -> None:
        start = datetime(2026, 12, 19, 9, tzinfo=UTC)
        intervals = [
            ExternalLoadInterval(
                start + timedelta(minutes=15 * i),
                start + timedelta(minutes=15 * (i + 1)),
                energy,
            )
            for i, energy in enumerate((0.1, 0.2, 0.3, 0.4))
        ]

        assert external_load_in_slot(
            intervals, start, start + timedelta(hours=1)
        ) == pytest.approx(1.0)

    def test_a_slot_over_two_intervals_takes_its_share_of_each(self) -> None:
        intervals = [_interval(8, 10, 2.0), _interval(10, 11, 3.0)]

        energy = external_load_in_slot(
            intervals,
            datetime(2026, 12, 19, 9, 30, tzinfo=UTC),
            datetime(2026, 12, 19, 10, 30, tzinfo=UTC),
        )

        assert energy == pytest.approx(0.5 + 1.5)

    def test_a_zero_interval_gives_zero_not_none(self) -> None:
        energy = external_load_in_slot(
            [_interval(10, 14, 0.0)],
            datetime(2026, 12, 19, 11, tzinfo=UTC),
            datetime(2026, 12, 19, 12, tzinfo=UTC),
        )

        assert energy == pytest.approx(0.0)
        assert energy is not None

    @pytest.mark.parametrize(
        ("start_hour", "end_hour"),
        [
            (7, 8),  # before the forecast
            (8, 10),  # starts before it
            (10, 12),  # ends after it
            (12, 13),  # after the forecast
        ],
    )
    def test_a_slot_that_is_not_fully_covered_has_no_value(
        self, start_hour: int, end_hour: int
    ) -> None:
        energy = external_load_in_slot(
            [_interval(9, 11, 2.0)],
            datetime(2026, 12, 19, start_hour, tzinfo=UTC),
            datetime(2026, 12, 19, end_hour, tzinfo=UTC),
        )

        assert energy is None

    def test_a_gap_between_two_intervals_leaves_the_slot_without_value(self) -> None:
        intervals = [
            ExternalLoadInterval(
                datetime(2026, 12, 19, 9, tzinfo=UTC),
                datetime(2026, 12, 19, 9, 20, tzinfo=UTC),
                0.5,
            ),
            ExternalLoadInterval(
                datetime(2026, 12, 19, 9, 40, tzinfo=UTC),
                datetime(2026, 12, 19, 10, tzinfo=UTC),
                0.5,
            ),
        ]

        assert (
            external_load_in_slot(
                intervals,
                datetime(2026, 12, 19, 9, tzinfo=UTC),
                datetime(2026, 12, 19, 10, tzinfo=UTC),
            )
            is None
        )

    def test_an_empty_slot_has_no_value(self) -> None:
        moment = datetime(2026, 12, 19, 9, tzinfo=UTC)

        assert external_load_in_slot([_interval(9, 10, 1.0)], moment, moment) is None

    def test_the_slot_and_the_interval_may_be_in_different_zones(self) -> None:
        energy = external_load_in_slot(
            [_interval(7, 8, 1.5)],
            datetime(2026, 12, 19, 9, tzinfo=_TALLINN),
            datetime(2026, 12, 19, 10, tzinfo=_TALLINN),
        )

        assert energy == pytest.approx(1.5)

    def test_both_folds_of_the_autumn_hour_keep_their_own_value(self) -> None:
        # 2026-10-25 03:00 EEST and 03:00 EET are one hour apart in UTC.
        first = datetime(2026, 10, 25, 0, tzinfo=UTC)
        intervals = [
            ExternalLoadInterval(first, first + timedelta(hours=1), 1.0),
            ExternalLoadInterval(
                first + timedelta(hours=1), first + timedelta(hours=2), 2.0
            ),
        ]

        first_fold = datetime(2026, 10, 25, 3, tzinfo=_TALLINN, fold=0)
        second_fold = datetime(2026, 10, 25, 3, tzinfo=_TALLINN, fold=1)
        after = datetime(2026, 10, 25, 4, tzinfo=_TALLINN)

        assert external_load_in_slot(
            intervals, first_fold, second_fold
        ) == pytest.approx(1.0)
        assert external_load_in_slot(intervals, second_fold, after) == pytest.approx(
            2.0
        )
