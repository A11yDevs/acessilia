"""Failover between Toolbox endpoints and verified artifact downloads."""

from __future__ import annotations

import contextlib
import hashlib
import pickle
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import respx

from acessilia_sdk.i18n.context import reset_request_locale, set_request_locale
from acessilia_sdk.toolbox import (
    ArtifactRef,
    ToolboxArtifactNotFound,
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxCapabilityClient,
    ToolboxCapabilityError,
    ToolboxCapabilityNotFound,
    ToolboxContractViolation,
    ToolboxEndpoint,
    ToolboxError,
    ToolboxIncompatibleEndpoint,
    ToolboxProviderNotFound,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
    ToolboxUnavailable,
    client as client_module,
    download_artifact,
    parse_endpoints,
)
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    operation_context,
)

PRIMARY = "http://toolbox-a.test"
SECONDARY = "http://toolbox-b.test"
EXECUTE = "/v1/capabilities/document.ocr:execute"
SUCCEEDED = {"status": "succeeded", "document": {}}


class _OcrClient(ToolboxCapabilityClient):
    provider_key = "toolbox_ocr_provider"


def _client(**kwargs) -> _OcrClient:
    return _OcrClient(endpoints=parse_endpoints(f"{PRIMARY}, {SECONDARY}"), **kwargs)


@pytest.fixture
def sleeps(monkeypatch) -> list[float]:
    """Record backoff delays instead of waiting."""
    delays: list[float] = []

    async def fake_sleep(delay: float) -> None:
        delays.append(delay)

    monkeypatch.setattr(client_module, "_sleep", fake_sleep)
    return delays


def _publish_catalog(
    router: respx.MockRouter,
    base_url: str,
    *,
    version: int = 1,
    provider: str = "docling-ocr",
) -> None:
    """Make ``base_url`` publish ``document.ocr`` on ``provider``."""
    router.get(f"{base_url}/v1/capabilities").mock(
        return_value=httpx.Response(
            200, json=[{"id": "document.ocr", "version": version}]
        )
    )
    router.get(f"{base_url}/v1/providers").mock(
        return_value=httpx.Response(
            200, json=[{"id": provider, "capabilities": ["document.ocr"]}]
        )
    )


def test_parse_endpoints_skips_blanks_and_normalizes() -> None:
    endpoints = parse_endpoints(f" {PRIMARY}/ ,, {SECONDARY}", api_key="k")
    assert endpoints == (
        ToolboxEndpoint(PRIMARY, "k"),
        ToolboxEndpoint(SECONDARY, "k"),
    )


@pytest.mark.parametrize("value", ["", " , ", []])
def test_parse_endpoints_requires_one_url(value) -> None:
    with pytest.raises(ValueError):
        parse_endpoints(value)


def test_empty_base_url_fails_at_construction() -> None:
    with pytest.raises(ValueError, match="non-empty base_url"):
        _OcrClient(base_url="")


@pytest.mark.parametrize(
    "url", ["localhost:8002", "htp://toolbox.test", "toolbox.test", "http://"]
)
def test_malformed_base_url_fails_at_construction(url: str) -> None:
    """A typo must not look like an outage and consume the failover."""
    with pytest.raises(ValueError, match="absolute http"):
        _OcrClient(base_url=url)


def test_endpoints_accept_urls_and_a_comma_separated_string() -> None:
    from_list = _OcrClient(endpoints=[PRIMARY, ToolboxEndpoint(SECONDARY, "k")])
    from_string = _OcrClient(endpoints=f"{PRIMARY},{SECONDARY}")
    assert from_list.endpoints == (ToolboxEndpoint(PRIMARY), ToolboxEndpoint(SECONDARY, "k"))
    assert [e.base_url for e in from_string.endpoints] == [PRIMARY, SECONDARY]


@pytest.mark.parametrize("value", [[], [42]])
def test_endpoints_reject_empty_or_unknown_items(value) -> None:
    with pytest.raises((ValueError, TypeError)):
        _OcrClient(endpoints=value)


def test_base_url_and_endpoints_are_exclusive() -> None:
    with pytest.raises(ValueError, match="exactly one"):
        _OcrClient(base_url=PRIMARY, endpoints=parse_endpoints(SECONDARY))


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [httpx.ConnectError("refused")])
async def test_fails_over_when_an_instance_cannot_serve(failure) -> None:
    seen: list[tuple[str, type]] = []
    client = _client(on_failover=lambda ep, exc: seen.append((ep.base_url, type(exc))))
    try:
        with respx.mock() as router:
            mock = {"side_effect": failure} if isinstance(failure, Exception) else {
                "return_value": failure
            }
            router.post(PRIMARY + EXECUTE).mock(**mock)
            _publish_catalog(router, SECONDARY)
            secondary = router.post(SECONDARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            http, result = await client._execute_on("document.ocr", artifact_id="a1")
        assert result == SUCCEEDED
        assert secondary.called
        assert str(http.base_url).rstrip("/") == SECONDARY
        assert len(seen) == 1 and seen[0][0] == PRIMARY
        assert issubclass(seen[0][1], (ToolboxProviderUnavailable, ToolboxTimeout))
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.Response(503, json={"detail": "down"}), ToolboxProviderUnavailable),
        (httpx.Response(504, json={"detail": "slow"}), ToolboxTimeout),
        (httpx.ReadTimeout("slow"), ToolboxTimeout),
    ],
)
async def test_an_uncertain_execute_answer_does_not_fail_over(failure, error) -> None:
    """After dispatch another deployment cannot settle what the first may have admitted."""
    seen: list[tuple[str, type]] = []
    client = _client(on_failover=lambda ep, exc: seen.append((ep.base_url, type(exc))))
    try:
        with respx.mock(assert_all_called=False) as router:
            mock = {"side_effect": failure} if isinstance(failure, Exception) else {
                "return_value": failure
            }
            primary = router.post(PRIMARY + EXECUTE).mock(**mock)
            _publish_catalog(router, SECONDARY)
            secondary = router.post(SECONDARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            with pytest.raises(error):
                await client._execute_on("document.ocr", artifact_id="a1")
        assert primary.call_count == 1 and not secondary.called
        assert seen == []
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_dataset_provider_error_does_not_fail_over_after_dispatch() -> None:
    """A dataset provider's upstream 503 arrives as 502: still uncertain after dispatch."""
    seen: list[tuple[str, type]] = []
    client = _client(on_failover=lambda ep, exc: seen.append((ep.base_url, type(exc))))
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(
                    502,
                    json={
                        "code": "dataset_provider_error",
                        "message": "upstream returned 503",
                    },
                )
            )
            with pytest.raises(ToolboxProviderUnavailable):
                await client._execute("document.ocr", artifact_id="a1")
        assert seen == []
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_reports_every_cause_when_all_instances_fail() -> None:
    client = _client()
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(side_effect=httpx.ConnectError("a"))
            _publish_catalog(router, SECONDARY)
            router.post(SECONDARY + EXECUTE).mock(side_effect=httpx.ConnectError("b"))
            with pytest.raises(ToolboxUnavailable) as info:
                await client._execute("document.ocr", artifact_id="a1")
        assert [url for url, _ in info.value.causes] == [PRIMARY, SECONDARY]
        assert PRIMARY in str(info.value) and SECONDARY in str(info.value)
        assert str(info.value).startswith("No Toolbox endpoint available (")
        # Callers that already catch ProviderUnavailable keep working.
        assert isinstance(info.value, ToolboxProviderUnavailable)
    finally:
        await client.close()


