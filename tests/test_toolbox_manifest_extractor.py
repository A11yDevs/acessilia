"""Testes para o ToolboxManifestExtractor.

Valida que a extração remota via Toolbox produz um ProcessingManifest válido
compatível com o pipeline PDDL.
"""
from __future__ import annotations

import asyncio
import threading
import time
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from acessilia_core.manifest.toolbox_extractor import (
    ToolboxExtraction,
    ToolboxManifestExtractor,
)
from acessilia_sdk.toolbox import (
    ToolboxContractViolation,
    ToolboxError,
    ToolboxProviderExecutionFailed,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.clients import ToolboxArtifactClient, ToolboxStructureClient
from tests.core_config_support import fusion_config, paths_config, toolbox_config

#: The Toolbox fuses every dual extraction (#804): its in-process stand-in.
pytestmark = pytest.mark.usefixtures("fusion_candidate")

FIXTURE_PDF = Path(__file__).parent / "fixtures" / "tutorials" / "java-oo-3pgs.pdf"


SAMPLE_TOOLBOX_RESPONSE = {
    "status": "succeeded",
    "capability": "document.structure.extract",
    "provider": "docling",
    "document": {
        "elements": [
            {
                "id": "element-000001",
                "type": "heading",
                "raw_label": "heading",
                "reading_order": 1,
                "hierarchy_level": 1,
                "text": "Introdução à Programação Orientada a Objetos",
                "page_number": 1,
                "confidence": 0.95,
                "provenance": [
                    {
                        "page_number": 1,
                        "bbox": {"left": 72, "top": 50, "right": 523, "bottom": 80},
                    }
                ],
            },
            {
                "id": "element-000002",
                "type": "paragraph",
                "raw_label": "paragraph",
                "reading_order": 2,
                "hierarchy_level": 0,
                "text": "Este é um parágrafo de exemplo.",
                "page_number": 1,
                "confidence": 0.90,
                "provenance": [
                    {
                        "page_number": 1,
                        "bbox": {"left": 72, "top": 90, "right": 523, "bottom": 120},
                    }
                ],
            },
        ],
        "pages": [
            {
                "page_number": 1,
                "width": 595,
                "height": 842,
                "element_ids": ["element-000001", "element-000002"],
            }
        ],
        "title": "Tutorial de Java",
        "summary": {
            "page_count": 1,
            "element_count": 2,
            "observation_count": 0,
            "obligation_count": 0,
            "element_types": {"heading": 1, "paragraph": 1},
        },
    },
    "provenance": {
        "duration_ms": 1500,
        "provider_version": "1.32.0",
        "cache_key": "cache:sha256:abc123",
    },
}


@pytest.fixture
def mock_client():
    client = AsyncMock(spec=ToolboxStructureClient)
    client.base_url = "http://localhost:8002"
    client.provider = "docling"
    return client


@pytest.fixture
def mock_artifact_client():
    return AsyncMock(spec=ToolboxArtifactClient)


def test_extract_returns_toolbox_extraction(mock_client, mock_artifact_client):
    """Verifica que extract() retorna um ToolboxExtraction com dados corretos."""
    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    mock_artifact_client.upload = AsyncMock(return_value="sha256:abc123")

    extractor = ToolboxManifestExtractor(
        client=mock_client,
        artifact_client=mock_artifact_client,
    )
    result = extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True, use_remote_cache=True), paths=paths_config(), operations=None)

    assert isinstance(result, ToolboxExtraction)
    assert result.document["status"] == "succeeded"
    assert result.version == "1.32.0"
    assert result.artifact_id == "sha256:abc123"
    assert result.cache_key == "cache:sha256:abc123"
    assert result.configuration["remote_services"] is True
    assert result.configuration["toolbox_base_url"] == "http://localhost:8002"
    assert result.configuration["use_artifact_store"] is True
    assert result.configuration["use_remote_cache"] is True


def test_extract_without_artifact_store_skips_upload(mock_client, mock_artifact_client):
    """Quando use_artifact_store=False, não chama upload."""
    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)

    extractor = ToolboxManifestExtractor(
        client=mock_client,
        artifact_client=mock_artifact_client,
    )
    result = extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)

    mock_artifact_client.upload.assert_not_called()
    assert result.artifact_id is None


def test_extract_raises_file_not_found(mock_client):
    """Arquivo inexistente levanta FileNotFoundError."""
    extractor = ToolboxManifestExtractor(client=mock_client)
    with pytest.raises(FileNotFoundError):
        extractor.extract(Path("/nonexistent/file.pdf"), fusion=fusion_config(), toolbox=toolbox_config(), paths=paths_config(), operations=None)


def test_extract_preserves_configuration(mock_client):
    """Configuração do extractor é propagada para ToolboxExtraction."""
    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)

    extractor = ToolboxManifestExtractor(
        client=mock_client,
        enable_ocr=False,
    )
    result = extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=False, use_remote_cache=False), paths=paths_config(), operations=None)

    assert result.configuration["ocr"] is False
    assert result.configuration["use_artifact_store"] is False
    assert result.configuration["use_remote_cache"] is False
    assert mock_client.extract_structure.await_args.kwargs["use_remote_cache"] is False


def test_extract_duration_and_timestamps(mock_client):
    """duration_ms e timestamps são preenchidos."""
    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)

    extractor = ToolboxManifestExtractor(client=mock_client)
    result = extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)

    assert result.duration_ms >= 0
    assert result.started_at is not None
    assert result.completed_at is not None
    assert result.completed_at >= result.started_at


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path, monkeypatch):
    """Dual mode persists the secondary extraction under settings.data_dir."""
    from backend.config.settings import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path)


def test_dual_mode_attaches_page_evidence_without_replacing_manifest(
    mock_client, monkeypatch
):
    """Dual extraction supplies fusion evidence to the PDDL manifest builder."""

    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    secondary_response = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_response["document"]["elements"][1]["text"] += " Conteúdo divergente."
    secondary_client = AsyncMock(spec=ToolboxStructureClient)
    secondary_client.provider = "mineru"
    secondary_client.extract_structure.return_value = secondary_response

    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda client_cls, _toolbox, **kwargs: secondary_client,
    )
    result = ToolboxManifestExtractor(
        client=mock_client,
    ).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)

    assert result.document["document"] == SAMPLE_TOOLBOX_RESPONSE["document"]
    assert (
        result.document["fusion_evidence"]["pages"][0]["page_number"] == 1
    )
    assert (
        result.document["fusion_evidence"]["pages"][0]["stats"]["provider_count"]
        == 2
    )
    assert result.document["fusion_evidence"]["pages"][0]["stats"]["text_divergence"]
    mock_client.extract_structure.assert_awaited_once()
    secondary_client.extract_structure.assert_awaited_once()
    secondary_client.close.assert_awaited_once()

    from structure_arrange_support import build_processing_manifest

    from acessilia_core.planning.domain_bundle import DomainBundle
    from acessilia_core.planning.pddl_processor import PddlProblemCompiler

    manifest = build_processing_manifest(FIXTURE_PDF, deepcopy(result))
    assert any(item.kind == "fuse-providers" for item in manifest.obligations)
    compiled = PddlProblemCompiler(DomainBundle.load()).compile(manifest)
    assert "fuse-providers" in compiled.text
    assert "dual-provider-fusion" in compiled.text

    # The secondary extraction is kept for the methods that choose between
    # providers, under a content-addressed name whose hash is recorded.
    import hashlib
    import json

    [artifact] = [a for a in manifest.artifacts if a.kind == "provider-extraction"]
    stored = Path(artifact.path).read_bytes()
    assert hashlib.sha256(stored).hexdigest() == artifact.sha256
    assert json.loads(stored) == {"provider": "mineru", "document": secondary_response}


