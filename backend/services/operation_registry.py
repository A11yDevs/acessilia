"""Process-local registry of remote operations owned by a running job.

ADR-0019 names every logical remote call and lets the Toolbox join an
``operation_id`` it already knows. This registry finds the operations a job
must cancel; the durable part of the identity lives in
:mod:`backend.services.operation_journal`, so a call repeated after a core
restart reaches the Toolbox under the same id instead of starting a new
provider execution (#407, #639).

Fail-closed & conservative DO-03 guarantees:
- Durable identity reservation happens BEFORE ``begin()`` returns (and therefore
  before first submission). Any SQLite failure propagates as
  :class:`OperationJournalUnavailableError` and prevents submission.
- An already-active slot never silently mints a second UUID or clobbers the
  durable journal: concurrent/duplicate in-process ``begin()`` on the same
  ``(task_id, kind)`` raises :class:`OperationSlotActiveError`.
- Operational authority binding and submission intent (:meth:`mark_submitted`)
  are persisted in SQLite BEFORE any HTTP attempt leaves the SDK.
- Under conservative DO-03 accounting, operations whose local wait ended with
  timeout, transport outage, or cancel acknowledgement remain tracked in
  ``possibly_active`` until a confirmed terminal outcome is recorded.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, replace

from acessilia_core.ports import CallOperationSlot, OperationKind
from acessilia_core.remote_call_correlation import (
    CallOperationLookup,
    CallOperationRecord,
)
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
)
from backend.services import operation_journal
from backend.services.operation_journal import (
    TERMINAL_STATES,
    UNCERTAIN_STATES,
    JournalEntry,
    OperationJournalError,
)
from backend.services.recovery_permission import pilot_recovery, unreserved_reason


class RemoteOperationCancelled(Exception):
    """A new remote operation was refused because its job is being cancelled."""


class OperationSlotActiveError(OperationJournalError):
    """The same ``(task_id, slot)`` is already active in this process."""


@dataclass(frozen=True)
class ActiveOperation:
    task_id: str
    operation_id: str
    kind: OperationKind
    started_at: float
    authority: str | None = None
    verify_authority: bool = True


class OperationRegistry:
    """Thread-safe map of task id to its active and possibly-active operations."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_task: dict[str, dict[str, ActiveOperation]] = {}
        self._possibly_active: dict[str, dict[str, ActiveOperation]] = {}
        self._reserving: set[tuple[str, str]] = set()
        self._cancelled_tasks: set[str] = set()

    def begin(
        self,
        task_id: str,
        kind: OperationKind,
        *,
        authority: str | None = None,
        capability: str | None = None,
        request_fingerprint: str | None = None,
        verify_authority: bool | None = None,
    ) -> ActiveOperation:
        """Atomically reserve/recover and register one logical call before submission.

        Raises:
            RemoteOperationCancelled: The task is being cancelled.
            OperationSlotActiveError: ``(task_id, kind)`` is already active or reserving.
            OperationJournalUnavailableError: SQLite journal could not be read or committed.
            OperationAuthorityMismatchError: Stored operation belongs to another authority.
            OperationCorrelationConflictError: Stored correlation conflicts with this request.
        """
        recovering = is_automatic_recovery()
        permission = pilot_recovery()
        candidate_id = None if recovering else uuid.uuid4().hex
        slot_key = (task_id, str(kind))
        with self._lock:
            if task_id in self._cancelled_tasks:
                raise RemoteOperationCancelled(task_id)
            active_ops = self._by_task.get(task_id, {})
            if slot_key in self._reserving or any(
                op.kind == kind for op in active_ops.values()
            ):
                raise OperationSlotActiveError(
                    f"Operation slot {kind!r} is already active for task {task_id!r}"
                )
            self._reserving.add(slot_key)

        try:
            reservation = operation_journal.reserve(
                task_id,
                str(kind),
                authority=authority,
                capability=capability,
                request_fingerprint=request_fingerprint,
                candidate_operation_id=candidate_id,
                verify_authority=verify_authority,
                allow_create=not recovering,
                absence_proof=None if permission is None else permission.confirm,
            )
            if permission is not None:
                permission.opened(reservation.entry)
            operation = ActiveOperation(
                task_id=task_id,
                operation_id=reservation.entry.operation_id,
                kind=kind,
                started_at=time.time(),
                authority=reservation.entry.authority,
                verify_authority=reservation.entry.verify_authority,
            )
            with self._lock:
                if task_id in self._cancelled_tasks:
                    raise RemoteOperationCancelled(task_id)
                operations = self._by_task.setdefault(task_id, {})
                if operation.operation_id in operations:
                    raise OperationSlotActiveError(
                        f"Operation {operation.operation_id!r} is already active "
                        f"for task {task_id!r}"
                    )
                operations[operation.operation_id] = operation
            return operation
        except OperationJournalError as exc:
            if recovering:
                raise ToolboxRecoveryRequired(unreserved_reason(exc, permission)) from exc
            raise
        finally:
            with self._lock:
                self._reserving.discard(slot_key)

    def authority_for(self, task_id: str, operation_id: str) -> str | None:
        """Return the bound operational authority currently known for ``operation_id``."""
        with self._lock:
            op = self._by_task.get(task_id, {}).get(operation_id)
            if op is None:
                op = self._possibly_active.get(task_id, {}).get(operation_id)
            return op.authority if op is not None else None

    def requires_verification(self, task_id: str, operation_id: str) -> bool:
        with self._lock:
            op = self._by_task.get(task_id, {}).get(operation_id)
            return op.verify_authority if op is not None else True

    def mark_submitted(
        self,
        task_id: str,
        kind: OperationKind,
        operation_id: str,
        *,
        attempt_id: str | None = None,
        authority: str | None = None,
    ) -> JournalEntry:
        """Persist submission intent & authority BEFORE placing an HTTP attempt on the wire."""
        permission = pilot_recovery()
        entry = operation_journal.mark_submitted(
            task_id,
            str(kind),
            operation_id,
            attempt_id=attempt_id,
            authority=authority,
            window_proof=None if permission is None else permission.confirm,
        )
        with self._lock:
            operations = self._by_task.get(task_id)
            if operations is not None and operation_id in operations:
                current = operations[operation_id]
                if current.authority != entry.authority:
                    operations[operation_id] = replace(current, authority=entry.authority)
        return entry

    def finish(
        self,
        task_id: str,
        operation_id: str,
        *,
        state: str = "finished",
        persist: bool = True,
    ) -> None:
        """Release the active in-process entry and conservatively update state.

        When ``state`` is in :data:`UNCERTAIN_STATES` (e.g. ``unresolved`` or
        ``cancel_requested``), the operation remains accounted for under
        :meth:`possibly_active` per conservative DO-03 until confirmed terminal.
        """
        removed: ActiveOperation | None = None
        with self._lock:
            operations = self._by_task.get(task_id)
            if operations is not None:
                removed = operations.pop(operation_id, None)
                if not operations:
                    self._by_task.pop(task_id, None)
            if state in UNCERTAIN_STATES and removed is not None:
                self._possibly_active.setdefault(task_id, {})[operation_id] = removed
            elif state in TERMINAL_STATES:
                uncertain = self._possibly_active.get(task_id)
                if uncertain is not None:
                    uncertain.pop(operation_id, None)
                    if not uncertain:
                        self._possibly_active.pop(task_id, None)
        if persist and (removed is not None or state in TERMINAL_STATES):
            operation_journal.set_state(task_id, operation_id, state)

    def reconcile_terminal(
        self, task_id: str, operation_id: str, *, state: str
    ) -> bool:
        """Record a confirmed terminal outcome and clear conservative DO-03 reservation."""
        if state not in TERMINAL_STATES:
            raise ValueError(
                f"reconcile_terminal requires a terminal state in {sorted(TERMINAL_STATES)}, "
                f"got {state!r}"
            )
        # Persistence failure must not release the conservative in-memory view.
        if not operation_journal.set_state(task_id, operation_id, state):
            return False
        with self._lock:
            for mapping in (self._by_task, self._possibly_active):
                entries = mapping.get(task_id)
                if entries is not None:
                    entries.pop(operation_id, None)
                    if not entries:
                        mapping.pop(task_id, None)
        return True

    def active(self, task_id: str) -> list[ActiveOperation]:
        with self._lock:
            return list(self._by_task.get(task_id, {}).values())

    def possibly_active(self, task_id: str | None = None) -> list[ActiveOperation]:
        """Conservative DO-03 view: operations that timed out or had cancel requested
        without confirmed physical termination."""
        with self._lock:
            if task_id is not None:
                return list(self._possibly_active.get(task_id, {}).values())
            return [
                op
                for entries in self._possibly_active.values()
                for op in entries.values()
            ]

    def active_task_ids(self) -> set[str]:
        """Task ids with any active, reserving, or possibly-active operation."""
        with self._lock:
            return (
                set(self._by_task)
                | set(self._possibly_active)
                | {task_id for task_id, _ in self._reserving}
            )

    def snapshot(self) -> dict[str, int]:
        """In-process registry occupancy snapshot for minimum observability."""
        with self._lock:
            active_ops = sum(len(entries) for entries in self._by_task.values())
            uncertain_ops = sum(
                len(entries) for entries in self._possibly_active.values()
            )
            return {
                "active_operations": active_ops,
                "possibly_active_operations": active_ops + uncertain_ops,
                "uncertain_operations": uncertain_ops,
                "active_tasks": len(set(self._by_task) | set(self._possibly_active)),
                "cancelled_tasks": len(self._cancelled_tasks),
            }

    def cancel_task(self, task_id: str) -> None:
        """Refuse new operations and mark the task as cancellation-requested."""
        with self._lock:
            self._cancelled_tasks.add(task_id)

    def release_task(self, task_id: str) -> None:
        """Drop in-memory task tracking while preserving durable journal rows."""
        with self._lock:
            self._by_task.pop(task_id, None)
            self._cancelled_tasks.discard(task_id)

    def clear(self, task_id: str) -> None:
        with self._lock:
            self._by_task.pop(task_id, None)
            self._possibly_active.pop(task_id, None)
            self._cancelled_tasks.discard(task_id)
        operation_journal.forget(task_id)


