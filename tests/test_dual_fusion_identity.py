"""The dual fusion's producer in the run identities (#804, task 12D).

The dual-provider fusion now always comes from ``document.fusion.candidate@1``.
A checkpoint or a reuse record written while the Core could still fuse locally
(``FUSION_CANDIDATE_TOOLBOX_ENABLED=false``) must not be taken for the
Toolbox's, and nothing a single-provider run stored may stop matching.
"""

from __future__ import annotations

import json

import httpx
import pytest

from acessilia_core.hashing import file_sha256
from acessilia_core.pipeline.checkpointing import (
    IDENTITY_KEY,
    RunCheckpoints,
    manifest_payload,
)
from acessilia_core.pipeline.orchestrator import PddlAccessibilityOrchestrator
from acessilia_core.ports import PHASE_MANIFEST, PHASE_MEDIA, operation_fingerprint
from acessilia_core.run_identity import STAGE_FIELDS, stage_identity
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired
from backend.config.settings import settings
from backend.services import job_checkpoint, operation_journal as journal
from tests.core_config_support import core_config
from tests.pddl_support import build_element, build_manifest
from tests.test_job_resume import (
    _save_processing_job,
    isolated_worker as isolated_worker,
)
from tests.test_run_ports import MemoryCheckpoints
from tests.test_toolbox_manifest_extractor import SAMPLE_TOOLBOX_RESPONSE

#: Every field a stage identity reads, written out: a new default elsewhere
#: must not move the digests this module pins.
_PROVIDERS = {
    "toolbox_adjudicate_provider": "qwen3-vl-8b",
    "toolbox_fusion_candidate_provider": "docstruct-fusion",
    "toolbox_fusion_compare_provider": "docstruct-fusion",
    "toolbox_inline_math_provider": "docstruct-math",
    "toolbox_layout_provider": "docling-layout",
    "toolbox_math_provider": "math-speech",
    "toolbox_math_recognize_provider": "pp-formulanet",
    "toolbox_math_recognize_v2_provider": "rapid-latex-ocr",
    "toolbox_media_inspect_provider": "pure-media-inspect",
    "toolbox_ocr_provider": "docling-ocr",
    "toolbox_orientation_provider": "rapidocr-orient",
    "toolbox_page_ocr_provider": "qwen3-vl-8b",
    "toolbox_pdf_provider": "pymupdf-pdf",
    "toolbox_provider": "docling",
    "toolbox_structure_repair_provider": "docstruct-structure",
    "toolbox_table_normalize_provider": "docstruct-tables",
    "toolbox_text_normalize_provider": "docstruct-text",
    "toolbox_unicode_repair_provider": "docstruct-text",
    "toolbox_visual_context_provider": "docstruct-visual",
}


def _config(*, mode: str, candidate_enabled: bool):
    return core_config(
        document={
            "formula_text_agreement_min": 0.75,
            "inline_math_detection": "fonts",
            "legacy_unicode_repair": "off",
            "max_pages": 50,
            "slide_fold_figure_labels": True,
            "slide_visual_coverage": 0.5,
        },
        fusion={
            "apply_page_routes": True,
            "candidate_enabled": candidate_enabled,
            "judge_max_pages": 5,
            "mode": mode,
            "secondary_provider": "mineru",
        },
        models={
            "ai_client": "ollama",
            "data_agent_max_tokens": 8192,
            "ollama_base_url": "http://ollama.test/api/chat",
            "ollama_model": "vision-model",
            "openrouter_base_url": "http://openrouter.test/v1",
            "openrouter_max_tokens": 4096,
            "openrouter_model": "vision-model",
            "toolbox_vlm_provider": "qwen3-vl-8b",
            "vision_region_max_tokens": 2000,
            "formula_check_max_tokens": 1000,
        },
        toolbox={
            "availability_gate": "enforce",
            "base_url": "http://toolbox.test",
            "base_urls": "",
            "media_inspect_enabled": True,
            "providers": _PROVIDERS,
        },
        vision={"pdf_split_dpi": 150, "table_visual_review": True},
    )


