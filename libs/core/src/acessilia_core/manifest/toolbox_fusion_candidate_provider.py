"""Production ``FusionCandidateProvider``: the Toolbox ``document.fusion.candidate@1``
capability (#804 F1b, C-01, issue #1117).

This is the real cross-process binding :mod:`acessilia_core.manifest.toolbox_fusion_candidate`'s
module docstring described as missing: :func:`make_toolbox_fusion_candidate_provider`
builds a :data:`~acessilia_core.pipeline.fusion.FusionCandidateProvider` that sends
the two already-extracted sources to the published capability and returns the
exchange for :func:`~acessilia_core.pipeline.fusion.consume_fusion_candidate` to
verify. It never adopts the candidate itself: the caller (``ToolboxManifestExtractor``)
decides whether and when to retain or adopt it, same as any other injected provider.

The call is a journaled remote operation like the extraction calls (#1124):
its slot, sealed request fingerprint and authority binding come from
:func:`acessilia_core.ports.remote_operation`, so the SDK sends the ADR-0019
correlation headers, F9 automatic recovery reads a retained outcome instead of
admitting the call again, and ``verify_authority`` (ADR-0041) applies when the
run enables it.

``document_id``/``revision`` are opaque, content-addressed strings: this
preparatory seam has no Core logical identity to offer them (per
``FusionCandidateInvocation``'s own docstring), so both are derived from the
request's own sources rather than from a manifest or run id. Their values do
not affect verification, which rebinds strictly to the retained request object
(``consume_fusion_candidate``); they only need to be stable, non-empty strings.

A Toolbox transport or client construction/configuration failure (timeout,
unavailable instance, invalid client config, contract violation, cancellation)
propagates with its original exception type, unconverted:
:func:`~acessilia_core.manifest.toolbox_fusion_candidate_records.produce_dual_fusion`
catches nothing from this seam, and any provider failure while enabled stays
terminal, never a silent local fallback (#804 MG-07; confirmed by
``test_provider_error_does_not_fall_back_to_local_fusion`` and
``test_cancellation_propagates_without_local_fusion``, #1108). A malformed
envelope -- the one failure genuinely internal to this module, not the
transport -- is reported as
:class:`~acessilia_core.manifest.toolbox_fusion_candidate.FusionCandidateError`,
which is just as terminal here: nothing in this seam ever returns ``None``
after a failed attempt, since ``None`` is reserved for "no provider injected
with ``FusionConfig.candidate_enabled=False``" (absent/disabled).

Since #1123 the provider has two forms. :meth:`ToolboxFusionCandidateProvider.fetch`
awaits the request on the caller's loop, so the extraction-wide deadline and a
cancellation interrupt the HTTP wait instead of being blocked by it;
:meth:`ToolboxFusionCandidateProvider.__call__` keeps the synchronous
``FusionCandidateProvider`` protocol for direct callers by bridging through
:func:`~acessilia_sdk.runtime.run_sync`.
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from typing import Any

from acessilia_core.config import FusionConfig, ToolboxConfig
from acessilia_core.deadline import within
from acessilia_core.manifest.toolbox_fusion_candidate import (
    CONTRACT,
    FusionCandidateBindingError,
    FusionCandidateError,
    canonical_json,
    digest,
    fingerprint_bytes,
)
from acessilia_core.pipeline.fusion import (
    FusionCandidateExchange,
    FusionCandidateInvocation,
    FusionCandidateProvider,
)
from acessilia_core.ports import (
    CallOperationSlot,
    RemoteOperations,
    operation_fingerprint,
    remote_operation,
)
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxFusionCandidateClient

#: The only revision this preparatory seam requests; it carries no meaning
#: beyond "stable, non-empty string" (see module docstring).
_REVISION = "1"

#: The capability id the SDK client and the operation journal name.
_CAPABILITY = "document.fusion.candidate"

#: The journal slot of the one candidate call per extraction (ADR-0019). Fixed,
#: not per-request: a retry or a resumed job must find the row the original
#: attempt reserved, and one extraction makes at most one candidate call.
_CANDIDATE_OPERATION_SLOT = CallOperationSlot("fusion_candidate")


def _source(result: dict[str, Any]) -> dict[str, Any]:
    document = result.get("document") or {}
    return {"pages": document.get("pages") or [], "elements": document.get("elements") or []}


def _build_request(invocation: FusionCandidateInvocation) -> dict[str, Any]:
    """The wire request ``verify_fusion_candidate`` will later re-parse and rebind."""
    primary = {"provider": invocation.primary_provider, "structure": _source(invocation.primary_res)}
    secondary = (
        {"provider": invocation.secondary_provider, "structure": _source(invocation.secondary_res)}
        if invocation.mode == "dual"
        else None
    )
    input_digest = digest({"primary": primary, "secondary": secondary})
    return {
        "contract": CONTRACT,
        "context": {
            # Content-addressed, not a Core logical identity (module docstring).
            "document_id": input_digest,
            "revision": _REVISION,
            "mode": invocation.mode,
            "strategy": invocation.strategy,
            "input_digest": input_digest,
        },
        "primary": primary,
        "secondary": secondary,
    }


async def _fetch_candidate(
    toolbox: ToolboxConfig,
    request: dict[str, Any],
    operations: RemoteOperations | None,
) -> dict[str, Any]:
    client = make_toolbox_client(ToolboxFusionCandidateClient, toolbox)
    try:
        # Sealed before the call from the request's own content digest, so a
        # retry or a resumed job re-derives the same fingerprint and can only
        # reuse the journaled row, never admit a different command under it.
        fingerprint = operation_fingerprint(
            _CAPABILITY,
            input_digest=request["context"]["input_digest"],
            use_remote_cache=toolbox.use_remote_cache,
        )
        # The same correlation every other Toolbox call gets (#1124): the
        # operation id and authority are journaled before submission, the
        # SDK sends the ADR-0019 headers, F9 recovery reads the retained
        # outcome instead of admitting the call again, and the AR-02 authority
        # confirmation runs when the run opted into it.
        with remote_operation(
            operations,
            _CANDIDATE_OPERATION_SLOT,
            authority=getattr(client, "authority_id", None),
            capability=_CAPABILITY,
            request_fingerprint=fingerprint,
            verify_authority=toolbox.verify_authority,
        ):
            return await client.candidate(
                request, use_remote_cache=toolbox.use_remote_cache
            )
    finally:
        await client.close()


def _check_envelope_versions(envelope: dict[str, Any], document: dict[str, Any]) -> None:
    """Refuse an answer whose provenance and binding name different versions.

    Only what both sides declare is compared: the reader still validates the
    binding itself, and an envelope without provenance is not refused here.
    """
    provenance = envelope.get("provenance")
    binding = document.get("binding")
    reported = provenance.get("model_versions") if isinstance(provenance, dict) else None
    bound = binding.get("versions") if isinstance(binding, dict) else None
    if not isinstance(reported, dict) or not isinstance(bound, dict):
        return
    for name in ("composition", "docstruct"):
        if name in reported and name in bound and reported[name] != bound[name]:
            raise FusionCandidateBindingError(
                f"The fusion candidate's {name} version disagrees with the answer's provenance."
            )


def _exchange(request: dict[str, Any], envelope: Any) -> FusionCandidateExchange:
    """The verified-shape exchange, or the terminal malformed-envelope error."""
    document = envelope.get("document") if isinstance(envelope, dict) else None
    if not isinstance(document, dict):
        raise FusionCandidateError(
            "The Toolbox fusion candidate capability answered without a document object"
        )
    _check_envelope_versions(envelope, document)
    return FusionCandidateExchange(
        request=request,
        result=document,
        trusted_result_digest=fingerprint_bytes(canonical_json(document).encode("utf-8")),
    )


@dataclass(frozen=True)
class ToolboxFusionCandidateProvider:
    """The production provider bound to one Toolbox config (#1117, #1123).

    It is callable, so it satisfies
    :data:`~acessilia_core.pipeline.fusion.FusionCandidateProvider` for direct
    synchronous callers: ``__call__`` bridges the request through
    :func:`~acessilia_sdk.runtime.run_sync`. :meth:`fetch` is the awaitable
    form the extractor uses inside its running event loop: it awaits the HTTP
    request directly, so a deadline or cancellation interrupts it instead of
    blocking the loop until a worker thread answers.
    """

    toolbox: ToolboxConfig
    operations: RemoteOperations | None = None

    def __call__(self, invocation: FusionCandidateInvocation) -> FusionCandidateExchange:
        """The synchronous protocol; blocks the caller's loop, if any, until done."""
        return run_sync(self.fetch(invocation))

    async def fetch(
        self, invocation: FusionCandidateInvocation
    ) -> FusionCandidateExchange:
        """Await the capability once; every failure keeps its original type."""
        request = _build_request(invocation)
        return _exchange(
            request, await _fetch_candidate(self.toolbox, request, self.operations)
        )


def make_toolbox_fusion_candidate_provider(
    toolbox: ToolboxConfig,
    operations: RemoteOperations | None = None,
) -> FusionCandidateProvider:
    """A :data:`FusionCandidateProvider` bound to ``toolbox`` for one extraction call.

    Builds and closes its own Toolbox client per invocation, matching the
    extractor's existing per-call client lifecycle (``extract()``'s primary
    and secondary structure clients). ``operations`` is the job's registry of
    remote calls (ADR-0019): the candidate call is journaled in it like the
    extraction calls, so F9 automatic recovery can retrieve a retained
    outcome and the call carries the correlation headers. ``None`` (outside a
    job) keeps the call journal-free. Never returns ``None`` once called: a
    failing or unavailable capability raises instead, with its original SDK
    exception type for a transport failure, so a provider error stays
    terminal rather than a silent local fallback (module docstring, #804
    MG-07). ``None`` is only ever produced by the *caller* choosing not to
    build this provider at all (absent/disabled, #1117).
    """
    return ToolboxFusionCandidateProvider(toolbox, operations)


def effective_fusion_candidate_provider(
    explicit: FusionCandidateProvider | None,
    fusion_config: FusionConfig,
    toolbox_config: ToolboxConfig,
    operations: RemoteOperations | None = None,
) -> FusionCandidateProvider | None:
    """The seam ``_fuse_dual_extractions`` passes to the candidate producer.

    An explicit ``fusion_candidate_provider`` (tests, advanced callers) always
    wins. Otherwise the run's own ``fusion_config`` -- not a value fixed at
    construction -- decides: only a dual-provider bootstrap run with
    ``candidate_enabled`` set (#804 F1b/C-01, #1117) gets a real Toolbox-backed
    provider, built fresh from this call's ``toolbox_config`` the same way the
    primary/secondary structure clients are, and bound to the job's
    ``operations`` registry (#1124). ``None`` (the default) keeps today's
    local fusion as the only producer, unchanged.
    """
    if explicit is not None:
        return explicit
    if not fusion_config.candidate_enabled:
        return None
    return make_toolbox_fusion_candidate_provider(toolbox_config, operations)


async def acquire_fusion_candidate(
    explicit: FusionCandidateProvider | None,
    primary_result: dict[str, Any],
    secondary_result: dict[str, Any],
    primary_provider: str,
    secondary_provider: str,
    fusion_config: FusionConfig,
    toolbox_config: ToolboxConfig,
    *,
    budget: float,
    operations: RemoteOperations | None = None,
) -> FusionCandidateExchange | None:
    """Acquire one candidate for an async extraction, bounded by ``budget`` (#1123).

    ``explicit`` is ``ToolboxManifestExtractor.fusion_candidate_provider``;
    :func:`effective_fusion_candidate_provider` decides whether a candidate is
    acquired at all: ``None`` (absent or disabled) returns ``None`` without any
    I/O, the only case that yields no candidate. The production provider awaits
    its request directly and an injected async provider is awaited, so
    expiring ``budget`` (or cancelling the extraction) interrupts the wait
    instead of blocking the event loop; an injected synchronous provider runs
    on a worker thread, never on the loop (a thread cannot be interrupted, so
    on expiry it is left to finish while the caller raises ``ToolboxTimeout``).
    A failure raises: nothing here
    falls back to the local ``fuse_extraction_payloads`` / ``extract_fused``
    producer (#804 MG-07), and ``budget`` expiring is a ``ToolboxTimeout``.
    """
    provider = effective_fusion_candidate_provider(
        explicit, fusion_config, toolbox_config, operations
    )
    if provider is None:
        return None
    invocation = FusionCandidateInvocation(
        primary_res=primary_result,
        secondary_res=secondary_result,
        primary_provider=primary_provider,
        secondary_provider=secondary_provider,
    )
    return await within(
        budget,
        _candidate_call(provider, invocation),
        provider="document.fusion.candidate@1",
    )


def _candidate_call(
    provider: FusionCandidateProvider, invocation: FusionCandidateInvocation
) -> Any:
    """The awaitable acquisition, without ever calling a sync provider on the loop."""
    if isinstance(provider, ToolboxFusionCandidateProvider):
        return provider.fetch(invocation)
    if inspect.iscoroutinefunction(provider):
        return provider(invocation)
    return asyncio.to_thread(provider, invocation)


__all__ = [
    "ToolboxFusionCandidateProvider",
    "acquire_fusion_candidate",
    "effective_fusion_candidate_provider",
    "make_toolbox_fusion_candidate_provider",
]
