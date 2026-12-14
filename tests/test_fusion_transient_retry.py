"""Transient extraction recovery must preserve real single-provider fallback.

Retries come from the SDK client (``TOOLBOX_RETRIES``, docs/adr/0006), so
these tests drive real ``ToolboxStructureClient``s over mocked HTTP instead of
fakes that would bypass the retry.
"""

from collections import Counter

import httpx
import pytest
import respx

from acessilia_core.pipeline.fusion import extract_fused
from acessilia_sdk.toolbox import ToolboxProviderUnavailable
from backend.config.settings import settings
from tests.core_config_support import toolbox_config

BASE_URL = "http://toolbox.test"
EXECUTE = f"{BASE_URL}/v1/capabilities/document.structure.extract:execute"


@pytest.fixture(autouse=True)
def toolbox_settings(monkeypatch):
    # No wait between retries, through the public setting rather than the
    # SDK's internal sleep (ADR-0018).
    monkeypatch.setattr(settings, "toolbox_retry_backoff_seconds", 0)
    monkeypatch.setattr(settings, "toolbox_base_url", BASE_URL)
    monkeypatch.setattr(settings, "toolbox_base_urls", "")
    monkeypatch.setattr(settings, "toolbox_api_key", "")
    monkeypatch.setattr(settings, "toolbox_retries", 1)


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "synthetic.pdf"
    path.write_bytes(b"%PDF-1.4 synthetic")
    return path


def _payload(provider: str) -> dict:
    return {
        "status": "succeeded",
        "provider": provider,
        "document": {
            "elements": [
                {
                    "type": "paragraph",
                    "text": "Shared accessible text",
                    "reading_order": 1,
                    "page": 0,
                    "bbox": [0, 0, 100, 30],
                    "page_size": [100, 100],
                }
            ]
        },
    }


def _provider_of(request: httpx.Request) -> str:
    """The value of the ``provider`` form field of a multipart execute call."""
    body = request.content.decode(errors="ignore")
    for provider in ("docling", "mineru"):
        if f'name="provider"\r\n\r\n{provider}\r\n' in body:
            return provider
    # Raised inside the mock handler, this surfaces as a transport error, so
    # carry the body to make a change in the form encoding easy to spot.
    raise AssertionError(f"request without a known provider field: {body[:500]!r}")


def mock_toolbox(router, respond):
    """``respond(provider, attempt)`` returns the response for each call."""
    calls = Counter()

    def handler(request: httpx.Request) -> httpx.Response:
        provider = _provider_of(request)
        calls[provider] += 1
        return respond(provider, calls[provider])

    router.post(EXECUTE).mock(side_effect=handler)
    return calls


def _ok(provider: str) -> httpx.Response:
    return httpx.Response(200, json=_payload(provider))


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["docling", "mineru"])
@pytest.mark.parametrize("status", [503, 504])
async def test_an_uncertain_extraction_is_not_retried(source, provider, status):
    """After dispatch an unmarked 503/504 is uncertain: one attempt, then fallback."""
    other = "mineru" if provider == "docling" else "docling"
    with respx.mock() as router:
        calls = mock_toolbox(
            router,
            lambda p, n: httpx.Response(status, json={"detail": "busy"})
            if p == provider
            else _ok(p),
        )
        result = await extract_fused(
            source, primary_provider="docling", secondary_provider="mineru",
            toolbox=toolbox_config(),
        )
    assert result["provider"] == other
    assert calls == {provider: 1, other: 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [400, 401, 422])
async def test_permanent_failure_is_not_retried(source, status):
    with respx.mock() as router:
        calls = mock_toolbox(
            router,
            lambda p, n: httpx.Response(status, json={"detail": "no"})
            if p == "docling"
            else _ok(p),
        )
        result = await extract_fused(
            source, primary_provider="docling", secondary_provider="mineru",
            toolbox=toolbox_config(),
        )
    assert result["provider"] == "mineru"
    assert calls == {"docling": 1, "mineru": 1}


@pytest.mark.asyncio
async def test_unexpected_error_is_propagated_without_retry(monkeypatch, source):
    calls = Counter()

    class Client:
        def __init__(self, provider, _toolbox):
            self.provider = provider

        async def close(self):
            pass

        async def extract_structure(self, *args, **kwargs):
            calls[self.provider] += 1
            if self.provider == "docling":
                raise RuntimeError("synthetic bug")
            return _payload(self.provider)

    monkeypatch.setattr("acessilia_core.pipeline.fusion._structure_client", Client)
    with pytest.raises(RuntimeError):
        await extract_fused(
            source, primary_provider="docling", secondary_provider="mineru",
            toolbox=toolbox_config(),
        )
    assert calls["docling"] == 1


@pytest.mark.asyncio
async def test_persistent_transient_failure_falls_back_without_retrying(source):
    with respx.mock() as router:
        calls = mock_toolbox(
            router,
            lambda p, n: httpx.Response(504, json={"detail": "slow"})
            if p == "docling"
            else _ok(p),
        )
        result = await extract_fused(
            source, primary_provider="docling", secondary_provider="mineru",
            toolbox=toolbox_config(),
        )
    assert result["provider"] == "mineru"
    assert calls == {"docling": 1, "mineru": 1}


@pytest.mark.asyncio
async def test_both_persistently_unavailable_stop_after_one_attempt(source):
    with respx.mock() as router:
        calls = mock_toolbox(
            router, lambda p, n: httpx.Response(503, json={"detail": "down"})
        )
        with pytest.raises(ToolboxProviderUnavailable):
            await extract_fused(
                source, primary_provider="docling", secondary_provider="mineru",
                toolbox=toolbox_config(),
            )
    assert calls == {"docling": 1, "mineru": 1}


@pytest.mark.asyncio
async def test_retries_follow_the_setting(monkeypatch, source):
    monkeypatch.setattr(settings, "toolbox_retries", 0)
    with respx.mock() as router:
        calls = mock_toolbox(
            router,
            lambda p, n: httpx.Response(503, json={"detail": "down"})
            if p == "docling"
            else _ok(p),
        )
        result = await extract_fused(
            source, primary_provider="docling", secondary_provider="mineru",
            toolbox=toolbox_config(),
        )
    assert result["provider"] == "mineru"
    assert calls == {"docling": 1, "mineru": 1}