def test_unavailable_error_survives_pickling() -> None:
    error = ToolboxUnavailable([(PRIMARY, ToolboxTimeout("slow"))])
    assert str(error).startswith("No Toolbox endpoint available (")
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is ToolboxUnavailable
    assert str(restored) == str(error)
    assert [url for url, _ in restored.causes] == [PRIMARY]


@pytest.mark.parametrize(
    ("causes", "prefix"),
    [
        (
            [
                (PRIMARY, ToolboxContractViolation("422 from the provider")),
                (SECONDARY, ToolboxTimeout("slow")),
            ],
            "No Toolbox provider completed the request (",
        ),
        (
            [
                (PRIMARY, ToolboxTimeout("slow")),
                (SECONDARY, ToolboxContractViolation("422 from the provider")),
            ],
            "No Toolbox provider completed the request (",
        ),
        (
            [
                (PRIMARY, ToolboxError("500 from the provider")),
                (SECONDARY, ToolboxTimeout("slow")),
            ],
            "No Toolbox provider completed the request (",
        ),
        (
            [
                (PRIMARY, ToolboxTimeout("slow")),
                (SECONDARY, ToolboxError("500 from the provider")),
            ],
            "No Toolbox provider completed the request (",
        ),
        (
            [
                (PRIMARY, ToolboxArtifactNotFound("no such artifact")),
                (SECONDARY, ToolboxTimeout("slow")),
            ],
            "No Toolbox provider completed the request (",
        ),
        (
            [
                (PRIMARY, ToolboxTimeout("slow")),
                (SECONDARY, ToolboxIncompatibleEndpoint("capability not published")),
            ],
            "No Toolbox provider completed the request (",
        ),
        (
            [
                (PRIMARY, ToolboxTimeout("slow")),
                (SECONDARY, ToolboxProviderUnavailable("down")),
            ],
            "No Toolbox endpoint available (",
        ),
    ],
    ids=[
        "contract-then-timeout",
        "timeout-then-contract",
        "http-500-then-timeout",
        "timeout-then-http-500",
        "artifact-not-found-then-timeout",
        "timeout-then-incompatible",
        "timeout-then-unavailable",
    ],
)
def test_unavailable_error_message_reflects_the_causes(
    causes: list[tuple[str, ToolboxError]], prefix: str
) -> None:
    """#700: the shared exception stays generic and keeps every typed cause."""
    error = ToolboxUnavailable(causes)

    message = str(error)
    assert message.startswith(prefix)
    assert "extraction" not in message

    # The causes keep their identity, type and primary-first order.
    assert [exc for _, exc in error.causes] == [exc for _, exc in causes]
    for url, exc in causes:
        assert url in message
        assert type(exc).__name__ in message

    # ``__reduce__`` rebuilds from the causes, so the wording stays consistent.
    restored = pickle.loads(pickle.dumps(error))
    assert type(restored) is ToolboxUnavailable
    assert str(restored) == message
    assert [url for url, _ in restored.causes] == [url for url, _ in causes]
    assert [type(exc) for _, exc in restored.causes] == [
        type(exc) for _, exc in causes
    ]


