"""The Core's only seam to ``document.fusion.compare@1`` (#1130, C-05).

The Toolbox computes the four dual-source comparisons the Core used to run in
process (``docstruct.fusion.{skeleton,similarity,noise,judge}``,
``docstruct.fusion.adjudication``, ``docstruct.tables.ast``); this module sends
what :mod:`acessilia_core.pipeline.fusion_compare_wire` projects, verifies the
answers it parses, and hands the plan-method handlers typed values. It never
compares anything itself and never falls back to a local comparison.

Division of work (ADR-0032, ``D-F2-3``):

- **The capability compares.** One operation per request, an opaque calibrated
  strategy, and a strict element projection in.
- **The Core adopts.** What a recommendation changes, the ids it generates, the
  splice, the renumbering, the obligation it replans for and the
  calibrated-pair guard all stay in the Core
  (``pipeline/handlers/{order,fusion,rescue,judge}.py``).
- **Nothing local replaces it.** A refused or unavailable capability is the
  method's own explicit failure, which replans or escalates to review; a
  cancellation, an authority refusal and an answer that violates its own
  published contract propagate unconverted (ADR-0040, #1003). Neither an empty
  result nor a local computation ever stands in for an answer.

Batching. A logical operation is carried by one request per whole-page batch,
in reading order, within the published bounds (12 MiB, 2,000 pages, 2,000
elements per side). A batch the transport refuses with ``413
upload_too_large`` is retried in halves down to a single page; a single page
that still does not fit fails its obligation explicitly, because the Core will
not split one page's decision. Every batch is verified before its pages are
applied, and the caller applies nothing unless the whole operation was
validated (atomicity): a failed attempt must leave the manifest as it found it,
and the executor does not roll back.

Observability (maintainer decision of 2026-12-10, **option B**). The two halves
are separate on purpose:

- the call in flight is registered in the existing operational journal in
  ``history.db`` (:func:`acessilia_core.ports.remote_operation`) with the
  capability and the Core-side seal of the request it ran;
- the applied state is the shared helper's durable record
  (:mod:`acessilia_core.capability_records`, written through
  :class:`acessilia_core.ports.CapabilityRecords`), one row per atomic unit,
  keyed before the call (H1), with a nullable response fingerprint (H2), the ids
  in the scope (H3) and opaque versions (H4), in the canonical six states. This
  module builds those decisions; :mod:`acessilia_core.pipeline.
  fusion_compare_evidence` persists them, and writes the call's telemetry beside
  them -- no state in the artifact, so the table stays the single applied-state
  authority (#1130 AR-02).

The record therefore outlives the job the journal row belongs to, and neither
record holds primary or secondary text, markdown or OCR.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from acessilia_core.capability_records import (
    CapabilityDecision,
    clear_capability_failure,
    mark_capability_failure,
    record_decisions,
)
from acessilia_core.config import ToolboxConfig
from acessilia_core.hashing import canonical_json, json_size
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.fusion_compare_answers import (
    PARSERS,
    CompareBinding,
    verified_binding,
    verified_document,
)
from acessilia_core.pipeline.fusion_compare_wire import (
    MAX_ELEMENTS_PER_SIDE,
    MAX_PAGES,
    MAX_REQUEST_BYTES,
    OPERATIONS,
    CompareRequestTooLarge,
    Operation,
    PageInput,
    build_request,
    pages_digest,
    unique_ids,
)
from acessilia_core.ports import RunPorts, remote_operation
from acessilia_core.remote_call_correlation import (
    call_request_fingerprint,
    call_target_slot,
)
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxFusionCompareClient
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
    ToolboxUnsupportedMediaType,
    ToolboxUploadTooLarge,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

#: The capability id, at the version the SDK allowlist binds.
CAPABILITY = "document.fusion.compare@1"

#: Errors whose outcome the Core cannot know: the original call may still be
#: running or may have answered. They propagate, the journal keeps its row
#: unresolved, and no durable state is written (spec §6 of #1130).
UNKNOWN_OUTCOME_ERRORS: tuple[type[Exception], ...] = (
    ToolboxOperationWaitTimeout,
    ToolboxRecoveryRequired,
)

#: Errors the seam never converts into a method failure: an authority refusal
#: cannot authorize another method under another authority, a cancellation is a
#: terminal outcome rather than a quality gap, an answer that violates its own
#: published contract is a defect, and a wait timeout or a pending recovery is
#: an outcome the Core cannot know (ADR-0040, #1003, spec §6 of #1130). The
#: executor already gives each of them its own handling.
PROPAGATING_ERRORS: tuple[type[Exception], ...] = (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
    ToolboxRecoveryRequired,
)


@dataclass(frozen=True)
class CompareContext:
    """The request's ``context``: identity, revision and provenance."""

    document_id: str
    revision: str
    primary_provider: str
    secondary_provider: str

    def payload(self) -> dict[str, str]:
        return {
            "document_id": self.document_id,
            "revision": self.revision,
            "primary_provider": self.primary_provider,
            "secondary_provider": self.secondary_provider,
        }