def test_dual_extraction_uses_mineru_when_the_secondary_provider_is_empty(
    mock_client, monkeypatch, tmp_path, respx_mock
):
    """#1273: an empty FUSION_SECONDARY_PROVIDER resolves to mineru, not docling."""
    import httpx

    from backend.config.core_config import core_config_from_settings
    from backend.config.settings import Settings

    for variable in ("TOOLBOX_PROVIDER", "FUSION_SECONDARY_PROVIDER"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("TOOLBOX_BASE_URL", "http://toolbox.test")
    monkeypatch.setenv("TOOLBOX_BASE_URLS", "")
    monkeypatch.setenv("TOOLBOX_PROVIDER", "")
    monkeypatch.setenv("FUSION_MODE", "dual")
    monkeypatch.setenv("FUSION_SECONDARY_PROVIDER", "")
    configured = Settings(
        temp_dir=tmp_path / "temp",
        data_dir=tmp_path / "data",
        logs_dir=tmp_path / "logs",
    )
    config = core_config_from_settings(configured)
    assert config.toolbox.providers["toolbox_provider"] == "docling"
    assert config.fusion.secondary_provider == "mineru"

    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    secondary_response = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_response["provider"] = "mineru"
    secondary_response["document"]["elements"][1]["text"] += " Conteúdo divergente."
    route = respx_mock.post(
        "http://toolbox.test/v1/capabilities/document.structure.extract:execute"
    ).mock(return_value=httpx.Response(200, json=secondary_response))

    from dataclasses import replace

    result = ToolboxManifestExtractor(client=mock_client).extract(
        FIXTURE_PDF,
        fusion=config.fusion,
        toolbox=replace(config.toolbox, use_artifact_store=False, use_remote_cache=False),
        paths=config.paths,
        operations=None,
    )

    assert route.called
    assert b'name="provider"\r\n\r\nmineru' in route.calls[0].request.content
    assert result.configuration["fusion"]["status"] == "complete"
    assert result.configuration["fusion"]["providers"] == ["docling", "mineru"]
    assert result.configuration["toolbox_provider"] == "docling"


@pytest.mark.parametrize("apply_routes", [True, False])
def test_dual_mode_takes_the_page_the_router_sends_to_mineru(
    mock_client, monkeypatch, apply_routes
):
    """MinerU's page replaces docling's where the deterministic router prefers it."""
    import json


    monkeypatch.setattr(
        "docstruct.fusion.payload.decide_v1",
        lambda primary, secondary: ("mineru", "both_formula->mineru"),
    )
    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    secondary_response = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_response["document"]["elements"][1]["text"] = "MinerU transcription."
    secondary_client = AsyncMock(spec=ToolboxStructureClient)
    secondary_client.provider = "mineru"
    secondary_client.extract_structure.return_value = secondary_response
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda client_cls, _toolbox, **kwargs: secondary_client,
    )

    result = ToolboxManifestExtractor(
        client=mock_client,
    ).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru", apply_page_routes=apply_routes), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)

    assert result.document["document"] == SAMPLE_TOOLBOX_RESPONSE["document"]

    from structure_arrange_support import build_processing_manifest

    manifest = build_processing_manifest(FIXTURE_PDF, deepcopy(result))
    [artifact] = [a for a in manifest.artifacts if a.kind == "provider-extraction"]
    stored = json.loads(Path(artifact.path).read_bytes())
    if apply_routes:
        assert manifest.elements[1].text == "MinerU transcription."
        assert [e["id"] for e in stored["replaced_primary_pages"]["1"]] == [
            "element-000001",
            "element-000002",
        ]

        # The mixed document is still a valid manifest the planner can use, and
        # its elements say which provider they came from (the VLM judge reads it).
        from acessilia_core.planning.domain_bundle import DomainBundle
        from acessilia_core.planning.pddl_processor import PddlProblemCompiler

        assert [e.id for e in manifest.elements] == [
            "mineru-element-000001",
            "mineru-element-000002",
        ]
        assert all(e.metadata["provider"] == "mineru" for e in manifest.elements)
        assert manifest.pages[0].element_ids == [e.id for e in manifest.elements]
        assert any(item.kind == "fuse-providers" for item in manifest.obligations)
        compiled = PddlProblemCompiler(DomainBundle.load()).compile(manifest)
        assert "fuse-providers" in compiled.text
    else:
        assert [e.id for e in manifest.elements] == ["element-000001", "element-000002"]
        assert "replaced_primary_pages" not in stored



def test_matching_dual_providers_do_not_create_fusion_obligations(
    mock_client, monkeypatch
):
    from structure_arrange_support import build_processing_manifest

    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    secondary_client = AsyncMock(spec=ToolboxStructureClient)
    secondary_client.provider = "mineru"
    secondary_client.extract_structure.return_value = deepcopy(
        SAMPLE_TOOLBOX_RESPONSE
    )
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda client_cls, _toolbox, **kwargs: secondary_client,
    )

    result = ToolboxManifestExtractor(
        client=mock_client,
    ).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)
    manifest = build_processing_manifest(FIXTURE_PDF, deepcopy(result))

    assert not result.document["fusion_evidence"]["pages"][0]["stats"][
        "provider_divergence"
    ]
    assert not any(
        item.kind in {"fuse-providers", "adjudicate-page"}
        for item in manifest.obligations
    )


def test_dual_mode_does_not_emit_evidence_when_secondary_provider_fails(
    mock_client, monkeypatch
):
    from acessilia_sdk.toolbox import ToolboxProviderUnavailable

    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    secondary_client = AsyncMock(spec=ToolboxStructureClient)
    secondary_client.extract_structure.side_effect = ToolboxProviderUnavailable(
        "provider indisponível"
    )
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda client_cls, _toolbox, **kwargs: secondary_client,
    )

    result = ToolboxManifestExtractor(
        client=mock_client,
    ).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)

    assert "fusion_evidence" not in result.document
    assert "fusion_stats" not in result.document
    secondary_client.close.assert_awaited_once()

def test_secondary_extraction_write_failure_does_not_fail_extraction(
    tmp_path, monkeypatch
):
    """The artifact only feeds the provider-choice methods, which fail without it."""
    from acessilia_core.manifest.toolbox_structure_arrange import (
        persist_secondary_extraction,
    )
    from backend.config.settings import settings

    blocker = tmp_path / "artifacts"
    blocker.write_text("not a directory")
    monkeypatch.setattr(settings, "data_dir", tmp_path)

    assert persist_secondary_extraction({"elements": []}, "mineru", data_dir=paths_config().data_dir) == {}


