"""SDK-02 (#639): the durable lifecycle client over HTTP, fail-closed on uncertainty.

Wire shapes follow the ADR-0044 candidate ``operations.v1-candidate`` profile
(non-normative copies under ``docs/adr/candidate/package``). These tests use a
mocked HTTP transport; real-Toolbox interoperability is a separate qualification
step that depends on the published Toolbox revision (#322).
"""

from __future__ import annotations

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import parse_endpoints
from acessilia_sdk.toolbox.clients import ToolboxDurableClient
from acessilia_sdk.toolbox.clients.durable import DurableOutcome, DurableResult
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityUnconfirmed,
    ToolboxContractViolation,
    ToolboxError,
    ToolboxProviderUnavailable,
)

PRIMARY = "http://durable-a.test"
SECONDARY = "http://durable-b.test"
AUTH = "auth-toolbox-primary-01"
OP, TASK = "op-math-001", "job-001"
SUBMIT = "/v1/capabilities/math.recognize:submit"
STATUS = f"/v1/operations/{OP}"
ARTIFACT = "sha256:" + "1" * 64
H = {"X-Acessilia-Authority-Id": AUTH}


def _status(state: str = "queued", **extra) -> dict:
    body = {
        "contract_version": "operations.v1-candidate", "authority_id": AUTH,
        "operation_id": OP, "capability": "math.recognize", "capability_version": 2,
        "provider": "formula-recognizer", "state": state,
        "terminal": state in {"finished", "failed", "cancelled"},
        "cancel_requested": False, "result_availability": "pending",
        "admitted_at": "2026-12-13T00:00:00Z", "attempt": {}, "retention": {},
    }
    body.update(extra)
    return body


def _client(*, secondary: bool = False, **kwargs) -> ToolboxDurableClient:
    spec = f"{PRIMARY}, {SECONDARY}" if secondary else PRIMARY
    return ToolboxDurableClient(endpoints=parse_endpoints(spec), **kwargs)


class _Journal:
    def __init__(self, fail: bool = False) -> None:
        self.rows: list[tuple[str, str, str]] = []
        self.fail = fail

    def __call__(self, task_id: str, operation_id: str, authority: str) -> None:
        if self.fail:
            raise RuntimeError("journal down")
        self.rows.append((task_id, operation_id, authority))


async def _submit(client, journal, **kwargs) -> DurableOutcome:
    return await client.submit(
        "math.recognize", task_id=TASK, operation_id=OP, artifact_id=ARTIFACT,
        expected_authority_id=AUTH, before_submit=journal, provider="formula-recognizer",
        **kwargs,
    )


@pytest.mark.asyncio
@respx.mock
async def test_admission_is_journaled_before_the_request_and_carries_identity() -> None:
    route = respx.post(PRIMARY + SUBMIT).mock(
        return_value=httpx.Response(202, json=_status(deduplicated=False, poll_after_ms=1000), headers=H)
    )
    journal = _Journal()
    outcome = await _submit(_client(), journal)
    assert outcome.disposition == "admitted" and outcome.state == "queued"
    assert journal.rows == [(TASK, OP, AUTH)]
    sent = route.calls.last.request
    assert sent.headers["X-Acessilia-Operation-Id"] == OP
    assert sent.headers["X-Acessilia-Task-Id"] == TASK
    assert sent.headers["X-Acessilia-Expected-Authority-Id"] == AUTH
    assert sent.headers["X-Acessilia-Operations-Profile"] == "operations.v1-candidate"
    assert sent.headers["X-Acessilia-Attempt-Id"]


@pytest.mark.asyncio
@respx.mock
async def test_a_journal_failure_sends_nothing() -> None:
    route = respx.post(PRIMARY + SUBMIT).mock(return_value=httpx.Response(202, json=_status(), headers=H))
    with pytest.raises(RuntimeError, match="journal down"):
        await _submit(_client(), _Journal(fail=True))
    assert route.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("authority", ["", None, "unknown", "UNKNOWN"])
