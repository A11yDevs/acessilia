"""The worker's delivery with TXT and HTML on the Toolbox (AEP-0028, task 12A-2).

Every export the delivery makes is a Toolbox call. A resumed job admits no new
execution while its document is processed, and then delivers like any other.
"""

from __future__ import annotations

import hashlib
import re
from unittest.mock import AsyncMock

import httpx
import pytest
from canonical_export_support import HttpToolbox, use_real_transport

from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITIES
from acessilia_sdk.toolbox.clients import ToolboxCanonicalExportClient
from acessilia_sdk.toolbox.clients.audio import AUDIO_MEDIA_TYPE
from acessilia_sdk.toolbox.clients.docx import DOCX_MEDIA_TYPE
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
)
from backend.agents.state_manager import TaskCancelledError
from backend.api import worker
from backend.config.settings import settings
from backend.services import job_store
from tests.test_pending_fixes import isolated_runtime as runtime_fixture
from tests.test_performance_telemetry import Sink, sink as telemetry_sink

isolated_runtime = runtime_fixture
sink = telemetry_sink

BASE_URL = "http://toolbox.test"
DOCUMENT = {
    "schema_version": "1.0.0",
    "id": "doc-1",
    "title": "Title",
    "language": "en-US",
    "sections": [
        {
            "id": "s",
            "title": "Section",
            "level": 1,
            "blocks": [{"id": "p", "type": "paragraph", "text": "Hello"}],
        }
    ],
}
#: What the other deliveries answer: provider, media type and content.
FILES = {
    "document.export.docx": ("pandoc-docx", DOCX_MEDIA_TYPE, b"PK\x03\x04 docx"),
    "document.export.pdf_ua": ("pdf-ua-render", "application/pdf", b"%PDF-1.7 pdf"),
    "audio.synthesize": ("edge-tts", AUDIO_MEDIA_TYPE, b"ID3 audio"),
}
ALL_FILES = {
    "doc.txt",
    "doc.html",
    "doc.docx",
    "doc.pdf_ua.pdf",
    "doc.pdf_ua.verapdf.json",
    "doc.mp3",
    "doc.drbench.md",
    "doc_acessivel.zip",
}


class DeliveryToolbox(HttpToolbox):
    """Answers every capability the delivery calls and records their ids."""

    def __init__(self, router, base_url: str) -> None:
        super().__init__(router, base_url)
        self.called: list[str] = []
        router.post(url__regex=re.escape(base_url) + r"/v1/capabilities/[^/]+:execute").mock(
            side_effect=self._other
        )
        self._stored |= {self._id(content): content for _, _, content in FILES.values()}

    @staticmethod
    def _id(content: bytes) -> str:
        return "sha256:" + hashlib.sha256(content).hexdigest()

    def _execute(self, request):
        self.called.append("document.export.canonical")
        return super()._execute(request)

    def _other(self, request):
        capability = request.url.path.rsplit("/", 1)[-1].removesuffix(":execute")
        self.called.append(capability)
        if capability == "pdf.validate.pdf_ua":
            provider = "verapdf"
            document = {"compliant": True, "profile": "ua1", "summary": {}, "failures": []}
        else:
            provider, media_type, content = FILES[capability]
            document = {
                "artifact_id": self._id(content),
                "media_type": media_type,
                "size_bytes": len(content),
            }
        version = TOOLBOX_CAPABILITIES[capability].contract_version
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "capability": f"{capability}@{version}",
                "provider": provider,
                "document": document,
                "provenance": {"cache_hit": False, "duration_ms": 1},
            },
        )


@pytest.fixture
def toolbox(monkeypatch, respx_mock, isolated_runtime) -> DeliveryToolbox:
    use_real_transport(monkeypatch)
    for name, value in {
        "toolbox_base_url": BASE_URL,
        "toolbox_base_urls": "",
        "toolbox_retries": 0,
        "toolbox_docx_enabled": True,
        "toolbox_pdf_ua_enabled": True,
        "toolbox_pdf_validate_enabled": True,
    }.items():
        monkeypatch.setattr(settings, name, value)
    for name in ("registrar_conversao", "finalizar_conversao"):
        monkeypatch.setattr(worker, name, AsyncMock())
    return DeliveryToolbox(respx_mock, BASE_URL)


