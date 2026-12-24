"""HTTP transport shared by every Toolbox client.

``execute_capability`` is the only way to reach
``POST /v1/capabilities/{id}:execute``: it checks the capability against the
registry, builds the form, maps transport and HTTP failures to
:mod:`acessilia_sdk.toolbox.errors` and validates the response envelope.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NoReturn, cast

import httpx

from acessilia_sdk.toolbox.authority import (
    check_operation_response_authority,
    require_operation_authority,
)
from acessilia_sdk.toolbox.capabilities import ToolboxCapability, selected_capability
from acessilia_sdk.toolbox.errors import (
    ToolboxArtifactNotFound,
    ToolboxAuthenticationError,
    ToolboxAuthorityMismatch,
    ToolboxCapabilityError,
    ToolboxCapabilityNotFound,
    ToolboxContractViolation,
    ToolboxDatasetNotFound,
    ToolboxError,
    ToolboxInvalidInput,
    ToolboxItemNotFound,
    ToolboxOperationCancelled,
    ToolboxOperationNotFound,
    ToolboxOperationWaitTimeout,
    ToolboxProviderExecutionFailed,
    ToolboxProviderNotBound,
    ToolboxProviderNotFound,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    ToolboxSplitNotFound,
    ToolboxTimeout,
    ToolboxUnsupportedMediaType,
    ToolboxUploadTooLarge,
)
from acessilia_sdk.toolbox.operation import current_operation, operation_headers
from acessilia_sdk.toolbox.recovery import require_new_execution

_MEDIA_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".html": "text/html",
    ".txt": "text/plain",
}


def auth_headers(api_key: str | None) -> dict[str, str]:
    """Bearer header for the Toolbox, or nothing when no key is configured."""
    if api_key:
        return {"Authorization": f"Bearer {api_key}"}
    return {}


def media_type_for(path: Path) -> str:
    """Media type sent with an uploaded file, from its extension."""
    return _MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")


#: Published Toolbox (status, code) pairs that need the code to pick the type.
#: Generic status classifications (401, 415, 503, other 504, invalid input)
#: live in the helpers below; the SDK contract fixture pins both decisions.
#: The two 413 codes share ``ToolboxUploadTooLarge`` on purpose -- see that
#: class for why the capability's own ceiling is not a separate error.
_CODED_ERRORS: dict[tuple[int, str], tuple[type[ToolboxError], str]] = {
    (409, "authority_mismatch"): (ToolboxAuthorityMismatch, "Authority mismatch"),
    (400, "capability_not_found"): (ToolboxCapabilityNotFound, "Capability not found"),
    (400, "provider_not_found"): (ToolboxProviderNotFound, "Provider not found"),
    (404, "artifact_not_found"): (ToolboxArtifactNotFound, "Artifact not found"),
    (404, "capability_not_found"): (ToolboxCapabilityNotFound, "Capability not found"),
    (404, "provider_not_found"): (ToolboxProviderNotFound, "Provider not found"),
    (404, "dataset_not_found"): (ToolboxDatasetNotFound, "Dataset not found"),
    (404, "split_not_found"): (ToolboxSplitNotFound, "Split not found"),
    (404, "item_not_found"): (ToolboxItemNotFound, "Item not found"),
    (404, "operation_not_found"): (ToolboxOperationNotFound, "Operation not found"),
    (409, "provider_not_bound"): (ToolboxProviderNotBound, "Provider not bound"),
    (409, "operation_cancelled"): (ToolboxOperationCancelled, "Operation cancelled"),
    (413, "upload_too_large"): (ToolboxUploadTooLarge, "Upload too large"),
    (413, "payload_too_large"): (ToolboxUploadTooLarge, "Payload too large"),
    (502, "provider_execution_failed"): (ToolboxProviderExecutionFailed, "Erro HTTP 502 na Toolbox"),
    (504, "operation_wait_timeout"): (ToolboxOperationWaitTimeout, "Operation wait timed out"),
}


def _raise_coded_answer(status: int, code: str, detail: str, context: str) -> NoReturn:
    """Map a published error code from a 404/400/409/413 answer."""
    coded = _CODED_ERRORS.get((status, code))
    if coded is not None:
        error, label = coded
        raise error(f"{label} ({context}): {detail}")
    if status == 404:
        # A 404 without a typed code keeps the historical artifact
        # classification, including ``artifact_not_found`` and a bare detail.
        raise ToolboxArtifactNotFound(
            f"Artefato não encontrado ({context}): {detail}"
        )
    raise ToolboxCapabilityError(
        f"Capacidade inválida ({context}): {detail}"
    )


def pre_admission_refusal(details: Mapping[str, Any]) -> bool:
    """The Toolbox's explicit refusal before admission (ADR-0044 6.1)."""
    return details.get("admission_committed") is False and details.get(
        "refusal_stage"
    ) == "pre_admission"


