"""Find the Huawei Solar battery temperature entity (issue #1513).

Huawei Solar creates a ``BMS temperature`` sensor per battery unit, for
example ``sensor.battery_1_temperature``, but disables it by default for
LUNA2000 batteries.  HSEM finds it in the entity registry so the Huawei Solar
step can suggest it even while it is disabled.  The repair issue of
:mod:`~custom_components.hsem.utils.disabled_entities` then enables it.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

#: Platform and translation key of the BMS temperature in Huawei Solar.
HUAWEI_SOLAR_PLATFORM = "huawei_solar"
BMS_TEMPERATURE_TRANSLATION_KEY = "bms_temperature"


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