@pytest.mark.asyncio
async def test_single_endpoint_raises_its_own_error() -> None:
    client = _OcrClient(base_url=PRIMARY)
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(side_effect=httpx.ReadTimeout("slow"))
            with pytest.raises(ToolboxTimeout):
                await client._execute("document.ocr", artifact_id="a1")
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_contract_errors_do_not_fail_over() -> None:
    client = _client()
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(422, json={"detail": "bad"})
            )
            secondary = router.post(SECONDARY + EXECUTE)
            with pytest.raises(ToolboxContractViolation):
                await client._execute("document.ocr", artifact_id="a1")
        assert not secondary.called
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "payload",
    [
        {"detail": "no such artifact"},
        {"code": "item_not_found", "message": "no such artifact"},
    ],
    ids=["legacy", "typed"],
)
async def test_unknown_artifact_is_resent_as_file_when_enabled(payload) -> None:
    client = _client(resend_file_on_missing_artifact=True)
    try:
        with respx.mock() as router:
            route = router.post(PRIMARY + EXECUTE).mock(
                side_effect=[
                    httpx.Response(404, json=payload),
                    httpx.Response(200, json=SUCCEEDED),
                ]
            )
            await client._execute(
                "document.ocr",
                artifact_id="a1",
                upload=("page.png", b"\x89PNG", "image/png"),
            )
        first, second = (call.request.content for call in route.calls)
        assert b"artifact_id=a1" in first
        assert b"artifact_id" not in second and b'filename="page.png"' in second
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_unknown_artifact_is_not_resent_by_default() -> None:
    client = _client()
    try:
        with respx.mock() as router:
            route = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(404, json={"detail": "x"})
            )
            with pytest.raises(ToolboxArtifactNotFound):
                await client._execute(
                    "document.ocr",
                    artifact_id="a1",
                    upload=("page.png", b"\x89PNG", "image/png"),
                )
        assert route.call_count == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_unknown_artifact_without_file_is_raised() -> None:
    client = _client(resend_file_on_missing_artifact=True)
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(404, json={"detail": "x"})
            )
            with pytest.raises(ToolboxArtifactNotFound):
                await client._execute("document.ocr", artifact_id="a1")
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "error"),
    [
        ("capability_not_found", ToolboxCapabilityNotFound),
        ("provider_not_found", ToolboxProviderNotFound),
    ],
    ids=["capability", "provider"],
)
async def test_configuration_404_is_not_retried_failed_over_or_resent(
    code, error, sleeps
) -> None:
    """A typed configuration 404 is final for execution, with retries and resend on (#949)."""
    failed_over = []
    client = _client(
        retries=2,
        resend_file_on_missing_artifact=True,
        on_failover=lambda endpoint, exc: failed_over.append((endpoint.base_url, exc)),
    )
    try:
        with respx.mock(assert_all_called=False) as router:
            primary = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(
                    404, json={"code": code, "message": "not configured"}
                )
            )
            secondary = router.post(SECONDARY + EXECUTE)
            catalog = router.get(SECONDARY + "/v1/capabilities")
            with pytest.raises(error) as caught:
                await client._execute(
                    "document.ocr",
                    artifact_id="a1",
                    upload=("page.png", b"\x89PNG", "image/png"),
                )
        assert type(caught.value) is error
        assert primary.call_count == 1
        assert not secondary.called
        assert not catalog.called
        assert failed_over == []
        assert sleeps == []
        body = primary.calls.last.request.content
        assert b"artifact_id=a1" in body
        assert b'filename="page.png"' not in body
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_endpoint_key_overrides_the_client_key() -> None:
    client = _OcrClient(
        endpoints=(ToolboxEndpoint(PRIMARY, "own"), ToolboxEndpoint(SECONDARY)),
        api_key="shared",
    )
    try:
        with respx.mock() as router:
            _publish_catalog(router, SECONDARY)
            primary = router.post(PRIMARY + EXECUTE).mock(
                side_effect=httpx.ConnectError("refused")
            )
            secondary = router.post(SECONDARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            await client._execute("document.ocr", artifact_id="a1")
        assert primary.calls.last.request.headers["Authorization"] == "Bearer own"
        assert secondary.calls.last.request.headers["Authorization"] == "Bearer shared"
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("catalog", "reason"),
    [
        ({"version": 2}, "cliente espera v1"),
        ({"provider": "mineru-ocr"}, "não registrado"),
        (None, "catálogo da Toolbox indisponível"),
    ],
)
async def test_incompatible_secondary_is_skipped(catalog, reason) -> None:
    client = _client()
    try:
        with respx.mock(assert_all_called=False) as router:
            router.post(PRIMARY + EXECUTE).mock(side_effect=httpx.ConnectError("a"))
            if catalog is None:
                router.get(f"{SECONDARY}/v1/capabilities").mock(
                    side_effect=httpx.ConnectError("b")
                )
            else:
                _publish_catalog(router, SECONDARY, **catalog)
            secondary = router.post(SECONDARY + EXECUTE)
            with pytest.raises(ToolboxUnavailable, match=reason) as info:
                await client._execute("document.ocr", artifact_id="a1")
        assert not secondary.called
        assert isinstance(info.value.causes[1][1], ToolboxIncompatibleEndpoint)
        assert "_Incompatible" not in str(info.value)
        assert str(info.value).startswith("No Toolbox provider completed the request (")
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_primary_is_used_without_reading_any_catalogue() -> None:
    """Only the POST is mocked: a catalogue read would fail as unmocked."""
    client = _client()
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            assert await client._execute("document.ocr", artifact_id="a1") == SUCCEEDED
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_retries_the_same_endpoint_a_bounded_number_of_times(sleeps) -> None:
    client = _OcrClient(base_url=PRIMARY, retries=2, retry_backoff_seconds=1.0)
    try:
        with respx.mock() as router:
            route = router.post(PRIMARY + EXECUTE).mock(
                side_effect=[
                    httpx.ConnectError("a"),
                    httpx.ConnectError("b"),
                    httpx.Response(200, json=SUCCEEDED),
                ]
            )
            assert await client._execute("document.ocr", artifact_id="a1") == SUCCEEDED
        assert route.call_count == 3
        # Exponential with equal jitter: [0.5, 1.0] then [1.0, 2.0].
        assert len(sleeps) == 2
        assert 0.5 <= sleeps[0] <= 1.0 and 1.0 <= sleeps[1] <= 2.0
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_gives_up_after_the_last_retry(sleeps) -> None:
    client = _OcrClient(base_url=PRIMARY, retries=1)
    try:
        with respx.mock() as router:
            route = router.post(PRIMARY + EXECUTE).mock(
                side_effect=httpx.ConnectError("refused")
            )
            with pytest.raises(ToolboxProviderUnavailable):
                await client._execute("document.ocr", artifact_id="a1")
        assert route.call_count == 2
        assert len(sleeps) == 1  # no wait after the last attempt
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_contract_errors_are_not_retried(sleeps) -> None:
    client = _OcrClient(base_url=PRIMARY, retries=3)
    try:
        with respx.mock() as router:
            route = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(422, json={"detail": "bad"})
            )
            with pytest.raises(ToolboxContractViolation):
                await client._execute("document.ocr", artifact_id="a1")
        assert route.call_count == 1
    finally:
        await client.close()


def test_negative_retries_are_refused() -> None:
    with pytest.raises(ValueError, match="retries"):
        _OcrClient(base_url=PRIMARY, retries=-1)
    with pytest.raises(ValueError, match="retry_backoff_seconds"):
        _OcrClient(base_url=PRIMARY, retry_backoff_seconds=-1)


