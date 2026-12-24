"""The exchange behind a ``fusion-candidate@1`` answer (#804 F1b).

What the Core asked for (:class:`FusionCandidateInvocation`), what it sent and
got back (:class:`FusionCandidateExchange`), and the verification that binds
the two before anything reads the candidate. No transport, no persistence and
no adoption here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from acessilia_core.logger import logger
from acessilia_core.manifest.toolbox_fusion_candidate import (
    FusionCandidateBindingError,
    FusionCandidateResult,
    digest as _candidate_digest,
    fusion_candidate_payload,
    verify_fusion_candidate,
)

#: The one strategy name the published contract supports (PR #266). Core never
#: chooses or sees an individual ``FusionPolicy`` field.
DEFAULT_FUSION_CANDIDATE_STRATEGY = "default"


@dataclass(frozen=True)
class FusionCandidateInvocation:
    """The two already-extracted sources a candidate may be requested for.

    ``primary_res``/``secondary_res`` are the providers' extraction envelopes
    (``{"document": {"pages": ..., "elements": ...}}``). The invocation carries
    no Core logical identity: the provider derives the request's document and
    context identity from the two sources.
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
    ``result``, never a digest read from the result itself.
    """

    request: Mapping[str, Any]
    result: bytes | str | Mapping[str, Any]
    trusted_result_digest: str | None = None


#: Produces a Toolbox ``fusion-candidate@1`` exchange for two extractions, or
#: raises. There is no "no candidate" answer: nothing else fuses (#804).
FusionCandidateProvider = Callable[[FusionCandidateInvocation], FusionCandidateExchange]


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

    This consumes the published ``fusion-candidate@1`` result; it never applies
    the candidate to a manifest. A missing, corrupt or incompatible result
    raises the contract's typed failure.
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
