"""Regression tests for the in-process operation registry's journal integration (#639).

The registry is the Core's single composition point binding durable
correlation (:mod:`backend.services.operation_journal`) to the in-process
``RemoteOperations`` port the pipeline calls through (ADR-0016 step 4). These
tests are automated regression tests (not the disposable W2 experiment, which
is not reproduced here), covering: pre-submission reservation, conservative
DO-03 accounting of possibly-active operations, and refusing a second
concurrent slot for the same ``(task_id, kind)``.
"""

from __future__ import annotations

import pytest

from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import (
    JobOperations,
    OperationRegistry,
    OperationSlotActiveError,
    RemoteOperationCancelled,
)


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    journal.reset_migration_cache()
    journal.reset_observability_metrics()
    yield
    journal.reset_migration_cache()


@pytest.fixture
def registry():
    return OperationRegistry()


# --- reservation happens before submission (centralized, not ad hoc) -------


def test_begin_durably_reserves_the_identity_before_returning(registry):
    operation = registry.begin("task-1", "primary", authority="http://a.test")

    entry = journal.lookup("task-1", "primary").entry
    assert entry is not None
    assert entry.operation_id == operation.operation_id
    assert entry.state == "reserved"
    assert entry.authority == "http://a.test"
    assert operation.authority == "http://a.test"


def test_begin_recovers_the_same_id_on_a_second_call_after_a_lost_response(registry):
    first = registry.begin("task-2", "primary", authority="a")
    registry.finish("task-2", first.operation_id, state="unresolved")

    second = registry.begin("task-2", "primary", authority="a")

    assert second.operation_id == first.operation_id


def test_begin_refuses_a_second_concurrent_slot_for_the_same_kind(registry):
    registry.begin("task-3", "primary", authority="a")

    with pytest.raises(OperationSlotActiveError):
        registry.begin("task-3", "primary", authority="a")


def test_begin_refuses_a_cancelled_task(registry):
    registry.cancel_task("task-4")

    with pytest.raises(RemoteOperationCancelled):
        registry.begin("task-4", "primary", authority="a")


# --- authority + submission intent persisted before the wire ---------------


def test_mark_submitted_persists_before_the_wire_and_updates_the_active_entry(registry):
    operation = registry.begin("task-5", "primary", authority="http://a.test")

    registry.mark_submitted(
        "task-5", "primary", operation.operation_id, attempt_id="attempt-1",
        authority="http://a.test",
    )

    entry = journal.lookup("task-5", "primary").entry
    assert entry.state == "submitted"
    assert entry.last_attempt_id == "attempt-1"
    assert registry.authority_for("task-5", operation.operation_id) == "http://a.test"


def test_mark_submitted_propagates_a_fail_closed_journal_error(registry):
    operation = registry.begin("task-6", "primary", authority="a")

    with pytest.raises(journal.OperationAuthorityMismatchError):
        registry.mark_submitted(
            "task-6", "primary", operation.operation_id, authority="http://other.test"
        )


# --- conservative DO-03 accounting ------------------------------------------


def test_finish_with_an_uncertain_state_keeps_the_operation_possibly_active(registry):
    operation = registry.begin("task-7", "primary", authority="a")
    registry.mark_submitted("task-7", "primary", operation.operation_id, authority="a")

    registry.finish("task-7", operation.operation_id, state="unresolved")

    assert registry.active("task-7") == []
    assert [op.operation_id for op in registry.possibly_active("task-7")] == [
        operation.operation_id
    ]
    assert journal.lookup("task-7", "primary").entry.state == "unresolved"


def test_reconcile_terminal_clears_the_possibly_active_reservation(registry):
    operation = registry.begin("task-8", "primary", authority="a")
    registry.finish("task-8", operation.operation_id, state="unresolved")
    assert registry.possibly_active("task-8") != []

    cleared = registry.reconcile_terminal("task-8", operation.operation_id, state="cancelled")

    assert cleared is True
    assert registry.possibly_active("task-8") == []
    assert journal.lookup("task-8", "primary").entry.state == "cancelled"


def test_reconcile_terminal_refuses_a_non_terminal_state(registry):
    operation = registry.begin("task-9", "primary", authority="a")

    with pytest.raises(ValueError):
        registry.reconcile_terminal("task-9", operation.operation_id, state="unresolved")


def test_finish_with_a_confirmed_terminal_state_never_leaves_a_possibly_active_entry(registry):
    operation = registry.begin("task-10", "primary", authority="a")

    registry.finish("task-10", operation.operation_id, state="finished")

    assert registry.active("task-10") == []
    assert registry.possibly_active("task-10") == []
    assert journal.lookup("task-10", "primary").entry.state == "finished"


def test_snapshot_counts_active_and_possibly_active_operations(registry):
    op_a = registry.begin("task-11", "primary", authority="a")
    registry.begin("task-11", "secondary", authority="a")
    registry.finish("task-11", op_a.operation_id, state="unresolved")

    snapshot = registry.snapshot()

    assert snapshot["active_operations"] == 1
    assert snapshot["uncertain_operations"] == 1
    assert snapshot["possibly_active_operations"] == 2


# --- release vs clear: durable rows survive an in-memory release -----------


def test_release_task_drops_in_memory_state_but_preserves_the_durable_journal(registry):
    operation = registry.begin("task-12", "primary", authority="a")

    registry.release_task("task-12")

    assert registry.active("task-12") == []
    assert journal.lookup("task-12", "primary").entry.operation_id == operation.operation_id


def test_clear_forgets_the_durable_journal_rows_too(registry):
    registry.begin("task-13", "primary", authority="a")

    registry.clear("task-13")

    assert journal.lookup("task-13", "primary").status == "absent"


# --- the job-scoped port wrapper delegates correctly ------------------------


def test_job_operations_wraps_begin_mark_submitted_authority_and_finish(registry):
    operations = JobOperations("task-14", registry)

    operation_id = operations.begin("primary", authority="http://a.test")
    operations.mark_submitted("primary", operation_id, attempt_id="attempt-1", authority="http://a.test")

    assert operations.authority_for(operation_id) == "http://a.test"
    assert journal.lookup("task-14", "primary").entry.state == "submitted"

    operations.finish(operation_id, state="finished")
    assert registry.active("task-14") == []