@pytest.mark.asyncio
async def test_on_failover_is_not_called_with_a_single_endpoint() -> None:
    seen: list = []
    client = _OcrClient(base_url=PRIMARY, on_failover=lambda ep, exc: seen.append(ep))
    try:
        with respx.mock() as router:
            router.post(PRIMARY + EXECUTE).mock(side_effect=httpx.ConnectError("a"))
            with pytest.raises(ToolboxProviderUnavailable):
                await client._execute("document.ocr", artifact_id="a1")
        assert seen == []
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_health_fails_over_and_reports_it() -> None:
    seen: list[str] = []
    client = _client(on_failover=lambda ep, exc: seen.append(ep.base_url))
    try:
        with respx.mock() as router:
            router.get(f"{PRIMARY}/v1/health").mock(side_effect=httpx.ConnectError("a"))
            router.get(f"{SECONDARY}/v1/health").mock(
                return_value=httpx.Response(200, json={"status": "ok"})
            )
            assert await client.health() == {"status": "ok"}
        assert seen == [PRIMARY]
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_health_on_a_single_endpoint_raises_its_own_error() -> None:
    client = _OcrClient(base_url=PRIMARY, retries=3)
    try:
        with respx.mock() as router:
            route = router.get(f"{PRIMARY}/v1/health").mock(
                side_effect=httpx.ReadTimeout("slow")
            )
            with pytest.raises(ToolboxTimeout):
                await client.health()
        assert route.call_count == 1  # probes are never retried
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_health_reports_every_cause_when_all_fail() -> None:
    client = _client()
    try:
        with respx.mock() as router:
            router.get(f"{PRIMARY}/v1/health").mock(side_effect=httpx.ConnectError("a"))
            router.get(f"{SECONDARY}/v1/health").mock(
                return_value=httpx.Response(503, json={"detail": "b"})
            )
            with pytest.raises(ToolboxUnavailable) as info:
                await client.health()
        assert [url for url, _ in info.value.causes] == [PRIMARY, SECONDARY]
    finally:
        await client.close()


def test_auth_headers_follow_the_primary_endpoint_key() -> None:
    client = _OcrClient(
        endpoints=(ToolboxEndpoint(PRIMARY, "own"), ToolboxEndpoint(SECONDARY)),
        api_key="shared",
    )
    assert client._auth_headers == {"Authorization": "Bearer own"}


PDF = b"%PDF-1.7 test"
PDF_ID = "sha256:" + hashlib.sha256(PDF).hexdigest()


def test_artifact_ref_rejects_malformed_ids() -> None:
    assert ArtifactRef.parse(PDF_ID).digest == PDF_ID.removeprefix("sha256:")
    with pytest.raises(ToolboxContractViolation, match="Malformed"):
        ArtifactRef.parse("not-a-digest")


@pytest.mark.asyncio
async def test_download_verifies_and_writes_atomically(tmp_path: Path) -> None:
    destination = tmp_path / "out.pdf"
    with respx.mock() as router:
        router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").mock(
            return_value=httpx.Response(200, content=PDF)
        )
        async with httpx.AsyncClient(base_url=PRIMARY) as http:
            await download_artifact(
                http, ArtifactRef.parse(PDF_ID), destination, magic=b"%PDF-"
            )
    assert destination.read_bytes() == PDF
    assert list(tmp_path.iterdir()) == [destination]


async def _download(tmp_path: Path, ref: ArtifactRef, content: bytes, magic):
    with respx.mock() as router:
        router.get(f"{PRIMARY}/v1/artifacts/{ref.artifact_id}").mock(
            return_value=httpx.Response(200, content=content)
        )
        async with httpx.AsyncClient(base_url=PRIMARY) as http:
            await download_artifact(http, ref, tmp_path / "out.pdf", magic=magic)


