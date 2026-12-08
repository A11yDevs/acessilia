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
    authority_ids_match,
    new_attempt_id,
    normalize_authority_id,
)
from acessilia_sdk.toolbox.transport import raise_for_error

PROFILE_HEADER = "X-Acessilia-Operations-Profile"
PROFILE = "operations.v1-candidate"
TERMINAL_STATES = frozenset({"finished", "failed", "cancelled"})
DURABLE_STATES = TERMINAL_STATES | {"queued", "running", "reconciling"}


@dataclass(frozen=True)
class CancelEvidence:
    state: str
    cancel_requested: bool
    endpoint: str
    physical_execution: str | None
    terminal: bool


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
    """Reject contradictions without requiring a non-contractual task echo.

    Scope comes from this request's task header and the server's immutable
    task-scope check (wrong task -> non-disclosing 404), not a JSON extension.
    The original authority and operation ID are checked on the actual response.
    Any optional task echo must still agree with the request context.
    """
    for key, header, expected in (
        ("task_id", TASK_ID_HEADER, task_id),
        ("authority_id", "X-Acessilia-Authority-Id", authority),
    ):
        body_value, header_value = payload.get(key), response.headers.get(header)
        if key == "authority_id" and body_value is None:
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
    if not isinstance(state, str) or state not in DURABLE_STATES:
        raise ValueError("unknown cancellation state")
    if type(requested) is not bool or (state == "cancelled" and not requested):
        raise ValueError("inconsistent cancellation acknowledgement")
    terminal = payload.get("terminal")
    if (
        type(terminal) is not bool
        or terminal != (state in TERMINAL_STATES)
    ):
        raise ValueError("inconsistent terminal state")
    if payload.get("contract_version") != PROFILE:
        raise ValueError("unsupported cancellation profile")
    physical = payload.get("physical_execution")
    if "physical_execution" in payload and (
        not isinstance(physical, str)
        or physical not in {"idle", "active", "possibly_active", "drained"}
    ):
        raise ValueError("unknown physical execution state")
    return CancelEvidence(state, requested, endpoint, physical, terminal)


async def cancel_bound_operation(
    endpoints: tuple[ToolboxEndpoint, ...], clients: list[httpx.AsyncClient], *,
    task_id: str, operation_id: str, expected: str | None, timeout_seconds: float,
) -> CancelEvidence:
    """Find the original store by read, then POST once, with no mutation fallback.

    A server must authenticate and enforce Expected-Authority and immutable
    task scope *before* changing cancel intent.
    Client-side preflight cannot close that race; response checks can only
    reject evidence from the wrong store, never undo its mutation.
    """
    authority = normalize_authority_id(expected, verified=True)
    if authority is None or authority.casefold() == "unknown":
        raise ValueError("durable cancellation requires its original authority")

    async def locate_and_cancel() -> CancelEvidence:
        details: list[str] = []
        for endpoint, http in zip(endpoints, clients):
            probe = await probe_authority(
                http, expected=authority,
                request_headers=_headers(task_id, operation_id, authority),
            )
            if probe.outcome != "confirmed" or not authority_ids_match(authority, probe.authority_id):
                details.append(f"{endpoint.base_url}: {probe.detail}")
                continue
            assert probe.authority_id is not None
            response = await http.post(
                f"/v1/operations/{quote(operation_id, safe='')}:cancel",
                headers=_headers(task_id, operation_id, probe.authority_id),
                timeout=httpx.Timeout(timeout_seconds),
            )
            # A refusal, timeout, 404 or invalid result from this POST ends the
            # request. Another independent authority is never a fallback.
            return _validate(
                response, task_id=task_id, operation_id=operation_id,
                authority=probe.authority_id, endpoint=endpoint.base_url,
            )
        raise ValueError("original cancellation authority not confirmed: " + "; ".join(details))

    return await asyncio.wait_for(locate_and_cancel(), timeout=timeout_seconds)
