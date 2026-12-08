"""A non-terminal operation wait must remain distinct from provider timeouts."""

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import (
    FAILOVER_ERRORS,
    ToolboxCapabilityClient,
    ToolboxError,
    ToolboxOperationWaitTimeout,
    ToolboxTimeout,
    raise_for_error,
)


@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("operation_wait_timeout", ToolboxOperationWaitTimeout),
        ("provider_timeout", ToolboxTimeout),
    ],
)
@pytest.mark.parametrize("details", [None, {"terminal": False}, {"terminal": True}])
def test_504_timeout_codes_remain_distinct(code, error, details):
    response = httpx.Response(504, json={
        "code": code,
        "message": "wait elapsed",
        "details": details,
    })
    with pytest.raises(error) as caught:
        raise_for_error(response, "document.ocr")
    assert type(caught.value) is error
    assert caught.value.code == code


@pytest.mark.parametrize("response", [
    httpx.Response(504, json={"detail": "legacy timeout"}),
    httpx.Response(504, json={"code": "unknown_timeout", "message": "unknown"}),
    httpx.Response(504, text="<html>gateway timeout</html>"),
    httpx.Response(504, json=["gateway timeout"]),
])
def test_other_504_responses_keep_the_historical_timeout(response):
    with pytest.raises(ToolboxTimeout) as caught:
        raise_for_error(response, "document.ocr")
    assert type(caught.value) is ToolboxTimeout
    assert caught.value.code is None


@pytest.mark.parametrize("code", ["operation_wait_timeout", "provider_timeout"])
def test_timeout_codes_require_504(code):
    response = httpx.Response(500, json={"code": code, "message": "mismatched"})
    with pytest.raises(ToolboxError) as caught:
        raise_for_error(response, "document.ocr")
    assert type(caught.value) is ToolboxError


def test_local_timeout_keeps_the_standard_exception_constructor():
    for args in [(), ("slow",), ("slow", "context")]:
        error = ToolboxTimeout(*args)
        assert error.args == args
        assert error.code is None


class OcrClient(ToolboxCapabilityClient):
    provider_key = "toolbox_ocr_provider"


@pytest.mark.asyncio
async def test_provider_timeout_keeps_the_existing_retry_policy():
    client = OcrClient(
        base_url="http://primary.test", retries=1, retry_backoff_seconds=0,
    )
    try:
        with respx.mock() as router:
            route = router.post(
                "http://primary.test/v1/capabilities/document.ocr:execute",
            ).mock(side_effect=[
                httpx.Response(504, json={"code": "provider_timeout", "message": "slow"}),
                httpx.Response(200, json={"status": "succeeded", "document": {}}),
            ])
            result = await client._execute("document.ocr", artifact_id="artifact")
            assert result["status"] == "succeeded"
            assert route.call_count == 2
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_upload", [False, True])
async def test_operation_wait_timeout_does_not_retry_fail_over_or_resend(with_upload):
    assert not issubclass(ToolboxOperationWaitTimeout, FAILOVER_ERRORS)
    primary, secondary = "http://primary.test", "http://secondary.test"
    path = "/v1/capabilities/document.ocr:execute"
    failovers = []
    client = OcrClient(
        endpoints=f"{primary},{secondary}", retries=3, retry_backoff_seconds=0,
        resend_file_on_missing_artifact=True,
        on_failover=lambda endpoint, error: failovers.append(endpoint),
    )
    try:
        with respx.mock(assert_all_called=False) as router:
            first = router.post(primary + path).mock(return_value=httpx.Response(
                504, json={"code": "operation_wait_timeout", "message": "still running"},
            ))
            backup = router.post(secondary + path).mock(return_value=httpx.Response(
                200, json={"status": "succeeded", "document": {}},
            ))
            with pytest.raises(ToolboxOperationWaitTimeout) as caught:
                await client._execute_on(
                    "document.ocr", artifact_id="artifact",
                    upload=("page.png", b"png", "image/png") if with_upload else None,
                )
            assert caught.value.code == "operation_wait_timeout"
            assert first.call_count == 1
            assert not backup.called and failovers == []
    finally:
        await client.close()
