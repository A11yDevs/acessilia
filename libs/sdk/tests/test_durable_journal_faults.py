"""SDK-01 (#639): a journal failure at the pre-attempt hook never reaches the wire.

The Core journal persists submission intent through ``on_before_attempt``. If
that persistence raises, the SDK must neither send the attempt nor retry it nor
fail over to another endpoint, and it must not allocate another identity.
These tests use only the SDK; the integrated journal faults live in
``tests/test_journal_fault_injection.py``.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import ToolboxCapabilityClient, parse_endpoints
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
    OperationAttemptInfo,
    operation_context,
)

PRIMARY = "http://journal-fault-a.test"
SECONDARY = "http://journal-fault-b.test"
EXECUTE = "/v1/capabilities/document.ocr:execute"
SUCCEEDED = {"status": "succeeded", "document": {}}


class _JournalDown(RuntimeError):
    """Stands in for the Core's fail-closed journal error."""


class _OcrClient(ToolboxCapabilityClient):
    provider_key = "toolbox_ocr_provider"


def _client(**kwargs) -> _OcrClient:
    return _OcrClient(endpoints=parse_endpoints(f"{PRIMARY}, {SECONDARY}"), **kwargs)


def _router() -> respx.MockRouter:
    router = respx.mock(assert_all_called=False)
    for base in (PRIMARY, SECONDARY):
        router.get(base + "/v1/operations/authority").respond(
            200, headers={AUTHORITY_ID_HEADER: base}, json={}
        )
    return router


@pytest.mark.asyncio
@pytest.mark.parametrize("retries", [0, 3])
async def test_a_failed_pre_attempt_persistence_sends_nothing_and_never_fails_over(retries):
    hook_calls: list[OperationAttemptInfo] = []

    def hook(info: OperationAttemptInfo) -> None:
        hook_calls.append(info)
        raise _JournalDown("journal write failed")

    client = _client(retries=retries)
    try:
        with _router() as router:
            primary = router.post(PRIMARY + EXECUTE).respond(200, json=SUCCEEDED)
            secondary = router.post(SECONDARY + EXECUTE).respond(200, json=SUCCEEDED)
            with pytest.raises(_JournalDown), operation_context(
                "task", "op-1", authority_id=PRIMARY, on_before_attempt=hook
            ):
                await client._execute("document.ocr", artifact_id="a1")
            assert primary.call_count == 0 and secondary.call_count == 0
    finally:
        await client.close()
    # Exactly one persistence attempt, for the original identity: no retry,
    # no replacement operation id.
    assert [info.operation_id for info in hook_calls] == ["op-1"]


@pytest.mark.asyncio
async def test_intent_is_persisted_before_every_attempt_under_the_same_identity():
    """The hook runs once per attempt, always before the request, same operation id."""
    order: list[str] = []

    def hook(info: OperationAttemptInfo) -> None:
        order.append(f"persist:{info.operation_id}:{info.attempt_id}")

    client = _client(retries=1)
    try:
        with _router() as router:
            # A connect error is provably pre-admission, so the bounded retry
            # still exercises a fresh attempt id under the same operation id.
            attempts = iter([httpx.ConnectError("refused"), httpx.Response(200, json=SUCCEEDED)])

            def execute(request: httpx.Request) -> httpx.Response:
                order.append(f"send:{request.headers[OPERATION_ID_HEADER]}")
                outcome = next(attempts)
                if isinstance(outcome, Exception):
                    raise outcome
                return outcome

            router.post(PRIMARY + EXECUTE).mock(side_effect=execute)
            with operation_context("task", "op-2", authority_id=PRIMARY, on_before_attempt=hook):
                await client._execute("document.ocr", artifact_id="a1")
    finally:
        await client.close()
    kinds = [item.split(":")[0] for item in order]
    assert kinds == ["persist", "send", "persist", "send"]
    assert {item.split(":")[1] for item in order} == {"op-2"}
    assert order[0] != order[2]  # a new attempt id, never a new operation id
