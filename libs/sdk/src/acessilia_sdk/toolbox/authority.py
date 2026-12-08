"""Verified operational-authority identity for a Toolbox endpoint (#1084/#1085 AR-02).

The ADR candidate for recoverable identified operations across Core, SDK and
Toolbox (ref c5f75142) requires a *verifiable* binding between an identified
operation and the Toolbox deployment answering it: the effective identity
must be obtained from Toolbox's own authenticated response, never inferred
from the configured reachability address (the URL), and never silently
re-admitted under a replacement once bound. This reconciles the first
attempt at this (Draft PR #1085, process-local ``AuthorityBinding``) onto
#1084's durable journal: the expected identity across a restart now comes
from :mod:`backend.services.operation_journal` via ``OperationContext``, not
from in-memory SDK state, and the module no longer lets an unconfirmed probe
stand in for a positive identity match.

Toolbox #259 publishes the authenticated ``GET /v1/operations/authority``
identity surface and ``X-Acessilia-Authority-Id`` response header. Expected
identities travel as ``X-Acessilia-Expected-Authority-Id`` on discovery and
execution. Two things this module deliberately never does:

- It never treats ``version``/``git_commit``/``image_tag`` as identity. They
  are captured only as a diagnostic fingerprint for logs -- two independent
  deployments of the exact same build are a *different* authority, and a
  single deployment that upgrades its build is still the *same* authority,
  so a build fingerprint can prove neither continuity nor substitution.
- It never treats "nothing disclosed" as a value that can match itself (or
  anything else) across two probes. A deployment that discloses no identity
  is UNCONFIRMED, not an identity of its own; :func:`confirm_authority`
  fails closed on it rather than silently admitting (or binding) under it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import httpx

from acessilia_sdk.toolbox.errors import (
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
)
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OperationContext,
    authority_ids_match,
    normalize_authority_id,
)

#: Why a probe could not confirm a positive identity: ``"confirmed"`` is the
#: only outcome :func:`confirm_authority` accepts as a match or a first
#: admission; the other two are both UNCONFIRMED, never a proven identity.
ProbeOutcome = Literal["confirmed", "undisclosed", "failed"]


@dataclass(frozen=True)
class AuthorityProbe:
    """One probe's result: the disclosed identity, or why none was confirmed.

    ``authority_id`` is set only when ``outcome == "confirmed"``.
    ``diagnostic_fingerprint`` is always best-effort from
    ``version``/``git_commit``/``image_tag`` when present -- for logs only,
    never compared for identity (see the module docstring).
    """

    outcome: ProbeOutcome
    authority_id: str | None
    diagnostic_fingerprint: str | None
    detail: str


def diagnostic_fingerprint(payload: object) -> str | None:
    """A best-effort, non-authoritative build label from a health payload.

    Never returned as, or compared against, an ``authority_id``: logged
    alongside it so an operator can see *why* two confirmed identities
    differ (or coincide) without this label ever deciding the outcome.
    """
    if not isinstance(payload, dict):
        return None
    fields = tuple(
        str(payload.get(key) or "") for key in ("version", "git_commit", "image_tag")
    )
    if not any(fields):
        return None
    return normalize_authority_id("|".join(fields))


def _positive_identity(value: str | None) -> str | None:
    identity = normalize_authority_id(value, verified=True)
    return identity if authority_ids_match(identity, identity) else None


async def probe_authority(
    http: httpx.AsyncClient, *, expected: str | None = None,
    request_headers: Mapping[str, str] | None = None,
) -> AuthorityProbe:
    """Discover the store identity through Toolbox's authenticated operations surface.

    Missing/UNKNOWN identities, transport failures and non-success responses
    never establish continuity. On resume, send the journal's expected identity
    so the server can refuse substitution before admission as well.
    """
    try:
        response = await http.get(
            "/v1/operations/authority",
            headers={**(request_headers or {}), **(
                {EXPECTED_AUTHORITY_ID_HEADER: expected} if expected else {}
            )},
        )
    except httpx.TimeoutException as exc:
        return AuthorityProbe("failed", None, None, f"timeout: {exc}")
    except httpx.RequestError as exc:
        return AuthorityProbe("failed", None, None, f"unreachable: {exc}")
    if response.status_code == 401:
        return AuthorityProbe("failed", None, None, "unauthorized")
    # The authenticated #259 discovery surface returns its actual authority
    # on 409 mismatch. Confirm it against the journal's historical form before
    # deciding substitution; pre-upgrade bindings may have lost a trailing slash.
    header_field = response.headers.get(AUTHORITY_ID_HEADER)
    if response.status_code == 409 and expected and _positive_identity(header_field) != expected:
        disclosed = _positive_identity(header_field)
        if disclosed is not None:
            return _probe_payload(response, header_field)
    if not response.is_success:
        return AuthorityProbe("failed", None, None, f"http {response.status_code}")
    return _probe_payload(response, header_field)


def _probe_payload(response: httpx.Response, header_field: str | None) -> AuthorityProbe:
    """Require a well-formed identity consistent across body and headers."""
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        return AuthorityProbe("undisclosed", None, None, "malformed authority response")
    fingerprint = diagnostic_fingerprint(payload)
    body_field = payload.get("authority_id")
    if header_field is not None and _positive_identity(header_field) is None:
        return AuthorityProbe("undisclosed", None, fingerprint, "no authority_id published")
    if "authority_id" in payload and (
        not isinstance(body_field, str)
        or (header_field is not None and not authority_ids_match(body_field, header_field))
    ):
        return AuthorityProbe("failed", None, fingerprint, "inconsistent authority response")
    disclosed = _positive_identity(
        header_field if header_field is not None
        else body_field if isinstance(body_field, str) else None
    )
    if disclosed is None:
        return AuthorityProbe("undisclosed", None, fingerprint, "no authority_id published")
    return AuthorityProbe("confirmed", disclosed, fingerprint, "disclosed")


@dataclass(frozen=True)
class AuthorityConfirmation:
    """The identity to proceed with, and whether this is its first admission."""

    authority_id: str
    first_admission: bool


def confirm_authority(
    probe: AuthorityProbe, *, expected: str | None, base_url: str
) -> AuthorityConfirmation:
    """Confirm ``probe`` against ``expected``, never accepting an unconfirmed probe.

    - ``probe.outcome != "confirmed"`` (failed or undisclosed): raises
      :class:`ToolboxAuthorityUnconfirmed`. Inconclusive, never proof of
      substitution -- and never a match either, including when ``expected``
      is itself ``None`` (a first admission cannot bind an identity nobody
      confirmed).
    - ``expected is not None`` and it differs from ``probe.authority_id``
      under the pre-upgrade journal normalization:
      raises :class:`ToolboxAuthoritySubstituted` -- a confirmed, positively
      disclosed different identity.
    - Otherwise: returns the confirmed identity (``first_admission=True``
      when ``expected`` was ``None``, i.e. nothing was bound to compare
      against yet and this probe establishes it).
    """
    if (
        probe.outcome != "confirmed"
        or _positive_identity(probe.authority_id) is None
        or (expected is not None and _positive_identity(expected) is None)
    ):
        raise ToolboxAuthorityUnconfirmed(
            f"{base_url}: could not confirm the operational authority "
            f"({probe.detail}); refusing to submit without a verified identity"
        )
    if expected is not None and not authority_ids_match(expected, probe.authority_id):
        raise ToolboxAuthoritySubstituted(
            f"{base_url} was admitted under authority {expected!r}; it now "
            f"answers as {probe.authority_id!r}, refusing to continue under it"
        )
    assert probe.authority_id is not None  # confirmed outcomes always carry one
    return AuthorityConfirmation(
        authority_id=probe.authority_id, first_admission=expected is None
    )


def check_response_authority(
    response: httpx.Response, *, expected: str, base_url: str
) -> None:
    """Catch a substitution that happened between the pre-flight probe and this attempt.

    Successful results must disclose the bound identity themselves, closing
    the race after discovery. Error responses without a positive identity
    remain refusals and retain their typed cancellation/provider-output errors.
    """
    if _positive_identity(expected) is None:
        raise ToolboxAuthorityUnconfirmed(
            f"{base_url}: no confirmed operational authority is bound; refusing its result"
        )
    disclosed = _positive_identity(response.headers.get(AUTHORITY_ID_HEADER))
    if disclosed is None and response.is_success:
        raise ToolboxAuthorityUnconfirmed(
            f"{base_url}: this attempt did not confirm its operational authority; "
            "refusing its result"
        )
    if disclosed is not None and not authority_ids_match(expected, disclosed):
        raise ToolboxAuthoritySubstituted(
            f"{base_url} was admitted under authority {expected!r}; this "
            f"attempt's response answers as {disclosed!r}, refusing its result"
        )
    if not response.is_success:
        return  # preserve the route's original typed HTTP error, even with a bad body echo
    # The admission/result envelope may echo the authority as well. A matching
    # header cannot override contradictory or malformed evidence in that echo.
    # Route decoders retain responsibility for malformed JSON/non-JSON payloads.
    try:
        payload = response.json()
    except ValueError:
        return  # the route's own decoder classifies malformed JSON
    if isinstance(payload, dict) and "authority_id" in payload:
        body_field = payload["authority_id"]
        body_identity = _positive_identity(body_field) if isinstance(body_field, str) else None
        if body_identity is None:
            raise ToolboxAuthorityUnconfirmed(
                f"{base_url}: response body did not confirm its operational authority"
            )
        if not authority_ids_match(expected, body_identity):
            raise ToolboxAuthoritySubstituted(
                f"{base_url} was admitted under authority {expected!r}; response "
                f"body answers as {body_identity!r}, refusing its result"
            )


def require_operation_authority(
    operation: OperationContext | None, *, base_url: str,
) -> str | None:
    """Require an expected identity for verified dispatch, including direct transport.

    Normal clients bind the live-confirmed identity before dispatch. A direct
    transport caller must supply its prior binding rather than bypass that step
    with an unbound verified context. Legacy contexts are unaffected.
    """
    if operation is None or not operation.verify_authority:
        return None
    if _positive_identity(operation.authority_id) is None:
        raise ToolboxAuthorityUnconfirmed(
            f"{base_url}: no confirmed operational authority is bound; refusing to submit"
        )
    return operation.authority_id


def check_operation_response_authority(
    response: httpx.Response, operation: OperationContext | None, *, base_url: str
) -> None:
    """:func:`check_response_authority`, gated the same way on every call site.

    A no-op unless ``operation`` opted into verification
    (``verify_authority``); a missing expected identity fails closed --
    shared by every dispatch point (:mod:`acessilia_sdk.toolbox.client` and
    :mod:`acessilia_sdk.toolbox.transport`) so the gating condition lives
    once, not once per call site.
    """
    expected = require_operation_authority(operation, base_url=base_url)
    if expected is not None:
        check_response_authority(response, expected=expected, base_url=base_url)


__all__ = [
    "AuthorityConfirmation",
    "AuthorityProbe",
    "ProbeOutcome",
    "check_operation_response_authority",
    "check_response_authority",
    "confirm_authority",
    "diagnostic_fingerprint",
    "probe_authority",
    "require_operation_authority",
]
