"""SDK-01 (#639): durable submission is correlated with the Core journal.

Real SQLite journal and real ``ToolboxDurableClient`` against a deduplicating
HTTP double. Faults hit the journal before submission, at the submission-intent
write, after remote admission (lost response, failed state write) and across a
restart (fresh client, fresh connection state). Oracle: the double sees one
``operation_id`` per logical call, executes it once, and an uncertain journal
yields an explicit ``unresolved`` outcome instead of a request.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from acessilia_sdk.toolbox import parse_endpoints
from acessilia_sdk.toolbox.clients import ToolboxDurableClient
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.durable_submission import (
    CORRELATION_NOT_PERSISTED,
    IDENTITY_UNRECOVERABLE,
    submit_with_journal,
)
from tests.journal_fault_support import (
    COMMIT,
    MARK_SUBMITTED,
    READ,
    SET_STATE,
    journal_fault,
)

URL = "http://durable-journal.test"
AUTH = "auth-durable-journal-01"
TASK, SLOT = "durable-task", "primary"
CAPABILITY = "math.recognize"
FINGERPRINT = "durable-command-seal"
ARTIFACT = "sha256:" + "2" * 64
H = {"X-Acessilia-Authority-Id": AUTH}


class DurableToolbox:
    """Submit route deduplicating by operation id, with an optional lost first response."""

    def __init__(self, router: respx.MockRouter, *, lose_first_response: bool = False) -> None:
        self.lose_first_response = lose_first_response
        self.operation_ids: list[str] = []
        self.executions: dict[str, int] = {}
        router.post(f"{URL}/v1/capabilities/{CAPABILITY}:submit").mock(side_effect=self._submit)

    def _submit(self, request: httpx.Request) -> httpx.Response:
        operation_id = request.headers["X-Acessilia-Operation-Id"]
        self.operation_ids.append(operation_id)
        first = operation_id not in self.executions
        self.executions[operation_id] = 1
        if first and self.lose_first_response:
            raise httpx.ReadTimeout("response lost after admission")
        return httpx.Response(202 if first else 200, headers=H, json={
            "contract_version": "operations.v1-candidate", "authority_id": AUTH,
            "operation_id": operation_id, "state": "queued", "terminal": False,
        })


@pytest.fixture(autouse=True)
def isolated_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    journal.reset_migration_cache()
    # An unrelated row makes an unreadable journal distinguishable from an absent one.
    journal.reserve("unrelated-task", "primary", candidate_operation_id="unrelated-op")
    yield
    journal.reset_migration_cache()


async def call(*, authority: str = AUTH, allow_create: bool = False):
    """One logical call from a fresh process: new client, no cached journal state."""
    journal.reset_migration_cache()
    client = ToolboxDurableClient(endpoints=parse_endpoints(URL), provider="fixture-provider", retries=0)
    try:
        return await submit_with_journal(
            client, CAPABILITY, task_id=TASK, slot=SLOT, artifact_id=ARTIFACT,
            expected_authority_id=authority, request_fingerprint=FINGERPRINT,
            allow_create=allow_create,
        )
    finally:
        await client.close()


def row():
    return journal.lookup(TASK, SLOT)


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [READ, COMMIT], ids=["read", "commit"])
async def test_journal_read_or_reservation_failure_before_submission_sends_nothing(fault, monkeypatch):
    with respx.mock() as router:
        toolbox = DurableToolbox(router)
        with journal_fault(monkeypatch, fault) as fired:
            outcome = await call(allow_create=True)
        assert fired and toolbox.operation_ids == []
        assert outcome.unresolved and outcome.code == IDENTITY_UNRECOVERABLE
        assert row().is_proven_absent  # nothing committed, no identity minted
        healthy = await call(allow_create=True)
    assert healthy.disposition == "admitted"
    assert len(toolbox.operation_ids) == 1 and toolbox.executions == {toolbox.operation_ids[0]: 1}


@pytest.mark.asyncio
async def test_failed_submission_intent_write_sends_nothing_and_keeps_the_identity(monkeypatch):
    with respx.mock() as router:
        toolbox = DurableToolbox(router)
        with journal_fault(monkeypatch, MARK_SUBMITTED) as fired:
            outcome = await call(allow_create=True)
        assert fired and toolbox.operation_ids == []
        assert outcome.unresolved and outcome.code == CORRELATION_NOT_PERSISTED
        reserved = row().entry
        assert outcome.operation_id == reserved.operation_id and reserved.submitted_at is None

        await call()
    assert toolbox.operation_ids == [reserved.operation_id]  # the same identity, no new one


@pytest.mark.asyncio
async def test_lost_response_keeps_the_identity_and_the_replay_uses_it(monkeypatch):
    with respx.mock() as router:
        toolbox = DurableToolbox(router, lose_first_response=True)
        lost = await call(allow_create=True)
        admitted = row().entry
        assert lost.unresolved and lost.operation_id == admitted.operation_id
        assert admitted.state == "unresolved" and journal.has_unresolved_operations(TASK)

        replay = await call(allow_create=False)  # restart after a possible admission
    assert replay.disposition == "replayed" and replay.operation_id == admitted.operation_id
    assert set(toolbox.operation_ids) == {admitted.operation_id}
    assert toolbox.executions == {admitted.operation_id: 1}


@pytest.mark.asyncio
async def test_failed_unresolved_marker_write_still_replays_the_original_identity(monkeypatch):
    with respx.mock() as router:
        toolbox = DurableToolbox(router, lose_first_response=True)
        with journal_fault(monkeypatch, SET_STATE) as fired:
            lost = await call(allow_create=True)
        assert fired and lost.unresolved
        admitted = row().entry
        assert admitted.state == "submitted"  # the marker was not persisted; still recoverable

        await call(allow_create=False)
    assert set(toolbox.operation_ids) == {admitted.operation_id}
    assert toolbox.executions == {admitted.operation_id: 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [READ, COMMIT], ids=["read", "commit"])
async def test_journal_failure_on_restart_after_admission_never_mints_a_new_identity(fault, monkeypatch):
    with respx.mock() as router:
        toolbox = DurableToolbox(router, lose_first_response=True)
        await call(allow_create=True)
        admitted = row().entry
        sent = list(toolbox.operation_ids)

        with journal_fault(monkeypatch, fault) as fired:
            outcome = await call(allow_create=False)
        assert fired and outcome.unresolved and outcome.code == IDENTITY_UNRECOVERABLE
        assert outcome.operation_id == ""  # explicit: no identity could be recovered
        assert toolbox.operation_ids == sent  # no second submission at all
        assert row().entry.operation_id == admitted.operation_id

        replay = await call(allow_create=False)
    assert replay.operation_id == admitted.operation_id
    assert set(toolbox.operation_ids) == {admitted.operation_id}
    assert toolbox.executions == {admitted.operation_id: 1}


@pytest.mark.asyncio
async def test_missing_row_after_possible_admission_is_unresolved_not_a_fresh_identity():
    with respx.mock() as router:
        toolbox = DurableToolbox(router, lose_first_response=True)
        await call(allow_create=True)
        sent = list(toolbox.operation_ids)
        journal.forget(TASK)  # expiry or loss of the row

        outcome = await call(allow_create=False)
    assert outcome.unresolved and outcome.code == IDENTITY_UNRECOVERABLE
    assert toolbox.operation_ids == sent and row().is_proven_absent


@pytest.mark.asyncio
async def test_authority_switch_on_replay_is_refused_before_any_request():
    with respx.mock() as router:
        toolbox = DurableToolbox(router, lose_first_response=True)
        await call(allow_create=True)
        sent = list(toolbox.operation_ids)
        outcome = await call(authority="auth-other-independent-02", allow_create=False)
    assert outcome.unresolved and outcome.code == IDENTITY_UNRECOVERABLE
    assert toolbox.operation_ids == sent


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["removed", "corrupted"])
@pytest.mark.parametrize("allow_create", [True, False])
async def test_missing_or_corrupt_store_before_first_submission_mints_no_identity(damage, allow_create):
    with respx.mock(assert_all_called=False) as router:
        toolbox = DurableToolbox(router)
        db = settings.db_path
        for suffix in ("", "-wal", "-shm"):
            db.with_name(db.name + suffix).unlink(missing_ok=True)
        if damage == "corrupted":
            db.write_bytes(b"not a sqlite database" * 64)
        outcome = await call(allow_create=allow_create)
        assert outcome.unresolved and outcome.code == IDENTITY_UNRECOVERABLE
        assert outcome.operation_id == "" and toolbox.operation_ids == []
        if damage == "removed":
            assert not db.exists()  # the lost store was not silently recreated


@pytest.mark.asyncio
async def test_present_but_empty_journal_reserves_a_true_first_submission():
    assert row().is_proven_absent  # store exists (unrelated row), no row for this call
    with respx.mock() as router:
        toolbox = DurableToolbox(router)
        outcome = await call(allow_create=True)
    assert outcome.disposition == "admitted"
    assert toolbox.operation_ids == [row().entry.operation_id]
    assert toolbox.executions == {outcome.operation_id: 1}


@pytest.mark.asyncio
@pytest.mark.parametrize("allow_create", [True, False])
async def test_store_recreated_empty_by_history_is_not_proof_of_absence(allow_create):
    from backend.services import history_service

    with respx.mock(assert_all_called=False) as router:
        toolbox = DurableToolbox(router, lose_first_response=True)
        await call(allow_create=True)
        sent = list(toolbox.operation_ids)
        # Lose history.db; the app's startup path recreates an empty store without the journal table.
        db = settings.db_path
        for suffix in ("", "-wal", "-shm"):
            db.with_name(db.name + suffix).unlink(missing_ok=True)
        history_service._connection = None  # fresh process: startup recreates the store
        history_conn = history_service.get_connection()
        try:
            assert db.exists()
            outcome = await call(allow_create=allow_create)
        finally:
            history_conn.close()
            history_service._connection = None
        assert outcome.unresolved and outcome.code == IDENTITY_UNRECOVERABLE
        assert outcome.operation_id == "" and toolbox.operation_ids == sent


@pytest.mark.asyncio
async def test_default_does_not_mint_an_identity_for_an_expired_or_uncertain_row():
    with respx.mock(assert_all_called=False) as router:
        toolbox = DurableToolbox(router, lose_first_response=True)
        await call(allow_create=True)
        sent = list(toolbox.operation_ids)
        journal.forget(TASK)  # expiry of the uncertain row
        outcome = await call()  # default: no opt-in
    assert outcome.unresolved and outcome.code == IDENTITY_UNRECOVERABLE
    assert toolbox.operation_ids == sent and row().is_proven_absent
