"""The Core's only seam to ``document.visual.context@1`` (#1135, C-10).

The projection and the answer verification live in
:mod:`acessilia_core.manifest.visual_context_wire`; this module is the call
itself, the durable record of what the Core did with each answer and the
content-free retryable marker the payload counts (RC-1).

Division of work (ADR-0032, ``D-F2-1``):

- **The capability computes.** ``analyze_ownership`` returns the semantic role
  of every non-picture element and the raw text around and inside each picture;
  ``deduplicate_description`` returns the description without the sentences
  that only re-transcribe adjacent text. Evidence only: it never mutates an
  element.
- **The Core adopts.** Which metadata key a decision becomes, which context is
  cleared for a slide or injected picture, that nothing is applied until every
  batch of the operation was validated, and every failure policy stay in
  ``pipeline/enrichment/pictures.py`` (spec §5.1, §8).
- **Nothing local replaces it.** A refused or unavailable capability degrades
  the picture explicitly through :meth:`VisualContextOutcome.settle`, never
  through a local ``docstruct`` call; authority, cancellation, wait-timeout,
  recovery and contract-violation errors propagate unconverted (ADR-0040).

Observability (maintainer decision of 2026-12-10, option B) uses the shared
helper of :mod:`acessilia_core.capability_records` and the existing journal
through :func:`acessilia_core.ports.remote_operation`, like the C-05 seam
(``pipeline/toolbox_fusion_compare.py``): one durable record per batch in the
canonical six states, and the content-free retryable-failure marker the payload
counts (RC-1). The Core computes the record's ``input_digest`` before the call
(H1), puts the ids in the scope (H3) and stores the binding's versions opaquely
(H4).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from acessilia_core.capability_records import (
    CapabilityDecision,
    clear_capability_failure,
    mark_capability_failure,
    record_decisions,
)
from acessilia_core.config import ToolboxConfig
from acessilia_core.hashing import json_size
from acessilia_core.logger import logger
from acessilia_core.manifest.models import MediaFacts, ProcessingManifest
from acessilia_core.manifest.toolbox_docstruct_capabilities import (
    PROPAGATING_ERRORS,
    UNKNOWN_OUTCOME_ERRORS,
    OutcomeMixin,
    VerifiedBinding,
    journal_identity,
    open_client,
    request_digest,
    retryable,
    terminal_state,
    verified_binding,
    verified_document,
)
from acessilia_core.manifest.visual_context_wire import (
    CAPABILITY,
    COMPOSITION,
    CONTRACT,
    DeduplicateAnswer,
    OwnershipAnswer,
    OwnershipDecision,
    PictureContext,
    VisualContextRequestTooLarge,
    deduplicate_request,
    ownership_requests,
    parse_deduplicate,
    parse_ownership,
)
from acessilia_core.ports import RunPorts, remote_operation
from acessilia_sdk.toolbox.clients import ToolboxVisualContextClient
from acessilia_sdk.toolbox.clients.visual_context import (
    CAPABILITY as CAPABILITY_ID,
    UPLOAD_NAME,
)
from acessilia_sdk.toolbox.errors import ToolboxOperationCancelled

# ── Records, markers and outcomes ────────────────────────────────────────────


@dataclass(frozen=True)
class VisualContextBatch:
    """One validated request: which unit answered it, and under which binding."""

    pages: tuple[int, ...]
    elements: tuple[str, ...]
    bytes: int
    request_fingerprint: str
    input_digest: str
    versions: dict[str, str]
    operation_id: str | None = None


@dataclass(frozen=True)
class VisualContextFailure:
    """Why a logical operation produced no usable answer.

    ``element_ids`` names the unit whose answer is missing, so the retryable
    marker (RC-1) covers exactly it; ``input_digest`` is the Core's digest of
    the request that unit carried, computed before the call (H1), so a failed
    record has a key too.
    """

    reason: str
    error_type: str
    element_ids: tuple[str, ...] = ()
    pages: tuple[int, ...] = ()
    input_digest: str = ""
    applied: str = "degraded"
    retryable: bool = True


#: The typed answer of an operation: the ownership or the deduplicated text.
AnswerT = TypeVar("AnswerT", OwnershipAnswer, DeduplicateAnswer)


@dataclass(frozen=True)
class VisualContextOutcome(OutcomeMixin, Generic[AnswerT]):
    """One logical operation: its batches, its typed answer and its failure.

    A failed batch leaves the whole operation without an answer, so the caller
    never applies part of it: the batches that had answered are recorded
    ``not_applied`` (spec §5.1, atomic adoption).
    """

    operation: str
    batches: tuple[VisualContextBatch, ...] = ()
    failure: VisualContextFailure | None = None
    answer: AnswerT | None = None
    target_ids: tuple[str, ...] = ()

    def _targets(self, batches: Iterable[VisualContextBatch]) -> tuple[str, ...]:
        identifiers: list[str] = []
        for batch in batches:
            identifiers.extend(batch.elements)
        return tuple(dict.fromkeys(identifiers))

    def decisions(
        self, *, applied: str, reason: str | None
    ) -> tuple[CapabilityDecision, ...]:
        """The durable record of each atomic unit of this operation (spec §9).

        On success every batch carries the operation's decision. On failure the
        atomic unit is the whole operation: the batches that answered are
        ``not_applied`` because nothing was applied, and the failed one is
        recorded with its own state.
        """
        if self.failure is None:
            return tuple(
                self._decision(batch, applied=applied, reason=reason)
                for batch in self.batches
            )
        answered: tuple[CapabilityDecision, ...] = tuple(
            self._decision(
                batch, applied="not_applied", reason="atomic_unit_not_applied"
            )
            for batch in self.batches
        )
        failure = self.failure
        return (
            *answered,
            CapabilityDecision(
                capability=CAPABILITY,
                operation=self.operation,
                input_digest=failure.input_digest or request_digest({"operation": self.operation}),
                target_ids=failure.element_ids or (f"operation:{self.operation}",),
                # The caller decides what the failure meant for its unit: the
                # bootstrap continued past it (``degraded``), the method refused
                # (``failed``) -- spec §9.
                applied=applied,
                reason=reason or failure.error_type or failure.reason,
            ),
        )

    def _decision(
        self, batch: VisualContextBatch, *, applied: str, reason: str | None
    ) -> CapabilityDecision:
        return CapabilityDecision(
            capability=CAPABILITY,
            operation=self.operation,
            input_digest=batch.input_digest,
            target_ids=batch.elements or (f"operation:{self.operation}",),
            applied=applied,
            reason=reason,
            response_fingerprint=batch.request_fingerprint or None,
            versions=batch.versions or None,
            operation_id=batch.operation_id,
        )

    def settle(
        self,
        manifest: ProcessingManifest,
        *,
        applied: str,
        reason: str | None = None,
        ports: RunPorts | None = None,
    ) -> None:
        """Store the operation's decisions and keep the RC-1 marker in step.

        The decisions go to the shared helper's durable row per batch, the
        single applied-state authority; a failed operation leaves the
        content-free retryable marker, and a successful one clears the marker an
        earlier attempt of the same targets left behind. A transient failure
        keeps the run out of the cache; a deterministic rejection is recorded
        without blocking it (spec §8.2.1).
        """
        record_decisions(
            None if ports is None else ports.capability_records,
            self.decisions(applied=applied, reason=reason),
        )
        failure = self.failure
        if failure is None:
            identifiers = self._targets(self.batches)
            if identifiers:
                clear_capability_failure(
                    manifest,
                    capability=CAPABILITY,
                    operation=self.operation,
                    target_ids=identifiers,
                )
            return
        identifiers = failure.element_ids
        if identifiers:
            mark_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=self.operation,
                target_ids=identifiers,
                reason=failure.error_type or "capability_failed",
                retryable=failure.retryable,
            )


def _versions_disagree(seen: Mapping[str, str], current: Mapping[str, str]) -> Exception:
    from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid

    return ToolboxProviderOutputInvalid(
        "The Toolbox visual context batches returned inconsistent binding.versions: "
        f"{dict(seen)!r} != {dict(current)!r}"
    )


class _BatchFailure(Exception):
    """One unit's own failure, with the request whose answer is missing."""

    def __init__(
        self,
        elements: Sequence[str],
        pages: Sequence[int],
        input_digest: str,
        error: BaseException,
    ) -> None:
        super().__init__(str(error))
        self.elements = tuple(elements)
        self.pages = tuple(pages)
        self.input_digest = input_digest
        self.error = error


