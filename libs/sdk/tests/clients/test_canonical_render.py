"""ToolboxDocxClient and ToolboxPdfUaClient: what version 2 adds to the canonical export.

The exchange they share with TXT and HTML is covered by ``test_canonical_export.py``.
"""

from __future__ import annotations

import hashlib
import json
from email import message_from_bytes

import httpx
import pytest

from acessilia_sdk.toolbox import (
    ToolboxContractViolation,
    ToolboxInvalidInput,
    ToolboxProviderUnavailable,
    ToolboxUploadTooLarge,
)
from acessilia_sdk.toolbox.clients import (
    ToolboxDocxClient,
    ToolboxPdfUaClient,
    canonical_render as module,
)
from acessilia_sdk.toolbox.clients.canonical_export import document_digest

BASE_URL = "http://localhost:8002"
DOCUMENT = {"id": "doc-1", "title": "Δοκιμή", "language": "de", "sections": []}
SOURCE = {"document_id": "doc-1", "revision": "r1", "digest": document_digest(DOCUMENT)}
COMPLETE = {
    "attempts": 0,
    "total_formulas": 3,
    "degraded_formulas": [],
    "stopped_by": "complete",
    "rejection": None,
}
RECOVERED = {
    "attempts": 2,
    "total_formulas": 3,
    "degraded_formulas": [0, 2],
    "stopped_by": "attempts",
    "rejection": "undefined_command",
}


def _reference(content: bytes, media_type: str) -> dict:
    digest = "sha256:" + hashlib.sha256(content).hexdigest()
    return {"artifact_id": digest, "media_type": media_type, "size_bytes": len(content)}


def _parts(request) -> dict[str, bytes]:
    head = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n"
    return {
        part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
        for part in message_from_bytes(head + request.content).get_payload()
    }


class Toolbox:
    """The answer to one format's export and its stored file."""

    def __init__(self, router, client_cls) -> None:
        self.client = client_cls(base_url=BASE_URL, timeout_seconds=30, retries=0)
        self.format = client_cls.format_name
        self.media_type = client_cls.media_type
        self.stored = client_cls.magic + b" a file"
        self.recovery: object = dict(COMPLETE)
        self.version = 2
        #: What the provenance names, in place of the request that was sent.
        self.named: list[str] | None = None
        router._assert_all_called = False
        self.execute = router.post(
            f"{BASE_URL}/v1/capabilities/{client_cls.capability}:execute"
        ).mock(side_effect=self._answer)
        self.artifact = router.get(url__startswith=f"{BASE_URL}/v1/artifacts/").mock(
            side_effect=lambda _request: httpx.Response(200, content=self.stored)
        )

    def _answer(self, request) -> httpx.Response:
        named = self.named or ["sha256:" + hashlib.sha256(_parts(request)["file"]).hexdigest()]
        return httpx.Response(200, json={
            "status": "succeeded",
            "capability": f"{self.client.capability}@{self.version}",
            "provider": self.client.provider,
            "document": {
                "contract": "canonical-export@2",
                "source": SOURCE,
                "format": self.format,
                "profile": self.format,
                "recovery": self.recovery,
                "artifact": _reference(self.stored, self.media_type),
                "receipt": _reference(b"{}", "application/json"),
            },
            "provenance": {"provider_version": "1.1.0", "input_fingerprints": named},
        })

    async def export(self, output, **options):
        return await self.client.export(DOCUMENT, output, revision="r1", lang="de", **options)

    def sent(self) -> dict[str, bytes]:
        """The parts of the last multipart request, by field name."""
        return _parts(self.execute.calls.last.request)


@pytest.fixture(params=[ToolboxDocxClient, ToolboxPdfUaClient], ids=["docx", "pdf_ua"])
def toolbox(request, respx_mock) -> Toolbox:
    return Toolbox(respx_mock, request.param)


@pytest.fixture
def pdf(respx_mock) -> Toolbox:
    return Toolbox(respx_mock, ToolboxPdfUaClient)


@pytest.mark.asyncio
async def test_the_canonical_document_goes_to_version_2(toolbox, tmp_path):
    output = tmp_path / "file"

    result = await toolbox.export(output)

    assert output.read_bytes() == toolbox.stored
    assert result["document"]["recovery"] == COMPLETE
    sent = toolbox.sent()
    assert sent["version"] == b"2"
    assert json.loads(sent["file"]) == {
        "contract": "canonical-export@2",
        "representation": "docstruct-canonical-mapping",
        "source": SOURCE,
        "document": DOCUMENT,
        "format": toolbox.format,
        "authorization": {
            "profile": toolbox.format,
            "options": {"lang": "de"},
            "recovery": {"policy": "none"},
        },
    }