@pytest.mark.asyncio
async def test_download_rejects_content_that_does_not_hash_to_the_id(
    tmp_path: Path,
) -> None:
    with pytest.raises(ToolboxContractViolation, match="does not match"):
        await _download(tmp_path, ArtifactRef.parse(PDF_ID), b"%PDF-cut", None)
    assert not any(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_download_rejects_unexpected_magic(tmp_path: Path) -> None:
    with pytest.raises(ToolboxContractViolation, match="does not start"):
        await _download(tmp_path, ArtifactRef.parse(PDF_ID), PDF, b"\x89PNG")
    assert not any(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_artifact_is_downloaded_from_the_endpoint_that_served_the_call(
    tmp_path: Path,
) -> None:
    client = _client()
    destination = tmp_path / "out.pdf"
    try:
        with respx.mock() as router:
            _publish_catalog(router, SECONDARY)
            router.post(PRIMARY + EXECUTE).mock(side_effect=httpx.ConnectError("a"))
            router.post(SECONDARY + EXECUTE).mock(
                return_value=httpx.Response(
                    200, json={"status": "succeeded", "document": {"artifact_id": PDF_ID}}
                )
            )
            secondary_get = router.get(f"{SECONDARY}/v1/artifacts/{PDF_ID}").mock(
                return_value=httpx.Response(200, content=PDF)
            )
            http, result = await client._execute_on("document.ocr", artifact_id="a1")
            ref = ArtifactRef.parse(result["document"]["artifact_id"])
            await download_artifact(http, ref, destination, magic=b"%PDF-")
        assert secondary_get.called
        assert destination.read_bytes() == PDF
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mock", "error"),
    [
        ({"side_effect": httpx.ReadTimeout("slow")}, ToolboxTimeout),
        ({"side_effect": httpx.ConnectError("refused")}, ToolboxProviderUnavailable),
        (
            {"return_value": httpx.Response(404, json={"detail": "gone"})},
            ToolboxArtifactNotFound,
        ),
    ],
)
async def test_download_maps_toolbox_failures(tmp_path: Path, mock, error) -> None:
    with respx.mock() as router:
        router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").mock(**mock)
        async with httpx.AsyncClient(base_url=PRIMARY) as http:
            with pytest.raises(error):
                await download_artifact(
                    http, ArtifactRef.parse(PDF_ID), tmp_path / "out.pdf"
                )
    assert not any(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_download_reports_the_digest_before_the_magic(tmp_path: Path) -> None:
    with pytest.raises(ToolboxContractViolation, match="does not match"):
        await _download(tmp_path, ArtifactRef.parse(PDF_ID), b"not a pdf", b"%PDF-")
    assert not any(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_download_into_a_missing_directory_is_a_local_error(
    tmp_path: Path,
) -> None:
    with respx.mock() as router:
        router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").mock(
            return_value=httpx.Response(200, content=PDF)
        )
        async with httpx.AsyncClient(base_url=PRIMARY) as http:
            with pytest.raises(FileNotFoundError):
                await download_artifact(
                    http, ArtifactRef.parse(PDF_ID), tmp_path / "missing" / "out.pdf"
                )


@pytest.mark.asyncio
@pytest.mark.parametrize("secondary_status", [200, 404, 503, "timeout"])
async def test_artifact_download_searches_another_endpoint_after_not_found(
    tmp_path, secondary_status
):
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient

    client = ToolboxArtifactClient(endpoints=[PRIMARY, SECONDARY], retries=0)
    destination = tmp_path / "result.pdf"
    destination.write_bytes(b"previous complete file")
    try:
        with respx.mock() as router:
            router.get(SECONDARY + "/v1/capabilities").respond(
                200,
                json=[{"id": "artifact.retrieve", "version": 1}],
            )
            router.get(SECONDARY + "/v1/providers").respond(200, json=[])
            first = router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").respond(
                404, json={"code": "artifact_not_found"}
            )
            second = router.get(f"{SECONDARY}/v1/artifacts/{PDF_ID}")
            if secondary_status == 200:
                second.respond(200, content=PDF)
                await client.download(PDF_ID, destination, magic=b"%PDF-")
                assert destination.read_bytes() == PDF
            else:
                if secondary_status == "timeout":
                    second.mock(side_effect=httpx.ReadTimeout("secondary timed out"))
                else:
                    second.respond(secondary_status, json={"code": "artifact_not_found"})
                error = (
                    ToolboxArtifactNotFound
                    if secondary_status == 404
                    else ToolboxUnavailable
                )
                with pytest.raises(error) as caught:
                    await client.download(PDF_ID, destination, magic=b"%PDF-")
                if secondary_status == "timeout":
                    assert isinstance(caught.value.causes[0][1], ToolboxArtifactNotFound)
                    assert isinstance(caught.value.causes[1][1], ToolboxTimeout)
                    assert str(caught.value).startswith(
                        "No Toolbox provider completed the request ("
                    )
                    assert "extraction" not in str(caught.value)
                assert destination.read_bytes() == b"previous complete file"
            assert first.call_count == second.call_count == 1
            assert list(tmp_path.iterdir()) == [destination]
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code", ["capability_not_found", "provider_not_found", "item_not_found"],
    ids=["capability", "provider", "item"],
)
async def test_artifact_download_searches_another_endpoint_after_a_typed_404(
    tmp_path, code
):
    """ADR-0014's 404 rule also covers a typed configuration answer on the artifact route (#949)."""
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient

    client = ToolboxArtifactClient(endpoints=[PRIMARY, SECONDARY], retries=0)
    destination = tmp_path / "result.pdf"
    try:
        with respx.mock() as router:
            router.get(SECONDARY + "/v1/capabilities").respond(
                200, json=[{"id": "artifact.retrieve", "version": 1}]
            )
            router.get(SECONDARY + "/v1/providers").respond(200, json=[])
            first = router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").respond(
                404, json={"code": code, "message": "not configured"}
            )
            second = router.get(f"{SECONDARY}/v1/artifacts/{PDF_ID}").respond(
                200, content=PDF
            )
            await client.download(PDF_ID, destination, magic=b"%PDF-")
        assert destination.read_bytes() == PDF
        assert first.call_count == second.call_count == 1
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_not_found_beside_an_incompatible_endpoint_stays_not_found(tmp_path):
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient

    client = ToolboxArtifactClient(endpoints=[PRIMARY, SECONDARY], retries=0)
    try:
        with respx.mock() as router:
            router.get(SECONDARY + "/v1/capabilities").respond(200, json=[])
            router.get(SECONDARY + "/v1/providers").respond(200, json=[])
            router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").respond(
                404, json={"detail": "no such artifact"}
            )
            with pytest.raises(ToolboxArtifactNotFound, match="no such artifact"):
                await client.download(PDF_ID, tmp_path / "out.pdf", magic=b"%PDF-")
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_not_found_everywhere_keeps_each_endpoint_detail(tmp_path):
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient

    client = ToolboxArtifactClient(endpoints=[PRIMARY, SECONDARY], retries=0)
    try:
        with respx.mock() as router:
            router.get(SECONDARY + "/v1/capabilities").respond(
                200, json=[{"id": "artifact.retrieve", "version": 1}]
            )
            router.get(SECONDARY + "/v1/providers").respond(200, json=[])
            router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").respond(
                404, json={"detail": "missing on a"}
            )
            router.get(f"{SECONDARY}/v1/artifacts/{PDF_ID}").respond(
                404, json={"detail": "missing on b"}
            )
            with pytest.raises(ToolboxArtifactNotFound) as caught:
                await client.download(PDF_ID, tmp_path / "out.pdf", magic=b"%PDF-")
        assert "missing on a" in str(caught.value)
        assert "missing on b" in str(caught.value)
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_successful_but_corrupt_download_is_not_retried_on_another_endpoint(
    tmp_path,
):
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient

    client = ToolboxArtifactClient(endpoints=[PRIMARY, SECONDARY], retries=0)
    destination = tmp_path / "result.pdf"
    try:
        with respx.mock(assert_all_called=False) as router:
            router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").respond(
                200, content=b"corrupt"
            )
            second = router.get(f"{SECONDARY}/v1/artifacts/{PDF_ID}").respond(
                200, content=PDF
            )
            with pytest.raises(ToolboxContractViolation):
                await client.download(PDF_ID, destination)
            assert not second.called
            assert not destination.exists()
    finally:
        await client.close()


