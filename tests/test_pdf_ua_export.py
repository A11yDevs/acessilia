"""PDF/UA export through the Toolbox (document.export.pdf_ua) from the core.

The client itself is tested in ``libs/sdk/tests/clients/test_canonical_render.py``.
These tests cover how the core builds it from the run's ``ToolboxConfig`` and
the exporter,
which renders PDF/UA only on the Toolbox, with no local fallback
(docs/adr/0003).
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
from canonical_document_support import plain_document

from acessilia_core.export import canonical_export as module, pandoc_exporter
from acessilia_core.i18n import reset_request_locale, set_request_locale
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.toolbox import ToolboxProviderUnavailable
from acessilia_sdk.toolbox.clients import ToolboxPdfUaClient
from acessilia_sdk.toolbox.errors import (
    ToolboxContractViolation,
    ToolboxInvalidInput,
    ToolboxTimeout,
)
from backend.config.settings import Settings, settings
from tests.core_config_support import export_config, toolbox_config


def test_client_uses_the_pdf_ua_timeout_not_the_shared_one(monkeypatch):
    monkeypatch.setattr(settings, "toolbox_timeout_seconds", 3600)
    monkeypatch.setattr(settings, "toolbox_pdf_ua_timeout_seconds", 300)
    assert make_toolbox_client(ToolboxPdfUaClient, toolbox_config()).timeout_seconds == 300
    assert make_toolbox_client(ToolboxPdfUaClient, toolbox_config(), timeout_seconds=30).timeout_seconds == 30


def test_the_default_wait_covers_every_render_of_one_request(monkeypatch):
    """The renders of a PDF share 600 s on the Toolbox; an earlier timeout would lose the file."""
    monkeypatch.delenv("TOOLBOX_PDF_UA_TIMEOUT_SECONDS", raising=False)
    assert Settings().toolbox_pdf_ua_timeout_seconds == 660


# ── Exporter: Toolbox only ──────────────────────────────────────────────


def _export_pdf_ua(tmp_path: Path, document: dict | None = None, *, check_cancelled=None, **config) -> Path:
    return pandoc_exporter.export_accessible_document(
        document or plain_document("# Relatório\n\nParágrafo.\n"),
        tmp_path / "doc.pdf_ua.pdf",
        format_name="pdf_ua",
        export=export_config(**config),
        toolbox=toolbox_config(),
        check_cancelled=check_cancelled,
    )


def test_exporter_sends_the_document_in_its_language(canonical_export, tmp_path):
    document = plain_document("# Report\n\nParagraph.\n")
    document["language"] = "en-US"

    output = _export_pdf_ua(tmp_path, document)

    assert output.read_bytes().startswith(b"%PDF-")
    [request] = canonical_export.requests
    assert (request["contract"], request["format"]) == ("canonical-export@2", "pdf_ua")
    assert request["authorization"]["options"] == {"lang": "en-US"}
    assert request["document"]["sections"] == document["sections"]


@pytest.mark.parametrize(
    "error",
    [
        ToolboxProviderUnavailable("pdf-ua-render offline"),
        ToolboxTimeout("the export timed out"),
        ToolboxInvalidInput("the renderer refused the content"),
        RuntimeError("event loop is closed"),
    ],
)
def test_a_toolbox_failure_propagates_after_one_call(canonical_export, tmp_path, error):
    """No local fallback, and no retry: the search for refused formulas is the Toolbox's."""
    canonical_export.failure = error
    with pytest.raises(type(error), match=str(error)):
        _export_pdf_ua(tmp_path)
    assert len(canonical_export.requests) == 1
    assert not list(tmp_path.iterdir())


