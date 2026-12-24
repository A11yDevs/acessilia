"""Release 0.2.0 regressions from Trilha A; no external inference required."""

import asyncio
import hashlib
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from acessilia_core.cache_keys import options_cache_key
from acessilia_core.pipeline.handlers import fusion as fusion_handlers
from acessilia_core.ports import RunPorts
from backend.config.settings import settings
from backend.services.cache import processing_cache_configuration
from tests.core_config_support import (
    core_config,
    fusion_config,
    paths_config,
    toolbox_config,
)
from tests.test_pending_fixes import isolated_runtime as isolated_runtime_fixture

isolated_runtime = isolated_runtime_fixture


@pytest.mark.parametrize(
    "name,value",
    [
        ("fusion_apply_page_routes", False),
        ("fusion_judge_max_pages", 999),
        ("processing_model_revision", "deployment-2"),
    ],
)
def test_cache_tracks_fusion_and_model_revision(monkeypatch, name, value):
    before = options_cache_key("document", config=processing_cache_configuration(core_config()))
    monkeypatch.setattr(settings, name, value, raising=False)
    assert (
        options_cache_key("document", config=processing_cache_configuration(core_config())) != before
    )


@pytest.mark.parametrize("extension", [".bmp", ".gif", ".webp"])
def test_unsupported_inputs_rejected_before_job_creation(extension):
    from backend.services.validators import validate_file

    assert validate_file("input" + extension, 100)[0] is False


@pytest.mark.asyncio
async def test_concurrent_downloads_have_independent_temporary_files(tmp_path):
    from acessilia_sdk.toolbox.artifacts import ArtifactRef, download_artifact

    arrived = 0
    ready = asyncio.Event()
    payload = b"%PDF-concurrent"
    ref = ArtifactRef.parse(hashlib.sha256(payload).hexdigest())

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            nonlocal arrived
            yield payload[:5]
            arrived += 1
            if arrived == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), 2)
            yield payload[5:]

    async with httpx.AsyncClient(
        base_url="http://toolbox",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, stream=Stream())
        ),
    ) as client:
        await asyncio.gather(
            *(download_artifact(client, ref, tmp_path / "out.pdf") for _ in range(2))
        )
    assert (tmp_path / "out.pdf").read_bytes() == payload
    assert list(tmp_path.iterdir()) == [tmp_path / "out.pdf"]


@pytest.mark.parametrize("kind", ["table", "picture", "formula"])
def test_empty_structural_elements_contribute_to_fusion_evidence(kind):
    from docstruct.fusion.payload import (
        fuse_extraction_payloads,
        group_payload_by_page as _group_by_page,
    )

    primary = {"document": {"elements": []}}
    secondary = {
        "document": {"elements": [{"type": kind, "text": "", "bbox": [0, 0, 1, 1]}]}
    }
    assert _group_by_page(secondary)[0][0]["type"] == kind
    result = fuse_extraction_payloads(
        primary, secondary, primary_provider="docling", secondary_provider="mineru"
    )
    stats = result["fusion_evidence"]["pages"][0]["stats"]
    assert stats["provider_divergence"] is True
    assert stats["text_divergence"] is False
    assert stats["structure_divergence"] is True
    if kind == "table":
        assert stats["table_divergence"] is True


def test_secondary_failure_reaches_result_configuration(monkeypatch, tmp_path):
    from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
    from acessilia_sdk.toolbox import ToolboxProviderUnavailable
    from tests.test_toolbox_manifest_extractor import SAMPLE_TOOLBOX_RESPONSE

    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF")
    primary = SimpleNamespace(
        provider="docling",
        base_url="http://toolbox",
        extract_structure=AsyncMock(return_value=deepcopy(SAMPLE_TOOLBOX_RESPONSE)),
    )
    secondary = SimpleNamespace(
        extract_structure=AsyncMock(side_effect=ToolboxProviderUnavailable("offline")),
        close=AsyncMock(),
    )
    monkeypatch.setattr(
        "acessilia_core.manifest.toolbox_extractor.make_toolbox_client",
        lambda *a, **k: secondary,
    )
    result = ToolboxManifestExtractor(client=primary).extract(
        source,
        fusion=fusion_config(mode="dual"),
        toolbox=toolbox_config(use_artifact_store=False),
        paths=paths_config(), operations=None
    )
    assert result.configuration["fusion"]["status"] == "degraded"
    assert result.configuration["fusion"]["failed_providers"] == ["mineru"]


