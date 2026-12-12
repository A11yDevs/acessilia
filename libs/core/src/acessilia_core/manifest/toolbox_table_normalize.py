"""The Core's only seam to ``document.table.normalize@1`` (#1135, C-10).

The pandoc validation computes in the Toolbox what the Core used to run in
process (``docstruct.tables.ast.linearize_table_for_text``, called only to
reject an AST the exporters cannot linearize). This module projects the table
into the published closed schema, sends ``normalize_structured`` with
``verify_linearizable=true`` and parses the answer; adoption -- which table the
method refuses and with which message -- stays in
``pipeline/handlers/content.py`` (spec §5.8).

The other three operations of the capability (``assess_garble``,
``backfill_from_text``, ``compare_reread``) belong to the table-enrichment
slice of the same migration and are not consumed here.

Why the projection is strict (spec §5.4): the published ``TableAst`` accepts no
extra properties and no explicit ``null``, so the seam keeps only what the
schema declares (``caption``, the three sections and ``metadata.warnings``),
drops rows and cells that are not objects -- as ``raw_rows_from_table_ast``
does -- and normalizes each cell's ``text``, ``header``, ``scope``,
``rowspan``/``colspan`` and ``metadata.column_index``. An AST that still
violates the schema, or the simple limits the Core pre-checks (rows, cells per
row, text length, bytes), is an unusable table with a recorded reason and **no
call**: the table is never sent partially and never validated locally.

The answer is read as the specification requires: ``linearizable`` **and**
``error_reason``, ignoring ``valid`` and ``table_ast``. A table over the
published grid limit comes back ``linearizable=false`` with
``error_reason="table_limits_exceeded"``; reading only the first field would
report a limit as "not linearizable" (review of Toolbox PR #292, §4 item 4).

Observability follows the shared helper (:mod:`acessilia_core.capability_records`)
and the journal (:func:`acessilia_core.ports.remote_operation`), like the C-05
seam: one durable record in the canonical six states for the element, and the
content-free retryable marker the payload counts (RC-1). A limit rejection is
deterministic and does not keep the run out of the cache; an outage does.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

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
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)

#: The capability id, at the version the SDK allowlist binds.
CAPABILITY = "document.table.normalize@1"
CONTRACT = "table-normalize@1"
COMPOSITION = "table-normalize/1.0.0"

#: The published limits the Core pre-checks (``table-normalize-request@1``).
MAX_ROWS = 10_000
MAX_ROW_CELLS = 1_000
MAX_CELL_TEXT = 100_000
MAX_NOTE_LENGTH = 10_000
MAX_NOTES = 1_000
MAX_REQUEST_BYTES = 8 * 1024 * 1024
MAX_ROWSPAN = 10_000
MAX_COLSPAN = 1_000

#: The published cell scopes and the section names the schema declares.
SCOPES = frozenset({"none", "row", "col", "rowgroup", "colgroup"})
SECTIONS = ("header", "body", "footer")

#: Why the capability refused the table, as the answer names it.
LIMITS_EXCEEDED = "table_limits_exceeded"


class TableRequestTooLarge(ValueError):
    """A table the published request bounds cannot carry, or a malformed AST.

    The caller refuses the method with its own message and records the reason;
    the table is never sent partially and never validated locally.
    """

    def __init__(self, element_id: str, detail: str, *, kind: str = "limits") -> None:
        super().__init__(f"table {element_id} cannot be normalized: {detail}")
        self.element_id = element_id
        self.detail = detail
        #: ``"limits"`` when a published bound rejects the table, ``"malformed"``
        #: when its AST cannot be projected at all. The method's message differs.
        self.kind = kind


# ── Projection ───────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ProjectedTable:
    """One table in the published schema, and whether the projection lost anything.

    ``lossy`` is true when a property the local linearizer reads had to be
    dropped or converted to satisfy the schema (an out-of-range
    ``column_index``, a span that is not a positive integer, a ``header`` that
    is not a boolean, a section that is not a list). The capability would then
    judge a table that is not the one the Core holds, so the method refuses it
    as not linearizable instead of asking (spec §5.4 of #1135).
    """

    table_ast: dict[str, Any]
    lossy: bool


def _text(value: Any, *, limit: int, element_id: str, what: str) -> str:
    text = value if isinstance(value, str) else str(value)
    if len(text) > limit:
        raise TableRequestTooLarge(element_id, f"{what} has {len(text)} characters")
    return text


def _notes(value: Any, *, element_id: str, what: str) -> list[str]:
    if not isinstance(value, list):
        return []
    if len(value) > MAX_NOTES:
        raise TableRequestTooLarge(element_id, f"{what} carries {len(value)} notes")
    return [
        _text(item, limit=MAX_NOTE_LENGTH, element_id=element_id, what=what)
        for item in value
    ]


def _cell(raw: Any, *, element_id: str) -> tuple[dict[str, Any], bool]:
    """One cell in the closed schema, and whether a property had to be dropped."""
    if not isinstance(raw, Mapping):
        # The local linearizer skips a cell that is not an object, so dropping
        # it keeps the same verdict.
        return {}, False
    lossy = False
    cell: dict[str, Any] = {
        "text": _text(
            raw.get("text", ""),
            limit=MAX_CELL_TEXT,
            element_id=element_id,
            what="a cell text",
        )
    }
    if "header" in raw:
        if isinstance(raw["header"], bool):
            cell["header"] = raw["header"]
        else:
            lossy = True
    if "scope" in raw:
        if raw["scope"] in SCOPES:
            cell["scope"] = raw["scope"]
        else:
            lossy = True
    for name, limit in (("rowspan", MAX_ROWSPAN), ("colspan", MAX_COLSPAN)):
        if name not in raw:
            continue
        value = raw[name]
        if type(value) is int and 1 <= value <= limit:
            cell[name] = value
        else:
            lossy = True
    metadata = raw.get("metadata")
    if isinstance(metadata, Mapping) and "column_index" in metadata:
        column_index = metadata["column_index"]
        if type(column_index) is int and 0 <= column_index <= 999:
            cell["metadata"] = {"column_index": column_index}
        else:
            # The local linearizer refuses an index over its own limit, so the
            # capability would judge a different table.
            lossy = True
    return cell, lossy


def _section(
    raw: Any, *, element_id: str, name: str
) -> tuple[list[dict[str, Any]] | None, bool]:
    """One table section, its rows, and whether something had to be dropped."""
    if raw is None:
        return None, False
    if not isinstance(raw, list):
        return None, True
    if len(raw) > MAX_ROWS:
        raise TableRequestTooLarge(element_id, f"section {name} has {len(raw)} rows")
    lossy = False
    rows: list[dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, Mapping):
            continue
        cells = row.get("cells")
        if not isinstance(cells, list):
            lossy = True
            continue
        if len(cells) > MAX_ROW_CELLS:
            raise TableRequestTooLarge(
                element_id, f"a {name} row carries {len(cells)} cells"
            )
        projected: list[dict[str, Any]] = []
        for item in cells:
            cell, dropped = _cell(item, element_id=element_id)
            lossy = lossy or dropped
            if cell:
                projected.append(cell)
        rows.append({"cells": projected})
    return rows, lossy


def project_table_ast(raw: Any, *, element_id: str) -> ProjectedTable:
    """The published ``TableAst`` of a manifest table, or raise.

    Only the schema's properties survive: nothing extra, nothing explicit
    ``null``. A table with no row left is refused, because the schema requires
    a non-empty ``body`` and a raster of dropped rows is not one. Whether the
    projection had to drop a property the linearizer reads is reported in
    :attr:`ProjectedTable.lossy`, never hidden.
    """
    if not isinstance(raw, Mapping):
        raise TableRequestTooLarge(
            element_id, "the table_ast is not an object", kind="malformed"
        )
    ast: dict[str, Any] = {}
    lossy = False
    caption = raw.get("caption")
    if isinstance(caption, str):
        ast["caption"] = _text(
            caption, limit=MAX_NOTE_LENGTH, element_id=element_id, what="the caption"
        )
    for name in SECTIONS:
        section, dropped = _section(raw.get(name), element_id=element_id, name=name)
        lossy = lossy or dropped
        if section is not None:
            ast[name] = section
    metadata = raw.get("metadata")
    if isinstance(metadata, Mapping):
        warnings = _notes(
            metadata.get("warnings"), element_id=element_id, what="the table metadata"
        )
        if warnings:
            ast["metadata"] = {"warnings": warnings}
    if not ast.get("body"):
        raise TableRequestTooLarge(
            element_id, "the table_ast has no table body", kind="malformed"
        )
    return ProjectedTable(table_ast=ast, lossy=lossy)


def normalize_request(element_id: str, table_ast: Mapping[str, Any]) -> dict[str, Any]:
    """One ``normalize_structured`` request, validating linearizability only.

    The ``table_ast`` source carries its own caption, notes and warnings, so
    the request's are empty (the published validator refuses anything else).
    """
    return {
        "contract": CONTRACT,
        "operation": "normalize_structured",
        "id": element_id,
        "table_ast": dict(table_ast),
        "caption": None,
        "notes": [],
        "warnings": [],
        "verify_linearizable": True,
    }


# ── Answer ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LinearizabilityAnswer:
    """What the capability says about one table's linearizability.

    ``error_reason`` distinguishes a table over the published limits from one
    the exporters cannot linearize; the two are different refusals (spec §5.8).
    """

    linearizable: bool
    error_reason: str | None

    @property
    def limits_exceeded(self) -> bool:
        return self.error_reason == LIMITS_EXCEEDED

    @property
    def valid(self) -> bool:
        """Whether the table may be linearized: the reading was ``true``."""
        return self.linearizable


def parse_linearizable(document: Mapping[str, Any]) -> LinearizabilityAnswer:
    """The answer's ``linearizable`` and ``error_reason``, verified.

    ``valid`` and ``table_ast`` are deliberately ignored: this seam runs the
    operation only to validate. A missing ``linearizable`` on a request that
    asked for it is a contract violation, never a silent "not linearizable".
    """
    linearizable = document.get("linearizable")
    if not isinstance(linearizable, bool):
        raise ToolboxProviderOutputInvalid(
            "The Toolbox table normalize capability answered a linearizability "
            f"check without a boolean linearizable ({linearizable!r})"
        )
    reason = document.get("error_reason")
    if reason is not None and not isinstance(reason, str):
        raise ToolboxProviderOutputInvalid(
            f"The Toolbox table normalize capability answered error_reason {reason!r}"
        )
    if linearizable and reason is not None:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox table normalize capability answered a linearizable table "
            f"with error_reason {reason!r}"
        )
    return LinearizabilityAnswer(linearizable=linearizable, error_reason=reason)


# ── Records, markers and outcome ─────────────────────────────────────────────


@dataclass(frozen=True)
class TableNormalizeBatch:
    """One validated request: which element answered it, and under which binding."""

    element_id: str
    bytes: int
    request_fingerprint: str
    input_digest: str
    versions: dict[str, str]
    operation_id: str | None = None


@dataclass(frozen=True)
class TableNormalizeFailure:
    """Why the element has no usable answer.

    ``kind`` separates a published limit (:data:`LIMITS_EXCEEDED` locally or in
    the answer) from a malformed AST and from a capability that could not
    answer; the method's message differs for each (spec §5.8, CA18).
    """

    reason: str
    error_type: str
    element_id: str
    input_digest: str = ""
    applied: str = "failed"
    retryable: bool = True
    kind: str | None = None


@dataclass(frozen=True)
class NormalizeOutcome(OutcomeMixin):
    """One ``normalize_structured`` call: its answer, its record and its failure."""

    operation: str = "normalize_structured"
    batch: TableNormalizeBatch | None = None
    answer: LinearizabilityAnswer | None = None
    failure: TableNormalizeFailure | None = None
    element_id: str = ""

    def decisions(
        self, *, applied: str, reason: str | None
    ) -> tuple[CapabilityDecision, ...]:
        """The durable record of the element's decision (spec §9)."""
        if self.batch is not None:
            return (
                CapabilityDecision(
                    capability=CAPABILITY,
                    operation=self.operation,
                    input_digest=self.batch.input_digest,
                    target_ids=(self.batch.element_id,),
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
                or request_digest({"operation": self.operation, "id": failure.element_id}),
                target_ids=(failure.element_id,),
                applied=failure.applied,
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
        """Store the decision and keep the RC-1 marker in step for the element."""
        record_decisions(
            None if ports is None else ports.capability_records,
            self.decisions(applied=applied, reason=reason),
        )
        if self.failure is None and self.batch is not None:
            clear_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=self.operation,
                target_ids=(self.batch.element_id,),
            )
        elif self.failure is not None and self.failure.element_id:
            mark_capability_failure(
                manifest,
                capability=CAPABILITY,
                operation=self.operation,
                target_ids=(self.failure.element_id,),
                reason=self.failure.error_type or "capability_failed",
                retryable=self.failure.retryable,
            )


# ── The call ─────────────────────────────────────────────────────────────────


async def _answer(
    client: ToolboxTableNormalizeClient,
    request: dict[str, Any],
    *,
    manifest: ProcessingManifest,
    toolbox: ToolboxConfig,
    ports: RunPorts | None,
    element_id: str,
) -> tuple[dict[str, Any], VerifiedBinding, str | None]:
    """One verified answer, with its binding and the journal's operation id."""
    slot, fingerprint = journal_identity(
        capability=CAPABILITY,
        operation=request["operation"],
        request=request,
        manifest_id=manifest.source.document_id,
        revision=manifest.revision,
        target_id=f"{request['operation']}:{element_id}",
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


def _refused(element_id: str, exc: TableRequestTooLarge) -> NormalizeOutcome:
    """The outcome of a table the projection refuses, before any call."""
    return NormalizeOutcome(
        failure=TableNormalizeFailure(
            reason=str(exc),
            error_type=type(exc).__name__,
            element_id=element_id,
            input_digest=request_digest(
                {"operation": "normalize_structured", "id": element_id}
            ),
            # Checked before sending: deterministic, like a limit rejection.
            retryable=False,
            kind=exc.kind,
        ),
        element_id=element_id,
    )


def _refused_by_capability(element_id: str, request: Mapping[str, Any], exc: BaseException) -> NormalizeOutcome:
    """The outcome of a capability that refused or could not be reached."""
    logger.warning("table normalize refused for {}: {}", element_id, exc)
    return NormalizeOutcome(
        failure=TableNormalizeFailure(
            reason=str(exc),
            error_type=type(exc).__name__,
            element_id=element_id,
            input_digest=request_digest(request),
            # The method refuses, so the state is ``failed`` either way;
            # retryability is the marker's, and a limit rejection is not worth a
            # new execution.
            applied="failed",
            retryable=retryable(exc),
        ),
        element_id=element_id,
    )


def _limits_outcome(element_id: str, input_digest: str) -> NormalizeOutcome:
    """The outcome of a table over the published grid limit.

    A deterministic rejection of the input, refused as a limit and never as
    "not linearizable" (spec §5.8, CA18); it does not keep the run out of the
    cache.
    """
    return NormalizeOutcome(
        failure=TableNormalizeFailure(
            reason=LIMITS_EXCEEDED,
            error_type=LIMITS_EXCEEDED,
            element_id=element_id,
            input_digest=input_digest,
            retryable=False,
            kind="limits",
        ),
        element_id=element_id,
    )


def _record_terminal(
    element_id: str,
    request: Mapping[str, Any],
    error: BaseException,
    ports: RunPorts | None,
) -> None:
    """Record a terminal outcome before it propagates (spec §9 of #1135)."""
    state, can_retry = _terminal(error)
    record_decisions(
        None if ports is None else ports.capability_records,
        NormalizeOutcome(
            failure=TableNormalizeFailure(
                reason=str(error),
                error_type=type(error).__name__,
                element_id=element_id,
                input_digest=request_digest(request),
                applied=state,
                retryable=can_retry,
            ),
            element_id=element_id,
        ).decisions(applied=state, reason=None),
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
        return _refused(element_id, exc)
    async with open_client(ToolboxTableNormalizeClient, toolbox) as client:
        try:
            document, binding, operation_id = await _answer(
                client,
                request,
                manifest=manifest,
                toolbox=toolbox,
                ports=ports,
                element_id=element_id,
            )
            answer = parse_linearizable(document)
            if answer.limits_exceeded:
                return _limits_outcome(element_id, binding.input_digest)
        except PROPAGATING_ERRORS as exc:
            if not isinstance(exc, UNKNOWN_OUTCOME_ERRORS):
                _record_terminal(element_id, request, exc, ports)
            raise
        except Exception as exc:  # noqa: BLE001 - classified by the helpers
            return _refused_by_capability(element_id, request, exc)
    return NormalizeOutcome(
        batch=TableNormalizeBatch(
            element_id=element_id,
            bytes=json_size(request),
            request_fingerprint=binding.request_fingerprint,
            input_digest=binding.input_digest,
            versions=binding.versions,
            operation_id=operation_id,
        ),
        answer=answer,
        element_id=element_id,
    )


__all__ = [
    "CAPABILITY",
    "COMPOSITION",
    "CONTRACT",
    "LIMITS_EXCEEDED",
    "MAX_REQUEST_BYTES",
    "NormalizeOutcome",
    "SCOPES",
    "TableNormalizeBatch",
    "TableNormalizeFailure",
    "TableRequestTooLarge",
    "LinearizabilityAnswer",
    "normalize_request",
    "parse_linearizable",
    "project_table_ast",
    "verify_linearizable",
]
