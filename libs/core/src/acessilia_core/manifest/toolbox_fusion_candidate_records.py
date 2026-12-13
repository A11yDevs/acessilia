"""Persistence and producer orchestration for the F1b fusion candidate.

Kept separate from :mod:`acessilia_core.manifest.toolbox_extractor` so the
extractor stays within the module-size limit and the candidate evidence has one
cohesive home. Nothing here adopts a candidate or registers a transport: when
the injected provider is absent the local producer is the explicit transitional
fallback.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from acessilia_core.config import FusionConfig, ToolboxConfig
from acessilia_core.hashing import file_sha256
from acessilia_core.logger import logger
from acessilia_core.run_identity import fusion_reuse_identity


def candidate_result_bytes(result: bytes | str | dict[str, Any]) -> bytes:
    from acessilia_core.manifest.toolbox_fusion_candidate import canonical_json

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
    path). A write failure leaves the extraction without a candidate record:
    the run then behaves as it did before the candidate seam existed.
    """
    from acessilia_core.manifest.toolbox_fusion_candidate import (
        CONTRACT,
        canonical_json,
        fingerprint_bytes,
        fusion_candidate_evidence,
    )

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
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except OSError:
        logger.warning(
            "Could not persist the fusion candidate; the run will need a new one"
        )
        return {}
    return {
        "path": str(path),
        "sha256": digest,
        "result_sha256": fingerprint_bytes(result_bytes),
        "evidence": evidence,
    }


def persist_fusion_reuse(
    source_path: Path,
    payload: dict,
    policy: dict,
    *,
    data_dir: Path,
    identity: dict,
    candidate: dict | None = None,
    producer: str = "core-local",
) -> dict:
    """Store a fused extraction for the dual-provider fusion handler to reuse.

    ``identity`` is the run's :func:`~acessilia_core.run_identity.fusion_reuse_identity`:
    the record keeps it as the provenance of the payload (the fusion options,
    the deployment and providers, the strategy version), and the handler
    reuses the payload only for a run with the same identity (#544).

    ``candidate`` is the :func:`persist_fusion_candidate` reference when the
    payload came from the Toolbox contract; ``producer`` names which producer
    built it (``"toolbox-fusion-candidate"`` or the transitional
    ``"core-local"``). A local record keeps its historic exact shape; the
    additive fields appear only for the candidate producer.
    """
    record: dict[str, Any] = {
        "source_sha256": file_sha256(source_path),
        "identity": identity,
        "policy": policy,
        "payload": payload,
    }
    if candidate is not None or producer != "core-local":
        record["producer"] = producer
        record["candidate"] = candidate
    content = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
    digest = hashlib.sha256(content).hexdigest()
    path = data_dir / "artifacts" / "fusion" / f"inputs-{digest}.json"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except OSError:
        logger.warning("Could not persist fusion evidence; extraction will need to run again")
        return {}
    return {"path": str(path), "sha256": digest}


#: The caller acquired the candidate already (possibly none) on its own event
#: loop, bounded by the extraction deadline (#1123). The synchronous producer
#: must then not acquire it again -- a second call would repeat the remote work
#: -- while ``None`` still means "acquisition ran and there is no candidate".
CANDIDATE_NOT_ACQUIRED = object()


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
    fusion_policy: Any,
    fusion_policy_record: dict,
    fusion_candidate_provider: Any,
    candidate_exchange: Any = CANDIDATE_NOT_ACQUIRED,
) -> tuple[dict[str, Any], dict[str, Any], Any | None, dict[str, Any] | None]:
    """Build the candidate/payload and its reuse record for one dual run.

    The Toolbox candidate is preferred when the injected seam returns one; the
    local producer is the explicit transitional fallback otherwise. Neither
    path adopts the candidate: both only return payload and evidence for the
    caller, and bootstrap keeps the primary/routed result authoritative.

    ``candidate_exchange`` is the already-acquired exchange from an async
    caller: when given (even ``None``), ``fusion_candidate_provider`` is not
    called, so the remote acquisition happens once, under the caller's
    deadline (#1123).
    """
    from acessilia_core.pipeline.fusion import (
        FusionCandidateInvocation,
        consume_fusion_candidate,
        fuse_extraction_payloads,
        fusion_payload_from_candidate,
    )

    invocation = FusionCandidateInvocation(
        primary_res=primary_result,
        secondary_res=secondary_result,
        primary_provider=primary_provider,
        secondary_provider=secondary_provider,
    )
    if candidate_exchange is CANDIDATE_NOT_ACQUIRED:
        exchange = (
            fusion_candidate_provider(invocation)
            if fusion_candidate_provider is not None
            else None
        )
    else:
        exchange = candidate_exchange
    candidate = None
    candidate_ref: dict[str, Any] | None = None
    if exchange is not None:
        candidate = consume_fusion_candidate(exchange, invocation)
        candidate_ref = persist_fusion_candidate(
            source_path, exchange, candidate, data_dir=data_dir
        )
        if not candidate_ref:
            # The candidate was verified but could not be retained. Use the
            # explicit local producer rather than leave a manifest that
            # records a candidate it cannot later verify.
            candidate = None
    identity = fusion_reuse_identity(fusion_config, toolbox_config)
    if candidate is not None:
        fusion = fusion_payload_from_candidate(candidate)
        reuse = persist_fusion_reuse(
            source_path,
            fusion,
            fusion_policy_record,
            data_dir=data_dir,
            identity=identity,
            candidate=candidate_ref,
            producer="toolbox-fusion-candidate",
        )
        return fusion, reuse, candidate, candidate_ref
    # Transitional producer: no public Toolbox fusion capability exists yet, so
    # the local composition remains the only real path.
    fusion = fuse_extraction_payloads(
        primary_result,
        secondary_result,
        primary_provider=primary_provider,
        secondary_provider=secondary_provider,
        policy=fusion_policy,
    )
    reuse = persist_fusion_reuse(
        source_path,
        fusion,
        fusion_policy_record,
        data_dir=data_dir,
        identity=identity,
        producer="core-local",
    )
    return fusion, reuse, None, None
