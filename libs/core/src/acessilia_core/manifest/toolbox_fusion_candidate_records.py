"""Persistence and producer orchestration for the F1b fusion candidate.

Kept separate from :mod:`acessilia_core.manifest.toolbox_extractor` so the
extractor stays within the module-size limit and the candidate evidence has one
cohesive home. Nothing here adopts a candidate, registers a transport or fuses:
the Toolbox is the only producer (#804).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from acessilia_core.config import FusionConfig, ToolboxConfig
from acessilia_core.hashing import file_sha256
from acessilia_core.logger import logger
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

#: Who built the payload of a reuse record. A record without a producer was
#: written by the local fusion the Core no longer has, and is never reused.
TOOLBOX_PRODUCER = "toolbox-fusion-candidate"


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
    path). A write failure leaves the extraction without a candidate record,
    and the planned fusion step then asks for a new candidate.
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
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    except OSError:
        logger.warning("Could not persist fusion evidence; extraction will need to run again")
        return {}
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
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    """The fused payload, its reuse record and the retained candidate's claim.

    Nothing here adopts the candidate: bootstrap keeps the primary/routed
    result authoritative. ``candidate_exchange`` is the exchange an async
    caller already acquired under its own deadline (#1123); without it,
    ``fusion_candidate_provider`` is called once.

    A candidate that was verified but could not be written still gives this
    run its evidence, but no claim and no reuse record: a manifest must not
    record a candidate it cannot later verify. The planned fusion step then
    asks the Toolbox again.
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
    if not record:
        return fusion, {}, None
    reuse = persist_fusion_reuse(
        source_path,
        fusion,
        data_dir=data_dir,
        identity=fusion_reuse_identity(fusion_config, toolbox_config),
        candidate=record,
    )
    return fusion, reuse, {**fusion_candidate_evidence(candidate), "record": record}
