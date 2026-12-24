"""Core-owned journal binding for the durable Toolbox client (#639 SDK-01).

The SDK's ``ToolboxDurableClient.submit`` never creates an identity; it only
requires a ``before_submit`` hook that persists the correlation. This module is
that hook's Core implementation, on top of :mod:`backend.services.operation_journal`:

* the ``operation_id`` is recovered (or atomically reserved once) from the
  journal BEFORE the client is called, and persisted as submitted BEFORE the
  first byte is sent;
* a journal read or write failure, an authority/fingerprint conflict or an
  inconclusive lookup sends nothing, never mints a replacement identity and is
  returned as an explicit ``unresolved`` outcome;
* after possible admission the original identity stays in the journal
  (``submitted``/``unresolved``) and is replayed unchanged on the next call.
"""

from __future__ import annotations

from typing import Any

from acessilia_core.logger import logger
from acessilia_sdk.toolbox.clients.durable import DurableOutcome, ToolboxDurableClient
from backend.services import operation_journal as journal
from backend.services.recovery_permission import pilot_recovery

#: ``DurableOutcome.code`` when no recoverable identity exists; nothing was sent.
IDENTITY_UNRECOVERABLE = "identity_unrecoverable"
#: ``DurableOutcome.code`` when the pre-submission correlation could not be persisted.
CORRELATION_NOT_PERSISTED = "correlation_not_persisted"
#: The ``unresolved`` codes of this module: there is no operation to read.
NOTHING_SENT = frozenset({IDENTITY_UNRECOVERABLE, CORRELATION_NOT_PERSISTED})


def _unresolved(operation_id: str, code: str, exc: BaseException) -> DurableOutcome:
    return DurableOutcome(
        "unresolved", operation_id, code=code, detail=f"{type(exc).__name__}: {exc}"
    )


async def submit_with_journal(
    client: ToolboxDurableClient,
    capability_id: str,
    *,
    task_id: str,
    slot: str,
    artifact_id: str,
    expected_authority_id: str,
    request_fingerprint: str | None = None,
    allow_create: bool = False,
    **submit_kwargs: Any,
) -> DurableOutcome:
    """Submit once under the journaled identity of ``(task_id, slot)``.

    A new identity is minted only when the caller opts in with
    ``allow_create=True`` (a true first submission). By default a missing or
    expired row yields ``unresolved`` instead of permission for a new identity.
    """
    try:
        # A missing store is not proof of absence and must not be recreated here.
        probe = journal.lookup(task_id, slot, store_required=True)
        if probe.is_unknown:
            raise journal.OperationJournalUnavailableError(probe.error or "journal lookup inconclusive")
        reservation = journal.reserve(
            task_id, slot, authority=expected_authority_id, capability=capability_id,
            request_fingerprint=request_fingerprint, verify_authority=True,
            allow_create=allow_create,
        )
    except Exception as exc:  # fail closed: unknown state is never absence
        logger.warning("No recoverable operation identity for %s/%s", task_id, slot, exc_info=exc)
        return _unresolved("", IDENTITY_UNRECOVERABLE, exc)
    operation_id = reservation.entry.operation_id
    permission = pilot_recovery()

    def before_submit(hook_task: str, hook_operation: str, authority: str) -> None:
        if hook_operation != operation_id:  # defensive: never submit another identity
            raise journal.OperationCorrelationConflictError(hook_operation)
        journal.mark_submitted(
            hook_task, slot, hook_operation, authority=authority,
            window_proof=None if permission is None else permission.confirm,
        )

    # The client calls ``before_submit`` before sending; any exception from it
    # means nothing was sent, and is reported as unresolved, not as absence.
    outcome = await _guarded_submit(
        client, capability_id, operation_id, task_id, artifact_id,
        expected_authority_id, before_submit, submit_kwargs,
    )
    if outcome.unresolved and outcome.code != CORRELATION_NOT_PERSISTED:
        try:
            journal.set_state(task_id, operation_id, "unresolved")
        except Exception as exc:  # the row stays submitted: still recoverable
            logger.warning("Could not mark %s unresolved", operation_id, exc_info=exc)
    return outcome


async def _guarded_submit(
    client: ToolboxDurableClient, capability_id: str, operation_id: str, task_id: str,
    artifact_id: str, expected_authority_id: str, before_submit: Any,
    submit_kwargs: dict[str, Any],
) -> DurableOutcome:
    persistence_failure: list[BaseException] = []

    def hook(task: str, operation: str, authority: str) -> None:
        try:
            before_submit(task, operation, authority)
        except Exception as exc:
            persistence_failure.append(exc)
            raise

    try:
        return await client.submit(
            capability_id, task_id=task_id, operation_id=operation_id,
            artifact_id=artifact_id, expected_authority_id=expected_authority_id,
            before_submit=hook, **submit_kwargs,
        )
    except Exception as exc:
        if persistence_failure:
            return _unresolved(operation_id, CORRELATION_NOT_PERSISTED, exc)
        raise


__all__ = [
    "CORRELATION_NOT_PERSISTED",
    "IDENTITY_UNRECOVERABLE",
    "NOTHING_SENT",
    "submit_with_journal",
]
