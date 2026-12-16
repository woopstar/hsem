"""Centralized config validation utilities for the HSEM integration.

All pure (non-HA) validation logic lives here so that flow validators,
coordinator setup, and tests share a single source of truth.

Design principles
-----------------
- Every public function returns a ``dict[str, str]`` of ``{field: error_key}``,
  following the Home Assistant config-flow convention.  An empty dict means
  the input is valid.
- Functions that also need HA state (e.g. checking whether an entity exists)
  are async and accept a ``hass`` parameter — they are clearly named
  ``async_validate_*``.
- Pure sync functions (format / range checks) are plain ``def``.
- No function duplicates logic already in ``utils/misc.py``.  Entity
  existence checks reuse ``async_entity_exists`` / ``async_device_exists``
  from there.
"""

import re
from datetime import time
from typing import Any

from custom_components.hsem.utils.conversion import convert_months_to_int
from custom_components.hsem.utils.datetime_utils import parse_time_of_day
from custom_components.hsem.utils.disabled_entities import is_disabled
from custom_components.hsem.utils.ev_economics_deadlines import (
    MAX_ECONOMICS_DEADLINES,
    economics_deadline_entries,
)
from custom_components.hsem.utils.ha_helpers import (
    async_device_exists,
    async_entity_exists,
)
from custom_components.hsem.utils.phase_power import (
    EV_MIN_START_CURRENT_A,
    charger_min_power_to_current_a,
    normalize_ev_phase_topology,
)

# ---------------------------------------------------------------------------
# Compiled patterns
# ---------------------------------------------------------------------------

# Home Assistant entity IDs must match <domain>.<object_id> where both parts
# contain only lowercase letters, digits, and underscores.
_ENTITY_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


# ---------------------------------------------------------------------------
# Entity ID validation (format only — no HA lookup)
# ---------------------------------------------------------------------------


def validate_entity_id_format(entity_id: str) -> bool:
    """Return True when *entity_id* looks like a valid HA entity ID.

    Checks the ``<domain>.<object_id>`` pattern with lowercase alphanumerics
    and underscores only.  Does **not** verify that the entity actually exists
    in HA — use :func:`async_validate_entity_ids` for that.

    Args:
        entity_id: The entity ID string to validate.

    Returns:
        ``True`` when the format is valid, ``False`` otherwise.
    """
    if not isinstance(entity_id, str) or not entity_id.strip():
        return False
    return bool(_ENTITY_ID_RE.match(entity_id.strip()))


def validate_entity_id_fields(
    user_input: dict,
    required_fields: list[str],
    optional_fields: list[str] | None = None,
) -> dict[str, str]:
    """Validate entity ID format for required and optional config fields.

    Returns a ``{field: error_key}`` dict.  The possible error keys are:

    * ``"required"`` — the required field is absent or empty.
    * ``"invalid_entity_id"`` — the value is present but malformed.

    Args:
        user_input: Dict of field name → value from the config/options form.
        required_fields: Fields that must be present and have a valid format.
        optional_fields: Fields that are checked only when present.

    Returns:
        Dict mapping field names to translation error keys.
    """
    errors: dict[str, str] = {}
    optional = optional_fields or []

    for field in required_fields:
        value = user_input.get(field)
        if not value:
            errors[field] = "required"
        elif not validate_entity_id_format(str(value)):
            errors[field] = "invalid_entity_id"

    for field in optional:
        value = user_input.get(field)
        if value and not validate_entity_id_format(str(value)):
            errors[field] = "invalid_entity_id"

    return errors


# ---------------------------------------------------------------------------
# Entity / device existence checks (requires HA)
# ---------------------------------------------------------------------------


async def async_validate_entity_ids(
    hass: Any,
    user_input: dict,
    required_fields: list[str],
    optional_fields: list[str] | None = None,
) -> dict[str, str]:
    """Check that entity IDs in *user_input* exist in Home Assistant.

    An entity exists when it has a state, or when it is disabled in the
    entity registry (issue #1513).

    Runs format validation first; only entities with valid format are looked
    up in HA.  This avoids unnecessary registry queries for obviously bad
    values.

    Args:
        hass: Home Assistant instance.
        user_input: Dict of field name → value from the config/options form.
        required_fields: Fields that must exist and resolve in HA.
        optional_fields: Fields checked only when they contain a value.

    Returns:
        Dict mapping field names to translation error keys.
    """
    # Format check first (fast, synchronous)
    errors = validate_entity_id_fields(user_input, required_fields, optional_fields)

    optional = optional_fields or []
    all_lookup_fields = [*required_fields, *optional]

    for field in all_lookup_fields:
        if field in errors:
            # Already flagged by format check — skip HA lookup
            continue
        value = user_input.get(field)
        if not value:
            continue
        # A disabled entity has no state but exists: HSEM's repair issue
        # offers to enable it (issue #1513).
        if not await async_entity_exists(hass, str(value)) and not is_disabled(
            hass, str(value)
        ):
            errors[field] = "entity_not_found"

    return errors


