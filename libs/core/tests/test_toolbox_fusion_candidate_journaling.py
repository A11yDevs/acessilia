"""#1124: the ``document.fusion.candidate@1`` call is a journaled remote operation.

RV-02 regression coverage. Before this fix the production candidate call ran
outside :func:`acessilia_core.ports.remote_operation`: no ADR-0019 correlation
headers reached the wire, ``verify_authority`` (ADR-0041) was bypassed, and an
F9 automatic restart could never recover a retained candidate outcome -- it
suspended with ``ToolboxRecoveryRequired("unverified_correlation")`` instead.

The tests drive ``ToolboxManifestExtractor._fuse_dual_extractions`` with a
journal port double (the core suite cannot import the backend's
implementation, ADR-0016). Where the SDK's own routing
matters -- the ADR-0019 headers and the recovery GET -- the real
``ToolboxFusionCandidateClient`` runs against ``respx``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from core_config_support import core_config
from fusion_candidate_support import (
    PUBLISHED_DOCSTRUCT_VERSION,
    case as fixture_case,
    extraction_envelope,
    refuse_writes,
    result_for,
)
from operations_support import FakeOperations as _FakeOperations

from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_core.manifest.toolbox_fusion_candidate import (
    REVISION,
    SUPPORTED_DOCSTRUCT_VERSIONS,
    FusionCandidateBindingError,
)
from acessilia_core.manifest.toolbox_fusion_candidate_exchange import (
    FusionCandidateInvocation,
)
from acessilia_core.manifest.toolbox_fusion_candidate_provider import (
    _build_request as _production_request_for,
    acquire_fusion_candidate,
)
from acessilia_core.manifest.toolbox_fusion_candidate_records import (
    FusionEvidenceNotStored,
)
from acessilia_core.ports import operation_fingerprint
from acessilia_sdk.toolbox import PROVIDER_DEFAULTS, ToolboxTimeout
from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired, automatic_recovery

ITEM = fixture_case("dual-two-page-auto-pick")
BASE = "http://toolbox-render.test"
AUTHORITY = "store-fusion"
PROVIDER = PROVIDER_DEFAULTS["toolbox_fusion_candidate_provider"]
JOB = "job-1124"
OPERATION = "op-fusion-candidate"
CAPABILITY = "document.fusion.candidate"
ENDPOINT = f"{BASE}/v1/capabilities/{CAPABILITY}:execute"
RESULT = f"{BASE}/v1/operations/{OPERATION}/result"
#: Far past any budget a test sets, so only the deadline ends the wait.
HANG_SECONDS = 30


class FakeOperations(_FakeOperations):
    """The shared journal double, bound to this module's job and operation ids."""

    job_id = JOB
    operation_id = OPERATION


def _config(tmp_path: Path, *, verify_authority: bool):
    return core_config(
        fusion={
            "mode": "dual",
            "secondary_provider": "mineru",
            "apply_page_routes": False,
        },
        toolbox={"verify_authority": verify_authority},
        paths={"data_dir": tmp_path},
    )


def _invocation() -> FusionCandidateInvocation:
    return FusionCandidateInvocation(
        primary_res=extraction_envelope(ITEM, "primary"),
        secondary_res=extraction_envelope(ITEM, "secondary"),
        primary_provider="docling",
        secondary_provider="mineru",
    )


def _request() -> dict[str, Any]:
    return _production_request_for(_invocation())


def _envelope(docstruct: str = PUBLISHED_DOCSTRUCT_VERSION) -> dict[str, Any]:
    return {
        "status": "succeeded",
        "document": result_for(ITEM, request=_request(), docstruct=docstruct),
        "provenance": {"model_versions": {"composition": REVISION, "docstruct": docstruct}},
    }


def _expected_fingerprint() -> str:
    return operation_fingerprint(
        CAPABILITY,
        input_digest=_request()["context"]["input_digest"],
        use_remote_cache=False,
    )


def _run(
    tmp_path: Path, config, *, operations: FakeOperations
) -> dict[str, Any]:
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4 fusion candidate")
    return ToolboxManifestExtractor()._fuse_dual_extractions(
        extraction_envelope(ITEM, "primary"),
        extraction_envelope(ITEM, "secondary"),
        source_path=source,
        primary_provider="docling",
        secondary_provider="mineru",
        fusion_config=config.fusion,
        toolbox_config=config.toolbox,
        data_dir=tmp_path,
        operations=operations,
    )


