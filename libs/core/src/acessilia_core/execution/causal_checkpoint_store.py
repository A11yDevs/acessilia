"""The causal loop's checkpoint store on a job's checkpoints (#934 PR 3c-3b, #1040).

``execution.causal_checkpoint`` defines what a causal checkpoint holds and
how a job reuses it, behind a port (``CausalCheckpointStore``). This module
is the adapter the runtime wiring plugs in: it keeps the checkpoint in the
job's own checkpoints (``ports.JobCheckpoints``), in the ``causal`` phase,
which neither the 2.4 run nor its recovery reads. The gates of #1040:

- **Atomicity.** ``JobCheckpoints.save`` replaces a phase atomically (the
  service's files: a temporary file, ``fsync``, then ``os.replace``), so a
  process that stops mid-write leaves the previous checkpoint, never a
  partial one. That is atomic replacement, not durability: the service does
  not ``fsync`` the directory after the rename, so a power loss may keep
  the previous checkpoint, and a killed process may leave an orphan
  temporary file. The checkpoint's content digest still detects a partial or
  corrupted payload.
- **Failures are errors.** A checkpoint that exists but cannot be trusted
  raises :class:`CausalCheckpointStoreError` on ``load``, with the error of
  ``JobCheckpoints.load`` as its cause, and so does an envelope
  this adapter did not write; a failed ``save`` raises too. Neither is ever
  read as "no checkpoint", and neither is an ``incompatible`` decision: the
  loop propagates the error under either policy (``causal_checkpoint``), and
  the service's recovery checks only the phases of the profile it resumes
  (``job_checkpoint.resumable``), so an untrusted causal phase never blocks a
  2.4 resumption.
- **Isolation.** One store per job: the job's checkpoints are keyed by the
  job, not by the document. Writes are checked optimistically, and only
  optimistically. The envelope carries a generation and a revision, a random
  token drawn for every write, so a checkpoint removed and written again is
  never taken for the one a store saw before (the ABA case). A ``save`` or
  ``remove`` raises :class:`CausalCheckpointConflict` when the stored
  envelope is not the one this store last loaded or saved, and a store does
  either only after it has loaded. That detects another run's write made
  between two of this store's operations. It does not exclude it: the check
  reads before it writes, and the port has no compare-and-swap, so two
  writers inside that window are not detected. Exclusive execution of a job,
  rollback included, is therefore a gate of the runtime wiring (#1012,
  #934 PR 3c-3c), not something this store provides. Today the service runs
  a job in one worker at a time (one in-process queue); the wiring must keep
  that guarantee, or take a lock per job, for the whole run and its
  rollback.
- **Phase and rollback.** The checkpoint lives only in ``causal``; a job that
  rolls back to the 2.4 profile (ADR-0037) removes it (:meth:`remove`, the
  port's rollback), under the same check, and the service's sweep of a
  terminal job removes every phase. The service's ``remove`` is best effort,
  so the store checks that the phase is gone and raises when it stays. A
  checkpoint that cannot be trusted has no generation to check: only
  ``remove(force=True)`` drops it. ``force`` is on this adapter only, not on
  the port: it is an administrative action, outside the isolation
  guarantee, that an authorized operator takes (#1012), never an automatic
  fallback.
- **Write cost.** Every save writes the whole observed manifest and history
  (before each call, after each step and round, at the end), and first reads
  the stored envelope back (the generation check), which the file store
  parses and hashes whole. The store counts the saves and, with ``measure``,
  an estimate of the bytes it wrote and read (``saves``, ``bytes_written``,
  ``bytes_read``): the size of each envelope serialized compactly, not the
  service's document around it nor physical I/O. That is for the
  measurement on long documents (#1010, #1055) that decides whether a delta
  or a compacted history is needed. Measuring serializes each envelope once
  more, so it is off by default.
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
        #: The revision of that envelope, ``None`` when there was none.
        self.revision: str | None = None
        self.measure = measure
        self.saves = 0
        self.bytes_written = 0
        self.bytes_read = 0

    def _envelope(self) -> dict[str, Any] | None:
        try:
            stored = self.checkpoints.load(PHASE_CAUSAL)
        except (RuntimeError, ValueError) as exc:
            # The service's own error type (an untrusted checkpoint) as this
            # adapter's, with its cause: a caller tells it from a defect
            # without depending on the service (#1063 review). I/O errors
            # (``OSError``) pass through as they are.
            raise CausalCheckpointStoreError(
                f"job {self.checkpoints.job_id}: the {PHASE_CAUSAL} checkpoint cannot be trusted: {exc}"
            ) from exc
        if stored is None:
            return None
        generation = stored.get("generation")
        if (stored.get("envelope") != ENVELOPE or not isinstance(stored.get("checkpoint"), dict)
                or not isinstance(generation, int) or isinstance(generation, bool) or generation < 1
                or not all(isinstance(stored.get(key), str) and stored[key] for key in ("writer", "revision"))):
            raise CausalCheckpointStoreError(
                f"job {self.checkpoints.job_id}: the {PHASE_CAUSAL} phase is not a causal checkpoint envelope"
            )
        if self.measure:
            self.bytes_read += _size(stored)
        return stored

    def _current(self, action: str) -> int:
        """The stored generation, when the envelope is still the one this store last loaded or saved."""
        if self.generation is None:
            raise CausalCheckpointStoreError(
                f"job {self.checkpoints.job_id}: load the causal checkpoint before you {action} it"
            )
        stored = self._envelope()
        current = 0 if stored is None else stored["generation"]
        revision = None if stored is None else stored["revision"]
        if (current, revision) != (self.generation, self.revision):
            raise CausalCheckpointConflict(
                f"job {self.checkpoints.job_id}: the causal checkpoint is at generation {current}, "
                f"revision {revision} (written by {stored['writer'] if stored else 'nobody'}), "
                f"not generation {self.generation}, revision {self.revision}: "
                "another run of this job saved or removed it"
            )
        return current

    def load(self) -> Mapping[str, Any] | None:
        """The saved checkpoint, or ``None`` when the job has none; raises when it cannot be trusted."""
        stored = self._envelope()
        self.generation = 0 if stored is None else stored["generation"]
        self.revision = None if stored is None else stored["revision"]
        return None if stored is None else stored["checkpoint"]

    def save(self, payload: dict[str, Any]) -> None:
        """Replace the checkpoint, unless another run saved it since this store last saw it."""
        generation, revision = self._current("save") + 1, uuid.uuid4().hex
        envelope = {"envelope": ENVELOPE, "generation": generation, "revision": revision, "writer": self.writer,
                    "checkpoint": payload}
        self.checkpoints.save(PHASE_CAUSAL, envelope)
        self.generation, self.revision = generation, revision
        self.saves += 1
        if self.measure:
            self.bytes_written += _size(envelope)

    def remove(self, *, force: bool = False) -> None:
        """Drop the causal checkpoint (a rollback to the 2.4 profile); raises when it stays.

        Unless another run saved it since this store last saw it. ``force``
        drops it unchecked, even when it cannot be trusted: an authorized
        operator's administrative action, outside the isolation guarantee,
        never an automatic fallback.
        """
        if not force:
            self._current("remove")
        self.checkpoints.remove(PHASE_CAUSAL)
        not_removed = f"job {self.checkpoints.job_id}: the causal checkpoint was not removed"
        try:
            stays = self.checkpoints.load(PHASE_CAUSAL)
        except Exception as exc:  # an untrusted payload that stays is still there
            raise CausalCheckpointStoreError(not_removed) from exc
        if stays is not None:
            raise CausalCheckpointStoreError(not_removed)
        self.generation, self.revision = 0, None


def _size(envelope: Mapping[str, Any]) -> int:
    return len(json.dumps(envelope, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
