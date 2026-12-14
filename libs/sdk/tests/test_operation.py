"""Operation headers and the bounded cancel client (ADR-0019)."""

from __future__ import annotations

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import (
    ToolboxCapabilityClient,
    ToolboxOperationClient,
    operation_context,
)
from acessilia_sdk.toolbox.clients import ToolboxArtifactClient
from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

BASE_URL = "http://toolbox.test"
EXECUTE = f"{BASE_URL}/v1/capabilities/document.ocr:execute"
CANCEL = f"{BASE_URL}/v1/operations/op-1:cancel"
SUCCEEDED = {"status": "succeeded", "document": {}}


class _OcrClient(ToolboxCapabilityClient):
    provider_key = "toolbox_ocr_provider"


@pytest.mark.asyncio
async def test_execute_sends_the_operation_headers() -> None:
    with respx.mock() as router:
        route = router.post(EXECUTE).mock(
            return_value=httpx.Response(200, json=SUCCEEDED)
        )
        client = _OcrClient(base_url=BASE_URL)
        try:
            with operation_context("task-1", "op-1"):
                await client._execute(
                    "document.ocr", provider="docling-ocr", upload=("x.txt", b"x", "text/plain")
                )
        finally:
            await client.close()

    headers = route.calls.last.request.headers
    assert headers[TASK_ID_HEADER] == "task-1"
    assert headers[OPERATION_ID_HEADER] == "op-1"
    assert headers[ATTEMPT_ID_HEADER]


@pytest.mark.asyncio
async def test_artifact_upload_sends_the_operation_headers(tmp_path) -> None:
    source = tmp_path / "page.pdf"
    source.write_bytes(b"%PDF")
    with respx.mock() as router:
        route = router.post(f"{BASE_URL}/v1/artifacts").mock(
            return_value=httpx.Response(
                201,
                json={
                    "artifact_id": "sha256:abc",
                    "digest": "sha256:abc",
                    "size": 4,
                    "media_type": "application/pdf",
                },
            )
        )
        client = ToolboxArtifactClient(base_url=BASE_URL)
        try:
            with operation_context("task-1", "op-upload"):
                await client.upload(source)
        finally:
            await client.close()

    headers = route.calls.last.request.headers
    assert headers[TASK_ID_HEADER] == "task-1"
    assert headers[OPERATION_ID_HEADER] == "op-upload"
    assert headers[ATTEMPT_ID_HEADER]


@pytest.mark.asyncio
async def test_retry_keeps_the_operation_and_changes_the_attempt(monkeypatch) -> None:
    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("acessilia_sdk.toolbox.client._sleep", no_sleep)
    attempts: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        attempts.append(request.headers[ATTEMPT_ID_HEADER])
        if len(attempts) == 1:
            raise httpx.ConnectError("first attempt never connected", request=request)
        return httpx.Response(200, json=SUCCEEDED)

    with respx.mock() as router:
        router.post(EXECUTE).mock(side_effect=answer)
        client = _OcrClient(base_url=BASE_URL, retries=1)
        try:
            with operation_context("task-1", "op-1"):
                await client._execute(
                    "document.ocr", provider="docling-ocr", upload=("x.txt", b"x", "text/plain")
                )
        finally:
            await client.close()

    assert len(attempts) == 2
    assert attempts[0] != attempts[1]


@pytest.mark.asyncio
async def test_cancel_reports_requested_and_keeps_the_task_scope() -> None:
    with respx.mock() as router:
        route = router.post(CANCEL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "operation_id": "op-1",
                    "state": "cancel_requested",
                    "cancel_requested": True,
                },
            )
        )
        client = ToolboxOperationClient(base_url=BASE_URL)
        try:
            result = await client.cancel("op-1", task_id="task-1")
        finally:
            await client.close()

    assert result.state == "cancel_requested"
    assert result.cancel_requested is True
    assert route.calls.last.request.headers[TASK_ID_HEADER] == "task-1"


@pytest.mark.asyncio
async def test_cancel_treats_404_as_not_found() -> None:
    with respx.mock() as router:
        router.post(CANCEL).mock(
            return_value=httpx.Response(404, json={"code": "operation_not_found"})
        )
        client = ToolboxOperationClient(base_url=BASE_URL)
        try:
            result = await client.cancel("op-1", task_id="task-1")
        finally:
            await client.close()
    assert result.state == "not_found"
    assert result.cancel_requested is False
    assert result.error is None


@pytest.mark.asyncio
async def test_cancel_asks_every_endpoint_and_aggregates_the_answers() -> None:
    """A failover may have left the operation running on another deployment."""
    other = "http://toolbox-b.test"
    with respx.mock() as router:
        finished = router.post(CANCEL).mock(
            return_value=httpx.Response(200, json={"state": "finished"})
        )
        requested = router.post(f"{other}/v1/operations/op-1:cancel").mock(
            return_value=httpx.Response(
                200, json={"state": "cancel_requested", "cancel_requested": True}
            )
        )
        client = ToolboxOperationClient(endpoints=[BASE_URL, other])
        try:
            result = await client.cancel("op-1", task_id="task-1")
        finally:
            await client.close()

    assert finished.called and requested.called
    assert result.state == "cancel_requested"
    assert result.cancel_requested is True
    assert result.endpoint == other


