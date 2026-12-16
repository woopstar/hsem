"""Learn the grid charge power the battery takes per temperature band (issue #1513).

A cold lithium battery accepts less charge power than the inverter's maximum
charging power, and its BMS ramps the power up slowly.  The planner planned
every grid charge slot at the full charging power, so on a cold night it
counted on energy the slot never delivered.

The learner watches the ``batteries_charge_grid`` slots HSEM itself ran.
For each it records the average charge power over the observed part of the
slot, ramp included, and files it under the battery temperature at the start
of the slot.  The learned power of a band is the median of its newest samples.

A slot teaches nothing when something other than the battery set its power:

- the commanded charging power, or the grid charge maximum power, was below
  what the planner planned against, and the battery reached at least 80 % of
  it.  That is the top-up scaling of issue #1364 or the phase limiter of
  issue #831, not the battery.
- the SoC came within :data:`SOC_HEADROOM_PCT` of the charge cutoff, where
  the BMS tapers the power.
- a reading was missing, the label changed, or the battery power stayed
  below :data:`MIN_SAMPLE_POWER_W` (the charge never started).
"""

from __future__ import annotations

import asyncio
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from custom_components.hsem.utils.persistence import (
    async_load_history,
    aware_datetime_from_iso,
    finite_float,
    write_json_history_file,
)

STORAGE_VERSION = 1

#: Band edges in °C.  Seven bands: below 0, 0–5, 5–10, 10–15, 15–20, 20–25
#: and 25 or above.  A temperature on an edge belongs to the band above it.
BAND_EDGES_C: tuple[float, ...] = (0.0, 5.0, 10.0, 15.0, 20.0, 25.0)

#: Samples a band needs before its power is used.
MIN_SAMPLES = 3

#: Newest samples kept per band.
MAX_SAMPLES = 10

#: Samples older than this are ignored and dropped.
MAX_SAMPLE_AGE = timedelta(days=60)

#: Share of the slot that must be observed for a sample.
MIN_COVERAGE = 0.5

#: A slot whose SoC came this close to the charge cutoff is not a sample.
SOC_HEADROOM_PCT = 5.0

#: A slot that averaged less than this did not charge at all.
MIN_SAMPLE_POWER_W = 100.0

#: A command at or above this share of the planner's limit is not a cap.
COMMAND_TOLERANCE = 0.95

#: A capped slot that reached this share of its cap was set by the cap.
CAPPED_SHARE = 0.8


def band_index(temperature_c: float) -> int:
    """Return the band of *temperature_c*, ``0`` (coldest) to ``6``."""
    return sum(1 for edge in BAND_EDGES_C if temperature_c >= edge)


def band_label(index: int) -> str:
    """Return a readable label for band *index*, such as ``15–20 °C``."""
    if index <= 0:
        return f"< {BAND_EDGES_C[0]:g} °C"
    if index >= len(BAND_EDGES_C):
        return f"≥ {BAND_EDGES_C[-1]:g} °C"
    return f"{BAND_EDGES_C[index - 1]:g}–{BAND_EDGES_C[index]:g} °C"


@dataclass(frozen=True)
class ChargeRateObservation:
    """One cycle's reading of a live slot.

    Attributes:
        slot_start: Start of the live slot.
        slot_end: End of the live slot.
        grid_charging: ``True`` while HSEM runs ``batteries_charge_grid``.
        power_w: Signed battery power in W, positive while charging.
        temperature_c: Battery temperature in °C.
        soc_pct: Battery SoC in percent.
        soc_cutoff_pct: SoC at which charging from the grid stops.
        commanded_w: Lowest charge power command in force, in W.
        planned_w: The grid charge power the planner plans against without a
            temperature limit, in W.
    """

    slot_start: datetime
    slot_end: datetime
    grid_charging: bool
    power_w: float | None
    temperature_c: float | None
    soc_pct: float | None
    soc_cutoff_pct: float
    commanded_w: float | None
    planned_w: float


@dataclass(frozen=True)
class ChargeRateSample:
    """The average charge power of one grid charge slot."""

    at: datetime
    power_w: float
    temperature_c: float


