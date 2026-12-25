"""Read-only recovery of retained outcomes; absence never authorizes admission.

This caller-owned scope distinguishes an automatic restart from an explicitly
submitted new job. It is copied with the execution context into blocking work.
No retention horizon or permanent record of expired identities is introduced.

A recovery submits nothing unless its owner puts a :class:`RecoveryPermission` in
the scope (:func:`grant_recovery`), after proving what was never sent. The SDK
infers nothing: every submission path asks that one object, and without it all
of them refuse.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import quote

import httpx

from acessilia_sdk.toolbox.authority import check_operation_response_authority
from acessilia_sdk.toolbox.capabilities import selected_capability
from acessilia_sdk.toolbox.operation import (
    OperationContext,
    authority_ids_match,
    current_operation,
    operation_attempt,
    operation_headers,
)

#: How often a pending operation's status is read when the Toolbox does not say.
_POLL_SECONDS = 1.0
#: The least time a status read gets, even when the wait is about to end.
_LAST_READ_SECONDS = 5.0


class RecoveryPermission(Protocol):
    """What one recovered job may still send, decided by the service that owns it."""

    def may_send(
        self, capability_id: str, version: int | None, operation: OperationContext | None
    ) -> bool:
        """Whether this call may be submitted now.

        ``operation`` is the call's identity, ``None`` for a call that has none.
        """


@dataclass
class _Recovery:
    """One recovery. Copies of the context share it, so a permission granted
    inside the job also covers its later work, until the recovery ends."""

    permission: RecoveryPermission | None = None


_RECOVERY: ContextVar[_Recovery | None] = ContextVar("toolbox_automatic_recovery", default=None)


class ToolboxRecoveryRequired(RuntimeError):
    """Suspend local recovery without declaring a provider/physical outcome.

    Deliberately separate from provider errors: callers must not turn missing
    recovery evidence into a retry, secondary-provider degradation or cleanup.
    """

    def __init__(self, reason: str, *, http_status: int | None = None) -> None:
        super().__init__("Automatic recovery requires explicit reconciliation")
        self.reason = reason
        self.http_status = http_status


def is_automatic_recovery() -> bool:
    return _RECOVERY.get() is not None


def grant_recovery(permission: RecoveryPermission) -> None:
    """Give the current recovery the permission its owner proved."""
    recovery = _RECOVERY.get()
    if recovery is None:
        raise RuntimeError("There is no automatic recovery to give a permission to")
    recovery.permission = permission


def recovery_permission() -> RecoveryPermission | None:
    """The current recovery's permission; ``None`` when it has none, the default."""
    recovery = _RECOVERY.get()
    return None if recovery is None else recovery.permission


def may_submit(capability_id: str, version: int | None = None) -> bool:
    """Whether the current run may submit this call: always, outside a recovery."""
    if not is_automatic_recovery():
        return True
    permission = recovery_permission()
    return permission is not None and permission.may_send(
        capability_id, version, current_operation()
    )


def require_new_execution(capability_id: str, version: int | None = None) -> None:
    if not may_submit(capability_id, version):
        raise ToolboxRecoveryRequired("execution_submission_forbidden")


@contextmanager
def automatic_recovery(enabled: bool = True) -> Iterator[None]:
    """Only the trusted worker selects this scope, never a remote response."""
    if type(enabled) is not bool:
        raise TypeError("Recovery mode requires an explicit boolean")
    with ExitStack() as scope:
        scope.callback(_RECOVERY.reset, _RECOVERY.set(_Recovery() if enabled else None))
        yield


async def recover_result(
    http: httpx.AsyncClient,
    capability_id: str,
    *,
    provider: str | None,
    version: int | None = None,
    wait_seconds: float = 0.0,
) -> dict[str, Any]:
    """GET a retained result at the original authority, with no admission POST.

    A separate GET preflight followed by an execution POST is insufficient:
    pruning between those requests could turn the POST into a new admission.
    Non-terminal, expired, missing or unverifiable outcomes suspend this run. A
    recovery with a permission first waits up to ``wait_seconds`` for an
    operation that is still running, reading its status only.
    """
    operation = current_operation()
    if operation is None or not operation.verify_authority or not operation.authority_id:
        raise ToolboxRecoveryRequired("unverified_correlation")
    try:
        spec = selected_capability(capability_id, version)
        if spec is None:
            raise ToolboxRecoveryRequired("unregistered_capability")
        contract_version = spec.contract_version
        if recovery_permission() is not None:
            await _wait_until_terminal(http, operation, wait_seconds)
        with operation_attempt():
            response = await http.get(
                f"/v1/operations/{quote(operation.operation_id, safe='')}/result",
                headers=operation_headers(),
            )
        check_operation_response_authority(response, operation, base_url=str(http.base_url))
        if response.status_code != 200:
            raise ToolboxRecoveryRequired("result_unavailable", http_status=response.status_code)
        result = response.json()
        if not isinstance(result, dict) or any((
            result.get("operation_id") != operation.operation_id,
            not authority_ids_match(operation.authority_id, result.get("authority_id")),
            result.get("contract_version") != "operations.v1-candidate",
            result.get("capability") != f"{capability_id}@{contract_version}",
            result.get("provider") != provider,
            result.get("capability_version") != contract_version,
            result.get("task_id", operation.task_id) != operation.task_id,
            result.get("status") != "succeeded",
        )):
            raise ToolboxRecoveryRequired("invalid_result")
        return result
    except ToolboxRecoveryRequired:
        raise
    except Exception as exc:
        # Identity refusals and malformed/failed reads are all inconclusive.
        raise ToolboxRecoveryRequired("unconfirmed_result") from exc


async def _wait_until_terminal(
    http: httpx.AsyncClient, operation: OperationContext, wait_seconds: float
) -> None:
    """Read the operation's status until it ends; suspend when that is unknown.

    No read outlives the wait by more than ``_LAST_READ_SECONDS``, whatever the
    client's own timeout.
    """
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            async with asyncio.timeout(max(deadline - time.monotonic(), _LAST_READ_SECONDS)):
                with operation_attempt():
                    response = await http.get(
                        f"/v1/operations/{quote(operation.operation_id, safe='')}",
                        headers=operation_headers(),
                    )
        except TimeoutError as exc:
            raise ToolboxRecoveryRequired("operation_wait_timeout", http_status=504) from exc
        check_operation_response_authority(response, operation, base_url=str(http.base_url))
        if response.status_code != 200:
            raise ToolboxRecoveryRequired("result_unavailable", http_status=response.status_code)
        status = response.json()
        if not isinstance(status, dict) or status.get("operation_id") != operation.operation_id:
            raise ToolboxRecoveryRequired("invalid_result")
        if status.get("terminal") is True:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ToolboxRecoveryRequired("operation_wait_timeout", http_status=504)
        await asyncio.sleep(min(_POLL_SECONDS, remaining))


__all__ = [
    "RecoveryPermission",
    "ToolboxRecoveryRequired",
    "automatic_recovery",
    "grant_recovery",
    "is_automatic_recovery",
    "may_submit",
    "recovery_permission",
]