@dataclass(frozen=True)
class CompareBatch:
    """What one request carried and which binding answered it.

    ``operation_id`` is the existing journal's row for this call (``None``
    outside a job, where no call is registered); ``request_fingerprint`` is the
    seal that row holds. Together with the evidence artifact they are the
    correlation the maintainer decision asks for.
    """

    page_numbers: tuple[int, ...]
    primary_elements: int
    secondary_elements: int
    bytes: int
    request_fingerprint: str
    input_digest: str
    versions: dict[str, str]
    operation_id: str | None = None
    retried: bool = False

    def to_evidence(self) -> dict[str, Any]:
        return {
            "pages": list(self.page_numbers),
            "primary_elements": self.primary_elements,
            "secondary_elements": self.secondary_elements,
            "bytes": self.bytes,
            "request_fingerprint": self.request_fingerprint,
            "input_digest": self.input_digest,
            "versions": dict(self.versions),
            "operation_id": self.operation_id,
            "retried_for_size": self.retried,
        }


@dataclass(frozen=True)
class CompareFailure:
    """Why a logical operation produced no applicable answer.

    ``pages`` names the batch whose answer is missing, ``input_digest`` is the
    Core-side digest of the request that unit carried (H1: computed before the
    call, so a failed record has a key too), and ``applied`` is the canonical
    state the record carries. A failure never becomes an empty recommendation
    or a confirmation.
    """

    reason: str
    pages: tuple[int, ...] = ()
    error_type: str = ""
    input_digest: str = ""
    applied: str = "degraded"
    #: Whether the same call, sent again, may succeed (spec 8.2.1 of #1135).
    retryable: bool = True

    def to_evidence(self) -> dict[str, Any]:
        """The telemetry of a refused call: no canonical state (#1130 AR-02)."""
        return {
            "reason": self.reason,
            "pages": list(self.pages),
            "error_type": self.error_type,
            "input_digest": self.input_digest,
            "retryable": self.retryable,
        }


