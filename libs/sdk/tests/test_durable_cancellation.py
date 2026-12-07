"""RV-07: cancellation belongs to a store, never to an interchangeable build/ID."""

from contextlib import asynccontextmanager

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import ToolboxOperationClient
from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
)

A, B = "http://cancel-a.test", "http://cancel-b.test"


@asynccontextmanager
async def client_for(**kwargs):
    client = ToolboxOperationClient(**kwargs)
    try:
        yield client
    finally:
        await client.close()


def response(state="cancelled", *, authority="store-a", task_header=None, **fields):
    return httpx.Response(
        200, headers={AUTHORITY_ID_HEADER: authority, **(
            {TASK_ID_HEADER: task_header} if task_header is not None else {}
        )},
        json={
            "contract_version": "operations.v1-candidate",
            "operation_id": "op-1", "authority_id": authority,
            "state": state, "cancel_requested": state != "finished",
            "terminal": state in {"finished", "failed", "cancelled"},
            "physical_execution": "drained", **fields,
        },
    )


def discover(router, url, authority):
    return router.get(f"{url}/v1/operations/authority").respond(
        200, headers={AUTHORITY_ID_HEADER: authority},
        json={"authority_id": authority, "version": "same-build", "git_commit": "same-commit"},
    )


async def cancel(client, **kwargs):
    return await client.cancel(
        "op-1", task_id="task-1", expected_authority_id="store-a",
        verify_authority=True, **kwargs,
    )


@pytest.mark.asyncio
async def test_locates_original_authority_by_reads_without_cancelling_independent_b():
    with respx.mock(assert_all_called=False) as router:
        discover(router, B, "store-b")
        discover(router, A, "store-a")
        mutations = {"store-a": False, "store-b": False}

        def mutate(request):
            mutations["store-a"] = True
            return response()

        route_a = router.post(f"{A}/v1/operations/op-1:cancel").mock(side_effect=mutate)
        route_b = router.post(f"{B}/v1/operations/op-1:cancel").mock(return_value=response(authority="store-b"))
        async with client_for(endpoints=[B, A]) as client:
            result = await cancel(client)
        assert result.state == "cancelled"
        assert mutations == {"store-a": True, "store-b": False}
        assert route_a.called and not route_b.called
        requests = [call.request for call in router.calls]
        attempts = [req.headers[ATTEMPT_ID_HEADER] for req in requests]
        assert len(set(attempts)) == len(requests)
        for req in requests:
            assert req.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-a"
            assert req.headers[TASK_ID_HEADER] == "task-1"
            assert req.headers[OPERATION_ID_HEADER] == "op-1"


