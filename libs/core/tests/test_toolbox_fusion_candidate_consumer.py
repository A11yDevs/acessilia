"""Extractor and handler integration of the preparatory ``fusion-candidate@1``.

These tests inject the only producer the preparatory slice has: a test
exchange built from the published PR #266 fixture. No test makes a real
cross-process Toolbox call. They prove the consumer preferences that matter
before the public binding exists: a present candidate suppresses the local
fusion, bootstrap never adopts it, the planned handler adopts a verified
candidate once, and a present-but-corrupt candidate is refused instead of
falling back to the local producer.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from core_config_support import core_config
from fusion_candidate_support import (
    case as fixture_case,
    exchange_for,
    extraction_envelope,
)

from acessilia_core.manifest import toolbox_fusion_candidate as fc
from acessilia_core.manifest.models import (
    ExtractorRun,
    ManifestElement,
    ManifestSummary,
    Obligation,
    PageDescriptor,
    ProcessingManifest,
    SourceDocument,
)
from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_core.pipeline import fusion as fusion_module
from acessilia_core.pipeline.fusion import FusionCandidateExchange
from acessilia_core.pipeline.handlers import fusion as fusion_handlers

ITEM = fixture_case("dual-two-page-auto-pick")
FUSED_TEXTS = [
    element["text"] for element in ITEM["expected_candidate"]["document"]["elements"]
]
PRIMARY_TEXTS = [
    element["text"] for element in ITEM["primary"]["structure"]["elements"]
]


def _config(tmp_path: Path):
    return core_config(
        fusion={
            "mode": "dual",
            "secondary_provider": "mineru",
            "apply_page_routes": False,
        },
        paths={"data_dir": tmp_path},
    )


def _provider(item=ITEM):
    def provide(invocation):
        request, encoded = exchange_for(item)
        return FusionCandidateExchange(
            request=request,
            result=encoded,
            trusted_result_digest=fc.fingerprint_bytes(encoded),
        )

    return provide


def _run_extractor(tmp_path: Path, config, provider):
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4 fusion candidate")
    result = ToolboxManifestExtractor(
        fusion_candidate_provider=provider
    )._fuse_dual_extractions(
        extraction_envelope(ITEM, "primary"),
        extraction_envelope(ITEM, "secondary"),
        source_path=source,
        primary_provider="docling",
        secondary_provider="mineru",
        fusion_config=config.fusion,
        toolbox_config=config.toolbox,
        data_dir=tmp_path,
    )
    return source, result


def _manifest(source: Path, result: dict[str, Any], config) -> ProcessingManifest:
    now = datetime(2026, 12, 7, tzinfo=timezone.utc)
    pages = [
        PageDescriptor.model_validate(page)
        for page in ITEM["primary"]["structure"]["pages"]
    ]
    elements = [
        ManifestElement.model_validate(element)
        for element in ITEM["primary"]["structure"]["elements"]
    ]
    identifiers = [element.id for element in elements]
    return ProcessingManifest(
        manifest_id="manifest-fusion-candidate",
        created_at=now,
        source=SourceDocument(
            document_id="doc-fusion-candidate",
            filename=source.name,
            path=str(source),
            media_type="application/pdf",
            byte_size=source.stat().st_size,
            sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        ),
        extractor=ExtractorRun(
            version="test",
            started_at=now,
            completed_at=now,
            duration_ms=1,
            configuration={
                "toolbox_provider": "docling",
                "fusion_reuse": result["fusion_reuse"],
                "fusion_candidate": result["fusion_candidate"],
                "fusion_policy": None,
            },
        ),
        title="Fusion candidate",
        language="pt-BR",
        pages=pages,
        elements=elements,
        obligations=[
            Obligation(
                id="o-fuse",
                kind="fuse-providers",
                target_ids=identifiers,
                admissible_methods=["dual-provider-fusion"],
                method_costs={"dual-provider-fusion": 12},
                rationale="Fuse two providers",
            )
        ],
        summary=ManifestSummary(
            page_count=len(pages),
            element_count=len(elements),
            observation_count=0,
            obligation_count=1,
        ),
    )


def test_extractor_prefers_the_candidate_and_never_runs_local_fusion(
    tmp_path, monkeypatch
):
    def forbidden(*_args, **_kwargs):
        pytest.fail("the local fusion ran even though a Toolbox candidate was present")

    monkeypatch.setattr(fusion_module, "fuse_extraction_payloads", forbidden)
    config = _config(tmp_path)
    _, result = _run_extractor(tmp_path, config, _provider())

    assert result["fusion_candidate"]["status"] == "fused"
    assert result["fusion_candidate"]["mode"] == "dual"
    assert result["fusion_stats"] == ITEM["expected_candidate"]["fusion_stats"]
    assert result["fusion_evidence"] == ITEM["expected_candidate"]["fusion_evidence"]
    record = json.loads(Path(result["fusion_reuse"]["path"]).read_bytes())
    assert record["producer"] == "toolbox-fusion-candidate"
    assert record["candidate"]["result_sha256"] == fc.fingerprint_bytes(
        exchange_for(ITEM)[1]
    )


def test_extractor_keeps_the_explicit_local_fallback_without_a_provider(tmp_path):
    config = _config(tmp_path)
    _, result = _run_extractor(tmp_path, config, None)

    assert "fusion_candidate" not in result
    record = json.loads(Path(result["fusion_reuse"]["path"]).read_bytes())
    assert "producer" not in record
    assert "candidate" not in record
    assert result["fusion_stats"] == ITEM["expected_candidate"]["fusion_stats"]


def test_bootstrap_does_not_adopt_the_candidate(tmp_path):
    config = _config(tmp_path)
    _, result = _run_extractor(tmp_path, config, _provider())

    documents = result["document"]["elements"]
    assert [element["text"] for element in documents] == PRIMARY_TEXTS
    assert [element["text"] for element in documents] != FUSED_TEXTS
    assert result["fusion_candidate"]["status"] == "fused"


def test_handler_adopts_the_verified_candidate_and_records_distinct_evidence(
    tmp_path, monkeypatch
):
    config = _config(tmp_path)
    source, result = _run_extractor(tmp_path, config, _provider())
    manifest = _manifest(source, result, config)

    def forbidden(*_args, **_kwargs):
        pytest.fail("the planned handler recomputed fusion locally")

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden)
    outcome = fusion_handlers._handle_dual_provider_fusion_method(
        manifest, "o-fuse", config=config
    )

    assert outcome.success and outcome.validated
    assert [element.text for element in manifest.elements] == FUSED_TEXTS
    assert [artifact.kind for artifact in outcome.artifacts] == [
        "fusion-payload",
        "fusion-adoption",
    ]
    adoption = json.loads(Path(outcome.artifacts[1].path).read_bytes())
    assert adoption["adopted"] is True
    assert adoption["obligation_id"] == "o-fuse"
    assert adoption["producer"] == "toolbox-fusion-candidate"
    assert adoption["candidate"]["evidence"] == result["fusion_candidate"][
        "record"
    ]["evidence"]
    assert adoption["payload_artifact"] == outcome.artifacts[0].id


def test_present_but_corrupt_candidate_never_falls_back_locally(
    tmp_path, monkeypatch
):
    """RV-07: a corrupt retained candidate propagates rather than failing the
    method, so the executor cannot replan it to single-provider (ADR-0040)."""
    config = _config(tmp_path)
    source, result = _run_extractor(tmp_path, config, _provider())
    manifest = _manifest(source, result, config)
    Path(result["fusion_candidate"]["record"]["path"]).write_text("tampered")

    def forbidden(*_args, **_kwargs):
        pytest.fail("a corrupt retained candidate fell back to local fusion")

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden)
    with pytest.raises(fc.FusionCandidateBindingError):
        fusion_handlers._handle_dual_provider_fusion_method(
            manifest, "o-fuse", config=config
        )

    assert manifest.elements[0].text == PRIMARY_TEXTS[0]


def test_missing_reuse_record_with_candidate_evidence_never_falls_back(
    tmp_path, monkeypatch
):
    config = _config(tmp_path)
    source, result = _run_extractor(tmp_path, config, _provider())
    manifest = _manifest(source, result, config)
    del manifest.extractor.configuration["fusion_reuse"]

    def forbidden(*_args, **_kwargs):
        pytest.fail("a missing candidate record fell back to local fusion")

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden)
    with pytest.raises(fc.FusionCandidateBindingError):
        fusion_handlers._handle_dual_provider_fusion_method(
            manifest, "o-fuse", config=config
        )


def test_candidate_for_another_source_is_refused(tmp_path, monkeypatch):
    config = _config(tmp_path)
    source, result = _run_extractor(tmp_path, config, _provider())
    manifest = _manifest(source, result, config)
    manifest.source.sha256 = "b" * 64

    def forbidden(*_args, **_kwargs):
        pytest.fail("a stale candidate fell back to local fusion")

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden)
    with pytest.raises(fc.FusionCandidateBindingError):
        fusion_handlers._handle_dual_provider_fusion_method(
            manifest, "o-fuse", config=config
        )


def test_mono_candidate_is_refused_for_a_dual_invocation():
    """RV-04: the invocation's mode must bind, not just its sources.

    The invocation's primary source is built to match the mono fixture's
    primary exactly, so only the mode differs; this isolates the mode check
    from the pre-existing source-digest check.
    """
    mono_item = fixture_case("mono-single-source")
    request, encoded = exchange_for(mono_item)
    exchange = FusionCandidateExchange(
        request=request, result=encoded, trusted_result_digest=fc.fingerprint_bytes(encoded)
    )
    invocation = fusion_module.FusionCandidateInvocation(
        primary_res=extraction_envelope(mono_item, "primary"),
        secondary_res={"status": "succeeded", "document": {"pages": [], "elements": []}},
        primary_provider=mono_item["primary"]["provider"],
        secondary_provider="mineru",
        mode="dual",
    )
    with pytest.raises(fc.FusionCandidateBindingError):
        fusion_module.consume_fusion_candidate(exchange, invocation)


def test_mismatched_strategy_is_refused():
    """RV-04: the invocation's strategy must bind too, where the request carries one."""
    request, encoded = exchange_for(ITEM)
    exchange = FusionCandidateExchange(
        request=request, result=encoded, trusted_result_digest=fc.fingerprint_bytes(encoded)
    )
    invocation = fusion_module.FusionCandidateInvocation(
        primary_res=extraction_envelope(ITEM, "primary"),
        secondary_res=extraction_envelope(ITEM, "secondary"),
        primary_provider="docling",
        secondary_provider="mineru",
        strategy="other-strategy",
    )
    with pytest.raises(fc.FusionCandidateBindingError):
        fusion_module.consume_fusion_candidate(exchange, invocation)


