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


# --- lost response survives cleanup and a simulated restart (#1084 AR-03) --


def test_a_lost_response_survives_cleanup_and_a_simulated_restart():
    """A timeout after dispatch (lost response) stays ``unresolved``: the
    periodic cleanup sweep must not drop it (it is possibly-active), and a
    simulated restart must recover the SAME id, never minting a new one."""
    from acessilia_core.ports import remote_operation
    from acessilia_sdk.toolbox.errors import ToolboxTimeout
    from acessilia_sdk.toolbox.operation import OperationAttemptInfo, current_operation
    from backend.services import cleanup_service
    from backend.services.operation_registry import (
        JobOperations,
        operation_registry as global_registry,
    )

    task_id = "task-lost-response"
    global_registry.clear(task_id)
    operations = JobOperations(task_id, global_registry)

    operation_id = None
    with pytest.raises(ToolboxTimeout):
        with remote_operation(operations, "primary", authority="a") as operation_id:
            current_operation().on_before_attempt(
                OperationAttemptInfo(
                    task_id=task_id, operation_id=operation_id, attempt_id="attempt-1",
                    authority_id="a",
                )
            )
            raise ToolboxTimeout("lost response")

    try:
        assert [op.operation_id for op in global_registry.possibly_active(task_id)] == [
            operation_id
        ]
        assert journal.lookup(task_id, "primary").entry.state == "unresolved"

        # The periodic sweep must not drop a possibly-active, protected row.
        cleanup_service._clean_operation_journal()
        assert journal.lookup(task_id, "primary").status == "found"

        # Simulate a restart: a brand-new process's empty in-memory registry.
        journal.reset_migration_cache()
        fresh_registry = OperationRegistry()
        recovered = journal.operation_id(task_id, "primary")
        assert recovered == operation_id

        retry = fresh_registry.begin(task_id, "primary", authority="a")
        assert retry.operation_id == operation_id
        fresh_registry.clear(task_id)
    finally:
        global_registry.clear(task_id)


def test_a_retry_s_invalid_input_conflict_survives_cleanup_and_a_simulated_restart():
    """A lost first attempt followed by a *second* attempt refused with
    ``400 invalid_input`` must still stay ``unresolved``, not ``failed``.

    The contract (c5f75142) preserves this legacy code for two unrelated
    cases: a genuine pre-admission rejection, and a retry whose sealed
    command fingerprint conflicts with an already-retained record for the
    same operation_id -- proof the ORIGINAL attempt may have been admitted,
    not that it failed. Finalizing this as ``failed`` would incorrectly
    close out (and let a future caller re-authorize) an operation that may
    still be live at the original authority (#1084 AR-03 round 2)."""
    from acessilia_core.ports import remote_operation
    from acessilia_sdk.toolbox.errors import ToolboxInvalidInput
    from acessilia_sdk.toolbox.operation import OperationAttemptInfo, current_operation
    from backend.services import cleanup_service
    from backend.services.operation_registry import (
        JobOperations,
        operation_registry as global_registry,
    )

    task_id = "task-retry-conflict"
    global_registry.clear(task_id)
    operations = JobOperations(task_id, global_registry)

    operation_id = None
    with pytest.raises(ToolboxInvalidInput):
        with remote_operation(operations, "primary", authority="a") as operation_id:
            # Attempt 1: dispatched, then its response is lost.
            current_operation().on_before_attempt(
                OperationAttemptInfo(
                    task_id=task_id, operation_id=operation_id, attempt_id="attempt-1",
                    authority_id="a",
                )
            )
            # Attempt 2 (the SDK's own retry, same operation_id): the
            # Toolbox refuses it as a command conflict against the record
            # attempt 1 may have already admitted, surfaced identically to
            # a genuine validation failure.
            current_operation().on_before_attempt(
                OperationAttemptInfo(
                    task_id=task_id, operation_id=operation_id, attempt_id="attempt-2",
                    authority_id="a",
                )
            )
            raise ToolboxInvalidInput("command conflict on retry")

    try:
        assert journal.lookup(task_id, "primary").entry.state == "unresolved"
        assert [op.operation_id for op in global_registry.possibly_active(task_id)] == [
            operation_id
        ]

        # The periodic sweep must not drop a possibly-active, protected row:
        # the necessary correlation is not removed.
        cleanup_service._clean_operation_journal()
        assert journal.lookup(task_id, "primary").status == "found"

        # Simulate a restart: recovery joins the SAME id instead of minting
        # a fresh one, so no new execution is authorized on top of an
        # original attempt that may have already run.
        journal.reset_migration_cache()
        fresh_registry = OperationRegistry()
        recovered = journal.operation_id(task_id, "primary")
        assert recovered == operation_id

        retry = fresh_registry.begin(task_id, "primary", authority="a")
        assert retry.operation_id == operation_id
        fresh_registry.clear(task_id)
    finally:
        global_registry.clear(task_id)
