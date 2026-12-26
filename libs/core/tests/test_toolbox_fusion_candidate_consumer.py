"""Extractor and handler integration of the Toolbox's ``fusion-candidate@1``.

The exchanges come from the published PR #266 fixture; no test makes a real
cross-process Toolbox call. The Toolbox is the only producer of a dual fusion
(#804, 12D): bootstrap retains the candidate and never adopts it, the planned
handler adopts a verified one once, and a corrupt, refused, cancelled or
missing candidate is a typed failure. Forbidding
``docstruct.fusion.payload.fuse_extraction_payloads`` is what proves the Core
never fuses in process.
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
    PUBLISHED_DOCSTRUCT_VERSION,
    case as fixture_case,
    exchange_for,
    extraction_envelope,
    refuse_writes,
    result_for,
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
from acessilia_core.manifest.toolbox_fusion_candidate_exchange import (
    FusionCandidateExchange,
    FusionCandidateInvocation,
    consume_fusion_candidate,
)
from acessilia_core.manifest.toolbox_fusion_candidate_provider import (
    _build_request as _production_request_for,
)
from acessilia_core.manifest.toolbox_fusion_candidate_records import (
    FusionEvidenceNotStored,
)
from acessilia_core.pipeline.handlers import fusion as fusion_handlers
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox import ToolboxTimeout
from acessilia_sdk.toolbox.clients import ToolboxFusionCandidateClient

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


def _provider(item=ITEM, docstruct=PUBLISHED_DOCSTRUCT_VERSION):
    def provide(invocation):
        request, encoded = exchange_for(item, docstruct=docstruct)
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

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)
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



@pytest.mark.parametrize("refused", ["candidate-", "inputs-"])
def test_a_record_that_cannot_be_written_ends_the_extraction(
    tmp_path, monkeypatch, refused
):
    """The candidate and its reuse record are one unit: whichever write fails,
    no envelope reaches the manifest, so none names a candidate that the
    planned step could not adopt. Once the disk works, the same answer does."""
    config = _config(tmp_path)
    with monkeypatch.context() as patch:
        written = refuse_writes(patch, refused)
        with pytest.raises(FusionEvidenceNotStored) as raised:
            _run_extractor(tmp_path, config, _provider())

    assert raised.value.reason == "fusion_evidence_not_stored"
    assert isinstance(raised.value.__cause__, OSError)
    # The second case fails after the candidate itself was written.
    assert [name.split("-")[0] for name in written] == (
        [] if refused == "candidate-" else ["candidate"]
    )

    source, result = _run_extractor(tmp_path, config, _provider())
    outcome = fusion_handlers._handle_dual_provider_fusion_method(
        _manifest(source, result, config), "o-fuse", config=config, ports=RunPorts.none()
    )
    assert outcome.success and outcome.validated


def test_bootstrap_does_not_adopt_the_candidate(tmp_path):
    config = _config(tmp_path)
    _, result = _run_extractor(tmp_path, config, _provider())

    documents = result["document"]["elements"]
    assert [element["text"] for element in documents] == PRIMARY_TEXTS
    assert [element["text"] for element in documents] != FUSED_TEXTS
    assert result["fusion_candidate"]["status"] == "fused"


@pytest.mark.parametrize("docstruct", fc.SUPPORTED_DOCSTRUCT_VERSIONS)
def test_handler_adopts_the_verified_candidate_and_records_distinct_evidence(
    tmp_path, monkeypatch, docstruct
):
    config = _config(tmp_path)
    source, result = _run_extractor(tmp_path, config, _provider(docstruct=docstruct))
    manifest = _manifest(source, result, config)

    def forbidden(*_args, **_kwargs):
        pytest.fail("the planned handler recomputed fusion locally")

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden)
    outcome = fusion_handlers._handle_dual_provider_fusion_method(
        manifest, "o-fuse", config=config, ports=RunPorts.none()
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
    recorded = adoption["candidate"]["evidence"]["binding"]
    assert recorded == result["fusion_candidate"]["binding"]
    assert recorded["versions"]["docstruct"] == docstruct


@pytest.mark.parametrize(
    ("docstruct", "accepted"),
    [
        ("0.6.4", ("0.6.3",)), ("0.6.5", ("0.6.3", "0.6.4")), ("0.6.6", ("0.6.3", "0.6.4", "0.6.5")),
        ("0.6.7", ("0.6.3", "0.6.4", "0.6.5", "0.6.6")),
        ("0.6.8", ("0.6.3", "0.6.4", "0.6.5", "0.6.6", "0.6.7")),
    ],
)
def test_a_core_without_the_producer_version_refuses_the_retained_candidate(
    tmp_path, monkeypatch, docstruct, accepted
):
    """A Core rolled back below the candidate's version fails the job; it never fuses again."""
    config = _config(tmp_path)
    source, result = _run_extractor(tmp_path, config, _provider(docstruct=docstruct))
    manifest = _manifest(source, result, config)
    monkeypatch.setattr(fc, "SUPPORTED_DOCSTRUCT_VERSIONS", accepted)

    def forbidden(*_args, **_kwargs):
        pytest.fail("a refused retained candidate fell back to local fusion")

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden)
    with pytest.raises(fc.FusionCandidateBindingError):
        fusion_handlers._handle_dual_provider_fusion_method(
            manifest, "o-fuse", config=config, ports=RunPorts.none()
        )
    assert manifest.elements[0].text == PRIMARY_TEXTS[0]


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
            manifest, "o-fuse", config=config, ports=RunPorts.none()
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
            manifest, "o-fuse", config=config, ports=RunPorts.none()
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
            manifest, "o-fuse", config=config, ports=RunPorts.none()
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
    invocation = FusionCandidateInvocation(
        primary_res=extraction_envelope(mono_item, "primary"),
        secondary_res={"status": "succeeded", "document": {"pages": [], "elements": []}},
        primary_provider=mono_item["primary"]["provider"],
        secondary_provider="mineru",
        mode="dual",
    )
    with pytest.raises(fc.FusionCandidateBindingError):
        consume_fusion_candidate(exchange, invocation)


