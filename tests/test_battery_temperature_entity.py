"""Finding and enabling the Huawei Solar battery temperature (issue #1513).

Huawei Solar creates ``sensor.battery_1_temperature`` disabled.  HSEM finds
it in the entity registry, suggests it in the Huawei Solar step, accepts it
while disabled, and raises a fixable repair issue that enables it.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock, patch

import pytest

from homeassistant.helpers import entity_registry as er

from custom_components.hsem.const import DOMAIN
from custom_components.hsem.coordinator_charge_rate import async_track_charge_rate
from custom_components.hsem.coordinator_state import CoordinatorSharedState
from custom_components.hsem.flows.huawei_solar import (
    get_huawei_solar_step_schema,
    validate_huawei_solar_input,
)
from custom_components.hsem.models.live_state import LiveState
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.repairs import (
    EnableBatteryTemperatureFlow,
    async_create_fix_flow,
)
from custom_components.hsem.utils.battery_temperature import (
    TEMPERATURE_DISABLED_ISSUE_KEY,
    enable_entity,
    find_bms_temperature_entity_id,
    is_disabled,
    sync_temperature_issue,
    temperature_issue_id,
)

_MODULE = "custom_components.hsem.utils.battery_temperature"
_ENTITY = "sensor.battery_1_temperature"


class _Registry:
    """Minimal entity registry: ``entities``, ``async_get``, ``async_update_entity``."""

    def __init__(self, *entries: SimpleNamespace) -> None:
        self.entities = {e.entity_id: e for e in entries}

    def async_get(self, entity_id: str) -> SimpleNamespace | None:
        return self.entities.get(entity_id)

    def async_update_entity(self, entity_id: str, *, disabled_by: object) -> None:
        self.entities[entity_id].disabled_by = disabled_by


def _entry(
    entity_id: str = _ENTITY,
    *,
    platform: str = "huawei_solar",
    translation_key: str | None = "bms_temperature",
    disabled: bool = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        entity_id=entity_id,
        platform=platform,
        translation_key=translation_key,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION if disabled else None,
    )


@pytest.fixture
def registry() -> Any:
    reg = _Registry(
        _entry("sensor.battery_2_temperature"),
        _entry(),
        _entry("sensor.battery_1_pack_1_max_temperature", translation_key="x"),
        _entry("sensor.other_temperature", platform="template"),
    )
    with patch(f"{_MODULE}.er.async_get", return_value=reg):
        yield reg


class TestFind:
    """The BMS temperature is found by platform and translation key."""

    def test_battery_1_first(self, registry: Any) -> None:
        assert find_bms_temperature_entity_id(MagicMock()) == _ENTITY

    def test_none(self) -> None:
        with patch(f"{_MODULE}.er.async_get", return_value=_Registry()):
            assert find_bms_temperature_entity_id(MagicMock()) is None

    def test_disabled(self, registry: Any) -> None:
        assert is_disabled(MagicMock(), _ENTITY)
        assert not is_disabled(MagicMock(), None)
        assert not is_disabled(MagicMock(), "sensor.unknown")

    def test_enable(self, registry: Any) -> None:
        assert enable_entity(MagicMock(), _ENTITY) is True
        assert registry.entities[_ENTITY].disabled_by is None
        assert enable_entity(MagicMock(), _ENTITY) is False


class TestIssue:
    """The repair issue follows the entity's disabled state."""

    def test_raised_while_disabled(self, registry: Any) -> None:
        with patch(f"{_MODULE}.ir") as ir:
            assert sync_temperature_issue(MagicMock(), "e1", _ENTITY, None) is True
        kwargs = ir.async_create_issue.call_args.kwargs
        assert ir.async_create_issue.call_args.args[1:] == (
            DOMAIN,
            temperature_issue_id("e1"),
        )
        assert kwargs["is_fixable"] is True
        assert kwargs["translation_key"] == TEMPERATURE_DISABLED_ISSUE_KEY
        assert kwargs["data"] == {"entity_id": _ENTITY}

    def test_removed_once_enabled(self, registry: Any) -> None:
        registry.entities[_ENTITY].disabled_by = None
        with patch(f"{_MODULE}.ir") as ir:
            assert sync_temperature_issue(MagicMock(), "e1", _ENTITY, True) is False
        ir.async_delete_issue.assert_called_once()

    def test_unchanged_does_nothing(self, registry: Any) -> None:
        with patch(f"{_MODULE}.ir") as ir:
            assert sync_temperature_issue(MagicMock(), "e1", _ENTITY, True) is True
        ir.async_create_issue.assert_not_called()
        ir.async_delete_issue.assert_not_called()

    @pytest.mark.asyncio
    async def test_cycle_keeps_the_issue_in_step(self, registry: Any) -> None:
        cfg = SensorConfig()
        cfg.huawei_solar_batteries_temperature = _ENTITY
        coordinator = SimpleNamespace(
            hass=MagicMock(),
            _config_entry=SimpleNamespace(entry_id="e1"),
            _charge_rate_learner=None,
        )
        with patch(f"{_MODULE}.ir"):
            await async_track_charge_rate(
                cast(CoordinatorSharedState, coordinator),
                MagicMock(),
                LiveState(),
                cfg,
            )
        assert coordinator._battery_temperature_issue_raised is True


