"""DOCX export through the Toolbox (document.export.docx) from the core.

The client itself is tested in ``libs/sdk/tests/clients/test_canonical_render.py``.
These tests cover how the core builds it from the run's ``ToolboxConfig`` and
the exporter,
which renders DOCX only on the Toolbox, with no local fallback
(docs/adr/0003).
"""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest
from canonical_export_support import ast_of

from acessilia_core.export import pandoc_exporter
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.toolbox import ToolboxProviderUnavailable
from acessilia_sdk.toolbox.clients import ToolboxDocxClient
from backend.config.settings import settings
from tests.core_config_support import export_config, toolbox_config


def _export_docx(
    tmp_path: Path, document: str | dict = "# Relatório\n\nParágrafo.\n", *, enabled: bool = True
) -> Path:
    return pandoc_exporter.export_accessible_document(
        document, tmp_path / "doc.docx", format_name="docx", title="Relatório",
        export=export_config(toolbox_docx_enabled=enabled),
        toolbox=toolbox_config(),
    )


def test_client_uses_the_docx_timeout_and_provider(monkeypatch):
    monkeypatch.setattr(settings, "toolbox_timeout_seconds", 3600)
    monkeypatch.setattr(settings, "toolbox_docx_timeout_seconds", 240)
    monkeypatch.setattr(settings, "toolbox_docx_provider", "pandoc-docx")
    client = make_toolbox_client(ToolboxDocxClient, toolbox_config())
    assert client.timeout_seconds == 240
    assert client.provider == "pandoc-docx"


def test_exporter_sends_the_document_in_its_language(canonical_export, tmp_path):
    document = pandoc_exporter._ensure_document("# Report\n\nParagraph.\n", title="Report", toolbox=toolbox_config())
    document["language"] = "en-US"

    output = _export_docx(tmp_path, document)

    assert output.read_bytes().startswith(b"PK\x03\x04")
    [request] = canonical_export.requests
    assert (request["contract"], request["format"]) == ("canonical-export@2", "docx")
    assert request["authorization"]["options"] == {"lang": "en-US"}
    assert request["authorization"]["recovery"] == {"policy": "none"}


def test_the_pdf_ua_formula_budget_does_not_reach_the_docx(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(
        pandoc_exporter, "export_canonical", lambda *_a, **options: asked.append(options["recovery_attempts"])
    )
    _export_docx(tmp_path)
    assert asked == [0]


def test_the_request_leaves_out_the_pictures_and_the_run_metadata(canonical_export, tmp_path):
    document = pandoc_exporter._ensure_document("# Report\n\nParagraph.\n", title="Report", toolbox=toolbox_config())
    document["metadata"] = {"pages": ["a copy of every page"]}
    document["sections"][0]["blocks"].append(
        {"id": "i-1", "type": "image", "text": "A cat", "alt_text": "A cat",
         "metadata": {"src": "data:image/png;base64,AAAA", "width": 3}}
    )

    _export_docx(tmp_path, document)

    [request] = canonical_export.requests
    assert "metadata" not in request["document"]
    sent = json.dumps(request["document"])
    assert "base64" not in sent and "A cat" in sent and '"width": 3' in sent


def test_a_toolbox_failure_propagates_without_a_local_fallback(canonical_export, tmp_path):
    canonical_export.failure = ToolboxProviderUnavailable("docx renderer offline")

    with pytest.raises(ToolboxProviderUnavailable, match="offline"):
        _export_docx(tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_numbered_equation_reaches_the_renderer_without_unsupported_tag(tmp_path):
    from docstruct.canonical import build_canonical_document

    document = build_canonical_document("$$x=y$$", title="Equation")
    block = document["sections"][0]["blocks"][0]
    block["metadata"] = {"equation_number": "1"}
    ast = ast_of(_export_docx(tmp_path, document).read_bytes())
    span = ast["blocks"][0]["c"][0]
    assert span["c"][1][0]["c"][1] == r"x=y\qquad\text{(1)}"


def test_the_format_is_unavailable_when_disabled(canonical_export, tmp_path):
    with pytest.raises(RuntimeError, match="TOOLBOX_DOCX_ENABLED=false"):
        _export_docx(tmp_path, enabled=False)
    assert canonical_export.requests == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, True), ("true", True), ("SIM", True), ("false", False), ("0", False)],
)
def test_toolbox_docx_enabled_is_parsed_from_the_environment(monkeypatch, raw, expected):
    from backend.config.settings import Settings

    if raw is None:
        monkeypatch.delenv("TOOLBOX_DOCX_ENABLED", raising=False)
    else:
        monkeypatch.setenv("TOOLBOX_DOCX_ENABLED", raw)
    assert Settings().toolbox_docx_enabled is expected


def test_the_python_docx_renderer_is_gone():
    assert not list((Path(pandoc_exporter.__file__).parent / "renderers").glob("*.py"))
    root = Path(__file__).resolve().parents[1]
    dependencies = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    project = dependencies["project"]
    declared = project["dependencies"] + [
        requirement
        for group in project.get("optional-dependencies", {}).values()
        for requirement in group
    ]
    assert not any(re.match(r"python-docx\b", requirement) for requirement in declared)
    assert 'name = "python-docx"' not in (root / "uv.lock").read_text(encoding="utf-8")


def test_the_destination_directory_is_created(tmp_path):
    output = pandoc_exporter.export_accessible_document(
        "# Relatório\n", tmp_path / "missing" / "doc.docx", format_name="docx",
        export=export_config(),
        toolbox=toolbox_config(),
    )
    assert output.is_file()


def test_the_format_needs_the_run_export_config(canonical_export, tmp_path):
    """No fallback to the settings: DOCX without an ``ExportConfig`` is a programming error."""
    with pytest.raises(TypeError, match="ExportConfig"):
        pandoc_exporter.export_accessible_document(
            "# Report\n", tmp_path / "doc.docx", format_name="docx",
            toolbox=toolbox_config(),
        )
    assert canonical_export.requests == []


def test_the_format_needs_the_run_toolbox_config(tmp_path):
    """No fallback to the settings: a Toolbox format without a ``ToolboxConfig`` is a programming error."""
    with pytest.raises(TypeError, match="ToolboxConfig"):
        pandoc_exporter.export_accessible_document(
            "# Report\n", tmp_path / "doc.docx", format_name="docx", export=export_config(),
        )