# --- no silent cross-authority failover after admission is uncertain (#639) --
#
# These are automated regression tests for the ratified decision that an
# identified operation (``operation_context`` carrying ``authority_id``) must
# never silently retry on another independent Toolbox deployment once an
# attempt reached its bound authority, even for an idempotent capability that
# would normally fail over (see ``test_fails_over_when_an_instance_cannot_serve``
# above). The Core's journal, not the SDK, decides what happens to an
# admission whose outcome is uncertain.


@pytest.mark.asyncio
async def test_a_call_pinned_to_an_unconfigured_authority_never_dispatches() -> None:
    client = _client()
    try:
        with respx.mock(assert_all_called=False) as router:
            primary = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            with operation_context("task", "op-1", authority_id="http://elsewhere.test"):
                with pytest.raises(ToolboxAuthorityMismatch):
                    await client._execute_on("document.ocr", artifact_id="a1")
            assert not primary.called
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_once_dispatched_an_identified_operation_never_fails_over_even_when_idempotent() -> None:
    """Same outage as ``test_fails_over_when_an_instance_cannot_serve``, but
    for an identified operation pinned to the primary authority: the timeout
    must be raised, not silently retried on the secondary deployment."""
    client = _client()
    try:
        with respx.mock(assert_all_called=False) as router:
            primary = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(504, json={"detail": "slow"})
            )
            secondary = router.post(SECONDARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            with operation_context("task", "op-2", authority_id=PRIMARY):
                with pytest.raises(ToolboxTimeout):
                    await client._execute_on("document.ocr", artifact_id="a1")
            assert primary.called
            assert not secondary.called
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_an_authority_replaced_at_the_same_url_is_not_treated_as_the_same_authority() -> None:
    """#1084 AR-02: pinning must compare the endpoint's opaque authority
    identity, not its ``base_url`` -- so a same-URL authority replacement
    (e.g. a redeploy at a stable load-balancer address) is refused rather
    than silently admitted as a continuation of the old authority."""
    client = _OcrClient(
        endpoints=[ToolboxEndpoint(PRIMARY, authority_id="authority-new")], retries=0
    )
    try:
        with respx.mock(assert_all_called=False) as router:
            route = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            # The operation was admitted under "authority-old" -- a prior
            # deployment that happened to share this same base_url.
            with operation_context("task", "op-3", authority_id="authority-old"):
                with pytest.raises(ToolboxAuthorityMismatch):
                    await client._execute_on("document.ocr", artifact_id="a1")
            assert not route.called
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_an_endpoint_s_authority_id_defaults_to_its_base_url_until_632() -> None:
    """Documents the interim default (#1084 AR-02): with no explicit
    ``authority_id``, pinning to the base_url still works exactly as before,
    since the two are the same value pending #632's verified identity."""
    client = _client()
    try:
        with respx.mock(assert_all_called=False) as router:
            route = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            with operation_context("task", "op-4", authority_id=PRIMARY):
                http, result = await client._execute_on("document.ocr", artifact_id="a1")
            assert result == SUCCEEDED
            assert route.called
            assert str(http.base_url).rstrip("/") == PRIMARY
    finally:
        await client.close()


# --- live-verified AR-02 confirmation (#1084/#1085 reconciliation) --------
#
# ``operation_context(..., verify_authority=True)`` opts a call into the
# full probe/confirm done unconditionally inside ``_with_failover`` --
# never merely a side effect of an optional ``on_before_attempt`` hook --
# recovering the expected identity from the journal-sourced
# ``authority_id`` and refusing whenever it cannot be positively confirmed.
# The default (``verify_authority=False``, every test above) is completely
# unaffected: this is additive, opt-in behaviour.


def _confirms(router: respx.MockRouter, base_url: str, authority_id: str) -> None:
    router.get(f"{base_url}/v1/operations/authority").mock(
        return_value=httpx.Response(
            200, headers={AUTHORITY_ID_HEADER: authority_id}, json={}
        )
    )


@pytest.mark.asyncio
async def test_first_admission_probes_and_binds_the_confirmed_authority() -> None:
    client = _OcrClient(base_url=PRIMARY)
    try:
        with respx.mock() as router:
            _confirms(router, PRIMARY, "store-abc")
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-abc"}, json=SUCCEEDED)
            )
            with operation_context("task", "op-5", verify_authority=True):
                result = await client._execute("document.ocr", artifact_id="a1")
            assert result == SUCCEEDED
            # The real attempt is already made under the confirmed identity,
            # not merely probed and discarded.
            assert (
                execute.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER]
                == "store-abc"
            )
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_resuming_under_the_same_confirmed_authority_succeeds() -> None:
    client = _OcrClient(base_url=PRIMARY)
    try:
        with respx.mock() as router:
            _confirms(router, PRIMARY, "store-abc")
            router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-abc"}, json=SUCCEEDED)
            )
            with operation_context(
                "task", "op-6", authority_id="store-abc", verify_authority=True
            ):
                result = await client._execute("document.ocr", artifact_id="a1")
            assert result == SUCCEEDED
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_confirmed_different_authority_is_refused_before_dispatch() -> None:
    client = _client()  # a replacement never authorizes the independent secondary
    try:
        with respx.mock(assert_all_called=False) as router:
            _confirms(router, PRIMARY, "store-new")
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-abc"}, json=SUCCEEDED)
            )
            with operation_context(
                "task", "op-7", authority_id="store-old", verify_authority=True
            ):
                with pytest.raises(ToolboxAuthoritySubstituted):
                    await client._execute("document.ocr", artifact_id="a1")
            assert not execute.called
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "probe_mock",
    [
        {"side_effect": httpx.ReadTimeout("slow")},
        {"side_effect": httpx.ConnectError("refused")},
        {"return_value": httpx.Response(401, json={})},
        {"return_value": httpx.Response(200, json={})},  # reachable, undisclosed
        {"return_value": httpx.Response(200, json={"authority_id": "UNKNOWN"})},
    ],
    ids=["timeout", "unreachable", "unauthorized", "undisclosed", "unknown"],
)
async def test_an_unconfirmable_probe_refuses_without_dispatching(probe_mock) -> None:
    client = _client()  # two configured endpoints
    try:
        with respx.mock(assert_all_called=False) as router:
            router.get(f"{PRIMARY}/v1/operations/authority").mock(**probe_mock)
            primary_execute = router.post(PRIMARY + EXECUTE)
            secondary_execute = router.post(SECONDARY + EXECUTE).mock(
                return_value=httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-abc"}, json=SUCCEEDED)
            )
            with operation_context(
                "task", "op-8", authority_id="store-old", verify_authority=True
            ):
                with pytest.raises(ToolboxAuthorityUnconfirmed):
                    await client._execute("document.ocr", artifact_id="a1")
            # Never dispatched on the primary, and -- crucially -- never
            # silently failed over to the independent secondary either.
            assert not primary_execute.called
            assert not secondary_execute.called
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_a_race_between_the_probe_and_the_real_attempt_is_still_caught() -> None:
    """The endpoint confirms ``store-a`` at the pre-flight probe, but the
    *actual* dispatched attempt's own response discloses ``store-b`` --
    caught here even though the earlier probe already succeeded."""
    client = _OcrClient(base_url=PRIMARY)
    try:
        with respx.mock() as router:
            _confirms(router, PRIMARY, "store-a")
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(
                    200,
                    headers={AUTHORITY_ID_HEADER: "store-b"},
                    json=SUCCEEDED,
                )
            )
            with operation_context("task", "op-9", verify_authority=True):
                with pytest.raises(ToolboxAuthoritySubstituted):
                    await client._execute("document.ocr", artifact_id="a1")
            assert execute.called
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_verify_authority_defaults_to_false_and_changes_nothing() -> None:
    """A legacy Toolbox never blocks a call that did not ask for verification."""
    client = _OcrClient(base_url=PRIMARY)
    try:
        with respx.mock() as router:
            # No ``/v1/operations/authority`` route is registered at all: a probe call
            # would error as unmocked, so this also proves none was made.
            execute = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            with operation_context("task", "op-10"):
                result = await client._execute("document.ocr", artifact_id="a1")
            assert result == SUCCEEDED
            assert execute.called
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", [None, "UNKNOWN", "store-replacement"])
async def test_unverified_attempt_result_never_fails_over(identity):
    error = ToolboxAuthoritySubstituted if identity == "store-replacement" else ToolboxAuthorityUnconfirmed
    client = _client()
    try:
        with respx.mock() as router:
            _confirms(router, PRIMARY, "store-abc")
            execute = router.post(PRIMARY + EXECUTE).respond(
                200, headers={} if identity is None else {AUTHORITY_ID_HEADER: identity}, json=SUCCEEDED
            )
            with operation_context("task", "response-refusal", verify_authority=True):
                with pytest.raises(error):
                    await client._execute("document.ocr", artifact_id="a1")
            assert execute.call_count == 1
            assert len(router.calls) == 2  # discovery + primary; no independent authority
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_authority_probe_logs_diagnostic_build_fields(caplog):
    import logging

    client = _OcrClient(base_url=PRIMARY)
    try:
        with caplog.at_level(logging.DEBUG, logger="acessilia_sdk.toolbox.client"), respx.mock() as router:
            router.get(f"{PRIMARY}/v1/operations/authority").respond(
                200, json={"authority_id": "store-logged", "version": "1.2", "git_commit": "abc"},
            )
            router.post(PRIMARY + EXECUTE).respond(
                200, headers={AUTHORITY_ID_HEADER: "store-logged"}, json=SUCCEEDED,
            )
            with operation_context("task", "logged", verify_authority=True):
                await client._execute("document.ocr", artifact_id="a1")
        assert "outcome=confirmed authority=store-logged diagnostic_fingerprint=1.2|abc|" in caplog.text
    finally:
        await client.close()


