"""Content that looks misread is delivered with a warning, and no text of it is lost (#1282, #1283)."""

import html
import json
import re

import pytest

from docstruct.export.html import document_to_html
from docstruct.export.pandoc_ast import build_pandoc_ast
from docstruct.export.txt import document_to_txt_lines
from docstruct.tables.ast import linearize_table_for_text, raw_rows_from_table_ast
from docstruct.validation import (
    MSG_INCONSISTENT_CODE_INDENT,
    MSG_TABLE_AST_CELL_NO_TEXT,
    MSG_TABLE_AST_NO_BODY,
    MSG_TABLE_AST_WIDTH_INCONSISTENT,
    audit_canonical_document,
    validate_canonical_document,
)


def _row(*cells):
    return {"cells": [cell if isinstance(cell, dict) else {"text": cell} for cell in cells]}


def _document(**block):
    return {
        "schema_version": "1.0.0", "id": "d", "title": "Title", "language": "en",
        "sections": [
            {"id": "s", "title": "Section", "level": 1, "blocks": [{"id": "b", **block}], "children": []}
        ],
    }


def _table(table_ast):
    return _document(type="table", table_ast=table_ast, rows=raw_rows_from_table_ast(table_ast))


#: Every cell has a text of its own, so a lost one is seen.
UNEVEN = {
    "span-past-the-row": {
        "body": [_row("a1", "a2", {"text": "a3", "rowspan": 2}), _row("b1", "b2", "b3")]
    },
    "short-first-row": {"body": [_row("a1"), _row("b1", "b2", "b3"), _row("c1", "c2", "c3")]},
    "short-middle-row": {"body": [_row("a1", "a2"), _row("b1"), _row("c1", "c2")]},
    "wide-middle-rows": {
        "body": [_row("a1", "a2"), _row("b1", "b2", "b3"), _row("c1", "c2", "c3")]
    },
    "uneven-under-a-header": {
        "header": [_row("a1", "a2")], "body": [_row("b1", "b2", "b3"), _row("c1")]
    },
    "uneven-header": {
        "header": [_row("a1", "a2", "a3"), _row("d1")], "body": [_row("b1", "b2"), _row("c1", "c2")]
    },
    "gap-under-a-header": {
        "header": [_row("a1", {"text": "a2", "colspan": 2}, "a3")],
        "body": [
            _row("b1", {"text": "b2", "rowspan": 2}),
            _row({"text": "c1", "colspan": 2}),
            _row("d1", {"text": "d2", "colspan": 2}),
        ],
    },
    "uneven-footer": {
        "body": [_row("a1", "a2")], "footer": [_row("d1", "d2", "d3"), _row("e1")]
    },
}
#: Each section is even, so the audit never refused these; TXT dropped the header.
EVEN_SECTIONS = {
    "narrow-header": {"header": [_row("a1", "a2")], "body": [_row("b1", "b2", "b3")]},
    "wide-header": {
        "header": [_row("a1", "a2", "a3"), _row("d1", "d2", "d3")], "body": [_row("b1", "b2")]
    },
}
RENDERERS = {
    "txt": lambda document: "\n".join(document_to_txt_lines(document)),
    "html": lambda document: html.unescape(re.sub(r"<[^>]+>", " ", document_to_html(document))),
    "docx": lambda document: json.dumps(build_pandoc_ast(document, target_format="docx")["blocks"]),
    "pdf_ua": lambda document: json.dumps(build_pandoc_ast(document, target_format="pdf_ua")["blocks"]),
}


@pytest.mark.parametrize("format_name", RENDERERS)
@pytest.mark.parametrize("name", [*UNEVEN, *EVEN_SECTIONS])
def test_every_cell_reaches_every_format(name, format_name):
    table = {**UNEVEN, **EVEN_SECTIONS}[name]
    cells = [cell["text"] for section in table.values() for row in section for cell in row["cells"]]

    text = RENDERERS[format_name](_table(table))

    assert [cell for cell in cells if not re.search(rf"\b{cell}\b", text)] == []


@pytest.mark.parametrize("name", UNEVEN)
def test_uneven_rows_are_a_warning(name):
    document = _table(UNEVEN[name])

    report = audit_canonical_document(document)

    assert report["BLOCKER"] == validate_canonical_document(document) == []
    found = [kwargs for msgid, kwargs in report["WARNING"] if msgid == MSG_TABLE_AST_WIDTH_INCONSISTENT]
    assert found and {item["block_id"] for item in found} == {"b"}


def test_the_warning_names_the_rows_that_differ_from_the_first():
    report = audit_canonical_document(_table(UNEVEN["short-middle-row"]))

    assert (
        MSG_TABLE_AST_WIDTH_INCONSISTENT, {"section_name": "body", "block_id": "b", "row_index": 1}
    ) in report["WARNING"]


@pytest.mark.parametrize("table, msgid", [
    ({"header": [_row("a"), _row("b", "c")], "body": []}, MSG_TABLE_AST_NO_BODY),
    ({"body": [_row("a"), {"cells": [{"text": None}, {"text": "b"}]}]}, MSG_TABLE_AST_CELL_NO_TEXT),
])
def test_a_malformed_table_still_blocks(table, msgid):
    report = audit_canonical_document(_document(type="table", table_ast=table))

    assert msgid in [finding for finding, _ in report["BLOCKER"]]