def test_extract_builds_and_closes_its_own_clients(monkeypatch):
    """Without injected clients, each extraction builds fresh ones and closes them.

    extract() runs every document on a new event loop, so an HTTP connection
    must not be kept between calls.
    """
    built: list = []

    def factory(client_cls, _toolbox, **kwargs):
        client = AsyncMock(spec=client_cls)
        client.base_url = "http://localhost:8002"
        client.provider = "docling"
        client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
        client.upload = AsyncMock(return_value="sha256:abc123")
        built.append((client_cls, client))
        return client

    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client", factory
    )
    extractor = ToolboxManifestExtractor()

    extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True), paths=paths_config(), operations=None)
    extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True), paths=paths_config(), operations=None)

    assert [cls for cls, _ in built] == [
        ToolboxStructureClient, ToolboxArtifactClient,
        ToolboxStructureClient, ToolboxArtifactClient,
    ]
    for _, client in built:
        client.close.assert_awaited_once()


def test_multi_endpoint_extraction_builds_no_artifact_upload_client(monkeypatch):
    from acessilia_sdk.toolbox import ToolboxEndpoint

    built = []

    def factory(client_cls, _toolbox, **kwargs):
        assert client_cls is ToolboxStructureClient
        client = AsyncMock(spec=client_cls)
        client.base_url = "http://toolbox-a.test"
        client.endpoints = (
            ToolboxEndpoint(client.base_url),
            ToolboxEndpoint("http://toolbox-b.test"),
        )
        client.provider = "docling"
        client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
        built.append(client)
        return client

    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client", factory
    )
    result = ToolboxManifestExtractor().extract(
        FIXTURE_PDF, dual_fusion=False,
        fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True),
        paths=paths_config(), operations=None
    )
    assert len(built) == 1
    built[0].extract_structure.assert_awaited_once_with(
        file_path=FIXTURE_PDF.resolve(),
        artifact_id=None,
        language="pt-BR",
        use_remote_cache=True,
    )
    built[0].close.assert_awaited_once()
    assert result.configuration["use_artifact_store"] is False


@pytest.mark.parametrize("artifact_url", ["http://toolbox-a.test", "http://toolbox-b.test"])
def test_created_upload_client_must_share_the_structure_endpoint(
    mock_client, mock_artifact_client, monkeypatch, artifact_url
):
    from acessilia_sdk.toolbox import ToolboxEndpoint

    mock_client.endpoints = (ToolboxEndpoint("http://toolbox-a.test"),)
    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    mock_artifact_client.endpoints = (ToolboxEndpoint(artifact_url),)
    mock_artifact_client.upload.return_value = "sha256:stored"
    factory = Mock(return_value=mock_artifact_client)
    monkeypatch.setattr("acessilia_core.manifest.toolbox_extractor.make_toolbox_client", factory)

    toolbox = toolbox_config(use_artifact_store=True)
    result = ToolboxManifestExtractor(client=mock_client).extract(
        FIXTURE_PDF, dual_fusion=False, fusion=fusion_config(), toolbox=toolbox,
        paths=paths_config(), operations=None
    )

    factory.assert_called_once_with(ToolboxArtifactClient, toolbox)
    same_deployment = artifact_url == "http://toolbox-a.test"
    if same_deployment:
        mock_artifact_client.upload.assert_awaited_once_with(FIXTURE_PDF.resolve())
    else:
        mock_artifact_client.upload.assert_not_awaited()
    assert result.configuration["use_artifact_store"] is same_deployment
    assert result.artifact_id == ("sha256:stored" if same_deployment else None)
    mock_client.extract_structure.assert_awaited_once_with(
        file_path=None if same_deployment else FIXTURE_PDF.resolve(),
        artifact_id=result.artifact_id, language="pt-BR", use_remote_cache=True,
    )
    mock_artifact_client.close.assert_awaited_once()
    mock_client.close.assert_not_awaited()


def test_secondary_on_another_deployment_receives_source_not_primary_artifact(
    mock_client, mock_artifact_client, monkeypatch
):
    from acessilia_sdk.toolbox import ToolboxEndpoint

    mock_client.endpoints = (ToolboxEndpoint("http://toolbox-a.test"),)
    mock_artifact_client.endpoints = mock_client.endpoints
    mock_artifact_client.upload.return_value = "sha256:primary"
    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.endpoints = (ToolboxEndpoint("http://toolbox-b.test"),)
    secondary.extract_structure.return_value = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda client_cls, _toolbox, **kwargs: secondary,
    )
    result = ToolboxManifestExtractor(
        client=mock_client,
        artifact_client=mock_artifact_client,
    ).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=True), paths=paths_config(), operations=None)
    assert result.artifact_id == "sha256:primary"
    assert (
        mock_client.extract_structure.call_args.kwargs["artifact_id"]
        == "sha256:primary"
    )
    secondary.extract_structure.assert_awaited_once_with(
        file_path=FIXTURE_PDF.resolve(),
        artifact_id=None,
        language="pt-BR",
        use_remote_cache=True,
    )
    secondary.close.assert_awaited_once()


@pytest.mark.parametrize("failure_name", ["ToolboxTimeout", "ToolboxProviderUnavailable"])
def test_transient_upload_failure_uses_direct_extraction(
    mock_client, mock_artifact_client, failure_name
):
    from acessilia_sdk.toolbox import errors

    mock_artifact_client.upload.side_effect = getattr(errors, failure_name)("upload unavailable")
    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    result = ToolboxManifestExtractor(
        client=mock_client, artifact_client=mock_artifact_client,
    ).extract(FIXTURE_PDF, dual_fusion=False, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True), paths=paths_config(), operations=None)
    mock_client.extract_structure.assert_awaited_once_with(
        file_path=FIXTURE_PDF.resolve(), artifact_id=None, language="pt-BR", use_remote_cache=True,
    )
    assert result.artifact_id is None
    assert result.configuration["use_artifact_store"] is False
    assert result.configuration["artifact_upload_error"] == failure_name


@pytest.mark.parametrize("failure_name", [
    "ToolboxAuthenticationError", "ToolboxInvalidInput", "ToolboxContractViolation",
    "ToolboxUploadTooLarge",
])
def test_permanent_upload_failure_is_not_bypassed(mock_client, mock_artifact_client, failure_name):
    from acessilia_sdk.toolbox import errors

    failure = getattr(errors, failure_name)("permanent failure")
    mock_artifact_client.upload.side_effect = failure
    with pytest.raises(type(failure)):
        ToolboxManifestExtractor(
            client=mock_client, artifact_client=mock_artifact_client,
        ).extract(FIXTURE_PDF, dual_fusion=False, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True), paths=paths_config(), operations=None)
    mock_client.extract_structure.assert_not_awaited()


@pytest.mark.parametrize("answer", [
    None,
    [],
    {"status": "succeeded"},
    {"status": "succeeded", "document": "not-an-object"},
    {"status": "succeeded", "document": {}, "provenance": "not-an-object"},
    {"status": "failed", "document": {"elements": []}},
    {"document": {"elements": []}},
])
def test_a_structure_answer_outside_the_contract_is_a_typed_failure(
    mock_client, answer
):
    """#673: a None/bare answer raises the typed error instead of tripping an assert."""
    mock_client.extract_structure = AsyncMock(return_value=answer)

    with pytest.raises(ToolboxContractViolation, match="docling"):
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="single"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )


