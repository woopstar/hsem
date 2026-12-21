"""General-purpose utility functions for the HSEM custom integration.

Includes helpers for config value retrieval, hashing, efficiency
clamping, battery power calculations, and cycle-cost thresholds.
"""

import hashlib
import math
from typing import Any, cast

from custom_components.hsem.const import (
    DEFAULT_CONFIG_VALUES,
    PLANNER_SOLVER_TIME_LIMIT_DEFAULT_S,
    PLANNER_SOLVER_TIME_LIMIT_MAX_S,
    PLANNER_SOLVER_TIME_LIMIT_MIN_S,
)
from custom_components.hsem.utils.conversion import (
    convert_months_to_int,  # noqa: F401
    convert_to_float,
)
from custom_components.hsem.utils.logger import log_planner
from custom_components.hsem.utils.schema import vol


def generate_hash(input_sensor: str) -> str:
    """Generate an SHA-256 hash based on the input sensor's name."""
    return hashlib.sha256(input_sensor.encode("utf-8")).hexdigest()


def get_config_value(config_entry: Any | None, key: str) -> Any:
    """Get a configuration value from options, data, or defaults.

    Looks up the key in the config entry's ``options`` first, then
    ``data``, and finally falls back to ``DEFAULT_CONFIG_VALUES``.

    Args:
        config_entry: The Home Assistant config entry, or None.
        key: The configuration key to look up.

    Returns:
        The resolved configuration value.

    Raises:
        KeyError: If the key is not present in DEFAULT_CONFIG_VALUES.
    """
    if key not in DEFAULT_CONFIG_VALUES:
        raise KeyError(f"Key '{key}' not found in DEFAULT_VALUES")

    if config_entry is None and key in DEFAULT_CONFIG_VALUES:
        return DEFAULT_CONFIG_VALUES[key]

    if config_entry is None:
        return None

    data = config_entry.options.get(
        key, config_entry.data.get(key, DEFAULT_CONFIG_VALUES[key])
    )

    if data is None:
        return DEFAULT_CONFIG_VALUES[key]

    return data


def ema_filter(
    current: float,
    previous: float | None,
    alpha: float,
) -> float:
    """Apply an exponential moving average filter.

    Smooths a stream of values by blending each new reading with the
    previous smoothed value.  The *alpha* parameter controls
    responsiveness:

    - ``alpha = 1.0`` → no smoothing (raw value).
    - ``alpha = 0.3`` → each new reading contributes 30 %.
    - ``alpha = 0.0`` → frozen (always returns *previous*).

    On the first call (``previous is None``) the raw ``current`` value is
    returned as-is to initialise the filter.

    Args:
        current: The latest raw value.
        previous: The previous EMA-smoothed value, or ``None`` to
            initialise.
        alpha: Smoothing factor in [0.0, 1.0].

    Returns:
        The new EMA-smoothed value.
    """
    if previous is None:
        return current
    return alpha * current + (1.0 - alpha) * previous


def optional_entity_id(value: Any) -> str | None:
    """Return a configured entity ID, or ``None`` when it is unset.

    Config entries store an unset optional entity as ``vol.UNDEFINED`` or an
    empty value.

    Args:
        value: The configured value.

    Returns:
        The entity ID string, or ``None``.
    """
    if value is vol.UNDEFINED or not value:
        return None
    return cast(str, value)


def suggested_entity(config_entry: Any | None, key: str) -> dict[str, str] | None:
    """Return a saved optional entity as a form suggestion, so it can be emptied.

    A field with a ``default`` comes back filled when the user clears it.  A
    suggestion does not.  Unset, the option is ``vol.UNDEFINED``, which Home
    Assistant cannot send to the frontend: the suggestion is left out then.

    Args:
        config_entry: The Home Assistant config entry, or None.
        key: The configuration key of the optional entity.

    Returns:
        ``{"suggested_value": entity_id}`` for ``vol.Optional(...,
        description=...)``, or ``None`` when no entity is saved.
    """
    entity_id = optional_entity_id(get_config_value(config_entry, key))
    return {"suggested_value": entity_id} if entity_id else None


def clamp_efficiency(pct: float) -> float:
    """Convert an efficiency percentage (0-100) to a fraction (0.01-1.0).

    Clamps input to [1.0, 100.0] before dividing by 100 so downstream
    code never divides by zero or exceeds 100% efficiency.

    Args:
        pct: Efficiency as a percentage, e.g. 97.0 for 97%.

    Returns:
        Efficiency as a fraction in [0.01, 1.0].
    """
    return max(min(pct, 100.0), 1.0) / 100.0


