"""#1124: the ``document.fusion.candidate@1`` call is a journaled remote operation.

RV-02 regression coverage. Before this fix the production candidate call ran
outside :func:`acessilia_core.ports.remote_operation`: no ADR-0019 correlation
headers reached the wire, ``verify_authority`` (ADR-0041) was bypassed, and an
F9 automatic restart could never recover a retained candidate outcome -- it
suspended with ``ToolboxRecoveryRequired("unverified_correlation")`` instead.

The tests drive ``ToolboxManifestExtractor._fuse_dual_extractions`` with
``candidate_enabled=True`` and a journal port double (the core suite cannot
import the backend's implementation, ADR-0016). Where the SDK's own routing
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
    case as fixture_case,
    extraction_envelope,
    result_for,
)

from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_core.manifest.toolbox_fusion_candidate_provider import (
    _build_request as _production_request_for,
    acquire_fusion_candidate,
)
from acessilia_core.pipeline import fusion as fusion_module
from acessilia_core.pipeline.fusion import FusionCandidateInvocation
from acessilia_core.ports import operation_fingerprint
from acessilia_sdk.toolbox import PROVIDER_DEFAULTS, ToolboxTimeout
from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
)
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    automatic_recovery,
    is_automatic_recovery,
)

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


class FakeOperations:
    """The journal port, reduced to what ``remote_operation`` uses (ADR-0019).

    ``journaled=False`` models a resumed job whose original run never
    reserved the candidate slot: the real registry refuses to create a new
    identity under automatic recovery, so ``begin`` suspends.
    """

    job_id = JOB

    def __init__(
        self,
        *,
        authority: str | None = None,
        journaled: bool = True,
        verify_authority: bool = False,
    ) -> None:
        self.authority = authority
        self.journaled = journaled
        self.verify_authority = verify_authority
        self.begins: list[dict[str, Any]] = []
        self.submitted: list[dict[str, Any]] = []
        self.finished: list[tuple[str, str, bool]] = []

    def begin(
        self,
        kind: Any,
        *,
        authority: str | None = None,
        capability: str | None = None,
        request_fingerprint: str | None = None,
        verify_authority: bool = False,
    ) -> str:
        if is_automatic_recovery() and not self.journaled:
            raise ToolboxRecoveryRequired("journal_correlation_unavailable")
        self.begins.append({
            "kind": str(kind),
            "authority": authority,
            "capability": capability,
            "request_fingerprint": request_fingerprint,
            "verify_authority": verify_authority,
        })
        return OPERATION

    def mark_submitted(
        self,
        kind: Any,
        operation_id: str,
        *,
        attempt_id: str | None = None,
        authority: str | None = None,
    ) -> None:
        self.submitted.append({
            "kind": str(kind),
            "operation_id": operation_id,
            "attempt_id": attempt_id,
            "authority": authority,
        })

    def finish(
        self, operation_id: str, *, state: str = "finished", persist: bool = True
    ) -> None:
        self.finished.append((operation_id, state, persist))

    def authority_for(self, operation_id: str) -> str | None:
        return self.authority

    def requires_verification(self, operation_id: str | None = None) -> bool:
        return self.verify_authority


def _config(tmp_path: Path, *, verify_authority: bool):
    return core_config(
        fusion={
            "mode": "dual",
            "secondary_provider": "mineru",
            "apply_page_routes": False,
            "candidate_enabled": True,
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


def _envelope() -> dict[str, Any]:
    return {
        "status": "succeeded",
        "document": result_for(ITEM, request=_request()),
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

    monkeypatch.setattr(fusion_module, "fuse_extraction_payloads", forbidden)


def _retained_payload() -> dict[str, Any]:
    return {
        **_envelope(),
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


def test_automatic_recovery_retrieves_the_retained_candidate_without_execution(
    tmp_path, respx_mock, monkeypatch
):
    """Acceptance criterion 3, success: a journaled slot with a retained
    Toolbox result recovers through GET, with zero execution POSTs."""
    _forbid_local_fusion(monkeypatch)
    operations = FakeOperations(authority=AUTHORITY, verify_authority=True)
    read = respx_mock.get(RESULT).respond(
        200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=_retained_payload()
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
            config.fusion,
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
