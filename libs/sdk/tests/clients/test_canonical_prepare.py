"""ToolboxCanonicalPrepareClient: the request, the evidence and every refusal."""

from __future__ import annotations

import json
from email import message_from_bytes

import httpx
import pytest

from acessilia_sdk.toolbox import (
    ToolboxContractViolation,
    ToolboxInvalidInput,
    ToolboxUploadTooLarge,
)
from acessilia_sdk.toolbox.clients import (
    ToolboxCanonicalPrepareClient,
    canonical_prepare as module,
)
from acessilia_sdk.toolbox.clients.canonical_export import document_digest

BASE_URL = "http://localhost:8002"
EXECUTE_URL = f"{BASE_URL}/v1/capabilities/document.canonical.prepare:execute"
STRUCTURE = {"representation": "text", "text": "Δοκιμή"}
OPTIONS = {
    "document_id": "d-1",
    "revision": "r-1",
    "document": {"default_title": "Δοκιμή", "language": "de"},
    "texts": {"letterhead": "Logo. {lines}."},
    "conversions": [{"display": True, "latex": "x", "speech": "ix"}],
}


def _answer(request: dict) -> dict:
    result = {
        "contract": "canonical-prepare@1",
        "source": request["source"],
        "document": {"id": "d-1", "sections": []},
    }
    content = {key: value for key, value in request.items() if key != "contract"}
    result["binding"] = {
        "input_digest": document_digest(content),
        "result_digest": document_digest(result),
    }
    return {
        "status": "succeeded",
        "capability": "document.canonical.prepare@1",
        "provider": "docstruct-canonical",
        "document": result,
        "provenance": {"provider_version": "1.0.0"},
    }


@pytest.fixture
def toolbox(respx_mock):
    """The Toolbox's answer to each request; a test sets ``change`` to alter it."""

    class Toolbox:
        change = staticmethod(lambda envelope: None)
        sent: dict = {}

        def __init__(self) -> None:
            self.execute = respx_mock.post(EXECUTE_URL).mock(side_effect=self.answer)

        def answer(self, request: httpx.Request) -> httpx.Response:
            head = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n"
            [upload] = [
                part
                for part in message_from_bytes(head + request.content).get_payload()
                if part.get_filename()
            ]
            assert upload.get_filename() == "canonical-prepare-request.json"
            self.sent = json.loads(upload.get_payload(decode=True))
            envelope = _answer(self.sent)
            self.change(envelope)
            return httpx.Response(200, json=envelope)

    respx_mock._assert_all_called = False
    return Toolbox()


@pytest.fixture
def client() -> ToolboxCanonicalPrepareClient:
    return ToolboxCanonicalPrepareClient(base_url=BASE_URL, timeout_seconds=30, retries=0)


@pytest.mark.asyncio
async def test_the_request_states_its_source_and_the_envelope_comes_back(toolbox, client):
    envelope = await client.prepare(STRUCTURE, **OPTIONS)

    assert toolbox.sent == {
        "contract": "canonical-prepare@1",
        "source": {
            "document_id": "d-1",
            "revision": "r-1",
            "digest": document_digest(STRUCTURE),
        },
        "structure": STRUCTURE,
        "document": OPTIONS["document"],
        "texts": OPTIONS["texts"],
        "conversions": OPTIONS["conversions"],
        "recorded_conversions": [],
    }
    assert envelope == _answer(toolbox.sent)


@pytest.mark.parametrize(
    "change",
    [
        lambda e: e.update(capability="document.canonical.prepare@2"),
        lambda e: e.update(provider="other"),
        lambda e: e.update(document=None),
        lambda e: e["document"].update(contract="canonical-prepare@2"),
        lambda e: e["document"]["source"].update(revision="r-2"),
        lambda e: e["document"].update(binding=None),
        lambda e: e["document"]["binding"].update(input_digest="sha256:0"),
        lambda e: e["document"]["document"].update(title="changed after the digest"),
    ],
    ids=[
        "capability",
        "provider",
        "no-result",
        "contract",
        "source",
        "no-binding",
        "input-digest",
        "result-digest",
    ],
)
@pytest.mark.asyncio
async def test_an_answer_that_does_not_match_is_refused(toolbox, client, change):
    toolbox.change = change
    with pytest.raises(ToolboxContractViolation):
        await client.prepare(STRUCTURE, **OPTIONS)


@pytest.mark.asyncio
async def test_a_request_the_contract_cannot_take_is_never_sent(toolbox, client, monkeypatch):
    with pytest.raises(ToolboxInvalidInput):
        await client.prepare({"representation": "text", "text": float("nan")}, **OPTIONS)
    monkeypatch.setattr(module, "MAX_REQUEST_BYTES", 100)
    with pytest.raises(ToolboxUploadTooLarge):
        await client.prepare(STRUCTURE, **OPTIONS)
    assert not toolbox.execute.called