# i18n (#1120): client.py routes its caller-facing text through
# acessilia_sdk.i18n (en default, pt-BR translation); the exception types and
# conditions above are unchanged, only the wording.


@contextlib.contextmanager
def _locale(name: str) -> Iterator[None]:
    token = set_request_locale(name)
    try:
        yield
    finally:
        reset_request_locale(token)


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Pass exactly one of base_url or endpoints"),
        ("pt_BR", "Informe exatamente um entre base_url ou endpoints"),
    ],
)
def test_init_pins_the_base_url_xor_endpoints_wording(locale, expected) -> None:
    with _locale(locale), pytest.raises(ValueError) as info:
        _OcrClient()
    assert str(info.value) == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "retries must be zero or positive"),
        ("pt_BR", "retries deve ser zero ou positivo"),
    ],
)
def test_init_pins_the_negative_retries_wording(locale, expected) -> None:
    with _locale(locale), pytest.raises(ValueError) as info:
        _client(retries=-1)
    assert str(info.value) == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "retry_backoff_seconds must be zero or positive"),
        ("pt_BR", "retry_backoff_seconds deve ser zero ou positivo"),
    ],
)
def test_init_pins_the_negative_backoff_wording(locale, expected) -> None:
    with _locale(locale), pytest.raises(ValueError) as info:
        _client(retry_backoff_seconds=-1)
    assert str(info.value) == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "At least one Toolbox endpoint is required"),
        ("pt_BR", "É necessário ao menos um endpoint da Toolbox"),
    ],
)
def test_normalize_endpoints_pins_the_empty_list_wording(locale, expected) -> None:
    with _locale(locale), pytest.raises(ValueError) as info:
        _OcrClient(endpoints=[])
    assert str(info.value) == expected


