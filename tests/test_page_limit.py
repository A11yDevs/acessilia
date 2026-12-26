"""MAX_PAGES refuses a document that is too long, before any costly step.

A PDF whose page count ``media.inspect`` verified with pymupdf is refused
before the structural extraction. Every document is checked again right after
it, the first point where the page count is always known. A refused document
fails the job with a localized message that names the page count and the
limit; nothing is planned or described.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from acessilia_core import i18n
from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.pipeline import preflight as pipeline_preflight
from acessilia_core.pipeline.handlers import (
    pictures as picture_method,
    tables as _table_method,
)
from acessilia_core.ports import RunPorts
from tests.core_config_support import core_config
from tests.pddl_support import build_element, build_manifest, build_orchestrator

# The Toolbox's ``media.inspect`` document (``artifact/media-inspection@1``,
# pure-media-inspect 1.1.0) for tests/fixtures/tutorials/java-oo-3pgs.pdf.
TOOLBOX_INSPECTION = json.loads(
    (Path(__file__).parent / "fixtures" / "toolbox-media-inspection.json").read_text(
        encoding="utf-8"
    )
)


def _limit(max_pages: int):
    """The run's document limits, with ``max_pages`` replaced."""
    return core_config(document={"max_pages": max_pages})


def _orchestrator_with_pages(count: int):
    orchestrator = build_orchestrator()
    manifest = build_manifest([build_element("p", "paragraph", text="Text.")], [])
    manifest.pages = [manifest.pages[0].model_copy(update={"page_number": n}) for n in range(1, count + 1)]
    manifest.summary.page_count = count
    orchestrator.information_structural = SimpleNamespace(
        process=lambda *args, **kwargs: manifest
    )
    return orchestrator


def _record_steps(monkeypatch) -> list[str]:
    """The steps that ran, recorded rather than raised: ``_inspect_media``
    turns any exception into a degraded inspection, which would hide a guard."""
    calls: list[str] = []

    async def inspect(*_args, **_kwargs):
        calls.append("media.inspect")

    async def describe(*_args, **_kwargs):
        calls.append("describe")

    monkeypatch.setattr(pipeline_preflight, "inspect_source_media", inspect)
    monkeypatch.setattr(picture_method, "_enrich_picture_descriptions", describe)
    monkeypatch.setattr(_table_method, "_enrich_table_structures", describe)
    return calls


@pytest.mark.asyncio
async def test_a_document_over_the_limit_fails_before_any_costly_step(monkeypatch, tmp_path):
    calls = _record_steps(monkeypatch)
    orchestrator = _orchestrator_with_pages(3)

    # Pinned, so the expected English message holds on a pt_BR machine too.
    token = i18n.set_request_locale("en_US")
    try:
        with pytest.raises(pipeline_preflight.DocumentTooLargeError) as info:
            await orchestrator.execute(tmp_path / "doc.pdf", tmp_path, config=_limit(2), model_calls=current_model_calls(), ports=RunPorts.none())
    finally:
        i18n.reset_request_locale(token)

    assert str(info.value) == "The document has 3 pages, more than the limit of 2."
    assert calls == ["media.inspect"]


@pytest.mark.parametrize("count", [1, 2])
def test_documents_up_to_the_limit_pass(count):
    pipeline_preflight._check_page_limit(
        SimpleNamespace(pages=[object()] * count), _limit(2).document
    )


def test_max_pages_is_read_from_the_environment(monkeypatch):
    from backend.config.settings import Settings

    monkeypatch.setenv("MAX_PAGES", "7")
    assert Settings().max_pages == 7


@pytest.mark.parametrize("value", ["0", "-1"])
def test_a_non_positive_max_pages_is_refused_at_startup(monkeypatch, value):
    from backend.config.settings import Settings

    monkeypatch.setenv("MAX_PAGES", value)
    with pytest.raises(ValueError, match="MAX_PAGES must be positive"):
        Settings()


@pytest.mark.asyncio
async def test_the_message_is_translated_with_both_numbers(monkeypatch, tmp_path):
    _record_steps(monkeypatch)
    orchestrator = _orchestrator_with_pages(120)

    token = i18n.set_request_locale("pt_BR")
    try:
        with pytest.raises(pipeline_preflight.DocumentTooLargeError) as info:
            await orchestrator.execute(tmp_path / "doc.pdf", tmp_path, config=_limit(50), model_calls=current_model_calls(), ports=RunPorts.none())
    finally:
        i18n.reset_request_locale(token)

    assert str(info.value) == "O documento tem 120 páginas, mais que o limite de 50."


@pytest.mark.asyncio
async def test_verified_pdf_over_limit_is_rejected_before_structural_extraction(monkeypatch, tmp_path):
    from unittest.mock import Mock

    async def inspect(*args, **kwargs):
        return {"is_pdf": True, "page_count": 3, "page_count_source": "pymupdf"}
    monkeypatch.setattr(pipeline_preflight, "inspect_source_media", inspect)
    orchestrator = build_orchestrator()
    run_config = _limit(2)
    process = Mock(side_effect=AssertionError("expensive extraction was called"))
    orchestrator.information_structural = SimpleNamespace(process=process)
    with pytest.raises(pipeline_preflight.DocumentTooLargeError):
        await orchestrator.execute(tmp_path / "large.pdf", tmp_path, config=run_config, model_calls=current_model_calls(), ports=RunPorts.none())
    process.assert_not_called()


@pytest.mark.parametrize("inspection", [
    None, {}, {"is_pdf": True, "page_count": 100, "page_count_source": "content_stream_scan"},
    {"is_pdf": False, "page_count": 100, "page_count_source": "pymupdf"},
    {"is_pdf": True, "page_count": "100", "page_count_source": "pymupdf"},
    {"is_pdf": True, "page_count": True, "page_count_source": "pymupdf"},
])
def test_unreliable_preflight_does_not_reject(inspection):
    pipeline_preflight._check_page_limit_before_extraction(inspection, _limit(2).document)


def test_verified_pdf_at_limit_passes_preflight():
    pipeline_preflight._check_page_limit_before_extraction(
        {"is_pdf": True, "page_count": 2, "page_count_source": "pymupdf"}, _limit(2).document
    )


@pytest.mark.parametrize("max_pages,rejected", [(2, True), (3, False)])
def test_preflight_reads_the_toolbox_inspection_document(max_pages, rejected):
    document = _limit(max_pages).document
    if rejected:
        with pytest.raises(pipeline_preflight.DocumentTooLargeError):
            pipeline_preflight._check_page_limit_before_extraction(TOOLBOX_INSPECTION, document)
    else:
        pipeline_preflight._check_page_limit_before_extraction(TOOLBOX_INSPECTION, document)
