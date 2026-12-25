"""Replay an actual Toolbox adapter output through Core and real exporters.

The fixture was generated from provider-shaped synthetic Docling data, not
from live inference. It preserves the cross-project normalization contract.
"""

import json
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

import pytest
from structure_arrange_support import build_processing_manifest

from acessilia_core.export.exporters.docx_exporter import export_docx
from acessilia_core.export.exporters.txt_exporter import export_txt
from acessilia_core.manifest.schema import validate_manifest
from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction
from acessilia_core.pipeline.canonical_builder import build_canonical_document
from acessilia_core.pipeline.payload import _manifest_pages_to_payload
from acessilia_core.pipeline.validators import validate_canonical_document
from docstruct.tables.ast import rows_from_table_ast
from tests.core_config_support import export_config, toolbox_config


def test_toolbox_contract_retains_order_tables_and_math_through_exports(tmp_path, monkeypatch):
    response = json.loads(
        (Path(__file__).parent / "fixtures/toolbox-v2-contract.json").read_text()
    )
    source = tmp_path / "sample.pdf"
    source.write_bytes(b"%PDF-test")
    now = datetime.now(timezone.utc)
    extraction = ToolboxExtraction(
        document=response,
        version="synthetic-v2",
        started_at=now,
        completed_at=now,
        duration_ms=0,
        configuration={},
    )
    manifest = build_processing_manifest(source, extraction, language="en-US")
    assert [element.type for element in manifest.elements] == [
        "paragraph",
        "table",
        "picture",
        "paragraph",
        "formula",
    ]
    # The formula was read: the text layer alone is delivered as text.
    manifest.elements[-1].metadata["formula_recognition"] = {"method": "math.recognize"}
    pages = _manifest_pages_to_payload(manifest)
    canonical = build_canonical_document(
        {"pages": pages, "text": "synthetic"}, language="en-US",
        toolbox=toolbox_config(),
    )
    assert validate_canonical_document(canonical) == []
    blocks = [block for section in canonical["sections"] for block in section["blocks"]]
    table = next(block for block in blocks if block["type"] == "table")
    assert rows_from_table_ast(table["table_ast"]) == [
        ["Name", "Age", "City"],
        ["Ana", "", "Recife"],
    ]
    formula = next(block for block in blocks if block["type"] == "math")
    assert formula["text"] == "x=1"
    text_path = export_txt(canonical, tmp_path / "sample.txt", toolbox=toolbox_config())
    text = text_path.read_text()
    assert (
        text.index("Before table") < text.index("Recife") < text.index("After picture")
    )
    # DOCX renders on the Toolbox: check the table reaches the AST it receives.
    sent = []

    def fake_toolbox(ast, output_path, *, lang, toolbox):
        sent.append(ast)
        output_path.write_bytes(b"PK\x03\x04")
        return {}

    monkeypatch.setattr("acessilia_core.export.pandoc_exporter.toolbox_export_docx", fake_toolbox)
    export_docx(canonical, tmp_path / "sample.docx", export=export_config(), toolbox=toolbox_config())
    [ast] = sent
    [table] = [block for block in ast["blocks"] if block["t"] == "Table"]
    rendered = json.dumps(table, ensure_ascii=False)
    assert rendered.index("Ana") < rendered.index("Recife")


@pytest.mark.parametrize("provider", ["docling", "mineru", "pymupdf", "custom-provider"])
def test_toolbox_manifest_preserves_provider_and_input(tmp_path, provider):
    response = json.loads(
        (Path(__file__).parent / "fixtures/toolbox-v2-contract.json").read_text()
    )
    response["document"]["extractor"]["name"] = provider
    original = deepcopy(response)
    assert validate_manifest(response["document"]) == []
    source = tmp_path / "local.pdf"
    source.write_bytes(b"%PDF-local")
    now = datetime.now(timezone.utc)
    extraction = ToolboxExtraction(
        document=response,
        version="provider-version",
        started_at=now,
        completed_at=now,
        duration_ms=5,
        configuration={"toolbox_provider": provider},
    )
    manifest = build_processing_manifest(source, extraction)
    assert manifest.extractor.name == provider
    assert manifest.source.filename == "local.pdf"
    assert response == original