def test_mismatched_strategy_is_refused():
    """RV-04: the invocation's strategy must bind too, where the request carries one."""
    request, encoded = exchange_for(ITEM)
    exchange = FusionCandidateExchange(
        request=request, result=encoded, trusted_result_digest=fc.fingerprint_bytes(encoded)
    )
    invocation = FusionCandidateInvocation(
        primary_res=extraction_envelope(ITEM, "primary"),
        secondary_res=extraction_envelope(ITEM, "secondary"),
        primary_provider="docling",
        secondary_provider="mineru",
        strategy="other-strategy",
    )
    with pytest.raises(fc.FusionCandidateBindingError):
        consume_fusion_candidate(exchange, invocation)


def test_reusing_the_candidate_does_not_recompute_fusion(tmp_path, monkeypatch):
    config = _config(tmp_path)
    source, result = _run_extractor(tmp_path, config, _provider())
    manifest = _manifest(source, result, config)

    def forbidden(*_args, **_kwargs):
        pytest.fail("warm consumption recomputed fusion")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)
    first = fusion_handlers._reusable_fusion_payload_source(manifest, config)
    second = fusion_handlers._reusable_fusion_payload_source(manifest, config)

    assert first is not None and second is not None
    assert first.payload == second.payload
    assert first.candidate is not None
    assert first.candidate == second.candidate