# ── The call ─────────────────────────────────────────────────────────────────


def _values(request: Mapping[str, Any], key: str, field: str) -> tuple[Any, ...]:
    """One property of every unit a request carries (none for a deduplication)."""
    return tuple(item[field] for item in request.get(key) or ())


async def _answer(
    client: ToolboxVisualContextClient,
    request: dict[str, Any],
    *,
    manifest: ProcessingManifest,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
    target_id: str,
) -> tuple[dict[str, Any], VerifiedBinding, str | None]:
    """One verified answer, with its binding and the journal's operation id."""
    slot, fingerprint = journal_identity(
        capability=CAPABILITY,
        operation=request["operation"],
        request=request,
        manifest_id=manifest.source.document_id,
        revision=manifest.revision,
        target_id=target_id,
    )
    operations = None if ports is None else ports.operations
    operation_id: str | None = None
    with remote_operation(
        operations,
        slot,
        capability=CAPABILITY,
        request_fingerprint=fingerprint,
        # Outside a job there is no journal, but the call still carries its
        # operation context; only a journaled call's id reaches the record.
        fallback_task_id=str(manifest.source.document_id),
    ) as identifier:
        envelope = await client.execute_json(
            CAPABILITY_ID,
            request,
            name=UPLOAD_NAME,
            use_remote_cache=toolbox.use_remote_cache,
        )
        operation_id = None if operations is None else identifier
    document = verified_document(
        envelope,
        contract=CONTRACT,
        operation=request["operation"],
        capability="visual context",
    )
    binding = verified_binding(
        document, request, composition=COMPOSITION, capability="visual context"
    )
    return document, binding, operation_id