def round_or_none(value: float | None, digits: int = 3) -> float | None:
    """Round *value* to *digits* decimals, passing ``None`` through.

    Args:
        value: The number to round, or ``None``.
        digits: Decimal places to keep.

    Returns:
        The rounded value, or ``None`` when *value* is ``None``.
    """
    return None if value is None else round(value, digits)


def solver_time_limit_s(value: Any) -> float:
    """Return the MILP solver time limit in seconds from a configured value.

    Missing or non-numeric values give the default; numeric values are
    clamped to the option's range (issue #1309).

    Args:
        value: The configured value, as stored in the config entry.

    Returns:
        The time limit in seconds, within
        [``PLANNER_SOLVER_TIME_LIMIT_MIN_S``, ``PLANNER_SOLVER_TIME_LIMIT_MAX_S``].
    """
    seconds = convert_to_float(value)
    if seconds is None or not math.isfinite(seconds):
        return PLANNER_SOLVER_TIME_LIMIT_DEFAULT_S
    return max(
        PLANNER_SOLVER_TIME_LIMIT_MIN_S, min(seconds, PLANNER_SOLVER_TIME_LIMIT_MAX_S)
    )


MAX_DISCHARGE_POWER_CAPACITY_TOLERANCE = 0.05
"""Relative distance a reported capacity may sit from a table entry.

The nameplate value a battery reports is not always the marketing
figure: a LUNA2000-7-E1 reports 6900 Wh, not 7000 Wh (issue #1360).
"""

MAX_DISCHARGE_POWER_FALLBACK_W = 2500
"""Discharge power used when no table entry is close enough."""


def get_max_discharge_power(usable_capacity: int) -> int:
    """Return the maximum discharge power in watts for a Huawei battery.

    Supports both old (S0: 5 kWh modules) and new (S1: 7 kWh modules)
    series, including two-stack combinations.

    The S0 entries follow a 2.5 kW-per-module rule with a 5 kW per-stack
    ceiling.  Two-stack totals are the sum of the per-stack limits, so
    30000 Wh (2× 15 kWh) maps to 10 kW.  20000 Wh is ambiguous (15+5 vs
    10+10) and uses the safe 15+5 value of 7500 W.

    The S1 two-stack totals follow the same sum rule: 2× 14 kWh maps to
    14 kW and 2× 21 kWh to 21 kW.  Two 20.7 kWh stacks behind an EMMA
    report 41400 Wh and fell back to 2500 W before these entries existed
    (issue #1521).  A two-stack total is only reachable through both
    stacks' discharge limits; see :func:`split_discharge_cap_w`.

    The lookup picks the nearest table entry and accepts it when the
    reported capacity is within ``MAX_DISCHARGE_POWER_CAPACITY_TOLERANCE``
    of that entry.  Huawei reports the real module capacity rather than
    the marketing figure, so a LUNA2000-7-E1 reads 6900 Wh (issue #1360)
    and three of them 20700 Wh; an exact match used to send both to the
    fallback.

    Args:
        usable_capacity: The usable battery capacity in watt-hours.

    Returns:
        The maximum discharge power in watts.  Defaults to
        ``MAX_DISCHARGE_POWER_FALLBACK_W`` for capacities not close to any
        table entry and logs a warning, since a silent fallback
        previously caused under-powered plans for unlisted capacities.
    """
    mapping = {
        # Old batteries (S0) — single stack
        5000: 2500,
        10000: 5000,
        15000: 5000,
        # Old batteries (S0) — two stacks
        20000: 7500,
        25000: 10000,
        30000: 10000,
        # New batteries (S1) — single stack
        7000: 3500,
        14000: 7000,
        21000: 10500,
        # New batteries (S1) — two stacks (issue #1521)
        28000: 14000,
        42000: 21000,
    }
    if usable_capacity in mapping:
        return mapping[usable_capacity]
    nearest = min(mapping, key=lambda entry: abs(entry - usable_capacity))
    if (
        abs(nearest - usable_capacity)
        <= nearest * MAX_DISCHARGE_POWER_CAPACITY_TOLERANCE
    ):
        log_planner(
            "debug",
            "[battery] get_max_discharge_power  capacity=%d Wh matched the "
            "%d Wh table entry -> %d W",
            usable_capacity,
            nearest,
            mapping[nearest],
        )
        return mapping[nearest]
    log_planner(
        "warning",
        "[battery] get_max_discharge_power  capacity=%d Wh not within %.0f%% "
        "of any known table entry — falling back to %d W. Check that this "
        "matches the physical discharge capability.",
        usable_capacity,
        MAX_DISCHARGE_POWER_CAPACITY_TOLERANCE * 100,
        MAX_DISCHARGE_POWER_FALLBACK_W,
    )
    return MAX_DISCHARGE_POWER_FALLBACK_W


