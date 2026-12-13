"""Whether a run plans again: the executor asked for it, or a completed run
left work for the document steps (#640, M4b).

Split from the orchestrator (#1006 review) so the policy the discovery check
needs is recorded before ``reconcile_document_steps`` runs, including for a
legacy plan or execution checkpoint whose manifest predates the field.
"""

from __future__ import annotations

from collections.abc import Iterable

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import ExecutionReport
from acessilia_core.logger import logger
from acessilia_core.manifest.inline_math_policy import record_inline_math_policy
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.manifest.retired import RetiredAuditCallback
from acessilia_core.pipeline.obligations import _document_work_found


def replan_needed(
    dry_run: bool,
    report: ExecutionReport,
    manifest: ProcessingManifest,
    config: CoreConfig,
    *,
    on_retired: RetiredAuditCallback | None = None,
    phase: str | None = None,
) -> bool:
    """Whether the run plans again. A dry run never replans."""
    if dry_run:
        return False
    record_inline_math_policy(manifest, config.document.inline_math_detection)
    return report.replan_required or _document_work_found(
        manifest, on_retired=on_retired, phase=phase
    )


def log_replan(status: str, kind: str, failure: tuple[int, int], discovery: tuple[int, int]) -> None:
    """Record a replan and the count of its budget against the limit."""
    used, limit = failure if kind == "failure" else discovery
    logger.info(
        "PDDL: replanning after {} ({}: {}/{})",
        status, "failure" if kind == "failure" else "changed obligations", used, limit,
    )


def log_replan_stop(
    cause: str | None,
    failure: tuple[int, int],
    discovery: tuple[int, int],
    deferred: Iterable[str],
) -> None:
    """Record why the replan loop stopped, with each budget's count and limit
    (#640 PL-04). Nothing to record when it stopped because the run needed no
    replan. The open goals keep their ``deferred_reason`` for the delivery
    check."""
    if cause is None:
        return
    logger.warning(
        "PDDL: replanning stopped ({}); failure replans {}/{}, discovery replans {}/{}, deferred {}",
        cause, *failure, *discovery, sorted(deferred),
    )
