"""PL-03: real journal rollback and fresh-registry recovery at fixed boundaries."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from acessilia_core.ports import remote_operation
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/core640/v1/journal.json").read_text(encoding="utf-8")
)


@pytest.fixture
def identity(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    journal.reset_migration_cache()
    try:
        # An existing unrelated row makes a failed read distinguishable from a
        # nonexistent database even before the tested slot's first reservation.
        journal.reserve("unrelated-task", "primary", candidate_operation_id="unrelated-op")
        yield FIXTURE["identity"]
    finally:
        journal.reset_migration_cache()


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["id"])
def test_uncertainty_never_authorizes_dispatch_or_replaces_a_recorded_identity(identity, case, monkeypatch):
    task, slot = identity["task_id"], identity["slot"]
    if case["boundary"] != "before-reservation":
        journal.reserve(
            task, slot, authority=identity["authority"], capability=identity["capability"],
            request_fingerprint=identity["request_fingerprint"],
            candidate_operation_id=identity["operation_id"],
        )
    if case["boundary"] == "possible-admission":
        journal.mark_submitted(task, slot, identity["operation_id"], authority=identity["authority"])
        journal.set_state(task, identity["operation_id"], "unresolved")
    before = journal.lookup(task, slot)
    assert (before.entry.state if before.entry else None) == case["before_state"]
    if before.entry is None:
        assert before.status == FIXTURE["oracle"]["lookup_before_reservation"]

    class FaultyConnection(sqlite3.Connection):
        def execute(self, statement, *args, **kwargs):
            if case["fault"] == "read" and "FROM operation_journal" in statement:
                raise sqlite3.OperationalError("injected journal read failure")
            if case["fault"] == "commit" and statement == "COMMIT":
                raise sqlite3.OperationalError("injected journal commit failure")
            return super().execute(statement, *args, **kwargs)

    connect = sqlite3.connect

    def faulty_connect(*args, **kwargs):
        return connect(*args, **{**kwargs, "factory": FaultyConnection})

    dispatches = []
    with monkeypatch.context() as fault:
        fault.setattr(sqlite3, "connect", faulty_connect)
        if case["fault"] == "read":
            lookup = journal.lookup(task, slot)
            assert lookup.status == FIXTURE["oracle"]["lookup_during_read_fault"]
            assert not lookup.is_proven_absent
        with pytest.raises(journal.OperationJournalUnavailableError):
            with remote_operation(JobOperations(task, OperationRegistry()), slot, authority=identity["authority"]):
                dispatches.append("must not send")
    assert len(dispatches) == FIXTURE["oracle"]["dispatches_during_fault"]
    # Failed COMMIT must roll back; neither uncertainty nor read failure may
    # mutate an existing row or materialize a new tested-slot reservation.
    assert journal.lookup(task, slot) == before
    assert [row.operation_id for row in journal.list_task_entries("unrelated-task")] == ["unrelated-op"]

    journal.reset_migration_cache()
    recovered = OperationRegistry().begin(
        task, slot, authority=identity["authority"], capability=identity["capability"],
        request_fingerprint=identity["request_fingerprint"],
    )
    after = journal.lookup(task, slot)
    assert after.status == FIXTURE["oracle"]["lookup_after_recovery"]
    assert after.entry.operation_id == recovered.operation_id
    assert after.entry.authority == identity["authority"]
    assert after.entry.request_fingerprint == identity["request_fingerprint"]
    if before.entry is not None:
        assert recovered.operation_id == before.entry.operation_id == identity["operation_id"]
        assert after.entry.state == before.entry.state
