"""Fix flows for HSEM's fixable repair issues.

One issue is fixable: the selected Huawei Solar battery temperature entity is
disabled (issue #1513).  Its fix enables the entity after the user confirms.
Home Assistant then reloads Huawei Solar, and the temperature has a state
from its next poll.
"""

from __future__ import annotations

from typing import override

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.components.repairs.models import RepairsFlowResult
from homeassistant.core import HomeAssistant

from custom_components.hsem.utils.battery_temperature import (
    TEMPERATURE_DISABLED_ISSUE_KEY,
    enable_entity,
)


class EnableBatteryTemperatureFlow(ConfirmRepairFlow):
    """Enable the battery temperature entity once the user confirms."""

    def __init__(self, entity_id: str) -> None:
        """Remember the entity the issue is about."""
        super().__init__()
        self._entity_id = entity_id

    @override
    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """Enable the entity on submit; show the confirmation otherwise."""
        if user_input is not None:
            enable_entity(self.hass, self._entity_id)
        return await super().async_step_confirm(user_input)


async def async_create_fix_flow(
    hass: HomeAssistant,  # noqa: ARG001 -- HA platform signature
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Return the fix flow for *issue_id*.

    Raises:
        ValueError: For an issue HSEM has no fix flow for.
    """
    entity_id = (data or {}).get("entity_id")
    if issue_id.startswith(TEMPERATURE_DISABLED_ISSUE_KEY) and isinstance(
        entity_id, str
    ):
        return EnableBatteryTemperatureFlow(entity_id)
    raise ValueError(f"HSEM has no fix flow for repair issue {issue_id}")