async def test_submit_requires_a_confirmed_authority(authority) -> None:
    journal = _Journal()
    with pytest.raises(ValueError):
        await _client().submit(
            "math.recognize", task_id=TASK, operation_id=OP, artifact_id=ARTIFACT,
            expected_authority_id=authority, before_submit=journal,
        )
    assert journal.rows == []


@pytest.mark.asyncio
@respx.mock
async def test_identical_replay_is_observed_not_reexecuted() -> None:
    respx.post(PRIMARY + SUBMIT).mock(
        return_value=httpx.Response(200, json=_status("finished", deduplicated=True), headers=H)
    )
    outcome = await _submit(_client(), _Journal())
    assert (outcome.disposition, outcome.deduplicated, outcome.terminal) == ("replayed", True, True)


@pytest.mark.asyncio
@respx.mock
async def test_conflict_leaves_the_original_untouched() -> None:
    route = respx.post(PRIMARY + SUBMIT).mock(
        return_value=httpx.Response(
            409, json={"code": "operation_conflict", "message": "no"}, headers=H
        )
    )
    outcome = await _submit(_client(), _Journal())
    assert (outcome.disposition, outcome.code) == ("conflict", "operation_conflict")
    assert route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_authority_mismatch_naming_our_own_authority_fails_closed() -> None:
    route = respx.post(PRIMARY + SUBMIT).mock(
        return_value=httpx.Response(
            409, json={"code": "authority_mismatch", "message": "no"}, headers=H
        )
    )
    outcome = await _submit(_client(), _Journal())
    assert outcome.unresolved and outcome.code == "authority_mismatch"
    assert outcome.http_status == 409 and outcome.operation_id == OP
    assert route.call_count == 1


@pytest.mark.asyncio
@respx.mock
async def test_pre_admission_refusal_proves_only_this_attempt() -> None:
    respx.post(PRIMARY + SUBMIT).mock(
        return_value=httpx.Response(
            503, headers=H,
            json={"code": "operation_authority_unavailable", "message": "full",
                  "details": {"admission_committed": False, "refusal_stage": "pre_admission"}},
        )
    )
    outcome = await _submit(_client(), _Journal())
    assert outcome.disposition == "attempt_refused" and not outcome.unresolved


@pytest.mark.asyncio
@respx.mock
async def test_a_503_without_pre_admission_proof_is_unresolved() -> None:
    respx.post(PRIMARY + SUBMIT).mock(
        return_value=httpx.Response(
            503, headers=H, json={"code": "operation_authority_unavailable", "message": "x"}
        )
    )
    assert (await _submit(_client(), _Journal())).unresolved


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize(
    "effect",
    [
        httpx.ReadTimeout("lost response"),
        httpx.ConnectError("down"),
        httpx.Response(500, json={"code": "internal_error", "message": "x"}, headers=H),
        httpx.Response(202, text="not json", headers=H),
        httpx.Response(202, json=_status(), headers={"X-Acessilia-Authority-Id": "auth-other"}),
        httpx.Response(202, json=_status(), headers={}),
        httpx.Response(202, json={**_status(), "operation_id": "op-other"}, headers=H),
        httpx.Response(202, json={**_status(), "contract_version": "legacy"}, headers=H),
        httpx.Response(202, json=_status("queued", terminal=True), headers=H),
    ],
)
async def test_uncertain_admission_is_unresolved_and_never_retried_or_failed_over(effect) -> None:
    primary = respx.post(PRIMARY + SUBMIT).mock(
        side_effect=effect if isinstance(effect, Exception) else None,
        return_value=None if isinstance(effect, Exception) else effect,
    )
    secondary = respx.post(SECONDARY + SUBMIT).mock(return_value=httpx.Response(202, json=_status(), headers=H))
    outcome = await _submit(_client(secondary=True, retries=3), _Journal())
    assert outcome.unresolved
    assert primary.call_count == 1 and secondary.call_count == 0


