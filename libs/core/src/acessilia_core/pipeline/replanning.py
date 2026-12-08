"""Whether a run plans again: the executor asked for it, or a completed run
left work for the document steps (#640, M4b).

Split from the orchestrator (#1006 review) so the policy the discovery check
needs is recorded before ``reconcile_document_steps`` runs, including for a
legacy plan or execution checkpoint whose manifest predates the field.
"""

from __future__ import annotations

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import ExecutionReport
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
