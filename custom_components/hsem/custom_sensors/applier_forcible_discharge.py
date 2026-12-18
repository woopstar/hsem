"""Forcible-discharge write sequence.

Extracted from ``applier.py`` to satisfy the repository's 30 KB /
1000-line file limit.  With two battery stacks each device is commanded at
its own share of the discharge power (issue #1521).
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN

from custom_components.hsem.custom_sensors.applier_caps import (
    _configured_battery_device_ids,
)
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.huawei import (
    async_set_forcible_discharge,
)
from custom_components.hsem.utils.inverter_verify import (
    ApplyResult,
    ApplyStatus,
    async_write_and_verify,
)
from custom_components.hsem.utils.logger import HSEM_LOGGER as _LOGGER
from custom_components.hsem.utils.misc import split_discharge_cap_w

# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------


def _device_discharge_powers(
    cfg: SensorConfig,
    live: LiveState,
    device_ids: list[str],
    max_discharge_power: int,
) -> list[int]:
    """Return the forcible-discharge power for each battery device.

    ``max_discharge_power`` is the whole battery's.  With two battery devices
    and a discharging-power entity for each, every device gets its own share,
    split as the discharge cap is (issue #1521); a device asked for more than
    its stack's limit would reject the command.  Otherwise each device keeps
    the full value, as before.
    """
    if len(device_ids) == 2 and cfg.huawei_solar_batteries_maximum_discharging_power_2:
        return list(
            split_discharge_cap_w(
                max_discharge_power,
                live.huawei_batteries_max_discharge_power_limit_w,
                live.huawei_batteries_2_max_discharge_power_limit_w,
            )
        )
    return [max_discharge_power] * len(device_ids)


async def _async_apply_forcible_discharge(
    sensor: Any,  # NOSONAR -- HA internal type; circular import risk
    cfg: SensorConfig,
    live: LiveState,
    current_required_kwh: float,
    max_discharge_power: int,
) -> list[ApplyResult]:
    """Issue a forcible-discharge command to the battery pack and verify acceptance.

    Returns:
        List of :class:`ApplyResult` entries (one per attempted battery device).
        Returns an empty list if preconditions are not met and no write is attempted.
    """
    battery_device_ids = _configured_battery_device_ids(cfg)
    if (
        live.battery_usable_capacity_kwh <= 0
        or current_required_kwh < 0
        or not battery_device_ids
    ):
        return []

    target_soc = int(
        live.huawei_batteries_end_of_discharge_soc_pct
    )  # discharge to floor
    target_soc = max(5, min(100, target_soc))  # clamp 5-100 for safety

    bat_fc_entity = cfg.huawei_solar_batteries_forcible_charge

    # Huawei exposes one pack-level forcible-charge sensor for all battery
    # devices. Once one device activates it, later devices correctly report
    # SKIPPED because the shared read-back already matches.
    def _read_fc_accepted() -> float | None:
        """Return 1.0 if forcible charge state is active (not stopped/empty),
        None otherwise.  The forcible_charge sensor reports a string like
        'Discharging at 5000W until 5.0%' when active, or 'Stopped' when idle."""
        if not bat_fc_entity:
            return None
        state = sensor.hass.states.get(bat_fc_entity)
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE, ""):
            return None
        if state.state.lower() == "stopped":
            return None
        return 1.0

    results: list[ApplyResult] = []
    powers = _device_discharge_powers(
        cfg, live, battery_device_ids, max_discharge_power
    )
    for device_id, device_power in zip(battery_device_ids, powers, strict=True):

        async def _write_fc(_dev: str = device_id, _power: int = device_power) -> None:
            await async_set_forcible_discharge(
                sensor,
                _dev,
                target_soc,
                _power,
            )

        result = await async_write_and_verify(
            entity_id=(bat_fc_entity or "forcible_charge") + f":{device_id}",
            desired=1.0,
            writer=_write_fc,
            reader=_read_fc_accepted,
            # The forcible_charge sensor changes state immediately when the
            # command is accepted — no need for wide tolerance or retries.
            tolerance=0.0,
            max_retries=3,
        )
        results.append(result)
        _LOGGER.debug(
            "Excess battery export: Set forcible discharge for device %s to %d%% "
            "SOC at %dW power. Verify result: %s",
            device_id,
            target_soc,
            device_power,
            result.status.value,
        )
        if result.status in {ApplyStatus.FAILED, ApplyStatus.UNVERIFIED}:
            break
    return results
