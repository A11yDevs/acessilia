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
  read as "no checkpoint", and neither is an ``incompatible`` decision: the
  loop propagates the error under either policy (``causal_checkpoint``), and
  the service's recovery checks only the phases of the profile it resumes
  (``job_checkpoint.resumable``), so an untrusted causal phase never blocks a
  2.4 resumption.
- **Isolation.** One store per job: the job's checkpoints are keyed by the
  job, not by the document. Writes are checked optimistically: the envelope
  carries a generation, and a ``save`` whose previous generation is not the
  one this store last loaded or saved raises
  :class:`CausalCheckpointConflict`, so two runs of the same job never
  interleave their writes unnoticed. A store saves or removes only after it
  has loaded, so a new store never overwrites a checkpoint it has not seen.
  The check reads before it writes; the
  file store has no compare-and-swap, so two writers racing within that
  window are not detected. The service runs a job in one worker at a time
  (one in-process queue); a deployment with several workers on one data
  directory needs a lock per job before it runs the causal profile.
- **Phase and rollback.** The checkpoint lives only in ``causal``; a job that
  rolls back to the 2.4 profile (ADR-0037) removes it (:meth:`remove`), under
  the same generation check, and the service's sweep of a terminal job
  removes every phase. The service's ``remove`` is best effort, so the store
  checks that the phase is gone and raises when it stays. A checkpoint that
  cannot be trusted has no generation to check: only an operator's
  ``remove(force=True)`` drops it, outside the isolation guarantee.
- **Write cost.** Every save writes the whole observed manifest and history
  (before each call, after each step and round, at the end), and first reads
  the stored envelope back (the generation check), which the file store
  parses and hashes whole. The store counts the saves and, with ``measure``,
  the bytes it wrote and read (``saves``, ``bytes_written``, ``bytes_read``),
  for the measurement on long documents (#1010, #1055) that decides whether a
  delta or a compacted history is needed. Measuring serializes each envelope
  once more, so it is off by default.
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
    """The causal phase holds something this adapter did not write, or the store cannot do what it was asked."""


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
        self.bytes_read = 0

    def _envelope(self) -> dict[str, Any] | None:
        stored = self.checkpoints.load(PHASE_CAUSAL)
        if stored is None:
            return None
        generation, writer = stored.get("generation"), stored.get("writer")
        if (stored.get("envelope") != ENVELOPE or not isinstance(stored.get("checkpoint"), dict)
                or not isinstance(generation, int) or isinstance(generation, bool) or generation < 1
                or not isinstance(writer, str) or not writer):
            raise CausalCheckpointStoreError(
                f"job {self.checkpoints.job_id}: the {PHASE_CAUSAL} phase is not a causal checkpoint envelope"
            )
        if self.measure:
            self.bytes_read += _size(stored)
        return stored

    def _current(self, action: str) -> int:
        """The stored generation, when it is still the one this store last loaded or saved."""
        if self.generation is None:
            raise CausalCheckpointStoreError(
                f"job {self.checkpoints.job_id}: load the causal checkpoint before you {action} it"
            )
        stored = self._envelope()
        current = 0 if stored is None else stored["generation"]
        if current != self.generation:
            raise CausalCheckpointConflict(
                f"job {self.checkpoints.job_id}: the causal checkpoint is at generation {current} "
                f"(written by {stored['writer'] if stored else 'nobody'}), not {self.generation}: "
                "another run of this job saved or removed it"
            )
        return current

    def load(self) -> Mapping[str, Any] | None:
        """The saved checkpoint, or ``None`` when the job has none; raises when it cannot be trusted."""
        stored = self._envelope()
        self.generation = 0 if stored is None else stored["generation"]
        return None if stored is None else stored["checkpoint"]

    def save(self, payload: dict[str, Any]) -> None:
        """Replace the checkpoint, unless another run saved it since this store last saw it."""
        generation = self._current("save") + 1
        envelope = {"envelope": ENVELOPE, "generation": generation, "writer": self.writer, "checkpoint": payload}
        self.checkpoints.save(PHASE_CAUSAL, envelope)
        self.generation = generation
        self.saves += 1
        if self.measure:
            self.bytes_written += _size(envelope)

    def remove(self, *, force: bool = False) -> None:
        """Drop the causal checkpoint (a rollback to the 2.4 profile); raises when it stays.

        Unless another run saved it since this store last saw it. ``force``
        drops it unchecked, even when it cannot be trusted: an operator's
        action, outside the isolation guarantee.
        """
        if not force:
            self._current("remove")
        self.checkpoints.remove(PHASE_CAUSAL)
        try:
            stays = self.checkpoints.load(PHASE_CAUSAL) is not None
        except Exception:  # noqa: BLE001 - an untrusted payload that stays is still there
            stays = True
        if stays:
            raise CausalCheckpointStoreError(f"job {self.checkpoints.job_id}: the causal checkpoint was not removed")
        self.generation = 0


def _size(envelope: Mapping[str, Any]) -> int:
    return len(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