def _forbid_local_fusion(monkeypatch) -> None:
    def forbidden(*_args, **_kwargs):
        pytest.fail("the local fusion ran even though the candidate seam owed a result")

    monkeypatch.setattr("docstruct.fusion.payload.fuse_extraction_payloads", forbidden)


def _retained_payload(docstruct: str = PUBLISHED_DOCSTRUCT_VERSION) -> dict[str, Any]:
    return {
        **_envelope(docstruct),
        "operation_id": OPERATION,
        "authority_id": AUTHORITY,
        "contract_version": "operations.v1-candidate",
        "capability": f"{CAPABILITY}@1",
        "capability_version": 1,
        "provider": PROVIDER,
        "task_id": JOB,
        "status": "succeeded",
    }


def test_normal_run_sends_correlation_headers_and_verifies_authority(
    tmp_path, respx_mock
):
    """Acceptance criteria 1 and 2: the production call is journaled, carries
    the ADR-0019 task/operation/attempt headers and the AR-02 verification."""
    operations = FakeOperations()
    respx_mock.get(f"{BASE}/v1/operations/authority").respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json={"authority_id": AUTHORITY}
    )
    execute = respx_mock.post(ENDPOINT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=_envelope()
    )

    result = _run(tmp_path, _config(tmp_path, verify_authority=True), operations=operations)

    assert result["fusion_candidate"]["status"] == "fused"
    [begin] = operations.begins
    assert begin == {
        "kind": "fusion_candidate",
        "authority": None,  # never journaled as pre-verified (AR-02)
        "capability": CAPABILITY,
        "request_fingerprint": _expected_fingerprint(),
        "verify_authority": True,
    }
    request = execute.calls.last.request
    assert request.headers[TASK_ID_HEADER] == JOB
    assert request.headers[OPERATION_ID_HEADER] == OPERATION
    assert request.headers[ATTEMPT_ID_HEADER]
    assert request.headers[EXPECTED_AUTHORITY_ID_HEADER] == AUTHORITY
    [submitted] = operations.submitted
    assert submitted["authority"] == AUTHORITY
    assert submitted["attempt_id"] == request.headers[ATTEMPT_ID_HEADER]
    assert operations.finished == [(OPERATION, "finished", True)]


def test_extract_wires_the_job_registry_into_the_candidate_call(tmp_path, respx_mock):
    """Acceptance criterion 1 through the public entry point: ``_extract_with``
    hands the job's registry to ``_apply_dual_extraction``, which passes it on
    to the candidate call, journaled like the primary and secondary."""
    operations = FakeOperations()
    config = _config(tmp_path, verify_authority=False)
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4 fusion candidate")

    def structure(request: httpx.Request) -> httpx.Response:
        side = "secondary" if b"mineru" in request.content else "primary"
        return httpx.Response(200, json=extraction_envelope(ITEM, side))

    respx_mock.post(
        f"{BASE}/v1/capabilities/document.structure.extract:execute"
    ).mock(side_effect=structure)
    candidate = respx_mock.post(ENDPOINT).respond(200, json=_envelope())

    extraction = ToolboxManifestExtractor().extract(
        source,
        fusion=config.fusion,
        toolbox=config.toolbox,
        paths=config.paths,
        operations=operations,
    )

    assert [begin["kind"] for begin in operations.begins] == [
        "primary",
        "secondary",
        "fusion_candidate",
    ]
    assert operations.begins[-1]["capability"] == CAPABILITY
    assert candidate.call_count == 1
    assert extraction.document["fusion_candidate"]["status"] == "fused"


def test_fingerprint_is_deterministic_across_runs(tmp_path, respx_mock):
    """The journal identity of a retry or a resumed job is re-derived from the
    request's own content, so it can only reuse the original row."""
    respx_mock.post(ENDPOINT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=_envelope()
    )
    config = _config(tmp_path, verify_authority=False)
    first, second = FakeOperations(), FakeOperations()

    _run(tmp_path, config, operations=first)
    _run(tmp_path, config, operations=second)

    assert first.begins[0]["request_fingerprint"] == second.begins[0]["request_fingerprint"]
    assert first.begins[0]["request_fingerprint"] == _expected_fingerprint()
    # The journal supports verification, so the caller's endpoint guess is
    # never journaled as a pre-verified identity (AR-02) -- the extraction
    # calls behave the same way.
    assert first.begins[0]["authority"] is None
    assert first.begins[0]["verify_authority"] is False


