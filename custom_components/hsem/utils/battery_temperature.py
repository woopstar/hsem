"""Find and enable the Huawei Solar battery temperature entity (issue #1513).

Huawei Solar creates a ``BMS temperature`` sensor per battery unit, for
example ``sensor.battery_1_temperature``, but disables it by default for
LUNA2000 batteries.  A disabled entity has no state, so HSEM cannot learn
the grid charge power per temperature from it.

HSEM does not enable another integration's entity on its own: enabling it
reloads Huawei Solar and adds a register to its Modbus polling.  It finds the
entity in the entity registry, suggests it in the Huawei Solar step, and
raises a fixable repair issue while the selected one is disabled.  The repair
enables it once the user confirms (``repairs.py``).
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er, issue_registry as ir

from custom_components.hsem.const import DOMAIN

#: Platform and translation key of the BMS temperature in Huawei Solar.
HUAWEI_SOLAR_PLATFORM = "huawei_solar"
BMS_TEMPERATURE_TRANSLATION_KEY = "bms_temperature"

#: Translation key of the repair issue.
TEMPERATURE_DISABLED_ISSUE_KEY = "battery_temperature_disabled"


def temperature_issue_id(entry_id: str) -> str:
    """Return the repair-issue id for the config entry *entry_id*."""
    return f"{TEMPERATURE_DISABLED_ISSUE_KEY}_{entry_id}"


def find_bms_temperature_entity_id(hass: HomeAssistant) -> str | None:
    """Return the first Huawei Solar BMS temperature entity, enabled or not.

    Matched on the registry's platform and translation key, so a renamed
    entity id is still found.  With two battery units the lowest entity id
    (``battery_1``) wins.
    """
    registry = er.async_get(hass)
    matches = sorted(
        entry.entity_id
        for entry in registry.entities.values()
        if entry.platform == HUAWEI_SOLAR_PLATFORM
        and entry.translation_key == BMS_TEMPERATURE_TRANSLATION_KEY
    )
    return matches[0] if matches else None


def is_registered(hass: HomeAssistant, entity_id: str) -> bool:
    """Return whether *entity_id* is in the entity registry."""
    return er.async_get(hass).async_get(entity_id) is not None


def is_disabled(hass: HomeAssistant, entity_id: str | None) -> bool:
    """Return whether *entity_id* is in the registry and disabled."""
    if not entity_id:
        return False
    entry = er.async_get(hass).async_get(entity_id)
    return entry is not None and entry.disabled_by is not None


def sync_temperature_issue(
    hass: HomeAssistant, entry_id: str, entity_id: str | None, raised: bool | None
) -> bool:
    """Raise or remove the repair issue when the entity's state changes.

    Args:
        hass: The Home Assistant instance.
        entry_id: The config entry the issue belongs to.
        entity_id: The configured battery temperature entity, or ``None``.
        raised: Whether this coordinator has the issue raised.  ``None`` on
            its first cycle, when a previous coordinator may have raised it.

    Returns:
        Whether the issue is raised after the call.
    """
    disabled = is_disabled(hass, entity_id)
    if raised is not None and raised == disabled:
        return disabled
    if disabled:
        ir.async_create_issue(
            hass,
            DOMAIN,
            temperature_issue_id(entry_id),
            is_fixable=True,
            severity=ir.IssueSeverity.WARNING,
            translation_key=TEMPERATURE_DISABLED_ISSUE_KEY,
            translation_placeholders={"entity_id": str(entity_id)},
            data={"entity_id": str(entity_id)},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, temperature_issue_id(entry_id))
    return disabled


def enable_entity(hass: HomeAssistant, entity_id: str) -> bool:
    """Enable *entity_id* in the entity registry.

    Returns:
        ``True`` when it was disabled and is now enabled.
    """
    if not is_disabled(hass, entity_id):
        return False
    er.async_get(hass).async_update_entity(entity_id, disabled_by=None)
    return True