async def async_validate_device_ids(
    hass: Any,
    user_input: dict,
    required_fields: list[str],
    optional_fields: list[str] | None = None,
) -> dict[str, str]:
    """Check that device IDs in *user_input* exist in the HA device registry.

    Args:
        hass: Home Assistant instance.
        user_input: Dict of field name → value from the config/options form.
        required_fields: Fields that must resolve to a known HA device.
        optional_fields: Fields checked only when they contain a value.

    Returns:
        Dict mapping field names to translation error keys.
    """
    errors: dict[str, str] = {}
    optional = optional_fields or []

    for field in required_fields:
        value = user_input.get(field)
        if not value:
            errors[field] = "required"
        elif not await async_device_exists(hass, str(value)):
            errors[field] = "device_not_found"

    for field in optional:
        value = user_input.get(field)
        if value and not await async_device_exists(hass, str(value)):
            errors[field] = "device_not_found"

    return errors


# ---------------------------------------------------------------------------
# Month validation
# ---------------------------------------------------------------------------


def validate_months(
    user_input: dict,
    winter_field: str = "hsem_months_winter",
) -> dict[str, str]:
    """Validate month configuration.

    Ensures:

    * The winter field is present.
    * All supplied month values are valid integers in [1, 12].
    * At least one month is assigned to winter.

    An empty summer set (all 12 months classified as winter) is explicitly
    allowed — TOU year-round installs (issue #725) run Winter/Spring mode in
    every month so an external automation layer keeps predictable working-mode
    control.

    Args:
        user_input: Dict containing the month config fields.
        winter_field: Key for the winter-months list in *user_input*.

    Returns:
        Dict mapping field names to translation error keys.
    """
    errors: dict[str, str] = {}

    winter_raw = user_input.get(winter_field)
    if not winter_raw:
        errors[winter_field] = "required"
        return errors

    try:
        winter_months = convert_months_to_int(winter_raw)
    except ValueError:
        errors[winter_field] = "invalid_month_value"
        return errors

    if not winter_months:
        errors[winter_field] = "months_winter_empty"
        return errors

    # Note: an empty summer set (all months winter) is valid — see docstring.
    return errors


# ---------------------------------------------------------------------------
# Power and energy limit validation
# ---------------------------------------------------------------------------


def validate_power_limits(
    user_input: dict,
    field: str,
    min_watts: float = 0.0,
    max_watts: float = 100_000.0,
) -> dict[str, str]:
    """Validate that a power value (in watts) falls within acceptable bounds.

    Args:
        user_input: Dict from the config/options form.
        field: The field name whose value is being validated.
        min_watts: Inclusive lower bound (default 0 W).
        max_watts: Inclusive upper bound (default 100 kW).

    Returns:
        Dict mapping field names to translation error keys.
    """
    errors: dict[str, str] = {}
    value = user_input.get(field)
    if value is None:
        return errors  # Optional field — absence is not an error here

    try:
        w = float(value)
    except ValueError, TypeError:
        errors[field] = "invalid_power_value"
        return errors

    if w < min_watts or w > max_watts:
        errors[field] = "power_out_of_range"

    return errors


def validate_energy_limits(
    user_input: dict,
    field: str,
    min_kwh: float = 0.0,
    max_kwh: float = 1_000.0,
) -> dict[str, str]:
    """Validate that an energy value (in kWh) falls within acceptable bounds.

    Args:
        user_input: Dict from the config/options form.
        field: The field name whose value is being validated.
        min_kwh: Inclusive lower bound (default 0 kWh).
        max_kwh: Inclusive upper bound (default 1 000 kWh).

    Returns:
        Dict mapping field names to translation error keys.
    """
    errors: dict[str, str] = {}
    value = user_input.get(field)
    if value is None:
        return errors

    try:
        kwh = float(value)
    except ValueError, TypeError:
        errors[field] = "invalid_energy_value"
        return errors

    if kwh < min_kwh or kwh > max_kwh:
        errors[field] = "energy_out_of_range"

    return errors


# ---------------------------------------------------------------------------
# EV charger minimum-power / phase-topology cross-field validation
# ---------------------------------------------------------------------------