@dataclass
class _Slot:
    """Accumulator of the slot being observed."""

    start: datetime
    end: datetime
    temperature_c: float
    last_at: datetime
    last_power_w: float
    energy_wh: float = 0.0
    observed_s: float = 0.0
    min_commanded_w: float | None = None
    capped: bool = False
    valid: bool = True


def _sample_dict(sample: ChargeRateSample) -> dict[str, Any]:
    """Return *sample* as a JSON-serialisable dict."""
    return {
        "at": sample.at.isoformat(),
        "power_w": round(sample.power_w, 1),
        "temperature_c": round(sample.temperature_c, 1),
    }


def _parse_sample(raw: object) -> ChargeRateSample | None:
    """Return the sample in *raw*, or ``None`` when it is not valid."""
    if not isinstance(raw, dict):
        return None
    at = aware_datetime_from_iso(raw.get("at"))
    power_w = finite_float(raw.get("power_w"), minimum=MIN_SAMPLE_POWER_W)
    temperature_c = finite_float(raw.get("temperature_c"))
    if at is None or power_w is None or temperature_c is None:
        return None
    return ChargeRateSample(at=at, power_w=power_w, temperature_c=temperature_c)


@dataclass
class ChargeRateLearner:
    """Learn the grid charge power per battery temperature band.

    Attributes:
        history_file: Path of the JSON file the samples persist to.  Empty
            until the coordinator sets it; nothing is read or written then.
        samples: Samples per band index, oldest first.
    """

    history_file: str = ""
    samples: dict[int, list[ChargeRateSample]] = field(default_factory=dict)
    _slot: _Slot | None = field(default=None, init=False, repr=False)
    _dirty: bool = field(default=False, init=False, repr=False)

    @property
    def dirty(self) -> bool:
        """Return ``True`` when samples changed since the last save."""
        return self._dirty

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def _recent(self, index: int, now: datetime) -> list[ChargeRateSample]:
        """Return the band's samples that are not too old."""
        return [s for s in self.samples.get(index, []) if now - s.at <= MAX_SAMPLE_AGE]

    def learned_power_w(
        self, temperature_c: float | None, now: datetime
    ) -> float | None:
        """Return the learned charge power for *temperature_c*, in W.

        ``None`` when the temperature is unknown or its band has fewer than
        :data:`MIN_SAMPLES` recent samples.
        """
        temperature = finite_float(temperature_c)
        if temperature is None:
            return None
        recent = self._recent(band_index(temperature), now)
        if len(recent) < MIN_SAMPLES:
            return None
        return float(statistics.median(s.power_w for s in recent))

    def bands(self, now: datetime) -> list[dict[str, Any]]:
        """Return one summary per band, coldest first, for the sensor."""
        result: list[dict[str, Any]] = []
        for index in range(len(BAND_EDGES_C) + 1):
            recent = self._recent(index, now)
            learned = (
                round(float(statistics.median(s.power_w for s in recent)))
                if len(recent) >= MIN_SAMPLES
                else None
            )
            result.append(
                {
                    "band": band_label(index),
                    "samples": len(recent),
                    "learned_power_w": learned,
                    "last_sample_at": recent[-1].at.isoformat() if recent else None,
                }
            )
        return result

    # ------------------------------------------------------------------
    # Learning
    # ------------------------------------------------------------------

    def update(
        self,
        now: datetime,
        obs: ChargeRateObservation,
        *,
        max_gap_seconds: float,
    ) -> None:
        """Feed one cycle's reading.

        A slot is finished, and kept when it qualifies, on the first cycle
        that belongs to another slot.

        Args:
            now: Time of the reading.
            obs: The reading.
            max_gap_seconds: Longest gap between two readings of one slot.
        """
        slot = self._slot
        if slot is not None and slot.start != obs.slot_start:
            self._finish(slot, now, max_gap_seconds)
            slot = self._slot = None
        if not obs.grid_charging:
            if slot is not None:
                slot.valid = False
            return
        power_w = finite_float(obs.power_w)
        if slot is None:
            temperature_c = finite_float(obs.temperature_c)
            if power_w is None or temperature_c is None:
                return
            slot = self._slot = _Slot(
                start=obs.slot_start,
                end=obs.slot_end,
                temperature_c=temperature_c,
                last_at=now,
                last_power_w=power_w,
            )
        elif power_w is None:
            slot.valid = False
            return
        else:
            self._integrate(slot, now, power_w, max_gap_seconds)
        self._check(slot, obs)

    @staticmethod
    def _integrate(
        slot: _Slot, now: datetime, power_w: float, max_gap_seconds: float
    ) -> None:
        """Add the energy since the last reading, by the trapezoid rule."""
        elapsed = (now - slot.last_at).total_seconds()
        if elapsed <= 0.0:
            return
        if elapsed > max_gap_seconds:
            slot.valid = False
            return
        slot.energy_wh += (slot.last_power_w + power_w) / 2.0 * elapsed / 3600.0
        slot.observed_s += elapsed
        slot.last_at = now
        slot.last_power_w = power_w

    @staticmethod
    def _check(slot: _Slot, obs: ChargeRateObservation) -> None:
        """Mark *slot* invalid or capped from this reading."""
        soc = finite_float(obs.soc_pct)
        if soc is None or soc >= obs.soc_cutoff_pct - SOC_HEADROOM_PCT:
            slot.valid = False
        commanded = finite_float(obs.commanded_w)
        if commanded is None:
            return
        if slot.min_commanded_w is None or commanded < slot.min_commanded_w:
            slot.min_commanded_w = commanded
        if commanded < obs.planned_w * COMMAND_TOLERANCE:
            slot.capped = True

    def _finish(self, slot: _Slot, now: datetime, max_gap_seconds: float) -> None:
        """Close *slot* at its end and keep it as a sample when it qualifies."""
        if not slot.valid:
            return
        # The last reading holds to the end of the slot.
        self._integrate(slot, min(now, slot.end), slot.last_power_w, max_gap_seconds)
        duration_s = (slot.end - slot.start).total_seconds()
        if (
            not slot.valid
            or duration_s <= 0.0
            or slot.observed_s < duration_s * MIN_COVERAGE
        ):
            return
        power_w = slot.energy_wh * 3600.0 / slot.observed_s
        if power_w < MIN_SAMPLE_POWER_W:
            return
        if (
            slot.capped
            and slot.min_commanded_w is not None
            and power_w >= slot.min_commanded_w * CAPPED_SHARE
        ):
            return
        self._add(ChargeRateSample(slot.start, power_w, slot.temperature_c), now)

    def _add(self, sample: ChargeRateSample, now: datetime) -> None:
        """Store *sample* and drop the band's oldest and stale samples."""
        index = band_index(sample.temperature_c)
        kept = [*self._recent(index, now), sample]
        self.samples[index] = kept[-MAX_SAMPLES:]
        self._dirty = True

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def as_dict(self) -> dict[str, Any]:
        """Return the samples as a JSON-serialisable dict."""
        return {
            "version": STORAGE_VERSION,
            "samples": [
                _sample_dict(sample)
                for index in sorted(self.samples)
                for sample in self.samples[index]
            ],
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Replace the samples with the valid ones in *data*.

        A file of another schema version is not read.
        """
        self.samples = {}
        self._slot = None
        self._dirty = False
        if data.get("version") != STORAGE_VERSION:
            return
        raw_samples = data.get("samples")
        if not isinstance(raw_samples, list):
            return
        parsed = [s for s in map(_parse_sample, raw_samples) if s is not None]
        for sample in sorted(parsed, key=lambda s: s.at):
            index = band_index(sample.temperature_c)
            self.samples.setdefault(index, []).append(sample)
        for index, band in self.samples.items():
            self.samples[index] = band[-MAX_SAMPLES:]

    async def load_history(self) -> None:
        """Restore the samples from disk; a missing file is not an error."""
        if not self.history_file:
            return
        await async_load_history(Path(self.history_file), self.restore)

    async def save_history(self) -> bool:
        """Persist the samples.  Return ``True`` when written."""
        if not self.history_file:
            return False
        written = await asyncio.to_thread(
            write_json_history_file, Path(self.history_file), self.as_dict()
        )
        if written:
            self._dirty = False
        return written
