"""What a battery does with a planned slot when the real load arrives.

The execution model shared by every replay of a plan against measured load:
the backtest's regret attribution (``tests/backtest/attribution.py``, issue
#1208) and the nightly settings replay (``utils/settings_replay.py``, issue
#1530).

A plan slot is a recommendation and a pair of battery energies.
:func:`execute_decision` turns it into what the battery does with the slot's
real load, following the applier: forced modes move the planned energy, the
passive modes follow the load.  The battery never serves the EV — only the
house's own deficit — which is what the applier's discharge caps enforce.  It
is a model: what separates it from the meters is the replay's execution error.

No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass

from custom_components.hsem.planner.hindsight_oracle import HindsightBattery
from custom_components.hsem.utils.recommendations import Recommendations

#: Recommendations that move the planned battery energy whatever the load is.
_CHARGE_FROM_GRID = Recommendations.BatteriesChargeGrid.value
_FORCED_DISCHARGE: frozenset[str] = frozenset(
    {
        Recommendations.ForceBatteriesDischarge.value,
        Recommendations.ForceExport.value,
    }
)
#: Recommendations executed as self-consumption: the battery follows the load.
_FOLLOW_LOAD: frozenset[str] = frozenset(
    {
        Recommendations.BatteriesDischargeMode.value,
        Recommendations.BatteriesDischargeWindowMode.value,
    }
)
#: Recommendations that only let a PV surplus into the battery.
_SURPLUS_ONLY: frozenset[str] = frozenset(
    {
        Recommendations.BatteriesChargeSolar.value,
        Recommendations.BatteriesWaitMode.value,
    }
)
_EV_CHARGING = Recommendations.EVSmartCharging.value


@dataclass(frozen=True)
class Decision:
    """What a plan asks of the battery in one slot.

    Attributes:
        recommendation: The slot's recommendation label.
        charged_kwh: Planned AC energy into the battery over a whole slot.
        discharged_kwh: Planned AC energy out of the battery over a whole slot.
    """

    recommendation: str | None
    charged_kwh: float = 0.0
    discharged_kwh: float = 0.0


def execute_decision(
    decision: Decision,
    *,
    net_load_kwh: float,
    house_net_kwh: float,
    stored_kwh: float,
    battery: HindsightBattery,
    hours: float,
) -> tuple[float, float]:
    """Return the AC charge and discharge a decision produces in a real slot.

    Follows the applier (``custom_sensors/applier.py``):

    - ``batteries_charge_grid`` charges the planned energy;
    - ``force_batteries_discharge`` and ``force_export`` discharge it;
    - ``batteries_discharge_mode`` and ``batteries_discharge_window_mode`` run
      as self-consumption: a house deficit is served, a surplus is stored;
    - ``batteries_charge_solar`` and ``batteries_wait_mode`` hold the battery
      at a 0 W discharge cap, so only a surplus gets in;
    - ``ev_smart_charging`` serves the house up to the planned discharge and
      stores a surplus;
    - anything else leaves the battery idle.

    Every flow is cut to the power limit and to the energy the battery can
    take or give.

    Args:
        decision: The plan's decision for the slot.
        net_load_kwh: The slot's real load without the battery, EV included;
            negative is a surplus.
        house_net_kwh: The house's own load minus PV.  The battery serves
            this, never the EV.
        stored_kwh: Stored energy at the start of the slot.
        battery: The battery's hard limits.
        hours: Slot duration in hours.

    Returns:
        ``(charged_kwh, discharged_kwh)`` on the AC side; at most one is
        positive.
    """
    room = max(battery.max_stored_kwh - stored_kwh, 0.0) / battery.charge_efficiency
    available = (
        max(stored_kwh - battery.min_stored_kwh, 0.0) * battery.discharge_efficiency
    )
    charge_cap = min(battery.max_charge_kw * hours, room)
    discharge_cap = min(battery.max_discharge_kw * hours, available)
    surplus = max(-net_load_kwh, 0.0)
    # The battery covers the house, not the EV: no more than the house's own
    # deficit, and no more than the site as a whole is short.
    house_deficit = max(min(house_net_kwh, net_load_kwh), 0.0)

    label = decision.recommendation
    if label == _CHARGE_FROM_GRID:
        return min(decision.charged_kwh, charge_cap), 0.0
    if label in _FORCED_DISCHARGE:
        return 0.0, min(decision.discharged_kwh, discharge_cap)
    if label in _FOLLOW_LOAD:
        if surplus > 0.0:
            return min(surplus, charge_cap), 0.0
        return 0.0, min(house_deficit, discharge_cap)
    if label in _SURPLUS_ONLY:
        return min(surplus, charge_cap), 0.0
    if label == _EV_CHARGING:
        if surplus > 0.0:
            return min(surplus, charge_cap), 0.0
        return 0.0, min(house_deficit, decision.discharged_kwh, discharge_cap)
    return 0.0, 0.0