@pytest.mark.parametrize("answer", [
    None,
    {"status": "succeeded", "document": "not-an-object"},
    {"status": "succeeded", "document": {}, "provenance": "not-an-object"},
    {"status": "failed", "document": {"elements": []}},
])
def test_dual_mode_degrades_when_the_primary_answer_is_outside_the_contract(
    mock_client, monkeypatch, answer
):
    """#673: a primary whose answer is not an envelope hands over to the secondary."""
    mock_client.extract_structure = AsyncMock(return_value=answer)
    secondary_payload = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_payload["provider"] = "mineru"
    secondary_payload["provenance"]["cache_key"] = "ck-mineru"
    secondary_payload["provenance"]["provider_version"] = "mineru-1.0"
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://secondary.test"
    secondary.extract_structure.return_value = secondary_payload
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    result = ToolboxManifestExtractor(client=mock_client).extract(
        FIXTURE_PDF,
        fusion=fusion_config(mode="dual", secondary_provider="mineru"),
        toolbox=toolbox_config(use_artifact_store=False),
        paths=paths_config(),
        operations=None,
    )

    assert result.configuration["toolbox_provider"] == "mineru"
    assert result.configuration["toolbox_base_url"] == "http://secondary.test"
    assert result.cache_key == "ck-mineru"
    assert result.version == "mineru-1.0"
    assert result.configuration["extraction_degraded"] is True
    assert result.configuration["extraction_failures"] == {
        "docling": "ToolboxContractViolation"
    }
    assert result.document["provider"] == "mineru"
    assert result.document["fusion"]["status"] == "degraded"
    assert result.document["fusion"]["failed_providers"] == ["docling"]
    assert result.document["fusion"]["reason"] == "ToolboxContractViolation"
    secondary.close.assert_awaited_once()


@pytest.mark.parametrize("answer", [
    None,
    {"status": "succeeded", "document": "not-an-object"},
    {"status": "succeeded", "document": {}, "provenance": "not-an-object"},
    {"status": "failed", "document": {"elements": []}},
])
def test_dual_mode_keeps_the_primary_when_the_secondary_answer_is_outside_the_contract(
    mock_client, monkeypatch, answer
):
    """#673: an invalid secondary answer degrades instead of discarding the primary."""
    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://localhost:8002"
    secondary.extract_structure.return_value = answer
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    result = ToolboxManifestExtractor(client=mock_client).extract(
        FIXTURE_PDF,
        fusion=fusion_config(mode="dual", secondary_provider="mineru"),
        toolbox=toolbox_config(use_artifact_store=False),
        paths=paths_config(),
        operations=None,
    )

    assert result.configuration["toolbox_provider"] == "docling"
    assert result.configuration["extraction_degraded"] is True
    assert result.configuration["extraction_failures"] == {
        "mineru": "ToolboxContractViolation"
    }
    assert "fusion_evidence" not in result.document
    assert result.document["fusion"]["failed_providers"] == ["mineru"]
    assert result.document["fusion"]["reason"] == "ToolboxContractViolation"
    secondary.close.assert_awaited_once()


@pytest.mark.parametrize("answer", [
    None,
    {"status": "succeeded", "document": {}, "provenance": "not-an-object"},
    {"status": "failed", "document": {"elements": []}},
])
def test_dual_mode_raises_when_both_answers_are_outside_the_contract(
    mock_client, monkeypatch, answer
):
    """#673/#699: with no surviving provider both contract rejections are recorded."""
    from acessilia_sdk.toolbox import ToolboxUnavailable

    mock_client.extract_structure.return_value = answer
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://localhost:8002"
    secondary.extract_structure.return_value = answer
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    with pytest.raises(ToolboxUnavailable) as caught:
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="dual", secondary_provider="mineru"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )

    assert [type(exc) for _, exc in caught.value.causes] == [
        ToolboxContractViolation,
        ToolboxContractViolation,
    ]
    secondary.close.assert_awaited_once()


@pytest.mark.parametrize("answer", [
    None,
    {"status": "failed", "document": {"elements": []}},
])
def test_identical_providers_with_an_invalid_primary_answer_raise(
    mock_client, monkeypatch, answer
):
    """#673: without a distinct secondary the validation error is permanent."""
    mock_client.extract_structure.return_value = answer
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: pytest.fail("secondary must not be built"),
    )

    with pytest.raises(ToolboxContractViolation, match="docling"):
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="dual", secondary_provider="docling"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )


def test_identical_providers_keep_a_client_raised_contract_violation_fatal(
    mock_client, monkeypatch
):
    """#699: without a distinct secondary the transport's rejection is fatal."""
    failure = ToolboxContractViolation("422 from the provider")
    mock_client.extract_structure.side_effect = failure
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: pytest.fail("secondary must not be built"),
    )

    with pytest.raises(ToolboxContractViolation) as caught:
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="dual", secondary_provider="docling"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )

    assert caught.value is failure


@pytest.mark.parametrize("answer", [
    None,
    {"status": "failed", "document": {"elements": []}},
])
def test_presentation_mode_with_an_invalid_answer_does_not_try_a_secondary(
    mock_client, monkeypatch, answer
):
    """#673: dual_fusion=False keeps the single-provider failure permanent."""
    mock_client.extract_structure.return_value = answer
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: pytest.fail("secondary must not be built"),
    )

    with pytest.raises(ToolboxContractViolation, match="docling"):
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            dual_fusion=False,
            fusion=fusion_config(mode="dual", secondary_provider="mineru"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )


def test_presentation_mode_keeps_a_client_raised_contract_violation_fatal(
    mock_client, monkeypatch
):
    """#699: dual_fusion=False keeps the transport's rejection fatal too."""
    failure = ToolboxContractViolation("422 from the provider")
    mock_client.extract_structure.side_effect = failure
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: pytest.fail("secondary must not be built"),
    )

    with pytest.raises(ToolboxContractViolation) as caught:
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            dual_fusion=False,
            fusion=fusion_config(mode="dual", secondary_provider="mineru"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )

    assert caught.value is failure


def test_dual_mode_uses_the_normalized_primary_in_the_identity_gate(
    mock_client, monkeypatch
):
    """#696: a provider-less primary and a secondary named 'primary' are the same.

    ``extract`` refuses a secondary with that name (#1262), so this enters after
    its check.
    """
    mock_client.provider = None
    mock_client.base_url = "http://primary.test"
    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: pytest.fail("secondary must not be built"),
    )

    result = asyncio.run(
        ToolboxManifestExtractor()._extract_with(
            mock_client,
            None,
            FIXTURE_PDF,
            use_artifact_store=False,
            fusion_config=fusion_config(mode="dual", secondary_provider="primary"),
            toolbox_config=toolbox_config(use_artifact_store=False),
            data_dir=paths_config().data_dir,
            operations=None,
        )
    )

    assert result.configuration["toolbox_provider"] == "primary"
    assert result.configuration["toolbox_base_url"] == "http://primary.test"
    assert result.document["fusion"] == {
        "status": "skipped",
        "providers": ["primary"],
        "failed_providers": [],
        "reason": "identical-providers",
    }


