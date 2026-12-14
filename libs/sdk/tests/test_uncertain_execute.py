"""D4 (#1199): an uncertain ``:execute`` is reconciled, never blindly resent.

The maintainer decision recorded in #1068 says: after an uncertain answer to
``:execute`` the SDK must not resend without an authoritative
``GET /v1/operations/{id}`` at the original authority; a resend keeps the
``operation_id`` and uses a new ``attempt_id``; failover happens only before
dispatch; and an inconclusive lookup exposes an uncertain outcome for the Core
to replan, without executing anything again.

These tests reuse the interoperable ``uncertain_admission`` fixture for the
identity and for the recorded 503 answers (with and without the pre-admission
marker), plus the ``success`` fixture's authoritative status/result payloads.
"""

from __future__ import annotations

import json

import httpx
import pytest
import respx
from durable_fixtures import load_fixture

from acessilia_sdk.toolbox import ToolboxCapabilityClient, ToolboxEndpoint
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxOperationFailed,
    ToolboxProviderOutputInvalid,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
    capability_identity,
    operation_context,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

PRIMARY = "http://uncertain-a.test"
SECONDARY = "http://uncertain-b.test"
AUTH = "auth-toolbox-primary-01"
SECONDARY_AUTH = "auth-toolbox-secondary-02"
EXECUTE = "/v1/capabilities/document.ocr:execute"
PROVIDER = "docling-ocr"
SUCCEEDED = {"status": "succeeded", "document": {}}

_UNCERTAIN = load_fixture("uncertain_admission")
_IDENTITY = _UNCERTAIN["identity"]
OP, TASK = _IDENTITY["operation_id"], _IDENTITY["task_id"]
STATUS = f"/v1/operations/{OP}"
RESULT = f"{STATUS}/result"
#: The recorded 503 without the marker (may hide an admitted operation).
UNMARKED_503 = _UNCERTAIN["exchanges"][1]["response"]
#: The recorded 503 with ``admission_committed=false``/``pre_admission``.
PRE_ADMISSION_503 = _UNCERTAIN["exchanges"][2]["response"]
_SUCCESS = load_fixture("success")["exchanges"]
# The recorded operation belongs to math.recognize@2; this suite executes
# document.ocr@1, so every field the SDK correlates is aligned with the call.
#: The Toolbox status projection sends the bare capability id beside
#: ``capability_version``; the retained result sends ``id@version`` (RV-04).
STATUS_FINISHED = {
    **_SUCCESS[1]["response"]["json"],
    "capability": "document.ocr",
    "capability_version": 1,
    "provider": PROVIDER,
}
RESULT_SUCCEEDED = {
    **_SUCCESS[2]["response"]["json"],
    "capability": "document.ocr@1",
    "capability_version": 1,
    "provider": PROVIDER,
}


class _OcrClient(ToolboxCapabilityClient):
    provider_key = "toolbox_ocr_provider"


def _answer(recorded: dict) -> httpx.Response:
    return httpx.Response(
        recorded["status"], json=recorded["json"], headers=recorded["headers"]
    )


def _endpoints(*, secondary: bool = False) -> tuple[ToolboxEndpoint, ...]:
    endpoints = [ToolboxEndpoint(PRIMARY, authority_id=AUTH)]
    if secondary:
        endpoints.append(ToolboxEndpoint(SECONDARY, authority_id=SECONDARY_AUTH))
    return tuple(endpoints)


def _client(
    *, secondary: bool = False, retries: int = 2, reconcile: bool = False
) -> _OcrClient:
    return _OcrClient(
        endpoints=_endpoints(secondary=secondary),
        retries=retries,
        reconcile_uncertain=reconcile,
    )


def _publish(router: respx.MockRouter, base_url: str) -> None:
    router.get(f"{base_url}/v1/capabilities").mock(
        return_value=httpx.Response(200, json=[{"id": "document.ocr", "version": 1}])
    )
    router.get(f"{base_url}/v1/providers").mock(
        return_value=httpx.Response(
            200, json=[{"id": PROVIDER, "capabilities": ["document.ocr"]}]
        )
    )


async def _run(client: _OcrClient, **kwargs) -> dict:
    return await client._execute("document.ocr", provider=PROVIDER, artifact_id="a1", **kwargs)


