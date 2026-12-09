"""ToolboxUnicodeRepairClient sends document.text.repair_unicode@1 over HTTP."""

from __future__ import annotations

import json
from email.parser import BytesParser
from email.policy import HTTP

import httpx
import pytest
import respx

from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient

BASE = "http://toolbox.test"
ROUTE = f"{BASE}/v1/capabilities/document.text.repair_unicode:execute"
REQUEST_PAYLOAD = {
    "contract": "unicode-repair-request@1",
    "mode": "repair",
    "language": "pt-BR",
    "policy": {
        "standalone_spacing_min": 2,
        "allow_standalone_override": False,
        "overlay_host_tolerance": 4.0,
    },
    "elements": [
        {
            "id": "p-1",
            "block_type": "prose",
            "page_number": 1,
            "bbox": [0.0, 0.0, 1.0, 1.0],
            "text": "texto",
            "table_ast": None,
            "overlay_already_resolved": False,
        }
    ],
}
RESPONSE_ENVELOPE = {
    "status": "succeeded",
    "capability": "document.text.repair_unicode@1",
    "provider": "docstruct-text",
    "document": {"contract": "unicode-repair-result@1", "mode": "repair"},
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
async def test_repair_uploads_request_json_with_default_provider() -> None:
    client = ToolboxUnicodeRepairClient(base_url=BASE, api_key="secret")
    try:
        with respx.mock() as router:
            route = router.post(ROUTE).mock(
                return_value=httpx.Response(200, json=RESPONSE_ENVELOPE)
            )
            envelope = await client.repair(REQUEST_PAYLOAD)

        request = route.calls.last.request
        assert request.headers["Authorization"] == "Bearer secret"
        parts = _multipart_parts(request)
        assert parts["provider"][1].decode("utf-8") == "docstruct-text"
        assert "no_cache" not in parts
        content_type, body = parts["file"]
        assert content_type == "application/json"
        assert json.loads(body.decode("utf-8")) == REQUEST_PAYLOAD
        assert envelope == RESPONSE_ENVELOPE
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_repair_honors_custom_provider_and_no_cache() -> None:
    client = ToolboxUnicodeRepairClient(base_url=BASE, provider="custom-unicode")
    try:
        with respx.mock() as router:
            route = router.post(ROUTE).mock(
                return_value=httpx.Response(200, json=RESPONSE_ENVELOPE)
            )
            await client.repair(REQUEST_PAYLOAD, use_remote_cache=False)

        parts = _multipart_parts(route.calls.last.request)
        assert parts["provider"][1].decode("utf-8") == "custom-unicode"
        assert parts["no_cache"][1].decode("utf-8") == "true"
    finally:
        await client.close()
