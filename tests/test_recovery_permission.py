"""What a recovered pilot job may send, call by call (#1068, ADR-0041).

Every case goes through the real client, registry and journal: the four locks of a
recovery ask one permission, and a job without it submits nothing.
"""

from __future__ import annotations

import asyncio
import sqlite3
from types import SimpleNamespace

import httpx
import pytest
import respx

from acessilia_core.planning.commitment import NewSubmission
from acessilia_core.ports import remote_operation
from acessilia_sdk.toolbox.clients import ToolboxStructureClient
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    automatic_recovery,
    grant_recovery,
)
from acessilia_sdk.toolbox.transport import execute_capability
from backend.config.settings import settings
from backend.services import (
    cleanup_service,
    commitment_pilot,
    operation_journal as journal,
    recovery_permission,
)
from backend.services.logical_commitment import SqliteLogicalCommitments
from backend.services.operation_registry import JobOperations, OperationRegistry
from backend.services.recovery_permission import WINDOW_UNPROVEN, PilotRecovery
from tests.core_config_support import core_config

URL = "http://permission.test"
AUTHORITY = "store-1"
TASK = "pilot-task"
SCOPE = "0123456789abcdef"
EXTRACT = "document.structure.extract"


async def no_time(_seconds: float) -> None:
    """The next read comes at once."""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(asyncio, "sleep", no_time)
    journal.reset_migration_cache()
    yield
    journal.reset_migration_cache()


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "doc.pdf"
    path.write_bytes(b"%PDF-pilot")
    return path


@pytest.fixture
def wire():
    """The Toolbox: its submissions, by operation id, and the states it will tell."""
    seen = SimpleNamespace(submitted=[], states=["finished"], status=200, authority=AUTHORITY, body={}, reads=0)
    headers = {"X-Acessilia-Authority-Id": AUTHORITY}

    def execute(request):
        operation = request.headers.get("X-Acessilia-Operation-Id")
        capability = request.url.path.rpartition("/")[2].partition(":")[0]
        seen.submitted.append((capability, operation))
        return httpx.Response(200, headers=headers, json=answer(operation, capability))

    def answer(operation, capability=EXTRACT):
        return {
            "status": "succeeded", "document": {}, "provider": "docling", "capability": f"{capability}@1",
            "capability_version": 1, "operation_id": operation, "authority_id": seen.authority,
            "contract_version": "operations.v1-candidate",
        }

    def read(request):
        told = {"X-Acessilia-Authority-Id": seen.authority}
        operation = request.url.path.split("/")[3]
        if operation == "authority":
            return httpx.Response(200, headers=headers, json={"authority_id": AUTHORITY})
        if request.url.path.endswith("/result"):
            return httpx.Response(200, headers=told, json=answer(operation))
        seen.reads += 1
        state = seen.states.pop(0) if len(seen.states) > 1 else seen.states[0]
        return httpx.Response(seen.status, headers=told, json={
            "operation_id": operation, "authority_id": seen.authority, "state": state,
            "terminal": state == "finished", **seen.body})

    with respx.mock(assert_all_called=False) as router:
        router.post(host="permission.test").mock(side_effect=execute)
        router.get(host="permission.test").mock(side_effect=read)
        yield seen


def client(**options) -> ToolboxStructureClient:
    return ToolboxStructureClient(base_url=URL, provider="docling", retries=0, **options)


async def identified(*, operations=None, **options):
    """One identified extraction of the job, by a process that knows only the journal."""
    structure = client(**options)
    try:
        with remote_operation(
            operations or JobOperations(TASK, OperationRegistry()), "primary",
            capability=EXTRACT, request_fingerprint="request", verify_authority=True,
        ):
            return await structure.extract_structure(artifact_id="input")
    finally:
        await structure.close()


async def anonymous(capability=EXTRACT, version=None):
    async with httpx.AsyncClient(base_url=URL) as http:
        return await execute_capability(
            http, capability, provider="docling", artifact_id="input", version=version)


def lineage(clock=None) -> SqliteLogicalCommitments:
    store = SqliteLogicalCommitments(**({} if clock is None else {"clock": clock}))
    store.enroll(TASK, NewSubmission(document_sha256="0" * 64, access_scope=SCOPE))
    journal.reserve("another-job", "primary")  # the journal's table exists
    return store


def permission(store: SqliteLogicalCommitments) -> PilotRecovery:
    return PilotRecovery(lambda connection: store.confirm_window(connection, TASK))


def row() -> journal.JournalEntry | None:
    return journal.lookup(TASK, "primary").entry


def sent_before(state="unresolved") -> str:
    """The row of a call the interrupted process sent."""
    entry = journal.reserve(
        TASK, "primary", capability=EXTRACT, request_fingerprint="request", verify_authority=True).entry
    journal.mark_submitted(TASK, "primary", entry.operation_id, authority=AUTHORITY)
    journal.set_state(TASK, entry.operation_id, state)
    return entry.operation_id


# -- the table ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_call_without_a_row_is_reserved_and_sent_once(wire):
    store = lineage()
    with automatic_recovery():
        grant_recovery(permission(store))
        await identified()
    [(capability, operation)] = wire.submitted
    assert capability == EXTRACT and row().operation_id == operation
    assert (row().state, row().attempt_count) == ("finished", 1)


