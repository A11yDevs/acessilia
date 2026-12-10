"""The service state a run reaches, as the core's ``RunPorts`` (ADR-0016, step 4)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from acessilia_core.ports import RunOutcome, RunPorts
from backend.config.settings import settings
from backend.services import job_store
from backend.services.cache import ContentCache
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


class JobCapabilityRecords:
    """The core's ``CapabilityRecords`` port for one job, on ``history.db``.

    Option B (#1130/#1135): the compact record of what the Core did with a
    capability answer, a child of the job's attempt row. A job without an
    attempt has nowhere to attach it, and the write is skipped.
    """

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id

    def record(self, decision: Mapping[str, Any]) -> None:
        """Store one decision; the store validates the canonical state."""
        job_store.save_capability_record(self.job_id, decision)


def service_run_ports(
    task_id: str | None = None, *, outcome: RunOutcome | None = None
) -> RunPorts:
    """The ports of a run the service hosts: the region cache on its file
    cache and, inside a job (``task_id``), that job's checkpoints and
    registry of remote operations. A run without a job (the pipeline
    scripts) has neither.

    ``outcome`` is the attempt's mutable result record (#944); a run without
    one gets a fresh object that nobody reads.
    """
    return RunPorts(
        region_cache=ContentCache(),
        checkpoints=FileJobCheckpoints(task_id, checkpoint_options()) if task_id else None,
        operations=JobOperations(task_id) if task_id else None,
        outcome=outcome or RunOutcome(),
        admission=model_call_metrics,
        capability_records=JobCapabilityRecords(task_id) if task_id else None,
    )


__all__ = ["JobCapabilityRecords", "checkpoint_options", "service_run_ports"]
