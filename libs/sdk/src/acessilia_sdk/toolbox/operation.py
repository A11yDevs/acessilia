"""Operation identifiers carried by Toolbox HTTP requests.

The caller (the agentic core) owns ``task_id`` and ``operation_id``; the SDK
owns ``attempt_id``.  One logical operation may span retries and endpoint
failover, so the operation id stays stable while each network attempt gets a
new attempt id.  The identifiers travel as headers and are optional: callers
that do not set a context keep the pre-ADR-0019 behaviour.

This module is pure: it reads no settings, environment or global state beyond
a :mod:`contextvars` value scoped to the current async task.  Concurrent jobs
in one process therefore do not share each other's identifiers.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

OPERATION_ID_HEADER = "X-Acessilia-Operation-Id"
TASK_ID_HEADER = "X-Acessilia-Task-Id"
ATTEMPT_ID_HEADER = "X-Acessilia-Attempt-Id"
#: Candidate-contract header (ref c5f75142, Toolbox #255) a Toolbox response
#: uses to disclose the opaque identity of the authority that answered,
#: persisted-store-backed rather than inferred from the reachability URL.
#: See :mod:`acessilia_sdk.toolbox.authority`.
AUTHORITY_ID_HEADER = "X-Acessilia-Authority-Id"
#: Candidate-contract header (ref c5f75142, Toolbox #255) carrying the
#: identity a durable, identified call expects to still be talking to.
#: Sent on every attempt that has a confirmed or previously-bound authority,
#: so a Toolbox that implements the candidate contract can itself refuse a
#: mismatch (``409 authority_mismatch``) as a second, server-side defense
#: alongside the SDK's own pre-flight and per-response checks
#: (:mod:`acessilia_sdk.toolbox.authority`).
EXPECTED_AUTHORITY_ID_HEADER = "X-Acessilia-Expected-Authority-Id"

_CURRENT: ContextVar[OperationContext | None] = ContextVar(
    "acessilia_toolbox_operation", default=None
)


@dataclass(frozen=True)
class OperationAttemptInfo:
    """Correlation metadata handed to the caller's pre-attempt hook before dispatch."""

    task_id: str
    operation_id: str
    attempt_id: str
    authority_id: str


#: Caller-supplied hook invoked right before each HTTP attempt leaves the SDK.
#: Raising from this hook aborts the attempt fail-closed before any bytes are sent.
BeforeAttemptHook = Callable[[OperationAttemptInfo], None]


@dataclass(frozen=True)
class OperationContext:
    """Identifiers of one logical remote operation and its current attempt.

    ``authority_id`` is the expected operational authority recovered from the
    Core journal (``None`` on a first admission nothing has bound yet).
    ``verify_authority`` opts a call into the AR-02 live confirmation
    performed inside ``_with_failover`` (ref c5f75142): probing the
    authenticated Toolbox surface for its disclosed identity before dispatch
    and checking every attempt's actual response, rather than trusting
    ``authority_id`` (or a configured endpoint's placeholder) unconfirmed.
    Defaults to ``False`` so every pre-existing caller keeps today's
    behaviour unchanged; see :mod:`acessilia_sdk.toolbox.authority`.
    """

    task_id: str
    operation_id: str
    attempt_id: str | None = None
    authority_id: str | None = None
    verify_authority: bool = False
    on_before_attempt: BeforeAttemptHook | None = None


def normalize_authority_id(
    authority_id: str | None, *, verified: bool = False,
) -> str | None:
    """Canonicalize an opaque authority identity for stable comparison/storage.

    Shared with :mod:`backend.services.operation_journal`, which persists the
    same disclosed value on verified submissions. Comparisons against older
    journal bindings use :func:`authority_ids_match` without rewriting them.
    The default preserves the legacy URL-placeholder normalization.
    """
    if authority_id is None:
        return None
    normalized = authority_id.strip()
    if not verified:
        normalized = normalized.rstrip("/")
    return normalized or None


def authority_ids_match(expected: object, observed: object) -> bool:
    """Compare with pre-upgrade journal normalization without changing stored IDs.

    Historical verified bindings lost trailing slashes. Preserve continuity
    across that upgrade; missing/UNKNOWN evidence never establishes a match.
    """
    if not isinstance(expected, str) or not isinstance(observed, str):
        return False
    bound = normalize_authority_id(expected)
    return bound is not None and bound.casefold() != "unknown" and bound == normalize_authority_id(observed)