@pytest.mark.parametrize("docstruct", SUPPORTED_DOCSTRUCT_VERSIONS)
def test_automatic_recovery_retrieves_the_retained_candidate_without_execution(
    tmp_path, respx_mock, monkeypatch, docstruct
):
    """Acceptance criterion 3, success: a journaled slot with a retained
    Toolbox result recovers through GET, with zero execution POSTs."""
    _forbid_local_fusion(monkeypatch)
    operations = FakeOperations(authority=AUTHORITY, verify_authority=True)
    read = respx_mock.get(RESULT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=_retained_payload(docstruct)
    )
    execute = respx_mock.post(ENDPOINT)

    with automatic_recovery():
        result = _run(tmp_path, _config(tmp_path, verify_authority=True), operations=operations)

    assert execute.call_count == 0
    assert read.call_count == 1
    assert read.calls.last.request.headers[TASK_ID_HEADER] == JOB
    assert read.calls.last.request.headers[OPERATION_ID_HEADER] == OPERATION
    assert read.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == AUTHORITY
    assert result["fusion_candidate"]["status"] == "fused"
    # The producer's version is kept, and the journal identity does not depend on it.
    assert result["fusion_candidate"]["binding"]["versions"]["docstruct"] == docstruct
    assert operations.begins[0]["request_fingerprint"] == _expected_fingerprint()


@pytest.mark.parametrize("refused", ["candidate-", "inputs-"])
def test_a_run_whose_record_was_not_written_recovers_the_same_operation(
    tmp_path, respx_mock, monkeypatch, refused
):
    """The answer arrived and only its local record failed (#1254): the journal
    row is finished, so the recovery reads the same operation back, with no new
    admission, and keeps the candidate's fingerprints and producer version."""
    config = _config(tmp_path, verify_authority=True)
    respx_mock.get(f"{BASE}/v1/operations/authority").respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json={"authority_id": AUTHORITY}
    )
    execute = respx_mock.post(ENDPOINT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=_envelope("0.6.3")
    )
    read = respx_mock.get(RESULT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=_retained_payload("0.6.3")
    )
    first = FakeOperations()
    with monkeypatch.context() as patch:
        refuse_writes(patch, refused)
        with pytest.raises(FusionEvidenceNotStored):
            _run(tmp_path, config, operations=first)
    assert first.finished == [(OPERATION, "finished", True)]

    recovered = FakeOperations(authority=AUTHORITY, verify_authority=True)
    with automatic_recovery():
        result = _run(tmp_path, config, operations=recovered)

    assert (execute.call_count, read.call_count) == (1, 1)
    assert (
        recovered.begins[0]["request_fingerprint"] == first.begins[0]["request_fingerprint"]
    )
    assert result["fusion_candidate"]["binding"] == _envelope("0.6.3")["document"]["binding"]
    assert Path(result["fusion_reuse"]["path"]).is_file()


@pytest.mark.parametrize(
    "reported",
    [{"docstruct": "0.6.3"}, {"docstruct": None}, {"composition": "fusion-candidate/1.0.0"}],
)
def test_an_answer_whose_provenance_disagrees_with_its_binding_is_refused(
    tmp_path, respx_mock, monkeypatch, reported
):
    """Both sides are valid alone; the refusal comes before anything is stored."""
    _forbid_local_fusion(monkeypatch)
    envelope = _envelope("0.6.4")
    envelope["provenance"]["model_versions"].update(reported)
    respx_mock.post(ENDPOINT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=envelope
    )

    with pytest.raises(FusionCandidateBindingError, match="disagrees with the answer"):
        _run(
            tmp_path, _config(tmp_path, verify_authority=False), operations=FakeOperations()
        )

    assert not (tmp_path / "artifacts").exists()


def test_an_answer_without_provenance_is_still_read(tmp_path, respx_mock):
    envelope = _envelope()
    del envelope["provenance"]
    respx_mock.post(ENDPOINT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=envelope
    )
    config = _config(tmp_path, verify_authority=False)

    result = _run(tmp_path, config, operations=FakeOperations())

    assert result["fusion_candidate"]["status"] == "fused"


