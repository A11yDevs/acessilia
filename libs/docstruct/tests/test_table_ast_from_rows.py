"""One builder of a table AST from rows, and the grid it keeps (#601).

A blank cell is a grid position: stripping it away or dropping its row would
shift the remaining cells and change the table a screen reader announces. The
canonical path always kept blank rows; ``table_ast_from_rows`` now does too, so
the two paths cannot disagree. A row with no cell at all occupies no position
and is left out; the table is ``None`` only when no row with a cell remains.
"""

from __future__ import annotations

import random
from typing import Any

import pytest

import docstruct.canonical as canonical
from docstruct.export.html import document_to_html
from docstruct.export.markdown import document_to_markdown
from docstruct.export.pandoc_ast import build_pandoc_ast
from docstruct.export.txt import document_to_txt_lines
from docstruct.tables.ast import (
    linearize_table_for_text,
    normalize_table_ast,
    split_header_and_body,
    table_ast_from_rows,
)


def _cells(ast: dict) -> list[list[str]]:
    return [[cell["text"] for cell in row["cells"]] for row in ast["body"]]


def _reference(rows: list[Any]) -> dict[str, Any] | None:
    """The #601 contract, frozen: stripped cells, blank cells and rows kept.

    It deliberately skips a row that is not a list. ``table_ast_from_rows``
    reads one when it is a ``{"cells": [...]}`` row (#600 review); that
    asymmetry is pinned below because no core caller passes such a row.
    Keep it in sync with the core copy in
    ``libs/core/tests/test_table_ast_from_rows_integration.py``.
    """
    body: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, list):
            continue
        cells = [{"text": str(cell).strip()} for cell in row]
        if cells:
            body.append({"cells": cells})
    return {"body": body} if body else None


def _random_rows(generator: random.Random) -> list[list[str]]:
    words = ["", " ", "a", " b ", "c d", "1", "\t", "x|y"]
    return [
        [generator.choice(words) for _ in range(generator.randint(0, 4))]
        for _ in range(generator.randint(0, 5))
    ]


def test_a_blank_row_stays_in_the_grid() -> None:
    """The exact AST, not only the cell texts, so no key grows on a blank row."""
    ast = table_ast_from_rows([["h1", "h2"], ["", " "], ["a", "b"]])

    assert ast == {
        "body": [
            {"cells": [{"text": "h1"}, {"text": "h2"}]},
            {"cells": [{"text": ""}, {"text": ""}]},
            {"cells": [{"text": "a"}, {"text": "b"}]},
        ]
    }


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([["", ""], ["", ""]], [["", ""], ["", ""]]),
        ([[" ", "\t"], ["", " "]], [["", ""], ["", ""]]),
        ([["h1", "h2"], ["", ""], ["a", "b"]], [["h1", "h2"], ["", ""], ["a", "b"]]),
        ([["value", ""]], [["value", ""]]),
    ],
)
def test_blank_grids_keep_their_shape(
    rows: list[list[str]], expected: list[list[str]]
) -> None:
    ast = table_ast_from_rows(rows)

    assert ast is not None
    assert _cells(ast) == expected


def test_a_blank_cell_keeps_its_column() -> None:
    ast = table_ast_from_rows([["", "value"]])

    assert _cells(ast) == [["", "value"]]


def test_the_builder_reads_every_row_like_the_frozen_contract() -> None:
    """Randomized differential over the contract, moved from the core (#841)."""
    generator = random.Random(601)
    blank_rows = 0
    for _ in range(20000):
        rows = _random_rows(generator)
        blank_rows += sum(
            1 for row in rows if row and not any(str(cell).strip() for cell in row)
        )
        assert table_ast_from_rows(rows) == _reference(rows), rows
    assert blank_rows > 1000, blank_rows


def test_cells_are_stripped() -> None:
    ast = table_ast_from_rows([[" a ", "\tb\t"]])

    assert _cells(ast) == [["a", "b"]]


def test_non_string_cells_are_text() -> None:
    ast = table_ast_from_rows([[1, None, True]])

    assert _cells(ast) == [["1", "None", "True"]]


def test_a_row_without_cells_is_left_out() -> None:
    ast = table_ast_from_rows([["x"], [], ["y"]])

    assert _cells(ast) == [["x"], ["y"]]


def test_a_row_that_is_not_a_list_is_read_when_it_carries_cells() -> None:
    """Moved from the core (#841): outside its inputs, but part of the contract."""
    rows = [["x"], {"cells": [{"text": "y"}]}]

    assert _reference(rows) == {"body": [{"cells": [{"text": "x"}]}]}
    assert table_ast_from_rows(rows) == {
        "body": [{"cells": [{"text": "x"}]}, {"cells": [{"text": "y"}]}]
    }


