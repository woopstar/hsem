"""ML consumption needs a house consumption sensor (issue #1497).

Grid import is not house consumption on a site with a battery or PV, so it
is no longer the fallback source.  Without the sensor HSEM plans with the
rolling averages, the options flow refuses the combination, and a repair
issue tells an existing install why ML is not in use.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import cast
from unittest.mock import MagicMock, patch

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.hsem.const import DOMAIN
from custom_components.hsem.flows.energy_and_ml import validate_energy_and_ml_input
from custom_components.hsem.ml import consumption_sensor_issue
from custom_components.hsem.ml.consumption_sensor_issue import (
    ML_SENSOR_ISSUE_KEY,
    ml_sensor_issue_id,
    ml_sensor_missing,
    sync_ml_sensor_issue,
)
from custom_components.hsem.models.sensor_config import SensorConfig
from custom_components.hsem.utils.schema import vol
from tests.ml.test_populator_time_alignment import (
    NOW,
    _FakeHass,
    _FakeReader,
    _ha_local_timezone,  # noqa: F401 -- autouse fixture, activated by import
    _history,
    _populate,
    _recommendation,
    _reset_ml_caches,
)

__all__ = ["_ha_local_timezone"]

HASS = cast(HomeAssistant, object())
ENTRY_ID = "entry-1"


@pytest.fixture(autouse=True)
def _clear_ml_caches() -> Iterator[None]:
    _reset_ml_caches()
    yield
    _reset_ml_caches()


def _cfg(*, enabled: bool, sensor: str | None) -> SensorConfig:
    cfg = SensorConfig()
    cfg.recommendation_interval_minutes = 15
    cfg.ml_consumption_enabled = enabled
    cfg.ml_consumption_energy_entity = sensor
    cfg.grid_import_energy_entity = "sensor.grid_import"
    return cfg


@pytest.fixture
def registry() -> Iterator[MagicMock]:
    with patch.object(consumption_sensor_issue, "ir") as mock:
        mock.IssueSeverity = ir.IssueSeverity
        yield mock


class TestPopulator:
    """The populator reads the house consumption sensor or nothing."""

    @pytest.mark.asyncio
    async def test_grid_import_history_is_not_read_for_ml(self) -> None:
        cfg = _cfg(enabled=True, sensor=None)
        reader = _FakeReader({"sensor.grid_import": _history(NOW)})
        recs = [_recommendation(NOW, 0.4)]

        success, predictor = await _populate(_FakeHass(), reader, cfg, recs)

        assert success is False
        assert predictor is None
        assert reader.energy_calls == []
        assert reader.actual_calls == []
        # The rolling average written before ML ran is untouched.
        assert recs[0].avg_house_consumption_kwh == pytest.approx(0.4)


class TestFlowValidation:
    """The Energy & ML step refuses ML without the sensor."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("sensor", [None, "", vol.UNDEFINED])
    async def test_ml_without_the_sensor_is_rejected(self, sensor: object) -> None:
        user_input = {
            "hsem_ml_consumption_enabled": True,
            "hsem_grid_import_energy_entity": "sensor.grid_import",
            "hsem_ml_consumption_energy_entity": sensor,
        }
        errors = await validate_energy_and_ml_input(HASS, user_input)
        assert errors == {
            "hsem_ml_consumption_energy_entity": "ml_consumption_sensor_required"
        }

    @pytest.mark.asyncio
    async def test_a_cleared_field_is_rejected(self) -> None:
        """Home Assistant leaves a cleared optional field out of the form data."""
        errors = await validate_energy_and_ml_input(
            HASS, {"hsem_ml_consumption_enabled": True}
        )
        assert "hsem_ml_consumption_energy_entity" in errors

    @pytest.mark.asyncio
    async def test_ml_with_the_sensor_is_accepted(self) -> None:
        user_input = {
            "hsem_ml_consumption_enabled": True,
            "hsem_ml_consumption_energy_entity": "sensor.house_energy",
        }
        assert await validate_energy_and_ml_input(HASS, user_input) == {}

    @pytest.mark.asyncio
    async def test_ml_off_needs_no_sensor(self) -> None:
        assert (
            await validate_energy_and_ml_input(
                HASS, {"hsem_ml_consumption_enabled": False}
            )
            == {}
        )


class TestRepairIssue:
    """An existing install with ML on and no sensor is told why ML is paused."""

    def test_missing_only_when_ml_is_on_without_the_sensor(self) -> None:
        assert ml_sensor_missing(_cfg(enabled=True, sensor=None)) is True
        assert ml_sensor_missing(_cfg(enabled=True, sensor="sensor.house")) is False
        assert ml_sensor_missing(_cfg(enabled=False, sensor=None)) is False

    def test_the_issue_is_raised_once(self, registry: MagicMock) -> None:
        cfg = _cfg(enabled=True, sensor=None)

        raised = sync_ml_sensor_issue(HASS, ENTRY_ID, cfg, None)
        assert raised is True
        registry.async_create_issue.assert_called_once_with(
            HASS,
            DOMAIN,
            ml_sensor_issue_id(ENTRY_ID),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ML_SENSOR_ISSUE_KEY,
        )

        assert sync_ml_sensor_issue(HASS, ENTRY_ID, cfg, raised) is True
        registry.async_create_issue.assert_called_once()
        registry.async_delete_issue.assert_not_called()

    def test_a_selected_sensor_removes_the_issue(self, registry: MagicMock) -> None:
        cfg = _cfg(enabled=True, sensor="sensor.house_energy")

        assert sync_ml_sensor_issue(HASS, ENTRY_ID, cfg, True) is False
        registry.async_delete_issue.assert_called_once_with(
            HASS, DOMAIN, ml_sensor_issue_id(ENTRY_ID)
        )

    def test_the_first_cycle_after_a_reload_clears_a_stale_issue(
        self, registry: MagicMock
    ) -> None:
        """An options change reloads the entry; the old coordinator's issue stays."""
        cfg = _cfg(enabled=False, sensor=None)

        assert sync_ml_sensor_issue(HASS, ENTRY_ID, cfg, None) is False
        registry.async_delete_issue.assert_called_once()

        assert sync_ml_sensor_issue(HASS, ENTRY_ID, cfg, False) is False
        registry.async_delete_issue.assert_called_once()
        registry.async_create_issue.assert_not_called()
