"""RV-03/RV-07 service regressions against the real journal and SDK."""

import asyncio

import httpx
import pytest
import respx

from acessilia_core.ports import remote_operation
from acessilia_sdk.toolbox import OperationCancelResult, ToolboxOperationClient
from acessilia_sdk.toolbox.errors import ToolboxTimeout
from acessilia_sdk.toolbox.operation import (
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OperationAttemptInfo,
    current_operation,
)
from backend.config.settings import settings
from backend.services import operation_journal as journal, remote_cancellation
from backend.services.operation_registry import JobOperations, OperationRegistry

URL = "http://durable-cancel.test"
TASK, OP = "durable-task", "op-a"


@pytest.fixture
def registry(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    journal.reset_migration_cache()
    registry = OperationRegistry()
    monkeypatch.setattr(remote_cancellation, "operation_registry", registry)
    monkeypatch.setattr(
        remote_cancellation, "make_toolbox_client",
        lambda *_: ToolboxOperationClient(base_url=URL),
    )
    yield registry
    journal.reset_migration_cache()


def admitted(registry, *, in_memory=False):
    if in_memory:
        op = registry.begin(TASK, "primary", authority="store-a")
        registry.mark_submitted(TASK, "primary", op.operation_id, authority="store-a")
        return op.operation_id
    journal.reserve(TASK, "primary", authority="store-a", candidate_operation_id=OP)
    journal.mark_submitted(TASK, "primary", OP, authority="store-a")
    journal.set_state(TASK, OP, "unresolved")
    return OP


def answer(op_id, *, state="cancelled", physical="drained", **fields):
    return httpx.Response(
        200, headers={AUTHORITY_ID_HEADER: "store-a"},
        json={"contract_version": "operations.v1-candidate", "authority_id": "store-a",
              "operation_id": op_id, "state": state,
              "terminal": state in {"finished", "failed", "cancelled"},
              "cancel_requested": state != "finished",
              **({"physical_execution": physical} if physical is not None else {}), **fields},
    )


def routes(router, result):
    router.get(f"{URL}/v1/operations/authority").respond(
        200, headers={AUTHORITY_ID_HEADER: "store-a"}, json={"authority_id": "store-a"},
    )
    route = router.post(url__regex=rf"{URL}/v1/operations/.*:cancel")
    route.mock(side_effect=result) if isinstance(result, Exception) else route.mock(return_value=result)
    return route


@pytest.mark.parametrize("result", [
    answer(OP, operation_id="other"), answer(OP, task_id="other"),
    httpx.Response(200, headers={AUTHORITY_ID_HEADER: "store-b"}, json={"state": "cancelled"}),
    httpx.Response(200, headers={AUTHORITY_ID_HEADER: "UNKNOWN"}, json={}),
    httpx.Response(401), httpx.Response(404), httpx.ReadTimeout("lost response"),
    httpx.Response(200, content=b"invalid"),
])
def test_restart_cancel_inconclusive_keeps_original_binding_and_physical_accounting(registry, result):
    admitted(registry)
    journal.reset_migration_cache()  # Empty process-local registry after restart.
    with respx.mock() as router:
        route = routes(router, result)
        assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == "failed"
        assert route.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-a"
    entry = journal.lookup(TASK, "primary").entry
    assert entry.operation_id == OP and entry.authority == "store-a"
    assert entry.state == "unresolved" and journal.has_unresolved_operations(TASK)


@pytest.mark.parametrize(("state", "summary"), [("cancelled", "requested"), ("finished", "finished"), ("failed", "failed")])
def test_confirmed_terminal_with_physical_evidence_reconciles_original_authority(registry, state, summary):
    op_id = admitted(registry, in_memory=True)
    with respx.mock() as router:
        routes(router, answer(op_id, state=state))
        assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == summary
    assert journal.lookup(TASK, "primary").entry.state == state
    assert not registry.active(TASK) and not registry.possibly_active(TASK)


@pytest.mark.parametrize("physical", [None, "active", "possibly_active"])
@pytest.mark.parametrize("state", ["cancelled", "finished", "failed"])
def test_logical_terminal_without_physical_evidence_keeps_reservation(registry, physical, state):
    op_id = admitted(registry, in_memory=True)
    with respx.mock() as router:
        routes(router, answer(op_id, state=state, physical=physical))
        assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == (
            "requested" if state == "cancelled" else state
        )
    assert journal.lookup(TASK, "primary").entry.state == "unresolved"
    assert [op.operation_id for op in registry.possibly_active(TASK)] == [op_id]


@pytest.mark.parametrize("state", ["queued", "running", "reconciling"])
@pytest.mark.parametrize("in_memory", [True, False])
def test_cancel_requested_is_not_cancelled_and_does_not_release_execution(registry, state, in_memory):
    op_id = admitted(registry, in_memory=in_memory)
    if in_memory:
        registry.finish(TASK, op_id, state="unresolved")
    else:
        journal.reset_migration_cache()
    with respx.mock() as router:
        route = routes(router, answer(op_id, state=state, physical="active"))
        assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == "requested"
        assert route.calls.last.request.headers[EXPECTED_AUTHORITY_ID_HEADER] == "store-a"
    entry = journal.lookup(TASK, "primary").entry
    assert entry.state == "cancel_requested" and entry.authority == "store-a"
    assert entry.operation_id == op_id and journal.has_unresolved_operations(TASK)
    if in_memory:
        assert registry.possibly_active(TASK)


@pytest.mark.parametrize("state", ["queued", "running", "reconciling"])
def test_nonterminal_without_ack_is_inconclusive_after_restart(registry, state):
    admitted(registry)
    journal.reset_migration_cache()
    with respx.mock() as router:
        routes(router, answer(OP, state=state, cancel_requested=False, physical="possibly_active"))
        assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == "failed"
    entry = journal.lookup(TASK, "primary").entry
    assert entry.state == "unresolved" and entry.authority == "store-a"
    assert journal.has_unresolved_operations(TASK)


@pytest.mark.parametrize("authority", [None, "UNKNOWN"])
def test_missing_original_binding_never_discovers_or_posts(registry, authority):
    journal.reserve(TASK, "primary", authority=authority, candidate_operation_id=OP)
    journal.set_state(TASK, OP, "unresolved")
    with respx.mock() as router:
        assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == "failed"
        assert not router.calls
    assert journal.lookup(TASK, "primary").entry.authority == authority


def test_service_rejects_uncorrelated_terminal_even_from_a_replaced_client(registry, monkeypatch):
    op_id = admitted(registry, in_memory=True)

    class WrongClient:
        async def cancel(self, *args, **kwargs):
            return OperationCancelResult("other", "cancelled", True, authority_id="store-a", task_id=TASK, physical_execution="drained")

        async def close(self):
            pass

    monkeypatch.setattr(remote_cancellation, "make_toolbox_client", lambda *_: WrongClient())
    assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == "failed"
    assert journal.lookup(TASK, "primary").entry.state == "unresolved"
    assert registry.active(TASK)[0].operation_id == op_id


def test_switching_config_off_does_not_downgrade_a_durable_operation_after_restart(registry):
    admitted(registry)
    fresh = JobOperations(TASK, OperationRegistry())
    with pytest.raises(ToolboxTimeout):
        with remote_operation(fresh, "primary", authority="http://replacement.test", verify_authority=False) as op_id:
            context = current_operation()
            assert op_id == OP and context.authority_id == "store-a"
            assert context.verify_authority is True
            raise ToolboxTimeout("still unresolved")
    entry = journal.lookup(TASK, "primary").entry
    assert entry.authority == "store-a" and entry.verify_authority and entry.state == "unresolved"


def test_new_legacy_operation_keeps_unverified_profile_across_retries(registry):
    for _ in range(2):
        fresh = JobOperations(TASK, OperationRegistry())
        with pytest.raises(ToolboxTimeout):
            with remote_operation(fresh, "primary", verify_authority=False) as op_id:
                context = current_operation()
                assert context.verify_authority is False
                context.on_before_attempt(OperationAttemptInfo(TASK, op_id, "attempt", URL))
                raise ToolboxTimeout("legacy timeout")
    entry = journal.lookup(TASK, "primary").entry
    assert entry.authority == URL and not entry.verify_authority


def test_late_inconclusive_cancel_cannot_overwrite_committed_finished(registry):
    admitted(registry)
    journal.set_state(TASK, OP, "finished")
    assert not journal.set_state(TASK, OP, "unresolved")
    assert not journal.set_state(TASK, OP, "cancelled")
    assert journal.lookup(TASK, "primary").entry.state == "finished"


def test_unsubmitted_legacy_reservation_can_opt_in_but_admitted_legacy_cannot(registry):
    journal.reserve(TASK, "primary", candidate_operation_id=OP, verify_authority=False)
    assert journal.reserve(TASK, "primary", verify_authority=True).entry.verify_authority
    journal.reserve(TASK, "secondary", verify_authority=False)
    legacy_id = journal.lookup(TASK, "secondary").entry.operation_id
    journal.mark_submitted(TASK, "secondary", legacy_id, authority=URL)
    with pytest.raises(journal.OperationAuthorityMismatchError, match="explicit reconciliation"):
        journal.reserve(TASK, "secondary", verify_authority=True)
    assert not journal.lookup(TASK, "secondary").entry.verify_authority


def test_terminal_persistence_failure_keeps_in_memory_reservation(registry, monkeypatch):
    op_id = admitted(registry, in_memory=True)

    def unavailable(*args):
        raise journal.OperationJournalUnavailableError("disk unavailable")

    monkeypatch.setattr(journal, "set_state", unavailable)
    with pytest.raises(journal.OperationJournalUnavailableError):
        registry.reconcile_terminal(TASK, op_id, state="cancelled")
    assert registry.active(TASK)[0].operation_id == op_id


def test_restarted_extraction_does_not_stage_legacy_input_after_opt_out(registry, tmp_path, monkeypatch):
    from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
    from acessilia_sdk.toolbox import ToolboxContractViolation
    from tests.core_config_support import core_config

    admitted(registry)
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-input")
    config = core_config(toolbox={"use_artifact_store": False})
    assert not config.toolbox.verify_authority
    # Default config has no artifact store: resumed verified work must refuse
    # before upload or extraction, even after turning the current flag off.
    with respx.mock() as router:
        with pytest.raises(ToolboxContractViolation, match="artifact store"):
            asyncio.run(ToolboxManifestExtractor()._extract_async(
                source, fusion_config=config.fusion, toolbox_config=config.toolbox,
                data_dir=tmp_path, operations=JobOperations(TASK, OperationRegistry()),
            ))
        assert not router.calls


def test_pre_profile_journal_rows_are_not_silently_classified_as_legacy(registry):
    import sqlite3

    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("CREATE TABLE operation_journal (task_id TEXT, slot TEXT, operation_id TEXT, state TEXT, updated_at REAL, PRIMARY KEY(task_id, slot))")
        conn.execute("INSERT INTO operation_journal VALUES (?, 'primary', ?, 'started', 1)", (TASK, OP))
    assert journal.lookup(TASK, "primary").entry.verify_authority is True
    journal.reset_migration_cache()
    recovered = journal.reserve(TASK, "primary", verify_authority=False).entry
    assert recovered.verify_authority is True and recovered.operation_id == OP
    assert recovered.authority is None  # No identity inferred during migration.


def test_a_call_never_sent_or_already_ended_is_not_cancelled_nor_hides_the_answer(registry):
    """A 404 for a reserved row used to turn a cancellation that worked into ``failed``."""
    for slot, operation in (("reserved", "op-reserved"), ("ended", "op-ended")):
        journal.reserve(TASK, slot, authority="store-a", candidate_operation_id=operation)
    journal.mark_submitted(TASK, "ended", "op-ended", authority="store-a")
    journal.set_state(TASK, "op-ended", "finished")
    op_id = admitted(registry)
    with respx.mock() as router:
        cancel = routes(router, answer(op_id))
        assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == "requested"
        assert [call.request.url.path for call in cancel.calls] == [f"/v1/operations/{op_id}:cancel"]
    states = {entry.operation_id: entry.state for entry in journal.list_task_entries(TASK)}
    assert states == {op_id: "cancelled", "op-reserved": "reserved", "op-ended": "finished"}


def test_a_job_with_only_unsent_calls_has_nothing_to_cancel(registry):
    journal.reserve(TASK, "primary", authority="store-a", candidate_operation_id=OP)
    with respx.mock(assert_all_called=False) as router:
        cancel = routes(router, httpx.Response(404))
        assert asyncio.run(remote_cancellation.cancel_task_operations(TASK)) == "none"
        assert not cancel.called
