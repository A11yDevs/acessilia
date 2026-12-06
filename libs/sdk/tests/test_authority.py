"""Identity-authority-endpoint binding for identified operations (#632 AR-02, ref c5f75142)."""

from __future__ import annotations

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import (
    UNKNOWN_AUTHORITY,
    OperationAttemptInfo,
    ToolboxAuthoritySubstituted,
    ToolboxCapabilityClient,
    ToolboxProviderUnavailable,
    authority_binding,
    operation_context,
    parse_endpoints,
)

PRIMARY = "http://toolbox-a.test"
SECONDARY = "http://toolbox-b.test"
EXECUTE = "/v1/capabilities/document.ocr:execute"
HEALTH = "/v1/health"
SUCCEEDED = {"status": "succeeded", "document": {}}
UPLOAD = ("x.txt", b"x", "text/plain")


class _OcrClient(ToolboxCapabilityClient):
    provider_key = "toolbox_ocr_provider"


@pytest.fixture(autouse=True)
def _clean_authority_binding():
    """The registry is process-wide; each test starts from a clean slate."""
    authority_binding.reset()
    yield
    authority_binding.reset()


async def _execute(client: _OcrClient) -> dict:
    return await client._execute("document.ocr", provider="docling-ocr", upload=UPLOAD)


def _health(version: str = "", git_commit: str = "", image_tag: str = "") -> dict:
    return {"status": "ok", "version": version, "git_commit": git_commit, "image_tag": image_tag}


@pytest.mark.asyncio
async def test_an_identified_operation_binds_the_endpoints_authority() -> None:
    """The authority reaching ``on_before_attempt`` is Toolbox's own disclosed
    identity, obtained before submission -- never the configured URL."""
    seen: list[OperationAttemptInfo] = []
    client = _OcrClient(base_url=PRIMARY)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.get(PRIMARY + HEALTH).respond(200, json=_health(version="1.2.3"))
            execute = router.post(PRIMARY + EXECUTE).respond(200, json=SUCCEEDED)

            with operation_context("task-1", "op-1", on_before_attempt=seen.append):
                await _execute(client)

        assert execute.call_count == 1
        [info] = seen
        assert info.authority_id == "1.2.3||"
        assert info.authority_id != PRIMARY
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_substituted_authority_at_the_same_url_is_refused() -> None:
    """A second admission to the same URL that discloses a different identity
    is refused outright -- no new admission reaches the provider."""
    client = _OcrClient(base_url=PRIMARY)
    executions = 0

    def answer(_request: httpx.Request) -> httpx.Response:
        nonlocal executions
        executions += 1
        return httpx.Response(200, json=SUCCEEDED)

    try:
        with respx.mock(assert_all_called=False) as router:
            health = router.get(PRIMARY + HEALTH)
            router.post(PRIMARY + EXECUTE).mock(side_effect=answer)

            health.respond(200, json=_health(version="1.0.0"))
            with operation_context("task-1", "op-1", on_before_attempt=lambda info: None):
                await _execute(client)
            assert executions == 1

            # The deployment behind the same URL was replaced.
            health.respond(200, json=_health(version="2.0.0"))
            with pytest.raises(ToolboxAuthoritySubstituted):
                with operation_context("task-1", "op-2", on_before_attempt=lambda info: None):
                    await _execute(client)

        # The provider never executed under the substituted authority.
        assert executions == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_an_unknown_legacy_authority_is_never_the_configured_url() -> None:
    """A Toolbox that discloses no identifying field resolves to the explicit
    ``UNKNOWN_AUTHORITY`` sentinel -- the SDK never infers it from the URL."""
    seen: list[OperationAttemptInfo] = []
    client = _OcrClient(base_url=PRIMARY)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.get(PRIMARY + HEALTH).respond(200, json={"status": "ok"})
            router.post(PRIMARY + EXECUTE).respond(200, json=SUCCEEDED)

            with operation_context("task-1", "op-1", on_before_attempt=seen.append):
                await _execute(client)

        [info] = seen
        assert info.authority_id == UNKNOWN_AUTHORITY
        assert info.authority_id != PRIMARY
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_resuming_the_same_operation_under_the_same_authority_succeeds() -> None:
    """Two admissions against an unchanged authority both proceed: resuming
    (or repeating) a call is not itself a substitution."""
    client = _OcrClient(base_url=PRIMARY)
    executions = 0

    def answer(_request: httpx.Request) -> httpx.Response:
        nonlocal executions
        executions += 1
        return httpx.Response(200, json=SUCCEEDED)

    try:
        with respx.mock(assert_all_called=False) as router:
            router.get(PRIMARY + HEALTH).respond(200, json=_health(version="1.0.0"))
            router.post(PRIMARY + EXECUTE).mock(side_effect=answer)

            for operation_id in ("op-1", "op-1"):  # the same logical operation, resumed
                with operation_context(
                    "task-1", operation_id, on_before_attempt=lambda info: None
                ):
                    await _execute(client)

        assert executions == 2
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_an_identified_operation_never_fails_over_to_an_independent_endpoint() -> None:
    """An identified operation that asked for binding never silently moves to
    a secondary endpoint: each is documented as an independent authority."""
    client = _OcrClient(endpoints=parse_endpoints(f"{PRIMARY}, {SECONDARY}"))
    try:
        with respx.mock(assert_all_called=False) as router:
            router.get(PRIMARY + HEALTH).respond(503)
            primary = router.post(PRIMARY + EXECUTE).respond(
                503, json={"code": "provider_unavailable"}
            )
            secondary = router.post(SECONDARY + EXECUTE).respond(200, json=SUCCEEDED)

            with pytest.raises(ToolboxProviderUnavailable):
                with operation_context("task-1", "op-1", on_before_attempt=lambda info: None):
                    await _execute(client)

        assert primary.call_count == 1  # tried once, on the bound endpoint only
        assert secondary.call_count == 0  # never reached: an independent authority
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_call_without_binding_still_fails_over_as_before() -> None:
    """A call with no ``on_before_attempt`` hook (the pre-AR-02 behaviour,
    e.g. stateless capability calls) is unaffected: no probe, free failover."""
    client = _OcrClient(endpoints=parse_endpoints(f"{PRIMARY}, {SECONDARY}"))
    try:
        with respx.mock(assert_all_called=False) as router:
            health_a = router.get(PRIMARY + HEALTH)
            router.get(SECONDARY + "/v1/capabilities").respond(
                200, json=[{"id": "document.ocr", "version": 1}]
            )
            router.get(SECONDARY + "/v1/providers").respond(
                200, json=[{"id": "docling-ocr", "capabilities": ["document.ocr"]}]
            )
            primary = router.post(PRIMARY + EXECUTE).respond(
                503, json={"code": "provider_unavailable"}
            )
            secondary = router.post(SECONDARY + EXECUTE).respond(200, json=SUCCEEDED)

            with operation_context("task-1", "op-1"):
                result = await _execute(client)

        assert result == SUCCEEDED
        assert primary.call_count == 1
        assert secondary.call_count == 1
        assert not health_a.called  # no authority probe without a binding hook
    finally:
        await client.close()
