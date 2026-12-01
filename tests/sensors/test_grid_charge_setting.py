"""The planner's reading of the Huawei grid charge maximum power (issue #1500)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from homeassistant.exceptions import HomeAssistantError

from custom_components.hsem.custom_sensors.discharge_power_inputs import (
    read_max_charge_power_limit,
)
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig

_MODULE = "custom_components.hsem.custom_sensors.discharge_power_inputs"
_ENTITY = "number.batteries_grid_charge_maximum_power"


def _cfg(*, entity: str | None = _ENTITY, phase_aware: bool = False) -> SensorConfig:
    cfg = SensorConfig()
    cfg.huawei_solar_batteries_grid_charge_maximum_power = entity
    cfg.phase_aware_charging_enabled = phase_aware
    return cfg


def _read(cfg: SensorConfig, value: object) -> tuple[LiveState, MagicMock]:
    state = LiveState()
    with (
        patch(f"{_MODULE}.entity_attribute_float", return_value=None),
        patch(
            f"{_MODULE}.ha_get_entity_state_and_convert",
            side_effect=value if isinstance(value, Exception) else None,
            return_value=None if isinstance(value, Exception) else value,
        ) as reader,
    ):
        read_max_charge_power_limit(MagicMock(), cfg, state)
    return state, reader


def test_the_setting_is_read_for_the_planner() -> None:
    state, reader = _read(_cfg(), 2000.0)

    assert state.huawei_batteries_grid_charge_setting_w == pytest.approx(2000.0)
    assert reader.call_args.args[1] == _ENTITY
    assert state.missing_entities_list == []


def test_an_unconfigured_entity_is_no_limit_and_not_missing() -> None:
    state, reader = _read(_cfg(entity=None), 2000.0)

    assert state.huawei_batteries_grid_charge_setting_w is None
    reader.assert_not_called()
    assert state.missing_entities_list == []


def test_phase_aware_charging_owns_the_entity() -> None:
    """HSEM writes the entity then; reading it back would be a feedback loop."""
    state, reader = _read(_cfg(phase_aware=True), 300.0)

    assert state.huawei_batteries_grid_charge_setting_w is None
    reader.assert_not_called()


@pytest.mark.parametrize(
    "error",
    [HomeAssistantError("x"), ValueError("x"), TypeError("x"), AttributeError("x")],
)
def test_an_unreadable_entity_is_no_limit(error: Exception) -> None:
    state, _reader = _read(_cfg(), error)

    assert state.huawei_batteries_grid_charge_setting_w is None
    assert state.missing_entities_list == []


def test_an_unavailable_state_is_no_limit() -> None:
    state, _reader = _read(_cfg(), None)

    assert state.huawei_batteries_grid_charge_setting_w is None
