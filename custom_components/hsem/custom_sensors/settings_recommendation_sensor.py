"""Diagnostic sensor: which planner settings the home's own days recommend.

``sensor.hsem_settings_recommendation`` publishes the result of the nightly
settings replay (issue #1530, ``coordinator_settings_replay.py``).  Its state
is one of:

``disabled``
    The replay is switched off (``hsem_settings_replay_enabled``).
``collecting``
    No setting has enough compared days yet.
``no_change``
    Every setting with enough days is cheapest at its current value, or the
    other value's gain is within the noise.
``change_recommended``
    At least one setting would have been cheaper at another value.

The ``settings`` attribute carries, per setting, the current and the
recommended value, the estimated gain per day and the number of days behind
it.  The sensor only reports: HSEM never changes a setting from it.
"""

from __future__ import annotations

from typing import Any, override

from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory

from custom_components.hsem.coordinator import HSEMDataUpdateCoordinator
from custom_components.hsem.coordinator_settings_replay import current_settings
from custom_components.hsem.entity import HSEMCoordinatorEntity, HSEMEntity
from custom_components.hsem.models.settings_replay_history import (
    STATE_CHANGE_RECOMMENDED,
    STATE_COLLECTING,
    STATE_DISABLED,
    STATE_NO_CHANGE,
    SettingsReplayHistory,
    sensor_state,
)
from custom_components.hsem.utils.datetime_utils import now as hsem_now
from custom_components.hsem.utils.sensornames.diagnostics import (
    get_settings_recommendation_sensor_entity_id,
    get_settings_recommendation_sensor_unique_id,
)

#: What every state of the sensor says about its own figures.
NOTE = (
    "Each completed day is replayed through the planner once per value of a "
    "setting, from the planner inputs recorded once an hour, and executed "
    "against the measured load. regret_per_day is the replay's cost above "
    "perfect hindsight, so only the difference between two values means "
    "something. The replay plans once an hour, leaves out the solar forecast "
    "correction, takes EV charging as it happened and runs under the solver "
    "time limit, so small differences are noise. HSEM never changes a setting "
    "from this sensor."
)

#: The sensor's states, in the order shown to the user.
SETTINGS_RECOMMENDATION_STATES: tuple[str, ...] = (
    STATE_DISABLED,
    STATE_COLLECTING,
    STATE_NO_CHANGE,
    STATE_CHANGE_RECOMMENDED,
)


class HSEMSettingsRecommendationSensor(HSEMCoordinatorEntity, SensorEntity, HSEMEntity):
    """Diagnostic sensor with the settings the nightly replay recommends."""

    _attr_icon = "mdi:tune-variant"
    _attr_has_entity_name = True
    _attr_translation_key = "settings_recommendation"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(SETTINGS_RECOMMENDATION_STATES)
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # The per-setting figures are kept in the replay's own history file and
    # the note never changes; only the state and the scalar attributes belong
    # in the recorder (issue #1099).
    _unrecorded_attributes = frozenset({"settings", "note"})

    def __init__(
        self,
        config_entry: ConfigEntry,
        coordinator: HSEMDataUpdateCoordinator,
    ) -> None:
        """Initialise the sensor.

        Args:
            config_entry: The HSEM config entry.
            coordinator: The shared HSEM coordinator.
        """
        HSEMCoordinatorEntity.__init__(self, coordinator)
        HSEMEntity.__init__(self, config_entry)
        self._attr_unique_id = get_settings_recommendation_sensor_unique_id(
            config_entry.entry_id
        )
        self.entity_id = get_settings_recommendation_sensor_entity_id()

    @property
    @override
    def native_value(self) -> str:
        """Return whether a change of a setting is recommended."""
        history = self._history()
        cfg = self.coordinator._cfg
        if history is None or not cfg.settings_replay_enabled:
            return STATE_DISABLED
        return sensor_state(
            True, history.recommendations(hsem_now().date(), current_settings(cfg))
        )

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the recommendation per setting and the latest replay."""
        history = self._history()
        if history is None:
            return None
        return {
            **history.as_sensor_attributes(
                hsem_now().date(), current_settings(self.coordinator._cfg)
            ),
            "currency": str(self.coordinator.hass.config.currency),
            "note": NOTE,
        }

    @property
    @override
    def should_poll(self) -> bool:
        """No polling — driven by the coordinator."""
        return False

    def _history(self) -> SettingsReplayHistory | None:
        """Return the settings replay history from the coordinator."""
        return getattr(self.coordinator, "_settings_replay_history", None)
