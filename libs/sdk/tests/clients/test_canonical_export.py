"""ToolboxCanonicalExportClient: the request, the download and every refusal."""

from __future__ import annotations

import copy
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
    ToolboxCanonicalExportClient,
    canonical_export as module,
)
from acessilia_sdk.toolbox.clients.canonical_export import MEDIA_TYPES, document_digest

BASE_URL = "http://localhost:8002"
EXECUTE_URL = f"{BASE_URL}/v1/capabilities/document.export.canonical:execute"
DOCUMENT = {"id": "doc-1", "title": "Δοκιμή", "language": "de", "sections": []}
SOURCE = {"document_id": "doc-1", "revision": "r1", "digest": document_digest(DOCUMENT)}
CONTENT = "Δοκιμή\n".encode()
LABELS = {"table_of_contents": "Inhalt", "image_description": "Bild", "table_region": "Tabelle {number}"}


def _reference(content: bytes, media_type: str) -> dict:
    digest = "sha256:" + hashlib.sha256(content).hexdigest()
    return {"artifact_id": digest, "media_type": media_type, "size_bytes": len(content)}


def _envelope(format_name: str = "txt") -> dict:
    return {
        "status": "succeeded",
        "capability": "document.export.canonical@1",
        "provider": "docstruct-export",
        "document": {
            "contract": "canonical-export@1",
            "source": dict(SOURCE),
            "format": format_name,
            "profile": format_name,
            "artifact": _reference(CONTENT, MEDIA_TYPES[format_name]),
            "receipt": _reference(b"{}", "application/json"),
        },
        "provenance": {"provider_version": "1.0.0", "cache_hit": False, "duration_ms": 4},
    }


def _upload(request) -> bytes:
    """The bytes of the JSON request inside a multipart upload."""
    head = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n"
    [upload] = [
        part
        for part in message_from_bytes(head + request.content).get_payload()
        if part.get_content_type() == "application/json" and part.get_filename()
    ]
    assert upload.get_filename() == "canonical-export-request.json"
    return upload.get_payload(decode=True)


def _sent(route) -> dict:
    """The JSON request of the last call."""
    return json.loads(_upload(route.calls.last.request))


def _answered(request, envelope: dict) -> httpx.Response:
    """``envelope`` as the answer to ``request``: its provenance names the uploaded bytes."""
    named = ["sha256:" + hashlib.sha256(_upload(request)).hexdigest()]
    provenance = {"input_fingerprints": named, **envelope["provenance"]}
    return httpx.Response(200, json={**envelope, "provenance": provenance})


@pytest.fixture
def client() -> ToolboxCanonicalExportClient:
    return ToolboxCanonicalExportClient(base_url=BASE_URL, timeout_seconds=30, retries=0)


@pytest.fixture
def toolbox(respx_mock):
    """The Toolbox's answer and stored file; a test changes either before the call."""

    class Toolbox:
        answer = _envelope()
        stored = CONTENT

        def __init__(self) -> None:
            self.execute = respx_mock.post(EXECUTE_URL).mock(
                side_effect=lambda request: _answered(request, self.answer)
            )
            self.artifact = respx_mock.get(url__startswith=f"{BASE_URL}/v1/artifacts/").mock(
                side_effect=lambda _request: httpx.Response(200, content=self.stored)
            )

    respx_mock._assert_all_called = False
    return Toolbox()