def test_catalog_does_not_advertise_an_unpublished_fusion_capability():
    """The preparatory consumer must not claim a capability the Toolbox lacks.

    Toolbox PR #266 registers no public ``fusion-candidate@1`` capability, so
    ``dual-provider-fusion`` keeps its existing ``document.structure.extract``
    requirements. The comparison methods left the transitional set when the
    published ``document.fusion.compare@1`` (#1130) replaced their local
    computation, so they declare that capability instead.
    """
    from acessilia_core.planning.toolbox_gate import (
        LOCAL_METHODS,
        METHOD_TOOLBOX_REQUIREMENTS,
    )

    requirements = METHOD_TOOLBOX_REQUIREMENTS["dual-provider-fusion"](_config(Path(".")))
    assert all(requirement.capability_id != "fusion-candidate@1" for requirement in requirements)
    assert "table-smart-fusion" not in LOCAL_METHODS
    assert "agreement-rule" not in LOCAL_METHODS
    comparison = METHOD_TOOLBOX_REQUIREMENTS["table-smart-fusion"](_config(Path(".")))
    assert [requirement.capability_id for requirement in comparison] == [
        "document.fusion.compare"
    ]


def test_provider_error_does_not_fall_back_to_local_fusion(tmp_path, monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("the local fusion ran after a provider error")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)

    def provider(_invocation):
        raise RuntimeError("the candidate provider is unavailable")

    with pytest.raises(RuntimeError, match="candidate provider is unavailable"):
        _run_extractor(tmp_path, _config(tmp_path), provider)


def test_cancellation_propagates_without_local_fusion(tmp_path, monkeypatch):
    from acessilia_sdk.toolbox import ToolboxOperationCancelled

    def forbidden(*_args, **_kwargs):
        pytest.fail("the local fusion ran after a cancellation")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)

    def provider(_invocation):
        raise ToolboxOperationCancelled("cancelled by the caller")

    with pytest.raises(ToolboxOperationCancelled):
        _run_extractor(tmp_path, _config(tmp_path), provider)



# The production wiring (#1117, #804 12D): no explicit provider, so
# ``effective_fusion_candidate_provider`` builds the Toolbox's.
# ``FusionConfig.candidate_enabled`` no longer decides anything, and a failure
# of the provider, its construction included, is terminal (MG-07).


def _config_with_candidate_enabled(tmp_path: Path, *, enabled: bool):
    return core_config(
        fusion={
            "mode": "dual",
            "secondary_provider": "mineru",
            "apply_page_routes": False,
            "candidate_enabled": enabled,
        },
        paths={"data_dir": tmp_path},
    )


def _run_production_extractor(tmp_path: Path, config):
    """Like ``_run_extractor``, but with no explicit ``fusion_candidate_provider``:
    the production path (``effective_fusion_candidate_provider``) decides."""
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4 fusion candidate")
    result = ToolboxManifestExtractor()._fuse_dual_extractions(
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


def _toolbox_envelope_for(item=ITEM) -> dict[str, Any]:
    """The Toolbox ``:execute`` envelope the production provider would receive.

    Built with the provider module's own ``_build_request`` so the result's
    binding matches what ``_fuse_dual_extractions`` will actually send
    (document_id/revision are content-addressed, not the fixture helpers'
    ``"fixture-document"``/``"r1"``; see ``toolbox_fusion_candidate_provider``'s
    module docstring).
    """
    invocation = FusionCandidateInvocation(
        primary_res=extraction_envelope(item, "primary"),
        secondary_res=extraction_envelope(item, "secondary"),
        primary_provider=item["primary"]["provider"],
        secondary_provider=item["secondary"]["provider"],
    )
    request = _production_request_for(invocation)
    return {"status": "succeeded", "document": result_for(item, request=request)}




@pytest.mark.parametrize("enabled", [False, True])
def test_the_toolbox_fuses_whatever_the_option_holds(tmp_path, monkeypatch, enabled):
    """#804 (12D): ``candidate_enabled`` no longer chooses who fuses."""
    sent = []

    async def fake_candidate(self, request, *, use_remote_cache=True):
        sent.append(request)
        return _toolbox_envelope_for()

    def forbidden(*_args, **_kwargs):
        pytest.fail("the Core fused in process")

    monkeypatch.setattr(ToolboxFusionCandidateClient, "candidate", fake_candidate)
    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)
    config = _config_with_candidate_enabled(tmp_path, enabled=enabled)
    _, result = _run_production_extractor(tmp_path, config)

    assert len(sent) == 1
    assert result["fusion_candidate"]["status"] == "fused"
    assert result["fusion_stats"] == ITEM["expected_candidate"]["fusion_stats"]
    record = json.loads(Path(result["fusion_reuse"]["path"]).read_bytes())
    assert record["producer"] == "toolbox-fusion-candidate"


