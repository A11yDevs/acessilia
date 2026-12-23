"""Durable asynchronous operation lifecycle client (#639 SDK-02, ADR-0044 candidate).

Consumes the Toolbox-owned ``operations.v1-candidate`` REST profile:
``POST /v1/capabilities/{id}:submit``, ``GET /v1/operations/{id}``,
``GET /v1/operations/{id}/result`` and ``POST /v1/operations/{id}:cancel``.

The operational boundary this module keeps:

* The caller (Core) owns ``task_id`` and ``operation_id`` and must persist the
  correlation *before* first submission: ``before_submit`` is mandatory and a
  failure in it aborts the call before any byte is sent. The SDK never creates
  an identity, retries a submit, or fails over to another endpoint.
* One bound endpoint is the operational authority. Every request carries the
  expected authority, and the answering authority is verified on each response.
  A different, missing or unconfirmed authority is never a route to execution.
* Nothing here proves absence of an operation. A refused attempt (400, 401,
  404, 415, a pre-admission 503) proves only that *this HTTP attempt* wrote
  nothing; whether a new identity may ever be used is the Core's decision under
  the published contract. A lost response, timeout, 5xx or malformed body is
  ``unresolved`` and keeps the original identity.
* Typed outcomes are returned, not raised, for the uncertain path, so the
  caller cannot mistake an exception for permission to resubmit.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal
from urllib.parse import quote

import httpx

from acessilia_sdk.toolbox.authority import (
    check_response_authority,
    confirm_authority,
    probe_authority,
)
from acessilia_sdk.toolbox.catalog import published_providers
from acessilia_sdk.toolbox.client import ToolboxCapabilityClient
from acessilia_sdk.toolbox.clients._durable_cancel import (
    DURABLE_STATES,
    PROFILE,
    PROFILE_HEADER,
    TERMINAL_STATES,
    CancelEvidence,
    cancel_bound_operation,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityUnconfirmed,
    ToolboxError,
    ToolboxProviderUnavailable,
)
from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
    authority_ids_match,
    new_attempt_id,
    normalize_authority_id,
)
from acessilia_sdk.toolbox.transport import json_object, pre_admission_refusal

Disposition = Literal[
    "admitted",  # 202: durably admitted by this call
    "observed",  # 200 lookup
    "replayed",  # 200: identical command observed, no second execution
    "attempt_refused",  # this HTTP attempt wrote nothing; says nothing about earlier ones
    "conflict",  # 409 operation_conflict / authority_mismatch: original untouched
    "unresolved",  # admission uncertain: keep identity, reconcile by lookup
]

#: Called with (task_id, operation_id, expected_authority_id) before the first
#: byte of a submit is sent. It persists the Core correlation and must raise to
#: refuse; the client then sends nothing.
BeforeSubmit = Callable[[str, str, str], None]


@dataclass(frozen=True)
class DurableOutcome:
    """One lifecycle answer, or the reason none could be trusted."""

    disposition: str
    operation_id: str
    authority_id: str | None = None
    state: str | None = None
    terminal: bool | None = None
    result_availability: str | None = None
    cancel_requested: bool | None = None
    poll_after_ms: int | None = None
    deduplicated: bool | None = None
    http_status: int | None = None
    code: str | None = None
    detail: str = ""
    payload: Mapping[str, Any] = field(default_factory=dict)

    @property
    def unresolved(self) -> bool:
        return self.disposition == "unresolved"


@dataclass(frozen=True)
class DurableResult:
    """A retained, authoritative terminal result for one operation."""

    operation_id: str
    authority_id: str
    payload: Mapping[str, Any]


class ToolboxDurableClient(ToolboxCapabilityClient):
    """Submit, track, retrieve and cancel one durable operation on one authority."""

    def _bound(self) -> tuple[httpx.AsyncClient, str]:
        # Independent deployments share no operational record: only the primary
        # endpoint is ever addressed (no failover for durable operations).
        return self._clients[0], self.endpoints[0].base_url

    @staticmethod
    def _authority(expected_authority_id: str | None) -> str:
        authority = normalize_authority_id(expected_authority_id, verified=True)
        if authority is None or authority.casefold() == "unknown":
            raise ValueError("a durable operation requires its confirmed authority_id")
        return authority

    @staticmethod
    def _headers(task_id: str, operation_id: str, authority: str) -> dict[str, str]:
        if not task_id or not operation_id:
            raise ValueError("task_id and operation_id are required")
        return {
            TASK_ID_HEADER: task_id,
            OPERATION_ID_HEADER: operation_id,
            EXPECTED_AUTHORITY_ID_HEADER: authority,
            ATTEMPT_ID_HEADER: new_attempt_id(),
            PROFILE_HEADER: PROFILE,
        }

    async def submission_authority(self, capability_id: str) -> str:
        """The authority of an endpoint that accepts durable submissions of ``capability_id``.

        Admits nothing. The authority surface says that a durable store exists,
        not that ``:submit`` is enabled, so a submission **without an operation
        identity** follows it: a Toolbox that accepts submissions refuses it for
        the missing ``operation_id`` (400) before looking at the command, and any
        other one answers that the route is missing or disabled. Raises
        :class:`ToolboxAuthorityUnconfirmed` unless both are confirmed.
        """
        http, base_url = self._bound()
        profile = {PROFILE_HEADER: PROFILE}
        probe = await probe_authority(http, request_headers=profile)
        authority = confirm_authority(probe, expected=None, base_url=base_url).authority_id
        path = f"/v1/capabilities/{quote(capability_id, safe='.')}:submit"
        try:
            response = await http.post(
                path, headers={**profile, EXPECTED_AUTHORITY_ID_HEADER: authority}, json={}
            )
        except httpx.RequestError as exc:
            raise ToolboxAuthorityUnconfirmed(
                f"{base_url}: could not confirm durable submission ({type(exc).__name__})"
            ) from exc
        code, details = _error(json_object(response))
        answering = response.headers.get(AUTHORITY_ID_HEADER)
        if (
            (response.status_code, code) != (400, "invalid_input")
            or details.get("field") != "operation_id"
            or not authority_ids_match(authority, answering)
        ):
            raise ToolboxAuthorityUnconfirmed(
                f"{base_url} does not accept durable submissions of {capability_id} "
                f"(http {response.status_code} {code or ''})"
            )
        return authority

    async def confirm_provider(self, capability_id: str, *, version: int, provider: str) -> None:
        """Raise unless the primary endpoint serves ``capability_id@version`` with ``provider``.

        Reads the published catalogue and submits nothing. Raises
        :class:`ToolboxProviderUnavailable` when the provider is not one of
        :func:`published_providers`, and another :class:`ToolboxError` when the
        catalogue cannot be read.
        """
        http, base_url = self._bound()
        if provider not in await published_providers(http, capability_id, version):
            raise ToolboxProviderUnavailable(
                f"{base_url} does not serve {capability_id}@{version} with provider {provider}"
            )

    async def submit(
        self,
        capability_id: str,
        *,
        task_id: str,
        operation_id: str,
        artifact_id: str,
        expected_authority_id: str,
        before_submit: BeforeSubmit,
        provider: str | None = None,
        version: int | None = None,
        parameters: Mapping[str, Any] | None = None,
        language: str = "pt-BR",
        no_cache: bool = False,
    ) -> DurableOutcome:
        """Submit once. Never retried, never sent elsewhere, never re-identified."""
        authority = self._authority(expected_authority_id)
        headers = self._headers(task_id, operation_id, authority)
        # Raises (journal failure) before anything is sent; the caller sees the
        # exception and no attempt exists.
        before_submit(task_id, operation_id, authority)
        body: dict[str, Any] = {
            "artifact_id": artifact_id,
            "provider": provider or self.provider,
            "language": language,
            "no_cache": no_cache,
        }
        if version is not None:
            body["version"] = version
        if parameters is not None:
            body["parameters"] = dict(parameters)
        http, base_url = self._bound()
        path = f"/v1/capabilities/{quote(capability_id, safe='.')}:submit"
        try:
            response = await http.post(path, headers=headers, json=body)
        except httpx.RequestError as exc:
            return _unresolved(operation_id, f"{type(exc).__name__}: {exc}")
        return self._classify_submit(response, operation_id, authority, base_url)

    def _classify_submit(
        self, response: httpx.Response, operation_id: str, authority: str, base_url: str
    ) -> DurableOutcome:
        status = response.status_code
        payload = json_object(response)
        code, details = _error(payload)
        if status in (200, 202):
            problem = _verify(response, payload, operation_id, authority, base_url)
            if problem:
                return _unresolved(operation_id, problem, status)
            return _from_status(
                "admitted" if status == 202 else "replayed", payload, status
            )
        # Any non-success answer must still come from the expected authority,
        # otherwise it cannot even describe this attempt.
        try:
            check_response_authority(response, expected=authority, base_url=base_url)
        except ToolboxError as exc:
            # The check raises on a non-success answer only when the store named
            # another authority. Architect decision: that stays unresolved (it is
            # not proof about the original operation), but the outcome keeps the
            # contract code and the authority the refusing store named.
            named = normalize_authority_id(response.headers.get(AUTHORITY_ID_HEADER))
            return DurableOutcome(
                "unresolved", operation_id, named, http_status=status, code=code,
                detail=f"authority not confirmed: {exc}",
            )
        # authority_mismatch is deliberately absent: it is contradictory evidence
        # about which store holds the operation (even if the header names our own
        # authority) and fails closed to the final unresolved outcome with its code.
        if status == 409 and code == "operation_conflict":
            return DurableOutcome(
                "conflict", operation_id, authority, http_status=status, code=code,
                detail=_message(payload),
            )
        if status == 503 and pre_admission_refusal(details):
            return DurableOutcome(
                "attempt_refused", operation_id, authority, http_status=status,
                code=code, detail=_message(payload),
            )
        if status in (400, 401, 404, 415) or (status == 409 and code == "provider_not_bound"):
            # Refusal of THIS attempt only; never proof that no operation exists.
            return DurableOutcome(
                "attempt_refused", operation_id, authority, http_status=status,
                code=code, detail=_message(payload),
            )
        return _unresolved(
            operation_id, f"http {status} {code or ''}".strip(), status, code
        )

    async def status(
        self, operation_id: str, *, task_id: str, expected_authority_id: str
    ) -> DurableOutcome:
        """Authoritative lookup. 404, 5xx and outages are inconclusive, not absence."""
        authority = self._authority(expected_authority_id)
        headers = self._headers(task_id, operation_id, authority)
        http, base_url = self._bound()
        try:
            response = await http.get(
                f"/v1/operations/{quote(operation_id, safe='')}", headers=headers
            )
        except httpx.RequestError as exc:
            return _unresolved(operation_id, f"{type(exc).__name__}: {exc}")
        payload = json_object(response)
        if response.status_code == 200:
            problem = _verify(response, payload, operation_id, authority, base_url)
            if problem:
                return _unresolved(operation_id, problem, 200)
            return _from_status("observed", payload, 200)
        code, _ = _error(payload)
        return _unresolved(
            operation_id, f"http {response.status_code} {code or ''}".strip(),
            response.status_code, code,
        )

    async def result(
        self, operation_id: str, *, task_id: str, expected_authority_id: str
    ) -> DurableResult | DurableOutcome:
        """Retrieve the retained result; anything else is a typed, non-retrying outcome."""
        authority = self._authority(expected_authority_id)
        headers = self._headers(task_id, operation_id, authority)
        http, base_url = self._bound()
        try:
            response = await http.get(
                f"/v1/operations/{quote(operation_id, safe='')}/result", headers=headers
            )
        except httpx.RequestError as exc:
            return _unresolved(operation_id, f"{type(exc).__name__}: {exc}")
        payload = json_object(response)
        if response.status_code == 200:
            problem = _verify(response, payload, operation_id, authority, base_url)
            if problem or payload.get("status") != "succeeded":
                return _unresolved(operation_id, problem or "unexpected result status", 200)
            return DurableResult(operation_id, authority, payload)
        code, _ = _error(payload)
        # operation_cancelled / operation_result_expired / operation_not_ready are
        # distinct contract answers; none authorizes re-execution.
        return DurableOutcome(
            "unresolved", operation_id, authority, http_status=response.status_code,
            code=code, detail=_message(payload),
        )

    async def cancel_operation(
        self, operation_id: str, *, task_id: str, expected_authority_id: str,
        timeout_seconds: float = 2.0,
    ) -> CancelEvidence:
        """Request cancellation at the original authority only (see ``_durable_cancel``)."""
        return await cancel_bound_operation(
            self.endpoints[:1], self._clients[:1], task_id=task_id,
            operation_id=operation_id, expected=expected_authority_id,
            timeout_seconds=timeout_seconds,
        )


def _error(payload: Mapping[str, Any]) -> tuple[str | None, dict[str, Any]]:
    code = payload.get("code")
    details = payload.get("details")
    return (code if isinstance(code, str) else None), (
        details if isinstance(details, dict) else {}
    )


def _message(payload: Mapping[str, Any]) -> str:
    message = payload.get("message")
    return message if isinstance(message, str) else ""


def _unresolved(
    operation_id: str, detail: str, status: int | None = None, code: str | None = None
) -> DurableOutcome:
    return DurableOutcome(
        "unresolved", operation_id, http_status=status, code=code, detail=detail
    )


def _verify(
    response: httpx.Response, payload: Mapping[str, Any], operation_id: str,
    authority: str, base_url: str,
) -> str | None:
    """Return why a 2xx body cannot be trusted, or ``None``."""
    try:
        check_response_authority(response, expected=authority, base_url=base_url)
    except ToolboxError as exc:
        return f"authority not confirmed: {exc}"
    if payload.get("contract_version") != PROFILE:
        return "unsupported operations profile"
    if payload.get("operation_id") != operation_id:
        return "response operation_id does not match"
    if not authority_ids_match(authority, payload.get("authority_id")):
        return "response authority_id does not match"
    header = response.headers.get(AUTHORITY_ID_HEADER)
    if header is not None and not authority_ids_match(authority, header):
        return "response authority header does not match"
    if "state" in payload:
        state, terminal = payload.get("state"), payload.get("terminal")
        if state not in DURABLE_STATES or type(terminal) is not bool:
            return "unknown operation state"
        if terminal != (state in TERMINAL_STATES):
            return "inconsistent terminal state"
    return None


def _from_status(
    disposition: str, payload: Mapping[str, Any], status: int
) -> DurableOutcome:
    poll = payload.get("poll_after_ms")
    return DurableOutcome(
        disposition,
        str(payload["operation_id"]),
        str(payload["authority_id"]),
        state=payload.get("state"),
        terminal=payload.get("terminal"),
        result_availability=payload.get("result_availability"),
        cancel_requested=payload.get("cancel_requested"),
        poll_after_ms=poll if isinstance(poll, int) else None,
        deduplicated=payload.get("deduplicated"),
        http_status=status,
        payload=payload,
    )


__all__ = [
    "BeforeSubmit",
    "Disposition",
    "DurableOutcome",
    "DurableResult",
    "ToolboxDurableClient",
]
