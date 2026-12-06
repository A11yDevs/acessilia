"""Output contract failures cannot inherit retries/failover from HTTP 502/503."""

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import (
    ToolboxCapabilityClient,
    ToolboxContractViolation,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    raise_for_error,
)


@pytest.mark.parametrize("status", [400, 422, 500, 502, 503, 504])
def test_output_failure_is_typed_before_generic_status_rules(status):
    response = httpx.Response(status, json={
        "code": "provider_output_invalid", "message": "PRIVATE provider payload",
        "details": {"path": ["PRIVATE"]},
    })
    with pytest.raises(ToolboxProviderOutputInvalid) as caught:
        raise_for_error(response, "document.ocr")
    assert isinstance(caught.value, ToolboxContractViolation)
    assert not isinstance(caught.value, ToolboxProviderUnavailable)
    assert "output" in str(caught.value) and "PRIVATE" not in str(caught.value)


class OcrClient(ToolboxCapabilityClient):
    provider_key = "toolbox_ocr_provider"


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [502, 503, 504])
@pytest.mark.parametrize("with_upload", [False, True])
async def test_no_retry_or_endpoint_failover_for_invalid_provider_output(status, with_upload):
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
                status, json={"code": "provider_output_invalid", "message": "bad output"},
            ))
            backup = router.post(secondary + path).mock(return_value=httpx.Response(
                200, json={"status": "succeeded", "document": {}},
            ))
            with pytest.raises(ToolboxProviderOutputInvalid):
                await client._execute_on(
                    "document.ocr", artifact_id="artifact",
                    upload=("page.png", b"png", "image/png") if with_upload else None,
                )
            assert first.call_count == 1
            assert not backup.called and failovers == []
    finally:
        await client.close()