@pytest.mark.asyncio
async def test_a_reservation_nobody_sent_is_sent_under_the_same_identity(wire):
    store = lineage()
    reserved = journal.reserve(
        TASK, "primary", capability=EXTRACT, request_fingerprint="request", verify_authority=True).entry
    with automatic_recovery():
        grant_recovery(permission(store))
        await identified()
    assert wire.submitted == [(EXTRACT, reserved.operation_id)]


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["submitted", "unresolved", "finished"])
async def test_a_call_already_sent_is_only_read_until_it_ends(wire, state):
    store = lineage()
    operation = sent_before(state)
    wire.states = ["queued", "running", "finished"]
    with automatic_recovery():
        grant_recovery(permission(store))
        result = await identified()
    assert result["operation_id"] == operation and wire.submitted == [] and wire.reads == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(("change", "reason"), [
    ({"status": 404}, "result_unavailable"), ({"status": 410}, "result_unavailable"),
    ({"authority": "store-2"}, "unconfirmed_result"), ({"body": {"authority_id": "store-2"}}, "unconfirmed_result"),
    ({"body": {"authority_id": None}}, "unconfirmed_result"), ({"states": ["running"]}, "operation_wait_timeout"),
])
async def test_a_sent_call_without_a_readable_result_suspends(wire, change, reason):
    store = lineage()
    sent_before()
    for name, value in change.items():
        setattr(wire, name, value)
    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired) as suspended:
        grant_recovery(permission(store))
        await identified(timeout_seconds=0.05)
    assert suspended.value.reason == reason and wire.submitted == []


@pytest.mark.asyncio
async def test_a_call_without_an_identity_is_executed_again_when_its_contract_allows(wire, monkeypatch):
    store = lineage()
    with automatic_recovery():
        grant_recovery(permission(store))
        await anonymous()
        assert wire.submitted == [(EXTRACT, None)]
        for version in (1, 2):
            with pytest.raises(ToolboxRecoveryRequired):
                await anonymous("math.recognize", version)
        monkeypatch.setattr(
            recovery_permission, "selected_capability", lambda *_args: SimpleNamespace(idempotent=False))
        with pytest.raises(ToolboxRecoveryRequired):
            await anonymous()
    assert len(wire.submitted) == 1


@pytest.mark.asyncio
async def test_a_second_interruption_reads_what_the_first_recovery_sent(wire):
    store = lineage()
    with automatic_recovery():
        grant_recovery(permission(store))
        await identified()
    journal.reset_migration_cache()
    with automatic_recovery():
        grant_recovery(permission(store))
        await identified()
    assert len(wire.submitted) == 1


# -- the proof ----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("lost", ["expired", "not-enrolled", "incompatible", "no-store"])
async def test_without_the_whole_proof_nothing_is_sent(wire, lost):
    now = [0.0]
    store = lineage(lambda: now[0]) if lost != "not-enrolled" else SqliteLogicalCommitments()
    if lost == "not-enrolled":
        journal.reserve("another-job", "primary")
    elif lost == "expired":
        now[0] = journal.EXPIRY_SECONDS + 1.0
    elif lost == "incompatible":
        with sqlite3.connect(settings.db_path) as connection:
            connection.execute("UPDATE logical_schema SET version = 99")
    else:
        settings.db_path.unlink()
    for call in (identified, anonymous):
        with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired) as suspended:
            grant_recovery(permission(store))
            await call()
        assert suspended.value.reason == WINDOW_UNPROVEN
    assert wire.submitted == []


@pytest.mark.asyncio
async def test_a_window_that_ends_between_the_proof_and_the_submission_sends_nothing(wire):
    now = [0.0]
    store = lineage(lambda: now[0])

    class Ending(JobOperations):
        def mark_submitted(self, *args, **kwargs):
            now[0] = journal.EXPIRY_SECONDS + 1.0
            super().mark_submitted(*args, **kwargs)

    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired) as suspended:
        grant_recovery(permission(store))
        await identified(operations=Ending(TASK, OperationRegistry()))
    assert suspended.value.reason == WINDOW_UNPROVEN
    assert wire.submitted == [] and (row().state, row().submitted_at) == ("reserved", None)


def test_the_journal_outlives_the_window(monkeypatch):
    """A row is swept by its last change, which is never before the enrollment."""
    assert cleanup_service.CACHE_MAX_AGE >= journal.EXPIRY_SECONDS
    store = lineage()
    sent_before("finished")
    expires = store.lineage(TASK).expires_at
    policy = journal.JournalRetentionPolicy()
    journal.expire_with_policy(policy, now=expires - 1)
    assert row() is not None


# -- who gets it --------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("call", [identified, anonymous])
async def test_a_job_without_the_permission_suspends_as_before(wire, call):
    lineage()
    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired):
        await call()
    assert wire.submitted == [] and row() is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("scope", "enrolled", "granted"), [
    (SCOPE, True, True), (SCOPE, False, False), (None, True, False),
])
async def test_only_a_pilot_job_enrolled_before_the_interruption_gets_it(
    monkeypatch, source, scope, enrolled, granted
):
    async def supported(_self):
        return None

    monkeypatch.setattr(commitment_pilot.JobIdentifiedRecognitions, "confirm_supported", supported)
    toolbox = core_config(toolbox={"base_url": URL, "base_urls": "", "verify_authority": True}).toolbox

    async def enroll(scope, resumed):
        return await commitment_pilot.enroll_job(
            TASK, scope, source, toolbox, planning_profile="obligations@2.4", dry_run=False, resumed=resumed)

    if enrolled:
        await enroll(SCOPE, False)
        assert recovery_permission.pilot_recovery() is None  # a run that is no recovery needs none
    with automatic_recovery():
        await enroll(scope, enrolled)
        assert (recovery_permission.pilot_recovery() is not None) is granted
