"""Plan cost types — dataclasses shared by the cost function and its callers.

This module holds the two configuration/result types that were extracted from
:mod:`custom_components.hsem.planner.cost_function` to keep that file under the
30 KB hard limit.

:class:`CostWeights` — tunable weights and limits for ``score_plan``.
:class:`PlanCostBreakdown` — per-term breakdown returned by ``score_plan``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from custom_components.hsem.planner.battery_target import BatteryTargetSpec
    from custom_components.hsem.planner.capacity_tariff import CapacityTariffSpec
    from custom_components.hsem.planner.load_reserve import LoadReservePlan


@dataclass
class CostWeights:
    """Weights and limits used by :func:`score_plan`.

    All monetary weights are dimensionless multipliers applied to the
    corresponding cost term before summation.  Setting any weight to
    ``0.0`` completely disables that term.

    Attributes:
        soc_low_penalty_weight:
            Penalty multiplier for each percentage-point by which the
            end-of-slot SoC falls *below* ``min_soc_pct``.  Applied as a
            quadratic term: ``weight × (violation_pct²)``.
        soc_high_penalty_weight:
            Penalty multiplier for each percentage-point by which the
            end-of-slot SoC exceeds ``max_soc_pct``.  Applied as a
            quadratic term: ``weight × (violation_pct²)``.
        min_soc_pct:
            SoC floor (0-100) below which the SoC-low penalty kicks in.
            Typically equals ``battery_end_of_discharge_soc_pct``.
        max_soc_pct:
            SoC ceiling (0-100) above which the SoC-high penalty kicks in.
            Typically equals ``battery_max_soc_pct``.
        grid_limit_kw:
            Maximum allowed grid import *or* export power per slot in kW.
            Violations are penalised by ``grid_limit_penalty_per_kwh``
            for every kWh of excess energy.  ``None`` disables the check.
        grid_limit_penalty_per_kwh:
            Currency/kWh applied to each kWh that exceeds ``grid_limit_kw``.

        cycle_cost_per_kwh:
            Depreciation cost in local currency per kWh cycled through the
            battery.  When ``None`` it is auto-calculated from
            ``battery_purchase_price``, ``battery_rated_capacity_kwh``, and
            ``battery_expected_cycles`` if those values are positive; otherwise
            the term is disabled.
        battery_purchase_price:
            Battery purchase price (local currency).  Used only when
            ``cycle_cost_per_kwh`` is ``None``.
        battery_rated_capacity_kwh:
            Nameplate battery capacity (kWh).  Used only when
            ``cycle_cost_per_kwh`` is ``None``.
        battery_expected_cycles:
            Expected total lifetime charge/discharge cycles.  Used only when
            ``cycle_cost_per_kwh`` is ``None``.
        charge_efficiency_pct:
            Charge-side efficiency as a percentage (0-100).  Energy stored in
            the battery equals input energy × (charge_efficiency_pct / 100).
            Used in the grid-import cost term: grid import for charging equals
            ``batteries_charged / (charge_efficiency_pct / 100)``.
            Defaults to 100 % (no charge-side loss) so existing callers are
            unaffected unless they explicitly pass this value.
        discharge_efficiency_pct:
            Discharge-side efficiency as a percentage (0-100).  Energy delivered
            to the house equals battery energy removed × (discharge_efficiency_pct / 100).
            Defaults to 100 % (no discharge-side loss) for backward compatibility.
        time_discount_rate:
            Per-hour exponential discount factor applied to the ``score``
            (selector objective) but **not** to ``total_cost`` (auditable
            (auditable money).  A value of ``1.0`` disables the discount
            entirely.  Default ``0.995`` gives:

            | Horizon | Factor |
            |---|---|
            | 1 hour | 0.995 |
            | 6 hours | 0.970 |
            | 24 hours | 0.887 |
            | 48 hours | 0.787 |

            This prevents the selector from preferring plans that look cheap
            only because they rely on uncertain distant-future slots.
    """

    # SoC guard penalties
    soc_low_penalty_weight: float = 0.01
    soc_high_penalty_weight: float = 0.001
    min_soc_pct: float = 10.0
    max_soc_pct: float = 100.0

    # Grid limit
    grid_limit_kw: float | None = None
    grid_limit_penalty_per_kwh: float = 0.5

    # Battery cycle depreciation
    cycle_cost_per_kwh: float | None = None
    battery_purchase_price: float = 0.0
    battery_rated_capacity_kwh: float = 10.0
    battery_expected_cycles: int = 6000
    battery_capacity_loss_pct: float = 30.0

    # Separate charge / discharge efficiencies
    charge_efficiency_pct: float = 100.0
    discharge_efficiency_pct: float = 100.0

    # Minimum export price — legacy battery-export floor.  The applier no
    # longer physically blocks grid export below this value (issue #767); it
    # is now enforced by the MILP/discharge scheduler as a battery-export
    # floor.  Kept in weights for backward compatibility with callers and
    # diagnostics.
    export_min_price: float = 0.0

    # Per-slot hard floor for intentional battery-to-grid export (issue #752).
    # When > 0 and a slot's raw ``export_price`` is strictly below this value,
    # the MILP and ``apply_excess_export`` both forbid marking the slot as
    # ``ForceBatteriesDischarge`` — the battery may serve house load but not
    # export to the grid on those slots.  Mirrored in the cost function so that
    # scored costs match the optimisation assumptions: "battery-destined"
    # export revenue (discharge loss priced at export) is treated as 0 on
    # blocked slots because that export can never happen.
    battery_export_min_price: float = 0.0

    # Retailer margin/balancing-fee cost per kWh exported (issue #925),
    # netted out of the raw export price for the export-revenue term so the
    # score matches what the MILP's own objective optimised for.  Does NOT affect ``export_min_price``/``battery_export_min_price``
    # floor comparisons, which stay on the raw price.  Default 0.0 keeps
    # existing callers byte-for-byte unaffected.
    export_fee_per_kwh: float = 0.0

    # Time discount for selector score (1.0 = no discount)
    time_discount_rate: float = 0.995

    # House-battery target SoC by deadline (issue #1109).  When set, every
    # candidate's ``score`` (never ``total_cost``) gains
    # ``penalty_per_kwh × shortfall`` at the target slot.  ``None`` disables it.
    battery_target: BatteryTargetSpec | None = None

    # Pre-peak reserves for load-forecast uncertainty (issue #1361).  Every
    # candidate's ``score`` (never ``total_cost``) gains the slack cost of the
    # reserve it does not hold at the end of each expensive window.  ``None``
    # disables it.
    load_reserve: LoadReservePlan | None = None

    # Capacity tariff (issue #1535).  Every candidate's ``score`` (never
    # ``total_cost``) gains the tariff of each kW by which the plan raises a
    # month's grid import peak.  ``None`` disables it.
    capacity_tariff: CapacityTariffSpec | None = None


@dataclass
class PlanCostBreakdown:
    """Per-term breakdown of the cost computed by :func:`score_plan`.

    Two aggregate numbers are exposed:

    - :attr:`total_cost` — sum of money terms only.  Auditable; comparable
      to a real electricity bill.  Computed as
      ``import_cost − export_revenue + cycle_cost + conversion_loss_cost``.
    - :attr:`score` — selector objective.  Equals ``total_cost`` plus all
      synthetic penalties, the terminal-SoC opportunity cost and the
      capacity tariff cost.  The candidate selector minimises this value.

    Attributes:
        import_cost:
            Total cost of grid imports across all slots (≥ 0).
        export_revenue:
            Total revenue from grid exports across all slots.
            Positive when export prices are positive (money earned);
            negative when export prices are negative (curtailment penalty,
            exporting costs money).  This value is *subtracted* from
            :attr:`total_cost`, so a negative value increases total cost.
        conversion_loss_cost:
            Compatibility field, always zero. Conversion efficiency is already
            physical in grid flows and battery inventory.
        cycle_cost:
            Battery depreciation cost (kWh cycled × cost per kWh).
        soc_penalty:
            Quadratic SoC guard penalty (too-low + too-high violations).
            Selector-only — does not enter :attr:`total_cost`.
        grid_limit_penalty:
            Penalty for exceeding the configured grid power limit.
            Selector-only — does not enter :attr:`total_cost`.

        battery_target_penalty:
            House-battery target shortfall at the next target occurrence
            priced at ``P`` (issue #1109), undiscounted.  Selector-only —
            does not enter :attr:`total_cost`.
        load_reserve_penalty:
            Part of the pre-peak load reserve the plan does not hold at the
            end of an expensive window, priced tier by tier as the MILP
            slack is (issue #1361), undiscounted.  Selector-only — does not
            enter :attr:`total_cost`.
        capacity_tariff_cost:
            Tariff of each kW by which the plan raises a calendar month's
            grid import peak above its free level (issue #1535),
            undiscounted, the same term as the MILP objective's.  Money, but
            billed per month and not per kWh, so it is reported on its own
            and does not enter :attr:`total_cost`.
        terminal_soc_value:
            Net change in stored energy valued at the single end value
            ``V`` (``replacement_price_per_kwh``): ``(E_0 − E_end) × V``,
            weighed by the time discount of the horizon end (issue #1542),
            the same term as the MILP objective's (issue #1138).  Negative
            (credit) when the plan ends with more stored energy than it
            started with; positive (penalty) when it ends with less.
            Selector-only — does not enter :attr:`total_cost`.
        charge_timing_bias:
            Charge-timing term ``κ × (1 − d^t)`` per kWh stored (issue
            #1420), the same term as the MILP objective's.  It cancels the
            time discount's preference for exporting PV first and charging
            later.  Zero without a time discount.  Selector-only — does not
            enter :attr:`total_cost`.
        total_cost:
            Money outcome of the plan in the horizon.  Equal to
            ``import_cost − export_revenue + cycle_cost + conversion_loss_cost``.
            Auditable; does **not** include any synthetic penalties.
        score:
            Selector objective.  Equal to
            ``total_cost + soc_penalty + grid_limit_penalty
            + terminal_soc_value + battery_target_penalty
            + load_reserve_penalty + charge_timing_bias
            + capacity_tariff_cost``.
            **Lower is better.**  The candidate selector picks the plan
            with the lowest score.
        total:
            Deprecated alias for :attr:`score`, preserved so older code
            and tests that compared plans by ``.total`` keep selecting the
            same winner.  New code should use :attr:`total_cost` or
            :attr:`score` explicitly.
    """

    import_cost: float = 0.0
    export_revenue: float = 0.0
    conversion_loss_cost: float = 0.0
    cycle_cost: float = 0.0
    soc_penalty: float = 0.0
    grid_limit_penalty: float = 0.0
    terminal_soc_value: float = 0.0
    battery_target_penalty: float = 0.0
    load_reserve_penalty: float = 0.0
    capacity_tariff_cost: float = 0.0
    charge_timing_bias: float = 0.0
    total_cost: float = 0.0
    score: float = 0.0
    # Deprecated alias for ``score``; kept for backward compatibility.
    total: float = 0.0