#: The digests ``develop`` computed for :func:`_config` while the Core could
#: still fuse locally, by ``(fusion.mode, fusion.candidate_enabled)``. Only the
#: extraction and the execution read those two fields. The enrichment and
#: execution digests were computed again when ``formula_check_max_tokens``
#: joined the identity in 0.3.0.
_SHARED = {
    "media": "6fa637f2045911e1",
    "enrichment": "191ea5bac50c9bfc",
    "planning": "cfdbf64e20b39e5a",
}
_BEFORE = {
    ("single", False): {
        **_SHARED, "extraction": "cf4b04e5932621f2", "execution": "a49a81b6856d4fea",
    },
    ("single", True): {
        **_SHARED, "extraction": "870f8aec7ad4596c", "execution": "f4c312f779d9f2bf",
    },
    ("dual", False): {
        **_SHARED, "extraction": "af4a431bb119d69c", "execution": "7d34566e4c58659c",
    },
    ("dual", True): {
        **_SHARED, "extraction": "27dd7bc4d86769d5", "execution": "3323e4ae821a7a3d",
    },
}


def _digests(config) -> dict[str, str]:
    return {stage: stage_identity(config, stage) for stage in STAGE_FIELDS}


@pytest.mark.parametrize("enabled", [False, True])
def test_a_single_mode_run_keeps_every_checkpoint(enabled) -> None:
    assert _digests(_config(mode="single", candidate_enabled=enabled)) == _BEFORE["single", enabled]


@pytest.mark.parametrize("enabled", [False, True])
def test_a_dual_run_has_the_identity_the_toolbox_fusion_always_had(enabled) -> None:
    """What the Toolbox fused before stays valid, whatever the option holds now."""
    assert _digests(_config(mode="dual", candidate_enabled=enabled)) == _BEFORE["dual", True]


def test_what_the_core_fused_locally_no_longer_matches() -> None:
    now = _digests(_config(mode="dual", candidate_enabled=False))
    before = _BEFORE["dual", False]

    assert {stage for stage in now if now[stage] != before[stage]} == {"extraction", "execution"}


def _stored_before(phase_stages, digests, payload):
    return {**payload, IDENTITY_KEY: {stage: digests[stage] for stage in phase_stages}}


@pytest.mark.parametrize("enabled, reused", [(True, True), (False, False)])
def test_a_resumed_dual_job_redoes_only_what_the_core_fused(enabled, reused) -> None:
    """A dual job started before the update: with the Toolbox's candidate its
    manifest is reused; with a local fusion the extraction runs again, and the
    media inspection before it is kept."""
    store = MemoryCheckpoints()
    digests = _BEFORE["dual", enabled]
    manifest = build_manifest([build_element("p-1", "paragraph", text="Text.")], [])
    store.save(PHASE_MEDIA, _stored_before(["media"], digests, {"inspection": None}))
    store.save(PHASE_MANIFEST, _stored_before(
        ["media", "extraction"], digests, {"manifest": manifest_payload(manifest)},
    ))

    checkpoints = RunCheckpoints(store, _config(mode="dual", candidate_enabled=enabled))

    assert checkpoints.load(PHASE_MEDIA) is not None
    assert (checkpoints.load(PHASE_MANIFEST) is not None) is reused


# An automatic restart of a dual job the Core had fused locally.

_BASE = "http://toolbox.test"
_AUTHORITY = "original-store"
_ARTIFACT = "immutable-input"
_TASK = "dual-fused-locally"


def _seed_extraction(source, slot: str, provider: str) -> None:
    reservation = journal.reserve(
        _TASK, slot, authority=_AUTHORITY, candidate_operation_id=f"op-{slot}",
        capability="document.structure.extract", verify_authority=True,
        request_fingerprint=operation_fingerprint(
            "document.structure.extract", source_sha256=file_sha256(source),
            artifact_id=_ARTIFACT, provider=provider, language="pt-BR", use_remote_cache=False,
        ),
    )
    journal.mark_submitted(_TASK, slot, reservation.entry.operation_id, authority=_AUTHORITY)
    journal.set_state(_TASK, f"op-{slot}", "finished")


