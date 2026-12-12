"""The projection into and the answers out of ``table-normalize@1`` (#1135).

The capability publishes four pure operations discriminated by ``operation``,
and this module is the Core's whole view of their wire shape:

- ``assess_garble``: why a structured table looks misread, for a batch of them;
- ``backfill_from_text``: the table a text parses to;
- ``normalize_structured``: a canonical AST from structured cells (a model
  reading) or from a received AST (the pandoc validation);
- ``compare_reread``: the metrics of a new reading against the misread table.

The call, the durable record of each answer and the retryable marker live in
:mod:`acessilia_core.manifest.toolbox_table_normalize`; adoption -- which table
is read again, replaced, kept or refused, and with which message -- stays in
``pipeline/enrichment/tables.py`` and ``pipeline/handlers/tables.py``
(spec §5.3-§5.7, §8).

Why the projection is strict (spec §5.4): the published ``TableAst`` accepts no
extra properties and no explicit ``null``, so the projection keeps only what the
schema declares (``caption``, the three sections and ``metadata.warnings``),
drops rows and cells that are not objects -- as ``raw_rows_from_table_ast``
does -- and normalizes each cell's ``text``, ``header``, ``scope``,
``rowspan``/``colspan`` and ``metadata.column_index``. An AST that still
violates the schema, or the simple limits the Core pre-checks (rows, cells per
row, text length, bytes), is an unusable table with a recorded reason and **no
call**.

The answer is read as the specification requires: for the pandoc validation,
``linearizable`` **and** ``error_reason``, ignoring ``valid`` and ``table_ast``.
A table over the published grid limit comes back ``linearizable=false`` with
``error_reason="table_limits_exceeded"``; reading only the first field would
report a limit as "not linearizable" (review of Toolbox PR #292, §4 item 4).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from acessilia_core.hashing import json_size
from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid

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
MAX_TABLES = 500
MAX_TEXT_LENGTH = 1_000_000

#: The Core's own byte ceiling for one ``assess_garble`` batch, never above the
#: published request bound. The D12 measurement sets the final value (the
#: capability's batch ceiling at ``@2`` may supersede it); until it is accepted
#: the published bound is the only justified number, and the partition below is
#: what applies it.
MAX_ASSESS_REQUEST_BYTES = MAX_REQUEST_BYTES

#: The published cell scopes and the section names the schema declares.
SCOPES = frozenset({"none", "row", "col", "rowgroup", "colgroup"})
SECTIONS = ("header", "body", "footer")

#: Why the capability refused the table, as the answer names it.
LIMITS_EXCEEDED = "table_limits_exceeded"

#: The closed set of reasons a normalization answer may carry.
ERROR_REASONS = frozenset({"empty_table", "no_text", "not_linearizable", LIMITS_EXCEEDED})

#: The two reasons ``assess_garble`` and ``compare_reread`` may name.
GARBLE_REASONS = frozenset({"collapsed_rows", "duplicated_cells"})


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
    is not a boolean, a section that is not a list). The pandoc method then
    refuses the table as not linearizable instead of asking, because the
    capability would judge a table that is not the one the Core holds (spec
    §5.4 of #1135). The garble assessment and the reread comparison send it
    anyway: they read only the cells' texts, which the projection preserves.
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


# ── Requests ────────────────────────────────────────────────────────────────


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


def structured_normalize_request(
    element_id: str,
    rows: Sequence[Sequence[Mapping[str, Any]]],
    *,
    caption: str | None,
    notes: Sequence[str],
    warnings: Sequence[str],
) -> dict[str, Any]:
    """One ``normalize_structured`` request over a model reading's cells.

    Every ``StructuredCell`` property is required, so each cell is written in
    full from the reading's own values (the ``DataCell`` defaults included);
    the capability builds the canonical AST from them, exactly as the Core's
    local builder did before this migration (spec §5.7).
    """
    if not rows:
        raise TableRequestTooLarge(element_id, "the reading has no row", kind="malformed")
    if len(rows) > MAX_ROWS:
        raise TableRequestTooLarge(element_id, f"the reading has {len(rows)} rows")
    structured: list[dict[str, Any]] = []
    for row in rows:
        if not row:
            raise TableRequestTooLarge(
                element_id, "a reading row has no cell", kind="malformed"
            )
        if len(row) > MAX_ROW_CELLS:
            raise TableRequestTooLarge(element_id, f"a reading row has {len(row)} cells")
        cells: list[dict[str, Any]] = []
        for cell in row:
            text = _text(
                cell.get("text", ""),
                limit=MAX_CELL_TEXT,
                element_id=element_id,
                what="a cell text",
            )
            scope = cell.get("scope")
            cells.append(
                {
                    "text": text,
                    "header": bool(cell.get("header", False)),
                    "scope": scope if scope in SCOPES else "none",
                    "rowspan": _span(cell.get("rowspan"), MAX_ROWSPAN),
                    "colspan": _span(cell.get("colspan"), MAX_COLSPAN),
                }
            )
        structured.append({"cells": cells})
    request: dict[str, Any] = {
        "contract": CONTRACT,
        "operation": "normalize_structured",
        "id": element_id,
        "structured_rows": structured,
        "caption": caption,
        "notes": [
            _text(note, limit=MAX_NOTE_LENGTH, element_id=element_id, what="a note")
            for note in notes
        ],
        "warnings": [
            _text(item, limit=MAX_NOTE_LENGTH, element_id=element_id, what="a warning")
            for item in warnings
        ],
        "verify_linearizable": False,
    }
    if json_size(request) > MAX_REQUEST_BYTES:
        raise TableRequestTooLarge(element_id, "the request exceeds 8 MiB")
    return request


def _span(value: Any, limit: int) -> int:
    """A span the closed schema accepts: a positive integer within its bound."""
    return value if type(value) is int and 1 <= value <= limit else 1


@dataclass(frozen=True)
class AssessTarget:
    """One table of an ``assess_garble`` batch, projected for the wire."""

    id: str
    text: str | None
    table_ast: dict[str, Any]


def assess_target(
    element_id: str, table_ast: Any, text: str | None
) -> AssessTarget:
    """One batch entry, or raise when the published request cannot carry it."""
    projected = project_table_ast(table_ast, element_id=element_id)
    sent_text = text or None
    if sent_text is not None and len(sent_text) > MAX_TEXT_LENGTH:
        raise TableRequestTooLarge(
            element_id, f"the table text has {len(sent_text)} characters"
        )
    return AssessTarget(id=element_id, text=sent_text, table_ast=projected.table_ast)


def assess_table_payload(target: AssessTarget) -> dict[str, Any]:
    """The target as the schema declares it: every property present."""
    return {"id": target.id, "text": target.text, "table_ast": target.table_ast}


def assess_request(
    targets: Sequence[AssessTarget], *, placeholder_text: str
) -> dict[str, Any]:
    """One ``assess_garble`` request for a non-empty batch of tables."""
    if not targets:
        raise ValueError("assess_garble needs at least one table")
    if len(targets) > MAX_TABLES:
        raise ValueError(f"assess_garble carries at most {MAX_TABLES} tables")
    return {
        "contract": CONTRACT,
        "operation": "assess_garble",
        "placeholder_text": placeholder_text,
        "tables": [assess_table_payload(target) for target in targets],
    }


def _assess_envelope_bytes(placeholder_text: str) -> int:
    """The bytes of an ``assess_garble`` request that carries no table."""
    return json_size(
        {
            "contract": CONTRACT,
            "operation": "assess_garble",
            "placeholder_text": placeholder_text,
            "tables": [],
        }
    )


def assess_batches(
    targets: Sequence[AssessTarget],
    *,
    placeholder_text: str,
    max_bytes: int = MAX_ASSESS_REQUEST_BYTES,
) -> tuple[tuple[tuple[AssessTarget, ...], ...], tuple[AssessTarget, ...]]:
    """The deterministic partition of ``targets``: the batches to send, and the rest.

    A batch stops at :data:`MAX_TABLES` tables or at ``max_bytes`` of serialized
    request, whichever comes first, keeping the manifest order. A table that
    does not fit alone is returned in the second tuple and never sent: the
    published bound is not worked around by sending it partially. Partitioning
    is a pure function of the inputs, so a retry sends exactly the same batches.
    """
    envelope = _assess_envelope_bytes(placeholder_text)
    batches: list[tuple[AssessTarget, ...]] = []
    unsent: list[AssessTarget] = []
    current: list[AssessTarget] = []
    size = envelope
    for target in targets:
        cost = json_size(assess_table_payload(target))
        if envelope + cost > max_bytes:
            unsent.append(target)
            continue
        addition = cost + (1 if current else 0)
        if len(current) >= MAX_TABLES or size + addition > max_bytes:
            batches.append(tuple(current))
            current = []
            size = envelope
            addition = cost
        current.append(target)
        size += addition
    if current:
        batches.append(tuple(current))
    return tuple(batches), tuple(unsent)


def backfill_request(element_id: str, text: str) -> dict[str, Any]:
    """One ``backfill_from_text`` request: the text, exactly as sent."""
    if len(text) > MAX_TEXT_LENGTH:
        raise TableRequestTooLarge(element_id, f"the table text has {len(text)} characters")
    return {
        "contract": CONTRACT,
        "operation": "backfill_from_text",
        "id": element_id,
        "text": text,
    }


def compare_request(
    element_id: str, misread_ast: Any, candidate_rows: Sequence[Sequence[str]]
) -> dict[str, Any]:
    """One ``compare_reread`` request: the misread table and the new reading."""
    projected = project_table_ast(misread_ast, element_id=element_id)
    rows: list[list[str]] = []
    for row in candidate_rows:
        cells = [
            _text(cell, limit=MAX_CELL_TEXT, element_id=element_id, what="a cell text")
            for cell in row
        ]
        if len(cells) > MAX_ROW_CELLS:
            raise TableRequestTooLarge(
                element_id, f"a candidate row carries {len(cells)} cells"
            )
        rows.append(cells)
    if len(rows) > MAX_ROWS:
        raise TableRequestTooLarge(element_id, f"the candidate has {len(rows)} rows")
    return {
        "contract": CONTRACT,
        "operation": "compare_reread",
        "id": element_id,
        "misread_ast": projected.table_ast,
        "candidate_rows": rows,
    }


def text_fingerprint(text: str) -> str:
    """``sha256:`` of the UTF-8 bytes of ``text``, as ``backfill_from_text`` echoes it."""
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# ── Answers ─────────────────────────────────────────────────────────────────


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


@dataclass(frozen=True)
class NormalizeAnswer:
    """One ``normalize_structured`` answer, as the closed schema declares it."""

    id: str
    valid: bool
    linearizable: bool | None
    table_ast: dict[str, Any] | None
    row_count: int
    column_count: int
    error_reason: str | None

    @property
    def limits_exceeded(self) -> bool:
        return self.error_reason == LIMITS_EXCEEDED


@dataclass(frozen=True)
class GarbleAssessment:
    """One table of an ``assess_garble`` answer."""

    id: str
    has_structured_content: bool
    column_count: int
    garble_reason: str | None
    can_backfill_from_text: bool


@dataclass(frozen=True)
class AssessAnswer:
    """A whole ``assess_garble`` answer, in request order."""

    tables: tuple[GarbleAssessment, ...]

    @property
    def by_id(self) -> dict[str, GarbleAssessment]:
        return {table.id: table for table in self.tables}

    @property
    def garbled(self) -> dict[str, str]:
        """The id of each misread table and the reason, the map the stage reads."""
        return {
            table.id: table.garble_reason
            for table in self.tables
            if table.garble_reason
        }


@dataclass(frozen=True)
class BackfillAnswer:
    """One ``backfill_from_text`` answer."""

    id: str
    input_fingerprint: str
    backfilled: bool
    table_ast: dict[str, Any] | None
    row_count: int
    column_count: int
    has_header: bool


@dataclass(frozen=True)
class CompareAnswer:
    """One ``compare_reread`` answer: the metrics, the policy stays in the Core."""

    id: str
    candidate_garble_reason: str | None
    misread_columns: int
    candidate_columns: int
    shared_word_ratio: float
    kept_word_ratio: float
    candidate_has_text: bool


def _invalid(what: str, value: Any) -> ToolboxProviderOutputInvalid:
    return ToolboxProviderOutputInvalid(
        f"The Toolbox table normalize capability answered {what} ({value!r})"
    )


def _mapping(value: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _invalid(f"without {what}", value)
    return value


def _flag(document: Mapping[str, Any], key: str) -> bool:
    value = document.get(key)
    if not isinstance(value, bool):
        raise _invalid(f"without a boolean {key}", value)
    return value


def _count(document: Mapping[str, Any], key: str) -> int:
    value = document.get(key)
    if type(value) is not int or value < 0:
        raise _invalid(f"without a non-negative integer {key}", value)
    return value


def _ratio(document: Mapping[str, Any], key: str) -> float:
    value = document.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        raise _invalid(f"without a ratio {key}", value)
    return float(value)


def _reason(value: Any, allowed: frozenset[str], what: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in allowed:
        raise _invalid(f"{what} outside the published vocabulary", value)
    return value


def parse_linearizable(document: Mapping[str, Any]) -> LinearizabilityAnswer:
    """The answer's ``linearizable`` and ``error_reason``, verified.

    ``valid`` and ``table_ast`` are deliberately ignored: this seam runs the
    operation only to validate. A missing ``linearizable`` on a request that
    asked for it is a contract violation, never a silent "not linearizable".
    """
    linearizable = document.get("linearizable")
    if not isinstance(linearizable, bool):
        raise _invalid("a linearizability check without a boolean linearizable", linearizable)
    reason = _reason(document.get("error_reason"), ERROR_REASONS, "error_reason")
    if linearizable and reason is not None:
        raise ToolboxProviderOutputInvalid(
            "The Toolbox table normalize capability answered a linearizable table "
            f"with error_reason {reason!r}"
        )
    return LinearizabilityAnswer(linearizable=linearizable, error_reason=reason)


def parse_normalize(
    document: Mapping[str, Any], *, request_id: str, verify_linearizable: bool
) -> NormalizeAnswer:
    """One ``normalize_structured`` answer, verified against its request.

    ``valid``, the counts and ``table_ast`` must agree with each other: an
    invalid answer has no AST and zero counts. ``linearizable`` is a boolean
    exactly when the request asked for the check (spec §5.7, §5.8).
    """
    answer_id = document.get("id")
    if answer_id != request_id:
        raise _invalid(f"for another id than {request_id!r}", answer_id)
    valid = _flag(document, "valid")
    linearizable = document.get("linearizable")
    if verify_linearizable and not isinstance(linearizable, bool):
        raise _invalid("a linearizability check without a boolean linearizable", linearizable)
    if not verify_linearizable and linearizable is not None:
        raise _invalid("a linearizability verdict nobody asked for", linearizable)
    reason = _reason(document.get("error_reason"), ERROR_REASONS, "error_reason")
    table_ast = document.get("table_ast")
    if valid:
        if not isinstance(table_ast, Mapping):
            raise _invalid("a valid normalization without a table_ast", table_ast)
    elif table_ast is not None:
        raise _invalid("an invalid normalization with a table_ast", table_ast)
    row_count = _count(document, "row_count")
    column_count = _count(document, "column_count")
    if not valid and (row_count or column_count):
        raise _invalid("an invalid normalization with non-zero counts", (row_count, column_count))
    return NormalizeAnswer(
        id=request_id,
        valid=valid,
        linearizable=linearizable,
        table_ast=None if table_ast is None else dict(table_ast),
        row_count=row_count,
        column_count=column_count,
        error_reason=reason,
    )


def parse_assess(
    document: Mapping[str, Any], request: Mapping[str, Any]
) -> AssessAnswer:
    """One ``assess_garble`` answer, verified against the batch it answers.

    The ids come back exactly as sent -- no missing, extra or duplicated one
    (spec §4.1) -- and every field of the closed schema is present with its
    own type.
    """
    raw = document.get("tables")
    if not isinstance(raw, list):
        raise _invalid("without a tables array", raw)
    sent = [table["id"] for table in request["tables"]]
    answered = []
    for item in raw:
        table = _mapping(item, "a table assessment")
        identifier = table.get("id")
        if not isinstance(identifier, str) or not identifier:
            raise _invalid("an assessment without an id", identifier)
        answered.append(
            GarbleAssessment(
                id=identifier,
                has_structured_content=_flag(table, "has_structured_content"),
                column_count=_count(table, "column_count"),
                garble_reason=_reason(table.get("garble_reason"), GARBLE_REASONS, "garble_reason"),
                can_backfill_from_text=_flag(table, "can_backfill_from_text"),
            )
        )
    if [table.id for table in answered] != sent:
        raise _invalid(
            "assessments for other ids than the ones sent",
            ([table.id for table in answered], sent),
        )
    return AssessAnswer(tables=tuple(answered))


def parse_backfill(
    document: Mapping[str, Any], request: Mapping[str, Any]
) -> BackfillAnswer:
    """One ``backfill_from_text`` answer, verified against the text sent.

    The echoed ``input_fingerprint`` must be the SHA-256 of the UTF-8 bytes of
    the text the Core sent (spec §5.6); a different one means the answer is
    about another input and is never applied.
    """
    answer_id = document.get("id")
    if answer_id != request["id"]:
        raise _invalid(f"for another id than {request['id']!r}", answer_id)
    fingerprint = document.get("input_fingerprint")
    expected = text_fingerprint(request["text"])
    if fingerprint != expected:
        raise _invalid(f"an input_fingerprint that is not the text's {expected}", fingerprint)
    backfilled = _flag(document, "backfilled")
    table_ast = document.get("table_ast")
    if backfilled:
        ast = _mapping(table_ast, "a backfilled table_ast")
        if not ast.get("body"):
            raise _invalid("a backfilled table_ast without a body", table_ast)
        table_ast = dict(ast)
    elif table_ast is not None:
        raise _invalid("a not-backfilled answer with a table_ast", table_ast)
    row_count = _count(document, "row_count")
    column_count = _count(document, "column_count")
    has_header = _flag(document, "has_header")
    if not backfilled and (row_count or column_count or has_header):
        raise _invalid(
            "a not-backfilled answer with a table's counts", (row_count, column_count, has_header)
        )
    return BackfillAnswer(
        id=request["id"],
        input_fingerprint=fingerprint,
        backfilled=backfilled,
        table_ast=table_ast,
        row_count=row_count,
        column_count=column_count,
        has_header=has_header,
    )


def parse_compare(
    document: Mapping[str, Any], request: Mapping[str, Any]
) -> CompareAnswer:
    """One ``compare_reread`` answer, verified against the table it compares."""
    answer_id = document.get("id")
    if answer_id != request["id"]:
        raise _invalid(f"for another id than {request['id']!r}", answer_id)
    has_text = _flag(document, "candidate_has_text")
    return CompareAnswer(
        id=request["id"],
        candidate_garble_reason=_reason(
            document.get("candidate_garble_reason"), GARBLE_REASONS, "candidate_garble_reason"
        ),
        misread_columns=_count(document, "misread_columns"),
        candidate_columns=_count(document, "candidate_columns"),
        shared_word_ratio=_ratio(document, "shared_word_ratio"),
        kept_word_ratio=_ratio(document, "kept_word_ratio"),
        candidate_has_text=has_text,
    )


__all__ = [
    "AssessAnswer",
    "AssessTarget",
    "BackfillAnswer",
    "CAPABILITY",
    "COMPOSITION",
    "CONTRACT",
    "CompareAnswer",
    "ERROR_REASONS",
    "GARBLE_REASONS",
    "GarbleAssessment",
    "LIMITS_EXCEEDED",
    "LinearizabilityAnswer",
    "MAX_ASSESS_REQUEST_BYTES",
    "MAX_COLSPAN",
    "MAX_CELL_TEXT",
    "MAX_NOTES",
    "MAX_NOTE_LENGTH",
    "MAX_REQUEST_BYTES",
    "MAX_ROWS",
    "MAX_ROWSPAN",
    "MAX_ROW_CELLS",
    "MAX_TABLES",
    "MAX_TEXT_LENGTH",
    "NormalizeAnswer",
    "ProjectedTable",
    "SCOPES",
    "SECTIONS",
    "TableRequestTooLarge",
    "assess_batches",
    "assess_request",
    "assess_table_payload",
    "assess_target",
    "backfill_request",
    "compare_request",
    "normalize_request",
    "parse_assess",
    "parse_backfill",
    "parse_compare",
    "parse_linearizable",
    "parse_normalize",
    "project_table_ast",
    "structured_normalize_request",
    "text_fingerprint",
]