def test_code_without_indentation_is_a_warning():
    document = _document(type="code", text="import os\nimport sys\nimport json\nprint(os.name)")

    report = audit_canonical_document(document)

    assert report["BLOCKER"] == []
    assert (MSG_INCONSISTENT_CODE_INDENT, {"block_id": "b"}) in report["WARNING"]


def test_indented_code_has_no_warning():
    document = _document(type="code", text="def f():\n    return 1\nprint(f())\nprint(2)")

    assert audit_canonical_document(document) == {"BLOCKER": [], "WARNING": []}


def test_a_header_that_labels_no_row_has_its_own_lines_in_txt():
    assert linearize_table_for_text({"table_ast": EVEN_SECTIONS["wide-header"]}) == [
        "a1 | a2 | a3", "d1 | d2 | d3", "Row 1: b1 | b2",
    ]


def test_a_header_that_labels_a_row_is_not_repeated():
    table = {"header": [_row("a1", "a2")], "body": [_row("b1", "b2"), _row("c1")]}

    assert linearize_table_for_text({"table_ast": table}) == ["Row 1: a1: b1; a2: b2", "Row 2: c1"]


#: The reading of #1307: uneven rows padded into one grid of five columns.
PADDED = {
    "header": [_row("Stage", "Owner", "", "", "Deadline")],
    "body": [_row("Collect", "", "Team A", "", "2 days"), _row("Analyse", "Team B", "", "5 days", "")],
}


def _doubtful(table_ast):
    findings = audit_canonical_document(_table(table_ast))
    assert findings["BLOCKER"] == []
    return [msgid for msgid, _ in findings["WARNING"]].count(MSG_TABLE_AST_WIDTH_INCONSISTENT)


def test_text_under_a_column_without_a_header_is_one_warning():
    assert _doubtful(PADDED) == 1


@pytest.mark.parametrize("table", [
    pytest.param({"header": [_row("", "2024", "2025")], "body": [_row("Sul", "1", "2")]}, id="row-labels"),
    pytest.param({"header": [_row("", "", "")], "body": [_row("a", "b", "c")]}, id="no-header-text"),
    pytest.param({"header": [_row("a", "", "c")], "body": [_row("1", "", "3")]}, id="empty-column"),
    pytest.param(
        {"header": [_row("a", "", "c")], "body": [_row({"text": "1", "colspan": 2}, "3")]}, id="span"
    ),
    pytest.param(
        {"header": [_row("a", {"text": "b", "colspan": 2})], "body": [_row("1", "2", "3")]},
        id="spanning-header",
    ),
])
def test_an_unnamed_column_with_a_good_reason_has_no_warning(table):
    assert _doubtful(table) == 0


def _at(text, column):
    return {"text": text, "metadata": {"column_index": column}}


GROUPS = _row({"text": "G", "colspan": 2}, "X")


@pytest.mark.parametrize(("table", "warnings"), [
    # A level that names the column is enough, whichever it is.
    pytest.param({"header": [GROUPS, _row("a", "b", "")], "body": [_row("1", "2", "3")]}, 0, id="two-levels"),
    pytest.param(
        {
            "header": [_row({"text": "N", "rowspan": 2}, {"text": "V", "colspan": 2}), _row("x", "y")],
            "body": [_row("1", "2", "3")],
        }, 0, id="header-rowspan",
    ),
    pytest.param(
        {"header": [_row("G", "", "X"), _row("a", "", "")], "body": [_row("1", "2", "3")]}, 1,
        id="unnamed-in-both-levels",
    ),
    pytest.param(
        {
            "header": [_row("a", "", "c")],
            "body": [_row("1", {"text": "2", "rowspan": 2}, "3"), _row("4", "6")],
        }, 1, id="body-rowspan",
    ),
    pytest.param(
        {"header": [_row(_at("a", 0), _at("c", 2))], "body": [_row(_at("1", 0), _at("3", 2))]}, 0,
        id="positions-that-agree",
    ),
    # Both rows have two cells, so only the positions tell them apart.
    pytest.param(
        {"header": [_row(_at("a", 0), _at("c", 2))], "body": [_row(_at("1", 0), _at("2", 1))]}, 1,
        id="positions-that-differ",
    ),
])
def test_spans_levels_and_positions_decide_which_column_is_unnamed(table, warnings):
    assert _doubtful(table) == warnings


def _headed(*texts):
    return _row(*({"text": text, "header": True} for text in texts))