operation_registry = OperationRegistry()


#: What leaves the earlier attempt of a resumed job's delivery call unsettled:
#: its identity could not be read, or the Toolbox that has it did not answer.
UNSETTLED_DELIVERY_ERRORS = (
    operation_journal.OperationJournalError,
    ToolboxAuthorityMismatch,
    ToolboxAuthoritySubstituted,
    ToolboxAuthorityUnconfirmed,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
)


class JobOperations:
    """The core's ``RemoteOperations`` port for one job, on this process's
    registry (ADR-0016, step 4; #639)."""

    def __init__(
        self, job_id: str, registry: OperationRegistry = operation_registry
    ) -> None:
        self.job_id = job_id
        self._registry = registry

    def lookup_call(self, slot: CallOperationSlot) -> CallOperationLookup:
        """Project the existing journal without interpreting absence as permission."""
        result = operation_journal.lookup(self.job_id, str(slot))
        entry = result.entry
        record = None if entry is None else CallOperationRecord(
            operation_id=entry.operation_id,
            authority=entry.authority,
            capability=entry.capability,
            request_fingerprint=entry.request_fingerprint,
            verify_authority=entry.verify_authority,
            state=entry.state,
            last_attempt_id=entry.last_attempt_id,
        )
        return CallOperationLookup(result.status, record, result.error)

    def begin(
        self,
        kind: OperationKind,
        *,
        authority: str | None = None,
        capability: str | None = None,
        request_fingerprint: str | None = None,
        verify_authority: bool | None = None,
    ) -> str:
        return self._registry.begin(
            self.job_id,
            kind,
            authority=authority,
            capability=capability,
            request_fingerprint=request_fingerprint,
            verify_authority=verify_authority,
        ).operation_id

    def requires_verification(self, operation_id: str | None = None) -> bool:
        if operation_id is None:
            return any(entry.verify_authority for entry in operation_journal.list_task_entries(self.job_id))
        return self._registry.requires_verification(self.job_id, operation_id)

    def authority_for(self, operation_id: str) -> str | None:
        return self._registry.authority_for(self.job_id, operation_id)

    def mark_submitted(
        self,
        kind: OperationKind,
        operation_id: str,
        *,
        attempt_id: str | None = None,
        authority: str | None = None,
    ) -> None:
        self._registry.mark_submitted(
            self.job_id,
            kind,
            operation_id,
            attempt_id=attempt_id,
            authority=authority,
        )

    def finish(
        self,
        operation_id: str,
        *,
        state: str = "finished",
        persist: bool = True,
    ) -> None:
        self._registry.finish(
            self.job_id, operation_id, state=state, persist=persist
        )


__all__ = [
    "ActiveOperation",
    "JobOperations",
    "OperationRegistry",
    "OperationSlotActiveError",
    "RemoteOperationCancelled",
    "UNSETTLED_DELIVERY_ERRORS",
    "operation_registry",
]