def _batch(
    request: Mapping[str, Any],
    binding: VerifiedBinding,
    operation_id: str | None,
    targets: Sequence[str],
) -> VisualContextBatch:
    return VisualContextBatch(
        pages=_values(request, "pages", "page_number"),
        elements=tuple(targets),
        bytes=json_size(request),
        request_fingerprint=binding.request_fingerprint,
        input_digest=binding.input_digest,
        versions=binding.versions,
        operation_id=operation_id,
    )


def _terminal(error: BaseException) -> VisualContextFailure:
    return VisualContextFailure(
        reason=str(error),
        error_type=type(error).__name__,
        applied="cancelled" if isinstance(error, ToolboxOperationCancelled) else terminal_state(error),
        retryable=retryable(error),
    )


def _record_terminal(
    operation: str,
    executed: Sequence[VisualContextBatch],
    request: Mapping[str, Any],
    error: BaseException,
    ports: RunPorts | None,
    targets: Sequence[str],
) -> None:
    """Record a terminal outcome before it propagates (spec §9 of #1135)."""
    failure = _terminal(error)
    failure = VisualContextFailure(
        reason=failure.reason,
        error_type=failure.error_type,
        element_ids=tuple(targets),
        pages=_values(request, "pages", "page_number"),
        input_digest=request_digest(request),
        applied=failure.applied,
        retryable=failure.retryable,
    )
    record_decisions(
        None if ports is None else ports.capability_records,
        VisualContextOutcome(
            operation=operation, batches=tuple(executed), failure=failure
        ).decisions(applied=failure.applied, reason=None),
    )


