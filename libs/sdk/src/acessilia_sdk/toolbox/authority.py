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

Toolbox does not yet publish a dedicated identity field for this (Toolbox
#255 owns that contract: its durable operational store is the store/DB this
identity is meant to come from). Pending that, :func:`probe_authority`
queries the only authenticated surface already published,
``GET /v1/health``, for the candidate-contract header/body field
(``X-Acessilia-Authority-Id``). Two things this module deliberately never
does, both regressions fixed from the pre-reconciliation #1085 probe:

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

from dataclasses import dataclass
from typing import Literal

import httpx

from acessilia_sdk.toolbox.errors import (
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
)
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    OperationContext,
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


async def probe_authority(http: httpx.AsyncClient) -> AuthorityProbe:
    """Query the Toolbox's authenticated contractual surface for its disclosed identity.

    Calls the already-published ``GET /v1/health`` (authenticated: it goes
    through the client's configured auth headers like any other request) and
    looks for the candidate-contract field, as a response header first and
    the JSON body second. A transport failure, timeout, ``401``, or any
    other non-success status is ``"failed"``; a reachable response
    disclosing neither field is ``"undisclosed"`` (today's Toolbox, pending
    #255's contract). Neither is ever coerced into a positive identity --
    see :func:`confirm_authority`.
    """
    try:
        response = await http.get("/v1/health")
    except httpx.TimeoutException as exc:
        return AuthorityProbe("failed", None, None, f"timeout: {exc}")
    except httpx.RequestError as exc:
        return AuthorityProbe("failed", None, None, f"unreachable: {exc}")
    if response.status_code == 401:
        return AuthorityProbe("failed", None, None, "unauthorized")
    if response.is_error:
        return AuthorityProbe("failed", None, None, f"http {response.status_code}")
    try:
        payload = response.json()
    except ValueError:
        payload = None
    fingerprint = diagnostic_fingerprint(payload)
    body_field = payload.get("authority_id") if isinstance(payload, dict) else None
    disclosed = normalize_authority_id(
        response.headers.get(AUTHORITY_ID_HEADER)
    ) or normalize_authority_id(body_field if isinstance(body_field, str) else None)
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
    - ``expected is not None`` and it differs from ``probe.authority_id``:
      raises :class:`ToolboxAuthoritySubstituted` -- a confirmed, positively
      disclosed different identity.
    - Otherwise: returns the confirmed identity (``first_admission=True``
      when ``expected`` was ``None``, i.e. nothing was bound to compare
      against yet and this probe establishes it).
    """
    if probe.outcome != "confirmed":
        raise ToolboxAuthorityUnconfirmed(
            f"{base_url}: could not confirm the operational authority "
            f"({probe.detail}); refusing to submit without a verified identity"
        )
    if expected is not None and probe.authority_id != expected:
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

    A second, independent check on the *actual* dispatched request's own
    response -- not the earlier probe -- so an authority swapped in right
    after a successful pre-flight confirmation (the same race the candidate
    contract's server-side ``409 authority_mismatch`` also guards against)
    is still caught here even against a Toolbox that does not yet enforce it
    itself. A response that discloses nothing is not re-litigated as a fresh
    "unconfirmed" refusal here (the pre-flight probe already settled that);
    only a *positively different* disclosed value is ever treated as proof
    of substitution.
    """
    disclosed = normalize_authority_id(response.headers.get(AUTHORITY_ID_HEADER))
    if disclosed is not None and disclosed != expected:
        raise ToolboxAuthoritySubstituted(
            f"{base_url} was admitted under authority {expected!r}; this "
            f"attempt's response answers as {disclosed!r}, refusing its result"
        )


def check_operation_response_authority(
    response: httpx.Response, operation: OperationContext | None, *, base_url: str
) -> None:
    """:func:`check_response_authority`, gated the same way on every call site.

    A no-op unless ``operation`` opted into verification
    (``verify_authority``) and has a confirmed/expected authority bound --
    shared by every dispatch point (:mod:`acessilia_sdk.toolbox.client` and
    :mod:`acessilia_sdk.toolbox.transport`) so the gating condition lives
    once, not once per call site.
    """
    if (
        operation is None
        or not operation.verify_authority
        or operation.authority_id is None
    ):
        return
    check_response_authority(response, expected=operation.authority_id, base_url=base_url)


__all__ = [
    "AuthorityConfirmation",
    "AuthorityProbe",
    "ProbeOutcome",
    "check_operation_response_authority",
    "check_response_authority",
    "confirm_authority",
    "diagnostic_fingerprint",
    "probe_authority",
]