def _retained(slot: str, provider: str) -> dict:
    return {
        **SAMPLE_TOOLBOX_RESPONSE, "provider": provider, "authority_id": _AUTHORITY,
        "contract_version": "operations.v1-candidate", "operation_id": f"op-{slot}",
        "capability_version": 1, "capability": "document.structure.extract@1",
    }


@pytest.mark.asyncio
async def test_an_automatic_restart_suspends_a_job_the_core_had_fused(
    isolated_worker, tmp_path, monkeypatch, respx_mock, model_calls,
):
    """The two extractions are read back; the fusion has no record, so the job
    suspends with its checkpoints kept, and no new operation is admitted."""
    from backend import service
    from backend.api import worker
    from backend.api.routes.jobs import job_executor
    from backend.services.job_store import load_record

    base = _config(mode="dual", candidate_enabled=False)
    config = core_config(
        toolbox={
            "base_url": _BASE, "base_urls": "", "verify_authority": True, "api_key": "key",
            "use_artifact_store": True, "use_remote_cache": False,
            "media_inspect_enabled": False, "providers": dict(base.toolbox.providers),
        },
        fusion={"mode": "dual", "secondary_provider": "mineru", "candidate_enabled": False},
    )
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-dual-restart")
    _save_processing_job(_TASK, source)
    _seed_extraction(source, "primary", "docling")
    _seed_extraction(source, "secondary", "mineru")
    store = job_checkpoint.FileJobCheckpoints(_TASK)
    checkpoints = RunCheckpoints(store, config)
    await checkpoints.save(PHASE_MEDIA, lambda: {"inspection": None, "configuration": {}})
    # The manifest checkpoint as the version with the local fusion stamped it.
    manifest = build_manifest([build_element("p-1", "paragraph", text="Fused locally.")], [])
    await checkpoints.save_manifest(manifest, enriching=False)
    stored = store.load(PHASE_MANIFEST)
    stored[IDENTITY_KEY]["extraction"] = _BEFORE["dual", False]["extraction"]
    store.save(PHASE_MANIFEST, stored)

    monkeypatch.setattr(settings, "job_resume_on_restart", True)
    monkeypatch.setattr(worker, "core_config_from_settings", lambda _settings: config)
    monkeypatch.setattr(service, "get_model_calls", lambda: model_calls)

    async def no_cache(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "get_cached", no_cache)
    original = PddlAccessibilityOrchestrator._load_or_extract_manifest
    reached, suspended = [], []

    async def watched(self, *args, **kwargs):
        try:
            reached.append(await original(self, *args, **kwargs))
        except ToolboxRecoveryRequired as exc:
            suspended.append(exc.reason)
            raise
        raise ToolboxRecoveryRequired("test_after_manifest")

    monkeypatch.setattr(PddlAccessibilityOrchestrator, "_load_or_extract_manifest", watched)
    respx_mock.post(f"{_BASE}/v1/artifacts").respond(201, json={"artifact_id": _ARTIFACT})
    respx_mock.get(f"{_BASE}/v1/operations/authority").respond(200, json={"authority_id": _AUTHORITY})
    headers = {"X-Acessilia-Authority-Id": _AUTHORITY}
    reads = [
        respx_mock.get(f"{_BASE}/v1/operations/op-{slot}/result").respond(
            200, json=_retained(slot, provider), headers=headers,
        )
        for slot, provider in (("primary", "docling"), ("secondary", "mineru"))
    ]
    submissions = respx_mock.post(url__regex=rf"{_BASE}/v1/capabilities/.*:execute").mock(
        return_value=httpx.Response(200, json={})
    )

    await worker.recover_pending_jobs()
    item = isolated_worker._queue.popleft()
    assert item.callback == job_executor.run and item.callback_args["job"].recovery
    assert await item.callback(**item.callback_args) == "interrupted"

    assert reached == []
    assert suspended == ["journal_correlation_unavailable"]
    assert [read.call_count for read in reads] == [1, 1]
    assert submissions.call_count == 0
    status = load_record(_TASK)["status"]
    assert status["status"] == "error" and status["recovery_required"]
    assert source.exists() and job_checkpoint.resumable(_TASK)
    kept = json.dumps(store.load(PHASE_MANIFEST))
    assert "Fused locally." in kept
