"""The planned fusion step without a retained candidate (#804, 12D).

``dual-provider-fusion`` normally adopts the candidate the bootstrap retained.
When there is none -- a manifest from an older version -- both providers extract
again and the Toolbox fuses, as one journaled operation per request. The Core
never fuses in process, and never adopts a candidate whose evidence it could not
write.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from core_config_support import core_config
from fusion_candidate_support import (
    case,
    extraction_envelope,
    fake_fusion_candidate,
    refuse_writes,
)
from operations_support import FakeOperations

from acessilia_core.hashing import file_sha256
from acessilia_core.manifest.models import (
    ExtractorRun,
    ManifestElement,
    ManifestSummary,
    Obligation,
    PageDescriptor,
    ProcessingManifest,
    SourceDocument,
)
from acessilia_core.manifest.toolbox_fusion_candidate import FusionCandidateError
from acessilia_core.manifest.toolbox_fusion_candidate_records import (
    FusionEvidenceNotStored,
)
from acessilia_core.pipeline.handlers import (
    fusion as fusion_handlers,
    fusion_candidates,
)
from acessilia_core.pipeline.handlers.fusion import _handle_dual_provider_fusion_method
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox import ToolboxOperationCancelled, ToolboxProviderUnavailable
from acessilia_sdk.toolbox.clients import ToolboxFusionCandidateClient
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired, automatic_recovery

ITEM = case("dual-two-page-auto-pick")
BASE = "http://toolbox-render.test"
EXTRACT = f"{BASE}/v1/capabilities/document.structure.extract:execute"
CANDIDATE = f"{BASE}/v1/capabilities/document.fusion.candidate:execute"


@pytest.fixture(autouse=True)
def _the_core_does_not_fuse(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("docstruct fused two extractions inside the Core")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)


def _config(tmp_path: Path):
    return core_config(
        fusion={"mode": "dual", "secondary_provider": "mineru"},
        toolbox={"base_url": BASE, "base_urls": "", "retries": 0},
        paths={"data_dir": tmp_path},
    )


def _manifest(tmp_path: Path) -> ProcessingManifest:
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4 fusion step")
    structure = ITEM["primary"]["structure"]
    pages = [PageDescriptor.model_validate(page) for page in structure["pages"]]
    elements = [ManifestElement.model_validate(item) for item in structure["elements"]]
    now = datetime(2026, 12, 23, tzinfo=timezone.utc)
    return ProcessingManifest(
        manifest_id="manifest-fusion-step",
        created_at=now,
        source=SourceDocument(
            document_id="doc-fusion-step", filename=source.name, path=str(source),
            media_type="application/pdf", byte_size=source.stat().st_size,
            sha256=file_sha256(source),
        ),
        extractor=ExtractorRun(
            name="toolbox", version="1", started_at=now, completed_at=now, duration_ms=1,
            configuration={"toolbox_provider": "docling"},
        ),
        title="Fusion step", language="pt-BR", pages=pages, elements=elements,
        obligations=[Obligation(
            id="o-fuse", kind="fuse-providers", target_ids=[item.id for item in elements],
            admissible_methods=["dual-provider-fusion"],
            method_costs={"dual-provider-fusion": 12}, rationale="Fuse two providers",
        )],
        summary=ManifestSummary(
            page_count=len(pages), element_count=len(elements),
            observation_count=0, obligation_count=1,
        ),
    )


def _extraction(respx_mock):
    def structure(request: httpx.Request) -> httpx.Response:
        side = "secondary" if b"mineru" in request.content else "primary"
        return httpx.Response(200, json=extraction_envelope(ITEM, side))

    return respx_mock.post(EXTRACT).mock(side_effect=structure)


def _run(tmp_path: Path, manifest: ProcessingManifest, operations=None):
    ports = RunPorts.none()
    if operations is not None:
        from dataclasses import replace

        ports = replace(ports, operations=operations)
    return _handle_dual_provider_fusion_method(
        manifest, "o-fuse", config=_config(tmp_path), ports=ports
    )


def test_the_step_adopts_a_fresh_toolbox_candidate_with_its_evidence(
    tmp_path, respx_mock, monkeypatch
):
    _extraction(respx_mock)
    sent = []

    async def candidate(self, request, *, use_remote_cache=True):
        sent.append(request)
        return {"status": "succeeded", "document": fake_fusion_candidate(request)}

    monkeypatch.setattr(ToolboxFusionCandidateClient, "candidate", candidate)
    operations = FakeOperations()
    manifest = _manifest(tmp_path)

    outcome = _run(tmp_path, manifest, operations)

    assert outcome.success, outcome.message
    assert len(sent) == 1
    fused = ITEM["expected_candidate"]["document"]["elements"]
    assert [item.text for item in manifest.elements] == [item["text"] for item in fused]
    assert [item.kind for item in outcome.artifacts] == ["fusion-payload", "fusion-adoption"]
    payload = json.loads(Path(outcome.artifacts[0].path).read_bytes())
    assert "fusion_candidate" not in payload
    adoption = json.loads(Path(outcome.artifacts[1].path).read_bytes())
    assert adoption["producer"] == "toolbox-fusion-candidate"
    assert Path(adoption["candidate"]["record"]["path"]).is_file()


def test_the_same_request_keeps_one_journal_slot(tmp_path, respx_mock, fusion_candidate):
    """A repeated step finds the row of its first call, and never the bootstrap's."""
    _extraction(respx_mock)
    operations = FakeOperations()

    for _ in range(2):
        assert _run(tmp_path, _manifest(tmp_path), operations).success

    begins = [item for item in operations.begins if item["capability"] == "document.fusion.candidate"]
    assert len(begins) == 2
    assert begins[0] == begins[1]
    assert begins[0]["kind"].startswith("call-target:v1:")