def validate_ev_min_power_topology(
    user_input: dict,
    min_power_field: str,
    topology_field: str,
) -> dict[str, str]:
    """Validate that a charger's minimum power clears the real EVSE floor.

    ``charger_min_power_w`` is documented and defaulted as a single-phase
    watt figure, but the conversion to an executable current is
    phase-topology-aware: the same watt value spread across a
    ``three_phase_balanced`` charger's phases can compute a current below
    any real EVSE's minimum start current (6 A per IEC 61851). Saving such a
    value lets the planner command an unusable sub-6A charge that the
    charger will refuse (issue #968), so this is rejected at the config
    flow rather than left to fail at runtime.  A ``three_phase_switchable``
    charger (issue #1001) starts on one phase, so its minimum converts on
    the single-phase basis and 1380 W (230 V × 6 A) is valid.

    Args:
        user_input: Dict from the config/options form.
        min_power_field: Field name of the minimum-power (W) value, e.g.
            ``"hsem_ev_planned_load_charger_min_power_w"``.
        topology_field: Field name of the phase-topology selector, e.g.
            ``"hsem_ev_planned_load_charger_phase_topology"``.

    Returns:
        Dict mapping ``min_power_field`` to ``"ev_min_power_below_start_current"``
        when the configured value computes below the real-world EVSE
        minimum for the selected topology, otherwise empty.
    """
    errors: dict[str, str] = {}
    value = user_input.get(min_power_field)
    if value is None:
        return errors

    try:
        power_w = float(value)
    except ValueError, TypeError:
        return errors  # invalid_power_value is reported by validate_power_limits

    topology = normalize_ev_phase_topology(user_input.get(topology_field))
    if charger_min_power_to_current_a(power_w, topology) < EV_MIN_START_CURRENT_A:
        errors[min_power_field] = "ev_min_power_below_start_current"

    return errors


# ---------------------------------------------------------------------------
# Price / cost validation
# ---------------------------------------------------------------------------


def validate_price(
    user_input: dict,
    field: str,
    min_price: float = -100.0,
    max_price: float = 100.0,
    allow_negative: bool = True,
) -> dict[str, str]:
    """Validate a price or cost value.

    Args:
        user_input: Dict from the config/options form.
        field: The field name whose value is being validated.
        min_price: Inclusive lower bound.
        max_price: Inclusive upper bound.
        allow_negative: When ``False`` the value must be ≥ 0.

    Returns:
        Dict mapping field names to translation error keys.
    """
    errors: dict[str, str] = {}
    value = user_input.get(field)
    if value is None:
        return errors

    try:
        price = float(value)
    except ValueError, TypeError:
        errors[field] = "invalid_price_value"
        return errors

    effective_min = 0.0 if not allow_negative else min_price
    if price < effective_min or price > max_price:
        errors[field] = "price_out_of_range"

    return errors


def validate_time_of_day(user_input: dict, field: str) -> dict[str, str]:
    """Validate an ``HH:MM[:SS]`` time-of-day value.

    Args:
        user_input: Dict from the config/options form.
        field: The field name whose value is being validated.

    Returns:
        Dict mapping field names to translation error keys.
    """
    value = user_input.get(field)
    if value is None:
        return {}
    try:
        time.fromisoformat(str(value).strip())
    except ValueError:
        return {field: "invalid_time_value"}
    return {}


def validate_economics_deadlines(user_input: dict, field: str) -> dict[str, str]:
    """Validate the EV SoC economics deadline list (issue #1344).

    Every non-blank entry must be an ``HH:MM`` time of day, and at most
    :data:`~custom_components.hsem.utils.ev_economics_deadlines.MAX_ECONOMICS_DEADLINES`
    distinct times may be given. Duplicates are allowed here and collapsed
    when the option is read. An empty list is valid: the table then has only
    the target-deadline column.

    Args:
        user_input: Dict from the config/options form.
        field: The field name whose value is being validated.

    Returns:
        Dict mapping field names to translation error keys.
    """
    entries = economics_deadline_entries(user_input.get(field))
    parsed = [parse_time_of_day(entry) for entry in entries]
    if any(value is None for value in parsed):
        return {field: "invalid_time_value"}
    if len(set(parsed)) > MAX_ECONOMICS_DEADLINES:
        return {field: "too_many_economics_deadlines"}
    return {}


# ---------------------------------------------------------------------------
# Weighted values validation
# ---------------------------------------------------------------------------


def validate_consumption_weights(user_input: dict) -> dict[str, str]:
    """Validate that the four house-consumption energy weights sum to 100.

    Args:
        user_input: Dict from the config/options form.

    Returns:
        Dict with ``{"base": "hsem_house_consumption_energy_weight_total"}``
        when the weights do not sum to 100, otherwise empty.
    """
    errors: dict[str, str] = {}
    fields = [
        "hsem_house_consumption_energy_weight_1d",
        "hsem_house_consumption_energy_weight_3d",
        "hsem_house_consumption_energy_weight_7d",
        "hsem_house_consumption_energy_weight_14d",
    ]

    try:
        total = sum(int(user_input.get(f, 0)) for f in fields)
    except ValueError, TypeError:
        errors["base"] = "hsem_house_consumption_energy_weight_total"
        return errors

    if total != 100:
        errors["base"] = "hsem_house_consumption_energy_weight_total"

    return errors


# ---------------------------------------------------------------------------
# Composite validator helpers
# ---------------------------------------------------------------------------


def merge_errors(*error_dicts: dict[str, str]) -> dict[str, str]:
    """Merge multiple error dicts, keeping the first error per field.

    This lets validators be composed without later checks overwriting earlier
    ones for the same field.

    Args:
        *error_dicts: Any number of ``{field: error_key}`` dicts.

    Returns:
        Merged dict with at most one error per field.
    """
    merged: dict[str, str] = {}
    for d in error_dicts:
        for field, key in d.items():
            if field not in merged:
                merged[field] = key
    return merged
