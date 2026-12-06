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


def response(state="cancelled", *, authority="store-a", **fields):
    return httpx.Response(
        200, headers={AUTHORITY_ID_HEADER: authority},
        json={
            "operation_id": "op-1", "task_id": "task-1", "authority_id": authority,
            "state": state, "cancel_requested": state != "finished",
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
@pytest.mark.parametrize("state", ["cancel_requested", "finished", "cancelled"])
async def test_positive_original_authority_keeps_logical_state(state):
    with respx.mock(assert_all_called=False) as router:
        discover(router, A, "store-a")
        router.post(f"{A}/v1/operations/op-1:cancel").mock(return_value=response(state))
        async with client_for(base_url=A) as client:
            result = await cancel(client)
        assert result.state == state
        assert result.authority_id == "store-a" and result.task_id == "task-1"