async def analyze_ownership(
    manifest: ProcessingManifest,
    media_facts: MediaFacts,
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> VisualContextOutcome[OwnershipAnswer]:
    """Run ``analyze_ownership`` over the document, or report why it could not.

    Nothing is applied here: the outcome carries the typed decisions for the
    caller to adopt atomically. A refused, unavailable or oversized unit leaves
    the operation without an answer and records the state, the marker and the
    journal row that describe it; a cancellation and an invalid answer are
    recorded before they propagate, and a wait timeout or a pending recovery
    propagates with the journal row unresolved.
    """
    operation = "analyze_ownership"
    try:
        requests = ownership_requests(manifest, media_facts)
    except VisualContextRequestTooLarge as exc:
        return VisualContextOutcome(
            operation=operation,
            failure=VisualContextFailure(
                reason=str(exc),
                error_type=type(exc).__name__,
                element_ids=exc.element_ids,
                input_digest=request_digest({"operation": operation, "unit": exc.unit}),
                # The bound is checked before sending: deterministic.
                retryable=False,
            ),
            target_ids=exc.element_ids,
        )
    executed: list[VisualContextBatch] = []
    ownership: dict[str, OwnershipDecision] = {}
    contexts: dict[str, PictureContext] = {}
    async with open_client(ToolboxVisualContextClient, toolbox) as client:
        for request in requests:
            try:
                document, binding, operation_id = await _answer(
                    client,
                    request,
                    manifest=manifest,
                    toolbox=toolbox,
                    ports=ports,
                    target_id=(
                        f"{operation}:"
                        + ",".join(
                            str(page)
                            for page in _values(request, "pages", "page_number")
                        )
                    ),
                )
                parsed = parse_ownership(document, request)
                if executed and binding.versions != executed[0].versions:
                    raise _versions_disagree(executed[0].versions, binding.versions)
            except PROPAGATING_ERRORS as exc:
                if not isinstance(exc, UNKNOWN_OUTCOME_ERRORS):
                    _record_terminal(
                        operation,
                        executed,
                        request,
                        exc,
                        ports,
                        _values(request, "elements", "id"),
                    )
                raise
            except Exception as exc:  # noqa: BLE001 - classified below
                logger.warning("visual context {} refused: {}", operation, exc)
                return VisualContextOutcome(
                    operation=operation,
                    batches=tuple(executed),
                    failure=VisualContextFailure(
                        reason=str(exc),
                        error_type=type(exc).__name__,
                        element_ids=_values(request, "elements", "id"),
                        pages=_values(request, "pages", "page_number"),
                        input_digest=request_digest(request),
                        retryable=retryable(exc),
                    ),
                    target_ids=_values(request, "elements", "id"),
                )
            ownership.update(parsed.ownership)
            contexts.update(parsed.contexts)
            executed.append(
                _batch(
                    request,
                    binding,
                    operation_id,
                    _values(request, "elements", "id"),
                )
            )
    return VisualContextOutcome(
        operation=operation,
        batches=tuple(executed),
        answer=OwnershipAnswer(ownership=ownership, contexts=contexts),
        target_ids=tuple(
            dict.fromkeys(identifier for batch in executed for identifier in batch.elements)
        ),
    )


async def deduplicate_description(
    manifest: ProcessingManifest,
    *,
    element_id: str,
    description: str,
    scene_text: Sequence[str] = (),
    surrounding_text: Sequence[str] = (),
    mentioned_elements: Sequence[str] = (),
    classified_as_logo: bool | None,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> VisualContextOutcome[DeduplicateAnswer]:
    """Run ``deduplicate_description`` for one picture, or report why it failed.

    A single request: the operation has no batch to split, and the picture is
    the unit the record and the marker cover (H3). The caller keeps the raw
    model description when the outcome is not ``ok`` (spec §8.2, D4).
    """
    operation = "deduplicate_description"
    try:
        request = deduplicate_request(
            element_id=element_id,
            description=description,
            scene_text=scene_text,
            surrounding_text=surrounding_text,
            mentioned_elements=mentioned_elements,
            classified_as_logo=classified_as_logo,
        )
    except VisualContextRequestTooLarge as exc:
        return VisualContextOutcome(
            operation=operation,
            failure=VisualContextFailure(
                reason=str(exc),
                error_type=type(exc).__name__,
                element_ids=exc.element_ids,
                input_digest=request_digest({"operation": operation, "id": element_id}),
                retryable=False,
            ),
            target_ids=exc.element_ids,
        )
    async with open_client(ToolboxVisualContextClient, toolbox) as client:
        try:
            document, binding, operation_id = await _answer(
                client,
                request,
                manifest=manifest,
                toolbox=toolbox,
                ports=ports,
                target_id=f"{operation}:{element_id}",
            )
            parsed = parse_deduplicate(document)
        except PROPAGATING_ERRORS as exc:
            if not isinstance(exc, UNKNOWN_OUTCOME_ERRORS):
                _record_terminal(operation, (), request, exc, ports, (element_id,))
            raise
        except Exception as exc:  # noqa: BLE001 - classified below
            logger.warning("visual context {} refused for {}: {}", operation, element_id, exc)
            return VisualContextOutcome(
                operation=operation,
                failure=VisualContextFailure(
                    reason=str(exc),
                    error_type=type(exc).__name__,
                    element_ids=(element_id,),
                    input_digest=request_digest(request),
                    retryable=retryable(exc),
                ),
                target_ids=(element_id,),
            )
    return VisualContextOutcome(
        operation=operation,
        batches=(_batch(request, binding, operation_id, (element_id,)),),
        answer=parsed,
        target_ids=(element_id,),
    )


__all__ = [
    "CAPABILITY",
    "COMPOSITION",
    "CONTRACT",
    "DeduplicateAnswer",
    "OwnershipAnswer",
    "OwnershipDecision",
    "PictureContext",
    "VisualContextBatch",
    "VisualContextFailure",
    "VisualContextOutcome",
    "VisualContextRequestTooLarge",
    "analyze_ownership",
    "deduplicate_description",
    "deduplicate_request",
    "ownership_requests",
    "parse_deduplicate",
    "parse_ownership",
]
