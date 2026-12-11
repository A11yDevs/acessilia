"""Test-only stand-in for ``document.table.normalize@1`` (#1135, C-10).

The capability's ``docstruct-tables`` provider is the docstruct code the Core
used to run in process, so this stand-in reruns it over the wire request's
plain-dict payloads: ``normalize_structured`` normalizes a received AST with
``normalize_table_ast``, reads its text with ``raw_rows_from_table_ast`` and
judges its linearizability with ``linearize_table_for_text`` -- the very call
the Core made before this migration. A test monkeypatches
``ToolboxTableNormalizeClient.normalize`` with it, the same role
``fusion_compare_support.py`` plays for ``document.fusion.compare@1``.

Only the ``normalize_structured`` operation is implemented: it is the one the
pandoc validation consumes. The other three belong to the table-enrichment
slice of the migration.
"""

from __future__ import annotations

import pytest
from core_config_support import toolbox_config
from visual_context_support import canonical_json, digest

from acessilia_sdk.toolbox.clients import ToolboxTableNormalizeClient
from docstruct.tables.ast import (
    linearize_table_for_text,
    normalize_table_ast,
    raw_rows_from_table_ast,
    table_ast_column_count,
)

CONTRACT = "table-normalize@1"
COMPOSITION = "table-normalize/1.0.0"
PROVIDER_VERSION = "1.0.0"

#: The published grid limit, in logical cells (rows times columns).
MAX_GRID_CELLS = 100_000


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


def _normalize_structured(request: dict) -> dict:
    if "table_ast" not in request:
        raise ValueError("the stand-in serves the table_ast source only")
    table_ast = request["table_ast"]
    verify = request["verify_linearizable"]
    if _grid_cells(table_ast) > MAX_GRID_CELLS:
        return {
            "id": request["id"],
            "valid": False,
            "linearizable": False if verify else None,
            "table_ast": None,
            "row_count": 0,
            "column_count": 0,
            "error_reason": "table_limits_exceeded",
        }
    linearizable = _is_linearizable(table_ast) if verify else None
    table = normalize_table_ast(table_ast)
    if table is None:
        return {
            "id": request["id"],
            "valid": False,
            "linearizable": linearizable,
            "table_ast": None,
            "row_count": 0,
            "column_count": 0,
            "error_reason": "not_linearizable" if linearizable is False else "empty_table",
        }
    rows = raw_rows_from_table_ast(table)
    if not any(value.strip() for row in rows for value in row):
        return {
            "id": request["id"],
            "valid": False,
            "linearizable": linearizable,
            "table_ast": None,
            "row_count": 0,
            "column_count": 0,
            "error_reason": "not_linearizable" if linearizable is False else "no_text",
        }
    return {
        "id": request["id"],
        "valid": True,
        "linearizable": linearizable,
        "table_ast": table,
        "row_count": len(rows),
        "column_count": table_ast_column_count(table),
        "error_reason": "not_linearizable" if linearizable is False else None,
    }


def _checked(request: object) -> dict:
    if not isinstance(request, dict):
        raise ValueError("table-normalize request must be an object")
    if request.get("contract") != CONTRACT:
        raise ValueError(f"unsupported table-normalize contract: {request.get('contract')!r}")
    if request.get("operation") != "normalize_structured":
        raise ValueError(
            f"the stand-in serves normalize_structured only: {request.get('operation')!r}"
        )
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
        **_normalize_structured(checked),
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

        async def execute_json(
            self: object,
            capability_id: str,
            request: dict,
            *,
            name: str,
            use_remote_cache: bool = True,
        ) -> dict:
            recorder.requests.append(request)
            if recorder.fail_with is not None:
                raise recorder.fail_with
            envelope = fake_table_normalize_envelope(request)
            if recorder.mutate is not None:
                recorder.mutate(envelope["document"])
            return envelope

        monkeypatch.setattr(ToolboxTableNormalizeClient, "execute_json", execute_json)
        return recorder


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
