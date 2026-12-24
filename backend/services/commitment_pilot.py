"""The logical commitment pilot of one job (#1068, ADR-0041).

``LOGICAL_COMMITMENT_PILOT`` (default ``false``) is read **once**, when a job is
created: :func:`new_commitment_scope` gives it an opaque access scope, which the
job's durable record keeps. From then on only the record counts. Turning the
option off does not change an enrolled job, and turning it on enrolls neither an
older job nor a resumed one.

:func:`enroll_job` is the one enrollment point, called once the service knows
whether the job is new or resumed and before its pipeline starts. A job of the
pilot that cannot be enrolled fails or suspends with a reason; it never runs on
the uncommitted path.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from pathlib import Path

from acessilia_core.blocking import run_blocking
from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.planning.commitment import (
    CommitmentStoreUnavailable,
    InheritedLineage,
    JobCommitments,
    LineageOrigin,
    NewSubmission,
)
from acessilia_core.planning.profiles import OBLIGATIONS_PROFILE
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired
from backend.agents.state_manager import state_manager
from backend.config.settings import settings
from backend.services import job_checkpoint, job_store
from backend.services.identified_recognition import JobIdentifiedRecognitions
from backend.services.logical_commitment import SqliteLogicalCommitments


@dataclass(frozen=True)
class PilotPorts:
    """What the run of an enrolled job receives besides the ordinary ports."""

    commitments: JobCommitments
    recognitions: JobIdentifiedRecognitions


def new_commitment_scope() -> str | None:
    """The access scope of a job being created, ``None`` when the option is off.

    Random and opaque: never derived from the token, the e-mail or the file name.
    """
    return secrets.token_hex(16) if settings.logical_commitment_pilot else None


def _file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


async def enroll_job(
    task_id: str, scope: str | None, file_path: Path, toolbox: ToolboxConfig, *,
    planning_profile: str, dry_run: bool, resumed: bool,
) -> PilotPorts | None:
    """Enroll the job its record says is of the pilot; ``None`` for any other job.

    A new job is a submission of its own, and only after the Toolbox confirms
    that it accepts durable submissions, so a refusal leaves nothing written. A
    resumed job inherits its own lineage, which compares the scope and the
    digest of the file as it is now.

    ``planning_profile`` is the one the pipeline runs with now. Settings check it
    only while the option is on, and a job outlives the option: another profile
    has stages that write a formula's LaTeX without a commitment, so the job
    suspends before any of them. It suspends under ``dry_run`` for the same
    reason: the plan would only be simulated, and the job would end as done with
    no formula recognized.
    """
    if scope is None:
        return None
    if planning_profile != OBLIGATIONS_PROFILE.key:
        logger.warning(
            "Job {}: a pilot job needs PDDL_PLANNING_PROFILE={}, not {}; suspending",
            task_id, OBLIGATIONS_PROFILE.key, planning_profile,
        )
        raise ToolboxRecoveryRequired("commitment_planning_profile")
    if dry_run:
        logger.warning(
            "Job {}: a pilot job needs PDDL_EXECUTE_DRY_RUN=false; suspending", task_id
        )
        raise ToolboxRecoveryRequired("commitment_dry_run")
    def cancelled() -> bool:
        return state_manager.foi_cancelada(task_id)

    recognitions = JobIdentifiedRecognitions(task_id, toolbox, cancelled=cancelled)
    digest = await run_blocking(_file_sha256, file_path)
    origin: LineageOrigin
    if resumed:
        origin = InheritedLineage(source_task_id=task_id, document_sha256=digest, access_scope=scope)
    else:
        await recognitions.confirm_supported()
        origin = NewSubmission(document_sha256=digest, access_scope=scope)
    store = SqliteLogicalCommitments(cancelled=cancelled)
    try:
        await run_blocking(store.enroll, task_id, origin)
    except CommitmentStoreUnavailable as exc:
        raise ToolboxRecoveryRequired("commitment_store_unavailable") from exc
    return PilotPorts(JobCommitments(task_id, store), recognitions)


def collect_commitments() -> None:
    """The periodic sweep: retire expired lineages, then drop the pointers of
    jobs proven gone. It creates no table and frees no Toolbox capacity (DO-03)."""
    store = SqliteLogicalCommitments()
    result = store.collect_expired()
    forgotten = sum(store.forget_job(task_id) for task_id in store.retired_jobs() if _job_is_gone(task_id))
    if result.lineages_retired or result.markers_removed or forgotten:
        logger.debug(
            "Logical commitments collected: lineages={}, markers={}, jobs={}",
            result.lineages_retired, result.markers_removed, forgotten,
        )


def _job_is_gone(task_id: str) -> bool:
    """Neither a record nor a checkpoint is left; an error counts as existing."""
    try:
        return (
            job_store.load_record(task_id) is None
            and job_checkpoint.inspect_resumability(task_id) == "absent"
        )
    except Exception as exc:  # noqa: BLE001 - unknown is never proof of absence
        logger.warning("Job {}: could not prove that it is gone: {}", task_id, exc)
        return False


__all__ = [
    "PilotPorts",
    "collect_commitments",
    "enroll_job",
    "new_commitment_scope",
]