@pytest.mark.parametrize("primary_ok,secondary_ok", [(True, True), (True, False), (False, True), (False, False)])
def test_dual_extraction_handles_each_provider_independently(
    mock_client, monkeypatch, primary_ok, secondary_ok
):
    from acessilia_sdk.toolbox.errors import (
        ToolboxProviderUnavailable,
        ToolboxUnavailable,
    )

    primary = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_payload = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_payload["provider"] = "mineru"
    secondary_payload["provenance"]["cache_key"] = "secondary-key"
    secondary_payload["provenance"]["provider_version"] = "secondary-version"
    if primary_ok:
        mock_client.extract_structure.return_value = primary
    else:
        mock_client.extract_structure.side_effect = ToolboxProviderUnavailable("primary down")
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://localhost:8002"
    if secondary_ok:
        secondary.extract_structure.return_value = secondary_payload
    else:
        secondary.extract_structure.side_effect = ToolboxProviderUnavailable("secondary down")
    monkeypatch.setattr("acessilia_core.manifest.toolbox_extractor.make_toolbox_client", lambda *a, **k: secondary)
    extractor = ToolboxManifestExtractor(client=mock_client)
    if not primary_ok and not secondary_ok:
        with pytest.raises(ToolboxUnavailable) as info:
            extractor.extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)
        assert len(info.value.causes) == 2
        assert str(info.value).startswith("No Toolbox endpoint available (")
    else:
        result = extractor.extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)
        assert result.configuration["toolbox_provider"] == ("docling" if primary_ok else "mineru")
        if not primary_ok:
            assert result.cache_key == "secondary-key"
            assert result.version == "secondary-version"
        fusion = result.configuration["fusion"]
        if not (primary_ok and secondary_ok):
            assert result.configuration["extraction_degraded"] is True
            assert "fusion_evidence" not in result.document
            assert fusion["status"] == "degraded"
            assert fusion["providers"] == ["docling" if primary_ok else "mineru"]
            assert fusion["failed_providers"] == ["mineru" if primary_ok else "docling"]
        else:
            assert "fusion_evidence" in result.document
            assert fusion["status"] == "complete"
    mock_client.extract_structure.assert_awaited_once()
    secondary.extract_structure.assert_awaited_once()
    secondary.close.assert_awaited_once()


@pytest.mark.parametrize("failure_name", [
    "ToolboxUnsupportedMediaType", "ToolboxInvalidInput",
    "ToolboxAuthenticationError", "ToolboxProviderNotBound",
    "ToolboxOperationCancelled",
])
def test_dual_mode_preserves_permanent_primary_error(mock_client, monkeypatch, failure_name):
    from acessilia_sdk.toolbox import errors

    failure = getattr(errors, failure_name)("permanent rejection")
    mock_client.extract_structure.side_effect = failure
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.extract_structure.side_effect = failure
    def factory(*args, **kwargs):
        return secondary

    monkeypatch.setattr("acessilia_core.manifest.toolbox_extractor.make_toolbox_client", factory)
    with pytest.raises(type(failure)) as caught:
        ToolboxManifestExtractor(client=mock_client).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)
    assert caught.value is failure
    secondary.extract_structure.assert_not_awaited()


def test_single_mode_propagates_a_client_raised_contract_violation(mock_client, monkeypatch):
    """#699: outside dual mode a provider's contract rejection stays fatal."""
    failure = ToolboxContractViolation("422 from the provider")
    mock_client.extract_structure.side_effect = failure
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: pytest.fail("single mode must not build a secondary"),
    )

    with pytest.raises(ToolboxContractViolation) as caught:
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="single"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )

    assert caught.value is failure


def test_dual_mode_degrades_on_a_client_raised_primary_contract_violation(
    mock_client, monkeypatch
):
    """#699: the transport's contract rejection is a per-provider failure, as in the SDK."""
    mock_client.extract_structure.side_effect = ToolboxContractViolation(
        "422 from the provider"
    )
    secondary_payload = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_payload["provider"] = "mineru"
    secondary_payload["provenance"]["cache_key"] = "ck-mineru"
    secondary_payload["provenance"]["provider_version"] = "mineru-1.0"
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://secondary.test"
    secondary.extract_structure.return_value = secondary_payload
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    result = ToolboxManifestExtractor(client=mock_client).extract(
        FIXTURE_PDF,
        fusion=fusion_config(mode="dual", secondary_provider="mineru"),
        toolbox=toolbox_config(use_artifact_store=False),
        paths=paths_config(),
        operations=None,
    )

    assert result.configuration["toolbox_provider"] == "mineru"
    assert result.configuration["toolbox_base_url"] == "http://secondary.test"
    assert result.configuration["extraction_degraded"] is True
    assert result.configuration["extraction_failures"] == {
        "docling": "ToolboxContractViolation"
    }
    assert result.document["provider"] == "mineru"
    assert result.document["fusion"]["status"] == "degraded"
    assert result.document["fusion"]["failed_providers"] == ["docling"]
    assert result.document["fusion"]["reason"] == "ToolboxContractViolation"
    secondary.close.assert_awaited_once()


def test_dual_mode_degrades_when_the_primary_provider_fails_on_the_document(
    mock_client, monkeypatch
):
    """A 502 ``provider_execution_failed`` is one provider's failure: the other extracts."""
    mock_client.extract_structure.side_effect = ToolboxProviderExecutionFailed(
        "502 provider_execution_failed"
    )
    secondary_payload = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_payload["provider"] = "mineru"
    secondary_payload["provenance"]["cache_key"] = "ck-mineru"
    secondary_payload["provenance"]["provider_version"] = "mineru-1.0"
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://secondary.test"
    secondary.extract_structure.return_value = secondary_payload
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    result = ToolboxManifestExtractor(client=mock_client).extract(
        FIXTURE_PDF,
        fusion=fusion_config(mode="dual", secondary_provider="mineru"),
        toolbox=toolbox_config(use_artifact_store=False),
        paths=paths_config(),
        operations=None,
    )

    assert result.configuration["toolbox_provider"] == "mineru"
    assert result.configuration["toolbox_base_url"] == "http://secondary.test"
    assert result.configuration["extraction_degraded"] is True
    assert result.configuration["extraction_failures"] == {
        "docling": "ToolboxProviderExecutionFailed"
    }
    assert result.document["provider"] == "mineru"
    assert result.document["fusion"]["status"] == "degraded"
    assert result.document["fusion"]["failed_providers"] == ["docling"]
    assert result.document["fusion"]["reason"] == "ToolboxProviderExecutionFailed"
    secondary.close.assert_awaited_once()


def test_dual_mode_raises_when_both_providers_raise_a_client_contract_violation(
    mock_client, monkeypatch
):
    """#699: with no surviving provider, both contract rejections are recorded."""
    from acessilia_sdk.toolbox import ToolboxUnavailable

    primary_error = ToolboxContractViolation("422 from docling")
    secondary_error = ToolboxContractViolation("422 from mineru")
    mock_client.extract_structure.side_effect = primary_error
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://secondary.test"
    secondary.extract_structure.side_effect = secondary_error
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    with pytest.raises(ToolboxUnavailable) as caught:
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="dual", secondary_provider="mineru"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )

    assert [exc for _, exc in caught.value.causes] == [primary_error, secondary_error]
    message = str(caught.value)
    assert message.startswith("No Toolbox provider completed the request (")
    assert "No Toolbox endpoint available" not in message
    secondary.close.assert_awaited_once()