def test_automatic_recovery_suspends_without_a_journaled_candidate(
    tmp_path, respx_mock, monkeypatch
):
    """Acceptance criterion 3, missing evidence: no row to recover means
    suspension, never a local fallback (F9, MG-07)."""
    _forbid_local_fusion(monkeypatch)
    execute = respx_mock.post(ENDPOINT)

    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired) as raised:
        _run(
            tmp_path,
            _config(tmp_path, verify_authority=True),
            operations=FakeOperations(journaled=False),
        )

    assert raised.value.reason == "journal_correlation_unavailable"
    assert execute.call_count == 0


@pytest.mark.parametrize(
    ("status", "headers", "payload", "reason"),
    [
        (404, {AUTHORITY_ID_HEADER: AUTHORITY}, None, "result_unavailable"),
        (410, {AUTHORITY_ID_HEADER: AUTHORITY}, None, "result_unavailable"),
        # A confirmed, positively different identity is never silently bound.
        (200, {AUTHORITY_ID_HEADER: "replacement"}, None, "unconfirmed_result"),
        # A retained payload that does not bind this operation is inconclusive.
        (200, {AUTHORITY_ID_HEADER: AUTHORITY}, {"operation_id": "another"}, "invalid_result"),
    ],
    ids=["expired", "pruned", "authority_changed", "invalid_result"],
)
def test_automatic_recovery_suspends_when_evidence_is_unusable(
    tmp_path, respx_mock, monkeypatch, status, headers, payload, reason
):
    """Acceptance criterion 3, expired/unverifiable evidence: suspension
    without a new admission and without a local fallback."""
    _forbid_local_fusion(monkeypatch)
    operations = FakeOperations(authority=AUTHORITY, verify_authority=True)
    body = _retained_payload() if payload is None else {**_retained_payload(), **payload}
    read = respx_mock.get(RESULT).respond(status, headers=headers, json=body)
    execute = respx_mock.post(ENDPOINT)

    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired) as raised:
        _run(tmp_path, _config(tmp_path, verify_authority=True), operations=operations)

    assert raised.value.reason == reason
    assert read.call_count == 1
    assert execute.call_count == 0


def _acquire(tmp_path: Path, *, budget: float, operations: FakeOperations):
    config = _config(tmp_path, verify_authority=False)
    invocation = _invocation()
    return asyncio.run(
        acquire_fusion_candidate(
            None,
            invocation.primary_res,
            invocation.secondary_res,
            invocation.primary_provider,
            invocation.secondary_provider,
            config.toolbox,
            budget=budget,
            operations=operations,
        )
    )


def test_a_candidate_timeout_after_submission_leaves_the_row_unresolved(
    tmp_path, respx_mock
):
    """#1123 with #1124: the deadline interrupts a submitted candidate call.

    The Toolbox may still commit the admission, so the journal keeps the
    identity as ``unresolved`` for F9 recovery instead of ``finished`` or a
    released reservation, and the timeout stays terminal (no local fusion).
    """
    operations = FakeOperations()
    sent: list[httpx.Request] = []

    async def hang(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        await asyncio.sleep(HANG_SECONDS)
        return httpx.Response(200, json=_envelope())

    respx_mock.post(ENDPOINT).mock(side_effect=hang)

    with pytest.raises(ToolboxTimeout):
        _acquire(tmp_path, budget=0.5, operations=operations)

    # The request reached the wire (respx counts a call only once it answers).
    assert len(sent) == 1
    assert [begin["kind"] for begin in operations.begins] == ["fusion_candidate"]
    assert len(operations.submitted) == 1
    assert operations.finished == [(OPERATION, "unresolved", True)]


def test_a_spent_budget_fails_the_candidate_before_any_admission(tmp_path, respx_mock):
    """#1123: no time left when the candidate starts is a ``ToolboxTimeout``
    at once -- no journal row is reserved and no request reaches the wire."""
    operations = FakeOperations()
    execute = respx_mock.post(ENDPOINT)

    with pytest.raises(ToolboxTimeout):
        _acquire(tmp_path, budget=0.0, operations=operations)

    assert execute.call_count == 0
    assert operations.begins == []
    assert operations.finished == []