@pytest.mark.asyncio
@respx.mock
async def test_status_reports_the_authoritative_lifecycle() -> None:
    respx.get(PRIMARY + STATUS).mock(
        return_value=httpx.Response(200, json=_status("running", poll_after_ms=500), headers=H)
    )
    outcome = await _client().status(OP, task_id=TASK, expected_authority_id=AUTH)
    assert (outcome.disposition, outcome.state, outcome.poll_after_ms) == ("observed", "running", 500)


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("answer", [httpx.Response(404, json={"code": "operation_not_found", "message": "x"}, headers=H),
                                    httpx.Response(503, json={"code": "operation_authority_unavailable", "message": "x"})])
async def test_a_failed_lookup_is_inconclusive_never_absence(answer) -> None:
    respx.get(PRIMARY + STATUS).mock(return_value=answer)
    secondary = respx.get(SECONDARY + STATUS).mock(return_value=httpx.Response(200, json=_status(), headers=H))
    outcome = await _client(secondary=True).status(OP, task_id=TASK, expected_authority_id=AUTH)
    assert outcome.unresolved and secondary.call_count == 0


@pytest.mark.asyncio
@respx.mock
async def test_result_returns_the_retained_payload_after_response_loss() -> None:
    body = {
        "contract_version": "operations.v1-candidate", "authority_id": AUTH, "operation_id": OP,
        "status": "succeeded", "capability": "math.recognize", "capability_version": 2,
        "provider": "formula-recognizer", "artifacts": [], "document": {"latex": "x"},
        "provenance": {"provider": "formula-recognizer"}, "attempt": {}, "retention": {},
    }
    respx.get(PRIMARY + STATUS + "/result").mock(return_value=httpx.Response(200, json=body, headers=H))
    result = await _client().result(OP, task_id=TASK, expected_authority_id=AUTH)
    assert isinstance(result, DurableResult) and result.payload["document"] == {"latex": "x"}


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize(
    ("code", "http_status"),
    [("operation_cancelled", 409), ("operation_result_expired", 410), ("operation_not_ready", 409)],
)
async def test_result_refusals_keep_their_contract_code_and_do_not_authorize_reexecution(
    code: str, http_status: int
) -> None:
    respx.get(PRIMARY + STATUS + "/result").mock(
        return_value=httpx.Response(http_status, json={"code": code, "message": "x"}, headers=H)
    )
    outcome = await _client().result(OP, task_id=TASK, expected_authority_id=AUTH)
    assert isinstance(outcome, DurableOutcome) and outcome.code == code and outcome.unresolved


@pytest.mark.asyncio
@respx.mock
async def test_cancel_addresses_only_the_original_authority() -> None:
    respx.get(PRIMARY + "/v1/operations/authority").mock(
        return_value=httpx.Response(200, json={"authority_id": AUTH}, headers=H)
    )
    cancel = respx.post(PRIMARY + f"{STATUS}:cancel").mock(
        return_value=httpx.Response(
            200, headers=H,
            json={"contract_version": "operations.v1-candidate", "authority_id": AUTH,
                  "operation_id": OP, "state": "running", "cancel_requested": True,
                  "terminal": False, "physical_execution": "possibly_active"},
        )
    )
    other = respx.post(SECONDARY + f"{STATUS}:cancel").mock(return_value=httpx.Response(200, json={}))
    evidence = await _client(secondary=True).cancel_operation(
        OP, task_id=TASK, expected_authority_id=AUTH
    )
    assert evidence.cancel_requested and evidence.terminal is False
    assert cancel.call_count == 1 and other.call_count == 0


# -- whether the endpoint accepts submissions (#1068) -------------------------

AUTHORITY = "/v1/operations/authority"
MISSING_IDENTITY = {"code": "invalid_input", "message": "", "details": {"field": "operation_id"}}