@dataclass(frozen=True)
class CompareOutcome:
    """One logical operation: its batches, its typed pages and its failure.

    ``target_ids`` is what the consumer's decision covers, by page: the ids the
    shared record needs (H3), so two pages or two tables with identical content
    stay distinguishable.
    """

    operation: Operation
    context: CompareContext
    target_ids: Mapping[int, tuple[str, ...]] = field(default_factory=dict)
    batches: tuple[CompareBatch, ...] = ()
    pages: tuple[Any, ...] = ()
    failure: CompareFailure | None = None

    @property
    def ok(self) -> bool:
        return self.failure is None

    def to_telemetry(self, *, detail: Mapping[str, Any]) -> dict[str, Any]:
        """The operational telemetry of this operation (no document content).

        It carries what the durable record does not -- the providers, the
        batches, the counts, the retry and the consumer's own page numbers -- and
        **no decision**: the capability table is the single applied-state
        authority, so this artifact cannot disagree with it (#1130 AR-02).
        """
        telemetry: dict[str, Any] = {
            "capability": CAPABILITY,
            "operation": self.operation,
            "document_id": self.context.document_id,
            "revision": self.context.revision,
            "primary_provider": self.context.primary_provider,
            "secondary_provider": self.context.secondary_provider,
            "batches": [batch.to_evidence() for batch in self.batches],
            "detail": dict(detail),
        }
        if self.failure is not None:
            telemetry["failure"] = self.failure.to_evidence()
        return telemetry

    def decisions(self, *, applied: str, reason: str | None) -> tuple[CapabilityDecision, ...]:
        """The durable record of each atomic unit of this operation.

        On success every batch carries the operation's decision. On failure the
        atomic unit is the whole operation (§8 ruling): the batches that had
        answered are recorded ``not_applied`` because nothing of the operation
        was applied, and the batch that failed is recorded with its own state.
        """
        if self.failure is None:
            return tuple(
                _decision(self, batch, applied=applied, reason=reason)
                for batch in self.batches
            )
        return (*self._unapplied(), self._failed())

    def _unapplied(self) -> tuple[CapabilityDecision, ...]:
        return tuple(
            _decision(
                self, batch, applied="not_applied", reason="atomic_unit_not_applied"
            )
            for batch in self.batches
        )

    def mark_failure(self, manifest: ProcessingManifest) -> None:
        """Keep the retryable-failure marker in step with this outcome (RC-1).

        A successful operation clears what an earlier attempt of the same
        targets left behind; a failed one records its class and whether a rerun
        may succeed. The marker is content-free and lives on the manifest as an
        Observation, never in ``extractor.configuration``.
        """
        targets = _targets(self, sorted(self.target_ids))
        if not targets:
            return
        if self.failure is None:
            clear_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=self.operation,
                target_ids=targets,
            )
            return
        mark_capability_failure(
            manifest,
            capability=CAPABILITY,
            operation=self.operation,
            target_ids=targets,
            reason=self.failure.error_type or "capability_failed",
            retryable=self.failure.retryable,
        )

    def _failed(self) -> CapabilityDecision:
        failure = self.failure
        assert failure is not None
        pages = failure.pages or tuple(sorted(self.target_ids))
        return CapabilityDecision(
            capability=CAPABILITY,
            operation=self.operation,
            input_digest=failure.input_digest or pages_digest([]),
            target_ids=_targets(self, pages)
            or (f"operation:{self.operation}",),
            applied=failure.applied,
            label=_label("", pages),
            reason=failure.error_type or failure.reason,
        )


def _label(prefix: str, pages: Sequence[int]) -> str:
    """The scope label of one unit: the consumer's prefix and its pages."""
    listed = ",".join(str(page) for page in pages)
    return f"{prefix}pages:{listed}" if not prefix else f"{prefix}|pages:{listed}"


def _targets(outcome: CompareOutcome, pages: Sequence[int]) -> tuple[str, ...]:
    """The ids the decision covers, in page order, without repetition."""
    ordered: list[str] = []
    for page in pages:
        ordered.extend(outcome.target_ids.get(page, ()))
    return tuple(dict.fromkeys(ordered))


def _decision(
    outcome: CompareOutcome,
    batch: CompareBatch,
    *,
    applied: str,
    reason: str | None,
) -> CapabilityDecision:
    """One batch's record: its own request, its ids and the operation's decision."""
    return CapabilityDecision(
        capability=CAPABILITY,
        operation=outcome.operation,
        input_digest=batch.input_digest,
        target_ids=_targets(outcome, batch.page_numbers) or ("operation",),
        applied=applied,
        label=_label("", batch.page_numbers),
        reason=reason,
        response_fingerprint=batch.request_fingerprint or None,
        versions=batch.versions or None,
        operation_id=batch.operation_id,
    )


def compare_context(
    manifest: ProcessingManifest, *, primary_provider: str, secondary_provider: str
) -> CompareContext:
    """The request context of one operation over ``manifest``.

    The two providers are provenance: the capability never decides a direction
    from them, and the Core's calibrated-pair guard has already run.
    """
    return CompareContext(
        document_id=manifest.source.document_id,
        revision=str(manifest.revision),
        primary_provider=primary_provider or "unknown",
        secondary_provider=secondary_provider or "unknown",
    )