@pytest.mark.asyncio
async def test_substitution_after_discovery_is_refused_before_server_mutation_without_fallback():
    with respx.mock(assert_all_called=False) as router:
        discover(router, A, "store-a")
        changed = []

        def server_guard(request):
            # The serialized Toolbox dependency must do this before request_cancel.
            if request.headers[EXPECTED_AUTHORITY_ID_HEADER] != "store-b":
                return httpx.Response(409, headers={AUTHORITY_ID_HEADER: "store-b"}, json={"code": "authority_mismatch"})
            changed.append(True)
            return response(authority="store-b")

        route = router.post(f"{A}/v1/operations/op-1:cancel").mock(side_effect=server_guard)
        async with client_for(endpoints=[A, B]) as client:
            result = await cancel(client)
        assert route.called and not changed
        assert result.state == "failed" and result.error
        assert all(str(call.request.url).startswith(A) for call in router.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [
    response(authority="store-b"), response(operation_id="other"),
    response(task_id="other-task"), response(authority_id="store-b"),
    response(cancel_requested="true"), response(cancel_requested=False),
    response(terminal=False), response(physical_execution="UNKNOWN"),
    response(state="UNKNOWN"), response(state="cancel_requested"),
    response(state="running", terminal=True), response(terminal="true"),
    response(contract_version=None), response(physical_execution=None),
    response(task_header="other-task"),
    httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-a"}, json={"operation_id": "op-1", "state": "cancelled", "cancel_requested": True}),
    httpx.Response(200, headers={AUTHORITY_ID_HEADER: "UNKNOWN"}, json={}),
    httpx.Response(200, json={}), httpx.Response(200, content=b"not json"),
    httpx.Response(401), httpx.Response(404), httpx.ReadTimeout("lost cancel"),
])
async def test_untrusted_post_evidence_never_confirms_a_terminal_state(answer):
    with respx.mock(assert_all_called=False) as router:
        discover(router, A, "store-a")
        route = router.post(f"{A}/v1/operations/op-1:cancel")
        route.mock(side_effect=answer) if isinstance(answer, Exception) else route.mock(return_value=answer)
        async with client_for(endpoints=[A, B]) as client:
            result = await cancel(client)
        assert result.state == "failed" and not result.cancel_requested
        assert all(str(call.request.url).startswith(A) for call in router.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [
    httpx.Response(200, json={}),
    httpx.Response(200, json={"authority_id": "UNKNOWN"}),
    httpx.Response(200, content=b"invalid"),
    httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-a"}, content=b"invalid"),
    httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-a"}, json={"authority_id": "store-b"}),
    httpx.Response(401), httpx.Response(404),
    httpx.Response(200, json={"authority_id": "store-b"}), httpx.ReadTimeout("probe"),
])
async def test_unconfirmed_discovery_never_posts(answer):
    with respx.mock(assert_all_called=False) as router:
        route = router.get(f"{A}/v1/operations/authority")
        route.mock(side_effect=answer) if isinstance(answer, Exception) else route.mock(return_value=answer)
        async with client_for(base_url=A) as client:
            result = await cancel(client)
        assert result.state == "failed"
        assert all(call.request.method == "GET" for call in router.calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", [None, "", "UNKNOWN"])
async def test_durable_cancel_requires_binding(identity):
    with respx.mock(assert_all_called=False) as router:
        async with client_for(base_url=A) as client:
            result = await client.cancel("op-1", task_id="task-1", verify_authority=True, expected_authority_id=identity)
        assert result.state == "failed" and not router.calls


@pytest.mark.asyncio
@pytest.mark.parametrize("expected", ["store-a/", "store-a"])
async def test_durable_cancel_preserves_the_original_opaque_identity(expected):
    with respx.mock() as router:
        discover(router, A, "store-a/")
        mutation = router.post(f"{A}/v1/operations/op-1:cancel").mock(
            return_value=response(authority="store-a/"),
        )
        async with client_for(base_url=A) as client:
            result = await client.cancel(
                "op-1", task_id="task-1", verify_authority=True, expected_authority_id=expected,
            )
        assert result.state == "cancelled" and result.error is None
        assert result.authority_id == expected
        assert mutation.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-a/"


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["queued", "running", "reconciling", "finished", "failed", "cancelled"])
@pytest.mark.parametrize("physical", ["idle", "active", "possibly_active", "drained"])
async def test_positive_original_authority_keeps_logical_state(state, physical):
    with respx.mock(assert_all_called=False) as router:
        discover(router, A, "store-a")
        answer = response(state, physical_execution=physical)
        assert "task_id" not in answer.json()
        assert set(answer.json()) == {
            "contract_version", "authority_id", "operation_id", "state",
            "terminal", "cancel_requested", "physical_execution",
        }
        router.post(f"{A}/v1/operations/op-1:cancel").mock(return_value=answer)
        async with client_for(base_url=A) as client:
            result = await cancel(client)
        assert result.state == state
        assert result.terminal is (state in {"finished", "failed", "cancelled"})
        assert result.cancel_requested is (state != "finished")
        assert result.physical_execution == physical
        assert result.legacy_state == (
            "cancel_requested" if state in {"queued", "running", "reconciling"} else state
        )
        assert result.authority_id == "store-a" and result.task_id == "task-1"


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["queued", "running", "reconciling", "finished", "failed"])
async def test_cancel_intent_is_orthogonal_to_lifecycle(state):
    with respx.mock() as router:
        discover(router, A, "store-a")
        router.post(f"{A}/v1/operations/op-1:cancel").mock(
            return_value=response(state, cancel_requested=False),
        )
        async with client_for(base_url=A) as client:
            result = await cancel(client)
    assert result.error is None
    assert result.state == result.legacy_state == state
    assert result.cancel_requested is False


@pytest.mark.asyncio
async def test_wrong_task_is_refused_by_server_without_echo_or_mutation():
    changed = []
    with respx.mock() as router:
        discover(router, A, "store-a")

        def guard(request):
            if request.headers[TASK_ID_HEADER] != "owner-task":
                return httpx.Response(404, headers={AUTHORITY_ID_HEADER: "store-a"})
            changed.append(True)
            return response()

        router.post(f"{A}/v1/operations/op-1:cancel").mock(side_effect=guard)
        async with client_for(base_url=A) as client:
            result = await cancel(client)
    assert not changed
    assert result.error and result.terminal is None
