"""Test-only stand-in for the Toolbox's exports of a canonical document.

The capability's ``docstruct-export`` provider runs the Docstruct code the Core
used to call in process, so this stand-in reruns it over the request the client
sends: normalize, filter by the authorized profile, render. For DOCX and PDF/UA the
"file" is the format's signature followed by the Pandoc AST the renderer would
receive (:func:`ast_of`); no Pandoc or LaTeX runs. The client's own
checks still run, on an envelope shaped like the Toolbox's. The Core itself no
longer imports the renderers (``test_canonical_export_remote.py``).

It replaces the client's call; the download runs over a mocked transport. A
test that answers the call over mocked HTTP too calls :func:`use_real_transport`.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from email import message_from_bytes
from typing import Any

import httpx
import pytest
import respx

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient
from acessilia_sdk.toolbox.clients import canonical_export as sdk
from acessilia_sdk.toolbox.clients.docx import DOCX_MEDIA_TYPE
from acessilia_sdk.toolbox.clients.pdf_ua import PDF_MEDIA_TYPE
from docstruct.canonical import sanitize_canonical_document
from docstruct.export.filters import strip_internal_audit_blocks
from docstruct.export.html import HtmlLabels, document_to_html
from docstruct.export.markers import wrap_object_markers
from docstruct.export.pandoc_ast import build_pandoc_ast, count_math_nodes
from docstruct.export.txt import document_to_txt_lines

VERSIONS = {
    "runtime": "0.2.0",
    "docstruct": "0.6.4",
    "jsonschema": "4.26.0",
    "composition": "canonical-export/1.1.0",
}


#: DOCX and PDF/UA: provider, media type and signature.
RENDERED_FORMATS = {
    "docx": ("pandoc-docx", DOCX_MEDIA_TYPE, b"PK\x03\x04"),
    "pdf_ua": ("pandoc-pdf-ua", PDF_MEDIA_TYPE, b"%PDF-"),
}


def ast_of(content: bytes) -> dict[str, Any]:
    """The Pandoc AST inside a DOCX or PDF/UA the stand-in delivered."""
    return json.loads(content[content.index(b"{"):])


def rendered(request: dict[str, Any]) -> bytes:
    """The file the capability delivers for ``request``."""
    profile = request["authorization"]["profile"]
    document = strip_internal_audit_blocks(
        sanitize_canonical_document(request["document"]), profile
    )
    markers = request["authorization"]["options"].get("object_markers")
    if markers is not None:
        document = wrap_object_markers(document, markers)
    if request["format"] in RENDERED_FORMATS:
        ast = build_pandoc_ast(document, target_format=request["format"])
        return RENDERED_FORMATS[request["format"]][2] + json.dumps(ast).encode("utf-8")
    if request["format"] == "txt":
        text = "\n".join(document_to_txt_lines(document, profile=profile)).strip()
    else:
        labels = request["authorization"]["options"].get("labels")
        text = document_to_html(
            document,
            profile=profile,
            labels=HtmlLabels(
                table_of_contents=labels["table_of_contents"],
                image_description=labels["image_description"],
                extra={"table_region": labels["table_region"]},
            )
            if labels
            else HtmlLabels(),
        )
    return text.encode("utf-8")


def reference(content: bytes, media_type: str) -> dict[str, Any]:
    return {
        "artifact_id": "sha256:" + hashlib.sha256(content).hexdigest(),
        "media_type": media_type,
        "size_bytes": len(content),
    }


def envelope(request: dict[str, Any], content: bytes) -> dict[str, Any]:
    """The Toolbox's answer to ``request``, as published on 2026-12-25."""
    if request["format"] in RENDERED_FORMATS:
        return _render_envelope(request, content)
    return {
        "status": "succeeded",
        "capability": "document.export.canonical@1",
        "provider": "docstruct-export",
        "document": {
            "contract": "canonical-export@1",
            "source": request["source"],
            "format": request["format"],
            "profile": request["authorization"]["profile"],
            "artifact": reference(content, sdk.MEDIA_TYPES[request["format"]]),
            "receipt": reference(b"receipt of " + content, "application/json"),
        },
        "provenance": {
            "provider_version": "1.0.0",
            "input_fingerprints": [sdk.document_digest(request)],
            "model_versions": dict(VERSIONS),
            "cache_hit": False,
            "duration_ms": 1,
        },
    }


