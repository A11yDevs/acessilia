"""Fault injection for the real SQLite operation journal (SDK-01, #639).

Faults are injected at the ``sqlite3`` connection, below the journal's own
error handling, so the journal's real rollback and fail-closed paths run.
``FakeToolbox`` is an HTTP double that deduplicates by ``operation_id`` the way
the contract requires; it is a test double, not Toolbox runtime evidence.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx
import respx

from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
)

AUTHORITY = "journal-fault-store"
URL = "http://journal-fault.test"
RESULT = {
    "status": "succeeded", "capability": "math.recognize", "provider": "fixture-provider",
    "document": {"latex": "x + y", "confidence": 0.9}, "provenance": {"provider_version": "fixture-1"},
}

#: Statement predicates for the journal's real SQL.
READ = lambda sql: "FROM operation_journal" in sql  # noqa: E731
COMMIT = lambda sql: sql == "COMMIT"  # noqa: E731
MARK_SUBMITTED = lambda sql: "SET state=?, updated_at=?, authority=?, submitted_at=?" in sql  # noqa: E731
SET_STATE = lambda sql: "SET state=?, updated_at=?" in sql and "state NOT IN" in sql  # noqa: E731


@contextmanager
def journal_fault(monkeypatch, predicate: Callable[[str], bool]) -> Iterator[list[str]]:
    """Fail every journal statement matching ``predicate`` with a SQLite error.

    Yields the list of statements that were failed, so a test can prove the
    fault actually fired at the intended boundary.
    """
    fired: list[str] = []

    class FaultyConnection(sqlite3.Connection):
        def execute(self, statement, *args, **kwargs):
            if predicate(statement):
                fired.append(statement.strip().split("\n")[0][:60])
                raise sqlite3.OperationalError("injected journal fault")
            return super().execute(statement, *args, **kwargs)

    connect = sqlite3.connect
    with monkeypatch.context() as scope:
        scope.setattr(
            sqlite3, "connect",
            lambda *args, **kwargs: connect(*args, **{**kwargs, "factory": FaultyConnection}),
        )
        yield fired


class FakeToolbox:
    """Deduplicating execute route with an optional lost first response."""

    def __init__(self, router: respx.MockRouter, *, lose_first_response: bool = False) -> None:
        self.lose_first_response = lose_first_response
        self.requests: list[tuple[str, str]] = []  # (operation_id, attempt_id)
        self.executions: dict[str, int] = {}
        router.get(f"{URL}/v1/operations/authority").respond(
            200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json={"authority_id": AUTHORITY},
        )
        self.route = router.post(f"{URL}/v1/capabilities/math.recognize:execute").mock(
            side_effect=self._execute
        )

    def _execute(self, request: httpx.Request) -> httpx.Response:
        operation_id = request.headers[OPERATION_ID_HEADER]
        self.requests.append((operation_id, request.headers[ATTEMPT_ID_HEADER]))
        first = operation_id not in self.executions
        self.executions.setdefault(operation_id, 0)
        if first:
            self.executions[operation_id] += 1
        if first and self.lose_first_response:
            raise httpx.ReadTimeout("response lost after admission")
        return httpx.Response(200, headers={AUTHORITY_ID_HEADER: AUTHORITY}, json=RESULT)

    @property
    def operation_ids(self) -> set[str]:
        return {operation_id for operation_id, _ in self.requests}