def test_reusing_the_candidate_does_not_recompute_fusion(tmp_path, monkeypatch):
    config = _config(tmp_path)
    source, result = _run_extractor(tmp_path, config, _provider())
    manifest = _manifest(source, result, config)

    def forbidden(*_args, **_kwargs):
        pytest.fail("warm consumption recomputed fusion")

    monkeypatch.setattr(fusion_module, "fuse_extraction_payloads", forbidden)
    first = fusion_handlers._reusable_fusion_payload_source(manifest, config)
    second = fusion_handlers._reusable_fusion_payload_source(manifest, config)

    assert first is not None and second is not None
    assert first.payload == second.payload
    assert first.producer == "toolbox-fusion-candidate"
    assert first.candidate == second.candidate


def test_catalog_does_not_advertise_an_unpublished_fusion_capability():
    """The preparatory consumer must not claim a capability the Toolbox lacks.

    Toolbox PR #266 registers no public ``fusion-candidate@1`` capability, so
    ``dual-provider-fusion`` keeps its existing ``document.structure.extract``
    requirements and the comparison methods stay transitional. When a
    maintainer-authorized capability is published, this guard is the place to
    change with the catalog activation.
    """
    from acessilia_core.planning.toolbox_gate import (
        LOCAL_METHODS,
        METHOD_TOOLBOX_REQUIREMENTS,
    )

    requirements = METHOD_TOOLBOX_REQUIREMENTS["dual-provider-fusion"](_config(Path(".")))
    assert all(requirement.capability_id != "fusion-candidate@1" for requirement in requirements)
    assert "table-smart-fusion" in LOCAL_METHODS
    assert "agreement-rule" in LOCAL_METHODS