def capability_identity(payload: Mapping[str, object]) -> str | None:
    """Canonical ``capability@version`` from an operation wire body.

    The Toolbox status projection sends the bare capability id with the
    version beside it (``capability`` + ``capability_version``), while the
    retained result carries the already composed ``capability@version``.
    Both are lossless representations of the same identity, so reconstruct
    the canonical form from either shape instead of assuming one of them
    (RV-04). An embedded version that disagrees with ``capability_version``
    is ambiguous and yields ``None``.
    """
    capability = payload.get("capability")
    version = payload.get("capability_version")
    if not isinstance(capability, str) or not capability:
        return None
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return None
    name, separator, embedded = capability.rpartition("@")
    if separator:
        if not name or embedded != str(version):
            return None
        return capability
    return f"{capability}@{version}"


def new_operation_id() -> str:
    """A fresh, log-safe operation id.  The caller decides when to reuse it."""
    return uuid.uuid4().hex


def new_attempt_id() -> str:
    """A fresh attempt id for one HTTP request, including a retry."""
    return uuid.uuid4().hex


def current_operation() -> OperationContext | None:
    """The operation context of the current async task, if any."""
    return _CURRENT.get()


@contextmanager
def operation_context(
    task_id: str,
    operation_id: str,
    *,
    attempt_id: str | None = None,
    authority_id: str | None = None,
    verify_authority: bool = False,
    on_before_attempt: BeforeAttemptHook | None = None,
) -> Iterator[OperationContext]:
    """Attach identifiers to every Toolbox request made inside the block."""
    if not task_id:
        raise ValueError("task_id must not be empty")
    if not operation_id:
        raise ValueError("operation_id must not be empty")
    context = OperationContext(
        task_id=task_id,
        operation_id=operation_id,
        attempt_id=attempt_id,
        authority_id=normalize_authority_id(authority_id, verified=verify_authority),
        verify_authority=verify_authority,
        on_before_attempt=on_before_attempt,
    )
    token = _CURRENT.set(context)
    try:
        yield context
    finally:
        _CURRENT.reset(token)


@contextmanager
def bind_authority(authority_id: str | None) -> Iterator[OperationContext | None]:
    """Rebind the current operation's ``authority_id`` for the enclosed block.

    Used by ``_with_failover`` once an endpoint's effective authority has
    been confirmed (first admission) or re-confirmed (resume), so every
    attempt made inside -- including retries -- carries it in
    ``X-Acessilia-Expected-Authority-Id`` and reports it to
    ``on_before_attempt``. A no-op outside an operation context or without a
    confirmed identity to bind.
    """
    context = _CURRENT.get()
    if context is None or authority_id is None:
        yield context
        return
    token = _CURRENT.set(replace(context, authority_id=authority_id))
    try:
        yield _CURRENT.get()
    finally:
        _CURRENT.reset(token)


@contextmanager
def operation_attempt() -> Iterator[OperationContext | None]:
    """Give the current operation a fresh attempt id for one request.

    A retry or a failover enters this block again, so the same operation id
    reaches the Toolbox with a different attempt id.  Without an operation
    context this is a no-op, keeping identifier-free callers unchanged.
    """
    context = _CURRENT.get()
    if context is None:
        yield None
        return
    token = _CURRENT.set(replace(context, attempt_id=new_attempt_id()))
    try:
        yield _CURRENT.get()
    finally:
        _CURRENT.reset(token)


def operation_headers() -> dict[str, str]:
    """Headers for the current operation, or an empty mapping."""
    context = _CURRENT.get()
    if context is None:
        return {}
    headers = {
        TASK_ID_HEADER: context.task_id,
        OPERATION_ID_HEADER: context.operation_id,
    }
    if context.attempt_id:
        headers[ATTEMPT_ID_HEADER] = context.attempt_id
    if context.verify_authority and context.authority_id:
        headers[EXPECTED_AUTHORITY_ID_HEADER] = context.authority_id
    return headers


__all__ = [
    "ATTEMPT_ID_HEADER",
    "AUTHORITY_ID_HEADER",
    "EXPECTED_AUTHORITY_ID_HEADER",
    "OPERATION_ID_HEADER",
    "TASK_ID_HEADER",
    "BeforeAttemptHook",
    "OperationAttemptInfo",
    "OperationContext",
    "authority_ids_match",
    "bind_authority",
    "capability_identity",
    "current_operation",
    "new_attempt_id",
    "new_operation_id",
    "normalize_authority_id",
    "operation_attempt",
    "operation_context",
    "operation_headers",
]
