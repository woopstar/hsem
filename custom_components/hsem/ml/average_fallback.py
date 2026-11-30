"""Rolling-average fallback for slots the ML model cannot predict (issue #1494).

The ML history holds only slots with energy above zero.  A slot of the day
that never has one, for example a grid-import source during the hours the
battery carries the house, leaves the model without data.  Its prediction is
then the floor ``MIN_PREDICTION_KWH``, a house load of a few watts.

The rolling-average populator runs before the ML populator, so each
recommendation already holds the blended average of its slot.  That value
stays when the model has nothing to predict from.
"""

from __future__ import annotations

import math
from typing import Protocol

from custom_components.hsem.ml.consumption_predictor import MIN_PREDICTION_KWH

# A prediction this close to the floor is the floor.
_FLOOR_TOLERANCE_KWH = 1e-9


class SlotDataSource(Protocol):
    """The part of the predictor the fallback reads."""

    def has_slot_data(self, slot: int) -> bool:
        """Return whether the last fit had a sample for this slot of the day."""
        ...


def average_fallback_kwh(
    predictor: SlotDataSource,
    slot: int,
    predicted_kwh: float,
    average_kwh: float,
) -> float | None:
    """Return the rolling average to plan with instead of the prediction.

    Args:
        predictor: The trained predictor.
        slot: Slot index within the day.
        predicted_kwh: The model's prediction for the slot in kWh.
        average_kwh: The slot's blended rolling average in kWh.

    Returns:
        ``average_kwh`` when the slot has no training data or the prediction
        sits on the floor, and the average is a finite value above the floor.
        ``None`` when the prediction stands.
    """
    predicted_is_usable = (
        predictor.has_slot_data(slot)
        and predicted_kwh > MIN_PREDICTION_KWH + _FLOOR_TOLERANCE_KWH
    )
    if predicted_is_usable:
        return None
    if not math.isfinite(average_kwh) or average_kwh <= MIN_PREDICTION_KWH:
        return None
    return average_kwh
