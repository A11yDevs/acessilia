"""A table or a code block that looks misread is delivered, and the document says where (#1282, #1283)."""

from __future__ import annotations

import json

import pytest
from assembly_support import delivered
from canonical_export_support import VERSIONS as EXPORT_VERSIONS
from canonical_prepare_support import VERSIONS as ASSEMBLY_VERSIONS
from core_config_support import export_config, toolbox_config
from pddl_support import build_element, build_manifest

from acessilia_core.export.canonical_export import (
    SUPPORTED_EXPORT_VERSIONS,
    SUPPORTED_RENDER_VERSIONS,
)
from acessilia_core.export.pandoc_exporter import export_accessible_document
from acessilia_core.i18n import reset_request_locale, set_request_locale
from acessilia_core.manifest.models import Provenance
from acessilia_core.manifest.toolbox_fusion_candidate import (
    SUPPORTED_DOCSTRUCT_VERSIONS,
)
from acessilia_core.pipeline.assembly import SUPPORTED_ASSEMBLY_VERSIONS
from acessilia_core.pipeline.delivery import ExecutedRun
from acessilia_core.pipeline.validators import reading_warnings
from acessilia_sdk.toolbox.text_normalization import SUPPORTED_RUNTIMES


@pytest.fixture(autouse=True)
def english():
    token = set_request_locale("en")
    yield
    reset_request_locale(token)


def _element(element_id, kind, page, order, **fields):
    element = build_element(element_id, kind, reading_order=order, **fields)
    element.page_number = page
    element.provenance = [Provenance(page_number=page)]
    return element


def _table(element_id, page, order, *widths):
    body = [
        {"cells": [{"text": f"{element_id}r{row}c{column}"} for column in range(width)]}
        for row, width in enumerate(widths)
    ]
    return _element(element_id, "table", page, order, metadata={"table_ast": {"body": body}})


FLAT_CODE = "import os\nimport sys\nimport json\nprint(os.name)"


def _run(*elements):
    return ExecutedRun(build_manifest(list(elements), []), {})


def _misread():
    return _run(
        _table("t1", 3, 1, 2, 3, 1),
        _table("t2", 31, 2, 3, 2),
        _table("t3", 7, 3, 2, 2),
        _element("c1", "code", 22, 4, text=FLAT_CODE),
    )


@pytest.mark.parametrize("marked", [True, False], ids=["marked-header", "header-read-as-body"])
def test_a_table_read_into_a_grid_with_unnamed_columns_is_reported(marked):
    """The case of #1307: every row has five cells, two of them under no header."""
    def row(*texts, **extra):
        return {"cells": [{"text": text, **extra} for text in texts]}

    tree = {
        "header": [row("Stage", "Owner", "", "", "Deadline", header=True, scope="col")],
        "body": [row("Collect", "", "Team A", "", "2 days"), row("Analyse", "Team B", "", "Team C 5 days", "Urgent")],
    }
    if not marked:
        tree = {"body": [row("Stage", "Owner", "", "", "Deadline"), *tree["body"]]}
    table = _element("t1", "table", 2, 1, metadata={"table_ast": tree})

    assert delivered(_run(table)).document["technical_warnings"] == [
        "1 table was delivered as read, but its rows and columns do not line up: a cell may be under "
        "the wrong column. Check page 2 of the original."
    ]


def test_the_document_says_what_to_check_and_where():
    warnings = delivered(_misread()).document["technical_warnings"]

    assert warnings == [
        (
            "2 tables were delivered as read, but their rows and columns do not line up: a cell may be "
            "under the wrong column. Check pages 3, 31 of the original."
        ),
        (
            "1 code block was delivered without indentation, which may have been lost in reading. "
            "Check page 22 of the original."
        ),
    ]


def test_the_email_repeats_the_warnings_of_the_document():
    # The worker calls ``reading_warnings`` on the delivered document.
    document = json.loads(json.dumps(delivered(_misread()).document))

    assert reading_warnings(document) == document["technical_warnings"]
    # A document stored before 0.3.78 has no such warning, or no list at all.
    del document["technical_warnings"]
    assert len(reading_warnings(document)) == 2


def test_a_page_with_two_misread_tables_is_named_once():
    warnings = delivered(_run(_table("t1", 3, 1, 2, 3), _table("t2", 3, 2, 3, 2))).document[
        "technical_warnings"
    ]

    assert len(warnings) == 1
    assert warnings[0].startswith("2 tables") and warnings[0].endswith("Check page 3 of the original.")