def _render_envelope(request: dict[str, Any], content: bytes) -> dict[str, Any]:
    provider, media_type, _signature = RENDERED_FORMATS[request["format"]]
    return {
        "status": "succeeded",
        "capability": f"document.export.{request['format']}@2",
        "provider": provider,
        "document": {
            "contract": "canonical-export@2",
            "source": request["source"],
            "format": request["format"],
            "profile": request["authorization"]["profile"],
            "recovery": {
                "attempts": 0,
                "total_formulas": count_math_nodes(ast_of(content)),
                "degraded_formulas": [],
                "stopped_by": "complete",
                "rejection": None,
            },
            "artifact": reference(content, media_type),
            "receipt": reference(b"receipt of " + content, "application/json"),
        },
        "provenance": {
            "provider_version": "1.1.0",
            "input_fingerprints": [sdk.document_digest(request)],
            "model_versions": {**VERSIONS, "composition": "canonical-export/2.0.0", "pandoc": "3.9.0.2"},
            "cache_hit": False,
            "duration_ms": 1,
        },
    }


class CanonicalExportRecorder:
    """Answers the exports and keeps the requests the Core sent."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self._stored: dict[str, bytes] = {}
        #: Raised in place of the answer.
        self.failure: Exception | None = None
        #: Edits the answer before the client checks it.
        self.change: Callable[[dict[str, Any]], None] = lambda _answer: None

    def install(self, monkeypatch: pytest.MonkeyPatch) -> CanonicalExportRecorder:
        recorder = self

        async def execute(_self: Any, capability_id: str, **kwargs: Any) -> tuple[Any, dict[str, Any]]:
            request = json.loads(kwargs["upload"][1])
            recorder.requests.append(request)
            if recorder.failure is not None:
                raise recorder.failure
            content = rendered(request)
            answer = envelope(request, content)
            assert answer["capability"].split("@")[0] == capability_id
            recorder.change(answer)
            recorder._stored[answer["document"]["artifact"]["artifact_id"]] = content
            return recorder._artifacts(), answer

        monkeypatch.setattr(sdk.CanonicalDocumentClient, "_execute_on", execute)
        return self

    def _artifacts(self) -> httpx.AsyncClient:
        """The endpoint's artifact store, for the download that follows the call."""

        def serve(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=self._stored[request.url.path.rsplit("/", 1)[-1]])

        return httpx.AsyncClient(
            transport=httpx.MockTransport(serve), base_url="http://toolbox.test", trust_env=False
        )


def use_real_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    """Undo the stand-in for one test, which answers over mocked HTTP."""
    monkeypatch.setattr(
        sdk.CanonicalDocumentClient, "_execute_on", ToolboxCapabilityClient._execute_on
    )


@pytest.fixture
def canonical_export(monkeypatch: pytest.MonkeyPatch) -> CanonicalExportRecorder:
    """The stand-in, recording what the Core sent."""
    return CanonicalExportRecorder().install(monkeypatch)


class HttpToolbox:
    """The capability over mocked HTTP, for tests of what the Core refuses.

    ``change`` edits the envelope, ``swap`` the stored bytes and ``failure``
    replaces the answer to the call.
    """

    def __init__(self, router: respx.MockRouter, base_url: str) -> None:
        self.change: Callable[[dict[str, Any]], None] = lambda _answer: None
        self.swap: Callable[[bytes], bytes] = lambda content: content
        self.failure: httpx.Response | Exception | None = None
        self.answers: list[dict[str, Any]] = []
        self.downloads: list[str] = []
        self._stored: dict[str, bytes] = {}
        # Which of the two a test reaches depends on what it breaks.
        router._assert_all_called = False
        router.post(url__regex=re.escape(base_url) + r"/v1/capabilities/document\.export\.[^/]+:execute").mock(
            side_effect=self._execute
        )
        router.get(url__startswith=f"{base_url}/v1/artifacts/").mock(side_effect=self._download)

    def _execute(self, request: httpx.Request) -> httpx.Response:
        if isinstance(self.failure, Exception):
            raise self.failure
        if self.failure is not None:
            return self.failure
        sent = uploaded_request(request)
        content = rendered(sent)
        answer = envelope(sent, content)
        self._stored[answer["document"]["artifact"]["artifact_id"]] = content
        self.change(answer)
        self.answers.append(answer)
        return httpx.Response(200, json=answer)

    def _download(self, request: httpx.Request) -> httpx.Response:
        artifact_id = request.url.path.rsplit("/", 1)[-1]
        self.downloads.append(artifact_id)
        return httpx.Response(200, content=self.swap(self._stored[artifact_id]))


def uploaded_request(request: httpx.Request) -> dict[str, Any]:
    """The JSON request inside the client's multipart upload."""
    head = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n"
    for part in message_from_bytes(head + request.content).get_payload():
        if part.get_filename() == sdk.UPLOAD_FILENAME:
            return json.loads(part.get_payload(decode=True))
    raise AssertionError("the call carries no canonical export request")
