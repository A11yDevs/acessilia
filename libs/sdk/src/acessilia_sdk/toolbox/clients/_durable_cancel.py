"""Authority-bound cancellation; discovery reads never authorize cross-store POSTs."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from acessilia_sdk.toolbox.authority import check_response_authority, probe_authority
from acessilia_sdk.toolbox.endpoints import ToolboxEndpoint
from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
    new_attempt_id,
    normalize_authority_id,
)
from acessilia_sdk.toolbox.transport import raise_for_error

PROFILE_HEADER = "X-Acessilia-Operations-Profile"
PROFILE = "operations.v1-candidate"


@dataclass(frozen=True)
class CancelEvidence:
    state: str
    cancel_requested: bool
    endpoint: str
    physical_execution: str | None


def _headers(task_id: str, operation_id: str, authority: str) -> dict[str, str]:
    return {
        TASK_ID_HEADER: task_id,
        OPERATION_ID_HEADER: operation_id,
        EXPECTED_AUTHORITY_ID_HEADER: authority,
        ATTEMPT_ID_HEADER: new_attempt_id(),
        PROFILE_HEADER: PROFILE,
    }


def _validate_scope(
    response: httpx.Response, payload: dict[str, object], *, task_id: str, authority: str,
) -> None:
    """Correlate task scope and store identity in every disclosed field."""
    for key, header, expected in (
        ("task_id", TASK_ID_HEADER, task_id),
        ("authority_id", "X-Acessilia-Authority-Id", authority),
    ):
        body_value, header_value = payload.get(key), response.headers.get(header)
        if body_value is None and header_value is None:
            raise ValueError(f"cancel response has no {key}")
        if any(value is not None and value != expected for value in (body_value, header_value)):
            raise ValueError(f"cancel response {key} does not match")


def _validate(
    response: httpx.Response, *, task_id: str, operation_id: str, authority: str,
    endpoint: str,
) -> CancelEvidence:
    # Check the actual response, including substitution after a successful probe.
    check_response_authority(response, expected=authority, base_url=endpoint)
    raise_for_error(response, "operations.cancel")
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("operation_id") != operation_id:
        raise ValueError("cancel response operation_id does not match")
    _validate_scope(response, payload, task_id=task_id, authority=authority)
    state, requested = payload.get("state"), payload.get("cancel_requested")
    if state not in {"cancel_requested", "cancelled", "finished", "failed"}:
        raise ValueError("unknown cancellation state")
    if type(requested) is not bool or (state in {"cancel_requested", "cancelled"} and not requested):
        raise ValueError("inconsistent cancellation acknowledgement")
    if "terminal" in payload and (
        type(payload["terminal"]) is not bool
        or payload["terminal"] != (state != "cancel_requested")
    ):
        raise ValueError("inconsistent terminal state")
    if payload.get("contract_version", PROFILE) != PROFILE:
        raise ValueError("unsupported cancellation profile")
    physical = payload.get("physical_execution")
    if physical is not None and physical not in {"idle", "active", "possibly_active", "drained"}:
        raise ValueError("unknown physical execution state")
    return CancelEvidence(state, requested, endpoint, physical)


async def cancel_bound_operation(
    endpoints: tuple[ToolboxEndpoint, ...], clients: list[httpx.AsyncClient], *,
    task_id: str, operation_id: str, expected: str | None, timeout_seconds: float,
) -> CancelEvidence:
    """Find the original store by read, then POST once, with no mutation fallback.

    A server must enforce Expected-Authority *before* changing cancel intent.
    Client-side preflight cannot close that race; response checks can only
    reject evidence from the wrong store, never undo its mutation.
    """
    authority = normalize_authority_id(expected)
    if authority is None or authority.casefold() == "unknown":
        raise ValueError("durable cancellation requires its original authority")

    async def locate_and_cancel() -> CancelEvidence:
        details: list[str] = []
        for endpoint, http in zip(endpoints, clients):
            probe = await probe_authority(
                http, expected=authority,
                request_headers=_headers(task_id, operation_id, authority),
            )
            if probe.outcome != "confirmed" or probe.authority_id != authority:
                details.append(f"{endpoint.base_url}: {probe.detail}")
                continue
            response = await http.post(
                f"/v1/operations/{quote(operation_id, safe='')}:cancel",
                headers=_headers(task_id, operation_id, authority),
                timeout=httpx.Timeout(timeout_seconds),
            )
            # A refusal, timeout, 404 or invalid result from this POST ends the
            # request. Another independent authority is never a fallback.
            return _validate(
                response, task_id=task_id, operation_id=operation_id,
                authority=authority, endpoint=endpoint.base_url,
            )
        raise ValueError("original cancellation authority not confirmed: " + "; ".join(details))

    return await asyncio.wait_for(locate_and_cancel(), timeout=timeout_seconds)
