"""Repair issue for disabled input entities (issue #1513).

Huawei Solar creates several entities HSEM reads disabled, for example
``sensor.battery_1_temperature``.  HSEM finds the battery temperature in the
entity registry, suggests it in the Huawei Solar step, accepts any disabled
entity in the config flow, and raises one fixable repair issue listing every
disabled input entity.  The repair enables them.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from homeassistant.helpers import entity_registry as er

from custom_components.hsem.const import DOMAIN
from custom_components.hsem.entity_availability import (
    EntityAvailabilityTracker,
    read_entity_ids,
)
from custom_components.hsem.flows.huawei_solar import (
    get_huawei_solar_step_schema,
    validate_huawei_solar_input,
)
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.repairs import EnableEntitiesFlow, async_create_fix_flow
from custom_components.hsem.utils.battery_temperature import (
    find_bms_temperature_entity_id,
)
from custom_components.hsem.utils.disabled_entities import (
    DISABLED_ENTITIES_ISSUE_KEY,
    disabled_entities_issue_id,
    disabled_entity_ids,
    enable_entities,
    is_disabled,
    issue_entity_ids,
    sync_disabled_entities_issue,
)

_MODULE = "custom_components.hsem.utils.disabled_entities"
_TEMP = "sensor.battery_1_temperature"
_APC = "sensor.inverter_active_power_control"


class _Registry:
    """Minimal entity registry: ``entities``, ``async_get``, ``async_update_entity``."""

    def __init__(self, *entries: SimpleNamespace) -> None:
        self.entities = {e.entity_id: e for e in entries}

    def async_get(self, entity_id: str) -> SimpleNamespace | None:
        return self.entities.get(entity_id)

    def async_update_entity(self, entity_id: str, *, disabled_by: object) -> None:
        self.entities[entity_id].disabled_by = disabled_by


def _entry(
    entity_id: str,
    *,
    platform: str = "huawei_solar",
    translation_key: str | None = None,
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
        _entry("sensor.battery_2_temperature", translation_key="bms_temperature"),
        _entry(_TEMP, translation_key="bms_temperature"),
        _entry(_APC, translation_key="active_power_control_mode"),
        _entry("sensor.battery_1_pack_1_max_temperature", translation_key="x"),
        _entry("sensor.other_temperature", platform="template"),
        _entry("sensor.house_power", disabled=False),
    )
    with patch(f"{_MODULE}.er.async_get", return_value=reg):
        yield reg


class TestBatteryTemperature:
    """The BMS temperature is found by platform and translation key."""

    def test_battery_1_first(self, registry: Any) -> None:
        assert find_bms_temperature_entity_id(MagicMock()) == _TEMP

    def test_none(self) -> None:
        with patch(f"{_MODULE}.er.async_get", return_value=_Registry()):
            assert find_bms_temperature_entity_id(MagicMock()) is None


class TestDisabled:
    """Which entities are disabled, and enabling them."""

    def test_is_disabled(self, registry: Any) -> None:
        assert is_disabled(MagicMock(), _TEMP)
        assert not is_disabled(MagicMock(), "sensor.house_power")
        assert not is_disabled(MagicMock(), None)
        assert not is_disabled(MagicMock(), "sensor.unknown")

    def test_a_mock_registry_entry_is_not_disabled(self) -> None:
        """Only a real disabler counts, never an arbitrary truthy value."""
        reg = MagicMock()
        with patch(f"{_MODULE}.er.async_get", return_value=reg):
            assert not is_disabled(MagicMock(), _TEMP)

    def test_disabled_ids_are_sorted_and_unique(self, registry: Any) -> None:
        ids = [_TEMP, None, "sensor.house_power", _APC, _TEMP]
        assert disabled_entity_ids(MagicMock(), ids) == (_TEMP, _APC)

    def test_enable(self, registry: Any) -> None:
        assert enable_entities(MagicMock(), [_TEMP, "sensor.house_power"]) == [_TEMP]
        assert registry.entities[_TEMP].disabled_by is None


class TestIssue:
    """One issue lists every disabled input entity."""

    def test_raised_with_every_disabled_entity(self, registry: Any) -> None:
        with patch(f"{_MODULE}.ir") as ir:
            raised = sync_disabled_entities_issue(
                MagicMock(), "e1", [_TEMP, _APC, "sensor.house_power"], None
            )
        assert raised == (_TEMP, _APC)
        args = ir.async_create_issue.call_args
        assert args.args[1:] == (DOMAIN, disabled_entities_issue_id("e1"))
        assert args.kwargs["is_fixable"] is True
        assert args.kwargs["translation_key"] == DISABLED_ENTITIES_ISSUE_KEY
        assert args.kwargs["translation_placeholders"] == {
            "entities": f"- `{_TEMP}`\n- `{_APC}`",
            "count": "2",
        }
        assert issue_entity_ids(args.kwargs["data"]) == [_TEMP, _APC]

    def test_updated_when_the_set_changes(self, registry: Any) -> None:
        registry.entities[_APC].disabled_by = None
        with patch(f"{_MODULE}.ir") as ir:
            raised = sync_disabled_entities_issue(
                MagicMock(), "e1", [_TEMP, _APC], (_TEMP, _APC)
            )
        assert raised == (_TEMP,)
        ir.async_create_issue.assert_called_once()

    def test_removed_once_all_are_enabled(self, registry: Any) -> None:
        with patch(f"{_MODULE}.ir") as ir:
            raised = sync_disabled_entities_issue(
                MagicMock(), "e1", ["sensor.house_power"], (_TEMP,)
            )
        assert raised == ()
        ir.async_delete_issue.assert_called_once()

    def test_unchanged_does_nothing(self, registry: Any) -> None:
        with patch(f"{_MODULE}.ir") as ir:
            sync_disabled_entities_issue(MagicMock(), "e1", [_TEMP], (_TEMP,))
        ir.async_create_issue.assert_not_called()
        ir.async_delete_issue.assert_not_called()

    @pytest.mark.parametrize("data", [None, {}, {"entity_ids": 3}])
    def test_no_ids_in_bad_data(self, data: Any) -> None:
        assert issue_entity_ids(data) == []

    def test_the_tracker_keeps_the_issue_in_step(self, registry: Any) -> None:
        cfg = SensorConfig(huawei_solar_batteries_temperature=_TEMP)
        hass = MagicMock()
        tracker = EntityAvailabilityTracker("e1")
        with patch(f"{_MODULE}.ir") as ir:
            tracker.track(hass, cfg)
            tracker.track(hass, cfg)
        ir.async_create_issue.assert_called_once()

    def test_a_tracker_without_entry_raises_nothing(self, registry: Any) -> None:
        cfg = SensorConfig(huawei_solar_batteries_temperature=_TEMP)
        with patch(f"{_MODULE}.ir") as ir:
            EntityAvailabilityTracker().track(MagicMock(), cfg)
        ir.async_create_issue.assert_not_called()

    def test_read_entities_include_the_optional_ones(self) -> None:
        cfg = SensorConfig(
            house_consumption_power="sensor.house_power",
            huawei_solar_batteries_temperature=_TEMP,
            huawei_solar_batteries_charge_discharge_power="sensor.bp",
        )
        cfg.phase_aware_charging_enabled = False
        ids = read_entity_ids(cfg)
        assert {"sensor.house_power", _TEMP, "sensor.bp"} <= set(ids)


class TestFixFlow:
    """The repair enables the entities on submit."""

    @pytest.mark.asyncio
    async def test_flow_for_the_issue(self) -> None:
        flow = await async_create_fix_flow(
            MagicMock(), disabled_entities_issue_id("e1"), {"entity_ids": _TEMP}
        )
        assert isinstance(flow, EnableEntitiesFlow)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("issue_id", "data"),
        [
            ("other_issue", {"entity_ids": _TEMP}),
            (disabled_entities_issue_id("e1"), None),
        ],
    )
    async def test_unknown_issue(self, issue_id: str, data: Any) -> None:
        with pytest.raises(ValueError, match="no fix flow"):
            await async_create_fix_flow(MagicMock(), issue_id, data)

    @pytest.mark.asyncio
    async def test_submit_enables(self, registry: Any) -> None:
        flow = EnableEntitiesFlow([_TEMP, _APC])
        flow.hass = MagicMock()
        flow.async_create_entry = MagicMock(return_value={"type": "create_entry"})  # type: ignore[method-assign]
        assert await flow.async_step_confirm({}) == {"type": "create_entry"}
        assert registry.entities[_TEMP].disabled_by is None
        assert registry.entities[_APC].disabled_by is None

    @pytest.mark.asyncio
    async def test_form_does_not_enable(self, registry: Any) -> None:
        flow = EnableEntitiesFlow([_TEMP])
        flow.hass = MagicMock()
        with patch(
            "custom_components.hsem.repairs.ConfirmRepairFlow.async_step_confirm",
            return_value={"type": "form"},
        ) as parent:
            assert await flow.async_step_confirm(None) == {"type": "form"}
        parent.assert_awaited_once_with(None)
        assert registry.entities[_TEMP].disabled_by is not None


def _input(**extra: str) -> dict[str, Any]:
    return {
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
        **extra,
    }


class TestFlow:
    """The config flow suggests the temperature and accepts disabled entities."""

    def _hass(self) -> MagicMock:
        states = set(_input().values())
        hass = MagicMock()
        hass.states.get.side_effect = lambda eid: object() if eid in states else None
        return hass

    @pytest.mark.asyncio
    async def test_suggests_the_detected_temperature(self, registry: Any) -> None:
        schema = await get_huawei_solar_step_schema(None, MagicMock())
        key = next(
            k for k in schema.schema if k == "hsem_huawei_solar_batteries_temperature"
        )
        assert key.description == {"suggested_value": _TEMP}  # pyright: ignore[reportAttributeAccessIssue]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "field",
        [
            "hsem_huawei_solar_batteries_temperature",
            "hsem_huawei_solar_inverter_active_power_control",
        ],
    )
    async def test_disabled_entity_is_accepted(self, registry: Any, field: str) -> None:
        value = _TEMP if "temperature" in field else _APC
        with patch(
            "custom_components.hsem.flows.huawei_solar.async_validate_device_ids",
            return_value={},
        ):
            errors = await validate_huawei_solar_input(
                self._hass(), _input(**{field: value})
            )
        assert errors == {}

    @pytest.mark.asyncio
    async def test_unknown_entity_is_rejected(self, registry: Any) -> None:
        with patch(
            "custom_components.hsem.flows.huawei_solar.async_validate_device_ids",
            return_value={},
        ):
            errors = await validate_huawei_solar_input(
                self._hass(),
                _input(hsem_huawei_solar_batteries_temperature="sensor.nope"),
            )
        assert errors == {"hsem_huawei_solar_batteries_temperature": "entity_not_found"}