@pytest.mark.parametrize(
    ("primary_failure", "secondary_failure"),
    [
        (
            ToolboxContractViolation("422 from docling"),
            ToolboxTimeout("mineru timed out"),
        ),
        (
            ToolboxTimeout("docling timed out"),
            ToolboxContractViolation("422 from mineru"),
        ),
        (
            ToolboxError("500 from docling"),
            ToolboxTimeout("mineru timed out"),
        ),
    ],
    ids=[
        "primary-contract-secondary-timeout",
        "primary-timeout-secondary-contract",
        "primary-http-500-secondary-timeout",
    ],
)
def test_dual_mode_combines_mixed_provider_failures(
    mock_client, monkeypatch, primary_failure, secondary_failure
):
    """#700: either mixed order raises the same documented combined error."""
    from acessilia_sdk.toolbox import ToolboxProviderUnavailable, ToolboxUnavailable

    mock_client.extract_structure.side_effect = primary_failure
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://secondary.test"
    secondary.extract_structure.side_effect = secondary_failure
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    with pytest.raises(ToolboxUnavailable) as caught:
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="dual", secondary_provider="mineru"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )

    error = caught.value
    assert isinstance(error, ToolboxProviderUnavailable)
    assert [exc for _, exc in error.causes] == [primary_failure, secondary_failure]
    message = str(error)
    assert message.startswith("No Toolbox provider completed the request (")
    assert "No Toolbox endpoint available" not in message
    assert "docling" in message and "mineru" in message
    assert type(primary_failure).__name__ in message
    assert type(secondary_failure).__name__ in message
    secondary.close.assert_awaited_once()


@pytest.mark.parametrize("failure_name", [
    "ToolboxUnsupportedMediaType", "ToolboxInvalidInput",
    "ToolboxAuthenticationError",
])
def test_dual_mode_preserves_permanent_secondary_error_without_primary(
    mock_client, monkeypatch, failure_name
):
    """#700: a permanent rejection outranks the primary's provider failure."""
    from acessilia_sdk.toolbox import errors
    from acessilia_sdk.toolbox.errors import ToolboxTimeout

    primary_error = ToolboxTimeout("primary unavailable")
    secondary_error = getattr(errors, failure_name)("permanent rejection")
    mock_client.extract_structure.side_effect = primary_error
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.extract_structure.side_effect = secondary_error
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client", lambda *a, **kw: secondary
    )
    with pytest.raises(type(secondary_error)) as caught:
        ToolboxManifestExtractor(client=mock_client).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)
    assert caught.value is secondary_error
    assert caught.value.__cause__ is primary_error
    secondary.close.assert_awaited_once()


@pytest.mark.parametrize("failure_name", [
    "ToolboxUnsupportedMediaType", "ToolboxInvalidInput",
    "ToolboxAuthenticationError", "ToolboxContractViolation",
])
def test_a_secondary_rejection_keeps_the_primary_extraction(mock_client, monkeypatch, failure_name):
    from acessilia_sdk.toolbox import errors

    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.extract_structure.side_effect = getattr(errors, failure_name)("rejected")
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client", lambda *a, **kw: secondary
    )
    result = ToolboxManifestExtractor(client=mock_client).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)
    assert result.configuration["toolbox_provider"] == "docling"
    assert result.configuration["extraction_degraded"] is True
    assert result.configuration["extraction_failures"] == {"mineru": failure_name}
    assert "fusion_evidence" not in result.document
    secondary.close.assert_awaited_once()


def test_dual_mode_falls_back_on_a_primary_http_500(mock_client, monkeypatch):
    import httpx

    from acessilia_sdk.toolbox.errors import ToolboxError
    from acessilia_sdk.toolbox.transport import raise_for_error

    with pytest.raises(ToolboxError) as server_error:
        raise_for_error(httpx.Response(500, json={"detail": "boom"}), "structure")
    mock_client.extract_structure.side_effect = server_error.value
    secondary_payload = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_payload["provider"] = "mineru"
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://localhost:8002"
    secondary.extract_structure.return_value = secondary_payload
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client", lambda *a, **kw: secondary
    )
    result = ToolboxManifestExtractor(client=mock_client).extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False), paths=paths_config(), operations=None)
    assert result.configuration["toolbox_provider"] == "mineru"
    assert result.configuration["extraction_failures"] == {"docling": "ToolboxError"}


@pytest.mark.parametrize("mark_cancelled_locally", [False, True])
def test_primary_cancellation_sends_no_secondary_request(
    mock_client, monkeypatch, mark_cancelled_locally
):
    """#1003: a typed primary cancellation never starts the secondary provider,
    whether or not the local registry already recorded the task as cancelled.

    Reproduces the issue's two local checks: before this fix, a generic
    ``ToolboxError`` for the remote cancellation let dual mode call the
    secondary once when no local marker was set; marking the registry
    cancelled already refused that call via the existing atomic
    check/register protection (ADR-0019).
    """
    from acessilia_sdk.toolbox import ToolboxOperationCancelled
    from backend.services.operation_registry import (
        JobOperations,
        RemoteOperationCancelled,
        operation_registry,
    )

    task_id = "task-primary-cancel"
    operation_registry.clear(task_id)
    if mark_cancelled_locally:
        operation_registry.cancel_task(task_id)

    mock_client.extract_structure.side_effect = ToolboxOperationCancelled("cancelled")
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )
    expected = RemoteOperationCancelled if mark_cancelled_locally else ToolboxOperationCancelled
    try:
        with pytest.raises(expected):
            ToolboxManifestExtractor(client=mock_client).extract(
                FIXTURE_PDF,
                fusion=fusion_config(mode="dual", secondary_provider="mineru"),
                toolbox=toolbox_config(use_artifact_store=False),
                paths=paths_config(),
                operations=JobOperations(task_id),
            )
    finally:
        operation_registry.clear(task_id)
    secondary.extract_structure.assert_not_awaited()


def test_secondary_cancellation_after_primary_success_does_not_degrade(
    mock_client, monkeypatch
):
    """#1003: a secondary cancellation is a terminal outcome, not a quality
    gap to paper over with a degraded primary-only result."""
    from acessilia_sdk.toolbox import ToolboxOperationCancelled

    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://secondary.test"
    secondary.extract_structure.side_effect = ToolboxOperationCancelled("cancelled")
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    with pytest.raises(ToolboxOperationCancelled):
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="dual", secondary_provider="mineru"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )
    secondary.close.assert_awaited_once()


def test_primary_provider_output_invalid_fails_without_calling_secondary(mock_client, monkeypatch):
    """ADR-0040: a contract violation on the provider's own output is not a
    provider failure dual mode may offset -- it fails the job before the
    secondary is ever attempted, kept a type distinct from a cancellation.
    """
    from acessilia_sdk.toolbox import ToolboxProviderOutputInvalid

    mock_client.extract_structure.side_effect = ToolboxProviderOutputInvalid(
        "invalid output"
    )
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )
    with pytest.raises(ToolboxProviderOutputInvalid):
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="dual", secondary_provider="mineru"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )
    secondary.extract_structure.assert_not_awaited()


def test_secondary_provider_output_invalid_after_primary_success_does_not_degrade(
    mock_client, monkeypatch
):
    """ADR-0040: a secondary contract violation on the provider's own output is
    not a quality gap to paper over with a degraded primary-only result."""
    from acessilia_sdk.toolbox import ToolboxProviderOutputInvalid

    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.provider = "mineru"
    secondary.base_url = "http://secondary.test"
    secondary.extract_structure.side_effect = ToolboxProviderOutputInvalid(
        "invalid output"
    )
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )

    with pytest.raises(ToolboxProviderOutputInvalid):
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(mode="dual", secondary_provider="mineru"),
            toolbox=toolbox_config(use_artifact_store=False),
            paths=paths_config(),
            operations=None,
        )
    secondary.close.assert_awaited_once()