def _context(**kwargs):
    return operation_context(TASK, OP, authority_id=AUTH, **kwargs)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(lambda: _answer(UNMARKED_503), id="503-without-marker"),
        pytest.param(lambda: httpx.Response(502, text="Bad Gateway"), id="502"),
        pytest.param(lambda: httpx.Response(504, json={"detail": "slow"}), id="504"),
        pytest.param(lambda: httpx.ReadTimeout("lost response"), id="transport-after-send"),
    ],
)
async def test_an_uncertain_execute_is_reconciled_and_never_resent(failure) -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            effect = failure()
            execute = router.post(PRIMARY + EXECUTE).mock(
                side_effect=effect if isinstance(effect, Exception) else None,
                return_value=None if isinstance(effect, Exception) else effect,
            )
            lookup = router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    503, json={"code": "operation_authority_unavailable"}
                )
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
        assert execute.call_count == 1 and lookup.call_count == 1
        sent = execute.calls.last.request
        read = lookup.calls.last.request
        assert sent.headers[OPERATION_ID_HEADER] == read.headers[OPERATION_ID_HEADER] == OP
        assert sent.headers[TASK_ID_HEADER] == read.headers[TASK_ID_HEADER] == TASK
        assert sent.headers[ATTEMPT_ID_HEADER] != read.headers[ATTEMPT_ID_HEADER]
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_conclusive_success_recovers_the_result_without_resending() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=_answer(UNMARKED_503)
            )
            lookup = router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    200, json=STATUS_FINISHED, headers={"X-Acessilia-Authority-Id": AUTH}
                )
            )
            result = router.get(PRIMARY + RESULT).mock(
                return_value=httpx.Response(
                    200, json=RESULT_SUCCEEDED, headers={"X-Acessilia-Authority-Id": AUTH}
                )
            )
            with _context():
                assert await _run(client) == RESULT_SUCCEEDED
        assert (execute.call_count, lookup.call_count, result.call_count) == (1, 1, 1)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_conclusive_failure_propagates_its_terminal_error() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock(assert_all_called=False) as router:
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(502, text="Bad Gateway")
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    200,
                    headers={"X-Acessilia-Authority-Id": AUTH},
                    json={
                        "contract_version": "operations.v1-candidate",
                        "authority_id": AUTH,
                        "operation_id": OP,
                        "capability": "document.ocr@1",
                        "capability_version": 1,
                        "provider": PROVIDER,
                        "state": "failed",
                        "terminal": True,
                        "error": {"code": "provider_timeout", "message": "timed out"},
                    },
                )
            )
            result = router.get(PRIMARY + RESULT)
            with _context(), pytest.raises(ToolboxOperationFailed) as raised:
                await _run(client)
        assert raised.value.code == "provider_timeout"
        assert execute.call_count == 1 and not result.called
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_an_authoritative_not_found_is_not_absence() -> None:
    """ADR-0044 8.1: an empty snapshot while the original submit may commit."""
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    404, json={"code": "operation_not_found", "message": "unknown"}
                )
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
        assert execute.call_count == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_an_inconclusive_lookup_exposes_the_uncertain_outcome() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            execute = router.post(PRIMARY + EXECUTE).mock(
                side_effect=httpx.ReadTimeout("lost response")
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    503, json={"code": "operation_authority_unavailable"}
                )
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired) as raised:
                await _run(client)
        assert execute.call_count == 1
        assert raised.value.reason == "uncertain_outcome"
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_no_failover_after_dispatch() -> None:
    client = _client(secondary=True, reconcile=True)
    try:
        with respx.mock(assert_all_called=False) as router:
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=_answer(UNMARKED_503)
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    503, json={"code": "operation_authority_unavailable"}
                )
            )
            _publish(router, SECONDARY)
            secondary = router.post(SECONDARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
        assert execute.call_count == 1 and not secondary.called
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_failover_before_dispatch_is_still_allowed() -> None:
    client = _client(secondary=True, retries=0)
    try:
        with respx.mock() as router:
            primary = router.post(PRIMARY + EXECUTE).mock(
                side_effect=httpx.ConnectError("refused")
            )
            _publish(router, SECONDARY)
            secondary = router.post(SECONDARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            # No pinned operation authority: before dispatch the next
            # independent deployment is still a legitimate route.
            assert await _run(client) == SUCCEEDED
        assert primary.call_count == 1 and secondary.call_count == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_the_pre_admission_marker_keeps_the_bounded_retry() -> None:
    """A marker-proven refusal is the one 503 that stays transient (ADR-0044 6.1)."""
    client = _client(retries=1)
    try:
        with respx.mock() as router:
            execute = router.post(PRIMARY + EXECUTE).mock(
                side_effect=[_answer(PRE_ADMISSION_503), httpx.Response(200, json=SUCCEEDED)]
            )
            with _context():
                assert await _run(client) == SUCCEEDED
        assert execute.call_count == 2
        attempts = [
            call.request.headers[ATTEMPT_ID_HEADER] for call in execute.calls
        ]
        assert attempts[0] != attempts[1]
        assert {call.request.headers[OPERATION_ID_HEADER] for call in execute.calls} == {OP}
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_without_an_identity_the_uncertain_error_is_kept() -> None:
    """Nothing to reconcile: the original evidence is raised, never a resend."""
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            with pytest.raises(ToolboxTimeout):
                await _run(client)
        assert execute.call_count == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_lookup_transport_failure_is_inconclusive() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(side_effect=httpx.ConnectError("refused"))
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_an_unparseable_lookup_body_is_inconclusive() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(200, text="not json")
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"operation_id": "other"}, id="operation-id-mismatch"),
        pytest.param({"authority_id": "other"}, id="authority-id-mismatch"),
        pytest.param({"terminal": "yes"}, id="unknown-state"),
        pytest.param({"state": []}, id="unhashable-state"),
        pytest.param({"capability": "math.recognize@2"}, id="capability-mismatch"),
        pytest.param({"capability": "document.ocr@2"}, id="embedded-version-mismatch"),
        pytest.param({"capability_version": 2}, id="capability-version-mismatch"),
        pytest.param(
            {"contract_version": "operations.v0-candidate"},
            id="contract-version-mismatch",
        ),
        pytest.param({"task_id": "another-task"}, id="task-id-mismatch"),
    ],
)
async def test_a_lookup_body_that_cannot_be_trusted_is_inconclusive(overrides) -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    200,
                    json={**STATUS_FINISHED, **overrides},
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_an_unconfirmed_lookup_authority_is_inconclusive() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            router.get(PRIMARY + "/v1/operations/authority").mock(
                return_value=httpx.Response(
                    200,
                    json={"authority_id": AUTH},
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(200, json=STATUS_FINISHED)
            )
            with _context(verify_authority=True), pytest.raises(
                ToolboxRecoveryRequired
            ):
                await _run(client)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_non_terminal_lookup_is_inconclusive() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    200,
                    json={**STATUS_FINISHED, "state": "running", "terminal": False},
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_cancelled_operation_stays_terminal() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    200,
                    json={**STATUS_FINISHED, "state": "cancelled"},
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            with _context(), pytest.raises(ToolboxOperationCancelled):
                await _run(client)
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("operation_cancelled", ToolboxOperationCancelled),
        ("provider_output_invalid", ToolboxProviderOutputInvalid),
        ("operation_wait_timeout", ToolboxOperationFailed),
        ("provider_unavailable", ToolboxOperationFailed),
        ("unexpected_code", ToolboxOperationFailed),
    ],
)
async def test_a_confirmed_failure_maps_every_terminal_code(code, error) -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        **STATUS_FINISHED,
                        "state": "failed",
                        "error": {"code": code, "message": "terminal"},
                    },
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            with _context(), pytest.raises(error):
                await _run(client)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_retained_result_that_did_not_succeed_is_inconclusive() -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    200,
                    json=STATUS_FINISHED,
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            router.get(PRIMARY + RESULT).mock(
                return_value=httpx.Response(
                    200,
                    json={**RESULT_SUCCEEDED, "status": "failed"},
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"capability_version": 999}, id="capability-version"),
        pytest.param({"provider": "another-provider"}, id="provider"),
        pytest.param({"capability": "math.recognize@2"}, id="capability"),
        pytest.param({"capability": "document.ocr@2"}, id="embedded-version"),
        pytest.param(
            {"contract_version": "operations.v0-candidate"},
            id="contract-version",
        ),
        pytest.param({"task_id": "another-task"}, id="task-id"),
    ],
)
async def test_a_retained_result_from_another_contract_is_inconclusive(
    overrides,
) -> None:
    client = _client(reconcile=True)
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            router.get(PRIMARY + STATUS).mock(
                return_value=httpx.Response(
                    200,
                    json=STATUS_FINISHED,
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            router.get(PRIMARY + RESULT).mock(
                return_value=httpx.Response(
                    200,
                    json={**RESULT_SUCCEEDED, **overrides},
                    headers={"X-Acessilia-Authority-Id": AUTH},
                )
            )
            with _context(), pytest.raises(ToolboxRecoveryRequired):
                await _run(client)
    finally:
        await client.close()


def test_the_recorded_status_and_result_reconstruct_one_lossless_identity() -> None:
    """RV-04: the wire shapes differ, the identity they carry does not."""
    status = dict(_SUCCESS[1]["response"]["json"])
    result = {**_SUCCESS[2]["response"]["json"], "capability": "math.recognize@2"}
    before = json.dumps({"status": status, "result": result}, sort_keys=True)
    assert capability_identity(status) == capability_identity(result) == "math.recognize@2"
    # Reconstructing the identity reads the payload without rewriting it:
    # wire -> dict -> wire stays byte-identical.
    assert json.dumps({"status": status, "result": result}, sort_keys=True) == before