def json_object(response: httpx.Response) -> dict[str, Any]:
    """The response body as a mapping, or an empty one when it is not one."""
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _raise_availability_error(
    status: int,
    code: str,
    detail: str,
    context: str,
    *,
    operation: bool,
    pre_admission: bool,
) -> None:
    """Raise for the transport/provider statuses; return for any other status.

    ``operation`` marks an answer to an operation call (``:execute``), the only
    one whose request may have been admitted; see :func:`raise_for_error`.
    """
    # 502 is the gateway failing to reach the provider; a 500 may be the
    # provider failing on this input, so it stays a plain ToolboxError. A 502
    # with ``provider_execution_failed`` never gets here: ``_CODED_ERRORS``
    # types it as a failure on the input, neither retried nor failed over (#608).
    if status in (502, 503):
        raise ToolboxProviderUnavailable(
            f"Provedor indisponível ({context}): {detail}",
            answered=operation,
            pre_admission=operation and pre_admission and status == 503,
        )
    if status == 504:
        raise ToolboxTimeout(
            f"Timeout do provedor ({context}): {detail}",
            code="provider_timeout" if code == "provider_timeout" else None,
            answered=operation,
        )
    if status == 415:
        raise ToolboxUnsupportedMediaType(
            f"Tipo de mídia não suportado ({context}): {detail}"
        )


def _raise_client_error(status: int, code: str, detail: str, context: str) -> None:
    """Raise for a status/code that has a typed client-side answer."""
    if status == 413 and code in ("upload_too_large", "payload_too_large"):
        _raise_coded_answer(status, code, detail, context)
    if status == 409 and code == "provider_not_bound":
        _raise_coded_answer(status, code, detail, context)
    if status == 404:
        _raise_coded_answer(status, code, detail, context)
    if status == 422:
        raise ToolboxContractViolation(
            f"Requisição inválida ({context}): {detail}"
        )
    if status == 400 and code == "invalid_input":
        raise ToolboxInvalidInput(f"Entrada inválida ({context}): {detail}")
    if status == 400:
        _raise_coded_answer(status, code, detail, context)
    if status == 401:
        raise ToolboxAuthenticationError(
            f"Autenticação falhou ({context}): {detail}"
        )


def raise_for_error(
    response: httpx.Response, context: str, *, operation: bool = False
) -> None:
    """Converte códigos HTTP em exceções Toolbox específicas.

    ``operation=True`` marks an answer to an operation call (``:execute``): a
    502, 503 or 504 there is an uncertain outcome, except the explicit
    pre-admission 503, because the request left the client (#640 PL-04).
    Other callers (catalogue, artifacts, cancel, health) keep the plain
    classification.
    """
    if response.is_success:
        return

    status = response.status_code
    code = ""
    details: Any = None
    try:
        body = response.json()
        detail = body.get("detail", body.get("message", ""))
        code = str(body.get("code", ""))
        details = body.get("details")
    except Exception:
        detail = response.text[:500]

    # Output contract failures are classified by code alone, ahead of every
    # status-keyed rule below (including ``_raise_availability_error``'s 502
    # outage check): the same bad output need not improve on a retry or
    # another deployment, so it never inherits availability recovery no
    # matter which status the gateway happened to answer with (ADR-0040).
    # The message stays sanitized: no response ``detail`` is included.
    if code == "provider_output_invalid":
        raise ToolboxProviderOutputInvalid(
            f"Provider output violated its contract ({context})"
        )

    coded = _CODED_ERRORS.get((status, code))
    if coded is not None:
        error, label = coded
        raise error(f"{label} ({context}): {detail}")
    pre_admission = isinstance(details, Mapping) and pre_admission_refusal(details)
    _raise_availability_error(
        status, code, detail, context, operation=operation, pre_admission=pre_admission
    )
    _raise_client_error(status, code, detail, context)
    raise ToolboxError(f"Erro HTTP {status} na Toolbox ({context}): {detail}")


