"""Regression cases for structured table export."""

from acessilia_core.agents.output_schemas import DataOutput
from docstruct.export.html import document_to_html
from docstruct.export.pandoc_ast import build_pandoc_ast
from docstruct.export.txt import document_to_txt_lines
from docstruct.tables.ast import effective_section_row_widths, normalize_table_ast
from docstruct.tables.structured import table_ast_from_structured_rows


def _document_with_table(table_ast: dict) -> dict:
    return {
        "title": "Tabela de teste",
        "sections": [
            {"blocks": [{"id": "table-1", "type": "table", "table_ast": table_ast}]}
        ],
    }


def _render_table(document: dict) -> str:
    html = document_to_html(document, profile="html")
    start = html.index('<table id="table-1">')
    end = html.index("</table>", start) + len("</table>")
    return html[start:end]


def _pandoc_table(document: dict) -> dict:
    return next(
        block
        for block in build_pandoc_ast(document)["blocks"]
        if block["t"] == "Table"
    )


def test_offset_row_headers_keep_data_cells_out_of_table_header() -> None:
    table_ast = {
        "body": [
            {
                "cells": [
                    {"text": "1"},
                    {"text": "Bélgica", "header": True, "scope": "row"},
                    {"text": "Bruxelas"},
                ]
            },
            {
                "cells": [
                    {"text": "2"},
                    {"text": "França", "header": True, "scope": "row"},
                    {"text": "Paris"},
                ]
            },
        ]
    }
    expected_html = (
        '<table id="table-1"><tbody>'
        '<tr><td>1</td><th scope="row">Bélgica</th><td>Bruxelas</td></tr>'
        '<tr><td>2</td><th scope="row">França</th><td>Paris</td></tr>'
        "</tbody></table>"
    )
    document = _document_with_table(table_ast)
    pandoc_table = _pandoc_table(document)
    actual = {
        "html": _render_table(document),
        "pandoc_header_rows": len(pandoc_table["c"][3][1]),
        "pandoc_body_rows": len(pandoc_table["c"][4][0][3]),
        "txt": document_to_txt_lines(document),
    }
    expected = {
        "html": expected_html,
        "pandoc_header_rows": 0,
        "pandoc_body_rows": 2,
        "txt": ["Row 1: 1 | Bélgica | Bruxelas", "Row 2: 2 | França | Paris"],
    }

    assert actual == expected, (
        f"Entrada (table_ast): {table_ast!r}\n"
        f"Esperado: {expected!r}\n"
        f"Obtido: {actual!r}"
    )


def test_mixed_inferred_header_row_preserves_unmarked_data_cell() -> None:
    output = DataOutput(
        kind="table",
        rows=[
            {"cells": [{"text": ""}, {"text": "Valor", "header": True, "scope": "col"}]},
            {"cells": [{"text": "Janeiro", "header": True, "scope": "row"}, {"text": "10"}]},
            {"cells": [{"text": "Fevereiro", "header": True, "scope": "row"}, {"text": "12"}]},
        ],
        language="pt-BR",
        confidence=0.9,
    )
    document = _document_with_table(
        table_ast_from_structured_rows(
            [row.cells for row in output.rows],
            caption=output.caption,
            notes=output.notes,
            warnings=output.warnings,
        )
    )

    assert _render_table(document) == (
        '<table id="table-1">'
        '<thead><tr><td></td><th scope="col">Valor</th></tr></thead>'
        '<tbody>'
        '<tr><th scope="row">Janeiro</th><td>10</td></tr>'
        '<tr><th scope="row">Fevereiro</th><td>12</td></tr>'
        '</tbody></table>'
    )


def test_legacy_rows_still_infer_column_header_cells() -> None:
    document = _document_with_table({})
    document["sections"][0]["blocks"][0] = {
        "id": "table-1",
        "type": "table",
        "rows": [["Mês", "Valor"], ["Janeiro", "10"]],
    }

    assert _render_table(document) == (
        '<table id="table-1">'
        '<thead><tr><th scope="col">Mês</th><th scope="col">Valor</th></tr></thead>'
        '<tbody><tr><td>Janeiro</td><td>10</td></tr></tbody>'
        '</table>'
    )
    pandoc_table = _pandoc_table(document)
    assert len(pandoc_table["c"][3][1]) == 1
    assert len(pandoc_table["c"][4][0][3]) == 1


