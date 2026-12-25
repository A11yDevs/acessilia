"""The core's integration cases for the table AST built from rows (#601, #841).

The pure contract of ``docstruct.tables.ast.table_ast_from_rows`` — cells are
stripped, a blank cell and a blank row stay as grid positions, a row without a
cell is left out, and no row with a cell means ``None`` — is owned by
``libs/docstruct/tests/test_table_ast_from_rows.py``. This module keeps only
the cases that need the core:

- the payload builder's whitespace-only table, which reaches export through
  the canonical builder;
- the table backfill, whose rows come from ``rows_from_visual_table_text``;
- canonical parity at the core's ``build_canonical_document`` wrapper, the
  entry point the pipeline consumes (the sanitizer entry point is pinned in
  docstruct);
- the agreement between enrichment selection and validation on blank cells
  (#834).

The reference below is the #601 contract the core depends on: the backfill's
rows are checked against it. The randomized differential over the builder
lives in docstruct, together with the pure contract.
"""

from __future__ import annotations

import copy
import itertools
from typing import Any

import pytest
from assembly_support import element_block
from core_config_support import core_config
from pddl_support import build_element, build_manifest, build_obligation

import docstruct.canonical as canonical
from acessilia_core.manifest.models import ManifestElement
from acessilia_core.pipeline.canonical_builder import (
    build_canonical_document as build_core_canonical_document,
)
from acessilia_core.pipeline.elements import _table_element_has_structured_content
from acessilia_core.pipeline.enrichment.tables import (
    _backfill_table_from_existing_text,
    _tables_to_read,
)
from acessilia_core.pipeline.handlers.content import _handle_pandoc_table_method
from acessilia_core.ports import RunPorts
from docstruct.canonical import MathEnricher
from docstruct.export.html import document_to_html
from docstruct.export.txt import document_to_txt_lines
from docstruct.tables.ast import table_ast_from_rows
from docstruct.tables.text_rows import rows_from_visual_table_text


def _reference(rows: list[list[str]]) -> dict[str, Any] | None:
    """The #601 contract the core depends on, frozen.

    Cells are stripped, blank rows stay, rows that are not lists are skipped,
    a row with no cell is left out, and no row with a cell means ``None``. The
    builder's own randomized differential lives in docstruct (#841); this copy
    is kept here so the core's integration does not import another suite's
    tests. Keep it in sync with the docstruct copy in
    ``libs/docstruct/tests/test_table_ast_from_rows.py``.
    """
    body: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, list):
            continue
        cells = [{"text": str(cell).strip()} for cell in row]
        if cells:
            body.append({"cells": cells})
    return {"body": body} if body else None


def _table(text: str, metadata: dict | None = None) -> ManifestElement:
    return ManifestElement(
        id="element-000001", type="table", raw_label="table", reading_order=1,
        hierarchy_level=0, text=text, page_number=1, metadata=metadata or {},
    )


def test_canonical_and_the_public_function_build_the_same_ast() -> None:
    """Core-side parity: the wrapper the pipeline consumes (#841).

    The docstruct suite pins the same assertion at
    ``sanitize_canonical_document``; this one pins the core's
    ``build_canonical_document`` wrapper, so the path the pipeline actually
    calls is exercised here and the docstruct sanitizer path is guarded there.
    """
    rows = [["h1", "h2"], ["", ""], ["a", "b"]]
    document = build_core_canonical_document(
        {
            "pages": [
                {
                    "blocks": [
                        {"type": "table", "rows": copy.deepcopy(rows)},
                    ]
                }
            ]
        },
        math_enricher=MathEnricher(),
        id_factory=lambda: "d",
    )
    table = document["sections"][0]["blocks"][0]

    assert table["table_ast"] == table_ast_from_rows(rows)
    assert table["rows"] == rows


@pytest.mark.asyncio
async def test_the_backfill_rows_never_meet_the_difference(table_normalize) -> None:  # noqa: F811
    """The core backfill integrates with the pure builder on its own rows.

    ``rows_from_visual_table_text`` never produces a blank row, so the #601
    contract reaches the backfill unchanged. The test drives the backfill, not
    only the docstruct helpers, so a wiring regression in the core fails here.
    """
    texts = [
        "a | b\nc | d",
        "x;y;z\n1;2;3",
        "p,q\nr,s",
        "a\tb\nc\td",
        "| h | i |\n|---|---|\n| 1 | 2 |",
    ]
    for text in texts:
        element = _table(text)

        assert await _backfill_table_from_existing_text(
            element,
            build_manifest([element], []),
            toolbox=core_config().toolbox,
        ) is True, text

        rows = rows_from_visual_table_text(text)
        assert rows, text
        assert element.metadata["table_ast"] == _reference(rows), text
        assert element.metadata["table_row_count"] == len(rows), text
        assert element.metadata["table_column_count"] == max(len(row) for row in rows), text
        assert element.metadata["table_has_header"] is True, text
        assert element.metadata["table_linearization_hint"] == "text-heuristic", text
        assert element.text == ""


@pytest.mark.parametrize(
    ("rows", "has_content"),
    [
        ([["", ""], ["", ""]], False),
        ([[" ", "\t"], ["", " "]], False),
        ([[" "]], False),
        ([["h1", "h2"], ["", ""], ["a", "b"]], True),
        ([["value", ""]], True),
    ],
)
def test_enrichment_and_validation_agree_on_blank_cells(
    rows: list[list[str]], has_content: bool
) -> None:
    """A structurally valid all-blank grid is not enough to skip reads (#601)."""
    table_ast = table_ast_from_rows(rows)
    assert table_ast is not None
    element = build_element("t-1", "table", metadata={"table_ast": table_ast})
    obligation = build_obligation(
        kind="table-structure", targets=[element.id], methods=["pandoc-table"]
    )
    manifest = build_manifest([element], [obligation])

    assert _table_element_has_structured_content(element) is has_content

    tables, garbled = _tables_to_read(manifest, visual_review=False)
    assert (element in tables) is (not has_content)
    assert garbled == {}

    assert (
        _handle_pandoc_table_method(
            manifest, obligation.id, config=core_config(), ports=RunPorts.none()
        ).success
        is has_content
    )


def _exported(block: dict) -> tuple[dict, str, str]:
    document = canonical.build_canonical_document(
        {"pages": [{"blocks": [block]}]}, id_factory=lambda: "d"
    )
    tables = [
        item for section in document["sections"] for item in section["blocks"]
        if item["type"] == "table"
    ]
    return (
        tables[0],
        document_to_html(document, profile="html"),
        "\n".join(document_to_txt_lines(document)),
    )


@pytest.mark.parametrize(
    ("text", "metadata"),
    list(itertools.product(
        [" ", "\t\n"],
        [None, {"table_ast": {"body": []}}, {"table_rows": [["p", "q"]]}],
    )),
)
def test_a_whitespace_table_keeps_its_blank_cell_and_exports_it(
    text: str, metadata: dict | None
) -> None:
    """The payload builder gives the block the AST the canonical path builds."""
    block = element_block(_table(text, copy.deepcopy(metadata)))
    assert block["table_ast"] == {"body": [{"cells": [{"text": ""}]}]}
    assert block["rows"] == [[text]]

    table, html, txt = _exported(block)
    assert table["table_ast"] == {"body": [{"cells": [{"text": ""}]}]}
    assert '<table id="element-000001"><tbody><tr><td></td></tr></tbody></table>' in html
    assert txt == "Row 1: "