@pytest.mark.asyncio
async def test_the_recovery_of_a_pdf_is_authorized_by_the_caller(pdf, tmp_path):
    pdf.recovery = dict(RECOVERED)

    words = {"image": "Bild", "table": "Tabelle", "math": "Formel"}
    result = await pdf.export(tmp_path / "doc.pdf", max_attempts=2, object_markers=words)

    authorization = json.loads(pdf.sent()["file"])["authorization"]
    assert authorization["options"]["object_markers"] == words
    recovery = authorization["recovery"]
    assert recovery == {"policy": "degrade_math", "max_attempts": 2}
    assert result["document"]["recovery"] == RECOVERED


@pytest.mark.parametrize("attempts", [-1, 9])
@pytest.mark.asyncio
async def test_attempts_the_capability_does_not_accept_make_no_call(pdf, tmp_path, attempts):
    with pytest.raises(ToolboxInvalidInput, match="0 to 8"):
        await pdf.export(tmp_path / "doc.pdf", max_attempts=attempts)
    assert not pdf.execute.called


@pytest.mark.parametrize(
    "report",
    [
        None,
        {**RECOVERED, "attempts": 3},
        {**RECOVERED, "attempts": True},
        {**RECOVERED, "attempts": 0, "rejection": None},
        {**RECOVERED, "degraded_formulas": [0, 3]},
        {**RECOVERED, "degraded_formulas": [2, 0]},
        {**RECOVERED, "degraded_formulas": [0, 0]},
        {**RECOVERED, "degraded_formulas": None},
        {**RECOVERED, "total_formulas": None},
        {**RECOVERED, "stopped_by": "memory"},
        {**RECOVERED, "rejection": "! Undefined control sequence. l.1 \\secret"},
        {**RECOVERED, "rejection": None},
        {**COMPLETE, "rejection": "render_failed"},
    ],
)
@pytest.mark.asyncio
async def test_a_report_that_contradicts_the_request_writes_nothing(pdf, tmp_path, report):
    pdf.recovery = report
    with pytest.raises(ToolboxContractViolation, match="recovery report"):
        await pdf.export(tmp_path / "doc.pdf", max_attempts=2)
    assert not pdf.artifact.called
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_a_recovery_nobody_authorized_is_refused(pdf, tmp_path):
    pdf.recovery = dict(RECOVERED)
    with pytest.raises(ToolboxContractViolation, match="recovery report"):
        await pdf.export(tmp_path / "doc.pdf")


@pytest.mark.asyncio
async def test_the_answer_to_the_export_without_markers_is_refused(toolbox, tmp_path):
    output = tmp_path / "file"
    answer = await toolbox.export(output)
    output.write_bytes(b"previous")
    downloads = toolbox.artifact.call_count
    toolbox.named = answer["provenance"]["input_fingerprints"]

    words = {"image": "Bild", "table": "Tabelle", "math": "Formel"}
    with pytest.raises(ToolboxContractViolation, match="did not answer the request"):
        await toolbox.export(output, object_markers=words)

    assert toolbox.artifact.call_count == downloads
    assert output.read_bytes() == b"previous"


@pytest.mark.asyncio
async def test_an_answer_of_version_1_is_refused(toolbox, tmp_path):
    toolbox.version = 1
    with pytest.raises(ToolboxContractViolation, match="another capability"):
        await toolbox.export(tmp_path / "file")
    assert not toolbox.artifact.called


@pytest.mark.asyncio
async def test_a_file_without_the_signature_is_refused(toolbox, tmp_path):
    toolbox.stored = b"<html>an error page</html>"
    with pytest.raises(ToolboxContractViolation):
        await toolbox.export(tmp_path / "file")
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_a_request_above_the_limit_is_refused_without_a_call(toolbox, tmp_path, monkeypatch):
    assert module.MAX_REQUEST_BYTES == 16 * 1024 * 1024
    monkeypatch.setattr(module, "MAX_REQUEST_BYTES", 10)
    with pytest.raises(ToolboxUploadTooLarge, match="above the limit of 10"):
        await toolbox.export(tmp_path / "file")
    assert not toolbox.execute.called


@pytest.mark.asyncio
async def test_an_unavailable_renderer_maps_to_provider_unavailable(toolbox, tmp_path):
    toolbox.execute.mock(return_value=httpx.Response(503, json={"detail": "not reachable"}))
    with pytest.raises(ToolboxProviderUnavailable):
        await toolbox.export(tmp_path / "file")


def test_the_default_providers():
    assert ToolboxDocxClient(base_url=BASE_URL).provider == "pandoc-docx"
    assert ToolboxPdfUaClient(base_url=BASE_URL).provider == "pandoc-pdf-ua"