def test_identical_providers_are_skipped_without_disabling_cache(monkeypatch, tmp_path):
    from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
    from acessilia_core.pipeline.payload import build_pddl_structured_payload
    from tests.test_pddl_orchestrator import _sample_manifest, _sample_plan
    from tests.test_toolbox_manifest_extractor import SAMPLE_TOOLBOX_RESPONSE

    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF")
    primary = SimpleNamespace(
        provider="docling",
        base_url="http://toolbox",
        extract_structure=AsyncMock(return_value=deepcopy(SAMPLE_TOOLBOX_RESPONSE)),
    )

    extracted = ToolboxManifestExtractor(client=primary).extract(
        source,
        fusion=fusion_config(mode="dual", secondary_provider="docling"),
        toolbox=toolbox_config(use_artifact_store=False),
        paths=paths_config(), operations=None
    )

    assert extracted.configuration["fusion"]["status"] == "skipped"
    assert extracted.configuration["fusion"]["reason"] == "identical-providers"
    manifest = _sample_manifest()
    manifest.obligations = []
    manifest.extractor.configuration["fusion"] = extracted.configuration["fusion"]
    result = build_pddl_structured_payload(
        file_path=source,
        manifest=manifest,
        plan=_sample_plan(),
        planner_backend="internal",
        execution_report=SimpleNamespace(status="completed", execution_id="test"),
        comparison=None,
    )
    assert result["cacheable"] is True


@pytest.mark.parametrize(
    "status,open_kind,last_method,expected",
    [
        ("completed", None, None, True),
        ("failed", None, None, False),
        ("replan-required", None, None, False),
        ("completed", "normalize-text", None, False),
        ("completed", "normalize-text", "human-review", True),
        ("completed", "recover-formula", "human-review", False),
    ],
)
def test_pddl_cache_policy(status, open_kind, last_method, expected):
    from acessilia_core.manifest.models import Obligation, ObligationAttempt
    from acessilia_core.pipeline.payload import build_pddl_structured_payload
    from tests.test_pddl_orchestrator import _sample_manifest, _sample_plan

    manifest = _sample_manifest()
    manifest.obligations = []
    if open_kind:
        obligation = Obligation(
            id="pending",
            kind=open_kind,
            target_ids=[manifest.elements[0].id],
            admissible_methods=["human-review"],
            method_costs={"human-review": 1},
            rationale="test",
            selected=True,
        )
        if last_method:
            obligation.attempts = [
                ObligationAttempt(
                    method=last_method,
                    status="failed",
                    started_at=manifest.created_at,
                    completed_at=manifest.created_at,
                    message="review",
                )
            ]
        manifest.obligations = [obligation]
    report = SimpleNamespace(status=status, execution_id="test")
    result = build_pddl_structured_payload(
        file_path=Path("doc.pdf"),
        manifest=manifest,
        plan=_sample_plan(),
        planner_backend="internal",
        execution_report=report,
        comparison=None,
    )
    assert result["cacheable"] is expected
    manifest.extractor.configuration["fusion"] = {
        "status": "degraded",
        "failed_providers": ["mineru"],
    }
    result = build_pddl_structured_payload(
        file_path=Path("doc.pdf"),
        manifest=manifest,
        plan=_sample_plan(),
        planner_backend="internal",
        execution_report=report,
        comparison=None,
    )
    assert result["cacheable"] is False
    assert result["canonical_metadata"]["pddl_fusion"]["status"] == "degraded"


def _reuse_identity():
    from acessilia_core.run_identity import fusion_reuse_identity

    config = core_config()
    return fusion_reuse_identity(config.fusion, config.toolbox)