async def _export(client, output, format_name="txt", **options):
    return await client.export(
        DOCUMENT, output, format_name=format_name, revision="r1", lang="de", **options
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(("format_name", "labels"), [("txt", None), ("html", LABELS)])
async def test_the_request_binds_the_document_and_the_file_is_written(
    client, toolbox, tmp_path, format_name, labels
):
    toolbox.answer = _envelope(format_name)
    output = tmp_path / f"doc.{format_name}"

    result = await _export(client, output, format_name, labels=labels)

    assert output.read_bytes() == CONTENT
    assert result["provenance"]["provider_version"] == "1.0.0"
    options = {"lang": "de"} | ({"labels": LABELS} if labels else {})
    assert _sent(toolbox.execute) == {
        "contract": "canonical-export@1",
        "representation": "docstruct-canonical-mapping",
        "source": SOURCE,
        "document": DOCUMENT,
        "format": format_name,
        "authorization": {"profile": format_name, "options": options, "recovery": "none"},
    }
    # The receipt is evidence kept by the Toolbox: only the file is downloaded.
    assert [call.request.url.path.rsplit("/", 1)[-1] for call in toolbox.artifact.calls] == [
        result["document"]["artifact"]["artifact_id"]
    ]


@pytest.mark.asyncio
async def test_the_object_markers_go_as_an_option(client, toolbox, tmp_path):
    await _export(client, tmp_path / "doc.txt", object_markers=MARKERS)

    options = _sent(toolbox.execute)["authorization"]["options"]
    assert options == {"lang": "de", "object_markers": MARKERS}


MARKERS = {"image": "Bild", "table": "Tabelle", "math": "Formel"}


@pytest.mark.parametrize("cache_hit", [False, True])
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ({}, {"object_markers": MARKERS}),
        ({"object_markers": MARKERS}, {}),
        ({"object_markers": MARKERS}, {"object_markers": {**MARKERS, "image": "Foto"}}),
    ],
    ids=["unmarked-for-marked", "marked-for-unmarked", "other-words"],
)
@pytest.mark.asyncio
async def test_the_answer_to_another_request_about_the_document_is_refused(
    client, toolbox, tmp_path, first, second, cache_hit
):
    """RV1319-01: source, format and digests are all right, and the file is another one."""
    output = tmp_path / "doc.txt"
    answer = await _export(client, output, **first)
    output.write_bytes(b"previous")
    downloads = toolbox.artifact.call_count
    toolbox.answer = {**answer, "provenance": {**answer["provenance"], "cache_hit": cache_hit}}

    with pytest.raises(ToolboxContractViolation, match="did not answer the request"):
        await _export(client, output, **second)

    assert toolbox.artifact.call_count == downloads
    assert output.read_bytes() == b"previous"
    await _export(client, output, **first)
    assert output.read_bytes() == CONTENT


@pytest.mark.parametrize(
    "named", [None, [], "sha256:" + "0" * 64, ["sha256:" + "0" * 64], [None], {}]
)
@pytest.mark.asyncio
async def test_an_answer_that_does_not_name_its_request_is_refused(client, toolbox, tmp_path, named):
    toolbox.answer = _envelope()
    toolbox.answer["provenance"]["input_fingerprints"] = named
    with pytest.raises(ToolboxContractViolation, match="did not answer the request"):
        await _export(client, tmp_path / "doc.txt")
    assert not toolbox.artifact.called


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("contract",), "canonical-export@2"),
        (("source", "document_id"), "doc-2"),
        (("source", "revision"), "r2"),
        (("source", "digest"), "sha256:" + "0" * 64),
        (("format",), "html"),
        (("profile",), "html"),
        (("artifact",), None),
        (("artifact", "artifact_id"), "not-a-digest"),
        (("artifact", "artifact_id"), "0" * 64),
        (("artifact", "media_type"), "text/html"),
        (("artifact", "size_bytes"), None),
        (("artifact", "size_bytes"), True),
        (("artifact", "size_bytes"), len(CONTENT) + 1),
        (("receipt",), None),
        (("receipt", "artifact_id"), None),
        (("receipt", "media_type"), "text/plain"),
        (("receipt", "size_bytes"), 0),
    ],
    ids=lambda value: ".".join(value) if isinstance(value, tuple) else None,
)
@pytest.mark.asyncio
async def test_an_answer_that_does_not_match_the_request_writes_nothing(
    client, toolbox, tmp_path, path, value
):
    answer = copy.deepcopy(_envelope())
    target = answer["document"]
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    toolbox.answer = answer
    output = tmp_path / "doc.txt"
    output.write_bytes(b"previous")

    with pytest.raises(ToolboxContractViolation):
        await _export(client, output)

    assert [file.name for file in tmp_path.iterdir()] == ["doc.txt"]
    assert output.read_bytes() == b"previous"


