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
from operations_support import FakeOperations

from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_core.manifest.toolbox_extractor_fallback import extract_structure
from acessilia_core.toolbox.toolbox_client import resume_config
from acessilia_sdk.toolbox.clients import ToolboxArtifactClient, ToolboxStructureClient
from acessilia_sdk.toolbox.errors import ToolboxArtifactNotFound, ToolboxError
from acessilia_sdk.toolbox.operation import AUTHORITY_ID_HEADER

BASE = "http://toolbox.test"
CAPABILITY = "document.structure.extract"
ARTIFACT_ID = "sha256:" + "ab" * 32
AUTHORITY = "store-verified"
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


@pytest.mark.asyncio
async def test_resumed_verified_journal_never_resends_the_source(
    source: Path, respx_mock
) -> None:
    """#1203: resume_config elevates a rolled-back config, so the guard refuses.

    The journal holds a verified operation while the current configuration says
    ``verify_authority=False``. The guard must still see the verified profile
    and let the artifact-not-found error propagate instead of re-sending the
    source.
    """
    requests: list[httpx.Request] = []
    toolbox = toolbox_config(
        base_url=BASE, base_urls="", use_artifact_store=True, retries=0
    )
    assert toolbox.verify_authority is False
    operations = FakeOperations(verify_authority=True)
    structure = ToolboxStructureClient(endpoints=[BASE], provider="docling", retries=0)
    artifacts = ToolboxArtifactClient(endpoints=[BASE], retries=0)
    try:
        respx_mock.post(BASE + "/v1/artifacts").respond(
            200, json={"artifact_id": ARTIFACT_ID}
        )
        probe = respx_mock.get(BASE + "/v1/operations/authority").respond(
            200,
            headers={AUTHORITY_ID_HEADER: AUTHORITY},
            json={"authority_id": AUTHORITY},
        )

        def execute(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            assert PAYLOAD not in request.content, (
                "the verified pilot must not resend the source"
            )
            return httpx.Response(404, json={"code": "artifact_not_found"})

        respx_mock.post(URL).mock(side_effect=execute)
        extractor = ToolboxManifestExtractor(
            client=structure, artifact_client=artifacts
        )
        with pytest.raises(ToolboxArtifactNotFound):
            await extractor._extract_async(
                source,
                dual_fusion=False,
                fusion_config=fusion_config(),
                toolbox_config=toolbox,
                data_dir=paths_config().data_dir,
                operations=operations,
            )
    finally:
        await structure.close()
        await artifacts.close()

    assert probe.called
    assert len(requests) == 1
    assert b"artifact_id=" in requests[0].content
    [begin] = operations.begins
    assert begin["verify_authority"] is True
    assert begin["authority"] is None
    assert operations.finished == [(operations.operation_id, "unresolved", True)]
    assert toolbox.verify_authority is False


@pytest.mark.asyncio
async def test_resume_config_elevation_is_what_stops_the_resend(source: Path) -> None:
    """#1203: the guard's decision comes from the elevated config, not the file.

    A smaller companion to the component test: no HTTP, no journal, only the
    composition ``resume_config`` -> guard.
    """
    elevated = resume_config(
        toolbox_config(verify_authority=False),
        FakeOperations(verify_authority=True),
    )
    assert elevated.verify_authority is True

    class _MissingArtifact:
        provider = "docling"

        def __init__(self) -> None:
            self.calls: list[dict] = []

        async def extract_structure(self, file_path=None, **kwargs):
            self.calls.append({"file_path": file_path, **kwargs})
            raise ToolboxArtifactNotFound("artifact expired")

    client = _MissingArtifact()
    fallbacks: list[str] = []
    with pytest.raises(ToolboxArtifactNotFound):
        await extract_structure(
            client,
            source,
            artifact_id=ARTIFACT_ID,
            provider="docling",
            toolbox_config=elevated,
            artifact_fallbacks=fallbacks,
        )

    assert fallbacks == []
    assert client.calls == [
        {
            "file_path": None,
            "artifact_id": ARTIFACT_ID,
            "language": "pt-BR",
            "use_remote_cache": elevated.use_remote_cache,
        }
    ]