@pytest.mark.parametrize("policy", [None, "default"], ids=["no-policy", "default-policy"])
def test_a_record_of_the_former_local_fusion_is_never_reused(tmp_path, monkeypatch, policy):
    """#804 (12D): the Core once fused in process and stored the result without
    naming a producer. Same source, same identity, intact file: still not the
    Toolbox's fusion, so the step asks for a new one."""
    import json
    from dataclasses import asdict

    from docstruct.policy import FusionPolicy
    from tests.test_dual_provider_fusion import _dual_payload, _make_manifest

    manifest = _make_manifest(tmp_path)
    source = Path(manifest.source.path)
    source.write_bytes(b"%PDF-fusion-reuse")
    manifest.source.sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    record = {"source_sha256": manifest.source.sha256, "identity": _reuse_identity(), "payload": _dual_payload()}
    if policy:
        record["policy"] = asdict(FusionPolicy())
    content = json.dumps(record, ensure_ascii=False, sort_keys=True).encode()
    path = tmp_path / "inputs-local.json"
    path.write_bytes(content)
    manifest.extractor.configuration["fusion_reuse"] = {
        "path": str(path), "sha256": hashlib.sha256(content).hexdigest(),
    }
    calls = []

    def extract(*a, **k):
        calls.append(True)
        return _dual_payload()

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", extract)
    result = fusion_handlers._handle_dual_provider_fusion_method(manifest, "o-fuse", config=core_config(), ports=RunPorts.none())
    assert result.success
    assert calls == [True]


