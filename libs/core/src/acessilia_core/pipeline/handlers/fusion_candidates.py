"""Consumption and adoption evidence for the F1b fusion candidate.

The planned dual-provider fusion handler reads the candidate the bootstrap
extractor retained, verifies it without recomputing fusion, and records a
distinct adoption artifact. Kept apart from the handler module so the handler
stays within the module-size limit and the candidate/adoption distinction has
one cohesive home.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from acessilia_core.manifest.models import Artifact, ProcessingManifest
from acessilia_core.manifest.toolbox_fusion_candidate import (
    FusionCandidateBindingError,
    fingerprint_bytes,
    fusion_candidate_evidence,
    verify_fusion_candidate,
)
from acessilia_core.manifest.toolbox_fusion_candidate_records import TOOLBOX_PRODUCER
from acessilia_core.pipeline.handlers.common import write_atomic_artifact


@dataclass(frozen=True)
class FusionPayloadSource:
    """A payload and the Toolbox candidate it came from.

    ``candidate`` holds the candidate evidence and its retained record for the
    adoption artifact; it is ``None`` when only one provider answered and there
    was nothing to fuse.
    """

    payload: dict[str, Any]
    candidate: dict[str, Any] | None = None


def candidate_expected(manifest: ProcessingManifest) -> bool:
    return "fusion_candidate" in (manifest.extractor.configuration or {})


def reusable_fusion_record(manifest: ProcessingManifest) -> dict | None:
    """The retained fusion record, or ``None`` when this run never had one.

    A manifest that records a Toolbox candidate but no usable record is a
    broken linkage, not permission to fuse again: the typed failure is kept for
    the caller (MG-07). A manifest without a recorded candidate keeps the
    historic ``None`` (run again) behavior.
    """
    ref = manifest.extractor.configuration.get("fusion_reuse") or {}
    expected_candidate = candidate_expected(manifest)
    if not ref:
        if expected_candidate:
            raise FusionCandidateBindingError(
                "The manifest records a fusion candidate but no reusable fusion record"
            )
        return None
    try:
        content = Path(ref["path"]).read_bytes()
    except (OSError, KeyError, TypeError):
        if expected_candidate:
            raise FusionCandidateBindingError(
                "The reusable fusion record is unavailable or unreadable"
            ) from None
        return None
    if hashlib.sha256(content).hexdigest() != ref["sha256"]:
        if expected_candidate:
            raise FusionCandidateBindingError(
                "The reusable fusion record does not match its digest"
            )
        return None
    try:
        record = json.loads(content)
    except ValueError:
        if expected_candidate:
            raise FusionCandidateBindingError(
                "The reusable fusion record is unavailable or unreadable"
            ) from None
        return None
    if not isinstance(record, dict) or record.get("source_sha256") != manifest.source.sha256:
        if expected_candidate:
            raise FusionCandidateBindingError(
                "The reusable fusion record does not describe this source"
            )
        return None
    return record


def read_candidate_record(ref: Any) -> dict[str, Any]:
    if not isinstance(ref, dict) or not ref.get("path") or not ref.get("sha256"):
        raise FusionCandidateBindingError(
            "The fusion candidate record reference is incomplete"
        )
    try:
        raw = Path(ref["path"]).read_bytes()
    except OSError:
        raise FusionCandidateBindingError(
            "The fusion candidate record is unavailable"
        ) from None
    if hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        raise FusionCandidateBindingError(
            "The fusion candidate record does not match its digest"
        )
    try:
        data = json.loads(raw)
    except ValueError:
        raise FusionCandidateBindingError(
            "The fusion candidate record is unreadable"
        ) from None
    if not isinstance(data, dict):
        raise FusionCandidateBindingError("The fusion candidate record is unreadable")
    return data


def verified_candidate_source(
    manifest: ProcessingManifest, record: dict[str, Any]
) -> FusionPayloadSource:
    """Verify a retained Toolbox candidate without recomputing fusion.

    A corrupt, incompatible or stale candidate is refused with the contract's
    typed failure.
    """
    data = read_candidate_record(record.get("candidate"))
    if data.get("source_sha256") != manifest.source.sha256:
        raise FusionCandidateBindingError(
            "The fusion candidate does not describe this source"
        )
    result_json = data.get("result_json")
    result_sha256 = data.get("result_sha256")
    if not isinstance(result_json, str) or not isinstance(result_sha256, str):
        raise FusionCandidateBindingError("The fusion candidate record is incomplete")
    result_bytes = result_json.encode("utf-8")
    if fingerprint_bytes(result_bytes) != result_sha256:
        raise FusionCandidateBindingError(
            "The retained fusion candidate digest mismatch"
        )
    request = data.get("request")
    if not isinstance(request, Mapping):
        raise FusionCandidateBindingError("The fusion candidate request is missing")
    candidate = verify_fusion_candidate(
        result_bytes, request=request, trusted_result_digest=result_sha256
    )
    payload = record.get("payload")
    if not isinstance(payload, dict):
        raise FusionCandidateBindingError("The reusable fusion payload is not an object")
    if (
        candidate.candidate.document != payload.get("document")
        or candidate.candidate.fusion_stats != payload.get("fusion_stats")
        or candidate.candidate.fusion_evidence != payload.get("fusion_evidence")
    ):
        raise FusionCandidateBindingError(
            "The reusable fusion payload does not match the retained candidate"
        )
    evidence = data.get("evidence")
    if evidence != fusion_candidate_evidence(candidate):
        raise FusionCandidateBindingError("The fusion candidate evidence is inconsistent")
    return FusionPayloadSource(
        payload=payload,
        candidate={"evidence": evidence, "record": record.get("candidate")},
    )


def persist_fusion_adoption(
    manifest: ProcessingManifest,
    source: FusionPayloadSource,
    obligation_id: str,
    *,
    payload_artifact: Artifact,
    data_dir: Path,
) -> Artifact:
    """Record which obligation adopted which verified Toolbox candidate.

    This is distinct from the candidate evidence the extractor published: the
    candidate says what the Toolbox produced, the adoption says Core consumed
    it for this obligation and payload. The fusion computation is not repeated;
    only the verified retained candidate is referenced. A candidate without a
    retained record is refused, since nobody could verify the adoption later.
    """
    if not (source.candidate or {}).get("record"):
        raise FusionCandidateBindingError(
            "A fusion candidate without a retained record cannot be adopted"
        )
    content = json.dumps({
        "contract": "fusion-candidate@1",
        "producer": TOOLBOX_PRODUCER,
        "obligation_id": obligation_id,
        "candidate": source.candidate,
        "payload_artifact": payload_artifact.id,
        "payload_sha256": payload_artifact.sha256,
        "adopted": True,
    }, ensure_ascii=False, sort_keys=True).encode("utf-8")
    scope = hashlib.sha256(json.dumps([
        manifest.manifest_id,
        manifest.source.sha256,
        manifest.revision,
        obligation_id,
        "fusion-adoption",
    ]).encode()).hexdigest()
    return write_atomic_artifact(
        content,
        category="fusion",
        scope=scope,
        kind="fusion-adoption",
        suffix="json",
        media_type="application/json",
        data_dir=data_dir,
        id_prefix="fusion-adoption",
    )
