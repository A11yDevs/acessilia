"""Read-only recovery of retained outcomes; absence never authorizes admission.

This caller-owned scope distinguishes an automatic restart from an explicitly
submitted new job. It is copied with the execution context into blocking work.
No retention horizon or permanent record of expired identities is introduced.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from typing import Any
from urllib.parse import quote

import httpx

from acessilia_sdk.toolbox.authority import check_operation_response_authority
from acessilia_sdk.toolbox.capabilities import selected_capability
from acessilia_sdk.toolbox.operation import (
    authority_ids_match,
    current_operation,
    operation_attempt,
    operation_headers,
)

_RECOVERING: ContextVar[bool] = ContextVar("toolbox_automatic_recovery", default=False)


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
    return _RECOVERING.get()


def require_new_execution() -> None:
    if is_automatic_recovery():
        raise ToolboxRecoveryRequired("execution_submission_forbidden")


@contextmanager
def automatic_recovery(enabled: bool = True) -> Iterator[None]:
    """Only the trusted worker selects this scope, never a remote response."""
    if type(enabled) is not bool:
        raise TypeError("Recovery mode requires an explicit boolean")
    with ExitStack() as scope:
        scope.callback(_RECOVERING.reset, _RECOVERING.set(enabled))
        yield


async def recover_result(
    http: httpx.AsyncClient,
    capability_id: str,
    *,
    provider: str | None,
    version: int | None = None,
) -> dict[str, Any]:
    """GET a retained result at the original authority, with no admission POST.

    A separate GET preflight followed by an execution POST is insufficient:
    pruning between those requests could turn the POST into a new admission.
    Non-terminal, expired, missing or unverifiable outcomes suspend this run.
    """
    operation = current_operation()
    if operation is None or not operation.verify_authority or not operation.authority_id:
        raise ToolboxRecoveryRequired("unverified_correlation")
    try:
        spec = selected_capability(capability_id, version)
        if spec is None:
            raise ToolboxRecoveryRequired("unregistered_capability")
        contract_version = spec.contract_version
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


__all__ = ["ToolboxRecoveryRequired", "automatic_recovery", "is_automatic_recovery"]
