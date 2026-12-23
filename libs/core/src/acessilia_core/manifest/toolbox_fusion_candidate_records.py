"""Persistence and producer orchestration for the F1b fusion candidate.

Kept separate from :mod:`acessilia_core.manifest.toolbox_extractor` so the
extractor stays within the module-size limit and the candidate evidence has one
cohesive home. Nothing here adopts a candidate, registers a transport or fuses:
the Toolbox is the only producer (#804).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from acessilia_core.config import FusionConfig, ToolboxConfig
from acessilia_core.hashing import file_sha256
from acessilia_core.manifest.toolbox_fusion_candidate import (
    CONTRACT,
    canonical_json,
    fingerprint_bytes,
    fusion_candidate_evidence,
)
from acessilia_core.manifest.toolbox_fusion_candidate_exchange import (
    FusionCandidateInvocation,
    consume_fusion_candidate,
    fusion_payload_from_candidate,
)
from acessilia_core.run_identity import fusion_reuse_identity
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

#: Who built the payload of a reuse record. A record without a producer was
#: written by the local fusion the Core no longer has, and is never reused.
TOOLBOX_PRODUCER = "toolbox-fusion-candidate"


class FusionEvidenceNotStored(ToolboxRecoveryRequired):
    """A verified fusion candidate, or evidence of its use, was not written.

    The Toolbox's answer is good and only the local evidence is missing, so
    this is neither a provider failure nor a reason to extract again or to use
    another method: the run suspends with its journal, checkpoints and input
    kept (#1254).
    """

    def __init__(self) -> None:
        super().__init__("fusion_evidence_not_stored")


@contextmanager
def storing_fusion_evidence() -> Iterator[None]:
    """Turn a failed local write into :class:`FusionEvidenceNotStored`."""
    try:
        yield
    except OSError as exc:
        raise FusionEvidenceNotStored from exc


def candidate_result_bytes(result: bytes | str | dict[str, Any]) -> bytes:
    if isinstance(result, bytes):
        return result
    if isinstance(result, str):
        return result.encode("utf-8")
    return canonical_json(result).encode("utf-8")


def persist_fusion_candidate(
    source_path: Path,
    exchange: Any,
    candidate: Any,
    *,
    data_dir: Path,
) -> dict:
    """Keep the verified Toolbox candidate and the request it answers.

    The record is evidence for a later authorized consumption; writing it does
    not adopt the candidate. The raw result text is kept so the handler can
    recheck the retained digest without recomputing fusion (PR #266's warm
    path).

    Raises:
        FusionEvidenceNotStored: The record could not be written.
    """
    result_bytes = candidate_result_bytes(exchange.result)
    evidence = fusion_candidate_evidence(candidate)
    content = canonical_json({
        "contract": CONTRACT,
        "source_sha256": file_sha256(source_path),
        "request": dict(exchange.request),
        "result_json": result_bytes.decode("utf-8"),
        "result_sha256": fingerprint_bytes(result_bytes),
        "evidence": evidence,
    }).encode("utf-8")
    digest = hashlib.sha256(content).hexdigest()
    path = data_dir / "artifacts" / "fusion" / f"candidate-{digest[:16]}.json"
    with storing_fusion_evidence():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return {
        "path": str(path),
        "sha256": digest,
        "result_sha256": fingerprint_bytes(result_bytes),
        "evidence": evidence,
    }


def persist_fusion_reuse(
    source_path: Path,
    payload: dict,
    *,
    data_dir: Path,
    identity: dict,
    candidate: dict,
) -> dict:
    """Store a fused extraction for the dual-provider fusion handler to reuse.

    ``identity`` is the run's :func:`~acessilia_core.run_identity.fusion_reuse_identity`:
    the record keeps it as the provenance of the payload (the fusion options,
    the deployment and providers, the strategy version), and the handler
    reuses the payload only for a run with the same identity (#544).

    ``candidate`` is the :func:`persist_fusion_candidate` reference of the
    Toolbox candidate the payload came from.

    Raises:
        FusionEvidenceNotStored: The record could not be written.
    """
    record: dict[str, Any] = {
        "source_sha256": file_sha256(source_path),
        "identity": identity,
        "payload": payload,
        "producer": TOOLBOX_PRODUCER,
        "candidate": candidate,
    }
    content = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(content).hexdigest()
    path = data_dir / "artifacts" / "fusion" / f"inputs-{digest}.json"
    with storing_fusion_evidence():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return {"path": str(path), "sha256": digest}


def produce_dual_fusion(
    primary_result: dict[str, Any],
    secondary_result: dict[str, Any],
    *,
    source_path: Path,
    primary_provider: str,
    secondary_provider: str,
    fusion_config: FusionConfig,
    toolbox_config: ToolboxConfig,
    data_dir: Path,
    fusion_candidate_provider: Any,
    candidate_exchange: Any = None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The fused payload, its reuse record and the retained candidate's claim.

    Nothing here adopts the candidate: bootstrap keeps the primary/routed
    result authoritative. ``candidate_exchange`` is the exchange an async
    caller already acquired under its own deadline (#1123); without it,
    ``fusion_candidate_provider`` is called once.

    The candidate and its reuse record are one unit: if either cannot be
    written, :class:`FusionEvidenceNotStored` ends the extraction before any
    manifest names a candidate that the planned step could not adopt.
    """
    invocation = FusionCandidateInvocation(
        primary_res=primary_result,
        secondary_res=secondary_result,
        primary_provider=primary_provider,
        secondary_provider=secondary_provider,
    )
    exchange = candidate_exchange or fusion_candidate_provider(invocation)
    candidate = consume_fusion_candidate(exchange, invocation)
    fusion = fusion_payload_from_candidate(candidate)
    record = persist_fusion_candidate(
        source_path, exchange, candidate, data_dir=data_dir
    )
    reuse = persist_fusion_reuse(
        source_path,
        fusion,
        data_dir=data_dir,
        identity=fusion_reuse_identity(fusion_config, toolbox_config),
        candidate=record,
    )
    return fusion, reuse, {**fusion_candidate_evidence(candidate), "record": record}