def test_no_row_with_a_cell_means_none() -> None:
    assert table_ast_from_rows([]) is None
    assert table_ast_from_rows([[], []]) is None


def test_caption_is_kept() -> None:
    ast = table_ast_from_rows([["a"]], caption=" T ")

    assert ast == {"body": [{"cells": [{"text": "a"}]}], "caption": "T"}


def test_normalize_table_ast_reads_rows_with_the_same_builder() -> None:
    rows = [["h"], [""], ["v"]]

    assert normalize_table_ast(rows) == table_ast_from_rows(rows)
    assert normalize_table_ast({"rows": rows}) == table_ast_from_rows(rows)
    assert normalize_table_ast({"rows": rows, "caption": "T"}) == table_ast_from_rows(
        rows, caption="T"
    )


def test_a_blank_first_row_is_not_promoted_to_a_header() -> None:
    ast = table_ast_from_rows([["", ""], ["a", "b"]])

    header, body, footer = split_header_and_body(ast)

    assert header == []
    assert body == ast["body"]
    assert footer == []
    assert linearize_table_for_text({"type": "table", "table_ast": ast}) == [
        "Row 1:  | ",
        "Row 2: a | b",
    ]


def test_the_canonical_path_uses_the_same_builder() -> None:
    """Kept in both layers on purpose (#841).

    Here it pins the docstruct sanitizer entry point. The core keeps the same
    assertion against its own ``build_canonical_document`` wrapper, the entry
    point its pipeline consumes, so each layer guards the path it owns.
    """
    rows = [["h1", "h2"], ["", ""], ["a", "b"]]
    document = {
        "sections": [
            {
                "id": "s1",
                "title": "T",
                "level": 1,
                "blocks": [{"id": "t1", "type": "table", "rows": rows}],
            }
        ]
    }

    table = canonical.sanitize_canonical_document(document)["sections"][0]["blocks"][0]

    assert table["table_ast"] == table_ast_from_rows(rows)
    assert table["rows"] == rows


def test_the_canonical_module_has_no_private_builder() -> None:
    """The P7 guard from the core, moved here (#601, #841): one implementation."""
    assert not hasattr(canonical, "_table_ast_from_rows")


def test_the_canonical_path_keeps_the_block_caption() -> None:
    document = {
        "sections": [
            {
                "id": "s1",
                "title": "T",
                "level": 1,
                "blocks": [
                    {"id": "t1", "type": "table", "rows": [["a"]], "caption": " T "}
                ],
            }
        ]
    }

    table = canonical.sanitize_canonical_document(document)["sections"][0]["blocks"][0]

    assert table["table_ast"] == table_ast_from_rows([["a"]], caption="T")
    assert table["table_ast"]["caption"] == "T"


def test_canonical_table_with_only_empty_rows_has_no_ast() -> None:
    """`rows: [[], []]` would have produced the schema-invalid {"body": []}."""
    document = {
        "sections": [
            {
                "id": "s1",
                "title": "T",
                "level": 1,
                "blocks": [{"id": "t1", "type": "table", "rows": [[], []]}],
            }
        ]
    }

    table = canonical.sanitize_canonical_document(document)["sections"][0]["blocks"][0]

    assert table["rows"] == [[], []]
    assert "table_ast" not in table


def _rows_document(rows: list[list[str]]) -> dict:
    return {
        "schema_version": "1.0.0",
        "id": "d",
        "title": "T",
        "language": "pt-BR",
        "audience": ["reader"],
        "verbosity": "detailed",
        "sections": [
            {
                "id": "s1",
                "title": "T",
                "level": 1,
                "blocks": [{"id": "t1", "type": "table", "rows": rows}],
            }
        ],
    }


def test_exporters_do_not_make_a_blank_first_row_a_header() -> None:
    document = _rows_document([["", ""], ["a", "b"]])
    body = "<tbody><tr><td></td><td></td></tr><tr><td>a</td><td>b</td></tr></tbody>"

    html = document_to_html(document, profile="html")
    markdown = document_to_markdown(document)

    assert "<thead>" not in html
    assert body in html
    assert "<thead>" not in markdown
    assert body in markdown
    assert document_to_txt_lines(document) == ["T", "Linha 1:  | ", "Linha 2: a | b"]

    table = _find_pandoc_node(build_pandoc_ast(document), "Table")
    assert table is not None
    assert table["c"][3][1] == []          # no header row
    assert len(table["c"][4][0][3]) == 2   # both rows are body rows


def _find_pandoc_node(node: Any, kind: str) -> dict | None:
    if isinstance(node, dict):
        if node.get("t") == kind:
            return node
        for value in node.values():
            found = _find_pandoc_node(value, kind)
            if found:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_pandoc_node(value, kind)
            if found:
                return found
    return None