@pytest.mark.asyncio
async def test_cancel_does_not_hide_a_failure_behind_a_404() -> None:
    """``not_found`` needs every endpoint to answer 404 (review of #527)."""
    other = "http://toolbox-b.test"
    with respx.mock() as router:
        router.post(CANCEL).mock(
            return_value=httpx.Response(503, json={"message": "busy"})
        )
        router.post(f"{other}/v1/operations/op-1:cancel").mock(
            return_value=httpx.Response(404, json={"code": "operation_not_found"})
        )
        client = ToolboxOperationClient(endpoints=[BASE_URL, other])
        try:
            result = await client.cancel("op-1", task_id="task-1")
        finally:
            await client.close()

    assert result.state == "failed"
    assert result.error and BASE_URL in result.error


@pytest.mark.asyncio
async def test_cancel_is_failed_when_there_is_no_budget_for_any_endpoint() -> None:
    other = "http://toolbox-b.test"
    with respx.mock(assert_all_called=False) as router:
        route = router.post(CANCEL).mock(
            return_value=httpx.Response(200, json={"state": "cancel_requested", "cancel_requested": True})
        )
        client = ToolboxOperationClient(endpoints=[BASE_URL, other])
        try:
            result = await client.cancel("op-1", task_id="task-1", timeout_seconds=0)
        finally:
            await client.close()

    assert route.called is False
    assert result.state == "failed"
    assert result.error and "budget" in result.error


@pytest.mark.asyncio
async def test_a_capacity_503_without_the_marker_is_not_retried(monkeypatch) -> None:
    """#1199: an unmarked 503 may hide an admitted operation, so it is reconciled.

    The Toolbox may release an operation id it refused for lack of a slot, but
    without the explicit pre-admission proof the SDK cannot tell that refusal
    from a lost admission: it reads the original identity instead of resending.
    """
    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("acessilia_sdk.toolbox.client._sleep", no_sleep)
    operations: list[tuple[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        operations.append(
            (request.headers[OPERATION_ID_HEADER], request.headers[ATTEMPT_ID_HEADER])
        )
        return httpx.Response(503, json={"message": "execution capacity exhausted"})

    with respx.mock() as router:
        execute = router.post(EXECUTE).mock(side_effect=answer)
        lookup = router.get(f"{BASE_URL}/v1/operations/op-1").mock(
            return_value=httpx.Response(
                503, json={"code": "operation_authority_unavailable"}
            )
        )
        client = _OcrClient(base_url=BASE_URL, retries=1, reconcile_uncertain=True)
        try:
            with operation_context("task-1", "op-1"):
                with pytest.raises(ToolboxRecoveryRequired):
                    await client._execute(
                        "document.ocr", provider="docling-ocr",
                        upload=("x.txt", b"x", "text/plain"),
                    )
        finally:
            await client.close()

    assert len(operations) == 1
    assert operations[0][0] == "op-1"
    assert execute.call_count == 1 and lookup.call_count == 1


@pytest.mark.asyncio
async def test_a_capacity_503_with_the_marker_is_retried_with_the_same_operation(monkeypatch) -> None:
    """A marker-proven pre-admission refusal is still transient (ADR-0019, ADR-0044 6.1)."""
    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr("acessilia_sdk.toolbox.client._sleep", no_sleep)
    operations: list[tuple[str, str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        operations.append(
            (request.headers[OPERATION_ID_HEADER], request.headers[ATTEMPT_ID_HEADER])
        )
        if len(operations) == 1:
            return httpx.Response(
                503,
                json={
                    "message": "execution capacity exhausted",
                    "details": {
                        "admission_committed": False,
                        "refusal_stage": "pre_admission",
                    },
                },
            )
        return httpx.Response(200, json=SUCCEEDED)

    with respx.mock() as router:
        router.post(EXECUTE).mock(side_effect=answer)
        client = _OcrClient(base_url=BASE_URL, retries=1)
        try:
            with operation_context("task-1", "op-1"):
                await client._execute(
                    "document.ocr", provider="docling-ocr", upload=("x.txt", b"x", "text/plain")
                )
        finally:
            await client.close()

    assert len(operations) == 2
    assert operations[0][0] == operations[1][0] == "op-1"
    assert operations[0][1] != operations[1][1]


@pytest.mark.asyncio
async def test_cancel_returns_failures_instead_of_raising() -> None:
    with respx.mock() as router:
        router.post(CANCEL).mock(return_value=httpx.Response(500, json={"message": "boom"}))
        client = ToolboxOperationClient(base_url=BASE_URL)
        try:
            result = await client.cancel("op-1", task_id="task-1")
        finally:
            await client.close()
    assert result.state == "failed"
    assert result.error