def test_independent_endpoints_log_the_direct_input_policy_once(mock_client, mock_artifact_client, monkeypatch):
    from acessilia_core.i18n import t
    from acessilia_core.i18n.log_messages import LOG_ARTIFACT_STORE_DIRECT_INPUT
    from acessilia_core.manifest import toolbox_extractor as module
    from acessilia_sdk.toolbox import ToolboxEndpoint

    mock_client.endpoints = (
        ToolboxEndpoint("http://toolbox-a.test"), ToolboxEndpoint("http://toolbox-b.test"),
    )
    mock_artifact_client.endpoints = mock_client.endpoints
    mock_client.extract_structure.return_value = SAMPLE_TOOLBOX_RESPONSE
    info = Mock()
    monkeypatch.setattr(module.logger, "info", info)
    result = ToolboxManifestExtractor(
        client=mock_client, artifact_client=mock_artifact_client,
    ).extract(FIXTURE_PDF, dual_fusion=False, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True), paths=paths_config(), operations=None)
    info.assert_called_once_with(t(LOG_ARTIFACT_STORE_DIRECT_INPUT))
    mock_artifact_client.upload.assert_not_awaited()
    assert result.artifact_id is None
    assert result.configuration["use_artifact_store"] is False


#: A blocked call in the deadline tests: long past their 1 s deadline, but
#: bounded, so an extraction that ignored its deadline fails the test in
#: seconds instead of hanging the suite.
HANG_SECONDS = 5


def test_extraction_deadline_bounds_a_blocked_primary(mock_client, monkeypatch):
    """The thread returns at the deadline even while run_blocking waits on it."""
    async def hang(*_args, **_kwargs):
        await asyncio.sleep(HANG_SECONDS)

    mock_client.extract_structure = AsyncMock(side_effect=hang)
    extractor = ToolboxManifestExtractor(client=mock_client)

    started = time.monotonic()
    with pytest.raises(ToolboxTimeout):
        extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=False, extraction_timeout_seconds=1), paths=paths_config(), operations=None)

    assert time.monotonic() - started < 3


def test_extraction_deadline_covers_a_blocked_upload(
    mock_client, mock_artifact_client, monkeypatch
):
    async def hang(*_args, **_kwargs):
        await asyncio.sleep(HANG_SECONDS)

    mock_artifact_client.upload = AsyncMock(side_effect=hang)
    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    extractor = ToolboxManifestExtractor(
        client=mock_client,
        artifact_client=mock_artifact_client,
    )

    with pytest.raises(ToolboxTimeout):
        extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True, extraction_timeout_seconds=1), paths=paths_config(), operations=None)

    mock_client.extract_structure.assert_not_awaited()


def test_a_blocked_secondary_degrades_to_the_complete_primary(
    mock_client, monkeypatch
):
    """#603: a hung secondary no longer throws the primary result away."""
    async def hang(*_args, **_kwargs):
        await asyncio.sleep(HANG_SECONDS)

    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.base_url = "http://secondary.test"
    secondary.provider = "mineru"
    secondary.extract_structure = AsyncMock(side_effect=hang)
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *_args, **_kwargs: secondary,
    )
    extractor = ToolboxManifestExtractor(client=mock_client)

    started = time.monotonic()
    result = extractor.extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=False, extraction_timeout_seconds=2), paths=paths_config(), operations=None)

    assert time.monotonic() - started < 3
    assert result.configuration["toolbox_provider"] == "docling"
    assert result.configuration["fusion"]["status"] == "degraded"
    assert result.configuration["fusion"]["failed_providers"] == ["mineru"]
    assert result.configuration["fusion"]["reason"] == "ToolboxTimeout"
    secondary.close.assert_awaited_once()


def _dual_extraction_with_hung_candidate(mock_client, monkeypatch):
    """A dual extraction whose ``document.fusion.candidate@1`` call hangs.

    The primary and secondary answer at once; the candidate waits
    ``HANG_SECONDS``, far past the extraction deadline a test sets, and sets
    the returned event when it starts. Local fusion is forbidden, so a run
    that fell back after a candidate failure fails the test instead of
    hiding it (#804 MG-07).
    """
    from acessilia_core.manifest import toolbox_extractor as extractor_module
    from acessilia_sdk.toolbox.clients import ToolboxFusionCandidateClient

    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.base_url = "http://secondary.test"
    secondary.provider = "mineru"
    secondary.extract_structure = AsyncMock(
        return_value={**SAMPLE_TOOLBOX_RESPONSE, "provider": "mineru"}
    )
    real_make = extractor_module.make_toolbox_client

    def factory(client_type, toolbox, **overrides):
        if client_type is ToolboxStructureClient:
            return secondary
        return real_make(client_type, toolbox, **overrides)

    monkeypatch.setattr(extractor_module, "make_toolbox_client", factory)

    started = asyncio.Event()

    async def hang(self, request, *, use_remote_cache=True):
        started.set()
        await asyncio.sleep(HANG_SECONDS)

    monkeypatch.setattr(ToolboxFusionCandidateClient, "candidate", hang)

    def forbidden(*_args, **_kwargs):
        pytest.fail("local fusion ran after the candidate deadline")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)
    return started


def test_candidate_deadline_bounds_a_blocked_fusion_candidate(mock_client, monkeypatch):
    """#1123: the candidate call is bounded by the extraction-wide deadline.

    Before the fix the synchronous provider bridged the request with
    ``run_sync``, blocking the extraction event loop: ``asyncio.wait_for``
    could not fire until the candidate thread answered, so the run outlived
    ``extraction_timeout_seconds``. Now the request is awaited on the loop and
    the deadline interrupts it, terminally (no local fusion).
    """
    _dual_extraction_with_hung_candidate(mock_client, monkeypatch)

    started = time.monotonic()
    with pytest.raises(ToolboxTimeout):
        ToolboxManifestExtractor(client=mock_client).extract(
            FIXTURE_PDF,
            fusion=fusion_config(
                mode="dual", secondary_provider="mineru"
            ),
            toolbox=toolbox_config(
                use_artifact_store=False, extraction_timeout_seconds=1
            ),
            paths=paths_config(),
            operations=None,
        )

    assert time.monotonic() - started < 3