class _BatchFailure(Exception):
    """One unit's own failure, with the request whose answer is missing.

    A retry in halves reports the half that failed, not the whole batch, so the
    record names what actually degraded. The digest is the unit's own, computed
    before the call (H1), so the failed record has a key.
    """

    def __init__(
        self,
        pages: Sequence[int],
        input_digest: str,
        error: BaseException,
        *,
        executed: Sequence["CompareBatch"] = (),
    ) -> None:
        super().__init__(str(error))
        self.pages = tuple(pages)
        self.input_digest = input_digest
        self.error = error
        #: The units of a split request that did answer before this one failed.
        self.executed = tuple(executed)

    def with_executed(self, executed: Sequence["CompareBatch"]) -> "_BatchFailure":
        """This failure, with the units that answered before it."""
        return _BatchFailure(
            self.pages, self.input_digest, self.error, executed=executed
        )


def _counts(pages: Sequence[PageInput]) -> tuple[int, int]:
    return (
        sum(len(page.primary_ids) for page in pages),
        sum(len(page.secondary_ids) for page in pages),
    )


def _excess(pages: Sequence[PageInput]) -> str | None:
    """The published element/page bound ``pages`` exceeds, if any."""
    if len(pages) > MAX_PAGES:
        return f"{len(pages)} pages (max {MAX_PAGES})"
    primary, secondary = _counts(pages)
    page = pages[0].page_number
    if primary > MAX_ELEMENTS_PER_SIDE:
        return f"page {page} with {primary} primary elements (max {MAX_ELEMENTS_PER_SIDE})"
    if secondary > MAX_ELEMENTS_PER_SIDE:
        return (
            f"page {page} with {secondary} secondary elements (max {MAX_ELEMENTS_PER_SIDE})"
        )
    return None


def _request(
    pages: Sequence[PageInput], *, operation: Operation, context: CompareContext
) -> dict[str, Any]:
    return build_request(operation, context.payload(), [page.payload for page in pages])


def _envelope_bytes(operation: Operation, context: CompareContext) -> int:
    """The serialized request without pages: what every batch pays once."""
    return json_size(build_request(operation, context.payload(), []))


def _page_bytes(page: PageInput) -> int:
    """One page's serialized size, plus the separator the array adds.

    The accounting is incremental (#1130 RV-06): a batch's size is the empty
    envelope plus each page's own serialization, so splitting a P-page
    operation costs P small serializations instead of P full requests.
    """
    return json_size(page.payload) + len(", ")


def batches_for(
    pages: Sequence[PageInput], *, operation: Operation, context: CompareContext
) -> tuple[tuple[PageInput, ...], ...]:
    """``pages`` split into whole-page batches inside the published bounds.

    Deterministic: the pages keep their reading order, and a batch is closed
    when adding the next page would exceed the page, element or byte bound. A
    single page outside the bounds raises
    :class:`~acessilia_core.pipeline.fusion_compare_wire.CompareRequestTooLarge`:
    its obligation degrades explicitly instead of being split mid-decision.

    The size is accumulated page by page, so the work is linear in the number
    of pages; the exact request is serialized once per batch, when it is sent.
    """
    envelope = _envelope_bytes(operation, context)
    batches: list[tuple[PageInput, ...]] = []
    current: list[PageInput] = []
    primary = secondary = size = 0
    for page in pages:
        excess = _excess([page])
        if excess is not None:
            raise CompareRequestTooLarge(excess)
        page_primary, page_secondary = _counts([page])
        page_bytes = _page_bytes(page)
        if current and (
            len(current) + 1 > MAX_PAGES
            or primary + page_primary > MAX_ELEMENTS_PER_SIDE
            or secondary + page_secondary > MAX_ELEMENTS_PER_SIDE
            or envelope + size + page_bytes > MAX_REQUEST_BYTES
        ):
            batches.append(tuple(current))
            current, primary, secondary, size = [], 0, 0, 0
        current.append(page)
        primary += page_primary
        secondary += page_secondary
        size += page_bytes
    if current:
        batches.append(tuple(current))
    return tuple(batches)


