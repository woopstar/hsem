"""A synthetic recorded day for the settings replay tests (issue #1530).

Twenty-four hourly slots in UTC: a flat load of 1 kWh per hour, no PV, a cheap
night and an expensive evening, and a battery the meters saw idle at 50 %.
One planner cycle is recorded per hour.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from custom_components.hsem.models.performance_record import PerformanceSlot
from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.planner.hindsight_scoring import SiteLimits
from custom_components.hsem.utils.diagnostics import planner_input_to_dict
from custom_components.hsem.utils.recommendations import Recommendations
from custom_components.hsem.utils.settings_replay import SettingsReplayRequest

DAY = "2026-06-10"
START = datetime(2026, 6, 10, tzinfo=UTC)
HOUR = timedelta(hours=1)
KEYS: tuple[datetime, ...] = tuple(START + index * HOUR for index in range(24))

SITE = SiteLimits(
    rated_kwh=10.0,
    min_soc_pct=10.0,
    max_soc_pct=100.0,
    max_charge_kw=5.0,
    max_discharge_kw=5.0,
    charge_efficiency=0.95,
    discharge_efficiency=0.95,
)

#: Load of every hour in kWh.
LOAD_KWH = 1.0
START_SOC_PCT = 50.0


def price(hour: int) -> float:
    """Return the import price of a clock hour: cheap night, expensive evening."""
    if hour < 6:
        return 0.5
    return 3.0 if 17 <= hour < 21 else 1.5


def slots(**changes: Any) -> dict[datetime, PerformanceSlot]:
    """Return the day's recorded slots, with *changes* applied to every one."""
    return {
        key: PerformanceSlot(
            **{
                "start": key,
                "minutes": 60,
                "grid_import_kwh": LOAD_KWH,
                "grid_export_kwh": 0.0,
                "soc_start_pct": START_SOC_PCT,
                "soc_end_pct": START_SOC_PCT,
                "import_price": price(key.hour),
                "export_price": 0.2,
                "coverage_seconds": 3600.0,
                "control_seconds": 3600.0,
                "pv_kwh": 0.0,
                "ev_kwh": None,
                **changes,
            }
        )
        for key in KEYS
    }


def planner_input(at: datetime, **changes: Any) -> PlannerInput:
    """Return the planner input HSEM would have built at *at*."""
    return replace(PlannerInput(now_iso=at.isoformat(), interval_minutes=60), **changes)


def cycles(hours: range = range(24), **changes: Any) -> dict[datetime, dict[str, Any]]:
    """Return one serialised planner cycle per hour of *hours*.

    Each is built two minutes into its hour, as a live cycle is.
    """
    return {
        KEYS[hour]: planner_input_to_dict(
            planner_input(KEYS[hour] + timedelta(minutes=2), **changes)
        )
        for hour in hours
    }


def request(**changes: Any) -> SettingsReplayRequest:
    """Return the replay request of the day, with *changes* applied."""
    return replace(
        SettingsReplayRequest(
            day=DAY,
            keys=KEYS,
            slots=slots(),
            slot_minutes=60,
            site=SITE,
            cycles=cycles(),
            oracle_time_limit_s=10.0,
        ),
        **changes,
    )


class FakePlanner:
    """A planner whose plan depends on the pre-peak reserve setting only.

    With the reserve on it charges from the grid in the cheap night and runs
    self-consumption for the rest of the day; with it off the battery waits.
    Every input it was called with is kept.
    """

    def __init__(self) -> None:
        self.inputs: list[PlannerInput] = []

    def __call__(self, inp: PlannerInput) -> SimpleNamespace:
        """Return a 24-hour plan from the input's ``now_iso``."""
        self.inputs.append(inp)
        now = datetime.fromisoformat(inp.now_iso)
        planned = []
        for index in range(24):
            start = now + index * HOUR
            cheap = price(start.astimezone(UTC).hour) < 1.0
            if not inp.load_reserve_enabled:
                label = Recommendations.BatteriesWaitMode.value
            elif cheap:
                label = Recommendations.BatteriesChargeGrid.value
            else:
                label = Recommendations.BatteriesDischargeMode.value
            planned.append(
                SimpleNamespace(
                    start=start,
                    recommendation=label,
                    batteries_charged_kwh=1.9 if label.endswith("charge_grid") else 0.0,
                    batteries_discharged_kwh=0.0,
                )
            )
        return SimpleNamespace(slots=planned)
