"""Charge power limits the planner plans against (issues #1364, #1500, #1513).

The planner has two charge power inputs: the maximum charging power, the
limit for any charging, and the grid charge maximum power, the limit for
charging from the grid.  This module derives both from the live state and,
when ``hsem_batteries_cold_charge_limit_enabled`` is on, lowers the grid
charge limit to the power the battery took at its present temperature
(:mod:`~custom_components.hsem.utils.charge_rate_learner`).

It also gives the charge rate learner the two numbers it compares a slot
against: what the planner planned with, and what was commanded.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.charge_rate_learner import (
    ChargeRateLearner,
    band_index,
    band_label,
)
from custom_components.hsem.utils.conversion import convert_to_float
from custom_components.hsem.utils.persistence import finite_float

#: Planning charge power when the inverter reports nothing.
DEFAULT_MAX_CHARGE_POWER_W = 5000.0


def _positive(value: float | None) -> float | None:
    """Return *value* when it is finite and above zero, else ``None``."""
    parsed = finite_float(value)
    return parsed if parsed is not None and parsed > 0.0 else None


def planning_max_charge_power_w(cfg: SensorConfig, live: LiveState) -> float:
    """Return the charging power the planner may schedule, in watts.

    While the top-up charge power scaling is on (issue #1364) HSEM owns the
    commanded ``maximum_charging_power`` and writes slot-sized values to it,
    so the planner must plan against the entity's ``max`` attribute — the
    hardware capability — or a scaled write would become the next cycle's
    ceiling (the discharge-side lesson of issue #592).  With the scaling off
    the commanded value is the user's setting and is honoured as before.

    Args:
        cfg: Current sensor configuration.
        live: Live state snapshot.

    Returns:
        The planning limit in watts, defaulting to 5000 when nothing is known.
    """
    if float(cfg.batteries_topup_min_power_pct or 0.0) > 0.0:
        limit = convert_to_float(live.huawei_batteries_max_charge_power_limit_w)
        if limit is not None and limit > 0.0:
            return limit
    return (
        convert_to_float(live.huawei_batteries_max_charge_power_w)
        or DEFAULT_MAX_CHARGE_POWER_W
    )


def planned_grid_charge_power_w(cfg: SensorConfig, live: LiveState) -> float:
    """Return the grid charge power the planner plans with before temperature.

    The lower of the maximum charging power and the user's grid charge
    maximum power (issue #1500).
    """
    max_w = planning_max_charge_power_w(cfg, live)
    setting_w = _positive(live.huawei_batteries_grid_charge_setting_w)
    return max_w if setting_w is None else min(max_w, setting_w)


def commanded_charge_power_w(live: LiveState) -> float | None:
    """Return the lowest charge power command in force, in W, or ``None``.

    Covers the commanded maximum charging power (lowered by the top-up
    scaling) and the grid charge maximum power (written by the phase
    limiter, or set by the user).
    """
    values = [
        v
        for v in (
            _positive(live.huawei_batteries_max_charge_power_w),
            _positive(live.huawei_batteries_grid_charge_max_power_w),
            _positive(live.huawei_batteries_grid_charge_setting_w),
        )
        if v is not None
    ]
    return min(values) if values else None


def grid_charge_soc_cutoff_pct(live: LiveState) -> float:
    """Return the SoC at which charging from the grid stops, in percent."""
    values = [
        v
        for v in (
            finite_float(live.huawei_batteries_grid_charge_cutoff_soc_pct),
            finite_float(live.huawei_batteries_charging_cutoff_capacity_pct),
        )
        if v is not None
    ]
    return min(values) if values else 100.0


@dataclass(frozen=True)
class GridChargeLimit:
    """The grid charge power limit for the planner and how it was chosen.

    Attributes:
        limit_w: Limit for the planner input, ``None`` for no limit.
        source: ``none``, ``inverter`` (the user's grid charge maximum
            power) or ``temperature`` (the learned power).
        reason: Why the learned power was or was not used.
        temperature_c: Battery temperature, or ``None``.
        learned_w: Learned power for that temperature, or ``None``.
    """

    limit_w: float | None
    source: str
    reason: str
    temperature_c: float | None
    learned_w: float | None

    def as_attributes(self) -> dict[str, Any]:
        """Return the fields for sensor attributes."""
        return {
            "grid_charge_limit_w": (
                None if self.limit_w is None else round(self.limit_w)
            ),
            "grid_charge_limit_source": self.source,
            "grid_charge_limit_reason": self.reason,
            "battery_temperature_c": self.temperature_c,
            "temperature_band": (
                None
                if self.temperature_c is None
                else band_label(band_index(self.temperature_c))
            ),
            "learned_power_w": (
                None if self.learned_w is None else round(self.learned_w)
            ),
        }


def resolve_grid_charge_limit(
    cfg: SensorConfig,
    live: LiveState,
    learner: ChargeRateLearner | None,
    now: datetime,
) -> GridChargeLimit:
    """Return the grid charge power limit for this cycle's plan.

    The learned power only ever lowers the limit.  It is used while
    ``hsem_batteries_cold_charge_limit_enabled`` is on, the battery
    temperature is known and its band has enough samples.

    Args:
        cfg: Current sensor configuration.
        live: Live state snapshot.
        learner: The charge rate learner, or ``None``.
        now: Current time, for the age of the samples.
    """
    setting_w = _positive(live.huawei_batteries_grid_charge_setting_w)
    temperature_c = finite_float(live.battery_temperature_c)
    learned_w = None if learner is None else learner.learned_power_w(temperature_c, now)
    if not cfg.batteries_cold_charge_limit_enabled:
        reason = "disabled"
    elif temperature_c is None:
        reason = "no_temperature"
    elif learned_w is None:
        reason = "learning"
    elif learned_w >= planned_grid_charge_power_w(cfg, live):
        reason = "not_limiting"
    else:
        return GridChargeLimit(
            learned_w, "temperature", "applied", temperature_c, learned_w
        )
    return GridChargeLimit(
        setting_w,
        "none" if setting_w is None else "inverter",
        reason,
        temperature_c,
        learned_w,
    )