def _revision(raw: Any) -> int:
    """The manifest revision the journal needs: a positive integer."""
    try:
        revision = int(raw)
    except (TypeError, ValueError):
        return 1
    return revision if revision >= 1 else 1


def _journal_fingerprint(request: dict[str, Any], *, target_id: str) -> str:
    """The sealed binding the journal holds for this request.

    It is the Core's own identity for the command: the capability, the request
    and input digests, the document and revision, and the target. The SDK does
    not compute it, so a retry or a resume reuses the same journal row.
    """
    context = request["context"]
    digest = hashlib.sha256(canonical_json(request).encode("utf-8")).hexdigest()
    context_digest = hashlib.sha256(
        canonical_json(
            {key: value for key, value in context.items() if key != "input_digest"}
        ).encode("utf-8")
    ).hexdigest()
    return call_request_fingerprint(
        capability=CAPABILITY,
        request_fingerprint=f"sha256:{digest}",
        input_fingerprint=str(context["input_digest"]),
        context_fingerprint=f"sha256:{context_digest}",
        manifest_id=str(context["document_id"]),
        manifest_revision=_revision(context["revision"]),
        target_id=target_id,
    )


def _answer(
    request: dict[str, Any],
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
    target_id: str,
) -> tuple[dict[str, Any], CompareBinding, str | None]:
    """One verified answer, with its binding and the journal's operation id."""
    client = make_toolbox_client(ToolboxFusionCompareClient, toolbox)
    fingerprint = _journal_fingerprint(request, target_id=target_id)
    operations = None if ports is None else ports.operations
    slot = call_target_slot(
        f"{CAPABILITY}:{target_id}",
        f"{request['operation']}:{request['context']['input_digest']}",
    )
    try:
        with remote_operation(
            operations,
            slot,
            capability=CAPABILITY,
            request_fingerprint=fingerprint,
            # Outside a job there is no journal, but the call still carries its
            # operation context and headers (#1130 RV-09): the ephemeral id
            # labels it, and only a journaled call's id reaches the record.
            fallback_task_id=str(request["context"]["document_id"]),
        ) as operation_id:
            envelope = run_sync(
                client.compare(request, use_remote_cache=toolbox.use_remote_cache)
            )
    finally:
        run_sync(client.close())
    document = verified_document(envelope, request["operation"])
    return (
        document,
        verified_binding(document, request),
        None if operations is None else operation_id,
    )


def _run_batch(
    pages: Sequence[PageInput],
    *,
    operation: Operation,
    context: CompareContext,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
    target_id: str,
) -> tuple[list[Any], CompareBatch]:
    """One batch: send it, verify the answer and parse its typed pages.

    A request the transport refuses as too large is retried in halves, down to
    a single page, and recorded as retried.
    """
    request = _request(pages, operation=operation, context=context)
    try:
        document, binding, operation_id = _answer(
            request, toolbox=toolbox, ports=ports, target_id=target_id
        )
    except ToolboxUploadTooLarge as exc:
        if len(pages) == 1:
            raise _BatchFailure(
                _page_numbers(request),
                str(request["context"]["input_digest"]),
                exc,
            ) from exc
        logger.warning(
            "fusion compare {}: the transport refused {} pages ({}); retrying in halves",
            operation,
            len(pages),
            exc,
        )
        return _retry_in_halves(
            pages,
            operation=operation,
            context=context,
            toolbox=toolbox,
            ports=ports,
            target_id=target_id,
        )
    except PROPAGATING_ERRORS:
        raise
    except Exception as exc:  # noqa: BLE001 - classified by the caller
        raise _BatchFailure(
            _page_numbers(request), str(request["context"]["input_digest"]), exc
        ) from exc
    return list(PARSERS[operation](document, pages)), _record(request, binding, operation_id)


def _record(
    request: dict[str, Any], binding: CompareBinding, operation_id: str | None, *, retried: bool = False
) -> CompareBatch:
    """The batch record of one validated answer."""
    return CompareBatch(
        page_numbers=_page_numbers(request),
        primary_elements=sum(
            len(page["primary_elements"]) for page in request["pages"]
        ),
        secondary_elements=sum(
            len(page["secondary_elements"]) for page in request["pages"]
        ),
        bytes=json_size(request),
        request_fingerprint=binding.request_fingerprint,
        input_digest=binding.input_digest,
        versions=binding.versions,
        operation_id=operation_id,
        retried=retried,
    )