def test_a_manifest_with_a_custom_fusion_policy_is_refused(tmp_path, monkeypatch):
    """The contract runs only its default strategy: a policy an older manifest
    recorded is refused, never dropped in silence (#804, 12D)."""
    from dataclasses import asdict

    from acessilia_core.manifest.toolbox_fusion_candidate import (
        FusionCandidateStrategyUnsupportedError,
    )
    from docstruct.policy import FusionPolicy
    from tests.test_dual_provider_fusion import _make_manifest

    manifest = _make_manifest(tmp_path)
    manifest.extractor.configuration["fusion_policy"] = asdict(FusionPolicy(align_tau=0.4))

    def extract(*a, **k):
        pytest.fail("the providers were asked for a fusion the Toolbox cannot make")

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", extract)
    with pytest.raises(FusionCandidateStrategyUnsupportedError):
        fusion_handlers._handle_dual_provider_fusion_method(manifest, "o-fuse", config=core_config(), ports=RunPorts.none())


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("unhealthy", "without_storage", "ready"),
    [
        (set(), set(), True),
        ({("first", "docling")}, set(), True),
        ({("first", "docstruct-export")}, {"second"}, False),
        (set(), {"first"}, True),
        (set(), {"first", "second"}, False),
        ({("first", "docling"), ("second", "docling")}, set(), False),
    ],
    ids=["ready", "second-serves", "no-endpoint-has-both", "second-stores", "no-storage", "no-provider"],
)
async def test_core_readiness_follows_toolbox(monkeypatch, unhealthy, without_storage, ready):
    """One endpoint must have the healthy providers, the export's binding and storage."""
    from acessilia_sdk.toolbox import readiness, vlm
    from backend.api.routes import health

    requests = []
    original = httpx.AsyncClient

    def respond(request):
        requests.append(request)
        path, host = request.url.path, request.url.host
        if path.endswith("/health"):
            provider = path.rsplit("/", 2)[-2]
            return httpx.Response(200, json={"healthy": (host, provider) not in unhealthy})
        if path == "/v1/ready":
            stored = host not in without_storage
            return httpx.Response(200 if stored else 503, json={"checks": {"storage": stored}})
        if path == "/v1/capabilities":
            return httpx.Response(200, json=[{"id": "document.export.canonical", "version": 1}])
        assert path == "/v1/providers"
        return httpx.Response(
            200, json=[{"id": "docstruct-export", "capabilities": ["document.export.canonical"]}]
        )

    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(health.settings, "toolbox_base_urls", "http://first,http://second")
    monkeypatch.setattr(health.settings, "toolbox_provider", "docling")
    monkeypatch.setattr(health.settings, "fusion_mode", "single")
    monkeypatch.setattr(health.settings, "toolbox_api_key", "test-key")
    for module in (vlm, readiness):
        monkeypatch.setattr(
            module.httpx, "AsyncClient", lambda **kw: original(transport=transport, **kw)
        )
    response = await health.ready()
    assert response.status_code == (200 if ready else 503)
    assert {request.headers["Authorization"] for request in requests} == {"Bearer test-key"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,kind,human_review,expected_calls",
    [
        ("completed", None, False, 1),
        ("failed", None, False, 2),
        ("replan-required", None, False, 2),
        ("completed", "normalize-text", False, 2),
        ("completed", "normalize-text", True, 1),
        ("completed", "recover-formula", True, 2),
    ],
)
async def test_pddl_recovery_policy_controls_real_cache_replay(
    isolated_runtime, monkeypatch, tmp_path, status, kind, human_review, expected_calls
):
    """A second submission retries technical failures and reuses final results."""
    from acessilia_core.manifest.models import Obligation, ObligationAttempt
    from acessilia_core.pipeline.payload import build_pddl_structured_payload
    from backend import service
    from backend.services import cache
    from tests.test_pddl_orchestrator import _sample_manifest, _sample_plan

    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(service, "_salvar_json_canonico", lambda *args: None)
    source = tmp_path / "document.pdf"
    source.write_bytes(b"%PDF-cache-recovery-contract")

    class Agent:
        calls = 0

        async def execute(self, file_path, *args, **kwargs):
            self.calls += 1
            manifest = _sample_manifest()
            manifest.obligations = []
            if kind and self.calls == 1:
                obligation = Obligation(
                    id="pending",
                    kind=kind,
                    target_ids=[manifest.elements[0].id],
                    admissible_methods=["human-review"],
                    method_costs={"human-review": 1},
                    selected=True,
                    rationale="Cache integration contract",
                )
                if human_review:
                    obligation.attempts = [
                        ObligationAttempt(
                            method="human-review",
                            status="failed",
                            started_at=manifest.created_at,
                            completed_at=manifest.created_at,
                        )
                    ]
                manifest.obligations = [obligation]
            return build_pddl_structured_payload(
                file_path=file_path,
                manifest=manifest,
                plan=_sample_plan(),
                planner_backend="internal",
                execution_report=SimpleNamespace(
                    status=status if self.calls == 1 else "completed",
                    execution_id=f"execution-{self.calls}",
                ),
                comparison=None,
            )

    agent = Agent()
    monkeypatch.setattr(service, "agente", agent)
    await service.process(source, task_id="first-submission", config=core_config())
    assert len(list(cache.CACHE_DIR.glob("*.json"))) == (expected_calls == 1)
    await service.process(source, task_id="second-submission", config=core_config())
    await service.process(source, task_id="third-submission", config=core_config())
    assert agent.calls == expected_calls
    assert len(list(cache.CACHE_DIR.glob("*.json"))) == 1

@pytest.mark.parametrize('kind', ['table', 'picture', 'formula'])
def test_route_uses_structure_when_text_agrees(kind):
    from docstruct.fusion.payload import fuse_extraction_payloads

    text = {'type': 'paragraph', 'text': 'Texto da pagina com conteudo suficiente', 'page': 0}
    primary = {'document': {'elements': [text]}}
    secondary = {'document': {'elements': [text, {'type': kind, 'text': '', 'page': 0, 'bbox': [0, 0, 1, 1]}]}}
    result = fuse_extraction_payloads(primary, secondary, primary_provider='docling', secondary_provider='mineru')
    stats = result['fusion_evidence']['pages'][0]['stats']
    assert stats['route'] == 'mineru'
    assert stats['route_reason'] == 'secondary_structure_superset'
