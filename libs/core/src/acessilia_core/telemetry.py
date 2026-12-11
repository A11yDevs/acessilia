"""Structured performance records of a run ([#370], phase 0).

A job's phases are recorded as one JSON object per log line, written through
the log sink the service already has (:mod:`acessilia_core.logger`). That is
the phase-0 decision: a ``/metrics`` endpoint is a new public surface and
needs an ADR first. Production code only emits; it keeps no counters, exposes
no API and returns nothing useful. The analysis lives outside the service, in
``scripts/performance_baseline.py``, which reads the records back and prints
the baseline table.

Every record starts with ``event``:

| ``event`` | Emitted by | Fields beyond ``event`` |
|---|---|---|
| ``stage`` | ``backend/service.py`` and ``backend/api/worker.py``, around a phase of a job | ``stage``, ``duration_ms``, ``outcome`` and the phase's own fields |
| ``queue`` | ``backend/services/queue_service.py`` | ``phase``, ``task_id``, ``source``, ``depth``, ``active`` and ``wait_ms`` or ``run_ms`` |
| ``cache`` | ``backend/services/cache.py`` | ``phase``, ``layer``, ``lookup_ms`` or ``store_ms``, ``bytes``, ``outcome`` |
| ``provider`` | ``backend/services/model_calls.py`` | ``phase``, ``capability``, ``provider``, ``duration_ms``, ``queue_wait_ms``, ``outcome`` |

The job vocabulary is ``task_id``, ``stage``, ``page_count``, ``bytes``,
``provider``, ``cache_hit`` and ``duration_ms``. A field that is unknown at
the point of the record is omitted rather than reported as a guess.

Records are emitted at ``DEBUG``: the daily file sink keeps ``DEBUG`` always
(``setup_logger``), so a baseline is measured from the file without raising
the level of what an operator sees on stderr. The records carry no document
text, no prompt and no path: a baseline is published by identifier and hash,
never by content.

[#370]: https://github.com/A11yDevs/acessilia/issues/370
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from pathlib import Path
from types import TracebackType
from typing import Any, Literal

from acessilia_core.logger import logger

#: The record key that names the event.
EVENT_KEY = "event"
#: Longest string kept in a record; a provider error reaches the log whole
#: elsewhere, and a performance line stays bounded.
MAX_FIELD_CHARS = 200


def _value(value: Any) -> Any:
    """A JSON-safe form of ``value``; ``None`` when it has no JSON form."""
    if value is None:
        return None
    if isinstance(value, bool) or isinstance(value, int):
        return value
    if isinstance(value, float):
        return round(value, 3) if math.isfinite(value) else None
    if isinstance(value, str):
        return value if len(value) <= MAX_FIELD_CHARS else value[: MAX_FIELD_CHARS - 3] + "..."
    return str(value)[:MAX_FIELD_CHARS]


def record(event: str, /, **fields: Any) -> None:
    """Write one record; a field that is ``None`` is left out.

    Instrumentation never fails a job, so this swallows its own errors instead
    of raising into the phase it measures.
    """
    try:
        payload: dict[str, Any] = {EVENT_KEY: event}
        for name, value in fields.items():
            converted = _value(value)
            if converted is not None:
                payload[name] = converted
        logger.debug(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    except Exception:  # pragma: no cover - a record must never fail the job
        return


def elapsed_ms(started_at: float) -> float:
    """Milliseconds since a ``time.perf_counter()`` reading, rounded."""
    return round((time.perf_counter() - started_at) * 1000.0, 3)


def _outcome(error_type: type[BaseException] | None, error: BaseException | None) -> str:
    if error_type is None:
        return "ok"
    if isinstance(error, asyncio.CancelledError):
        return "cancelled"
    return "error"


class Span:
    """One phase of a job, recorded as a ``stage`` record when it ends.

    ``fields`` are recorded with the phase: what a baseline has to slice by
    (``task_id``, ``provider``, ``bytes``) is known when the phase starts.
    :meth:`finish` records a phase whose results are only known at the end
    (``page_count``); :meth:`annotate` adds a field discovered during it.
    """

    def __init__(self, stage: str, /, **fields: Any) -> None:
        self.stage = stage
        self.fields: dict[str, Any] = dict(fields)
        self._started = time.perf_counter()
        self._duration_ms: float | None = None

    def annotate(self, **fields: Any) -> None:
        """Add fields known once the phase ran; ``None`` values are skipped."""
        self.fields.update(
            {name: value for name, value in fields.items() if value is not None}
        )

    def finish(self, *, outcome: str | None = None, **fields: Any) -> float:
        """Record the phase once and return its duration in milliseconds."""
        if self._duration_ms is not None:
            return self._duration_ms
        self.annotate(**fields)
        self._duration_ms = elapsed_ms(self._started)
        record(
            "stage",
            stage=self.stage,
            duration_ms=self._duration_ms,
            outcome=outcome or "ok",
            **self.fields,
        )
        return self._duration_ms

    def __enter__(self) -> Span:
        return self

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> Literal[False]:
        self.finish(outcome=_outcome(error_type, error))
        return False


def file_bytes(path: Path) -> int | None:
    """The file's size in bytes, or ``None`` when it cannot be read.

    A record reports ``bytes`` through this: a document that disappeared is a
    missing field, never a zero that reads like an empty file.
    """
    try:
        return path.stat().st_size
    except OSError:
        return None


__all__ = [
    "EVENT_KEY",
    "MAX_FIELD_CHARS",
    "Span",
    "elapsed_ms",
    "file_bytes",
    "record",
]