@pytest.mark.asyncio
@respx.mock
async def test_submission_authority_admits_nothing_and_never_leaves_the_primary() -> None:
    respx.get(PRIMARY + AUTHORITY).respond(200, headers=H, json={"authority_id": AUTH})
    route = respx.post(PRIMARY + SUBMIT).respond(400, headers=H, json=MISSING_IDENTITY)
    assert await _client(secondary=True).submission_authority("math.recognize") == AUTH
    sent = route.calls.last.request
    assert "X-Acessilia-Operation-Id" not in sent.headers and "X-Acessilia-Task-Id" not in sent.headers
    assert sent.headers["X-Acessilia-Expected-Authority-Id"] == AUTH


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("answer", [
    httpx.Response(503, headers=H, json={"code": "operation_authority_unavailable"}),
    httpx.Response(404, headers=H, json={"detail": "Not Found"}),
    httpx.Response(400, headers=H, json={"code": "invalid_input", "details": {"field": "version"}}),
    httpx.Response(400, json=MISSING_IDENTITY),
    httpx.Response(400, headers={"X-Acessilia-Authority-Id": "another"}, json=MISSING_IDENTITY),
    httpx.Response(202, headers=H, json=_status()),
], ids=["disabled", "older-toolbox", "other-refusal", "no-authority", "other-authority", "admitted"])
async def test_submission_authority_refuses_any_other_answer(answer) -> None:
    respx.get(PRIMARY + AUTHORITY).respond(200, headers=H, json={"authority_id": AUTH})
    respx.post(PRIMARY + SUBMIT).mock(return_value=answer)
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        await _client().submission_authority("math.recognize")


@pytest.mark.asyncio
@respx.mock
async def test_submission_authority_without_a_durable_store_sends_no_submission() -> None:
    respx.get(PRIMARY + AUTHORITY).respond(503, json={"code": "operation_authority_unavailable"})
    route = respx.post(PRIMARY + SUBMIT)
    with pytest.raises(ToolboxAuthorityUnconfirmed):
        await _client().submission_authority("math.recognize")
    assert route.call_count == 0


# -- whether the endpoint serves the version with the provider (#1068) --------

CATALOGUE = "/v1/capabilities"
REGISTERED = ["docling-math", "pp-formulanet", "rapid-latex-ocr"]


def _published(version: int, bound: list[str], registered: list[str] = REGISTERED) -> dict:
    return {"id": "math.recognize", "version": version, "providers": registered,
            "declared_providers": bound}


async def _confirm(**kwargs) -> None:
    await _client(**kwargs).confirm_provider(
        "math.recognize", version=2, provider="pp-formulanet"
    )


@pytest.mark.asyncio
@respx.mock
async def test_confirm_provider_reads_only_the_primary_catalogue() -> None:
    route = respx.get(PRIMARY + CATALOGUE).respond(
        200, json=[_published(1, ["docling-math"]), _published(2, ["pp-formulanet"])]
    )
    await _confirm(secondary=True)
    assert route.call_count == 1 and len(respx.calls) == 1


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("entries", [
    [_published(1, REGISTERED), _published(2, ["rapid-latex-ocr"])],
    [_published(2, ["pp-formulanet"], ["rapid-latex-ocr"])],
    [_published(1, REGISTERED)],
    [{"id": "math.recognize", "version": 2}],
    [],
], ids=["bound-to-version-1", "not-registered", "no-version-2", "no-lists", "empty"])
async def test_confirm_provider_refuses_what_the_version_does_not_serve(entries) -> None:
    respx.get(PRIMARY + CATALOGUE).respond(200, json=entries)
    with pytest.raises(ToolboxProviderUnavailable, match="math.recognize@2"):
        await _confirm()


@pytest.mark.asyncio
@respx.mock
@pytest.mark.parametrize("answer, error", [
    (httpx.Response(200, json={}), ToolboxContractViolation),
    (httpx.Response(500, json={"code": "internal_error"}), ToolboxError),
], ids=["not-a-list", "unreadable"])
async def test_confirm_provider_fails_closed_without_a_catalogue(answer, error) -> None:
    respx.get(PRIMARY + CATALOGUE).mock(return_value=answer)
    with pytest.raises(error):
        await _confirm()
