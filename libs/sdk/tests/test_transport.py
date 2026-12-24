"""execute_capability: allowlist, wire format and envelope validation."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import (
    FAILOVER_ERRORS,
    TOOLBOX_CAPABILITIES,
    ToolboxArtifactNotFound,
    ToolboxAuthenticationError,
    ToolboxCapabilityClient,
    ToolboxCapabilityError,
    ToolboxCapabilityNotFound,
    ToolboxContractViolation,
    ToolboxDatasetNotFound,
    ToolboxError,
    ToolboxInvalidInput,
    ToolboxItemNotFound,
    ToolboxOperationCancelled,
    ToolboxOperationNotFound,
    ToolboxProviderExecutionFailed,
    ToolboxProviderNotBound,
    ToolboxProviderNotFound,
    ToolboxProviderUnavailable,
    ToolboxSplitNotFound,
    ToolboxTimeout,
    ToolboxUploadTooLarge,
    errors as toolbox_errors,
    execute_capability,
    raise_for_error,
)

BASE_URL = "http://toolbox.test"
OCR_ROUTE = f"{BASE_URL}/v1/capabilities/document.ocr:execute"
SUCCEEDED = {"status": "succeeded", "document": {}}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("capability_id", "message"),
    [
        ("music.omr", "não registrada"),
        ("dataset.sync", "não é executada via :execute"),
    ],
)
async def test_refuses_capabilities_outside_the_allowlist(
    capability_id: str, message: str
) -> None:
    with respx.mock(assert_all_called=False) as router:
        route = router.post(url__regex=r".*")
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with pytest.raises(ToolboxCapabilityError, match=message):
                await execute_capability(
                    http,
                    capability_id,
                    provider="any",
                    upload=("x.txt", b"x", "text/plain"),
                )
        assert not route.called


@pytest.mark.asyncio
async def test_requires_an_input() -> None:
    async with httpx.AsyncClient(base_url=BASE_URL) as http:
        with pytest.raises(ValueError, match="file_path ou artifact_id"):
            await execute_capability(http, "document.ocr", provider="p")


@pytest.mark.asyncio
async def test_artifact_request_sends_form_fields() -> None:
    with respx.mock() as router:
        route = router.post(OCR_ROUTE).mock(
            return_value=httpx.Response(200, json=SUCCEEDED)
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            await execute_capability(
                http,
                "document.ocr",
                provider="docling-ocr",
                artifact_id="a1",
                language="pt-BR",
                parameters={"force_ocr": True},
                no_cache=True,
            )
    body = route.calls.last.request.content.decode()
    form = dict(item.split("=", 1) for item in body.split("&"))
    assert form["artifact_id"] == "a1"
    assert form["provider"] == "docling-ocr"
    assert form["language"] == "pt-BR"
    assert form["no_cache"] == "true"
    # The exact contract version the SDK was written against.
    assert form["version"] == str(TOOLBOX_CAPABILITIES["document.ocr"].contract_version)
    assert json.loads(httpx.QueryParams(body)["parameters"]) == {"force_ocr": True}


@pytest.mark.asyncio
async def test_file_upload_uses_the_extension_media_type(tmp_path: Path) -> None:
    source = tmp_path / "page.png"
    source.write_bytes(b"\x89PNG")
    with respx.mock() as router:
        route = router.post(OCR_ROUTE).mock(
            return_value=httpx.Response(200, json=SUCCEEDED)
        )
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            await execute_capability(
                http, "document.ocr", provider="p", file_path=source
            )
    body = route.calls.last.request.content
    assert b'filename="page.png"' in body
    assert b"Content-Type: image/png" in body


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("response", "error", "message"),
    [
        (httpx.Response(200, text="<html>proxy</html>"), ToolboxContractViolation, "JSON válido"),
        (httpx.Response(200, json=["x"]), ToolboxContractViolation, "objeto JSON"),
        (httpx.Response(200, json={"status": "failed"}), ToolboxContractViolation, "OCR falhou"),
        (httpx.Response(401, json={"detail": "no"}), ToolboxAuthenticationError, "Autenticação"),
        (httpx.Response(404, json={"detail": "x"}), ToolboxArtifactNotFound, "não encontrado"),
        (
            httpx.Response(404, json={"code": "artifact_not_found", "message": "gone"}),
            ToolboxArtifactNotFound,
            "gone",
        ),
        (
            httpx.Response(404, json={"code": "capability_not_found", "message": "unknown capability"}),
            ToolboxCapabilityNotFound,
            "Capability not found",
        ),
        (
            httpx.Response(404, json={"code": "provider_not_found", "message": "unknown provider"}),
            ToolboxProviderNotFound,
            "Provider not found",
        ),
        (
            httpx.Response(404, json={"code": "dataset_not_found", "message": "legacy gap"}),
            ToolboxDatasetNotFound,
            "Dataset not found",
        ),
        (httpx.Response(404, text="<html>proxy</html>"), ToolboxArtifactNotFound, "html"),
        (httpx.Response(404, json=["x"]), ToolboxArtifactNotFound, r"\[\"x\"\]"),
        (httpx.Response(502, json={"detail": "gateway"}), ToolboxProviderUnavailable, "gateway"),
        (
            httpx.Response(
                502,
                json={"code": "provider_execution_failed", "message": "mineru-api rejected the document"},
            ),
            ToolboxProviderExecutionFailed,
            "Erro HTTP 502.*mineru-api rejected the document",
        ),
        (httpx.Response(503, json={"detail": "x"}), ToolboxProviderUnavailable, "indisponível"),
        (
            httpx.Response(400, json={"code": "invalid_input", "message": "LaTeX rejected"}),
            ToolboxInvalidInput,
            "Entrada inválida.*LaTeX rejected",
        ),
        (
            httpx.Response(400, json={"code": "capability_not_found", "message": "x"}),
            ToolboxCapabilityNotFound,
            "Capability not found",
        ),
        (
            httpx.Response(400, json={"code": "provider_not_found", "message": "x"}),
            ToolboxProviderNotFound,
            "Provider not found",
        ),
    ],
)
async def test_maps_failures_to_toolbox_errors(response, error, message) -> None:
    with respx.mock() as router:
        router.post(OCR_ROUTE).mock(return_value=response)
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with pytest.raises(error, match=message):
                await execute_capability(
                    http, "document.ocr", provider="p", artifact_id="a1"
                )


def test_every_published_toolbox_code_has_a_deliberate_mapping() -> None:
    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "toolbox_error_codes.json").read_text(
            encoding="utf-8"
        )
    )
    entries = fixture["entries"]
    typed = {
        (entry["status"], entry["code"]): getattr(toolbox_errors, entry["expected"])
        for entry in entries
        if entry["expected"] != "ToolboxError"
        and entry.get("policy") not in ("status", "code")
    }
    from acessilia_sdk.toolbox.transport import _CODED_ERRORS

    assert set(_CODED_ERRORS) == set(typed)
    for entry in entries:
        error = getattr(toolbox_errors, entry["expected"])
        response = httpx.Response(
            entry["status"], json={"code": entry["code"], "message": "mapped"}
        )
        with pytest.raises(error) as caught:
            raise_for_error(response, "contract")
        assert type(caught.value) is error, entry


def test_the_two_published_413_codes_share_one_deliberate_type() -> None:
    """A capability's own ceiling is not a new error (A11yDevs/acessilia-toolbox#311).

    ``payload_too_large`` reports a tighter, capability-level input ceiling
    that the Toolbox publishes apart from the deployment-wide
    ``upload_too_large`` cap. In the SDK both refuse the extent of the request
    with the same typed answer -- the shared type is the decision, not an
    oversight -- while the raised label keeps the two answers distinguishable
    and neither becomes retry or failover eligible.
    """
    labels = {}
    for code in ("upload_too_large", "payload_too_large"):
        response = httpx.Response(413, json={"code": code, "message": "limit"})
        with pytest.raises(ToolboxUploadTooLarge) as caught:
            raise_for_error(response, "pdf.render@3")
        assert type(caught.value) is ToolboxUploadTooLarge
        labels[code] = str(caught.value)

    assert labels["upload_too_large"].startswith("Upload too large")
    assert labels["payload_too_large"].startswith("Payload too large")
    assert not issubclass(ToolboxUploadTooLarge, FAILOVER_ERRORS)


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (404, "upload_too_large", ToolboxArtifactNotFound),
        (404, "payload_too_large", ToolboxArtifactNotFound),
        (400, "dataset_not_found", ToolboxCapabilityError),
        (404, "operation_cancelled", ToolboxArtifactNotFound),
    ],
)
def test_an_incompatible_status_code_pair_does_not_gain_a_typed_class(
    status: int, code: str, error: type[ToolboxError]
) -> None:
    response = httpx.Response(status, json={"code": code, "message": "mismatched"})
    with pytest.raises(error) as caught:
        raise_for_error(response, "contract")
    assert type(caught.value) is error


@pytest.mark.parametrize(
    "error",
    [
        ToolboxDatasetNotFound,
        ToolboxSplitNotFound,
        ToolboxItemNotFound,
        ToolboxOperationCancelled,
        ToolboxOperationNotFound,
        ToolboxProviderNotBound,
        ToolboxUploadTooLarge,
    ],
)
def test_new_typed_errors_are_not_failover_errors(error: type[ToolboxError]) -> None:
    assert not issubclass(error, FAILOVER_ERRORS)


def test_missing_capability_and_provider_are_not_retried_or_failed_over() -> None:
    """A 404 capability/provider is a configuration answer, not a transient one (#949)."""
    for error in (ToolboxCapabilityNotFound, ToolboxProviderNotFound):
        assert not any(issubclass(error, candidate) for candidate in FAILOVER_ERRORS)
        assert issubclass(error, ToolboxCapabilityError)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        (httpx.ReadTimeout("slow"), ToolboxTimeout),
        (httpx.ConnectError("refused"), ToolboxProviderUnavailable),
    ],
)
async def test_maps_transport_failures(side_effect, error) -> None:
    with respx.mock() as router:
        router.post(OCR_ROUTE).mock(side_effect=side_effect)
        async with httpx.AsyncClient(base_url=BASE_URL) as http:
            with pytest.raises(error):
                await execute_capability(
                    http, "document.ocr", provider="p", artifact_id="a1"
                )


