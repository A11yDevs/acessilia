"""A missing artifact is recovered from the source file in core extraction (#902).

The SDK's dual fusion retries a provider with the source file when the Toolbox
answers ``artifact_not_found``; the core extractor must do the same, for the
primary and the secondary call, and record it in the run's configuration.
"""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import pytest
import respx
from core_config_support import fusion_config, paths_config, toolbox_config

from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_sdk.toolbox.clients import ToolboxArtifactClient, ToolboxStructureClient
from acessilia_sdk.toolbox.errors import ToolboxArtifactNotFound, ToolboxError

BASE = "http://toolbox.test"
CAPABILITY = "document.structure.extract"
ARTIFACT_ID = "sha256:" + "ab" * 32
PAYLOAD = b"%PDF-source for the fallback"
URL = BASE + f"/v1/capabilities/{CAPABILITY}:execute"


def _answer(requests: list[httpx.Request], provider: str):
    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if b"artifact_id=" in request.content:
            return httpx.Response(404, json={"code": "artifact_not_found"})
        assert PAYLOAD in request.content
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "provider": provider,
                "document": {"pages": [], "elements": []},
                "provenance": {"provider_version": "test"},
            },
        )

    return respond


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "doc.pdf"
    path.write_bytes(PAYLOAD)
    return path


@pytest.mark.asyncio
async def test_primary_artifact_not_found_resends_the_source(source: Path) -> None:
    requests: list[httpx.Request] = []
    structure = ToolboxStructureClient(endpoints=[BASE], provider="docling", retries=0)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(URL).mock(side_effect=_answer(requests, "docling"))
            result, error = await ToolboxManifestExtractor()._extract_primary(
                structure,
                source,
                artifact_id=ARTIFACT_ID,
                toolbox_config=toolbox_config(),
                operations=None,
                dual_enabled=True,
                extraction_failures={},
                primary_provider="docling",
            )
    finally:
        await structure.close()
    assert error is None
    assert result is not None and result["status"] == "succeeded"
    assert len(requests) == 2
    assert PAYLOAD not in requests[0].content
    assert PAYLOAD in requests[1].content


@pytest.mark.asyncio
async def test_secondary_artifact_not_found_resends_the_source(source: Path) -> None:
    requests: list[httpx.Request] = []
    fallbacks: list[str] = []
    structure = ToolboxStructureClient(endpoints=[BASE], provider="docling", retries=0)
    secondary = ToolboxStructureClient(endpoints=[BASE], provider="mineru", retries=0)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(URL).mock(side_effect=_answer(requests, "mineru"))
            result = await ToolboxManifestExtractor()._extract_secondary(
                structure,
                None,
                secondary,
                source,
                artifact_id=ARTIFACT_ID,
                secondary_provider="mineru",
                toolbox_config=toolbox_config(),
                started_clock=time.perf_counter(),
                has_primary=True,
                operations=None,
                artifact_fallbacks=fallbacks,
            )
    finally:
        await structure.close()
        await secondary.close()
    assert result["status"] == "succeeded"
    assert len(requests) == 2
    assert PAYLOAD not in requests[0].content
    assert PAYLOAD in requests[1].content
    assert fallbacks == ["mineru"]


@pytest.mark.asyncio
async def test_fallback_is_recorded_in_the_run_configuration(source: Path) -> None:
    requests: list[httpx.Request] = []
    structure = ToolboxStructureClient(endpoints=[BASE], provider="docling", retries=0)
    artifacts = ToolboxArtifactClient(endpoints=[BASE], retries=0)
    extractor = ToolboxManifestExtractor(client=structure, artifact_client=artifacts)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(BASE + "/v1/artifacts").respond(200, json={"artifact_id": ARTIFACT_ID})
            router.post(URL).mock(side_effect=_answer(requests, "docling"))
            extraction = await extractor._extract_async(
                source,
                dual_fusion=False,
                fusion_config=fusion_config(),
                toolbox_config=toolbox_config(
                    base_url=BASE, base_urls="", use_artifact_store=True
                ),
                data_dir=paths_config().data_dir,
                operations=None,
            )
    finally:
        await artifacts.close()
        await structure.close()
    assert extraction.artifact_id == ARTIFACT_ID
    assert extraction.configuration["artifact_fallbacks"] == ["docling"]
    assert "extraction_failures" not in extraction.configuration


@pytest.mark.asyncio
async def test_verified_pilot_never_resends_the_source(source: Path) -> None:
    requests: list[httpx.Request] = []
    structure = ToolboxStructureClient(endpoints=[BASE], provider="docling", retries=0)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(URL).mock(side_effect=_answer(requests, "docling"))
            with pytest.raises(ToolboxArtifactNotFound):
                await ToolboxManifestExtractor()._extract_primary(
                    structure,
                    source,
                    artifact_id=ARTIFACT_ID,
                    toolbox_config=toolbox_config(verify_authority=True),
                    operations=None,
                    dual_enabled=True,
                    extraction_failures={},
                    primary_provider="docling",
                )
    finally:
        await structure.close()
    assert len(requests) == 1
    assert PAYLOAD not in requests[0].content


@pytest.mark.asyncio
async def test_failed_source_resend_propagates_without_another_attempt(source: Path) -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if b"artifact_id=" in request.content:
            return httpx.Response(404, json={"code": "artifact_not_found"})
        return httpx.Response(500, json={})

    structure = ToolboxStructureClient(endpoints=[BASE], provider="docling", retries=0)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(URL).mock(side_effect=respond)
            result, error = await ToolboxManifestExtractor()._extract_primary(
                structure,
                source,
                artifact_id=ARTIFACT_ID,
                toolbox_config=toolbox_config(),
                operations=None,
                dual_enabled=True,
                extraction_failures={},
                primary_provider="docling",
            )
    finally:
        await structure.close()
    assert result is None
    assert isinstance(error, ToolboxError)
    assert not isinstance(error, ToolboxArtifactNotFound)
    assert len(requests) == 2