def test_the_format_is_unavailable_when_disabled(canonical_export, tmp_path):
    with pytest.raises(RuntimeError, match="TOOLBOX_PDF_UA_ENABLED=false"):
        _export_pdf_ua(tmp_path, toolbox_pdf_ua_enabled=False)
    assert canonical_export.requests == []


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, True), ("true", True), ("SIM", True), ("1", True), ("false", False), ("0", False), ("no", False)],
)
def test_toolbox_pdf_ua_enabled_is_parsed_from_the_environment(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv("TOOLBOX_PDF_UA_ENABLED", raising=False)
    else:
        monkeypatch.setenv("TOOLBOX_PDF_UA_ENABLED", raw)
    assert Settings().toolbox_pdf_ua_enabled is expected


def test_the_core_has_no_local_pdf_ua_toolchain():
    """The local pandoc + LaTeX path and its template are gone (docs/adr/0003)."""
    for name in (
        "_render_with_pandoc",
        "_pandoc_bin",
        "_render_pdf_ua_with_pandoc",
        "_pdf_ua_engine",
        "_pdf_ua_template_path",
        "_xelatex_bin",
        "_lualatex_bin",
    ):
        assert not hasattr(pandoc_exporter, name), name
    assert not (Path(pandoc_exporter.__file__).parent / "templates" / "pdf_ua.tex").exists()
    tree = ast.parse(Path(pandoc_exporter.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    assert not imported & {"subprocess", "shutil"}


def test_the_format_needs_the_run_export_config(canonical_export, tmp_path):
    """No fallback to the settings: PDF/UA without an ``ExportConfig`` is a programming error."""
    with pytest.raises(TypeError, match="ExportConfig"):
        pandoc_exporter.export_accessible_document(
            plain_document("# Report\n"), tmp_path / "doc.pdf_ua.pdf", format_name="pdf_ua",
            toolbox=toolbox_config(),
        )
    assert canonical_export.requests == []


def test_the_format_needs_the_run_toolbox_config(tmp_path):
    """No fallback to the settings: a Toolbox format without a ``ToolboxConfig`` is a programming error."""
    with pytest.raises(TypeError, match="ToolboxConfig"):
        pandoc_exporter.export_accessible_document(
            plain_document("# Report\n"), tmp_path / "doc.pdf_ua.pdf", format_name="pdf_ua", export=export_config(),
        )


# ── Formulas LaTeX refuses (#258): the Core authorizes, the Toolbox searches ──


FORMULAS = {
    "id": "doc-1",
    "schema_version": "1.0.0",
    "title": "Report",
    "language": "pt-BR",
    "sections": [
        {
            "id": "sec-1",
            "level": 1,
            "title": "Formulas",
            "blocks": [
                {"id": f"m-{index}", "type": "math", "text": f"x_{index}"} for index in range(4)
            ],
            "children": [],
        }
    ],
}


@pytest.mark.parametrize(
    ("budget", "recovery"),
    [
        (0, {"policy": "none"}),
        (3, {"policy": "degrade_math", "max_attempts": 3}),
        (8, {"policy": "degrade_math", "max_attempts": 8}),
        (20, {"policy": "degrade_math", "max_attempts": 8}),
    ],
)
def test_the_setting_authorizes_the_recovery(canonical_export, tmp_path, budget, recovery):
    _export_pdf_ua(tmp_path, FORMULAS, toolbox_pdf_ua_math_bisect_budget=budget)
    [request] = canonical_export.requests
    assert request["authorization"]["recovery"] == recovery


@pytest.fixture
def warnings(monkeypatch):
    messages: list[str] = []
    monkeypatch.setattr(module.logger, "warning", lambda message, *_a, **_k: messages.append(str(message)))
    token = set_request_locale("en_US")
    yield messages
    reset_request_locale(token)


@pytest.mark.parametrize(("budget", "warned"), [(-1, False), (8, False), (9, True)])
def test_a_budget_above_the_limit_is_capped_with_a_warning(
    canonical_export, tmp_path, warnings, budget, warned
):
    _export_pdf_ua(tmp_path, FORMULAS, toolbox_pdf_ua_math_bisect_budget=budget)
    assert warnings == (
        ["TOOLBOX_PDF_UA_MATH_BISECT_BUDGET is 9, above the Toolbox limit; using 8"] if warned else []
    )


@pytest.mark.parametrize(
    ("degraded", "stopped_by", "expected"),
    [
        ([], "complete", None),
        ([2], "complete", "1 of 4 formula(s) as literal text"),
        ([0, 1, 2, 3], "complete", "exported with formulas as literal text"),
        ([0, 1], "attempts", "stopped after 3 more render(s); exported with 2 of 4"),
        ([0, 1, 2, 3], "time", "stopped after 3 more render(s); exported with 4 of 4"),
    ],
)
def test_the_log_says_which_formulas_went_as_text(
    canonical_export, tmp_path, warnings, degraded, stopped_by, expected
):
    if degraded:
        canonical_export.change = lambda answer: answer["document"]["recovery"].update(
            attempts=3, degraded_formulas=degraded, stopped_by=stopped_by, rejection="undefined_command"
        )

    _export_pdf_ua(tmp_path, FORMULAS)

    if expected is None:
        assert warnings == []
    else:
        [message] = warnings
        assert expected in message and message.endswith("undefined_command")


@pytest.mark.parametrize("name", ["composition", "docstruct"])
@pytest.mark.parametrize("value", ["9.9.9", None])
def test_a_file_of_versions_the_core_does_not_know_is_refused(canonical_export, tmp_path, name, value):
    canonical_export.change = lambda answer: answer["provenance"]["model_versions"].update({name: value})
    output = tmp_path / "doc.pdf_ua.pdf"
    output.write_bytes(b"previous")
    with pytest.raises(ToolboxContractViolation, match=f"{name}={value}"):
        _export_pdf_ua(tmp_path)
    assert output.read_bytes() == b"previous"


@pytest.mark.parametrize("calls_before", [0, 1], ids=["before-the-call", "before-the-file"])
def test_a_cancel_delivers_no_file(canonical_export, tmp_path, calls_before):
    class Cancelled(Exception):
        pass

    def check_cancelled() -> None:
        if len(canonical_export.requests) == calls_before:
            raise Cancelled

    with pytest.raises(Cancelled):
        _export_pdf_ua(tmp_path, check_cancelled=check_cancelled)
    assert len(canonical_export.requests) == calls_before
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(("raw", "expected"), [(None, 8), ("4", 4), ("0", 0), ("-3", 0)])
def test_toolbox_pdf_ua_math_bisect_budget_is_parsed_from_env(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv("TOOLBOX_PDF_UA_MATH_BISECT_BUDGET", raising=False)
    else:
        monkeypatch.setenv("TOOLBOX_PDF_UA_MATH_BISECT_BUDGET", raw)
    assert Settings().toolbox_pdf_ua_math_bisect_budget == expected