@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Toolbox endpoints must be URLs or ToolboxEndpoint, got 1"),
        ("pt_BR", "Os endpoints da Toolbox devem ser URLs ou ToolboxEndpoint; recebido 1"),
    ],
)
def test_normalize_endpoints_pins_the_wrong_type_wording(locale, expected) -> None:
    with _locale(locale), pytest.raises(TypeError) as info:
        _OcrClient(endpoints=[1])
    assert str(info.value) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "document.ocr: Toolbox catalog unavailable"),
        ("pt_BR", "document.ocr: catálogo da Toolbox indisponível"),
    ],
)
async def test_incompatible_secondary_pins_its_wording_and_keeps_its_type(
    locale, expected
) -> None:
    """Also covers the acceptance criteria: the type stays ``ToolboxIncompatibleEndpoint``
    (wrapped in ``ToolboxUnavailable.causes``) across both locales, only the wording moves."""
    client = _client()
    try:
        with _locale(locale), respx.mock(assert_all_called=False) as router:
            router.post(PRIMARY + EXECUTE).mock(side_effect=httpx.ConnectError("a"))
            router.get(f"{SECONDARY}/v1/capabilities").mock(side_effect=httpx.ConnectError("b"))
            with pytest.raises(ToolboxUnavailable) as info:
                await client._execute("document.ocr", artifact_id="a1")
        cause = info.value.causes[1][1]
        assert isinstance(cause, ToolboxIncompatibleEndpoint)
        assert str(cause) == expected
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Timeout checking the Toolbox's health: {e}"),
        ("pt_BR", "Timeout ao verificar health da Toolbox: {e}"),
    ],
)
async def test_health_pins_the_timeout_wording(locale, expected) -> None:
    client = _OcrClient(base_url=PRIMARY)
    try:
        with _locale(locale), respx.mock() as router:
            router.get(f"{PRIMARY}/v1/health").mock(side_effect=httpx.ReadTimeout("slow"))
            with pytest.raises(ToolboxTimeout) as info:
                await client.health()
        assert str(info.value) == expected.format(e=info.value.__cause__)
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "document.ocr needs a provider"),
        ("pt_BR", "document.ocr precisa de um provider"),
    ],
)
async def test_execute_on_pins_the_needs_a_provider_wording(locale, expected) -> None:
    client = ToolboxCapabilityClient(endpoints=[PRIMARY])
    try:
        with _locale(locale), pytest.raises(ValueError) as info:
            await client._execute_on("document.ocr", artifact_id="a1")
        assert str(info.value) == expected
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Timed out on GET /v1/artifacts/x: {e}"),
        ("pt_BR", "Tempo esgotado em GET /v1/artifacts/x: {e}"),
    ],
)
async def test_request_on_pins_the_timeout_wording(locale, expected) -> None:
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient

    client = ToolboxArtifactClient(base_url=PRIMARY)
    try:
        with respx.mock() as router:
            router.get(f"{PRIMARY}/v1/artifacts/x").mock(side_effect=httpx.ReadTimeout("slow"))
            with _locale(locale), pytest.raises(ToolboxTimeout) as info:
                await client._request_on(
                    "GET", "/v1/artifacts/x", capability_id="artifact.retrieve"
                )
        assert str(info.value) == expected.format(e=info.value.__cause__)
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "document.ocr is not a registered REST capability"),
        ("pt_BR", "document.ocr não é uma capacidade REST registrada"),
    ],
)
async def test_rest_with_failover_pins_the_unregistered_capability_wording(
    locale, expected
) -> None:
    async def unreachable(http: httpx.AsyncClient) -> None:
        raise AssertionError("unreachable")

    client = _client()
    try:
        with _locale(locale), pytest.raises(ToolboxCapabilityError) as info:
            await client._rest_with_failover("document.ocr", unreachable)
        assert str(info.value) == expected
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "expected"),
    [
        ("en_US", "Operation 'op-1' is bound to authority 'http://elsewhere.test', which "
         "is not among configured authorities ['http://toolbox-a.test', "
         "'http://toolbox-b.test']"),
        ("pt_BR", "A operação 'op-1' está vinculada à autoridade 'http://elsewhere.test', "
         "que não está entre as autoridades configuradas ['http://toolbox-a.test', "
         "'http://toolbox-b.test']"),
    ],
)
async def test_select_targets_pins_the_authority_mismatch_wording(locale, expected) -> None:
    client = _client()
    try:
        with respx.mock(assert_all_called=False) as router:
            primary = router.post(PRIMARY + EXECUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            with operation_context("task", "op-1", authority_id="http://elsewhere.test"):
                with _locale(locale), pytest.raises(ToolboxAuthorityMismatch) as info:
                    await client._execute_on("document.ocr", artifact_id="a1")
            assert not primary.called
        assert str(info.value) == expected
    finally:
        await client.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "prefix"),
    [
        ("en_US", "Artifact not found on any configured endpoint ("),
        ("pt_BR", "Artefato não encontrado em nenhum endpoint configurado ("),
    ],
)
async def test_missing_artifact_error_pins_its_wrapper_wording(locale, prefix, tmp_path) -> None:
    """The ``{details}`` interior is untranslated transport.py text, out of #1120's
    scope; this pins only the wrapper :func:`_missing_artifact_error` adds."""
    from acessilia_sdk.toolbox.clients import ToolboxArtifactClient

    client = ToolboxArtifactClient(endpoints=[PRIMARY, SECONDARY], retries=0)
    try:
        with respx.mock() as router:
            router.get(SECONDARY + "/v1/capabilities").respond(
                200, json=[{"id": "artifact.retrieve", "version": 1}]
            )
            router.get(SECONDARY + "/v1/providers").respond(200, json=[])
            router.get(f"{PRIMARY}/v1/artifacts/{PDF_ID}").respond(
                404, json={"detail": "missing on a"}
            )
            router.get(f"{SECONDARY}/v1/artifacts/{PDF_ID}").respond(
                404, json={"detail": "missing on b"}
            )
            with _locale(locale), pytest.raises(ToolboxArtifactNotFound) as caught:
                await client.download(PDF_ID, tmp_path / "out.pdf", magic=b"%PDF-")
    finally:
        await client.close()
    message = str(caught.value)
    assert message.startswith(prefix)
    assert message.endswith(")")
    assert PRIMARY in message and SECONDARY in message