def test_every_contract_accepts_the_same_newest_docstruct():
    accepted = {
        "assembly": [row[-1] for row in SUPPORTED_ASSEMBLY_VERSIONS],
        "export": [row[-1] for row in SUPPORTED_EXPORT_VERSIONS],
        "render": [row[-1] for row in SUPPORTED_RENDER_VERSIONS],
        "fusion": SUPPORTED_DOCSTRUCT_VERSIONS,
        "text": [row[-1] for row in SUPPORTED_RUNTIMES],
    }
    newest = {
        name: max(versions, key=lambda version: tuple(map(int, version.split("."))))
        for name, versions in accepted.items()
    }

    assert len(set(newest.values())) == 1, newest


def test_the_warning_is_in_the_language_of_the_job():
    token = set_request_locale("pt_BR")
    try:
        warnings = delivered(_run(_table("t1", 3, 1, 2, 3))).document["technical_warnings"]
    finally:
        reset_request_locale(token)

    assert len(warnings) == 1
    assert "3" in warnings[0] and "original" in warnings[0]
    assert "table" not in warnings[0] and "Check" not in warnings[0]


def test_a_regular_document_has_no_warning():
    run = _run(_table("t1", 1, 1, 2, 2), _element("p", "paragraph", 1, 2, text="Text"))

    assert delivered(run).document["technical_warnings"] == []


def test_a_block_without_a_page_is_still_reported():
    block = {"id": "b", "type": "code", "text": FLAT_CODE}
    document = {
        "schema_version": "1.0.0", "id": "d", "title": "T", "language": "en",
        "sections": [{"id": "s", "title": "S", "level": 1, "blocks": [block]}],
    }

    assert reading_warnings(document) == [
        "1 code block was delivered without indentation, which may have been lost in reading."
    ]


@pytest.mark.parametrize("format_name", ["txt", "html", "docx", "pdf_ua"])
def test_the_file_is_exported_with_every_cell(tmp_path, format_name):
    document = delivered(_misread()).document

    output = export_accessible_document(
        document, tmp_path / "file", format_name=format_name,
        export=export_config(), toolbox=toolbox_config(),
    )

    # The stand-in's DOCX and PDF/UA hold the Pandoc AST, whose words are separate nodes.
    text = output.read_bytes().decode("utf-8", errors="ignore")
    cells = [f"t1r{row}c{column}" for row, width in enumerate((2, 3, 1)) for column in range(width)]
    assert [cell for cell in cells if cell not in text] == []
    assert "import json" in text


@pytest.mark.parametrize("format_name", ["txt", "html", "docx", "pdf_ua"])
@pytest.mark.parametrize(
    ("composition", "docstruct"),
    [("1.0.0", "0.6.4"), ("1.0.0", "0.6.5"), ("1.0.0", "0.6.6"), ("1.1.0", "0.6.6"), ("1.1.0", "0.6.7"), ("1.1.0", "0.6.8")],
)
def test_the_core_accepts_a_toolbox_before_and_after_the_update(
    tmp_path, monkeypatch, composition, docstruct, format_name
):
    monkeypatch.setitem(ASSEMBLY_VERSIONS, "composition", f"canonical-prepare/{composition}")
    monkeypatch.setitem(ASSEMBLY_VERSIONS, "docstruct", docstruct)
    monkeypatch.setitem(EXPORT_VERSIONS, "docstruct", docstruct)

    document = delivered(_run(_table("t1", 1, 1, 2, 2))).document
    output = export_accessible_document(
        document, tmp_path / "file", format_name=format_name,
        export=export_config(), toolbox=toolbox_config(),
    )

    assert output.is_file()


@pytest.mark.parametrize("format_name", ["txt", "html"])
def test_a_caption_read_as_its_own_element_is_printed_once_as_the_tables(tmp_path, format_name):
    caption = build_element("c1", "caption", text="Samples-of-water")
    caption.parent_id = "t1"
    document = delivered(_run(caption, _table("t1", 1, 1, 2, 2))).document

    output = export_accessible_document(
        document, tmp_path / "file", format_name=format_name,
        export=export_config(), toolbox=toolbox_config(),
    )

    [table] = [block for section in document["sections"] for block in section["blocks"]]
    assert table["type"] == "table" and table["table_ast"]["caption"] == "Samples-of-water"
    text = output.read_bytes().decode("utf-8", errors="ignore")
    assert text.count("Samples-of-water") == 1
