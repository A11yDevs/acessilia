"""The causal loop's checkpoint store on a job's checkpoints (#934 PR 3c-3b, #1040).

``execution.causal_checkpoint`` defines what a causal checkpoint holds and
how a job reuses it, behind a port (``CausalCheckpointStore``). This module
is the adapter the runtime wiring plugs in: it keeps the checkpoint in the
job's own checkpoints (``ports.JobCheckpoints``), in the ``causal`` phase,
which the 2.4 path never reads. The gates of #1040:

- **Atomicity.** ``JobCheckpoints.save`` replaces a phase atomically (the
  service's files: a temporary file, ``fsync``, then ``os.replace``), so a
  crash leaves the previous checkpoint, never a partial one. The checkpoint's
  content digest still detects a partial or corrupted payload.
- **Failures are errors.** A checkpoint that exists but cannot be trusted
  raises on ``load``, as ``JobCheckpoints.load`` does, and so does an envelope
  this adapter did not write; a failed ``save`` raises too. Neither is ever
  read as "no checkpoint".
- **Isolation.** One store per job: the job's checkpoints are keyed by the
  job, not by the document. Writes are checked optimistically: the envelope
  carries a generation, and a ``save`` whose previous generation is not the
  one this store last loaded or saved raises
  :class:`CausalCheckpointConflict`, so two runs of the same job never
  interleave their writes unnoticed. The check reads before it writes; the
  file store has no compare-and-swap, so two writers racing within that
  window are not detected. The service runs a job in one worker at a time
  (one in-process queue); a deployment with several workers on one data
  directory needs a lock per job before it runs the causal profile.
- **Phase and rollback.** The checkpoint lives only in ``causal``; a job that
  rolls back to the 2.4 profile (ADR-0037) removes it (:meth:`remove`), and
  the service's sweep of a terminal job removes every phase.
- **Write cost.** Every save writes the whole observed manifest and history
  (before each call, after each step and round, at the end). The store counts
  the saves and, with ``measure``, the bytes it wrote (``saves``,
  ``bytes_written``), for the measurement on long documents (#1010) that
  decides whether a delta or a compacted history is needed. Measuring
  serializes each envelope once more, so it is off by default.
- **Remote idempotency.** A call interrupted between its handler and its
  journal is counted, recorded as interrupted and planned again; its remote
  side is not reconciled. The pilot's capabilities hold no remote state (a
  crop, a reading, a conversion is recomputed from its input), so such a
  call may run twice, at the cost of the call. A capability with remote state
  must accept the pending call's ``operation_id`` as an idempotency key
  before the loop calls it.
- **Trust.** The content digest detects accidents, not forgery: the
  checkpoint stays in the job's data directory, which only the service
  writes. Checkpoints that cross a trust boundary need a signature or a MAC.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from typing import Any

from acessilia_core.ports import PHASE_CAUSAL, JobCheckpoints

#: The envelope this adapter writes around a causal checkpoint.
ENVELOPE = "causal-checkpoint-envelope@1"


class CausalCheckpointConflict(RuntimeError):
    """Another run of the same job saved the causal checkpoint since this store last saw it."""


class CausalCheckpointStoreError(RuntimeError):
    """The causal phase holds something this adapter did not write."""


class JobCausalCheckpointStore:
    """A ``CausalCheckpointStore`` on one job's checkpoints, in the ``causal`` phase."""

    def __init__(self, checkpoints: JobCheckpoints, *, writer: str | None = None, measure: bool = False) -> None:
        self.checkpoints = checkpoints
        #: Who writes, for the conflict message; one per store.
        self.writer = writer or uuid.uuid4().hex
        #: The generation this store last loaded or saved; ``None`` before either.
        self.generation: int | None = None
        self.measure = measure
        self.saves = 0
        self.bytes_written = 0

    def _envelope(self) -> dict[str, Any] | None:
        stored = self.checkpoints.load(PHASE_CAUSAL)
        if stored is None:
            return None
        generation = stored.get("generation")
        if (stored.get("envelope") != ENVELOPE or not isinstance(stored.get("checkpoint"), dict)
                or not isinstance(generation, int) or isinstance(generation, bool) or generation < 1):
            raise CausalCheckpointStoreError(
                f"job {self.checkpoints.job_id}: the {PHASE_CAUSAL} phase is not a causal checkpoint envelope"
            )
        return stored

    def load(self) -> Mapping[str, Any] | None:
        """The saved checkpoint, or ``None`` when the job has none; raises when it cannot be trusted."""
        stored = self._envelope()
        self.generation = 0 if stored is None else stored["generation"]
        return None if stored is None else stored["checkpoint"]

    def save(self, payload: dict[str, Any]) -> None:
        """Replace the checkpoint, unless another run saved it since this store last saw it."""
        stored = self._envelope()
        current = 0 if stored is None else stored["generation"]
        if self.generation is not None and current != self.generation:
            raise CausalCheckpointConflict(
                f"job {self.checkpoints.job_id}: the causal checkpoint is at generation {current} "
                f"(written by {stored['writer'] if stored else 'nobody'}), not {self.generation}: "
                "another run of this job saved it"
            )
        envelope = {"envelope": ENVELOPE, "generation": current + 1, "writer": self.writer, "checkpoint": payload}
        self.checkpoints.save(PHASE_CAUSAL, envelope)
        self.generation = current + 1
        self.saves += 1
        if self.measure:
            self.bytes_written += len(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))

    def remove(self) -> None:
        """Drop the causal checkpoint (a rollback to the 2.4 profile)."""
        self.checkpoints.remove(PHASE_CAUSAL)
        self.generation = 0