@pytest.mark.parametrize(("body", "warnings"), [
    # Docling's reading of a header of three columns over a row of five cells.
    ([
        _row("Stage", "Owner", "", "", "Deadline"),
        _row("Collect", "", "Team A", "", "2 days"),
        _row("Analyse", "Team B", "", "Team C 5 days", "Urgent"),
    ], 1),
    ([_headed("a", "", "c"), _row("1", "2", "3")], 1),
    ([_row("a", "b", "c"), _row("1", "2", "3")], 0),
    # The first column holds the row headers, so no row is a header.
    ([
        _row({"text": "a", "header": True, "scope": "row"}, "", "x"),
        _row({"text": "b", "header": True, "scope": "row"}, "1", "y"),
    ], 0),
    ([_row("a", "", "c")], 0),
], ids=["read-as-body", "marked-cells", "all-named", "row-headers", "one-row"])
def test_the_first_row_is_examined_as_the_header_the_exports_make_of_it(body, warnings):
    assert _doubtful({"body": body}) == warnings


def _tall(text, rows=2):
    return {"text": text, "rowspan": rows}


@pytest.mark.parametrize(("table", "warnings"), [
    # The exports take the first row as the header, and the cell below loses its column.
    ({"body": [_row(_tall("a"), "", "c"), _row("1", "")]}, 1),
    ({"body": [_row(_tall("a"), "b", "c"), _row("1", "2")]}, 1),
    ({"header": [_row(_tall("a"), "b")], "body": [_row("1")]}, 1),
    # Both ends of the span are in one section.
    ({"header": [_row(_tall("a"), "b"), _row("c")], "body": [_row("1", "2")]}, 0),
    ({"body": [_row("a", "b"), _row(_tall("1"), "2"), _row("3")]}, 0),
    # The span is too long, but the rows below are full or say where their cells are.
    ({"header": [_row(_tall("a"), "b")], "body": [_row("1", "2")]}, 0),
    ({"header": [_row(_tall("a"), "b")], "body": [_row(_at("1", 1))]}, 0),
], ids=["unnamed", "all-named", "marked", "in-header", "in-body", "full-rows", "positions"])
def test_a_header_cell_that_spans_into_the_body_is_one_warning(table, warnings):
    assert _doubtful(table) == warnings


@pytest.mark.parametrize("section", ["header", "body"])
def test_the_finding_names_the_section_that_holds_the_header_row(section):
    rows = [*PADDED["header"], *PADDED["body"]]
    table = PADDED if section == "header" else {"body": rows}

    [found] = [
        kwargs for msgid, kwargs in audit_canonical_document(_table(table))["WARNING"]
        if msgid == MSG_TABLE_AST_WIDTH_INCONSISTENT
    ]
    assert (found["section_name"], found["row_index"]) == (section, 0)


@pytest.mark.parametrize("section", ["header", "body"])
@pytest.mark.parametrize("cell", [
    None, 3, {}, {"text": None}, {"text": "x", "metadata": None}, {"text": "x", "colspan": 0},
    {"text": "x", "colspan": "2"}, {"text": "x", "colspan": 5000}, {"text": "x", "rowspan": 99999},
    _at("x", -1), _at("x", "1"),
], ids=repr)
def test_the_audit_reports_a_malformed_table_instead_of_failing(section, cell):
    table = {"header": [_row("a", "b")], "body": [_row("1", "2")]}
    table[section] = [{"cells": [{"text": "a"}, cell]}]

    audit_canonical_document(_document(type="table", table_ast=table))


@pytest.mark.parametrize("table", [
    {"header": ["x"], "body": [_row("1")]},
    {"header": {"a": 1}, "body": [_row("1")]},
    {"header": [_row("a")], "body": [{"cells": None}]},
    {"header": [_row("a")], "body": [_row("1")] * 10001},
], ids=["row-text", "header-object", "no-cells", "too-many-rows"])
def test_the_audit_survives_malformed_rows(table):
    audit_canonical_document(_document(type="table", table_ast=table))


@pytest.mark.parametrize(("language", "caption", "expected"), [
    ("pt-BR", "Prazos", ["Tabela: Prazos", "Linha 1: a: 1", "Rodapé: fim"]),
    ("pt_br", "Tabela 1. Prazos", ["Tabela 1. Prazos", "Linha 1: a: 1", "Rodapé: fim"]),
    ("pt", "Quadro 2: Prazos", ["Quadro 2: Prazos", "Linha 1: a: 1", "Rodapé: fim"]),
    ("en", "Table 1. Dates", ["Table 1. Dates", "Row 1: a: 1", "Footer: fim"]),
    ("en-US", "Dates", ["Table: Dates", "Row 1: a: 1", "Footer: fim"]),
    ("pt", "Tabela:Prazos", ["Tabela:Prazos", "Linha 1: a: 1", "Rodapé: fim"]),
    ("en", "TABLE 1:Dates", ["TABLE 1:Dates", "Row 1: a: 1", "Footer: fim"]),
    ("pt", "Quadro-resumo", ["Tabela: Quadro-resumo", "Linha 1: a: 1", "Rodapé: fim"]),
    (None, "Tablets sold", ["Table: Tablets sold", "Row 1: a: 1", "Footer: fim"]),
])
def test_the_labels_of_a_table_in_txt(language, caption, expected):
    document = _table({
        "caption": caption, "header": [_row("a")], "body": [_row("1")], "footer": [_row("fim")]
    })
    document["language"] = language

    assert document_to_txt_lines(document)[-3:] == expected