def resolve_max_discharge_power(
    rated_capacity_wh: int, entity_max_w: float | None
) -> int:
    """Return the battery's max discharge power, bounded by the number entity.

    :func:`get_max_discharge_power` only knows the battery. The Huawei
    ``maximum_discharging_power`` number entity takes its ``max`` from what
    the hardware reports, which can be lower (issue #1291: a 10 kWh battery
    limited to 4400 W). A write above that ``max`` is rejected by Home
    Assistant, so the applier and the planner input both use this value.

    With two discharging-power entities (two stacks on two inverters, issue
    #1521) ``entity_max_w`` is their combined maximum, from
    :func:`combined_discharge_limit_w`.

    Args:
        rated_capacity_wh: Rated battery capacity in watt-hours.
        entity_max_w: The number entity's ``max`` attribute in watts (the sum
            over both entities when a second is configured), or ``None`` when
            it is unavailable.

    Returns:
        The lower of the capacity-table value and ``entity_max_w``, in watts.
        The table value alone when ``entity_max_w`` is ``None``, not finite
        or not positive.
    """
    table_w = get_max_discharge_power(rated_capacity_wh)
    limit_w = _positive_limit(entity_max_w)
    if limit_w is None:
        return table_w
    return min(table_w, int(limit_w))


def _positive_limit(value: float | None) -> float | None:
    """Return ``value`` when it is a finite, positive power limit, else ``None``."""
    if value is None or not math.isfinite(value) or value <= 0:
        return None
    return float(value)


def combined_discharge_limit_w(
    limit_w: float | None,
    second_limit_w: float | None,
    *,
    second_configured: bool,
) -> float | None:
    """Return the highest total discharge power the number entities accept.

    Each Huawei inverter's ``maximum_discharging_power`` entity limits only
    its own battery stack.  With two stacks the battery as a whole can
    discharge at the sum of both maxima, so bounding the planner by the first
    entity alone would halve it (issue #1521).

    Args:
        limit_w: ``max`` attribute of the first entity in watts, or ``None``.
        second_limit_w: ``max`` attribute of the second entity, or ``None``.
        second_configured: Whether a second entity is configured.

    Returns:
        ``limit_w`` without a second entity.  With one, the sum of both maxima,
        or ``None`` when either is unknown, so the caller falls back to the
        capacity table alone, as it does for a single unknown maximum.
    """
    if not second_configured:
        return limit_w
    first = _positive_limit(limit_w)
    second = _positive_limit(second_limit_w)
    if first is None or second is None:
        return None
    return first + second


def split_discharge_cap_w(
    cap_w: int, limit_w: float | None, second_limit_w: float | None
) -> tuple[int, int]:
    """Split a total discharge cap over two stacks' number entities.

    Each share is proportional to its entity's ``max`` attribute, so a full
    cap writes each entity's own maximum and a 0 W cap stops both stacks.
    Without both maxima the cap is split evenly.  Each share is clamped to
    its entity's known maximum, and the two never add up to more than
    ``cap_w`` (issue #1521).

    Args:
        cap_w: Total discharge cap for the battery in watts.
        limit_w: ``max`` attribute of the first entity in watts, or ``None``.
        second_limit_w: ``max`` attribute of the second entity, or ``None``.

    Returns:
        ``(first_w, second_w)``.
    """
    total_w = max(int(cap_w), 0)
    first_max = _positive_limit(limit_w)
    second_max = _positive_limit(second_limit_w)
    if first_max is not None and second_max is not None:
        first_w = math.floor(total_w * first_max / (first_max + second_max))
    else:
        first_w = total_w // 2
    if first_max is not None:
        first_w = min(first_w, int(first_max))
    second_w = total_w - first_w
    if second_max is not None:
        second_w = min(second_w, int(second_max))
    return first_w, second_w


