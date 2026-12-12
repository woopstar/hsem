"""Feeds and persists the grid charge power learner (issue #1513).

Kept out of ``coordinator_cycle.py`` to respect the 30 KiB file limit.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from homeassistant.core import HomeAssistant

from custom_components.hsem.coordinator_persistence import persist_all_trackers
from custom_components.hsem.coordinator_state import CoordinatorSharedState
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.battery_temperature import sync_temperature_issue
from custom_components.hsem.utils.charge_power_limit import (
    commanded_charge_power_w,
    grid_charge_soc_cutoff_pct,
    planned_grid_charge_power_w,
)
from custom_components.hsem.utils.charge_rate_learner import (
    ChargeRateLearner,
    ChargeRateObservation,
)
from custom_components.hsem.utils.logger import async_log
from custom_components.hsem.utils.recommendations import Recommendations

HISTORY_FILE = "hsem_charge_rate.json"

#: Longest gap between two cycles of one slot (s), unless the update
#: interval is longer.
MAX_GAP_S = 600.0


async def init_charge_rate_learner(
    learner: ChargeRateLearner, hass: HomeAssistant
) -> None:
    """Restore the charge rate learner from disk, once.

    Args:
        learner: The charge rate learner instance.
        hass: Home Assistant instance.
    """
    if learner.history_file:
        return
    learner.history_file = str(Path(hass.config.config_dir) / ".storage" / HISTORY_FILE)
    await learner.load_history()


def charge_rate_observation(
    rec: HourlyRecommendation,
    live: LiveState,
    cfg: SensorConfig,
) -> ChargeRateObservation:
    """Return this cycle's reading of the live slot *rec*.

    The slot counts as grid charging only while HSEM controls the battery:
    the force mode is ``auto`` and HSEM is not read-only.

    Args:
        rec: The live slot's recommendation.
        live: The live HA entity state snapshot.
        cfg: The sensor configuration.
    """
    grid_charging = (
        rec.recommendation == Recommendations.BatteriesChargeGrid.value
        and live.force_working_mode_state == "auto"
        and not cfg.read_only
    )
    return ChargeRateObservation(
        slot_start=rec.start,
        slot_end=rec.end,
        grid_charging=grid_charging,
        power_w=live.huawei_batteries_charge_discharge_power_w,
        temperature_c=live.battery_temperature_c,
        soc_pct=live.huawei_batteries_soc_pct,
        soc_cutoff_pct=grid_charge_soc_cutoff_pct(live),
        commanded_w=commanded_charge_power_w(live),
        planned_w=planned_grid_charge_power_w(cfg, live),
    )


async def async_track_charge_rate(
    coordinator: CoordinatorSharedState,
    now: datetime,
    live: LiveState,
    cfg: SensorConfig,
) -> None:
    """Feed this cycle's battery reading to the charge rate learner.

    Keeps the repair issue for a disabled battery temperature entity in step
    (issue #1513).  Learning runs only when a battery temperature and a
    battery power sensor are configured.  Never raises: a failure here is logged and must not fail
    the cycle that called it.

    Args:
        coordinator: The running coordinator.
        now: Current time (timezone-aware).
        live: The live HA entity state snapshot.
        cfg: The sensor configuration.
    """
    try:
        # A disabled temperature entity gets a fixable repair issue.
        entry = getattr(coordinator, "_config_entry", None)
        if entry is not None:
            coordinator._battery_temperature_issue_raised = sync_temperature_issue(
                coordinator.hass,
                entry.entry_id,
                cfg.huawei_solar_batteries_temperature,
                getattr(coordinator, "_battery_temperature_issue_raised", None),
            )
        learner = getattr(coordinator, "_charge_rate_learner", None)
        rec = getattr(coordinator, "_hourly_recommendation", None)
        if (
            learner is None
            or rec is None
            or not cfg.huawei_solar_batteries_temperature
            or not cfg.huawei_solar_batteries_charge_discharge_power
        ):
            return
        await init_charge_rate_learner(learner, coordinator.hass)
        learner.update(
            now,
            charge_rate_observation(rec, live, cfg),
            max_gap_seconds=max(MAX_GAP_S, 2.0 * cfg.update_interval * 60.0),
        )
        if learner.dirty:
            await persist_all_trackers(coordinator, only=["_charge_rate_learner"])
    except Exception as exc:
        async_log("error", "Grid charge power tracking failed: %s", exc)
