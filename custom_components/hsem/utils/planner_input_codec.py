"""Rebuild a :class:`PlannerInput` from its JSON form (issues #1037, #1530).

``utils/diagnostics.py::planner_input_to_dict`` serialises the planner input
with ``asdict()``, nulling only ``solar_corrector``.  This module is the
inverse.  Two callers need it: the backtest harness, which replays recorded
cycles offline (``tests/backtest/replay.py``), and the nightly settings replay
(``utils/settings_replay.py``), which replays the cycles HSEM recorded on the
device.

Three things do not survive ``asdict()`` + JSON on their own and are rebuilt
here:

* the nested ``HourlyConsumptionAverage`` / ``LoadForecastSlot`` /
  ``PricePoint`` / ``SolcastSlot`` lists, which arrive as plain dicts;
* the ``datetime`` fields (EV deadlines and charger-power holds), which arrive
  as ISO-8601 strings;
* ``solar_corrector``, which is pinned back to ``None``.

Everything that could not be mapped is reported on
:class:`DecodedPlannerInput` rather than dropped quietly, because a replay
that silently loses an input produces numbers that look real and are not.

No Home Assistant imports.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import datetime
from typing import Any

from custom_components.hsem.models.hourly_consumption_average import (
    HourlyConsumptionAverage,
)
from custom_components.hsem.models.load_error_profile import LoadErrorProfile
from custom_components.hsem.models.load_forecast_slot import LoadForecastSlot
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.models.price_point import PricePoint
from custom_components.hsem.models.price_profile import PriceProfile
from custom_components.hsem.models.solcast_slot import SolcastSlot

#: Nested dataclass lists that ``asdict()`` flattened into lists of dicts.
_NESTED: dict[str, type[Any]] = {
    "consumption_averages": HourlyConsumptionAverage,
    "load_forecast_slots": LoadForecastSlot,
    "price_points": PricePoint,
    "solcast_slots": SolcastSlot,
}


def _datetime_field_names() -> frozenset[str]:
    """Return every ``PlannerInput`` field annotated as a ``datetime``.

    Derived from the dataclass rather than hard-coded so that a datetime field
    added to ``PlannerInput`` later cannot silently start replaying as a raw
    ISO string.  ``PlannerInput`` uses ``from __future__ import annotations``,
    so ``Field.type`` is the annotation source text.

    Returns:
        The names of all datetime-annotated fields.
    """
    return frozenset(f.name for f in fields(PlannerInput) if "datetime" in str(f.type))


#: Fields serialised as ISO-8601 strings that must be parsed back.
DATETIME_FIELDS: frozenset[str] = _datetime_field_names()


@dataclass(frozen=True)
class DecodedPlannerInput:
    """A rebuilt planner input and what could not be mapped onto it.

    Attributes:
        planner_input: The rebuilt input.
        dropped: Keys the JSON form has but ``PlannerInput`` no longer defines.
        missing: ``PlannerInput`` fields the JSON form did not carry; they are
            left at their dataclass defaults.
        dropped_nested: Per nested list, keys dropped from each element.
        malformed_datetimes: Datetime fields whose value was neither ``None``
            nor a parseable ISO-8601 string, mapped to the raw value.  They
            are ``None`` on the rebuilt input.
    """

    planner_input: PlannerInput
    dropped: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    dropped_nested: Mapping[str, list[str]] | None = None
    malformed_datetimes: Mapping[str, str] | None = None


def _build_nested(cls: type[Any], rows: list[Any]) -> tuple[list[Any], list[str]]:
    """Rebuild one nested dataclass list, reporting keys the class lacks.

    Args:
        cls: The nested dataclass to instantiate.
        rows: The serialised rows, each a dict of field name to value.

    Returns:
        The rebuilt objects and the sorted set of keys no longer defined on
        ``cls``.
    """
    known = {f.name for f in fields(cls)}
    dicts = [row for row in rows if isinstance(row, dict)]
    dropped = sorted({k for row in dicts for k in row if k not in known})
    built = [cls(**{k: v for k, v in row.items() if k in known}) for row in dicts]
    return built, dropped


def _parse_datetime(value: Any) -> tuple[datetime | None, str | None]:
    """Parse one serialised datetime field.

    Args:
        value: The raw value — ``None``, an ISO-8601 string, or (when a caller
            handed over an already-rebuilt payload) a ``datetime``.

    Returns:
        A ``(parsed, malformed)`` pair.  Exactly one element is ``None``:
        ``malformed`` carries the raw value's ``repr`` when it could not be
        parsed.
    """
    if value is None or isinstance(value, datetime):
        return value, None
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value), None
        except ValueError:
            return None, value
    return None, repr(value)


def planner_input_from_json(
    raw: Mapping[str, Any], *, solver_time_limit_s: float | None = None
) -> DecodedPlannerInput:
    """Rebuild a planner input from the dict ``planner_input_to_dict`` made.

    Args:
        raw: The serialised planner input.
        solver_time_limit_s: MILP solver time limit to plan with; ``None``
            keeps the recorded value.

    Returns:
        The rebuilt input and anything that could not be mapped.
    """
    known = {f.name for f in fields(PlannerInput)}
    kwargs: dict[str, Any] = {}
    dropped_nested: dict[str, list[str]] = {}
    malformed: dict[str, str] = {}

    for key, value in raw.items():
        if key not in known:
            continue
        if key in _NESTED and isinstance(value, list):
            built, nested_dropped = _build_nested(_NESTED[key], value)
            kwargs[key] = built
            if nested_dropped:
                dropped_nested[key] = nested_dropped
        elif key == "price_profile" and isinstance(value, dict):
            kwargs[key] = PriceProfile.from_dict(value)
        elif key == "load_error_profile" and isinstance(value, dict):
            kwargs[key] = LoadErrorProfile.from_dict(value)
        elif key in DATETIME_FIELDS:
            parsed, bad = _parse_datetime(value)
            kwargs[key] = parsed
            if bad is not None:
                malformed[key] = bad
        else:
            kwargs[key] = value

    # The solar corrector is a runtime object the JSON form nulls out.
    kwargs["solar_corrector"] = None
    if solver_time_limit_s is not None:
        kwargs["planner_solver_time_limit_s"] = solver_time_limit_s

    return DecodedPlannerInput(
        planner_input=PlannerInput(**kwargs),
        dropped=tuple(sorted(k for k in raw if k not in known)),
        missing=tuple(sorted(k for k in known if k not in raw)),
        dropped_nested=dropped_nested,
        malformed_datetimes=malformed,
    )
