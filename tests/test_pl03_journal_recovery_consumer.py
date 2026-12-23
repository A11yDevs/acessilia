"""PL-03 (#640): the logical commitment consumes the SDK-01 journal, without a second one.

The retained operation-to-work correlation lives only in ``operation_journal``
(#639 / SDK-01). These tests drive the delivery boundary and the PL-02
commitment against that one real journal across a restart: unknown or absent
correlation never authorizes an effect or a new identity, and a recovered
correlation keeps the same operation id through commitment. Unit tests on the
developer's SQLite; no HTTP, provider or host-durability qualification.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path

import pytest

from acessilia_core.observations import read_correlated_observation
from acessilia_core.operation_delivery import (
    CallCorrelationUnavailable,
    deliver_correlated_observation,
    operation_call_binding,
)
from acessilia_core.planning.commitment import (
    CapabilityRef,
    ConsumptionRequest,
    ConsumptionUnit,
    CurrentContext,
    NewSubmission,
    PlanAuthorization,
    TargetState,
    consume_observation,
)
from backend.config.settings import settings
from backend.services import logical_commitment, operation_journal as journal
from backend.services.logical_commitment import SqliteLogicalCommitments
from backend.services.operation_registry import JobOperations, OperationRegistry

ROOT = Path(__file__).resolve().parents[1]
ENVELOPES = json.loads(
    (ROOT / "libs/core/tests/fixtures/core640-pl02/v1/observations.json").read_text()
)["observations"]
TASK = "fixture-task"


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    logical_commitment.reset_migration_cache()
    journal.reset_migration_cache()
    yield
    logical_commitment.reset_migration_cache()
    journal.reset_migration_cache()


def _payload(label="original", **call_changes):
    payload = copy.deepcopy(ENVELOPES[label])
    payload["call"].update(call_changes)
    return payload


def _retain(payload, state="unresolved"):
    """Journal the original admission, as the registry does before first submission."""
    observation = read_correlated_observation(payload)
    slot, fingerprint = operation_call_binding(observation.call)
    op = observation.operation
    journal.reserve(
        observation.task_id, str(slot), authority=op.authority_id,
        capability=f"{observation.call.capability_id}@{observation.call.capability_version}",
        request_fingerprint=fingerprint, candidate_operation_id=op.operation_id,
    )
    journal.mark_submitted(
        observation.task_id, str(slot), op.operation_id,
        authority=op.authority_id, attempt_id="original-http-attempt",
    )
    journal.set_state(observation.task_id, op.operation_id, state)
    return str(slot)


def _restart(task=TASK) -> JobOperations:
    """A fresh process: no in-memory registry, no migration cache."""
    journal.reset_migration_cache()
    logical_commitment.reset_migration_cache()
    return JobOperations(task, OperationRegistry())


def _request(store, observation, consumption_id="consumption-a"):
    call = observation.call
    unit = ConsumptionUnit(
        lineage_id=store.lineage(observation.task_id).lineage_id, access_scope="fixture-scope",
        effect_kind="formula.latex",
        target_slot=f"region-of-{call.target_id}", target_id=call.target_id,
        effect_contract="set-formula-latex", target_generation="fixture-content-1",
        declared_context="fixture-declared-context",
        satisfied_by=frozenset({
            CapabilityRef(capability_id=call.capability_id, capability_version=call.capability_version),
        }),
    )
    return ConsumptionRequest(
        consumption_id, unit, observation,
        result={"latex": observation.outcome.payload["latex"]},
        effect={"latex": observation.outcome.payload["latex"]},
        progress={"satisfied": [call.target_id]},
    )


def _context(store, request):
    revision = store.lineage(TASK).revision
    return CurrentContext(
        task_id=TASK, revision=revision,
        plan=PlanAuthorization(
            plan_id="plan-1", step_index=1, basis_revision=revision,
            units=frozenset({request.unit.semantic_key()}),
        ),
        calls={request.unit.target_id: request.observation.call},
        targets={request.unit.target_id: TargetState(
            slot=f"region-of-{request.unit.target_id}", generation="fixture-content-1")},
        work_seconds=60.0,
    )


def _effects() -> int:
    with sqlite3.connect(settings.db_path) as connection:
        return connection.execute("SELECT COUNT(*) FROM logical_effect").fetchone()[0]


def _store() -> SqliteLogicalCommitments:
    store = SqliteLogicalCommitments()
    store.enroll(TASK, NewSubmission(document_sha256="a" * 64, access_scope="fixture-scope"))
    return store


def test_recovered_correlation_keeps_the_same_operation_through_commitment():
    payload = _payload()
    slot = _retain(payload)
    operations = _restart()

    observation = deliver_correlated_observation(operations, payload)
    store = _store()
    request = _request(store, observation)
    result = consume_observation(store, request, _context(store, request))

    assert result.kind == "accepted" and _effects() == 1
    rows = journal.list_task_entries(TASK)
    assert [(row.slot, row.operation_id) for row in rows] == [(slot, "fixture-operation-a")]
    assert observation.operation.operation_id == rows[0].operation_id


def test_unknown_correlation_blocks_the_effect_and_recovers_the_same_identity(monkeypatch):
    payload = _payload()
    slot = _retain(payload)
    operations = _restart()
    before = journal.lookup(TASK, slot)

    connect = sqlite3.connect

    class Unreadable(sqlite3.Connection):
        def execute(self, statement, *args, **kwargs):
            if "FROM operation_journal" in statement:
                raise sqlite3.OperationalError("injected journal read failure")
            return super().execute(statement, *args, **kwargs)

    with monkeypatch.context() as fault:
        fault.setattr(sqlite3, "connect", lambda *a, **k: connect(*a, **{**k, "factory": Unreadable}))
        assert operations.lookup_call(read_slot(payload)).status == "unknown"
        with pytest.raises(CallCorrelationUnavailable):
            deliver_correlated_observation(operations, payload)
    store = _store()
    assert _effects() == 0 and store.lineage(TASK).revision == 0
    assert journal.lookup(TASK, slot) == before  # no replacement identity was minted

    observation = deliver_correlated_observation(_restart(), payload)
    request = _request(store, observation)
    assert consume_observation(store, request, _context(store, request)).kind == "accepted"
    assert [row.operation_id for row in journal.list_task_entries(TASK)] == ["fixture-operation-a"]


def read_slot(payload):
    return operation_call_binding(read_correlated_observation(payload).call)[0]


def test_absent_correlation_grants_no_effect_and_creates_no_identity():
    payload = _payload()
    journal.reserve("unrelated-task", "primary", candidate_operation_id="unrelated-op")
    operations = _restart()

    assert operations.lookup_call(read_slot(payload)).status == "absent"
    with pytest.raises(CallCorrelationUnavailable):
        deliver_correlated_observation(operations, payload)
    assert journal.list_task_entries(TASK) == []
    assert [row.operation_id for row in journal.list_task_entries("unrelated-task")] == ["unrelated-op"]
    _store()
    assert _effects() == 0


def test_expired_correlation_suspends_delivery_but_committed_replay_survives():
    payload = _payload()
    slot = _retain(payload)
    store = _store()
    observation = deliver_correlated_observation(_restart(), payload)
    request = _request(store, observation)
    assert consume_observation(store, request, _context(store, request)).kind == "accepted"

    sweep = journal.expire_with_policy(
        journal.JournalRetentionPolicy(terminal_retention_seconds=0, unresolved_retention_seconds=0),
        now=journal.time.time() + 10,
    )
    assert sweep.unresolved_removed == 1
    operations = _restart()
    assert operations.lookup_call(read_slot(payload)).status == "absent"
    with pytest.raises(CallCorrelationUnavailable):
        deliver_correlated_observation(operations, payload)
    assert journal.list_task_entries(TASK) == [] and journal.lookup(TASK, slot).status == "absent"

    # A committed decision stays replayable from the logical store alone.
    replay = consume_observation(store, request, CurrentContext(TASK, 1, None, {}, {}))
    assert replay.kind == "replay" and _effects() == 1


def test_distinct_calls_and_targets_keep_distinct_stable_slots_across_restart():
    first = _payload()
    other_call = _payload(call_id="fixture-call-b")
    other_target = _payload(target_id="formula-b")
    slots = [_retain(p) for p in (first, other_call, other_target)]
    assert len(set(slots)) == 3

    for _ in range(2):  # restart twice: nothing is re-minted or merged
        operations = _restart()
        for payload, slot in zip((first, other_call, other_target), slots, strict=True):
            lookup = operations.lookup_call(read_slot(payload))
            assert lookup.status == "found" and lookup.record is not None
            assert str(read_slot(payload)) == slot
    assert len(journal.list_task_entries(TASK)) == 3
