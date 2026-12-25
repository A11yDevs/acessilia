"""What a recovered job of the commitment pilot may still send (#1068, ADR-0041).

An automatic recovery only reads, because a missing journal row usually does not
tell "never sent" from "expired". A job of the pilot can tell them apart. While
its lineage is within its window,

- the lineage and the operation journal are in the same ``history.db``, and are
  read in the same transaction (:meth:`PilotRecovery.confirm`);
- every identified call writes its row before anything is sent, and nothing
  deletes the job's rows before the window ends (``backend/service.py`` keeps them
  and the sweep retires rows older than the window).

So a row that does not exist is a call that was never reserved nor sent.

The table covers ``process()``. The delivery that follows runs outside the
recovery and never asks this object: in a pilot job, as in any other, a call it
already sent is asked again under the same identity (ADR-0020).

===============================================  ==============================
Call of a recovered pilot job                    Allowed
===============================================  ==============================
identified, row already sent                     read only, as in any recovery
identified, row ``reserved`` and never sent      one submission, same identity
identified, no row, window proven                a new reservation, one submission
no identity, ``idempotent`` in its contract      to be executed again
no identity, not ``idempotent``                  nothing: the run suspends
``math.recognize`` without an identity           never
window ended or unreadable store                 nothing: the run suspends
===============================================  ==============================

"One submission" is one command. The run that makes it repeats it, under the same
identity, only after an answer that proves that nothing was admitted: the client's
ordinary rule.

``enroll_job`` creates the object and puts it in the recovery scope. No other job
has one, so nothing changes for them.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable

from acessilia_sdk.toolbox.capabilities import selected_capability
from acessilia_sdk.toolbox.clients.math import RECOGNIZE_CAPABILITY
from acessilia_sdk.toolbox.operation import OperationContext
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired, recovery_permission
from backend.services import operation_journal as journal

#: Suspension reason when the job's lineage does not prove what was never sent.
WINDOW_UNPROVEN = "recovery_window_unproven"


class PilotRecovery:
    """The permission of one recovered pilot job; ``confirm_window`` is the
    lineage check of ``logical_commitment``, on a connection to ``history.db``."""

    def __init__(self, confirm_window: Callable[[sqlite3.Connection], None]) -> None:
        self._confirm_window = confirm_window
        self._lock = threading.Lock()
        self._opened: set[str] = set()

    def confirm(self, connection: sqlite3.Connection) -> None:
        """Raise unless the job's window is open, in the transaction that is about
        to reserve or submit a call."""
        try:
            self._confirm_window(connection)
        except Exception as exc:  # an unreadable or incompatible store proves nothing
            raise ToolboxRecoveryRequired(WINDOW_UNPROVEN) from exc

    def check(self) -> None:
        """:meth:`confirm`, in a read of its own: nothing is reserved or sent yet."""
        try:
            with journal.read_transaction() as connection:
                self.confirm(connection)
        except journal.OperationJournalError as exc:
            raise ToolboxRecoveryRequired(WINDOW_UNPROVEN) from exc

    def opened(self, entry: journal.JournalEntry) -> None:
        """Note whether this run may send the identity it holds: nobody has yet."""
        never_sent = entry.state == "reserved" and entry.submitted_at is None
        with self._lock:
            (self._opened.add if never_sent else self._opened.discard)(entry.operation_id)

    def may_send(
        self, capability_id: str, version: int | None, operation: OperationContext | None
    ) -> bool:
        if operation is None:
            spec = selected_capability(capability_id, version)
            if spec is None or not spec.idempotent or capability_id == RECOGNIZE_CAPABILITY:
                return False
        else:
            with self._lock:
                if operation.operation_id not in self._opened:
                    return False
        self.check()
        return True


def pilot_recovery() -> PilotRecovery | None:
    """The permission of the current recovery, when it is a pilot job's."""
    permission = recovery_permission()
    return permission if isinstance(permission, PilotRecovery) else None


def unreserved_reason(
    error: journal.OperationJournalError, permission: PilotRecovery | None
) -> str:
    """Why a recovery got no reservation: a store that does not answer proves no window."""
    if permission is not None and isinstance(error, journal.OperationJournalUnavailableError):
        return WINDOW_UNPROVEN
    return "journal_correlation_unavailable"


__all__ = ["WINDOW_UNPROVEN", "PilotRecovery", "pilot_recovery", "unreserved_reason"]
