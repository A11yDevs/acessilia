"""Multi-provider fusion adapter binding ``ToolboxConfig`` and logging to SDK/docstruct.

Dual-provider structure extraction runs through
:func:`acessilia_sdk.operations.fusion.extract_dual_payloads` and pure payload
fusion / page routing through :mod:`docstruct.fusion.payload` (#612, ADR-0002,
ADR-0017). The core owns ``ToolboxConfig`` client lifecycle and operational
logging.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AsyncExitStack
from dataclasses import asdict, dataclass
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.toolbox_bootstrap_facts import BOOTSTRAP_FACTS_KEY
from acessilia_core.manifest.toolbox_fusion_candidate import (
    FusionCandidateBindingError,
    FusionCandidateResult,
    digest as _candidate_digest,
    fusion_candidate_payload,
    verify_fusion_candidate,
)
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.operations.fusion import DualFusionUnavailable, extract_dual_payloads
from acessilia_sdk.toolbox import ToolboxContractViolation
from acessilia_sdk.toolbox.clients import ToolboxStructureClient
from docstruct.fusion.payload import (
    fuse_extraction_payloads as _docstruct_fuse_extraction_payloads,
    route_pages as _docstruct_route_pages,
)
from docstruct.policy import FusionPolicy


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
    policy: FusionPolicy | None = None,
    primary_provider: str | None = None,
    artifact_id: str | None = None,
) -> dict[str, Any]:
    """Extract with the primary + secondary providers and merge the results.

    Delegates the dual-provider extraction to
    :func:`acessilia_sdk.operations.fusion.extract_dual_payloads` and fuses the
    two payloads locally with :func:`fuse_extraction_payloads` (the SDK's
    ``extract_dual_fused`` is a deprecated alias over the Toolbox candidate and
    cannot take a local ``FusionPolicy``, #1136), keeping
    ``ToolboxConfig`` client construction/teardown and operational logs in the
    core.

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
    return fuse_extraction_payloads(
        extraction.primary,
        extraction.secondary,
        primary_provider=extraction.primary_provider,
        secondary_provider=extraction.secondary_provider,
        policy=policy,
    )


def fuse_extraction_payloads(
    primary_res: dict[str, Any],
    secondary_res: dict[str, Any],
    *,
    primary_provider: str,
    secondary_provider: str,
    policy: FusionPolicy | None = None,
) -> dict[str, Any]:
    """Fuse two already-extracted payloads via ``docstruct.fusion.payload`` and log stats."""
    fused = _docstruct_fuse_extraction_payloads(
        primary_res,
        secondary_res,
        primary_provider=primary_provider,
        secondary_provider=secondary_provider,
        policy=policy,
    )
    elements = (fused.get("document") or {}).get("elements") or []
    logger.info(
        "Fusion done: {} final blocks, decisions: {}",
        len(elements),
        fused.get("fusion_stats") or {},
    )
    return fused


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


#: The one strategy name the published contract supports (PR #266). Core never
#: chooses or sees an individual ``FusionPolicy`` field.
DEFAULT_FUSION_CANDIDATE_STRATEGY = "default"


def fusion_policy_dict(policy: FusionPolicy | None) -> dict:
    """The JSON-ready policy the reuse record stores (ADR-0016, #544)."""
    return asdict(policy or FusionPolicy())


@dataclass(frozen=True)
class FusionCandidateInvocation:
    """The two already-extracted sources a candidate may be requested for.

    ``primary_res``/``secondary_res`` are the providers' extraction envelopes
    (``{"document": {"pages": ..., "elements": ...}}``), the same values the
    local fusion reads. The invocation carries no Core logical identity: a
    future authorized Toolbox binding decides its own document/context identity.
    """

    primary_res: dict[str, Any]
    secondary_res: dict[str, Any]
    primary_provider: str
    secondary_provider: str
    mode: str = "dual"
    strategy: str = DEFAULT_FUSION_CANDIDATE_STRATEGY


@dataclass(frozen=True)
class FusionCandidateExchange:
    """A request Core sent and the result it retained, over a trusted channel.

    The producer supplies the exact request and result; ``trusted_result_digest``
    is the caller's independently retained :func:`fingerprint_bytes` of
    ``result``, never a digest read from the result itself. In this preparatory
    slice no production producer exists; tests inject one.
    """

    request: Mapping[str, Any]
    result: bytes | str | Mapping[str, Any]
    trusted_result_digest: str | None = None


#: Produces a Toolbox ``fusion-candidate@1`` exchange for two extractions, or
#: ``None`` when the deployment has no such binding. No REST capability is
#: registered yet; production leaves this unset and keeps the local fallback.
FusionCandidateProvider = Callable[[FusionCandidateInvocation], FusionCandidateExchange | None]


def _structure(document: dict[str, Any]) -> dict[str, Any]:
    return {"pages": document.get("pages") or [], "elements": document.get("elements") or []}


def _check_invocation_strategy(
    request: Mapping[str, Any], invocation: FusionCandidateInvocation
) -> None:
    """Refuse an exchange answering a different strategy than was invoked."""
    context = request.get("context") if isinstance(request, Mapping) else None
    strategy = context.get("strategy") if isinstance(context, Mapping) else None
    if strategy != invocation.strategy:
        raise FusionCandidateBindingError(
            "The fusion candidate request strategy does not match the invocation."
        )


def _check_invocation_sources(
    candidate: FusionCandidateResult, invocation: FusionCandidateInvocation
) -> None:
    """Refuse a result the producer did not build from these exact sources."""
    if candidate.mode != invocation.mode:
        raise FusionCandidateBindingError(
            "The fusion candidate's mode does not match the invocation."
        )
    primary = _structure(invocation.primary_res.get("document") or {})
    expected = {
        "provider": invocation.primary_provider,
        "digest": _candidate_digest(primary),
    }
    actual = {
        "provider": candidate.sources.primary.provider,
        "digest": candidate.sources.primary.digest,
    }
    if actual != expected:
        raise FusionCandidateBindingError(
            "The fusion candidate does not describe the primary extraction it was requested for."
        )
    if candidate.mode == "mono":
        if candidate.sources.secondary is not None:
            raise FusionCandidateBindingError("A mono candidate names a secondary source.")
        return
    secondary = _structure(invocation.secondary_res.get("document") or {})
    expected_secondary = {
        "provider": invocation.secondary_provider,
        "digest": _candidate_digest(secondary),
    }
    actual_secondary = (
        None
        if candidate.sources.secondary is None
        else {
            "provider": candidate.sources.secondary.provider,
            "digest": candidate.sources.secondary.digest,
        }
    )
    if actual_secondary != expected_secondary:
        raise FusionCandidateBindingError(
            "The fusion candidate does not describe the secondary extraction it was requested for."
        )


def consume_fusion_candidate(
    exchange: FusionCandidateExchange, invocation: FusionCandidateInvocation
) -> FusionCandidateResult:
    """Verify a Toolbox candidate and bind it to ``invocation``'s sources.

    This consumes the published ``fusion-candidate@1`` result; it never calls
    ``fuse_extraction_payloads`` and never applies the candidate to a manifest.
    A missing, corrupt or incompatible result raises the contract's typed
    failure, which the caller must not turn into a local fusion fallback.
    """
    candidate = verify_fusion_candidate(
        exchange.result,
        request=exchange.request,
        trusted_result_digest=exchange.trusted_result_digest,
    )
    _check_invocation_strategy(exchange.request, invocation)
    _check_invocation_sources(candidate, invocation)
    return candidate


def fusion_payload_from_candidate(candidate: FusionCandidateResult) -> dict[str, Any]:
    """The verified candidate in the shape the Core fusion consumers read."""
    payload = fusion_candidate_payload(candidate)
    elements = (payload.get("document") or {}).get("elements") or []
    logger.info(
        "Fusion candidate: {} blocks, contract status {}, decisions: {}",
        len(elements),
        candidate.candidate.status,
        payload.get("fusion_stats") or {},
    )
    return payload
