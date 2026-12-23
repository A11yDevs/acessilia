"""The service state a run reaches, as the core's ``RunPorts`` (ADR-0016, step 4)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from acessilia_core.ports import RunOutcome, RunPorts
from backend.config.settings import settings
from backend.services import job_store
from backend.services.cache import ContentCache
from backend.services.commitment_pilot import PilotPorts
from backend.services.job_checkpoint import FileJobCheckpoints
from backend.services.model_call_metrics import model_call_metrics
from backend.services.operation_registry import JobOperations


def checkpoint_options() -> dict[str, dict[str, str]]:
    """The service's processing options a job's checkpoints depend on (#549):
    the revision of the model weights behind the configured provider, which
    the enrichment and the execution use. The orchestrator stamps its own
    planner and dry-run options; the rest are in the run's ``CoreConfig``."""
    revision = {"processing_model_revision": settings.processing_model_revision}
    return {"enrichment": revision, "execution": revision}


@dataclass(frozen=True)
class JobCapabilityRecords:
    """The core's ``CapabilityRecords`` port for one job, on ``history.db``.

    Option B (#1130/#1135): the compact record of what the Core did with a
    capability answer, a child of the attempt row of *this* execution. The
    attempt arrives with the port, so a record can never land on another
    attempt through ``api_jobs.current_attempt_id`` (#1130 AR-01).
    """

    job_id: str
    attempt_id: str

    def record(self, decision: Mapping[str, Any]) -> None:
        """Store one decision under this execution's attempt."""
        job_store.save_capability_record(
            self.job_id, decision, attempt_id=self.attempt_id
        )


def service_run_ports(
    task_id: str | None = None,
    *,
    attempt_id: str | None = None,
    outcome: RunOutcome | None = None,
    pilot: PilotPorts | None = None,
) -> RunPorts:
    """The ports of a run the service hosts: the region cache on its file
    cache and, inside a job (``task_id``), that job's checkpoints and
    registry of remote operations. A run without a job (the pipeline
    scripts) has neither.

    ``outcome`` is the attempt's mutable result record (#944); a run without
    one gets a fresh object that nobody reads.

    ``attempt_id`` is the attempt this execution started, when the service
    persisted one. It is passed, never resolved from the job's current pointer:
    a failed attempt-start leaves that pointer on the preceding attempt, so the
    durable capability records would be attributed to a run that did not make
    them (#1130 AR-01). Without it there is no attempt to attach a record to and
    the port is absent, so the write is omitted rather than misattributed.

    ``pilot`` is what ``enroll_job`` returned, ``None`` for a job outside the
    commitment pilot.
    """
    return RunPorts(
        region_cache=ContentCache(),
        checkpoints=FileJobCheckpoints(task_id, checkpoint_options()) if task_id else None,
        operations=JobOperations(task_id) if task_id else None,
        outcome=outcome or RunOutcome(),
        admission=model_call_metrics,
        capability_records=(
            JobCapabilityRecords(task_id, attempt_id)
            if task_id and attempt_id
            else None
        ),
        identified_recognitions=pilot.recognitions if pilot else None,
        logical_commitments=pilot.commitments if pilot else None,
    )


__all__ = ["JobCapabilityRecords", "checkpoint_options", "service_run_ports"]
