"""Best-effort cancellation of the Toolbox operations owned by a job.

This module never raises: a cancel request that fails is reported to the job
status and logged, so the user's cancel still ends the local job.  The original
``run_blocking`` wait is unchanged (ADR-0019).
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import cast

from acessilia_core.logger import logger
from acessilia_core.ports import OperationKind
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.toolbox import OperationCancelResult, ToolboxOperationClient
from backend.config.core_config import core_config_from_settings
from backend.config.settings import settings
from backend.services import operation_journal
from backend.services.operation_journal import OperationJournalError
from backend.services.operation_registry import ActiveOperation, operation_registry


def _cancellable(task_id: str) -> list[ActiveOperation]:
    """The operations of the job that may still be running.

    The journal is authoritative after a restart and when an in-memory snapshot
    predates the pre-submit authority commit; it is never rebound from config.
    """
    targets = {
        op.operation_id: op
        for op in operation_registry.active(task_id) + operation_registry.possibly_active(task_id)
    }
    for entry in operation_journal.list_task_entries(task_id):
        never_sent = entry.state == "reserved" and entry.submitted_at is None
        if entry.state in operation_journal.TERMINAL_STATES:
            targets.pop(entry.operation_id, None)
        elif never_sent and entry.operation_id not in targets:
            # No call of this process holds it either: there is nothing to cancel,
            # and its 404 would hide the other answers.
            continue
        elif entry.state in operation_journal.POSSIBLY_ACTIVE_STATES:
            targets[entry.operation_id] = ActiveOperation(
                task_id, entry.operation_id, cast(OperationKind, entry.slot), entry.created_at or 0,
                entry.authority, entry.verify_authority,
            )
    return list(targets.values())


async def cancel_task_operations(task_id: str) -> str:
    """Ask the Toolbox to cancel every active operation of ``task_id``.

    Returns one machine-readable state for the job status:
    ``none`` (nothing was active), ``requested`` (at least one cancel was
    accepted), ``finished`` (only operations that had already ended),
    ``not_found`` (at least one operation is unknown to every endpoint, and the
    others had already ended) or
    ``failed`` (a request was inconclusive, failed or the whole batch exceeded
    the short budget).  A failure is never hidden by another operation's
    success.
    """
    operation_registry.cancel_task(task_id)
    try:
        active = _cancellable(task_id)
    except OperationJournalError as exc:
        logger.warning("Cannot recover cancellation authority for task {}: {}", task_id, exc)
        return "failed"
    if not active:
        return "none"

    timeout = max(0.1, float(settings.toolbox_cancel_timeout_seconds))
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        client = make_toolbox_client(
            ToolboxOperationClient, core_config_from_settings().toolbox
        )
    except Exception as exc:  # noqa: BLE001 - cancellation must never fail the job
        logger.warning(
            "Toolbox cancellation is not configured for task {}: {}", task_id, exc
        )
        return "failed"
    results: list[OperationCancelResult | BaseException] | None = None
    closed = True
    try:
        try:
            results = await asyncio.wait_for(
                asyncio.gather(
                    *(
                        _cancel_operation(client, task_id, operation, timeout)
                        for operation in active
                    ),
                    return_exceptions=True,
                ),
                timeout=timeout,
            )
        except TimeoutError:
            logger.warning(
                "Toolbox cancellation for task {} exceeded {} s; local cancel continues",
                task_id,
                timeout,
            )
        if results is not None:
            _log_results(task_id, active, results)
            _record_cancellation_outcomes(task_id, active, results)
        else:
            _record_inconclusive_timeout(task_id, active)
    finally:
        # Cleanup shares the same wall-clock budget: a slow or failing close
        # must not turn a user cancel into an API error, nor outlive the
        # configured budget.
        closed = await _close_within_budget(
            client, deadline - asyncio.get_running_loop().time(), task_id
        )
    if results is None or not closed:
        return "failed"
    return _summarize(results)


async def _cancel_operation(
    client: ToolboxOperationClient, task_id: str, operation: ActiveOperation, timeout: float,
) -> OperationCancelResult:
    if not operation.verify_authority:
        return await client.cancel(
            operation.operation_id, task_id=task_id, timeout_seconds=timeout,
        )
    result = await client.cancel(
        operation.operation_id, task_id=task_id, timeout_seconds=timeout,
        expected_authority_id=operation.authority, verify_authority=True,
    )
    if (
        result.error or not operation.authority
        or operation.authority.casefold() == "unknown"
        or result.authority_id != operation.authority
        or result.operation_id != operation.operation_id or result.task_id != task_id
        or result.state not in {"queued", "running", "reconciling", "finished", "failed", "cancelled"}
        or type(result.terminal) is not bool
        or result.terminal != (result.state in {"finished", "failed", "cancelled"})
    ):
        return OperationCancelResult(
            operation.operation_id, "failed", False,
            error="durable cancellation evidence is inconclusive or does not match",
        )
    return result


def _log_results(
    task_id: str,
    active: list[ActiveOperation],
    results: list[OperationCancelResult | BaseException],
) -> None:
    for operation, result in zip(active, results):
        if isinstance(result, BaseException):
            logger.warning(
                "Toolbox cancellation failed for task {} operation {} ({}): {}",
                task_id,
                operation.operation_id,
                operation.kind,
                result,
            )
        elif result.error:
            logger.warning(
                "Toolbox cancellation was not confirmed for task {} operation {} ({}): {}",
                task_id,
                operation.operation_id,
                operation.kind,
                result.error,
            )
        else:
            logger.info(
                "Toolbox cancellation for task {} operation {} ({}): {}",
                task_id,
                operation.operation_id,
                operation.kind,
                result.state,
            )


async def _close_within_budget(
    client: ToolboxOperationClient, budget: float, task_id: str
) -> bool:
    """Close the cancel client inside ``budget``; return whether it closed.

    The caller records ``failed`` when it returns ``False``.  Nothing here ever
    raises: the local cancellation is already persisted and must not fail.
    """
    if budget <= 0:
        logger.warning(
            "No cancel budget left to close the Toolbox client for task {}; "
            "closing it in the background",
            task_id,
        )
        _close_in_background(client, task_id)
        return False
    try:
        await asyncio.wait_for(client.close(), timeout=budget)
    except TimeoutError:
        logger.warning(
            "Closing the Toolbox cancellation client for task {} exceeded {:.2f} s; "
            "closing it in the background",
            task_id,
            budget,
        )
        _close_in_background(client, task_id)
        return False
    except Exception as exc:  # noqa: BLE001 - cancellation must never fail the job
        logger.warning(
            "Closing the Toolbox cancellation client for task {} failed: {}",
            task_id,
            exc,
        )
        return False
    return True


#: Background closes still running. The event loop keeps only a weak
#: reference to a task, so one nobody holds can be collected before it ends.
_BACKGROUND_CLOSES: set[asyncio.Task] = set()


def _close_in_background(client: ToolboxOperationClient, task_id: str) -> None:
    """Release the connections without delaying the API any further."""

    async def close() -> None:
        try:
            await client.close()
        except Exception as exc:  # noqa: BLE001 - nothing left to report it to
            logger.warning(
                "Deferred close of the Toolbox cancellation client for task {} failed: {}",
                task_id,
                exc,
            )

    task = asyncio.create_task(close())
    _BACKGROUND_CLOSES.add(task)
    task.add_done_callback(_BACKGROUND_CLOSES.discard)


def _record_cancellation_outcomes(
    task_id: str,
    active: list[ActiveOperation],
    results: list[OperationCancelResult | BaseException],
) -> None:
    """Apply conservative DO-03 journal/registry updates without ever raising.

    ``cancel_requested`` acknowledges intent but never proves physical
    termination; verified ``cancelled`` or ``finished`` additionally needs
    correlated idle/drained physical evidence to clear the reservation.
    """
    for operation, result in zip(active, results):
        try:
            if isinstance(result, BaseException) or result.error:
                operation_journal.set_state(
                    task_id, operation.operation_id, "unresolved"
                )
            elif result.legacy_state == "cancel_requested":
                operation_journal.set_state(
                    task_id, operation.operation_id, "cancel_requested"
                )
            elif result.state in {"cancelled", "finished", "failed"}:
                # Legacy failed means an inconclusive cancel, not a retained
                # terminal failure. Only verified evidence can distinguish it.
                if result.state == "failed" and not operation.verify_authority:
                    operation_journal.set_state(task_id, operation.operation_id, "unresolved")
                    continue
                if operation.verify_authority and result.physical_execution not in {"idle", "drained"}:
                    operation_registry.finish(task_id, operation.operation_id, state="unresolved")
                    operation_journal.set_state(task_id, operation.operation_id, "unresolved")
                    continue
                operation_registry.reconcile_terminal(
                    task_id, operation.operation_id, state=result.state
                )
            else:
                operation_journal.set_state(task_id, operation.operation_id, "unresolved")
        except OperationJournalError as exc:
            logger.warning(
                "Could not persist cancellation state for task {} operation {}: {}",
                task_id,
                operation.operation_id,
                exc,
            )


def _record_inconclusive_timeout(
    task_id: str, active: list[ActiveOperation]
) -> None:
    """Mark timed-out cancel targets unresolved under conservative DO-03."""
    for operation in active:
        try:
            operation_journal.set_state(task_id, operation.operation_id, "unresolved")
        except OperationJournalError as exc:
            logger.warning(
                "Could not mark task {} operation {} unresolved after cancel timeout: {}",
                task_id,
                operation.operation_id,
                exc,
            )


def _summarize(
    results: Iterable[OperationCancelResult | BaseException],
) -> str:
    states = [
        None if isinstance(result, BaseException) or result.error else result.legacy_state
        for result in results
    ]
    # An inconclusive operation may still be running, so it is never hidden by
    # another operation's acknowledgement or finished state.
    if any(state is None or state == "failed" for state in states):
        return "failed"
    if any(state in {"cancel_requested", "cancelled"} for state in states):
        return "requested"
    if states and all(state == "finished" for state in states):
        return "finished"
    # A 404 does not prove that an operation ended, so it is not hidden by one
    # that did; it is not a failed request either.
    if states and all(state in {"finished", "not_found"} for state in states):
        return "not_found"
    return "failed"


__all__ = ["cancel_task_operations"]
