"""A table or a code block that looks misread is delivered, and the document says where (#1282, #1283)."""

from __future__ import annotations

import pytest
from assembly_support import delivered
from canonical_export_support import VERSIONS as EXPORT_VERSIONS
from canonical_prepare_support import VERSIONS as ASSEMBLY_VERSIONS
from core_config_support import export_config, toolbox_config
from pddl_support import build_element, build_manifest

from acessilia_core.export.pandoc_exporter import export_accessible_document
from acessilia_core.i18n import reset_request_locale, set_request_locale
from acessilia_core.manifest.models import Provenance
from acessilia_core.pipeline.delivery import ExecutedRun
from acessilia_core.pipeline.validators import reading_warnings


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


def test_the_document_says_what_to_check_and_where():
    warnings = delivered(_misread()).document["technical_warnings"]

    assert warnings == [
        (
            "2 tables were delivered as read, with rows of different widths: a cell may be under the "
            "wrong column. Check pages 3, 31 of the original."
        ),
        (
            "1 code block was delivered without indentation, which may have been lost in reading. "
            "Check page 22 of the original."
        ),
    ]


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
@pytest.mark.parametrize("docstruct", ["0.6.4", "0.6.5"])
def test_the_core_accepts_a_toolbox_before_and_after_the_update(
    tmp_path, monkeypatch, docstruct, format_name
):
    monkeypatch.setitem(ASSEMBLY_VERSIONS, "docstruct", docstruct)
    monkeypatch.setitem(EXPORT_VERSIONS, "docstruct", docstruct)

    document = delivered(_run(_table("t1", 1, 1, 2, 2))).document
    output = export_accessible_document(
        document, tmp_path / "file", format_name=format_name,
        export=export_config(), toolbox=toolbox_config(),
    )

    assert output.is_file()