@pytest.mark.parametrize("before, after", [(True, False), (False, True)])
def test_changing_the_option_keeps_the_retained_candidate(
    tmp_path, monkeypatch, before, after
):
    """Both values name the same producer, so neither invalidates the other's record."""

    async def fake_candidate(self, request, *, use_remote_cache=True):
        return _toolbox_envelope_for()

    monkeypatch.setattr(ToolboxFusionCandidateClient, "candidate", fake_candidate)
    source, result = _run_production_extractor(
        tmp_path, _config_with_candidate_enabled(tmp_path, enabled=before)
    )
    config = _config_with_candidate_enabled(tmp_path, enabled=after)
    manifest = _manifest(source, result, config)

    outcome = fusion_handlers._handle_dual_provider_fusion_method(
        manifest, "o-fuse", config=config, ports=RunPorts.none()
    )

    assert outcome.success
    assert [element.text for element in manifest.elements] == FUSED_TEXTS


def test_candidate_enabled_provider_failure_propagates_without_local_fallback(
    tmp_path, monkeypatch
):
    """#804 MG-07: a real provider failure is terminal, never a silent local
    fallback, for the production wiring too -- not only for an explicitly
    injected test double (see module comment above)."""

    async def failing_candidate(self, request, *, use_remote_cache=True):
        raise ToolboxTimeout("the Toolbox did not answer in time")

    monkeypatch.setattr(ToolboxFusionCandidateClient, "candidate", failing_candidate)

    def forbidden(*_args, **_kwargs):
        pytest.fail("the local fusion ran after a Toolbox provider failure")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)

    config = _config_with_candidate_enabled(tmp_path, enabled=True)
    with pytest.raises(ToolboxTimeout):
        _run_production_extractor(tmp_path, config)


# A retained candidate is verified whatever the option holds: a corrupt or
# unverifiable one propagates (#1108), never a reason to fuse again.


def test_retained_candidate_is_still_verified_with_the_toggle_disabled(
    tmp_path, monkeypatch
):
    """The toggle governs whether a *new* candidate is acquired, never whether
    a *retained* one is verified: ``_handle_dual_provider_fusion_method`` here
    gets a ``candidate_enabled=False`` config throughout (the identity the
    retained record was produced under, so the reuse-identity match in
    ``_reusable_fusion_payload_source`` succeeds), yet the candidate it
    retained through the explicit test injection (standing in for any
    producer, #1117) is still verified and adopted, never skipped for the
    toggle's sake."""
    config = _config_with_candidate_enabled(tmp_path, enabled=False)
    source, result = _run_extractor(tmp_path, config, _provider())
    manifest = _manifest(source, result, config)

    def forbidden(*_args, **_kwargs):
        pytest.fail("a retained candidate recomputed fusion locally with the toggle off")

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden)
    outcome = fusion_handlers._handle_dual_provider_fusion_method(
        manifest, "o-fuse", config=config, ports=RunPorts.none()
    )

    assert outcome.success and outcome.validated
    assert [element.text for element in manifest.elements] == FUSED_TEXTS


def test_corrupt_retained_candidate_propagates_with_the_toggle_disabled(
    tmp_path, monkeypatch
):
    """Same as test_present_but_corrupt_candidate_never_falls_back_locally
    (#1108), but with ``candidate_enabled`` explicitly False throughout: a
    corrupt retained candidate is still refused, never treated as permission
    to fall back merely because acquisition is disabled."""
    config = _config_with_candidate_enabled(tmp_path, enabled=False)
    source, result = _run_extractor(tmp_path, config, _provider())
    manifest = _manifest(source, result, config)
    Path(result["fusion_candidate"]["record"]["path"]).write_text("tampered")

    def forbidden(*_args, **_kwargs):
        pytest.fail(
            "a corrupt retained candidate fell back to local fusion with the toggle off"
        )

    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden)
    with pytest.raises(fc.FusionCandidateBindingError):
        fusion_handlers._handle_dual_provider_fusion_method(
            manifest, "o-fuse", config=config, ports=RunPorts.none()
        )

    assert manifest.elements[0].text == PRIMARY_TEXTS[0]


