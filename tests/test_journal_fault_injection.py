"""SDK-01 (#639): journal faults never mint a replacement identity or resubmit.

Real SQLite journal, real ``remote_operation`` seam and real SDK client against
a deduplicating HTTP double (``tests.journal_fault_support``). Faults are
injected before first submission, at the submission-intent write, after remote
admission (lost response, failed finalization) and on restart. They cover the
Core journal and client integration, not Toolbox runtime or SQLite host
qualification.

Oracle in every case: the HTTP double sees at most one operation id per logical
call, the number of executions per id is one, and an uncertain journal produces
a typed, explicit failure instead of a request.
"""

from __future__ import annotations

import pytest
import respx

from acessilia_core.ports import OperationFinalizationError, remote_operation
from acessilia_sdk.toolbox.clients.math import ToolboxMathClient
from acessilia_sdk.toolbox.errors import ToolboxTimeout
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired, automatic_recovery
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry
from tests.journal_fault_support import (
    COMMIT,
    MARK_SUBMITTED,
    READ,
    SET_STATE,
    URL,
    FakeToolbox,
    journal_fault,
)

TASK, SLOT = "fault-task", "primary"
FINGERPRINT = "fault-command-seal"


@pytest.fixture(autouse=True)
def isolated_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    journal.reset_migration_cache()
    # An unrelated row makes an unreadable journal distinguishable from an absent one.
    journal.reserve("unrelated-task", "primary", candidate_operation_id="unrelated-op")
    yield
    journal.reset_migration_cache()


async def call(*, recovering: bool = False):
    """One logical call from a fresh process: new registry, new SDK client."""
    journal.reset_migration_cache()
    operations = JobOperations(TASK, OperationRegistry())
    client = ToolboxMathClient(base_url=URL, provider="fixture-provider", api_key="k", retries=0)
    try:
        with automatic_recovery(recovering), remote_operation(
            operations, SLOT, capability="math.recognize@1",
            request_fingerprint=FINGERPRINT, verify_authority=True,
        ):
            return await client.recognize(artifact_id="sha256:" + "a" * 64)
    finally:
        await client.close()


def row():
    return journal.lookup(TASK, SLOT)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [READ, COMMIT], ids=["read", "commit"])
async def test_no_submission_without_a_recoverable_identity_before_the_first_attempt(fault, monkeypatch):
    with respx.mock() as router:
        toolbox = FakeToolbox(router)
        with journal_fault(monkeypatch, fault) as fired:
            with pytest.raises(journal.OperationJournalUnavailableError):
                await call()
        assert fired and toolbox.requests == []
        assert row().is_proven_absent  # the failed reservation committed nothing
        await call()
    assert len(toolbox.operation_ids) == 1 and set(toolbox.executions.values()) == {1}


@pytest.mark.asyncio
async def test_failed_submission_intent_write_sends_nothing_and_keeps_the_reserved_identity(monkeypatch):
    with respx.mock() as router:
        toolbox = FakeToolbox(router)
        with journal_fault(monkeypatch, MARK_SUBMITTED) as fired:
            with pytest.raises(journal.OperationJournalUnavailableError):
                await call()
        assert fired and toolbox.requests == []
        reserved = row().entry
        assert reserved.state == "reserved" and reserved.submitted_at is None

        await call()
    assert toolbox.operation_ids == {reserved.operation_id}
    assert toolbox.executions == {reserved.operation_id: 1}
    assert row().entry.state == "finished"


@pytest.mark.asyncio
async def test_lost_response_and_failed_finalization_still_restart_under_the_original_identity(monkeypatch):
    with respx.mock() as router:
        toolbox = FakeToolbox(router, lose_first_response=True)
        with journal_fault(monkeypatch, SET_STATE) as fired:
            with pytest.raises(ToolboxTimeout):
                await call()
        assert fired  # the unresolved marker itself could not be persisted
        admitted = row().entry
        assert admitted.state == "submitted" and journal.has_unresolved_operations(TASK)
        assert toolbox.executions == {admitted.operation_id: 1}

        # Restart: new process-local registry, new client, journal intact.
        await call()
    assert toolbox.operation_ids == {admitted.operation_id}
    assert toolbox.executions == {admitted.operation_id: 1}  # no duplicate execution
    assert len({attempt for _, attempt in toolbox.requests}) == 2  # a new attempt, same operation
    assert row().entry.operation_id == admitted.operation_id and row().entry.state == "finished"


@pytest.mark.asyncio
async def test_failed_finalization_after_a_successful_response_is_explicit_and_replays_the_same_id(monkeypatch):
    with respx.mock() as router:
        toolbox = FakeToolbox(router)
        with journal_fault(monkeypatch, SET_STATE) as fired:
            with pytest.raises(OperationFinalizationError) as excinfo:
                await call()
        assert fired
        assert isinstance(excinfo.value.__cause__, journal.OperationJournalUnavailableError)
        admitted = row().entry
        assert admitted.state == "submitted"

        await call()
    assert toolbox.operation_ids == {admitted.operation_id}
    assert toolbox.executions == {admitted.operation_id: 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [READ, COMMIT], ids=["read", "commit"])
async def test_unreadable_journal_after_possible_admission_cannot_resubmit_or_switch_identity(fault, monkeypatch):
    with respx.mock() as router:
        toolbox = FakeToolbox(router, lose_first_response=True)
        with pytest.raises(ToolboxTimeout):
            await call()
        admitted = row().entry
        assert admitted.state == "unresolved"
        sent = list(toolbox.requests)

        with journal_fault(monkeypatch, fault):
            if fault is READ:
                assert row().is_unknown and not row().is_proven_absent
            with pytest.raises(journal.OperationJournalUnavailableError):
                await call()
        assert toolbox.requests == sent  # nothing left the client
        assert row().entry == admitted  # the row was neither replaced nor mutated

        await call()
    assert toolbox.operation_ids == {admitted.operation_id}
    assert toolbox.executions == {admitted.operation_id: 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [READ, COMMIT], ids=["read", "commit"])
async def test_automatic_recovery_with_a_faulted_journal_suspends_without_an_attempt(fault, monkeypatch):
    with respx.mock() as router:
        toolbox = FakeToolbox(router, lose_first_response=True)
        with pytest.raises(ToolboxTimeout):
            await call()
        admitted = row().entry
        sent = list(toolbox.requests)

        with journal_fault(monkeypatch, fault):
            with pytest.raises(ToolboxRecoveryRequired) as suspended:
                await call(recovering=True)
        assert suspended.value.reason == "journal_correlation_unavailable"
        assert toolbox.requests == sent and row().entry == admitted


@pytest.mark.asyncio
async def test_expired_or_missing_correlation_in_recovery_is_unresolved_not_a_new_identity():
    with respx.mock() as router:
        toolbox = FakeToolbox(router, lose_first_response=True)
        with pytest.raises(ToolboxTimeout):
            await call()
        sent = list(toolbox.requests)
        assert journal.forget(TASK) == 1  # retention expiry: the row is gone

        with pytest.raises(ToolboxRecoveryRequired):
            await call(recovering=True)
        assert toolbox.requests == sent
        assert row().is_proven_absent  # recovery created no replacement row
    assert set(toolbox.executions.values()) == {1}
