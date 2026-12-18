"""Split the battery discharge cap over one or two discharging-power entities.

Each Huawei inverter's ``maximum_discharging_power`` number entity limits only
the battery stack on that inverter.  With two stacks on two inverters (for
example behind an EMMA) a cap written to the first entity alone leaves the
second stack discharging at its own limit: during an EV session with a 0 W cap
the second stack drained from 71 % to 5 % (issue #1521).  When a second entity
is configured the cap is split over both, and both writes are verified.

The writes themselves stay in ``applier.py``; this module holds the targets,
the warning and the log line.
"""

from __future__ import annotations

from typing import Any

from custom_components.hsem.custom_sensors.applier_caps import _fmt_live_power_w
from custom_components.hsem.models.hourly_recommendation import HourlyRecommendation
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.logger import (
    HSEM_LOGGER as _LOGGER,
    log_latched_warning,
)
from custom_components.hsem.utils.misc import split_discharge_cap_w

#: A commanded value within this distance of the target needs no write.
_MATCH_TOLERANCE_W = 0.5


def discharge_cap_targets(
    cfg: SensorConfig, live: LiveState, cap_w: int
) -> list[tuple[str | None, int, float | None]]:
    """Return ``(entity_id, desired_w, commanded_w)`` per discharging-power entity.

    Without a second entity the whole cap goes to the first, as before.  With
    one, :func:`~utils.misc.split_discharge_cap_w` splits it in proportion to
    the entities' ``max`` attributes (issue #1521).

    Args:
        cfg: Current sensor configuration.
        live: Live state snapshot.
        cap_w: Total discharge cap for the battery in watts.
    """
    first = cfg.huawei_solar_batteries_maximum_discharging_power
    second = cfg.huawei_solar_batteries_maximum_discharging_power_2
    if not second:
        return [(first, cap_w, live.huawei_batteries_max_discharge_power_w)]
    first_w, second_w = split_discharge_cap_w(
        cap_w,
        live.huawei_batteries_max_discharge_power_limit_w,
        live.huawei_batteries_2_max_discharge_power_limit_w,
    )
    return [
        (first, first_w, live.huawei_batteries_max_discharge_power_w),
        (second, second_w, live.huawei_batteries_2_max_discharge_power_w),
    ]


def cap_matches(commanded_w: float | None, desired_w: int) -> bool:
    """Return whether the commanded value already equals the target."""
    return commanded_w is not None and abs(commanded_w - desired_w) < _MATCH_TOLERANCE_W


def warn_second_stack_unmanaged(sensor: Any, cfg: SensorConfig) -> None:
    """Warn once when a second battery has no discharging-power entity.

    Its stack then keeps whatever discharge limit it has, so no cap HSEM
    computes (EV, hold, reserve) reaches it (issue #1521).
    """
    log_latched_warning(
        sensor,
        "max_discharge_power_2",
        bool(cfg.huawei_solar_device_id_batteries_2)
        and not cfg.huawei_solar_batteries_maximum_discharging_power_2,
        "A second battery device is configured, but no second maximum "
        "discharging power entity: HSEM only limits the first stack's "
        "discharge. Select the second inverter's entity in the Huawei Solar "
        "settings.",
    )


def log_discharge_cap(
    live: LiveState,
    rec: HourlyRecommendation,
    cap_w: int,
    cap_reason: str,
    written: list[str],
) -> None:
    """Log a capped discharge write with every entity's share."""
    _LOGGER.debug(
        "%s — capped max discharge power to %d W (%s) "
        "(planned_ev_power=%dW planned_ev2_power=%dW "
        "ev_total_load=%.3fkWh live_ev_power=%s live_ev2_power=%s "
        "planned_discharge=%.3fkWh)",
        cap_reason,
        cap_w,
        ", ".join(written),
        rec.ev_charger_calculated_power,
        rec.ev_second_charger_calculated_power,
        rec.ev_total_planned_load_kwh,
        _fmt_live_power_w(live.ev.power_w),
        _fmt_live_power_w(live.ev_second.power_w),
        rec.batteries_discharged_kwh,
    )
