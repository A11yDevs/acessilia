"""The Core's only seam to ``document.table.normalize@1`` (#1135, C-10).

The projection and the answer verification live in
:mod:`acessilia_core.manifest.table_normalize_wire`; this module is the call
itself, the durable record of what the Core did with each answer and the
content-free retryable marker the payload counts (RC-1).

Division of work (ADR-0032, ``D-F2-1``):

- **The capability computes.** ``assess_garble`` says why a structured table
  looks misread, ``backfill_from_text`` parses a table out of text,
  ``normalize_structured`` builds a canonical AST, ``compare_reread`` measures a
  new reading against the old one. Evidence only: it never mutates an element.
- **The Core adopts.** Which table is read again, which reading replaces or
  keeps the old AST, the reread constants and precedence
  (``_TABLE_REREAD_MIN_SHARED``, ``_TABLE_REREAD_ATTEMPTS``) and every failure
  policy stay in ``pipeline/enrichment/tables.py`` and
  ``pipeline/handlers/tables.py`` (spec §5.3-§5.7, §8).
- **Nothing local replaces it.** A refused or unavailable capability degrades
  the table explicitly, never through a local ``docstruct`` call; authority,
  cancellation, wait-timeout, recovery and contract-violation errors propagate
  unconverted (ADR-0040).

Observability (maintainer decision of 2026-12-10, option B) uses the shared
helper of :mod:`acessilia_core.capability_records` and the existing journal
through :func:`acessilia_core.ports.remote_operation`, like the C-05 seam
(``pipeline/toolbox_fusion_compare.py``): one durable record per decision in
the canonical six states, and the content-free retryable-failure marker the
payload counts (RC-1). The Core computes the record's ``input_digest`` before
the call (H1), puts the ids in the scope (H3) and stores the binding's versions
opaquely (H4).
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
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.manifest.table_normalize_wire import (
    CAPABILITY,
    COMPOSITION,
    CONTRACT,
    LIMITS_EXCEEDED,
    MAX_ASSESS_REQUEST_BYTES,
    MAX_REQUEST_BYTES,
    SCOPES,
    AssessAnswer,
    AssessTarget,
    BackfillAnswer,
    CompareAnswer,
    GarbleAssessment,
    LinearizabilityAnswer,
    NormalizeAnswer,
    TableRequestTooLarge,
    assess_batches,
    assess_request,
    assess_table_payload,
    assess_target,
    backfill_request,
    compare_request,
    normalize_request,
    parse_assess,
    parse_backfill,
    parse_compare,
    parse_linearizable,
    parse_normalize,
    project_table_ast,
    structured_normalize_request,
)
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
from acessilia_core.ports import RunPorts, remote_operation
from acessilia_sdk.toolbox.clients import ToolboxTableNormalizeClient
from acessilia_sdk.toolbox.errors import ToolboxOperationCancelled

# ── Records, markers and outcomes ───────────────────────────────────────────


@dataclass(frozen=True)
class TableNormalizeBatch:
    """One validated request: which elements answered it, under which binding."""

    element_ids: tuple[str, ...]
    request_fingerprint: str
    input_digest: str
    versions: dict[str, str]
    bytes: int = 0
    operation_id: str | None = None

    @property
    def element_id(self) -> str:
        """The first element: the unit of the single-table operations."""
        return self.element_ids[0] if self.element_ids else ""


@dataclass(frozen=True)
class TableNormalizeFailure:
    """Why the elements have no usable answer.

    ``kind`` separates a published limit (:data:`LIMITS_EXCEEDED` locally or in
    the answer) from a malformed AST and from a capability that could not
    answer; the method's message differs for each (spec §5.8, CA18).
    """

    reason: str
    error_type: str
    element_ids: tuple[str, ...] = ()
    input_digest: str = ""
    retryable: bool = True
    kind: str | None = None

    @property
    def element_id(self) -> str:
        return self.element_ids[0] if self.element_ids else ""


#: The typed answer of one logical call.
AnswerT = TypeVar("AnswerT")


@dataclass(frozen=True)
class TableCallOutcome(OutcomeMixin, Generic[AnswerT]):
    """One logical call: its batch, its typed answer and its failure."""

    operation: str
    target_ids: tuple[str, ...] = ()
    batch: TableNormalizeBatch | None = None
    answer: AnswerT | None = None
    failure: TableNormalizeFailure | None = None

    def decisions(
        self, *, applied: str, reason: str | None
    ) -> tuple[CapabilityDecision, ...]:
        """The durable record of this call (spec §9)."""
        if self.batch is not None:
            return (
                CapabilityDecision(
                    capability=CAPABILITY,
                    operation=self.operation,
                    input_digest=self.batch.input_digest,
                    target_ids=self.batch.element_ids or (f"operation:{self.operation}",),
                    applied=applied,
                    reason=reason,
                    response_fingerprint=self.batch.request_fingerprint or None,
                    versions=self.batch.versions or None,
                    operation_id=self.batch.operation_id,
                ),
            )
        failure = self.failure
        assert failure is not None
        return (
            CapabilityDecision(
                capability=CAPABILITY,
                operation=self.operation,
                input_digest=failure.input_digest
                or request_digest({"operation": self.operation, "id": failure.element_ids}),
                target_ids=failure.element_ids or (f"operation:{self.operation}",),
                applied=applied,
                reason=failure.error_type or failure.reason,
            ),
        )

    def settle(
        self,
        manifest: ProcessingManifest,
        *,
        applied: str,
        reason: str | None = None,
        ports: RunPorts | None = None,
    ) -> None:
        """Store the decision and keep the RC-1 marker in step for the elements."""
        record_decisions(
            None if ports is None else ports.capability_records,
            self.decisions(applied=applied, reason=reason),
        )
        if self.failure is None and self.batch is not None:
            clear_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=self.operation,
                target_ids=self.batch.element_ids,
            )
        elif self.failure is not None and self.failure.element_ids:
            mark_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=self.operation,
                target_ids=self.failure.element_ids,
                reason=self.failure.error_type or "capability_failed",
                retryable=self.failure.retryable,
            )


#: The pandoc validation's outcome: the same class, typed by its answer.
NormalizeOutcome = TableCallOutcome[LinearizabilityAnswer]


@dataclass(frozen=True)
class TableAssessOutcome(OutcomeMixin):
    """The batched ``assess_garble`` call: its assessments and what it lost.

    ``rejected`` are the tables the capability deterministically refused (a
    published limit, a malformed AST): they are not assessed, the method says
    so, and they do not keep the run out of the cache. ``failure`` is a
    transient or capability-side failure: no table of that batch was assessed.
    """

    operation: str = "assess_garble"
    target_ids: tuple[str, ...] = ()
    batches: tuple[TableNormalizeBatch, ...] = ()
    answer: AssessAnswer | None = None
    failure: TableNormalizeFailure | None = None
    rejected: tuple[TableNormalizeFailure, ...] = ()

    @property
    def garbled(self) -> dict[str, str]:
        """The misread tables and why, the map the enrichment stage reads.

        A failed operation applies nothing: the batches that had answered are
        recorded ``not_applied``, and the stage reads no structured table from
        a partial answer (spec §9).
        """
        if self.answer is None or self.failure is not None:
            return {}
        return self.answer.garbled

    @property
    def unassessed(self) -> tuple[str, ...]:
        """The ids no assessment came back for, in the order they were lost.

        A failed operation stops the batches: every target without an
        assessment is lost, not only the batch that failed, because none of
        them may be read as if its garble were known.
        """
        assessed = (
            set() if self.answer is None else {table.id for table in self.answer.tables}
        )
        if self.failure is not None:
            return tuple(
                identifier
                for identifier in self.target_ids
                if identifier not in assessed
            )
        return tuple(
            dict.fromkeys(
                identifier
                for failure in self.rejected
                for identifier in failure.element_ids
            )
        )

    def decisions(
        self, *, applied: str, reason: str | None
    ) -> tuple[CapabilityDecision, ...]:
        """One record per batch, one per rejected table and one per failure."""
        answered = tuple(
            CapabilityDecision(
                capability=CAPABILITY,
                operation=self.operation,
                input_digest=batch.input_digest,
                target_ids=batch.element_ids,
                applied="not_applied" if self.failure is not None else applied,
                reason="atomic_unit_not_applied" if self.failure is not None else reason,
                response_fingerprint=batch.request_fingerprint or None,
                versions=batch.versions or None,
                operation_id=batch.operation_id,
            )
            for batch in self.batches
        )
        rejected = tuple(
            CapabilityDecision(
                capability=CAPABILITY,
                operation=self.operation,
                input_digest=failure.input_digest,
                target_ids=failure.element_ids,
                # A table the capability deterministically refused was never
                # assessed: the state is the failure, whatever the rest was.
                applied="failed",
                reason=failure.error_type or failure.reason,
            )
            for failure in self.rejected
        )
        if self.failure is None:
            return (*answered, *rejected)
        failure = self.failure
        return (
            *answered,
            *rejected,
            CapabilityDecision(
                capability=CAPABILITY,
                operation=self.operation,
                input_digest=failure.input_digest,
                target_ids=failure.element_ids or (f"operation:{self.operation}",),
                applied=applied,
                reason=failure.error_type or failure.reason,
            ),
        )

    def settle(
        self,
        manifest: ProcessingManifest,
        *,
        applied: str,
        reason: str | None = None,
        ports: RunPorts | None = None,
    ) -> None:
        """Store every decision and leave the marker of each lost table."""
        record_decisions(
            None if ports is None else ports.capability_records,
            self.decisions(applied=applied, reason=reason),
        )
        for batch in self.batches:
            clear_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=self.operation,
                target_ids=batch.element_ids,
            )
        for failure in (*self.rejected, *((self.failure,) if self.failure else ())):
            mark_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=self.operation,
                target_ids=failure.element_ids,
                reason=failure.error_type or "capability_failed",
                retryable=failure.retryable,
            )


# ── The call ────────────────────────────────────────────────────────────────


def _batch(
    request: Mapping[str, Any],
    binding: VerifiedBinding,
    operation_id: str | None,
    element_ids: Sequence[str],
) -> TableNormalizeBatch:
    return TableNormalizeBatch(
        element_ids=tuple(element_ids),
        request_fingerprint=binding.request_fingerprint,
        input_digest=binding.input_digest,
        versions=binding.versions,
        bytes=json_size(request),
        operation_id=operation_id,
    )


async def _answer(
    client: ToolboxTableNormalizeClient,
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
        fallback_task_id=str(manifest.source.document_id),
    ) as identifier:
        envelope = await client.execute_document(
            request, use_remote_cache=toolbox.use_remote_cache
        )
        operation_id = None if operations is None else identifier
    document = verified_document(
        envelope,
        contract=CONTRACT,
        operation=request["operation"],
        capability="table normalize",
    )
    binding = verified_binding(
        document, request, composition=COMPOSITION, capability="table normalize"
    )
    return document, binding, operation_id


def _terminal(error: BaseException) -> tuple[str, bool]:
    """The canonical state and retryability of a terminal error."""
    state = "cancelled" if isinstance(error, ToolboxOperationCancelled) else terminal_state(error)
    return state, retryable(error)


def _refused(
    element_id: str, exc: TableRequestTooLarge, *, operation: str = "normalize_structured"
) -> TableNormalizeFailure:
    """The failure of a table the projection refuses, before any call."""
    return TableNormalizeFailure(
        reason=str(exc),
        error_type=type(exc).__name__,
        element_ids=(element_id,),
        input_digest=request_digest({"operation": operation, "id": element_id}),
        # Checked before sending: deterministic, like a limit rejection.
        retryable=False,
        kind=exc.kind,
    )


def _capability_failure(
    element_ids: Sequence[str], request: Mapping[str, Any], exc: BaseException
) -> TableNormalizeFailure:
    """The failure of a capability that refused or could not be reached."""
    logger.warning("table normalize refused for {}: {}", ",".join(element_ids), exc)
    return TableNormalizeFailure(
        reason=str(exc),
        error_type=type(exc).__name__,
        element_ids=tuple(element_ids),
        input_digest=request_digest(request),
        # Retryability is the marker's: the method refuses either way, and a
        # limit rejection is not worth a new execution.
        retryable=retryable(exc),
    )


def _limits_failure(element_ids: Sequence[str], input_digest: str) -> TableNormalizeFailure:
    """The failure of a table over the published grid limit.

    A deterministic rejection of the input, refused as a limit and never as
    "not linearizable" (spec §5.8, CA18); it does not keep the run out of the
    cache.
    """
    return TableNormalizeFailure(
        reason=LIMITS_EXCEEDED,
        error_type=LIMITS_EXCEEDED,
        element_ids=tuple(element_ids),
        input_digest=input_digest,
        retryable=False,
        kind="limits",
    )


def _record_terminal(
    operation: str,
    element_ids: Sequence[str],
    request: Mapping[str, Any],
    error: BaseException,
    ports: RunPorts | None,
) -> None:
    """Record a terminal outcome before it propagates (spec §9 of #1135)."""
    state, can_retry = _terminal(error)
    record_decisions(
        None if ports is None else ports.capability_records,
        TableCallOutcome(
            operation=operation,
            failure=TableNormalizeFailure(
                reason=str(error),
                error_type=type(error).__name__,
                element_ids=tuple(element_ids),
                input_digest=request_digest(request),
                retryable=can_retry,
            ),
        ).decisions(applied=state, reason=None),
    )


# ── assess_garble ───────────────────────────────────────────────────────────


def assess_targets(
    tables: Iterable[tuple[str, Any, str | None]],
) -> tuple[list[AssessTarget], list[TableNormalizeFailure]]:
    """Project each ``(id, table_ast, text)``: the sendable ones, and the refused."""
    targets: list[AssessTarget] = []
    refused: list[TableNormalizeFailure] = []
    for element_id, table_ast, text in tables:
        try:
            targets.append(assess_target(element_id, table_ast, text))
        except TableRequestTooLarge as exc:
            logger.warning("assess_garble cannot carry {}: {}", element_id, exc)
            refused.append(_refused(element_id, exc, operation="assess_garble"))
    return targets, refused


async def _assess_one(
    client: ToolboxTableNormalizeClient,
    batch: Sequence[AssessTarget],
    *,
    placeholder_text: str,
    manifest: ProcessingManifest,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
) -> tuple[tuple[GarbleAssessment, ...] | None, TableNormalizeBatch | None, TableNormalizeFailure | None]:
    """One assess call: its assessments, its batch, or why it answered nothing."""
    request = assess_request(batch, placeholder_text=placeholder_text)
    element_ids = tuple(target.id for target in batch)
    try:
        document, binding, operation_id = await _answer(
            client,
            request,
            manifest=manifest,
            toolbox=toolbox,
            ports=ports,
            target_id="assess_garble:" + ",".join(element_ids),
        )
        parsed = parse_assess(document, request)
    except PROPAGATING_ERRORS as exc:
        if not isinstance(exc, UNKNOWN_OUTCOME_ERRORS):
            _record_terminal("assess_garble", element_ids, request, exc, ports)
        raise
    except Exception as exc:  # noqa: BLE001 - classified by the helpers
        return None, None, _capability_failure(element_ids, request, exc)
    return parsed.tables, _batch(request, binding, operation_id, element_ids), None


async def assess_tables(
    manifest: ProcessingManifest,
    tables: Iterable[tuple[str, Any, str | None]],
    *,
    placeholder_text: str,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> TableAssessOutcome:
    """Run ``assess_garble`` over ``targets`` in deterministic batches.

    Nothing is assessed locally: a table the request cannot carry, or that the
    capability refuses, is reported in ``rejected`` with its reason; a
    transient failure stops the operation in ``failure``. A batch refused as a
    whole (one table over the published grid limit rejects it, spec §5.3) is
    re-sent one table per call to isolate the offender, so a single bad table
    never hides the others.
    """
    target_ids = tuple(element_id for element_id, _, _ in tables)
    targets, refused = assess_targets(tables)
    if not targets:
        return TableAssessOutcome(target_ids=target_ids, rejected=tuple(refused))
    batches, unsent = assess_batches(targets, placeholder_text=placeholder_text)
    rejected = [
        *refused,
        *(
            TableNormalizeFailure(
                reason=f"table {target.id} is over the Core's request bound",
                error_type="TableRequestTooLarge",
                element_ids=(target.id,),
                input_digest=request_digest(assess_table_payload(target)),
                retryable=False,
                kind="limits",
            )
            for target in unsent
        ),
    ]
    executed: list[TableNormalizeBatch] = []
    assessed: list[GarbleAssessment] = []

    async def run(batch: Sequence[AssessTarget]) -> TableNormalizeFailure | None:
        tables, done, failure = await _assess_one(
            client,
            batch,
            placeholder_text=placeholder_text,
            manifest=manifest,
            toolbox=toolbox,
            ports=ports,
        )
        if done is not None:
            executed.append(done)
        if tables is not None:
            assessed.extend(tables)
        return failure

    async with open_client(ToolboxTableNormalizeClient, toolbox) as client:
        for batch in batches:
            failure = await run(batch)
            if failure is None:
                continue
            if failure.retryable or len(batch) == 1:
                return TableAssessOutcome(
                    target_ids=target_ids,
                    batches=tuple(executed),
                    answer=AssessAnswer(tables=tuple(assessed)) if assessed else None,
                    failure=failure,
                    rejected=tuple(rejected),
                )
            for target in batch:
                isolated = await run((target,))
                if isolated is None:
                    continue
                if isolated.retryable:
                    return TableAssessOutcome(
                        target_ids=target_ids,
                        batches=tuple(executed),
                        answer=AssessAnswer(tables=tuple(assessed)) if assessed else None,
                        failure=isolated,
                        rejected=tuple(rejected),
                    )
                rejected.append(isolated)
    return TableAssessOutcome(
        target_ids=target_ids,
        batches=tuple(executed),
        answer=AssessAnswer(tables=tuple(assessed)) if assessed else None,
        rejected=tuple(rejected),
    )


# ── backfill_from_text, compare_reread, normalize_structured ───────────────


async def _call_one(
    operation: str,
    request: dict[str, Any],
    parse: Any,
    *,
    element_id: str,
    manifest: ProcessingManifest,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
) -> TableCallOutcome[Any]:
    """One single-table operation: its verified answer or its degradation."""
    async with open_client(ToolboxTableNormalizeClient, toolbox) as client:
        try:
            document, binding, operation_id = await _answer(
                client,
                request,
                manifest=manifest,
                toolbox=toolbox,
                ports=ports,
                target_id=f"{operation}:{element_id}",
            )
            answer = parse(document)
        except PROPAGATING_ERRORS as exc:
            if not isinstance(exc, UNKNOWN_OUTCOME_ERRORS):
                _record_terminal(operation, (element_id,), request, exc, ports)
            raise
        except Exception as exc:  # noqa: BLE001 - classified by the helpers
            return TableCallOutcome(
                operation=operation,
                target_ids=(element_id,),
                failure=_capability_failure((element_id,), request, exc),
            )
    return TableCallOutcome(
        operation=operation,
        target_ids=(element_id,),
        batch=_batch(request, binding, operation_id, (element_id,)),
        answer=answer,
    )


async def backfill_table(
    manifest: ProcessingManifest,
    *,
    element_id: str,
    text: str,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> TableCallOutcome[BackfillAnswer]:
    """Run ``backfill_from_text`` for one table's own text, or report why not."""
    operation = "backfill_from_text"
    try:
        request = backfill_request(element_id, text)
    except TableRequestTooLarge as exc:
        return TableCallOutcome(
            operation=operation,
            target_ids=(element_id,),
            failure=_refused(element_id, exc),
        )
    return await _call_one(
        operation,
        request,
        lambda document: parse_backfill(document, request),
        element_id=element_id,
        manifest=manifest,
        toolbox=toolbox,
        ports=ports,
    )


async def compare_reread(
    manifest: ProcessingManifest,
    *,
    element_id: str,
    misread_ast: Any,
    candidate_rows: Sequence[Sequence[str]],
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> TableCallOutcome[CompareAnswer]:
    """Run ``compare_reread`` for one new reading, or report why it could not."""
    operation = "compare_reread"
    try:
        request = compare_request(element_id, misread_ast, candidate_rows)
    except TableRequestTooLarge as exc:
        return TableCallOutcome(
            operation=operation,
            target_ids=(element_id,),
            failure=_refused(element_id, exc),
        )
    return await _call_one(
        operation,
        request,
        lambda document: parse_compare(document, request),
        element_id=element_id,
        manifest=manifest,
        toolbox=toolbox,
        ports=ports,
    )


async def normalize_reading(
    manifest: ProcessingManifest,
    *,
    element_id: str,
    rows: Sequence[Sequence[Mapping[str, Any]]],
    caption: str | None,
    notes: Sequence[str],
    warnings: Sequence[str],
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> TableCallOutcome[NormalizeAnswer]:
    """Run ``normalize_structured`` over a model reading's cells, or report why not.

    The Core adopts the answer's ``table_ast`` and ``column_count`` only; a
    ``valid=false`` answer or a published limit is a reading the Core does not
    apply, with an explicit reason (spec §5.7, D5.1).
    """
    operation = "normalize_structured"
    try:
        request = structured_normalize_request(
            element_id, rows, caption=caption, notes=notes, warnings=warnings
        )
    except TableRequestTooLarge as exc:
        return TableCallOutcome(
            operation=operation,
            target_ids=(element_id,),
            failure=_refused(element_id, exc),
        )
    return await _call_one(
        operation,
        request,
        lambda document: parse_normalize(
            document, request_id=element_id, verify_linearizable=False
        ),
        element_id=element_id,
        manifest=manifest,
        toolbox=toolbox,
        ports=ports,
    )


async def verify_linearizable(
    manifest: ProcessingManifest,
    *,
    element_id: str,
    table_ast: Any,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> NormalizeOutcome:
    """Run ``normalize_structured`` for one table, or report why it could not.

    Nothing is validated locally: a table the projection refuses, a refused or
    unavailable capability and a limit rejection all leave the caller with an
    explicit answer, never with a local linearization attempt. A cancellation
    and an invalid answer are recorded before they propagate; a wait timeout and
    a pending recovery propagate with the journal row unresolved.
    """
    try:
        projected = project_table_ast(table_ast, element_id=element_id)
        if projected.lossy:
            # The capability would judge a table the Core does not hold: the
            # malformed variant is not linearizable, and is not sent (§5.4).
            raise TableRequestTooLarge(
                element_id,
                "the projection would change what the linearizer reads",
                kind="malformed",
            )
        request = normalize_request(element_id, projected.table_ast)
        if json_size(request) > MAX_REQUEST_BYTES:
            raise TableRequestTooLarge(element_id, "the request exceeds 8 MiB")
    except TableRequestTooLarge as exc:
        return TableCallOutcome(
            operation="normalize_structured",
            target_ids=(element_id,),
            failure=_refused(element_id, exc),
        )
    async with open_client(ToolboxTableNormalizeClient, toolbox) as client:
        try:
            document, binding, operation_id = await _answer(
                client,
                request,
                manifest=manifest,
                toolbox=toolbox,
                ports=ports,
                target_id=f"normalize_structured:{element_id}",
            )
            answer = parse_linearizable(document)
            if answer.limits_exceeded:
                return TableCallOutcome(
                    operation="normalize_structured",
                    target_ids=(element_id,),
                    failure=_limits_failure((element_id,), binding.input_digest),
                )
        except PROPAGATING_ERRORS as exc:
            if not isinstance(exc, UNKNOWN_OUTCOME_ERRORS):
                _record_terminal("normalize_structured", (element_id,), request, exc, ports)
            raise
        except Exception as exc:  # noqa: BLE001 - classified by the helpers
            return TableCallOutcome(
                operation="normalize_structured",
                target_ids=(element_id,),
                failure=_capability_failure((element_id,), request, exc),
            )
    return TableCallOutcome(
        operation="normalize_structured",
        target_ids=(element_id,),
        batch=_batch(request, binding, operation_id, (element_id,)),
        answer=answer,
    )


__all__ = [
    "CAPABILITY",
    "COMPOSITION",
    "CONTRACT",
    "LIMITS_EXCEEDED",
    "MAX_ASSESS_REQUEST_BYTES",
    "MAX_REQUEST_BYTES",
    "NormalizeOutcome",
    "SCOPES",
    "TableAssessOutcome",
    "TableCallOutcome",
    "TableNormalizeBatch",
    "TableNormalizeFailure",
    "TableRequestTooLarge",
    "LinearizabilityAnswer",
    "assess_tables",
    "assess_target",
    "assess_targets",
    "backfill_table",
    "compare_reread",
    "normalize_reading",
    "normalize_request",
    "parse_linearizable",
    "project_table_ast",
    "verify_linearizable",
]
