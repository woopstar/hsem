"""Rebuild a :class:`PlannerInput` from an HSEM diagnostics dump (issue #1037).

``utils/diagnostics.py::planner_input_to_dict`` serialises the planner input
with ``asdict()``, nulling only ``solar_corrector`` (a runtime object its own
docstring records as "not needed to reproduce planner logic offline").  The
inverse is ``utils/planner_input_codec.py``, which the on-device settings
replay shares (issue #1530); this module wraps it for diagnostics payloads, so
a real production cycle can be replayed against the current code.

Everything the shim could not map is reported on :class:`ReplayReport` rather
than dropped quietly, because a replay that silently loses an input produces
numbers that look real and are not.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from custom_components.hsem.models.planner_input import PlannerInput
from custom_components.hsem.utils.planner_input_codec import (
    DATETIME_FIELDS,
    planner_input_from_json,
)

__all__ = [
    "BACKTEST_SOLVER_TIME_LIMIT_S",
    "DATETIME_FIELDS",
    "ReplayReport",
    "iter_dumps",
    "load_dump",
    "load_planner_input",
    "planner_input_from_dict",
]


@dataclass
class ReplayReport:
    """What the shim had to drop, default, or fail to parse.

    A dump is only a faithful replay when :attr:`is_faithful` is ``True``.
    Fields the dump carries but the current ``PlannerInput`` no longer defines
    (or vice versa) are recorded rather than ignored.

    Attributes:
        dropped: Keys present in the dump but absent from ``PlannerInput``.
        missing: ``PlannerInput`` fields the dump did not carry (left at their
            dataclass defaults).
        dropped_nested: Per nested list, keys dropped from each element.
        malformed_datetimes: Datetime fields whose value was neither ``None``
            nor a parseable ISO-8601 string, mapped to the raw value.  Left at
            ``None`` on the rebuilt input.
        source_version: ``hsem_version`` recorded in the dump.
        dump_timestamp: When the dump was taken.
    """

    dropped: list[str]
    missing: list[str]
    dropped_nested: dict[str, list[str]]
    malformed_datetimes: dict[str, str]
    source_version: str
    dump_timestamp: str

    @property
    def is_faithful(self) -> bool:
        """Return ``True`` when every dump field mapped onto a current field."""
        return not (
            self.dropped
            or self.missing
            or self.dropped_nested
            or self.malformed_datetimes
        )

    def describe(self) -> str:
        """Render a one-paragraph human summary of the replay fidelity.

        Returns:
            A multi-line string naming the source version and anything the
            shim could not map.
        """
        lines = [
            f"hsem_version={self.source_version} dumped={self.dump_timestamp}",
            f"faithful={self.is_faithful}",
        ]
        if self.dropped:
            lines.append(f"  dropped (dump has, PlannerInput lacks): {self.dropped}")
        if self.missing:
            lines.append(f"  missing (defaulted): {self.missing}")
        if self.dropped_nested:
            lines.append(f"  dropped nested keys: {self.dropped_nested}")
        if self.malformed_datetimes:
            lines.append(f"  unparseable datetimes: {self.malformed_datetimes}")
        return "\n".join(lines)


#: Solver time limit for replays.  Production caps HiGHS at 2 s by default and
#: accepts the best feasible solution found by then; a real cycle can take 1.5 s
#: on an idle machine, so on a busy one the same input yields a worse,
#: time-limited plan.  One real cycle scored 143.61 under a 0.6 s limit against
#: 110.12 solved properly, and failed an invariant for no reason in the
#: planner's logic.  A backtest asks what the planner *decides*, not how fast
#: the solver is (the MILP perf test covers speed), so replays set
#: ``PlannerInput.planner_solver_time_limit_s`` to this (issue #1309).
BACKTEST_SOLVER_TIME_LIMIT_S = 60.0


def planner_input_from_dict(
    dump: dict[str, Any],
    *,
    solver_time_limit_s: float | None = BACKTEST_SOLVER_TIME_LIMIT_S,
) -> tuple[PlannerInput, ReplayReport]:
    """Rebuild the planner input recorded in one diagnostics payload.

    Args:
        dump: A diagnostics payload — the ``hsem.export_diagnostics`` service
            response, or the ``data`` section of an HA diagnostics download.
        solver_time_limit_s: MILP solver time limit for the replay; ``None``
            keeps the recorded value.  Defaults to the generous
            :data:`BACKTEST_SOLVER_TIME_LIMIT_S`, so a replay is not cut
            short by a busy machine.

    Returns:
        The rebuilt :class:`PlannerInput` and a :class:`ReplayReport`
        describing anything the shim could not map.

    Raises:
        KeyError: If the payload carries no ``planner_input`` section.
    """
    decoded = planner_input_from_json(
        dump["planner_input"], solver_time_limit_s=solver_time_limit_s
    )
    report = ReplayReport(
        dropped=list(decoded.dropped),
        missing=list(decoded.missing),
        dropped_nested=dict(decoded.dropped_nested or {}),
        malformed_datetimes=dict(decoded.malformed_datetimes or {}),
        source_version=str(dump.get("hsem_version", "unknown")),
        dump_timestamp=str(dump.get("dump_timestamp", "unknown")),
    )
    return decoded.planner_input, report


def load_dump(path: str | Path) -> dict[str, Any]:
    """Read a diagnostics JSON file and unwrap it to the HSEM payload.

    Accepts both shapes HSEM produces: the ``hsem.export_diagnostics`` service
    response, and the HA diagnostics download that nests the same payload
    under a top-level ``data`` key.

    Args:
        path: Path to the JSON file.

    Returns:
        The HSEM payload dict, carrying ``planner_input`` at its top level.
    """
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    payload = raw.get("data", raw)
    return dict(payload)


def _decode_line(
    source: Path, number: int, text: str, *, final: bool
) -> dict[str, Any] | None:
    """Decode one append-log line, tolerating only a truncated final line.

    Args:
        source: The corpus file, for error messages.
        number: 1-based line number, for error messages.
        text: The stripped line, known to start with ``{``.
        final: Whether this is the last dump line in the file.

    Returns:
        The unwrapped payload, or ``None`` for a truncated final line.

    Raises:
        ValueError: If a line other than the last fails to parse.  A corrupt
            dump in the middle of a corpus is data loss worth stopping for, not
            something to skip quietly.
    """
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as err:
        if final:
            # Copying a file Home Assistant is still appending to catches the
            # last write half-flushed.  That is expected, not corruption.
            return None
        raise ValueError(
            f"{source}:{number}: corrupt dump in the middle of the corpus "
            f"({err.msg} at column {err.colno})"
        ) from err
    return dict(raw.get("data", raw))


def iter_dumps(path: str | Path) -> Iterator[dict[str, Any]]:
    """Yield every diagnostics payload in a corpus file.

    Two shapes are supported, because collection produces both:

    * ``.json`` — one cycle per file, as downloaded from HA diagnostics or
      returned by the ``hsem.export_diagnostics`` service.
    * ``.jsonl`` — one cycle per line, as written by an HA automation appending
      each cycle through the ``file`` notify platform.

    That platform writes a header when it creates the file —
    ``Home Assistant notifications (Log started: …)`` and a rule of dashes — so
    lines that are not JSON objects are skipped, as are blank lines.  A
    truncated *last* line is skipped too: copying a file Home Assistant is still
    appending to routinely catches the final write half-flushed.  A corrupt
    line anywhere else raises, because that is lost data.

    Args:
        path: Path to the corpus file.

    Yields:
        Each HSEM payload, already unwrapped to carry ``planner_input`` at its
        top level.

    Raises:
        ValueError: If a ``.jsonl`` line other than the last is corrupt.
    """
    source = Path(path)
    if source.suffix != ".jsonl":
        yield load_dump(source)
        return
    with source.open(encoding="utf-8") as handle:
        # One line of lookahead: only the final dump line may be truncated.
        pending: tuple[int, str] | None = None
        for number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped.startswith("{"):
                continue
            if pending is not None:
                decoded = _decode_line(source, *pending, final=False)
                if decoded is not None:
                    yield decoded
            pending = (number, stripped)
        if pending is not None:
            decoded = _decode_line(source, *pending, final=True)
            if decoded is not None:
                yield decoded


def load_planner_input(path: str | Path) -> tuple[PlannerInput, ReplayReport]:
    """Load a diagnostics dump and rebuild the planner input it recorded.

    Args:
        path: Path to a diagnostics JSON file — either the HA diagnostics
            download (wrapped in a top-level ``data`` key) or the
            ``hsem.export_diagnostics`` service response.

    Only the first cycle of a multi-cycle ``.jsonl`` file is read; use
    :func:`iter_dumps` to walk all of them.

    Returns:
        The rebuilt :class:`PlannerInput` and a :class:`ReplayReport`
        describing anything the shim could not map.

    Raises:
        KeyError: If the file carries no ``planner_input`` section.
    """
    return planner_input_from_dict(next(iter_dumps(path)))
