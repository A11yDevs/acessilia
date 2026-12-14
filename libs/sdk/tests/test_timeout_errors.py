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
from acessilia_sdk.toolbox.errors import sent_before_failure

PRE_ADMISSION = {"admission_committed": False, "refusal_stage": "pre_admission"}


def _sent_before(response: httpx.Response, *, operation: bool = True):
    try:
        raise_for_error(response, "vision-description", operation=operation)
    except ToolboxError as exc:
        return sent_before_failure(exc)
    raise AssertionError("the answer was not an error")


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        pytest.param(httpx.Response(503, json={"details": PRE_ADMISSION}), False,
                     id="503-pre-admission"),
        pytest.param(httpx.Response(503, json={"details": {"admission_committed": False}}),
                     True, id="503-marker-incomplete"),
        pytest.param(httpx.Response(503, json={"message": "busy"}), True, id="503-no-marker"),
        pytest.param(httpx.Response(504, json={"code": "provider_timeout"}), True,
                     id="504-provider-timeout"),
        pytest.param(httpx.Response(504, text="<html>gateway</html>"), True, id="504-bare"),
        pytest.param(httpx.Response(502, json={"message": "gateway"}), True,
                     id="502-gateway"),
        pytest.param(httpx.Response(502, json={"code": "provider_execution_failed"}), None,
                     id="502-provider-execution-failed"),
    ],
)
def test_an_operation_answer_is_classified_by_its_status(response, expected) -> None:
    assert _sent_before(response) is expected


def test_the_pre_admission_marker_is_only_read_for_operation_calls() -> None:
    """Catalogue, artifact and cancel answers keep the plain classification."""
    response = httpx.Response(503, json={"details": PRE_ADMISSION})
    assert _sent_before(response, operation=False) is None


def test_a_local_timeout_has_no_sent_classification() -> None:
    assert sent_before_failure(ToolboxTimeout("local")) is None


def test_a_pre_admission_marker_on_a_502_is_not_a_refusal() -> None:
    """The pre-admission refusal is a 503 (ADR-0044 6.1); a 502 that carries
    the marker is still an uncertain answer."""
    response = httpx.Response(502, json={"details": PRE_ADMISSION})
    assert _sent_before(response) is True


@pytest.mark.asyncio
async def test_artifact_store_answers_keep_the_plain_classification():
    """Artifact storage shares the REST path with :execute but is not an
    operation: a 503 there is not an uncertain outcome."""
    client = OcrClient(base_url="http://primary.test", retries=0, retry_backoff_seconds=0)
    try:
        with respx.mock() as router:
            router.post("http://primary.test/v1/artifacts").mock(
                return_value=httpx.Response(503, json={"message": "busy"}),
            )
            with pytest.raises(ToolboxError) as caught:
                await client._request_on("POST", "/v1/artifacts", capability_id="artifact.store")
            assert sent_before_failure(caught.value) is None
    finally:
        await client.close()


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
async def test_provider_timeout_is_not_retried():
    """A retained terminal 504 is an outcome, not an availability blip (ADR-0044)."""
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
            with pytest.raises(ToolboxTimeout):
                await client._execute("document.ocr", artifact_id="artifact")
            assert route.call_count == 1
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