def _page_numbers(request: Mapping[str, Any]) -> tuple[int, ...]:
    return tuple(int(page["page_number"]) for page in request["pages"])


def _retry_in_halves(
    pages: Sequence[PageInput],
    *,
    operation: Operation,
    context: CompareContext,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
    target_id: str,
) -> tuple[list[Any], CompareBatch]:
    """Two half-batches of a refused request, in reading order, as one record."""
    middle = len(pages) // 2
    results: list[Any] = []
    halves: list[CompareBatch] = []
    for half in (pages[:middle], pages[middle:]):
        try:
            parsed, record = _run_batch(
                half,
                operation=operation,
                context=context,
                toolbox=toolbox,
                ports=ports,
                target_id=target_id,
            )
        except _BatchFailure as failure:
            raise failure.with_executed(halves) from failure
        results.extend(parsed)
        halves.append(record)
    merged = CompareBatch(
        page_numbers=tuple(page.page_number for page in pages),
        primary_elements=sum(record.primary_elements for record in halves),
        secondary_elements=sum(record.secondary_elements for record in halves),
        bytes=sum(record.bytes for record in halves),
        request_fingerprint="+".join(record.request_fingerprint for record in halves),
        # The unit's own identity, not one half's (#1130 RV-07): a retry of the
        # same pages that the transport does not split sends exactly this, so it
        # replaces the record instead of adding a second one.
        input_digest=pages_digest([page.payload for page in pages]),
        versions=halves[0].versions,
        # Two journal rows answer for this unit: naming one would be arbitrary,
        # so the record leaves it out and the artifact lists both halves.
        operation_id=_single_operation_id(halves),
        retried=True,
    )
    return results, merged


def _single_operation_id(halves: Sequence[CompareBatch]) -> str | None:
    """The unit's journal row, only when one call answered for all of it."""
    identifiers = {record.operation_id for record in halves}
    return identifiers.pop() if len(identifiers) == 1 else None


def compare_operation(
    pages: Sequence[PageInput],
    *,
    operation: Operation,
    context: CompareContext,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
    target_id: str,
    target_ids: Mapping[int, Sequence[str]] | None = None,
) -> CompareOutcome:
    """Run one logical ``operation`` over ``pages``, or report why it could not.

    ``target_id`` names the obligation the operation runs for: it is part of the
    call identity the journal holds, so it is required. ``target_ids`` maps each
    page to the ids the consumer's decision covers (H3); the records the outcome
    builds use them.

    Nothing is applied here: the outcome carries the typed answer for the caller
    to verify against its own manifest state and apply at once. A failed batch
    leaves the whole operation without an answer, so the caller never applies
    part of it.

    A cancellation and an answer that violates its own contract are recorded
    before they propagate, so the durable record says how the call ended even
    though the run does not continue. A wait timeout or a pending recovery is an
    outcome the Core cannot know: it propagates with the journal row unresolved
    and writes no state.

    A request the transport refuses as too large is retried in halves, and the
    unit's record is identified by the whole page set it covers, so a retry of
    the same pages that the transport does not split replaces that record.
    Outside a job the call still carries its operation context, but no journal
    id reaches the record: there is no journal row to name.
    """
    if operation not in OPERATIONS:  # pragma: no cover - the callers are typed
        raise ValueError(f"unsupported fusion-compare operation: {operation!r}")
    pages = unique_ids(pages)
    outcome_pages = {
        page: tuple(ids) for page, ids in (target_ids or {}).items()
    }
    try:
        batches = batches_for(pages, operation=operation, context=context)
    except CompareRequestTooLarge as exc:
        return CompareOutcome(
            operation=operation,
            context=context,
            target_ids=outcome_pages,
            failure=CompareFailure(
                reason=str(exc),
                pages=tuple(page.page_number for page in pages),
                error_type=type(exc).__name__,
                input_digest=pages_digest([page.payload for page in pages]),
                # The ceiling is checked before sending: deterministic.
                retryable=False,
            ),
        )
    results: list[Any] = []
    executed: list[CompareBatch] = []
    for batch in batches:
        try:
            parsed, record = _run_batch(
                batch,
                operation=operation,
                context=context,
                toolbox=toolbox,
                ports=ports,
                target_id=target_id,
            )
        except _BatchFailure as failure:
            return _failed_outcome(
                operation,
                context,
                outcome_pages,
                [*executed, *failure.executed],
                failure,
            )
        except PROPAGATING_ERRORS as exc:
            _record_terminal(
                operation, context, outcome_pages, executed, batch, exc, ports
            )
            raise
        results.extend(parsed)
        executed.append(record)
    return CompareOutcome(
        operation=operation,
        context=context,
        target_ids=outcome_pages,
        batches=tuple(executed),
        pages=tuple(results),
    )