def test_explicit_unmarked_header_row_still_uses_column_header_cells() -> None:
    document = _document_with_table({
        "header": [{"cells": [{"text": "Mês"}, {"text": "Valor"}]}],
        "body": [{"cells": [{"text": "Janeiro"}, {"text": "10"}]}],
    })

    assert _render_table(document) == (
        '<table id="table-1">'
        '<thead><tr><th scope="col">Mês</th><th scope="col">Valor</th></tr></thead>'
        '<tbody><tr><td>Janeiro</td><td>10</td></tr></tbody>'
        '</table>'
    )


def test_explicit_data_cell_in_header_row_remains_data() -> None:
    document = _document_with_table({
        "header": [{"cells": [
            {"text": "", "header": False},
            {"text": "Valor", "header": True, "scope": "col"},
        ]}],
        "body": [{"cells": [{"text": "Janeiro", "scope": "row"}, {"text": "10"}]}],
    })

    assert _render_table(document) == (
        '<table id="table-1">'
        '<thead><tr><td></td><th scope="col">Valor</th></tr></thead>'
        '<tbody><tr><th scope="row">Janeiro</th><td>10</td></tr></tbody>'
        '</table>'
    )


def test_empty_row_remains_between_rows_with_rowspan() -> None:
    table_ast = {
        "header": [
            {"cells": [{"text": "H1", "scope": "col"}, {"text": "H2", "scope": "col"}]}
        ],
        "body": [
            {"cells": [{"text": "A", "rowspan": 2}, {"text": "B"}]},
            {"cells": [{"text": ""}]},
            {"cells": [{"text": "C"}, {"text": "D"}]},
        ],
    }
    expected_html = (
        '<table id="table-1">'
        '<thead><tr><th scope="col">H1</th><th scope="col">H2</th></tr></thead>'
        '<tbody><tr><td rowspan="2">A</td><td>B</td></tr>'
        '<tr><td></td></tr><tr><td>C</td><td>D</td></tr></tbody>'
        "</table>"
    )
    document = _document_with_table(table_ast)
    normalized = normalize_table_ast(table_ast)
    assert normalized is not None
    pandoc_table = _pandoc_table(document)
    actual = {
        "html": _render_table(document),
        "widths": effective_section_row_widths(normalized["body"]),
        "pandoc_body_rows": len(pandoc_table["c"][4][0][3]),
        "pandoc_columns": len(pandoc_table["c"][2]),
        "txt": document_to_txt_lines(document),
    }
    expected = {
        "html": expected_html,
        "widths": [2, 2, 2],
        "pandoc_body_rows": 3,
        "pandoc_columns": 2,
        "txt": [
            "Row 1: H1: A; H2: B",
            "Row 2: H1: A; H2: ",
            "Row 3: H1: C; H2: D",
        ],
    }

    assert actual == expected, (
        f"Entrada (table_ast): {table_ast!r}\n"
        f"Esperado: {expected!r}\n"
        f"Obtido: {actual!r}"
    )

def test_benchmark_renderers_preserve_mixed_header_cells() -> None:
    from docstruct.export.markdown import render_table as _render_table
    from scripts.bench.core import table_ast_to_html

    table_ast = {
        "header": [{"cells": [{"text": ""}, {"text": "Valor", "header": True, "scope": "col"}]}],
        "body": [{"cells": [{"text": "Janeiro", "header": True, "scope": "row"}, {"text": "10"}]}],
    }

    assert table_ast_to_html(table_ast) == (
        '<table><tr><td></td><th scope="col">Valor</th></tr>'
        '<tr><th scope="row">Janeiro</th><td>10</td></tr></table>'
    )
    assert _render_table({"table_ast": table_ast}) == (
        '<table><thead><tr><td></td><th scope="col">Valor</th></tr></thead>'
        '<tbody><tr><th scope="row">Janeiro</th><td>10</td></tr></tbody></table>'
    )


def test_benchmark_renderers_keep_unmarked_header_cells() -> None:
    from docstruct.export.markdown import render_table as _render_table
    from scripts.bench.core import table_ast_to_html

    table_ast = {
        "header": [{"cells": [{"text": "Mês"}, {"text": "Valor"}]}],
        "body": [{"cells": [{"text": "Janeiro"}, {"text": "10"}]}],
    }

    assert table_ast_to_html(table_ast) == (
        '<table><tr><th scope="col">Mês</th><th scope="col">Valor</th></tr>'
        '<tr><td>Janeiro</td><td>10</td></tr></table>'
    )
    assert _render_table({"table_ast": table_ast}) == (
        '<table><thead><tr><th scope="col">Mês</th><th scope="col">Valor</th></tr></thead>'
        '<tbody><tr><td>Janeiro</td><td>10</td></tr></tbody></table>'
    )