class _OcrClient(ToolboxCapabilityClient):
    provider_key = "toolbox_ocr_provider"


@pytest.mark.asyncio
async def test_client_uses_the_registry_default_and_sends_the_key() -> None:
    client = _OcrClient(base_url=BASE_URL + "/", api_key="secret")
    try:
        assert client.base_url == BASE_URL
        assert client.provider == "docling-ocr"
        with respx.mock() as router:
            route = router.post(OCR_ROUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            await client._execute("document.ocr", artifact_id="a1")
        request = route.calls.last.request
        assert request.headers["Authorization"] == "Bearer secret"
        assert b"provider=docling-ocr" in request.content
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_client_without_key_sends_no_authorization() -> None:
    client = _OcrClient(base_url=BASE_URL, provider="mineru-ocr")
    try:
        with respx.mock() as router:
            route = router.post(OCR_ROUTE).mock(
                return_value=httpx.Response(200, json=SUCCEEDED)
            )
            await client._execute("document.ocr", artifact_id="a1")
        assert "Authorization" not in route.calls.last.request.headers
    finally:
        await client.close()


def test_registry_ids_are_unique_and_versioned() -> None:
    assert all(spec.contract_version >= 1 for spec in TOOLBOX_CAPABILITIES.values())
    assert all(spec.id == key for key, spec in TOOLBOX_CAPABILITIES.items())


def test_invalid_input_is_a_capability_error_and_does_not_fail_over() -> None:
    """Callers catching ToolboxCapabilityError keep working; bad input is not an outage."""
    from acessilia_sdk.toolbox.endpoints import FAILOVER_ERRORS

    assert issubclass(ToolboxInvalidInput, ToolboxCapabilityError)
    assert not issubclass(ToolboxInvalidInput, FAILOVER_ERRORS)
