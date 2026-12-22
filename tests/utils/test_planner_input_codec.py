"""Tests for rebuilding a planner input from its JSON form (issues #1037, #1530).

The backtest shim's own tests (``tests/backtest/test_replay_shim.py``) cover
the round trip through a diagnostics payload.  These pin the codec the shim
and the on-device settings replay share: what it rebuilds, and that whatever
it could not map is reported instead of dropped quietly.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.hsem.models.load_error_profile import LoadErrorProfile
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.price_point import PricePoint
from custom_components.hsem.models.solcast_slot import SolcastSlot
from custom_components.hsem.utils.diagnostics import planner_input_to_dict
from custom_components.hsem.utils.planner_input_codec import (
    DATETIME_FIELDS,
    planner_input_from_json,
)

_DEADLINE = datetime(2026, 6, 11, 7, 0, tzinfo=ZoneInfo("Europe/Copenhagen"))


def _input() -> PlannerInput:
    return replace(
        PlannerInput(),
        now_iso="2026-06-10T12:00:00+02:00",
        price_points=[PricePoint(hour=12, import_price=1.5, export_price=0.4)],
        solcast_slots=[SolcastSlot(hour=12, pv_estimate=2.5)],
        ev_planned_load_deadline=_DEADLINE,
        load_error_profile=LoadErrorProfile(errors={600: 0.25}),
    )


def test_a_serialised_input_is_rebuilt_faithfully() -> None:
    """Nested lists, datetimes and the load error history all come back."""
    original = _input()

    decoded = planner_input_from_json(
        json.loads(json.dumps(planner_input_to_dict(original)))
    )

    assert (decoded.dropped, decoded.missing) == ((), ())
    assert not decoded.dropped_nested
    assert not decoded.malformed_datetimes
    assert decoded.planner_input == original
    assert decoded.planner_input.ev_planned_load_deadline == _DEADLINE
    assert "ev_planned_load_deadline" in DATETIME_FIELDS


def test_the_solver_time_limit_is_kept_unless_another_is_asked_for() -> None:
    """The device replays under the recorded limit, the backtest under its own."""
    raw = planner_input_to_dict(replace(_input(), planner_solver_time_limit_s=3.5))

    kept = planner_input_from_json(raw).planner_input
    replaced = planner_input_from_json(raw, solver_time_limit_s=60.0).planner_input

    assert kept.planner_solver_time_limit_s == pytest.approx(3.5)
    assert replaced.planner_solver_time_limit_s == pytest.approx(60.0)


def test_what_cannot_be_mapped_is_reported() -> None:
    """A dropped field, a missing one, a stale nested key and a bad datetime."""
    raw = planner_input_to_dict(_input())
    raw["field_of_a_later_version"] = 1
    del raw["battery_soc_pct"]
    raw["solcast_slots"] = [{"hour": 12, "pv_estimate": 2.5, "gone": True}, "junk"]
    raw["ev_planned_load_deadline"] = "not a time"
    raw["ev_second_planned_load_deadline"] = 1234

    decoded = planner_input_from_json(raw)

    assert decoded.dropped == ("field_of_a_later_version",)
    assert decoded.missing == ("battery_soc_pct",)
    assert decoded.dropped_nested == {"solcast_slots": ["gone"]}
    assert decoded.malformed_datetimes == {
        "ev_planned_load_deadline": "not a time",
        "ev_second_planned_load_deadline": "1234",
    }
    assert decoded.planner_input.solcast_slots == [
        SolcastSlot(hour=12, pv_estimate=2.5)
    ]
    assert decoded.planner_input.ev_planned_load_deadline is None
    assert decoded.planner_input.battery_soc_pct == pytest.approx(
        PlannerInput().battery_soc_pct
    )


def test_a_datetime_that_is_already_one_is_kept() -> None:
    """A caller may hand over a payload that was rebuilt before."""
    raw = {**planner_input_to_dict(_input()), "ev_planned_load_deadline": _DEADLINE}

    decoded = planner_input_from_json(raw)

    assert decoded.planner_input.ev_planned_load_deadline == _DEADLINE
    assert decoded.malformed_datetimes == {}
