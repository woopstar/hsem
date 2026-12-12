"""Fix flows for HSEM's fixable repair issues.

One issue is fixable: input entities HSEM reads are disabled in the entity
registry (issue #1513).  Its fix enables them after the user confirms.  Home
Assistant then reloads the integrations they belong to, and the entities have
a state from their next update.
"""

from __future__ import annotations

from typing import override

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.components.repairs.models import RepairsFlowResult
from homeassistant.core import HomeAssistant

from custom_components.hsem.utils.disabled_entities import (
    DISABLED_ENTITIES_ISSUE_KEY,
    enable_entities,
    issue_entity_ids,
)


class EnableEntitiesFlow(ConfirmRepairFlow):
    """Enable the disabled input entities once the user confirms."""

    def __init__(self, entity_ids: list[str]) -> None:
        """Remember the entities the issue is about."""
        super().__init__()
        self._entity_ids = entity_ids

    @override
    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """Enable the entities on submit; show the confirmation otherwise."""
        if user_input is not None:
            enable_entities(self.hass, self._entity_ids)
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
    entity_ids = issue_entity_ids(data)
    if issue_id.startswith(DISABLED_ENTITIES_ISSUE_KEY) and entity_ids:
        return EnableEntitiesFlow(entity_ids)
    raise ValueError(f"HSEM has no fix flow for repair issue {issue_id}")