@pytest.mark.parametrize("error", [
    ToolboxOperationCancelled("cancelled"),
    FusionCandidateError("outside the contract"),
])
def test_a_refused_or_cancelled_candidate_keeps_its_type(
    tmp_path, respx_mock, fusion_candidate, error
):
    _extraction(respx_mock)
    fusion_candidate.error = error
    manifest = _manifest(tmp_path)
    before = [item.text for item in manifest.elements]

    with pytest.raises(type(error)):
        _run(tmp_path, manifest)

    assert [item.text for item in manifest.elements] == before
    assert len(fusion_candidate.requests) == 1


@pytest.mark.parametrize("refused", ["candidate", "fusion-payload", "fusion-adoption"])
def test_evidence_that_cannot_be_written_is_not_adopted(
    tmp_path, respx_mock, monkeypatch, fusion_candidate, refused
):
    """No record, no adoption: the step suspends before the manifest changes,
    without another method or a second request, and works once the disk does."""
    _extraction(respx_mock)
    manifest = _manifest(tmp_path)
    before = manifest.model_dump()

    with monkeypatch.context() as patch:
        if refused == "candidate":
            refuse_writes(patch, "candidate-")
        else:
            for module in (fusion_handlers, fusion_candidates):
                original = module.write_atomic_artifact

                def write(content, *, kind, _original=original, **options):
                    if kind == refused:
                        raise OSError(28, "No space left on device")
                    return _original(content, kind=kind, **options)

                patch.setattr(module, "write_atomic_artifact", write)
        with pytest.raises(FusionEvidenceNotStored) as raised:
            _run(tmp_path, manifest)

    assert isinstance(raised.value.__cause__, OSError)
    assert manifest.model_dump() == before
    assert len(fusion_candidate.requests) == 1
    assert _run(tmp_path, manifest).success


def test_an_unavailable_capability_fails_the_method_without_an_effect(
    tmp_path, respx_mock, fusion_candidate
):
    _extraction(respx_mock)
    fusion_candidate.error = ToolboxProviderUnavailable("no fusion here")
    manifest = _manifest(tmp_path)
    before = [item.text for item in manifest.elements]

    outcome = _run(tmp_path, manifest)

    assert not outcome.success
    assert "ToolboxProviderUnavailable" in (outcome.message or "")
    assert [item.text for item in manifest.elements] == before


def test_automatic_recovery_suspends_the_step_without_any_new_call(tmp_path, respx_mock):
    extract = _extraction(respx_mock)
    candidate = respx_mock.post(CANDIDATE)

    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired):
        _run(tmp_path, _manifest(tmp_path), FakeOperations(journaled=False))

    assert extract.call_count == 0
    assert candidate.call_count == 0