def test_candidate_enabled_construction_failure_propagates_without_local_fallback(
    tmp_path, monkeypatch
):
    """A failure building the Toolbox client itself, not just a failed call,
    is just as terminal: misconfigured retries makes
    ``ToolboxFusionCandidateClient.__init__`` raise before any request is
    sent, and this still propagates rather than falling back locally."""

    def forbidden(*_args, **_kwargs):
        pytest.fail("the local fusion ran after a provider construction failure")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)

    config = core_config(
        fusion={
            "mode": "dual",
            "secondary_provider": "mineru",
            "apply_page_routes": False,
            "candidate_enabled": True,
        },
        toolbox={"retries": -1},
        paths={"data_dir": tmp_path},
    )
    with pytest.raises(ValueError, match="retries must be zero or positive"):
        _run_production_extractor(tmp_path, config)


def test_production_provider_candidate_is_adopted_end_to_end_without_local_fusion(
    tmp_path, monkeypatch
):
    """End-to-end production C-01 flow: bootstrap with ``candidate_enabled=True``
    records the Toolbox candidate without adopting it (MG-02), and the fusion
    handler adopts it via ``_obtain_fusion_payload``/``_reusable_fusion_payload_source``
    without asking for another one."""

    async def fake_candidate(self, request, *, use_remote_cache=True):
        return _toolbox_envelope_for()

    monkeypatch.setattr(ToolboxFusionCandidateClient, "candidate", fake_candidate)

    def forbidden_local(*_args, **_kwargs):
        pytest.fail("local fusion ran even though the production Toolbox provider succeeded")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden_local)
    monkeypatch.setattr(fusion_handlers, "_run_extract_fused", forbidden_local)

    config = _config_with_candidate_enabled(tmp_path, enabled=True)
    source, result = _run_production_extractor(tmp_path, config)

    # MG-02: bootstrap keeps primary elements authoritative.
    assert [element["text"] for element in result["document"]["elements"]] == PRIMARY_TEXTS
    assert result["fusion_candidate"]["status"] == "fused"

    manifest = _manifest(source, result, config)
    obtained = fusion_handlers._obtain_fusion_payload(
        manifest, config, source_path=source, artifact_id=None,
        toolbox=config.toolbox,
    )
    assert obtained.candidate is not None

    outcome = fusion_handlers._handle_dual_provider_fusion_method(
        manifest, "o-fuse", config=config, ports=RunPorts.none()
    )
    assert outcome.success and outcome.validated
    assert [element.text for element in manifest.elements] == FUSED_TEXTS
    adoption = json.loads(Path(outcome.artifacts[1].path).read_bytes())
    assert adoption["producer"] == "toolbox-fusion-candidate"
    assert adoption["adopted"] is True




def test_candidate_enabled_malformed_envelope_propagates_without_local_fallback(
    tmp_path, monkeypatch
):
    """A malformed Toolbox envelope (missing ``document`` object) raises
    ``FusionCandidateError`` and never falls back locally (#804 MG-07)."""

    async def broken_envelope(self, request, *, use_remote_cache=True):
        return {"status": "succeeded"}

    monkeypatch.setattr(ToolboxFusionCandidateClient, "candidate", broken_envelope)

    def forbidden(*_args, **_kwargs):
        pytest.fail("local fusion ran after a malformed Toolbox candidate envelope")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)

    config = _config_with_candidate_enabled(tmp_path, enabled=True)
    with pytest.raises(fc.FusionCandidateError, match="without a document object"):
        _run_production_extractor(tmp_path, config)
