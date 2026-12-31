"""Readiness contracts and early rejection of empty job uploads."""

import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from backend.api import worker
from backend.api.limiter import limiter
from backend.api.routes import health, jobs
from backend.config.settings import Settings, settings
from tests.readiness_support import export_readiness


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body", [[], None, "ready", 1, True, {}, {"status": "unavailable"}]
)
@pytest.mark.parametrize("fallback", [False, True])
async def test_readiness_rejects_invalid_contract_and_tries_next_endpoint(
    monkeypatch, body, fallback
):
    original = httpx.AsyncClient
    seen = []

    def upstream(request):
        seen.append(request.url.host)
        published = export_readiness(request.url.path)
        if request.url.host == "second.test" and published is not None:
            return published
        return httpx.Response(
            200,
            content=json.dumps(
                {"provider": request.url.path.split("/")[-2], "healthy": True}
                if request.url.host == "second.test"
                else body
            ).encode(),
            headers={"content-type": "application/json"},
        )

    monkeypatch.setattr(
        settings,
        "toolbox_base_urls",
        "http://first.test,http://second.test" if fallback else "http://first.test",
    )
    monkeypatch.setattr(settings, "fusion_mode", "single")
    monkeypatch.setattr(
        health.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(upstream), **kwargs),
    )
    app = FastAPI()
    app.include_router(health.router)
    async with original(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False),
        base_url="http://core.test",
    ) as client:
        response = await client.get("/ready")
    assert response.status_code == (200 if fallback else 503)
    # The second endpoint answers for the extraction, then for the assembly
    # and the TXT/HTML export: their health, its catalogue and the storage.
    assert seen[0] == "first.test"
    assert set(seen[1:]) == ({"second.test"} if fallback else set())


@pytest.mark.asyncio
async def test_readiness_probes_each_structural_provider_with_the_toolbox_key(monkeypatch):
    original = httpx.AsyncClient
    seen = []

    def upstream(request):
        seen.append((request.url.path, request.headers.get("authorization")))
        provider = request.url.path.split("/")[-2]
        return export_readiness(request.url.path) or httpx.Response(
            200, json={"provider": provider, "healthy": True}
        )

    monkeypatch.setattr(settings, "toolbox_base_urls", "http://first.test")
    monkeypatch.setattr(settings, "toolbox_api_key", "global-key")
    monkeypatch.setattr(settings, "toolbox_provider", "docling")
    monkeypatch.setattr(settings, "fusion_mode", "dual")
    monkeypatch.setattr(settings, "fusion_secondary_provider", "mineru")
    monkeypatch.setattr(
        health.httpx,
        "AsyncClient",
        lambda **kwargs: original(transport=httpx.MockTransport(upstream), **kwargs),
    )
    app = FastAPI()
    app.include_router(health.router)
    async with original(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False),
        base_url="http://core.test",
    ) as client:
        response = await client.get("/ready")
    assert response.status_code == 200
    assert {key for _, key in seen} == {"Bearer global-key"}
    paths = [path for path, _ in seen]
    assert paths[:4] == [
        "/v1/providers/docling/health",
        "/v1/providers/docstruct-canonical/health",
        "/v1/providers/docstruct-export/health",
        "/v1/providers/mineru/health",
    ]
    assert set(paths[4:]) == {"/v1/capabilities", "/v1/providers", "/v1/ready"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "environment,expected_paths",
    [
        (
            {"TOOLBOX_PROVIDER": "", "FUSION_MODE": "single"},
            ["/v1/providers/docling/health"],
        ),
        (
            {"FUSION_MODE": "dual", "FUSION_SECONDARY_PROVIDER": ""},
            ["/v1/providers/docling/health", "/v1/providers/mineru/health"],
        ),
    ],
    ids=["primary-empty", "secondary-empty"],
)
async def test_readiness_probes_the_default_providers_for_empty_extraction_settings(
    monkeypatch, tmp_path, environment, expected_paths
):
    """#1273: an empty provider variable is the default, so /ready never asks /v1/providers//health."""
    for variable in ("TOOLBOX_PROVIDER", "FUSION_SECONDARY_PROVIDER"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("TOOLBOX_BASE_URL", "http://toolbox.test")
    monkeypatch.setenv("TOOLBOX_BASE_URLS", "")
    for variable, value in environment.items():
        monkeypatch.setenv(variable, value)
    configured = Settings(
        temp_dir=tmp_path / "temp",
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
    )
    requests = []
    original = httpx.AsyncClient

    def upstream(request):
        requests.append(request.url.path)
        published = export_readiness(request.url.path)
        if published is not None:
            return published
        provider = request.url.path.split("/")[-2]
        return httpx.Response(200, json={"provider": provider, "healthy": True})

    monkeypatch.setattr(health.settings, "toolbox_base_url", configured.toolbox_base_url)
    monkeypatch.setattr(health.settings, "toolbox_base_urls", configured.toolbox_base_urls)
    monkeypatch.setattr(health.settings, "toolbox_api_key", "test-key")
    monkeypatch.setattr(health.settings, "toolbox_provider", configured.toolbox_provider)
    monkeypatch.setattr(health.settings, "fusion_mode", configured.fusion_mode)
    monkeypatch.setattr(
        health.settings,
        "fusion_secondary_provider",
        configured.fusion_secondary_provider,
    )
    monkeypatch.setattr(
        health.httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(upstream), **kw),
    )
    response = await health.ready()
    assert response.status_code == 200
    assert "/v1/providers//health" not in requests
    health_paths = [path for path in requests if path.endswith("/health")]
    assert all(path in health_paths for path in expected_paths)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload,filename,expected",
    [
        (b"", "input.pdf", 400),
        (b"%PDF-fixture", "input.pdf", 202),
        (b"x" * 33, "input.pdf", 413),
        (b"<p>HTML</p>", "input.html", 202),
        (b"", "input.html", 400),
    ],
)
async def test_upload_rejects_empty_and_oversized_before_persistence_or_queue(
    tmp_path, monkeypatch, payload, filename, expected
):
    queued, persisted = [], []

    async def enqueue(item):
        queued.append(item)
        return len(queued)

    monkeypatch.setattr(settings, "temp_dir", tmp_path)
    monkeypatch.setattr(settings, "max_file_size_mb", 32 / (1024 * 1024))
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(
        jobs, "unified_queue", SimpleNamespace(qsize=lambda: 0, enqueue=enqueue)
    )
    monkeypatch.setattr(worker, "queued_jobs", {})
    monkeypatch.setattr(jobs, "save_request", lambda *args: persisted.append(args[0]))
    monkeypatch.setattr(jobs, "save_status", lambda *args: None)
    app = FastAPI()
    app.state.limiter = limiter
    app.include_router(jobs.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app), base_url="http://core.test"
    ) as client:
        response = await client.post(
            "/jobs",
            files={
                "document_file": (
                    filename,
                    payload,
                    "text/html" if filename.endswith(".html") else "application/pdf",
                )
            },
        )
    assert response.status_code == expected
    assert len(queued) == len(persisted) == (1 if expected == 202 else 0)
    paths = list((tmp_path / "uploads").iterdir())
    assert len(paths) == (1 if expected == 202 else 0)
    if expected == 202:
        assert paths[0].read_bytes() == payload
