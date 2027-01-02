"""The decision and the telemetry of one ``document.fusion.compare@1`` operation.

Two records leave the seam, and neither carries document content, but they do
not say the same thing (#1130 AR-02, spec §6):

- **the decision** is the shared helper's durable row per atomic unit, written
  through :class:`acessilia_core.ports.CapabilityRecords`. It is the **single
  applied-state authority**: capability, operation, scope, input digest, the
  canonical state and its reason code.
- **the telemetry** is this module's artifact: the providers, the batches, the
  byte counts, the retry and the consumer's own detail (pages, counts, whether
  the VLM failed). It deliberately records **no state and no recommendation**, so
  it can never disagree with the table.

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


def compare_telemetry(
    manifest: ProcessingManifest,
    obligation_id: str,
    outcome: CompareOutcome,
    *,
    detail: Mapping[str, Any],
    data_dir: Path,
) -> Artifact:
    """Write the operational telemetry of one comparison as the method's artifact.

    It carries the providers, the batches, the counts and the retry, and no
    decision: the capability table holds the applied state (#1130 AR-02). No
    primary or secondary text, no markdown, no OCR.
    """
    payload = {
        "obligation_id": obligation_id,
        **outcome.to_telemetry(detail=detail),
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
    detail: Mapping[str, Any],
    ports: RunPorts | None,
    data_dir: Path,
) -> Artifact:
    """Persist one operation's decision and its telemetry, and mark a retryable failure.

    The decision goes to the shared helper's durable row per atomic unit, the
    single applied-state authority; the telemetry goes to the artifact, without
    the state; and a failed operation leaves the retryable marker RC-1 needs. A
    successful operation also clears a marker an earlier attempt of the same
    targets left behind.
    """
    record_compare_decision(manifest, outcome, applied=applied, reason=reason, ports=ports)
    return compare_telemetry(
        manifest, obligation_id, outcome, detail=detail, data_dir=data_dir
    )


def record_compare_decision(
    manifest: ProcessingManifest,
    outcome: CompareOutcome,
    *,
    applied: str,
    reason: str | None,
    ports: RunPorts | None,
) -> None:
    """Record the applied state and update the manifest's retry marker."""
    records = None if ports is None else ports.capability_records
    record_decisions(records, outcome.decisions(applied=applied, reason=reason))
    outcome.mark_failure(manifest)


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
        detail={},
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


__all__ = ["compare_telemetry", "decide", "failure_result", "record_compare_decision"]
