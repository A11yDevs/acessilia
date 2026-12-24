"""Whether an endpoint can serve a delivery: its catalogue and its storage."""

from __future__ import annotations

import httpx
import pytest

from acessilia_sdk.toolbox import ToolboxEndpoint, endpoint_serves
from acessilia_sdk.toolbox.catalog import Requirement

BASE_URL = "http://toolbox.test"
EXPORT = Requirement("document.export.canonical", "docstruct-export")
PUBLISHED = {
    "/v1/capabilities": [{"id": EXPORT.capability_id, "version": 1}],
    "/v1/providers": [{"id": EXPORT.provider, "capabilities": [EXPORT.capability_id]}],
    "/v1/ready": {"status": "ready", "checks": {"catalog": True, "structure": True, "storage": True}},
}


def _ready(storage) -> dict:
    return {"status": "unavailable", "checks": {"catalog": True, "structure": False, "storage": storage}}


async def _serves(respx_mock, routes) -> bool:
    respx_mock._assert_all_called = False
    for path, answer in (PUBLISHED | routes).items():
        route = respx_mock.get(BASE_URL + path)
        if isinstance(answer, Exception):
            route.mock(side_effect=answer)
        elif isinstance(answer, httpx.Response):
            route.mock(return_value=answer)
        else:
            route.mock(return_value=httpx.Response(200, json=answer))
    return await endpoint_serves(
        ToolboxEndpoint(BASE_URL), [EXPORT], api_key="key", timeout_seconds=1
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ready",
    [PUBLISHED["/v1/ready"], httpx.Response(503, json=_ready(True))],
    ids=["ready", "only-another-provider-is-down"],
)
async def test_the_binding_and_the_storage_are_enough(respx_mock, ready) -> None:
    assert await _serves(respx_mock, {"/v1/ready": ready})
    assert {call.request.headers["authorization"] for call in respx_mock.calls} == {"Bearer key"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "routes",
    [
        {"/v1/ready": httpx.Response(503, json=_ready(False))},
        {"/v1/ready": _ready(None)},
        {"/v1/ready": {"status": "ready"}},
        {"/v1/ready": []},
        {"/v1/ready": httpx.Response(200, text="not json")},
        {"/v1/ready": httpx.ConnectError("refused")},
        {"/v1/capabilities": []},
        {"/v1/capabilities": [{"id": EXPORT.capability_id, "version": 2}]},
        {"/v1/providers": [{"id": EXPORT.provider, "capabilities": ["document.export.docx"]}]},
        {"/v1/providers": httpx.ConnectError("refused")},
    ],
    ids=[
        "no-storage", "null-storage", "no-checks", "list", "not-json", "ready-down",
        "not-published", "another-version", "another-binding", "endpoint-down",
    ],
)
async def test_anything_missing_reads_as_not_served(respx_mock, routes) -> None:
    assert not await _serves(respx_mock, routes)