class TestFixFlow:
    """The repair enables the entity on submit."""

    @pytest.mark.asyncio
    async def test_flow_for_the_issue(self) -> None:
        flow = await async_create_fix_flow(
            MagicMock(), temperature_issue_id("e1"), {"entity_id": _ENTITY}
        )
        assert isinstance(flow, EnableBatteryTemperatureFlow)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("issue_id", "data"),
        [("other_issue", {"entity_id": _ENTITY}), (temperature_issue_id("e1"), None)],
    )
    async def test_unknown_issue(self, issue_id: str, data: Any) -> None:
        with pytest.raises(ValueError, match="no fix flow"):
            await async_create_fix_flow(MagicMock(), issue_id, data)

    @pytest.mark.asyncio
    async def test_submit_enables(self, registry: Any) -> None:
        flow = EnableBatteryTemperatureFlow(_ENTITY)
        flow.hass = MagicMock()
        flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})  # type: ignore[method-assign]
        result = await flow.async_step_confirm({})
        assert result == {"type": "create_entry"}
        assert registry.entities[_ENTITY].disabled_by is None

    @pytest.mark.asyncio
    async def test_form_does_not_enable(self, registry: Any) -> None:
        flow = EnableBatteryTemperatureFlow(_ENTITY)
        flow.hass = MagicMock()
        with patch(
            "custom_components.hsem.repairs.ConfirmRepairFlow.async_step_confirm",
            return_value={"type": "form"},
        ) as parent:
            assert await flow.async_step_confirm(None) == {"type": "form"}
        parent.assert_awaited_once_with(None)
        assert registry.entities[_ENTITY].disabled_by is not None


def _input(temperature: str | None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "hsem_huawei_solar_device_id_inverter_1": "inv1",
        "hsem_huawei_solar_batteries_working_mode": "select.wm",
        "hsem_huawei_solar_batteries_state_of_capacity": "sensor.soc",
        "hsem_huawei_solar_batteries_maximum_charging_power": "number.mcp",
        "hsem_huawei_solar_batteries_grid_charge_cutoff_soc": "number.gc",
        "hsem_huawei_solar_batteries_charging_cutoff_capacity": "number.cc",
        "hsem_huawei_solar_batteries_tou_charging_and_discharging_periods": "sensor.tou",
        "hsem_huawei_solar_batteries_rated_capacity": "sensor.rc",
        "hsem_huawei_solar_batteries_excess_pv_energy_use_in_tou": "select.ex",
        "hsem_huawei_solar_batteries_end_of_discharge_soc": "number.eod",
    }
    if temperature is not None:
        data["hsem_huawei_solar_batteries_temperature"] = temperature
    return data


class TestFlow:
    """The Huawei Solar step suggests and accepts a disabled entity."""

    def _hass(self, states: set[str]) -> MagicMock:
        hass = MagicMock()
        hass.states.get.side_effect = lambda eid: object() if eid in states else None
        return hass

    @pytest.mark.asyncio
    async def test_suggests_the_detected_entity(self, registry: Any) -> None:
        schema = await get_huawei_solar_step_schema(None, MagicMock())
        key = next(
            k for k in schema.schema if k == "hsem_huawei_solar_batteries_temperature"
        )
        assert key.description == {"suggested_value": _ENTITY}  # pyright: ignore[reportAttributeAccessIssue]

    @pytest.mark.asyncio
    async def test_disabled_registered_entity_is_accepted(self, registry: Any) -> None:
        all_states = set(_input(None).values())
        with patch(
            "custom_components.hsem.flows.huawei_solar.async_validate_device_ids",
            return_value={},
        ):
            errors = await validate_huawei_solar_input(
                self._hass(all_states), _input(_ENTITY)
            )
        assert errors == {}

    @pytest.mark.asyncio
    async def test_unknown_entity_is_rejected(self, registry: Any) -> None:
        all_states = set(_input(None).values())
        with patch(
            "custom_components.hsem.flows.huawei_solar.async_validate_device_ids",
            return_value={},
        ):
            errors = await validate_huawei_solar_input(
                self._hass(all_states), _input("sensor.nope")
            )
        assert errors == {"hsem_huawei_solar_batteries_temperature": "entity_not_found"}
