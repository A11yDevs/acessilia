"""Retained-result reads never fall back to provider execution, including races."""

import asyncio

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import recovery
from acessilia_sdk.toolbox.clients import ToolboxStructureClient
from acessilia_sdk.toolbox.operation import OperationContext, operation_context
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    automatic_recovery,
    grant_recovery,
    is_automatic_recovery,
    may_submit,
    recovery_permission,
    require_new_execution,
)
from acessilia_sdk.toolbox.transport import execute_capability

BASE = "http://original.test"
RESULT = BASE + "/v1/operations/original-operation/result"


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["404", "410", "503", "timeout", "json", "wrong_task"])
async def test_failed_result_read_cannot_retry_or_readmit_after_pruning(failure):
    # Admission and secondary routes are deliberately asserted UNCALLED below.
    with respx.mock(assert_all_called=False) as router:
        execute = router.post(BASE + "/v1/capabilities/document.structure.extract:execute").respond(200)
        secondary = router.route(host="secondary.test").respond(200)
        read = router.get(RESULT)
        if failure == "timeout":
            read.mock(side_effect=httpx.ReadTimeout("lost result read"))
        elif failure == "json":
            read.respond(200, text="broken JSON", headers={"X-Acessilia-Authority-Id": "original"})
        elif failure == "wrong_task":
            read.respond(200, json={
                "task_id": "another-task", "authority_id": "original", "operation_id": "original-operation",
                "contract_version": "operations.v1-candidate", "capability": "document.structure.extract@1",
                "capability_version": 1, "status": "succeeded",
                "provider": "docling",
            }, headers={"X-Acessilia-Authority-Id": "original"})
        else:
            read.respond(int(failure), json={"code": "expired_or_unavailable"}, headers={"X-Acessilia-Authority-Id": "original"})
        client = ToolboxStructureClient(endpoints=[BASE, "http://secondary.test"], retries=3)
        try:
            with automatic_recovery(), operation_context(
                "task", "original-operation", authority_id="original", verify_authority=True,
            ), pytest.raises(ToolboxRecoveryRequired):
                await client.extract_structure(artifact_id="input")
        finally:
            await client.close()
        assert read.call_count == 1 and not execute.called and not secondary.called


@pytest.mark.asyncio
async def test_direct_transport_cannot_bypass_recovery_or_allocate_an_admission():
    async with httpx.AsyncClient(base_url=BASE) as http:
        with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired):
            await execute_capability(http, "document.structure.extract", provider="docling", artifact_id="input")


@pytest.mark.asyncio
async def test_recovery_scope_is_isolated_from_explicit_new_jobs():
    async def mode(recovering):
        with automatic_recovery(recovering):
            await asyncio.sleep(0)
            return is_automatic_recovery()

    assert await asyncio.gather(mode(True), mode(False)) == [True, False]
    assert not is_automatic_recovery()


@pytest.mark.parametrize("mode", ["false", "true", None, 0, 1])
def test_recovery_mode_requires_an_explicit_boolean(mode):
    with pytest.raises(TypeError), automatic_recovery(mode):
        pytest.fail("A non-boolean value selected an execution policy")
    assert not is_automatic_recovery()


@pytest.mark.asyncio
@pytest.mark.parametrize("disclosed", ["original", "original/"])
async def test_pruning_after_result_read_cannot_turn_recovery_into_an_admission(disclosed):
    marker_retained = [True]

    def prune_after_read(request):
        assert request.headers["X-Acessilia-Operation-Id"] == "original-operation"
        marker_retained[0] = False
        return httpx.Response(200, headers={"X-Acessilia-Authority-Id": disclosed}, json={
            "operation_id": "original-operation", "authority_id": disclosed,
            "contract_version": "operations.v1-candidate", "capability": "document.structure.extract@1",
            "capability_version": 1, "provider": "docling", "status": "succeeded", "document": {},
        })

    with respx.mock() as router:
        read = router.get(RESULT).mock(side_effect=prune_after_read)
        client = ToolboxStructureClient(base_url=BASE, provider="docling")
        try:
            with automatic_recovery(), operation_context(
                "task", "original-operation", authority_id="original", verify_authority=True,
            ):
                result = await client.extract_structure(artifact_id="input")
        finally:
            await client.close()
        assert result["status"] == "succeeded" and not marker_retained[0]
        assert read.call_count == 1 and len(router.calls) == 1