@pytest.mark.parametrize("name", ["capability", "provider"])
@pytest.mark.parametrize("value", ["unrelated.capability@9", "document.export.canonical", "", None])
@pytest.mark.asyncio
async def test_an_answer_of_another_operation_is_refused_before_the_download(
    client, toolbox, tmp_path, name, value
):
    toolbox.answer = {**_envelope(), name: value}
    with pytest.raises(ToolboxContractViolation, match=f"another {name}"):
        await _export(client, tmp_path / "doc.txt")
    toolbox.answer = {key: item for key, item in _envelope().items() if key != name}
    with pytest.raises(ToolboxContractViolation, match=f"another {name}"):
        await _export(client, tmp_path / "doc.txt")
    assert not toolbox.artifact.called
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_the_endpoint_that_takes_over_must_answer_as_the_same_provider(respx_mock, tmp_path):
    catalog = {
        "capabilities": [{"id": "document.export.canonical", "version": 1}],
        "providers": [{"id": "docstruct-export", "capabilities": ["document.export.canonical"]}],
    }
    for name, payload in catalog.items():
        respx_mock.get(f"http://second.test/v1/{name}").mock(return_value=httpx.Response(200, json=payload))
    path = "/v1/capabilities/document.export.canonical:execute"
    respx_mock.post(f"http://first.test{path}").mock(side_effect=httpx.ConnectError("refused"))
    second = respx_mock.post(f"http://second.test{path}").mock(
        return_value=httpx.Response(200, json={**_envelope(), "provider": "other-provider"})
    )
    client = ToolboxCanonicalExportClient(
        endpoints=["http://first.test", "http://second.test"], timeout_seconds=30, retries=0
    )
    try:
        with pytest.raises(ToolboxContractViolation, match="another provider"):
            await _export(client, tmp_path / "doc.txt")
    finally:
        await client.close()
    assert second.called
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_an_answer_without_a_document_is_refused(client, toolbox, tmp_path):
    toolbox.answer = {**_envelope(), "document": None}
    with pytest.raises(ToolboxContractViolation, match="no 'document' field"):
        await _export(client, tmp_path / "doc.txt")
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_swapped_bytes_are_refused(client, toolbox, tmp_path):
    toolbox.stored = b"X" * len(CONTENT)
    with pytest.raises(ToolboxContractViolation):
        await _export(client, tmp_path / "doc.txt")
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_an_unavailable_toolbox_writes_nothing(client, respx_mock, tmp_path):
    respx_mock.post(EXECUTE_URL).mock(side_effect=httpx.ConnectError("offline"))
    with pytest.raises(ToolboxProviderUnavailable):
        await _export(client, tmp_path / "doc.txt")
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_an_unknown_format_is_refused_before_the_call(client, toolbox, tmp_path):
    with pytest.raises(ToolboxInvalidInput, match="docx"):
        await _export(client, tmp_path / "doc.docx", "docx")
    assert not toolbox.execute.called


@pytest.mark.parametrize("value", [float("nan"), float("inf"), "\ud800", object()])
def test_a_document_outside_strict_json_has_no_digest(value):
    with pytest.raises(ToolboxInvalidInput, match="not strict JSON"):
        document_digest({"id": "d", "value": value})


def test_the_digest_ignores_key_order_and_keeps_unicode():
    assert document_digest({"b": 1, "a": "δ"}) == document_digest({"a": "δ", "b": 1})
    assert document_digest({"a": "δ", "b": 1}) == (
        "sha256:" + hashlib.sha256('{"a":"δ","b":1}'.encode()).hexdigest()
    )


@pytest.mark.asyncio
async def test_a_request_above_the_limit_is_refused_without_a_call(client, toolbox, monkeypatch, tmp_path):
    async def export():
        return await client.export(
            DOCUMENT, tmp_path / "file", format_name="txt", revision="r1", lang="de"
        )

    await export()
    size = len(module._canonical_json(_sent(toolbox.execute)))

    monkeypatch.setattr(module, "MAX_REQUEST_BYTES", size)
    await export()
    assert toolbox.execute.call_count == 2

    monkeypatch.setattr(module, "MAX_REQUEST_BYTES", size - 1)
    with pytest.raises(ToolboxUploadTooLarge, match=str(size)):
        await export()
    assert toolbox.execute.call_count == 2
    await client.close()
