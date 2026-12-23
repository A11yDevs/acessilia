"""Multi-provider fusion adapter binding ``ToolboxConfig`` and logging to the SDK.

Dual-provider structure extraction runs through
:func:`acessilia_sdk.operations.fusion.extract_dual_payloads` and the fusion
through the Toolbox's ``document.fusion.candidate@1`` (#804): the Core never
fuses two extractions itself. Page routing still runs through
:mod:`docstruct.fusion.payload` (#612, ADR-0002, ADR-0017). The core owns
``ToolboxConfig`` client lifecycle and operational logging.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.toolbox_bootstrap_facts import BOOTSTRAP_FACTS_KEY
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
from acessilia_core.ports import RemoteOperations
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.operations.fusion import DualFusionUnavailable, extract_dual_payloads
from acessilia_sdk.toolbox import ToolboxContractViolation
from acessilia_sdk.toolbox.clients import ToolboxStructureClient
from docstruct.fusion.payload import route_pages as _docstruct_route_pages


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
    :func:`acessilia_sdk.operations.fusion.extract_dual_payloads` and the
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
    re-upload -- the SDK only falls back when it receives ``file_path``
    (#1202), the same contract the single extraction keeps in
    ``toolbox_extractor_fallback``. Without an artifact id there is nothing to
    reference, so the call is refused before any client is built, like the
    extractor's own verified-pilot check.
    """
    if toolbox.verify_authority and artifact_id is None:
        raise ToolboxContractViolation(
            "The verified pilot requires an artifact id; direct file submission is unsupported"
        )
    primary = primary_provider or toolbox.providers["toolbox_provider"]
    secondary = secondary_provider
    # The SDK re-sends the source on artifact-not-found whenever it has one;
    # under verification the stored artifact is the only accepted input.
    source = None if toolbox.verify_authority else file_path

    async with AsyncExitStack() as stack:
        primary_client = _structure_client(primary, toolbox)
        stack.push_async_callback(primary_client.close)
        secondary_client = _structure_client(secondary, toolbox)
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


def apply_page_routes(
    primary_res: dict[str, Any],
    secondary_res: dict[str, Any],
    page_evidence: list[dict[str, Any]],
    *,
    secondary_provider: str,
) -> tuple[dict[str, Any], dict[int, list[dict[str, Any]]]]:
    """Put the secondary provider's page where the deterministic router prefers it.

    Delegates pure routing to :func:`docstruct.fusion.payload.route_pages` and
    logs routed and missing secondary pages in the core. ``docstruct`` never
    mutates ``page_evidence``; this core wrapper adopts the returned annotated
    copy so the caller's fusion evidence stays in sync (#633). The entries
    themselves are replaced by copies, so an entry reference captured before
    this call will not observe the annotation.
    """
    result = _docstruct_route_pages(
        primary_res,
        secondary_res,
        page_evidence,
        secondary_provider=secondary_provider,
    )
    # docstruct is pure and returns the annotated copy; the core adopts it for
    # the caller, which keeps ``fusion["fusion_evidence"]["pages"]`` in sync.
    page_evidence[:] = result.page_evidence
    if result.missing_pages:
        logger.warning(
            "Fusion: {} has no elements on pages {} the router sent to it; "
            "they stay with the primary provider",
            secondary_provider,
            list(result.missing_pages),
        )
    if result.routed_pages:
        logger.info(
            "Fusion: {} pages taken from {} by the deterministic router: {}",
            len(result.routed_pages),
            secondary_provider,
            list(result.routed_pages),
        )
    payload = result.payload
    if result.replaced and BOOTSTRAP_FACTS_KEY in payload:
        # A replaced page no longer carries the primary provider's elements,
        # so bootstrap_facts computed on those elements can't describe the
        # routed payload (#804 F1a, RV-01); drop them rather than let Core
        # correlate a stale fact against a document it does not describe.
        payload = {k: v for k, v in payload.items() if k != BOOTSTRAP_FACTS_KEY}
    return payload, result.replaced
