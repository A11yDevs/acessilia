"""ToolboxFusionCandidateClient sends document.fusion.candidate@1 over HTTP."""

from __future__ import annotations

import json
from email.parser import BytesParser
from email.policy import HTTP

import httpx
import pytest
import respx

from acessilia_sdk.toolbox.clients import ToolboxFusionCandidateClient

BASE = "http://toolbox.test"
ROUTE = f"{BASE}/v1/capabilities/document.fusion.candidate:execute"
REQUEST_PAYLOAD = {
    "contract": "fusion-candidate@1",
    "context": {
        "document_id": "sha256:" + "a" * 64,
        "revision": "1",
        "mode": "dual",
        "strategy": "default",
        "input_digest": "sha256:" + "a" * 64,
    },
    "primary": {"provider": "docling", "structure": {"pages": [], "elements": []}},
    "secondary": {"provider": "mineru", "structure": {"pages": [], "elements": []}},
}
RESPONSE_ENVELOPE = {
    "status": "succeeded",
    "capability": "document.fusion.candidate@1",
    "provider": "docstruct-fusion",
    "document": {"contract": "fusion-candidate@1", "mode": "dual"},
}


def _multipart_parts(request: httpx.Request) -> dict[str, tuple[str | None, bytes]]:
    raw = (
        f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode("ascii")
        + request.content
    )
    message = BytesParser(policy=HTTP).parsebytes(raw)
    parts: dict[str, tuple[str | None, bytes]] = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if name is not None:
            parts[name] = (part.get_content_type(), part.get_payload(decode=True) or b"")
    return parts


@pytest.mark.asyncio
async def test_candidate_uploads_request_json_with_default_provider() -> None:
    client = ToolboxFusionCandidateClient(base_url=BASE, api_key="secret")
    try:
        with respx.mock() as router:
            route = router.post(ROUTE).mock(
                return_value=httpx.Response(200, json=RESPONSE_ENVELOPE)
            )
            envelope = await client.candidate(REQUEST_PAYLOAD)

        request = route.calls.last.request
        assert request.headers["Authorization"] == "Bearer secret"
        parts = _multipart_parts(request)
        assert parts["provider"][1].decode("utf-8") == "docstruct-fusion"
        assert "no_cache" not in parts
        content_type, body = parts["file"]
        assert content_type == "application/json"
        assert json.loads(body.decode("utf-8")) == REQUEST_PAYLOAD
        assert envelope == RESPONSE_ENVELOPE
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_candidate_honors_custom_provider_and_no_cache() -> None:
    client = ToolboxFusionCandidateClient(
        base_url=BASE, provider="custom-fusion"
    )
    try:
        with respx.mock() as router:
            route = router.post(ROUTE).mock(
                return_value=httpx.Response(200, json=RESPONSE_ENVELOPE)
            )
            await client.candidate(REQUEST_PAYLOAD, use_remote_cache=False)

        parts = _multipart_parts(route.calls.last.request)
        assert parts["provider"][1].decode("utf-8") == "custom-fusion"
        assert parts["no_cache"][1].decode("utf-8") == "true"
    finally:
        await client.close()