def require_capability(
    capability_id: str, version: int | None = None
) -> ToolboxCapability:
    """Return the registry entry for an executable capability.

    ``TOOLBOX_CAPABILITY_VERSIONS`` is the allowlist of contracts a client may
    call; anything else is refused before it reaches the wire. ``version``
    names the contract version the call was written against; ``None`` asks for
    the id's default version, which is what a client that does not choose one
    calls.
    """
    spec = selected_capability(capability_id, version)
    if spec is None:
        name = (
            capability_id
            if version is None
            else f"{capability_id}@{version}"
        )
        raise ToolboxCapabilityError(f"Capacidade não registrada no SDK: {name}")
    if spec.transport != "execute":
        raise ToolboxCapabilityError(
            f"Capacidade {capability_id} não é executada via :execute"
        )
    return spec


async def execute_capability(
    http: httpx.AsyncClient,
    capability_id: str,
    *,
    provider: str,
    file_path: Path | None = None,
    artifact_id: str | None = None,
    upload: tuple[str, bytes, str] | None = None,
    language: str | None = None,
    parameters: dict[str, Any] | None = None,
    no_cache: bool = False,
    version: int | None = None,
) -> dict[str, Any]:
    """POST /v1/capabilities/{capability_id}:execute and validate the envelope.

    The input is exactly one of ``artifact_id`` (already stored in the Toolbox),
    ``file_path`` or ``upload`` (``(filename, content, media_type)``); when an
    ``artifact_id`` is given it wins. ``http`` must carry the Toolbox base URL
    and auth headers. ``version`` selects the contract version the caller was
    written against (``None``: the id's default). Returns the full response
    envelope.
    """
    require_new_execution(capability_id, version)
    require_operation_authority(current_operation(), base_url=str(http.base_url))
    spec = require_capability(capability_id, version)
    if file_path is None and artifact_id is None and upload is None:
        raise ValueError("Forneça file_path ou artifact_id")

    form: dict[str, Any] = {}
    if artifact_id:
        form["artifact_id"] = artifact_id
    if language is not None:
        form["language"] = language
    form["provider"] = provider
    # Ask for the exact contract this client was written against; a Toolbox
    # that publishes several versions would otherwise serve the latest.
    form["version"] = spec.contract_version
    if parameters is not None:
        form["parameters"] = json.dumps(parameters)
    if no_cache:
        form["no_cache"] = True

    path = f"/v1/capabilities/{capability_id}:execute"
    headers = operation_headers() or None
    try:
        if artifact_id:
            response = await http.post(path, data=form, headers=headers)
        elif upload is not None:
            response = await http.post(path, files={"file": upload}, data=form, headers=headers)
        else:
            file_path = cast(Path, file_path)
            with open(file_path, "rb") as f:
                files = {"file": (file_path.name, f, media_type_for(file_path))}
                response = await http.post(path, files=files, data=form, headers=headers)
    except httpx.TimeoutException as e:
        raise ToolboxTimeout(
            f"Timeout ao executar {capability_id} via Toolbox: {e}"
        ) from e
    except httpx.RequestError as e:
        raise ToolboxProviderUnavailable(
            f"Toolbox indisponível em {http.base_url}: {e}"
        ) from e

    check_operation_response_authority(
        response, current_operation(), base_url=str(http.base_url)
    )
    raise_for_error(response, capability_id, operation=True)
    try:
        result = response.json()
    except ValueError as e:
        raise ToolboxContractViolation(
            f"Resposta de {capability_id} não contém JSON válido"
        ) from e
    if not isinstance(result, dict):
        raise ToolboxContractViolation(
            f"Resposta de {capability_id} deve ser um objeto JSON"
        )
    if result.get("status") != "succeeded":
        raise ToolboxContractViolation(
            f"{spec.label} falhou na Toolbox: status={result.get('status')}"
        )
    return result


__all__ = [
    "auth_headers",
    "execute_capability",
    "json_object",
    "media_type_for",
    "raise_for_error",
    "require_capability",
]