class Permission:
    """Allows one capability, and keeps what it was asked."""

    def __init__(self, allowed):
        self.allowed, self.asked = allowed, []

    def may_send(self, capability_id, version, operation):
        self.asked.append((capability_id, version, operation and operation.operation_id))
        return capability_id == self.allowed


@pytest.mark.asyncio
async def test_a_permission_covers_the_whole_recovery_and_ends_with_it():
    """It is granted inside the job, whose later work runs in other contexts."""
    permission = Permission("document.export.docx")

    async def job():
        grant_recovery(permission)

    assert may_submit("document.export.docx") and recovery_permission() is None
    with automatic_recovery():
        assert not may_submit("document.export.docx")
        await asyncio.create_task(job())
        assert await asyncio.to_thread(may_submit, "document.export.docx")
        assert not may_submit("pdf.render", 3)
        with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired):
            require_new_execution("document.export.docx")
    assert permission.asked == [("document.export.docx", None, None), ("pdf.render", 3, None)]
    assert recovery_permission() is None


def test_a_permission_needs_a_recovery():
    with pytest.raises(RuntimeError):
        grant_recovery(Permission("pdf.render"))


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", ["document.structure.extract", "pdf.render"])
async def test_the_client_and_the_transport_ask_the_same_permission(allowed):
    with respx.mock(assert_all_called=False) as router:
        execute = router.post(BASE + "/v1/capabilities/document.structure.extract:execute").respond(200, json={
            "status": "succeeded", "capability": "document.structure.extract@1", "provider": "docling", "document": {}})
        client = ToolboxStructureClient(base_url=BASE, provider="docling")
        permission = Permission(allowed)
        try:
            with automatic_recovery():
                grant_recovery(permission)
                if allowed == "pdf.render":
                    with pytest.raises(ToolboxRecoveryRequired):
                        await client.extract_structure(artifact_id="input")
                else:
                    await client.extract_structure(artifact_id="input")
        finally:
            await client.close()
    assert execute.called is (allowed != "pdf.render")
    assert {asked[0] for asked in permission.asked} == {"document.structure.extract"}


@pytest.mark.asyncio
async def test_a_dedicated_route_asks_for_the_version_it_calls():
    client = ToolboxStructureClient(base_url=BASE, provider="docling")
    permission = Permission("nothing")
    try:
        with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired):
            grant_recovery(permission)
            await client._request_on("POST", "/v1/x", capability_id="pdf.render", version=3)
    finally:
        await client.close()
    assert permission.asked == [("pdf.render", 3, None)]


@pytest.mark.asyncio
async def test_a_status_that_never_answers_ends_with_the_wait(monkeypatch):
    """The client's own timeout may be much longer than what is left of the wait."""
    monkeypatch.setattr(recovery, "_LAST_READ_SECONDS", 0.01)
    operation = OperationContext(
        task_id="task", operation_id="op", authority_id="store", verify_authority=True)

    async def never(_request):
        await asyncio.Event().wait()

    async with httpx.AsyncClient(base_url=BASE, timeout=600) as http:
        with respx.mock(assert_all_called=False) as router, pytest.raises(ToolboxRecoveryRequired) as suspended:
            router.get(BASE + "/v1/operations/op").mock(side_effect=never)
            await asyncio.wait_for(recovery._wait_until_terminal(http, operation, 0.02), 5)
    assert suspended.value.reason == "operation_wait_timeout"
