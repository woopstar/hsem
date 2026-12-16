"""Repair issue for disabled input entities (issue #1513).

Huawei Solar creates several entities HSEM can use disabled, for example the
battery temperature, the inverter's active power control, the rated capacity
and the power meter's phase voltages.  A disabled entity has no state, so
HSEM treats it as missing.

HSEM does not enable another integration's entity on its own: enabling it
reloads that integration and, for Huawei Solar, adds registers to its Modbus
polling.  While any configured input entity is disabled in the entity
registry, HSEM raises one fixable repair issue that lists them.  Submitting
the repair enables them (``repairs.py``).
"""

from __future__ import annotations

from collections.abc import Iterable

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from custom_components.hsem.const import DOMAIN

#: Translation key of the repair issue.
DISABLED_ENTITIES_ISSUE_KEY = "input_entities_disabled"

#: Separator of the entity ids in the issue's data.
_SEPARATOR = ","


def disabled_entities_issue_id(entry_id: str) -> str:
    """Return the repair-issue id for the config entry *entry_id*."""
    return f"{DISABLED_ENTITIES_ISSUE_KEY}_{entry_id}"


def is_disabled(hass: HomeAssistant, entity_id: str | None) -> bool:
    """Return whether *entity_id* is in the entity registry and disabled."""
    if not entity_id:
        return False
    entry = er.async_get(hass).async_get(entity_id)
    return entry is not None and isinstance(entry.disabled_by, er.RegistryEntryDisabler)


def disabled_entity_ids(
    hass: HomeAssistant, entity_ids: Iterable[str | None]
) -> tuple[str, ...]:
    """Return the disabled ones of *entity_ids*, sorted and unique."""
    return tuple(sorted({e for e in entity_ids if e and is_disabled(hass, e)}))


def sync_disabled_entities_issue(
    hass: HomeAssistant,
    entry_id: str,
    entity_ids: Iterable[str | None],
    raised: tuple[str, ...] | None,
) -> tuple[str, ...]:
    """Raise, update or remove the repair issue when the disabled set changes.

    Args:
        hass: The Home Assistant instance.
        entry_id: The config entry the issue belongs to.
        entity_ids: Every input entity HSEM is configured to read.
        raised: The disabled entities of the issue this tracker raised last.
            ``None`` on its first cycle, when a previous coordinator may have
            raised one.

    Returns:
        The disabled entities, empty when no issue is raised.
    """
    disabled = disabled_entity_ids(hass, entity_ids)
    if raised is not None and raised == disabled:
        return disabled
    issue_id = disabled_entities_issue_id(entry_id)
    if disabled:
        ir.async_create_issue(
            hass,
            DOMAIN,
            issue_id,
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=DISABLED_ENTITIES_ISSUE_KEY,
            translation_placeholders={
                "entities": "\n".join(f"- `{e}`" for e in disabled),
                "count": str(len(disabled)),
            },
            data={"entity_ids": _SEPARATOR.join(disabled)},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, issue_id)
    return disabled


def issue_entity_ids(data: dict[str, str | int | float | None] | None) -> list[str]:
    """Return the entity ids stored in a repair issue's *data*."""
    raw = (data or {}).get("entity_ids")
    if not isinstance(raw, str):
        return []
    return [e for e in raw.split(_SEPARATOR) if e]


def enable_entities(hass: HomeAssistant, entity_ids: Iterable[str]) -> list[str]:
    """Enable each of *entity_ids* that is still disabled.

    Returns:
        The entities that were enabled.
    """
    registry = er.async_get(hass)
    enabled: list[str] = []
    for entity_id in entity_ids:
        if is_disabled(hass, entity_id):
            registry.async_update_entity(entity_id, disabled_by=None)
            enabled.append(entity_id)
    return enabled
