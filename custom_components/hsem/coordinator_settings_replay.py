"""Record planner cycles and replay completed days with other settings (issue #1530).

Opt-in (``hsem_settings_replay_enabled``).  Two jobs, both read-only towards
the planner and the hardware:

- every cycle, keep the planner input of the first plan of each clock hour
  (:func:`async_record_cycle`);
- after the performance evaluation that scores a completed local day, replay
  that day once with each value of each evaluated setting
  (:func:`start_settings_replay`).  That evaluation runs in the first slot
  after local midnight, so the replay is nightly.

The replay runs in a worker thread of its own, made for the run and shut down
after it, so minutes of planner runs never hold a worker of Home Assistant's
shared pool, which the live planner uses.  It is never awaited by a cycle,
stops before its next planner run when the integration unloads or Home
Assistant stops, and has a wall-clock limit per day.

Nothing here changes a setting: the result is published on
``sensor.hsem_settings_recommendation`` and the user decides.
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from homeassistant.core import HomeAssistant

from custom_components.hsem.coordinator_persistence import persist_all_trackers
from custom_components.hsem.coordinator_state import CoordinatorSharedState
from custom_components.hsem.models.load_error_profile import LoadErrorProfile
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.models.settings_replay_history import (
    SettingsReplayHistory,
)
from custom_components.hsem.utils.diagnostics import planner_input_to_dict
from custom_components.hsem.utils.logger import async_log
from custom_components.hsem.utils.performance_scoring import PerformanceRequest
from custom_components.hsem.utils.settings_replay import (
    SETTINGS,
    VALUE_OFF,
    VALUE_ON,
    DayReplay,
    SettingsReplayRequest,
    hour_key,
    replay_day,
)

#: Name of the history file under ``.storage``.
HISTORY_FILE = "hsem_settings_replay.json"

#: Wall-clock limit for one hindsight solve, as for the performance sensors.
ORACLE_TIME_LIMIT_S = 10.0

#: Wall-clock limit for the replay of one day.  Values it does not reach are
#: left out of that day, so slow solves cannot occupy the device for hours.
RUN_TIME_LIMIT_S = 600.0

#: Sleep after each planner run of the replay.
PAUSE_BETWEEN_RUNS_S = 0.02

#: Name prefix of the replay's worker thread.
EXECUTOR_THREAD_NAME = "hsem_settings_replay"


def current_settings(cfg: SensorConfig) -> dict[str, str]:
    """Return the value each evaluated setting has in the configuration.

    Args:
        cfg: The sensor configuration.
    """
    return {
        setting.key: (
            VALUE_ON
            if getattr(cfg, setting.option.removeprefix("hsem_")) is True
            else VALUE_OFF
        )
        for setting in SETTINGS
    }


async def init_settings_replay_history(
    history: SettingsReplayHistory, hass: HomeAssistant
) -> None:
    """Restore the settings replay history from disk, once.

    Args:
        history: The settings replay history instance.
        hass: Home Assistant instance.
    """
    if history.history_file:
        return
    history.history_file = str(Path(hass.config.config_dir) / ".storage" / HISTORY_FILE)
    await history.load_history()


async def async_record_cycle(
    coordinator: CoordinatorSharedState, cfg: SensorConfig
) -> None:
    """Keep the latest planner input when its clock hour has none yet.

    Never raises: the caller goes on to schedule the performance evaluation.

    Args:
        coordinator: The running coordinator.
        cfg: The sensor configuration.
    """
    try:
        await _async_record_cycle(coordinator, cfg)
    except Exception as exc:
        async_log(
            "error",
            "Recording the planner cycle for the settings replay failed: %s: %r",
            type(exc).__name__,
            exc,
        )


async def _async_record_cycle(
    coordinator: CoordinatorSharedState, cfg: SensorConfig
) -> None:
    """Keep the latest planner input when its clock hour has none yet.

    The load error history is stored with the input also while the pre-peak
    reserve is off, so the replay can plan with it switched on.
    """
    history = getattr(coordinator, "_settings_replay_history", None)
    planner_input = coordinator._last_planner_input
    if history is None or planner_input is None or not cfg.settings_replay_enabled:
        return
    built_at = datetime.fromisoformat(planner_input.now_iso)
    if built_at.tzinfo is None:
        return
    await init_settings_replay_history(history, coordinator.hass)
    if history.has_cycle(built_at):
        return
    profile = planner_input.load_error_profile
    if profile is None:
        profile = LoadErrorProfile.from_records(coordinator._prediction_tracker.records)
    history.record_cycle(
        built_at,
        planner_input_to_dict(
            replace(planner_input, solar_corrector=None, load_error_profile=profile)
        ),
    )
    await persist_all_trackers(coordinator, only=["_settings_replay_history"])


def build_replay_requests(
    history: SettingsReplayHistory, request: PerformanceRequest
) -> list[SettingsReplayRequest]:
    """Return one replay request per completed day that has none yet.

    Args:
        history: The settings replay history.
        request: The performance evaluation's request, whose slots are
            already detached from the tracker.
    """
    if request.site is None:
        return []
    return [
        SettingsReplayRequest(
            day=day,
            keys=keys,
            slots={key: request.slots[key] for key in keys if key in request.slots},
            slot_minutes=request.slot_minutes,
            site=request.site,
            cycles={
                hour: history.cycles[hour]
                for hour in sorted({hour_key(key) for key in keys})
                if hour in history.cycles
            },
            oracle_time_limit_s=ORACLE_TIME_LIMIT_S,
            budget_s=RUN_TIME_LIMIT_S,
            pause_s=PAUSE_BETWEEN_RUNS_S,
        )
        for day, keys in request.days
        if day not in history.days
    ]


async def start_settings_replay(
    coordinator: CoordinatorSharedState, request: PerformanceRequest
) -> None:
    """Start the replay of the days *request* just completed, if it is due.

    Does nothing while the option is off, while an earlier replay is still
    running, or when every completed day has been replayed.

    Args:
        coordinator: The running coordinator.
        request: The performance evaluation's request.
    """
    history = getattr(coordinator, "_settings_replay_history", None)
    cfg = getattr(coordinator, "_cfg", None)
    if history is None or cfg is None or not cfg.settings_replay_enabled:
        return
    task = coordinator._settings_replay_task
    if task is not None and not task.done():
        return
    await init_settings_replay_history(history, coordinator.hass)
    requests = build_replay_requests(history, request)
    if not requests:
        return
    cancel = coordinator._settings_replay_cancel = threading.Event()
    coordinator._settings_replay_task = coordinator.hass.async_create_background_task(
        _async_replay(coordinator, requests, cancel), name="hsem_settings_replay"
    )


def cancel_settings_replay(coordinator: CoordinatorSharedState) -> None:
    """Stop the running replay, if any, before its next planner run.

    Does not wait: a replay inside a planner run finishes that run, and its
    thread then ends.

    Args:
        coordinator: The coordinator that is unloading.
    """
    cancel = getattr(coordinator, "_settings_replay_cancel", None)
    if cancel is not None:
        cancel.set()
    task = getattr(coordinator, "_settings_replay_task", None)
    if task is not None and not task.done():
        task.cancel()
    coordinator._settings_replay_task = None


async def _async_replay(
    coordinator: CoordinatorSharedState,
    requests: list[SettingsReplayRequest],
    cancel: threading.Event,
) -> None:
    """Replay *requests* one day at a time in a worker thread of their own.

    Never raises: a replay that fails is logged and leaves its day without a
    comparison.
    """
    hass = coordinator.hass
    history = coordinator._settings_replay_history

    def stopped() -> bool:
        return cancel.is_set() or bool(hass.is_stopping)

    executor = ThreadPoolExecutor(
        max_workers=1, thread_name_prefix=EXECUTOR_THREAD_NAME
    )
    try:
        for request in requests:
            result: DayReplay | None = await asyncio.get_running_loop().run_in_executor(
                executor, replay_day, request, stopped
            )
            if result is None:
                return
            # Under the update lock, as a cycle's saves are: a data import
            # holds it while it unloads the integration, which cancels this
            # task before it can write over the imported file.
            async with coordinator._update_lock:
                history.add(result)
                await persist_all_trackers(
                    coordinator, only=["_settings_replay_history"]
                )
            async_log(
                "info",
                "Settings replay of %s took %.0f s from %d planner cycle(s): %s",
                result.day,
                result.seconds,
                result.cycles,
                result.reason or f"{len(result.regrets)} setting(s) compared",
            )
    except asyncio.CancelledError:
        cancel.set()
        raise
    except Exception as exc:
        async_log("error", "Settings replay failed: %s: %r", type(exc).__name__, exc)
    finally:
        executor.shutdown(wait=False)
