"""Test-only stand-in for ``document.table.normalize@1`` (#1135, C-10).

The capability's ``docstruct-tables`` provider is the docstruct code the Core
used to run in process, so this stand-in reruns it over the wire request's
plain-dict payloads, one function per operation:

- ``assess_garble``: the structured content, column count and garble reason of
  each table, plus whether its text would backfill;
- ``backfill_from_text``: the table the text parses to, with the SHA-256 of the
  bytes sent;
- ``normalize_structured``: the canonical AST of a received AST or of
  structured cells, with the optional linearizability check;
- ``compare_reread``: the word-set metrics of a new reading against the
  misread table.

The Core keeps the adoption policy; this stand-in only reproduces the
computation the capability performs, so a differential run recorded against the
local algorithm still shows the same document. A test monkeypatches
``ToolboxTableNormalizeClient.execute_document`` with it, the same role
``fusion_compare_support.py`` plays for ``document.fusion.compare@1``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass

import pytest
from core_config_support import toolbox_config
from visual_context_support import canonical_json, digest

from acessilia_sdk.toolbox.clients import ToolboxTableNormalizeClient
from docstruct.tables.ast import (
    linearize_table_for_text,
    normalize_table_ast,
    raw_rows_from_table_ast,
    table_ast_column_count,
    table_ast_from_rows,
)
from docstruct.tables.garble import table_garble_reason
from docstruct.tables.structured import (
    table_ast_from_structured_rows,
    table_ast_has_structured_content,
)
from docstruct.tables.text_rows import rows_from_visual_table_text

CONTRACT = "table-normalize@1"
COMPOSITION = "table-normalize/1.0.0"
PROVIDER_VERSION = "1.0.0"

#: The published grid limit, in logical cells (rows times columns).
MAX_GRID_CELLS = 100_000

#: The word the reread comparison counts, as the capability defines it.
_TABLE_WORD = re.compile(r"\w{2,}")


def binding(request: dict) -> dict:
    """The published ``binding``: fingerprint, echoed digest and versions."""
    versions = {
        "composition": COMPOSITION,
        "docstruct": "0.0.0-test",
        "provider": PROVIDER_VERSION,
    }
    content = {
        key: value for key, value in request.items() if key not in ("contract", "operation")
    }
    return {
        "request_fingerprint": digest({"request": request, "versions": versions}),
        "input_digest": digest(content),
        "versions": versions,
    }


def _is_linearizable(table_ast: dict) -> bool:
    """What the exporters can do with the AST, exactly as the Core asked before."""
    try:
        linearize_table_for_text({"table_ast": table_ast})
    except (TypeError, ValueError, AttributeError):
        return False
    return True


def _grid_cells(table_ast: dict) -> int:
    rows = sum(len(table_ast.get(name) or []) for name in ("header", "body", "footer"))
    return rows * table_ast_column_count(table_ast)


def _rows_from_text(text: str | None) -> list[list[str]]:
    return rows_from_visual_table_text((text or "").strip())


def _assess_garble(request: dict) -> dict:
    tables = []
    for target in request["tables"]:
        table_ast = target["table_ast"]
        if table_ast is not None and _grid_cells(table_ast) > MAX_GRID_CELLS:
            raise ValueError("limit_exceeded")
        structured = table_ast_has_structured_content(
            table_ast, placeholder=request["placeholder_text"]
        )
        rows = _rows_from_text(target["text"])
        tables.append(
            {
                "id": target["id"],
                "has_structured_content": structured,
                "column_count": table_ast_column_count(table_ast) if structured else 0,
                "garble_reason": (
                    table_garble_reason(raw_rows_from_table_ast(table_ast))
                    if structured
                    else None
                ),
                "can_backfill_from_text": bool(rows) and table_ast_from_rows(rows) is not None,
            }
        )
    return {"tables": tables}


def _backfill_from_text(request: dict) -> dict:
    text = request["text"]
    rows = _rows_from_text(text)
    table_ast = table_ast_from_rows(rows) if rows else None
    if table_ast is None:
        rows = []
    return {
        "id": request["id"],
        "input_fingerprint": "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "backfilled": table_ast is not None,
        "table_ast": table_ast,
        "row_count": len(rows),
        "column_count": max((len(row) for row in rows), default=0),
        "has_header": bool(rows) and len(rows[0]) >= 2,
    }


@dataclass(frozen=True)
class _StructuredCell:
    """One cell of the wire, as ``table_ast_from_structured_rows`` reads it."""

    text: str
    header: bool
    scope: str
    rowspan: int
    colspan: int


def _cell(raw: dict) -> _StructuredCell:
    return _StructuredCell(
        text=raw["text"],
        header=raw["header"],
        scope=raw["scope"],
        rowspan=raw["rowspan"],
        colspan=raw["colspan"],
    )


def _normalize_structured(request: dict) -> dict:
    structured = "structured_rows" in request
    if structured:
        table_ast = table_ast_from_structured_rows(
            [[_cell(cell) for cell in row["cells"]] for row in request["structured_rows"]],
            caption=request["caption"],
            notes=request["notes"],
            warnings=request["warnings"],
        )
    else:
        table_ast = request["table_ast"]
    verify = request["verify_linearizable"]

    def result(
        *,
        linearizable: bool | None,
        error_reason: str | None,
        table: dict | None = None,
        row_count: int = 0,
    ) -> dict:
        return {
            "id": request["id"],
            "valid": table is not None,
            "linearizable": linearizable,
            "table_ast": table,
            "row_count": row_count,
            "column_count": 0 if table is None else table_ast_column_count(table),
            "error_reason": error_reason,
        }

    if _grid_cells(table_ast) > MAX_GRID_CELLS:
        return result(
            linearizable=False if verify else None,
            error_reason="table_limits_exceeded",
        )
    linearizable = _is_linearizable(table_ast) if verify else None
    table: dict | None = table_ast
    if not structured:
        table = normalize_table_ast(table_ast)
        if table is None:
            return result(linearizable=linearizable, error_reason="empty_table")
        rows = raw_rows_from_table_ast(table)
        if not any(value.strip() for row in rows for value in row):
            return result(linearizable=linearizable, error_reason="no_text")
        row_count = len(rows)
    else:
        row_count = len(request["structured_rows"] or ())
    return result(
        linearizable=linearizable,
        error_reason="not_linearizable" if linearizable is False else None,
        table=table,
        row_count=row_count,
    )


def _words(rows: Iterable[Iterable[str]]) -> set[str]:
    return {word for row in rows for cell in row for word in _TABLE_WORD.findall(cell.casefold())}


def _ratio(numerator: int, denominator: int) -> float:
    """``numerator / denominator`` truncated to six decimals, in integer arithmetic."""
    return (numerator * 1_000_000 // denominator) / 1_000_000


def _compare_reread(request: dict) -> dict:
    candidate: list[list[str]] = request["candidate_rows"]
    misread = raw_rows_from_table_ast(request["misread_ast"])
    candidate_words = _words(candidate)
    misread_words = _words(misread)
    shared = len(candidate_words & misread_words)
    return {
        "id": request["id"],
        "candidate_garble_reason": table_garble_reason(candidate),
        "misread_columns": max((len(row) for row in misread), default=0),
        "candidate_columns": max((len(row) for row in candidate), default=0),
        "shared_word_ratio": (
            _ratio(shared, len(candidate_words)) if candidate_words else 0.0
        ),
        "kept_word_ratio": _ratio(shared, len(misread_words)) if misread_words else 1.0,
        "candidate_has_text": bool(candidate_words),
    }


_OPERATIONS = {
    "assess_garble": _assess_garble,
    "backfill_from_text": _backfill_from_text,
    "normalize_structured": _normalize_structured,
    "compare_reread": _compare_reread,
}


def _checked(request: object) -> dict:
    if not isinstance(request, dict):
        raise ValueError("table-normalize request must be an object")
    if request.get("contract") != CONTRACT:
        raise ValueError(f"unsupported table-normalize contract: {request.get('contract')!r}")
    operation = request.get("operation")
    if operation not in _OPERATIONS:
        raise ValueError(f"unsupported table-normalize operation: {operation!r}")
    if len(canonical_json(request).encode("utf-8")) > 8 * 1024 * 1024:
        raise ValueError("table-normalize request exceeds the published byte bound")
    return request


def fake_table_normalize(request: object) -> dict:
    """One ``table-normalize@1`` payload, computed by the stand-in."""
    checked = _checked(request)
    return {
        "contract": CONTRACT,
        "operation": checked["operation"],
        "binding": binding(checked),
        **_OPERATIONS[checked["operation"]](checked),
    }


def fake_table_normalize_envelope(request: object) -> dict:
    """The HTTP answer the SDK client returns: the payload under ``document``."""
    return {"document": fake_table_normalize(request)}


class TableNormalizeRecorder:
    """The capability's stand-in, recording what the Core sent."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.fail_with: BaseException | None = None
        self.mutate: object = None

    def install(self, monkeypatch: pytest.MonkeyPatch) -> "TableNormalizeRecorder":
        recorder = self

        async def execute_document(
            self: object, request: dict, *, use_remote_cache: bool = True
        ) -> dict:
            recorder.requests.append(request)
            if recorder.fail_with is not None:
                raise recorder.fail_with
            envelope = fake_table_normalize_envelope(request)
            if recorder.mutate is not None:
                recorder.mutate(envelope["document"])
            return envelope

        monkeypatch.setattr(ToolboxTableNormalizeClient, "execute_document", execute_document)
        return recorder

    def operations(self) -> list[str]:
        """The operations the Core sent, in order."""
        return [request["operation"] for request in self.requests]


@pytest.fixture
def table_normalize(monkeypatch: pytest.MonkeyPatch) -> TableNormalizeRecorder:
    """The capability's recorded stand-in, for tests that call it."""
    return TableNormalizeRecorder().install(monkeypatch)


__all__ = [
    "COMPOSITION",
    "CONTRACT",
    "MAX_GRID_CELLS",
    "PROVIDER_VERSION",
    "TableNormalizeRecorder",
    "binding",
    "fake_table_normalize",
    "fake_table_normalize_envelope",
    "toolbox_config",
]