def _failed_outcome(
    operation: Operation,
    context: CompareContext,
    target_ids: Mapping[int, tuple[str, ...]],
    executed: Sequence[CompareBatch],
    failure: _BatchFailure,
) -> CompareOutcome:
    """The outcome of an operation one batch refused, with its own digest."""
    logger.warning("fusion compare {} refused: {}", operation, failure.error)
    return CompareOutcome(
        operation=operation,
        context=context,
        target_ids=target_ids,
        batches=tuple(executed),
        failure=CompareFailure(
            reason=str(failure.error),
            pages=failure.pages,
            error_type=type(failure.error).__name__,
            input_digest=failure.input_digest,
            applied=_terminal_state(failure.error),
            retryable=_retryable(failure.error),
        ),
    )


#: Errors that re-send the same input would answer the same: the input was
#: rejected, not the provider's availability (spec 8.2.1 of #1135). The order
#: matters -- ``ToolboxInvalidInput`` is a ``ToolboxCapabilityError`` and
#: ``ToolboxProviderOutputInvalid`` a ``ToolboxContractViolation`` -- so the
#: contract violation is classified before this tuple is consulted.
DETERMINISTIC_ERRORS: tuple[type[Exception], ...] = (
    ToolboxInvalidInput,
    ToolboxUploadTooLarge,
    ToolboxUnsupportedMediaType,
    ValueError,
)


def _terminal_state(error: BaseException) -> str:
    """The canonical state of a failed answer: invalid is ``failed``, else ``degraded``."""
    return "failed" if isinstance(error, ToolboxProviderOutputInvalid) else "degraded"


def _retryable(error: BaseException) -> bool:
    """Whether the same call, sent again, may succeed (spec 8.2.1 of #1135)."""
    if isinstance(error, ToolboxProviderOutputInvalid):
        return False
    return not isinstance(error, DETERMINISTIC_ERRORS)


def _record_terminal(
    operation: Operation,
    context: CompareContext,
    target_ids: Mapping[int, tuple[str, ...]],
    executed: Sequence[CompareBatch],
    batch: Sequence[PageInput],
    error: BaseException,
    ports: RunPorts | None,
) -> None:
    """Record the atomic-unit decisions of a terminal outcome before it propagates.

    A cancellation and an answer that violates its own contract are decided
    outcomes and are recorded; a wait timeout and a pending recovery are not --
    the journal keeps the row unresolved and the durable record writes no state,
    so it never asserts a decision the Core could not make (spec §6).
    """
    if isinstance(error, UNKNOWN_OUTCOME_ERRORS):
        return
    cancelled = isinstance(error, ToolboxOperationCancelled)
    outcome = CompareOutcome(
        operation=operation,
        context=context,
        target_ids=target_ids,
        batches=tuple(executed),
        failure=CompareFailure(
            reason="",
            pages=tuple(page.page_number for page in batch),
            error_type=type(error).__name__,
            input_digest=pages_digest([page.payload for page in batch]),
            applied="cancelled" if cancelled else _terminal_state(error),
        ),
    )
    record_decisions(
        None if ports is None else ports.capability_records,
        outcome.decisions(applied="cancelled" if cancelled else "failed", reason=None),
    )