def test_markdown_header_row_with_every_cell_flagged_false_uses_column_headers() -> None:
    from docstruct.export.markdown import render_table as _render_table

    # Providers that do not detect header cells flag every cell header=False
    # (BHS 0.2.0); the <thead> row must still carry column headers.
    table_ast = {
        "header": [{"cells": [{"text": "Curso", "header": False}, {"text": "2026", "header": False}]}],
        "body": [{"cells": [{"text": "Letras", "header": False}, {"text": "71", "header": False}]}],
    }

    assert _render_table({"table_ast": table_ast}) == (
        '<table><thead><tr><th scope="col">Curso</th><th scope="col">2026</th></tr></thead>'
        '<tbody><tr><td>Letras</td><td>71</td></tr></tbody></table>'
    )


def test_markdown_explicit_data_cell_in_marked_header_row_remains_data() -> None:
    from docstruct.export.markdown import render_table as _render_table

    table_ast = {
        "header": [{"cells": [{"text": "Curso", "header": 1}, {"text": "nota", "header": False}]}],
        "body": [{"cells": [{"text": "Letras"}, {"text": "71"}]}],
    }

    assert _render_table({"table_ast": table_ast}) == (
        '<table><thead><tr><th scope="col">Curso</th><td>nota</td></tr></thead>'
        '<tbody><tr><td>Letras</td><td>71</td></tr></tbody></table>'
    )


def test_explicit_full_row_replaces_conflicting_rowspan():
    from docstruct.tables.ast import linearize_table_for_text
    table = {"header": [{"cells": [{"text": "H1"}, {"text": "H2"}]}], "body": [
        {"cells": [{"text": "A", "rowspan": 2}, {"text": "B"}]},
        {"cells": [{"text": "C"}, {"text": "D"}]},
        {"cells": [{"text": "E"}, {"text": "F"}]},
    ]}
    assert linearize_table_for_text({"table_ast": table}) == [
        "Row 1: H1: A; H2: B", "Row 2: H1: C; H2: D", "Row 3: H1: E; H2: F",
    ]


def test_promoted_header_row_with_default_cell_flags_uses_column_headers() -> None:
    """The normalizer's ``header: False``/``scope: none`` defaults are not marks.

    A Docling table without header flags has its first row promoted to the
    header; its cells still carry the defaults and must come out as column
    headers, not data cells inside <thead> (the calculus reference document).
    """
    default = {"header": False, "scope": "none"}
    document = _document_with_table({
        "body": [
            {"cells": [{"text": "h", **default}, {"text": "t", **default}]},
            {"cells": [{"text": "2", **default}, {"text": "4", **default}]},
        ],
    })

    assert _render_table(document) == (
        '<table id="table-1">'
        '<thead><tr><th scope="col">h</th><th scope="col">t</th></tr></thead>'
        '<tbody><tr><td>2</td><td>4</td></tr></tbody>'
        '</table>'
    )


def test_header_row_with_only_invalid_scopes_uses_column_headers() -> None:
    """An unknown ``scope`` is not a header mark, so it cannot leave <td> in <thead>."""
    document = _document_with_table({
        "header": [{"cells": [
            {"text": "Month", "scope": "banana"}, {"text": "Value", "scope": "banana"},
        ]}],
        "body": [{"cells": [{"text": "January"}, {"text": "10"}]}],
    })

    assert _render_table(document) == (
        '<table id="table-1">'
        '<thead><tr><th scope="col">Month</th><th scope="col">Value</th></tr></thead>'
        '<tbody><tr><td>January</td><td>10</td></tr></tbody>'
        '</table>'
    )


def test_html_table_has_cell_borders_and_scrolls_on_narrow_screens() -> None:
    html = document_to_html(
        _document_with_table({"body": [{"cells": [{"text": "a"}, {"text": "b"}]}]}),
        profile="html",
    )

    assert "th,td{border:1px solid" in html
    assert "\nth{background:" in html
    assert (
        '<div class="table-wrap" tabindex="0" role="region" aria-label="Table 1">'
        '<table id="table-1">'
    ) in html
    assert ".table-wrap{overflow-x:auto" in html