def resolve_cycle_cost(
    purchase_price: float,
    usable_kwh: float,
    expected_cycles: int,
    capacity_loss_pct: float = 30.0,
    user_margin: float = 0.0,
) -> float:
    """Canonical battery cycle depreciation cost per kWh of throughput.

    **This is the single source of truth** for cycle cost across the entire
    codebase — MILP objective, cost function, heuristic charge passes, and
    recommended threshold all derive from this one function.

    Formula::

        auto = (purchase_price × capacity_loss_pct / 100)
               / (2 × usable_kwh × expected_cycles)

        result = max(auto, user_margin)

    The ``2×`` factor accounts for one full cycle (charge + discharge).
    ``capacity_loss_pct`` accounts for the fractional capacity lost over the
    battery's lifetime (e.g. 30 % loss at EOL, 70 % retained).

    ``user_margin`` acts as a floor: a value above the auto-calculated
    depreciation replaces it, a value below it has no effect.  With a
    non-positive purchase price, usable capacity or cycle count the result
    is ``user_margin`` alone.

    Args:
        purchase_price: Total battery system cost in local currency.
        usable_kwh: Usable battery capacity in kWh (live, not rated).
        expected_cycles: Total expected lifetime charge/discharge cycles.
        capacity_loss_pct: Battery capacity lost at end-of-life as a
            percentage of original capacity (0-100).  LiFePO4 EOL is
            typically defined at 80 % retained = 20 % loss.
            Default 30 % includes margin for calendar ageing.
        user_margin: Lower limit for the result in currency per kWh (≥ 0),
            the user's **Battery Cycle Cost** setting.  It is not added to
            the auto-calculated cost.  Default 0.0 (no lower limit).

    Returns:
        Depreciation cost per kWh of battery throughput (local currency / kWh).
    """
    if purchase_price <= 1e-9 or expected_cycles <= 0 or usable_kwh <= 1e-9:
        result = max(0.0, user_margin)
        log_planner(
            "debug",
            "[cycle_cost] resolve_cycle_cost  auto=0.000000  "
            "user_margin=%.6f  result=%.6f  "
            "reason=missing_input (price=%.2f cycles=%d usable=%.3f)",
            user_margin,
            result,
            purchase_price,
            expected_cycles,
            usable_kwh,
        )
        return result

    capacity_loss_dec = max(min(capacity_loss_pct, 100.0), 0.0) / 100.0
    auto = (purchase_price * capacity_loss_dec) / (2 * expected_cycles * usable_kwh)
    result = max(auto, user_margin)
    log_planner(
        "debug",
        "[cycle_cost] resolve_cycle_cost  auto=%.6f  user_margin=%.6f  "
        "result=%.6f  "
        "inputs=(price=%.2f usable=%.3f cycles=%d loss=%.1f%%)",
        auto,
        user_margin,
        result,
        purchase_price,
        usable_kwh,
        expected_cycles,
        capacity_loss_pct,
    )
    return result


def calculate_recommended_threshold(
    purchase_price: float,
    expected_cycles: int,
    usable_capacity: float,
    capacity_loss_pct: float = 30.0,
) -> float:
    """Calculate the recommended price threshold based on battery depreciation.

    Deprecated thin wrapper around :func:`resolve_cycle_cost` that rounds
    the result to 3 decimal places for display purposes.

    The threshold represents the minimum price spread required for grid
    charging to be economically rational.  It covers only battery
    depreciation. Conversion (in)efficiency is already physical in the MILP's
    AC grid draw and delivery and therefore needs no separate price add-on.

    Args:
        purchase_price: Total battery system cost in local currency.
        expected_cycles: Total expected lifetime charge/discharge cycles.
        usable_capacity: Usable battery capacity in kWh.
        capacity_loss_pct: Battery capacity lost at end-of-life as a
            percentage of original capacity (0-100).  Defaults to 30 %.

    Returns:
        Depreciation cost per kWh of battery throughput, rounded to 3 decimal
        places (local currency / kWh).
    """
    return round(
        resolve_cycle_cost(
            purchase_price=purchase_price,
            usable_kwh=usable_capacity,
            expected_cycles=expected_cycles,
            capacity_loss_pct=capacity_loss_pct,
        ),
        3,
    )