def test_cancelling_the_extraction_cancels_a_blocked_fusion_candidate(
    mock_client, monkeypatch
):
    """#1123: cancelling the extraction interrupts the candidate wait.

    The wait is awaited on the extraction loop, so a cancellation reaches it
    at once instead of waiting for the provider thread (``run_sync``'s
    ``future.result()``) to return, and it propagates without local fusion.
    """
    started_candidate = _dual_extraction_with_hung_candidate(mock_client, monkeypatch)
    fusion = fusion_config(
        mode="dual", secondary_provider="mineru"
    )
    toolbox = toolbox_config(use_artifact_store=False, extraction_timeout_seconds=5)
    paths = paths_config()

    async def scenario():
        extractor = ToolboxManifestExtractor(client=mock_client)
        task = asyncio.create_task(
            extractor._extract_async(
                FIXTURE_PDF,
                fusion_config=fusion,
                toolbox_config=toolbox,
                data_dir=paths.data_dir,
                operations=None,
            )
        )
        await asyncio.wait_for(started_candidate.wait(), timeout=5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    started = time.monotonic()
    asyncio.run(scenario())

    assert time.monotonic() - started < 3


def test_extraction_labels_upload_primary_and_secondary_operations(
    mock_client, mock_artifact_client, monkeypatch
):
    """Each remote call gets a stable operation id for cancellation (ADR-0019)."""
    from acessilia_sdk.toolbox.operation import current_operation
    from backend.services.operation_registry import JobOperations, operation_registry

    seen: list[tuple[str, str | None, str | None]] = []

    async def upload(*_args, **_kwargs):
        context = current_operation()
        seen.append(("upload", context.task_id if context else None,
                     context.operation_id if context else None))
        return "sha256:abc123"

    async def primary(*_args, **_kwargs):
        context = current_operation()
        seen.append(("primary", context.task_id if context else None,
                     context.operation_id if context else None))
        return SAMPLE_TOOLBOX_RESPONSE

    secondary = AsyncMock(spec=ToolboxStructureClient)
    secondary.base_url = "http://secondary.test"
    secondary.provider = "mineru"

    async def secondary_call(*_args, **_kwargs):
        context = current_operation()
        seen.append(("secondary", context.task_id if context else None,
                     context.operation_id if context else None))
        return {**deepcopy(SAMPLE_TOOLBOX_RESPONSE), "provider": "mineru"}

    mock_artifact_client.upload = AsyncMock(side_effect=upload)
    mock_client.extract_structure = AsyncMock(side_effect=primary)
    secondary.extract_structure = AsyncMock(side_effect=secondary_call)
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *_args, **_kwargs: secondary,
    )
    extractor = ToolboxManifestExtractor(
        client=mock_client,
        artifact_client=mock_artifact_client,
    )

    operation_registry.clear("task-ops")
    extractor.extract(FIXTURE_PDF, fusion=fusion_config(mode="dual", secondary_provider="mineru"), toolbox=toolbox_config(use_artifact_store=True), paths=paths_config(), operations=JobOperations("task-ops"))

    assert [kind for kind, _, _ in seen] == ["upload", "primary", "secondary"]
    assert {task for _, task, _ in seen} == {"task-ops"}
    ids = [operation_id for _, _, operation_id in seen]
    assert all(ids)
    assert len(set(ids)) == 3
    assert operation_registry.active("task-ops") == []


def test_cancelling_during_upload_refuses_the_next_operation(
    mock_client, mock_artifact_client, monkeypatch
):
    """A cancel during upload marks the task before the primary begins."""
    from acessilia_sdk.toolbox import OperationCancelResult
    from backend.services import remote_cancellation
    from backend.services.operation_registry import (
        JobOperations,
        RemoteOperationCancelled,
        operation_registry,
    )

    entered, release = threading.Event(), threading.Event()

    async def blocked_upload(*_args, **_kwargs):
        entered.set()
        await asyncio.to_thread(release.wait, 3)
        return "sha256:abc123"

    mock_artifact_client.upload = AsyncMock(side_effect=blocked_upload)
    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)

    class CancelClient:
        async def cancel(self, operation_id, *, task_id, timeout_seconds):
            return OperationCancelResult(
                operation_id=operation_id,
                state="cancel_requested",
                cancel_requested=True,
            )

        async def close(self):
            return None

    monkeypatch.setattr(
        remote_cancellation, "make_toolbox_client", lambda _cls, _toolbox: CancelClient()
    )
    extractor = ToolboxManifestExtractor(
        client=mock_client,
        artifact_client=mock_artifact_client,
    )
    outcomes: list[Exception] = []

    def run() -> None:
        try:
            extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox_config(use_artifact_store=True), paths=paths_config(), operations=JobOperations("task-upload-cancel"))
        except Exception as exc:  # noqa: BLE001 - record whatever aborts the run
            outcomes.append(exc)

    operation_registry.clear("task-upload-cancel")
    worker = threading.Thread(target=run)
    worker.start()
    try:
        assert entered.wait(3)
        assert [op.kind for op in operation_registry.active("task-upload-cancel")] == [
            "upload"
        ]
        assert (
            asyncio.run(remote_cancellation.cancel_task_operations("task-upload-cancel"))
            == "requested"
        )
    finally:
        release.set()
        worker.join(5)

    assert outcomes and isinstance(outcomes[0], RemoteOperationCancelled)
    mock_client.extract_structure.assert_not_awaited()
    operation_registry.clear("task-upload-cancel")


def test_two_extractions_at_once_each_use_their_own_toolbox_config(mock_client):
    """One extractor, two runs in two threads: each call carries its own run's options."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    both_started = threading.Barrier(2)

    async def extract_structure(**kwargs):
        await asyncio.to_thread(both_started.wait, 5)
        return deepcopy(SAMPLE_TOOLBOX_RESPONSE)

    mock_client.extract_structure = AsyncMock(side_effect=extract_structure)
    extractor = ToolboxManifestExtractor(client=mock_client)

    def run(use_remote_cache):
        toolbox = toolbox_config(use_artifact_store=False, use_remote_cache=use_remote_cache)
        return extractor.extract(FIXTURE_PDF, fusion=fusion_config(), toolbox=toolbox, paths=paths_config(), operations=None)

    with ThreadPoolExecutor(max_workers=2) as pool:
        cached, uncached = pool.map(run, [True, False])

    assert cached.configuration["use_remote_cache"] is True
    assert uncached.configuration["use_remote_cache"] is False
    sent = sorted(call.kwargs["use_remote_cache"] for call in mock_client.extract_structure.await_args_list)
    assert sent == [False, True]


def test_the_fusion_evidence_is_written_under_the_run_data_dir(mock_client, monkeypatch, tmp_path):
    """ADR-0016 step 3 (paths): the run's ``data_dir``, not the settings'."""
    from backend.config.settings import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path / "settings-data")
    run_dir = tmp_path / "run-data"
    mock_client.extract_structure = AsyncMock(return_value=SAMPLE_TOOLBOX_RESPONSE)
    secondary_response = deepcopy(SAMPLE_TOOLBOX_RESPONSE)
    secondary_response["document"]["elements"][1]["text"] += " Divergent content."
    secondary_client = AsyncMock(spec=ToolboxStructureClient)
    secondary_client.provider = "mineru"
    secondary_client.extract_structure.return_value = secondary_response
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda client_cls, _toolbox, **kwargs: secondary_client,
    )

    result = ToolboxManifestExtractor(client=mock_client).extract(
        FIXTURE_PDF,
        fusion=fusion_config(mode="dual", secondary_provider="mineru"),
        toolbox=toolbox_config(use_artifact_store=False),
        paths=paths_config(data_dir=run_dir), operations=None
    )

    from structure_arrange_support import build_processing_manifest

    manifest = build_processing_manifest(FIXTURE_PDF, result)
    [secondary] = [a for a in manifest.artifacts if a.kind == "provider-extraction"]
    written = {Path(result.document["fusion_reuse"]["path"]), Path(secondary.path)}
    assert all(path.is_file() and run_dir in path.parents for path in written)
    assert not (tmp_path / "settings-data").exists()
