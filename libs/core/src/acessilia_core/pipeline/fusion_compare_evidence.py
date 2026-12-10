"""The evidence and the decision of one ``document.fusion.compare@1`` operation.

Two records leave the seam, and neither carries document content: the shared
helper's durable decision per atomic unit (option B, :mod:`acessilia_core.
capability_records`) and the method's own operational artifact, which keeps what
the durable record does not -- the providers, the batches, the counts, the retry.
An operation that produced no applicable answer is a method failure that replans
or escalates, never an empty recommendation or a confirmation.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from acessilia_core.capability_records import record_decisions
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import t
from acessilia_core.manifest.models import Artifact, ProcessingManifest
from acessilia_core.pipeline.handlers.common import write_atomic_artifact
from acessilia_core.pipeline.handlers.messages import MSG_COMPARE_FAILED
from acessilia_core.pipeline.toolbox_fusion_compare import CompareOutcome
from acessilia_core.ports import RunPorts


def compare_evidence(
    manifest: ProcessingManifest,
    obligation_id: str,
    outcome: CompareOutcome,
    *,
    state: str,
    applied: dict[str, Any],
    data_dir: Path,
) -> Artifact:
    """Write the operational evidence of one comparison as the method's artifact.

    It carries what the durable record does not: the providers, the batches,
    the counts, the retry and the local decision. ``state`` is canonical. No
    primary or secondary text, no markdown, no OCR.
    """
    payload = {
        "obligation_id": obligation_id,
        **outcome.to_evidence(state=state, applied=applied),
    }
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    scope = hashlib.sha256(
        json.dumps([manifest.manifest_id, obligation_id, outcome.operation]).encode()
    ).hexdigest()
    return write_atomic_artifact(
        content,
        category="fusion-compare",
        scope=scope,
        kind="fusion-compare-evidence",
        suffix="json",
        media_type="application/json",
        data_dir=data_dir,
        id_prefix="fusion-compare",
    )


def decide(
    manifest: ProcessingManifest,
    obligation_id: str,
    outcome: CompareOutcome,
    *,
    applied: str,
    reason: str | None,
    applied_detail: Mapping[str, Any],
    ports: RunPorts | None,
    data_dir: Path,
) -> Artifact:
    """Persist the decision of an operation: the durable record, its marker and the evidence.

    One call does the three things the decision requires: the shared helper's
    durable record per atomic unit (option B), the retryable-failure marker when
    the operation did not produce an applicable answer (RC-1), and the method's
    own operational evidence. A successful operation also clears a marker an
    earlier attempt of the same targets left behind.
    """
    records = None if ports is None else ports.capability_records
    record_decisions(records, outcome.decisions(applied=applied, reason=reason))
    outcome.mark_failure(manifest)
    return compare_evidence(
        manifest,
        obligation_id,
        outcome,
        state=applied,
        applied=dict(applied_detail),
        data_dir=data_dir,
    )


def failure_result(
    manifest: ProcessingManifest,
    obligation_id: str,
    outcome: CompareOutcome,
    *,
    ports: RunPorts | None = None,
    data_dir: Path,
) -> MethodResult:
    """The method result of a comparison that produced no applicable answer.

    It is a failure, never an empty recommendation or a confirmation: the
    executor replans or escalates the obligation to review. The durable record
    keeps the canonical state and the pages whose answer is missing, the marker
    keeps the run out of the cache (RC-1), and the evidence artifact keeps the
    operational detail. Shared by the four consumers so the policy cannot drift.
    """
    failure = outcome.failure
    assert failure is not None
    artifact = decide(
        manifest,
        obligation_id,
        outcome,
        applied=failure.applied,
        reason=failure.error_type or None,
        applied_detail={},
        ports=ports,
        data_dir=data_dir,
    )
    return MethodResult(
        success=False,
        validated=False,
        message=t(MSG_COMPARE_FAILED).format(
            operation=outcome.operation,
            error_type=failure.error_type,
            error=failure.reason,
        ),
        artifacts=[artifact],
    )


__all__ = ["compare_evidence", "decide", "failure_result"]