async def _run(monkeypatch, tmp_path, *, recovery: bool, process=None):
    from backend import service

    async def finished(*_args, **_kwargs):
        return DOCUMENT

    monkeypatch.setattr(service, "process", process or finished)
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF")
    job_store.save_request("job", "token", {}, {"status": "queued"})
    executor = worker.JobExecutor()
    try:
        outcome = await executor.run(
            worker.ApiJob("job", source, "doc.pdf", output_dir=tmp_path / "output", recovery=recovery)
        )
    finally:
        executor._executor.shutdown(wait=True)
    record = job_store.load_record("job")
    assert record is not None
    return outcome, record["status"], {path.name for path in (tmp_path / "output").glob("*")}


@pytest.mark.asyncio
@pytest.mark.parametrize("recovery", [False, True], ids=["new", "resumed"])
async def test_a_job_delivers_every_format(toolbox, monkeypatch, tmp_path, recovery):
    """A job resumed after its document was finished used to lose DOCX, PDF/UA and audio."""
    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=recovery)

    assert outcome == "done"
    assert not status.get("erros")
    assert files == ALL_FILES
    assert sorted(toolbox.called) == sorted(
        ["document.export.canonical"] * 2 + [*FILES, "pdf.validate.pdf_ua"]
    )
    # What lets a resumed delivery call again: repeating any of them is safe.
    assert all(TOOLBOX_CAPABILITIES[capability].idempotent for capability in toolbox.called)


@pytest.mark.asyncio
async def test_a_resumed_job_admits_no_execution_while_processing(toolbox, monkeypatch, tmp_path):
    scopes = []

    async def process(*_args, **_kwargs):
        scopes.append(is_automatic_recovery())
        client = ToolboxCanonicalExportClient(base_url=BASE_URL, retries=0)
        try:
            with pytest.raises(ToolboxRecoveryRequired) as refusal:
                await client.export(
                    DOCUMENT, tmp_path / "x", format_name="txt", revision="r", lang="en-US"
                )
            raise refusal.value
        finally:
            await client.close()

    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=True, process=process)

    assert outcome != "done"
    assert scopes == [True]
    assert toolbox.called == [] and files == set()
    assert not is_automatic_recovery()


@pytest.mark.asyncio
async def test_the_receipts_are_in_the_export_records(sink: Sink, toolbox, monkeypatch, tmp_path):
    await _run(monkeypatch, tmp_path, recovery=False)

    records = {
        record["format"]: record for record in sink.records() if record.get("stage") == "export"
    }
    assert [records["txt"]["receipt"], records["html"]["receipt"]] == [
        answer["document"]["receipt"]["artifact_id"] for answer in toolbox.answers
    ]
    assert "receipt" not in records["docx"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", [1, 2], ids=["txt", "html"])
async def test_a_failed_txt_or_html_fails_the_job(toolbox, monkeypatch, tmp_path, failing):
    def fail(answer):
        if len(toolbox.answers) == failing - 1:
            answer["provenance"]["provider_version"] = "9.9.9"

    toolbox.change = fail
    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False)

    assert outcome not in ("done", "cancelled")
    assert "doc_acessivel.zip" not in files
    assert not [name for name in files if name.startswith(".")]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [1, 2], ids=["txt", "html"])
async def test_a_cancel_during_the_call_delivers_no_file(
    sink: Sink, toolbox, monkeypatch, tmp_path, cancelled
):
    def cancel(_answer):
        if len(toolbox.answers) == cancelled - 1:
            worker.state_manager.cancelar("job")

    toolbox.change = cancel
    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False)

    assert outcome == "cancelled"
    format_name = ("txt", "html")[cancelled - 1]
    assert f"doc.{format_name}" not in files
    assert not [name for name in files if name.startswith(".")]
    [record] = [
        record
        for record in sink.records()
        if record.get("stage") == "export" and record["format"] == format_name
    ]
    assert record["outcome"] == "cancelled"
    assert toolbox.called.count("document.export.canonical") == cancelled


@pytest.mark.asyncio
async def test_a_cancel_before_the_delivery_makes_no_call(toolbox, monkeypatch, tmp_path):
    async def process(*_args, **_kwargs):
        worker.state_manager.cancelar("job")
        raise TaskCancelledError("cancelled")

    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False, process=process)

    assert outcome == "cancelled"
    assert toolbox.called == [] and files == set()
