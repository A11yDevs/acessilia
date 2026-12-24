"""Multi-provider fusion adapter binding ``ToolboxConfig`` and logging to the SDK.

Dual-provider structure extraction runs through
:func:`acessilia_core.pipeline.dual_extraction.extract_dual_payloads` and the fusion
through the Toolbox's ``document.fusion.candidate@1`` (#804): the Core never
fuses two extractions itself, and ``document.structure.arrange@1`` routes the
pages (#804). The core owns ``ToolboxConfig`` client lifecycle and operational
logging.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from acessilia_core.config import ToolboxConfig, check_extraction_provider
from acessilia_core.logger import logger
from acessilia_core.manifest.toolbox_fusion_candidate import fusion_candidate_evidence
from acessilia_core.manifest.toolbox_fusion_candidate_exchange import (
    FusionCandidateInvocation,
    consume_fusion_candidate,
    fusion_payload_from_candidate,
)
from acessilia_core.manifest.toolbox_fusion_candidate_provider import (
    ToolboxFusionCandidateProvider,
)
from acessilia_core.manifest.toolbox_fusion_candidate_records import (
    persist_fusion_candidate,
)
from acessilia_core.pipeline.dual_extraction import (
    DualFusionUnavailable,
    extract_dual_payloads,
)
from acessilia_core.ports import RemoteOperations
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.toolbox import ToolboxContractViolation
from acessilia_sdk.toolbox.clients import ToolboxStructureClient


def _structure_client(provider: str, toolbox: ToolboxConfig) -> ToolboxStructureClient:
    """A structure-extraction client for ``provider``, configured from the run's ``toolbox``."""
    return make_toolbox_client(ToolboxStructureClient, toolbox, provider=provider)


def _log_fusion_events(
    *,
    artifact_id: str | None,
    artifact_fallbacks: tuple[str, ...],
    failures: Mapping[str, Exception],
) -> None:
    for provider in artifact_fallbacks:
        logger.info(
            "Fusion: artifact {} not in the Toolbox; uploading for {}",
            artifact_id,
            provider,
        )
    for provider, exc in failures.items():
        logger.info("Fusion: provider {} failed ({})", provider, type(exc).__name__)


async def extract_fused(
    file_path,
    *,
    language: str = "pt-BR",
    secondary_provider: str,
    toolbox: ToolboxConfig,
    primary_provider: str | None = None,
    artifact_id: str | None = None,
    operations: RemoteOperations | None = None,
    target_id: str = "document",
    data_dir: Path | None = None,
) -> dict[str, Any]:
    """Extract with the primary + secondary providers and fuse in the Toolbox.

    Delegates the dual-provider extraction to
    :func:`acessilia_core.pipeline.dual_extraction.extract_dual_payloads` and the
    fusion to ``document.fusion.candidate@1``, keeping ``ToolboxConfig`` client
    construction/teardown and operational logs in the core. There is no local
    fusion behind the capability (#804): its failure propagates typed.

    The candidate call is journaled in ``operations`` under a slot of its own
    for ``target_id`` (the obligation) and the request's content, so the same
    request is one operation however often the step runs. A fused payload
    carries ``fusion_candidate``: the verified candidate's evidence and, with
    ``data_dir``, its retained record; a record that cannot be written raises
    :class:`~acessilia_core.manifest.toolbox_fusion_candidate_records.FusionEvidenceNotStored`.

    Fallback: if one provider reports a Toolbox error, returns the other result
    and logs which provider failed. If both fail, logs both errors and raises
    :class:`~acessilia_sdk.toolbox.errors.ToolboxProviderUnavailable`.
    Unexpected errors propagate unchanged.

    Verified pilot: with ``toolbox.verify_authority`` the source file is never
    sent. The extraction has to reference the artifact the structure extractor
    stored, and a missing artifact becomes a provider error instead of a
    re-upload -- the extraction only falls back when it receives ``file_path``
    (#1202), the same contract the single extraction keeps in
    ``toolbox_extractor_fallback``. Without an artifact id there is nothing to
    reference, so the call is refused before any client is built, like the
    extractor's own verified-pilot check.

    Both providers have to be in ``config.EXTRACTION_PROVIDERS`` (#1262), like
    those of the extraction before the plan: another one raises ``ValueError``
    before any client is built.
    """
    if toolbox.verify_authority and artifact_id is None:
        raise ToolboxContractViolation(
            "The verified pilot requires an artifact id; direct file submission is unsupported"
        )
    primary = primary_provider or toolbox.providers["toolbox_provider"]
    check_extraction_provider("toolbox.providers['toolbox_provider']", primary)
    check_extraction_provider("fusion.secondary_provider", secondary_provider)
    # The extraction re-sends the source on artifact-not-found whenever it has one;
    # under verification the stored artifact is the only accepted input.
    source = None if toolbox.verify_authority else file_path

    async with AsyncExitStack() as stack:
        primary_client = _structure_client(primary, toolbox)
        stack.push_async_callback(primary_client.close)
        secondary_client = _structure_client(secondary_provider, toolbox)
        stack.push_async_callback(secondary_client.close)
        try:
            extraction = await extract_dual_payloads(
                primary_client,
                secondary_client,
                source,
                artifact_id=artifact_id,
                language=language,
                use_remote_cache=toolbox.use_remote_cache,
            )
        except DualFusionUnavailable as exc:
            _log_fusion_events(
                artifact_id=artifact_id,
                artifact_fallbacks=exc.artifact_fallbacks,
                failures=exc.failures,
            )
            raise

    _log_fusion_events(
        artifact_id=artifact_id,
        artifact_fallbacks=extraction.artifact_fallbacks,
        failures=extraction.failures,
    )
    if extraction.primary is None or extraction.secondary is None:
        surviving = extraction.secondary if extraction.primary is None else extraction.primary
        assert surviving is not None
        return surviving
    return await _fuse_in_toolbox(
        FusionCandidateInvocation(
            primary_res=extraction.primary,
            secondary_res=extraction.secondary,
            primary_provider=extraction.primary_provider,
            secondary_provider=extraction.secondary_provider,
        ),
        source_path=Path(file_path),
        toolbox=toolbox,
        operations=operations,
        target_id=target_id,
        data_dir=data_dir,
    )


async def _fuse_in_toolbox(
    invocation: FusionCandidateInvocation,
    *,
    source_path: Path,
    toolbox: ToolboxConfig,
    operations: RemoteOperations | None,
    target_id: str,
    data_dir: Path | None,
) -> dict[str, Any]:
    """The verified candidate for two fresh extractions, with its evidence."""
    exchange = await ToolboxFusionCandidateProvider(
        toolbox, operations, target_id=target_id
    ).fetch(invocation)
    candidate = consume_fusion_candidate(exchange, invocation)
    record = (
        persist_fusion_candidate(source_path, exchange, candidate, data_dir=data_dir)
        if data_dir is not None
        else None
    )
    return {
        **fusion_payload_from_candidate(candidate),
        "fusion_candidate": {
            "evidence": fusion_candidate_evidence(candidate),
            "record": record,
        },
    }


