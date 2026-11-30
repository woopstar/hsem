"""Repair issue for ML consumption without a house consumption sensor.

ML consumption trains on the house consumption energy sensor only.  The grid
import meter is not house consumption on a site with a battery or PV, so it
is no longer a fallback (issue #1497).  A config entry that has ML on and no
sensor selected plans with the rolling averages and gets a repair issue that
says so.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.hsem.const import DOMAIN
from custom_components.hsem.models.sensor_config import SensorConfig

#: Translation key of the repair issue.
ML_SENSOR_ISSUE_KEY = "ml_consumption_sensor_missing"


def ml_sensor_issue_id(entry_id: str) -> str:
    """Return the repair-issue id for the config entry *entry_id*."""
    return f"{ML_SENSOR_ISSUE_KEY}_{entry_id}"


def ml_sensor_missing(cfg: SensorConfig) -> bool:
    """Return whether ML is on without a house consumption sensor."""
    return cfg.ml_consumption_enabled and not cfg.ml_consumption_energy_entity


def sync_ml_sensor_issue(
    hass: HomeAssistant, entry_id: str, cfg: SensorConfig, raised: bool | None
) -> bool:
    """Raise or remove the repair issue when the condition changes.

    Args:
        hass: The Home Assistant instance.
        entry_id: The config entry the issue belongs to.
        cfg: The current sensor configuration.
        raised: Whether this coordinator has the issue raised.  ``None`` on
            its first cycle: an options change reloads the entry, so the
            issue of the previous coordinator may still be there.

    Returns:
        Whether the issue is raised after the call.
    """
    missing = ml_sensor_missing(cfg)
    if raised is not None and raised == missing:
        return missing
    if missing:
        ir.async_create_issue(
            hass,
            DOMAIN,
            ml_sensor_issue_id(entry_id),
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=ML_SENSOR_ISSUE_KEY,
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, ml_sensor_issue_id(entry_id))
    return missing
