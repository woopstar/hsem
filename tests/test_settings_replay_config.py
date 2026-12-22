"""Tests for the option that switches the nightly settings replay on (issue #1530).

The replay costs minutes of planner runs every night, so it is opt-in.  These
tests pin the default, the flow field and the path of the saved value into the
sensor configuration.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.hsem.const import DEFAULT_CONFIG_VALUES
from custom_components.hsem.custom_sensors.config_reader import build_sensor_config
from custom_components.hsem.flows.battery_economics import (
    get_battery_economics_step_schema,
    validate_battery_economics_input,
)
from custom_components.hsem.models.sensor_config import SensorConfig
from tests.test_flow_step_routing import _serialized_fields
from tests.test_flow_step_validators import _VALID_BATTERY_ECONOMICS_INPUT

_KEY = "hsem_settings_replay_enabled"


def _entry(options: dict[str, Any] | None = None) -> MagicMock:
    entry = MagicMock()
    entry.options = dict(options or {})
    entry.data = {}
    return entry


def test_the_replay_is_off_by_default() -> None:
    """Nobody gets nightly planner runs without asking for them."""
    assert DEFAULT_CONFIG_VALUES[_KEY] is False
    assert SensorConfig().settings_replay_enabled is False
    assert build_sensor_config(_entry()).settings_replay_enabled is False


def test_the_saved_option_reaches_the_configuration() -> None:
    """On in the options is on in the sensor configuration."""
    assert build_sensor_config(_entry({_KEY: True})).settings_replay_enabled is True
    assert build_sensor_config(_entry({_KEY: False})).settings_replay_enabled is False


@pytest.mark.asyncio
async def test_the_step_offers_the_switch_next_to_the_settings_it_evaluates() -> None:
    """It follows the price tail and the load reserve in the same step."""
    fields = _serialized_fields(await get_battery_economics_step_schema(None))
    names = [field["name"] for field in fields]
    by_name = {field["name"]: field for field in fields}

    assert names[-3:] == [
        "hsem_terminal_price_tail_enabled",
        "hsem_load_reserve_enabled",
        _KEY,
    ]
    assert by_name[_KEY]["default"] is False
    assert by_name[_KEY]["selector"] == {"boolean": {}}
    assert by_name[_KEY]["required"] is True


@pytest.mark.asyncio
async def test_the_saved_value_is_offered_again() -> None:
    """Reopening the step shows what was saved."""
    fields = {
        field["name"]: field
        for field in _serialized_fields(
            await get_battery_economics_step_schema(_entry({_KEY: True}))
        )
    }

    assert fields[_KEY]["default"] is True


@pytest.mark.asyncio
async def test_the_step_requires_the_switch() -> None:
    """A submission without it is rejected like any other missing field."""
    complete = dict(_VALID_BATTERY_ECONOMICS_INPUT)
    missing = {key: value for key, value in complete.items() if key != _KEY}

    assert await validate_battery_economics_input(complete) == {}
    assert await validate_battery_economics_input(missing) == {_KEY: "required"}