def test_provider_error_does_not_fall_back_to_local_fusion(tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("the local fusion ran after a provider error")

    monkeypatch.setattr(fusion_module, "fuse_extraction_payloads", forbidden)

    def provider(_invocation):
        raise RuntimeError("the candidate provider is unavailable")

    with pytest.raises(RuntimeError, match="candidate provider is unavailable"):
        _run_extractor(tmp_path, _config(tmp_path), provider)


def test_cancellation_propagates_without_local_fusion(tmp_path, monkeypatch):
    from acessilia_sdk.toolbox import ToolboxOperationCancelled

    def forbidden(*_args, **_kwargs):
        pytest.fail("the local fusion ran after a cancellation")

    monkeypatch.setattr(fusion_module, "fuse_extraction_payloads", forbidden)

    def provider(_invocation):
        raise ToolboxOperationCancelled("cancelled by the caller")

    with pytest.raises(ToolboxOperationCancelled):
        _run_extractor(tmp_path, _config(tmp_path), provider)


def test_candidate_write_failure_uses_the_explicit_local_fallback(
    tmp_path, monkeypatch
):
    from acessilia_core.manifest import toolbox_fusion_candidate_records as records

    monkeypatch.setattr(records, "persist_fusion_candidate", lambda *_a, **_k: {})
    calls = []

    def local(primary, secondary, *, primary_provider, secondary_provider, policy=None):
        calls.append(True)
        return {
            "status": "succeeded",
            "provider": "docling+mineru",
            "document": ITEM["expected_candidate"]["document"],
            "fusion_stats": ITEM["expected_candidate"]["fusion_stats"],
            "fusion_evidence": ITEM["expected_candidate"]["fusion_evidence"],
        }

    monkeypatch.setattr(fusion_module, "fuse_extraction_payloads", local)
    _, result = _run_extractor(tmp_path, _config(tmp_path), _provider())

    assert calls == [True]
    assert "fusion_candidate" not in result
