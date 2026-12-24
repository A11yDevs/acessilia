"""PL-02 pilot commitment on the real ``history.db`` transaction (#640, ADR-0041).

Witnesses are independent of the adapter's own answer: each check reads the
tables with a separate raw ``sqlite3`` connection, and the crash cases kill a
child process inside the transaction and recover in this, fresh, process.
These are unit tests on the developer's SQLite; they qualify neither the
deploy SQLite build, host power loss, backup/restore nor the G07/G08 run.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest

from acessilia_core.observations import CallBinding
from acessilia_core.planning.commitment import (
    PILOT_PROFILE,
    CurrentContext,
    consume_observation,
    decide_continuation,
    reconcile,
)
from acessilia_sdk.toolbox.errors import ToolboxOperationCancelled
from backend.config.settings import settings
from backend.services import logical_commitment, operation_journal as journal
from backend.services.logical_commitment import FAILPOINTS, SqliteLogicalCommitments
from tests.logical_commitment_support import (
    NONE,
    ONE,
    SUBMISSION,
    TASK,
    context_for,
    finish,
    observation,
    request_for,
    start_child,
    witness,
)


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    logical_commitment.reset_migration_cache()
    journal.reset_migration_cache()
    yield
    logical_commitment.reset_migration_cache()


def enrolled(**kwargs) -> SqliteLogicalCommitments:
    store = SqliteLogicalCommitments(**kwargs)
    assert store.enroll(TASK, SUBMISSION).revision == 0
    return store


# --- atomic commitment and replay ------------------------------------------


def test_o2_1_commit_is_atomic_and_replay_after_revision_advance_returns_the_same_decision():
    store = enrolled()
    request = request_for(observation())
    result = consume_observation(store, request, context_for(store, request))
    assert result.kind == "accepted" and witness() == ONE
    other = request_for(observation(target_id="formula-b", call_id="call-b"), "consumption-b")
    assert consume_observation(store, other, context_for(store, other)).kind == "accepted"
    late = request_for(observation("replay"))
    replay = consume_observation(store, late, CurrentContext(TASK, 2, None, {}, {}))
    assert replay.kind == "replay" and replay.decision == result.decision
    assert witness()["decisions"] == 2 and witness()["revision"] == 2


def test_o2_6_conflict_is_recorded_without_touching_the_committed_effect():
    store = enrolled()
    request = request_for(observation())
    consume_observation(store, request, context_for(store, request))
    conflict = request_for(observation("conflict"))
    result = consume_observation(store, conflict, context_for(store, conflict))
    assert result.kind == "conflict"
    assert witness() == {**ONE, "conflicts": 1}
    assert store.find(request.unit.lineage_id, "consumption_id", "consumption-a").record.effect["latex"] == "x + y"


def test_committed_records_are_immutable():
    store = enrolled()
    request = request_for(observation())
    consume_observation(store, request, context_for(store, request))
    with sqlite3.connect(settings.db_path) as connection:
        for table, column in (("logical_decision", "decision_json"), ("logical_effect", "effect_json"),
                              ("logical_progress", "progress_json")):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                connection.execute(f"UPDATE {table} SET {column} = '{{}}'")


def test_o2_7_stale_observation_writes_nothing():
    store = enrolled()
    stale = request_for(observation())
    current = CallBinding(**{**stale.observation.call.model_dump(), "manifest_revision": 4})
    result = consume_observation(store, stale, context_for(store, stale, calls={"formula-a": current}))
    assert result.reason == "stale_observation" and witness() == NONE
    assert decide_continuation(result, state_changed=False, replans=0, max_replans=2).kind == "no_plan"


def test_o2_7_failed_revision_guard_writes_nothing_and_asks_for_no_replan():
    store = enrolled()
    request = request_for(observation())
    context = context_for(store, request)
    other = request_for(observation(target_id="formula-b", call_id="call-b"), "consumption-b")
    assert consume_observation(store, other, context_for(store, other)).kind == "accepted"
    result = consume_observation(store, request, context)
    assert result.reason == "revision_conflict" and witness() == ONE
    assert decide_continuation(result, state_changed=False, replans=0, max_replans=2).kind == "no_plan"


def test_o2_5_same_id_for_another_unit_is_denied_and_the_state_stays():
    store = enrolled()
    request = request_for(observation())
    consume_observation(store, request, context_for(store, request))
    other = request_for(observation(target_id="formula-b", call_id="call-b"), "consumption-a")
    result = consume_observation(store, other, context_for(store, other))
    assert result.kind == "rejected" and result.reason == "binding_collision" and witness() == ONE


def test_o2_3_and_o2_4_fan_out_and_partial_progress_across_units():
    store = enrolled()
    obs = observation()
    a, b = request_for(obs, "consumption-a"), request_for(obs, "consumption-b", "formula.alt-text")
    calls = {"formula-a": obs.call}
    assert consume_observation(store, a, context_for(store, a, b, calls=calls)).kind == "accepted"
    retried = [consume_observation(store, r, context_for(store, a, b, calls=calls)).kind for r in (a, b)]
    assert retried == ["replay", "accepted"]
    assert witness() == {**ONE, "decisions": 2, "effects": 2, "progress": 2, "revision": 2}


def test_o2_2_competing_deliveries_overlap_and_commit_one_effect():
    entered, barrier = [], threading.Barrier(2)

    def overlap(name):
        if name == "before-decision":
            entered.append(threading.current_thread().name)

    store = enrolled(failpoint=overlap)
    requests = [request_for(observation(), "delivery-a"), request_for(observation("replay"), "delivery-b")]
    context = context_for(store, requests[0])
    original_find = store.find

    waited = threading.local()

    def find_then_wait(lineage_id, by, value):
        found = original_find(lineage_id, by, value)
        if by == "semantic_key" and not getattr(waited, "done", False):
            waited.done = True
            barrier.wait(timeout=5)  # both looked up (absent) before either commits
        return found

    store.find = find_then_wait
    results = {}
    threads = [threading.Thread(name=r.consumption_id, target=lambda r=r: results.__setitem__(
        r.consumption_id, consume_observation(store, r, context))) for r in requests]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert sorted(result.kind for result in results.values()) == ["accepted", "replay"]
    assert results["delivery-a"].decision == results["delivery-b"].decision
    released = [decide_continuation(r, state_changed=True, replans=0, max_replans=2) for r in results.values()]
    assert sum(c.release_dependents for c in released) == sum(c.kind == "replan" for c in released) == 1
    assert len(entered) == 1  # the loser was refused by the guard before writing
    assert witness() == ONE


# --- failure boundaries, in process ----------------------------------------


class Interrupted(Exception):
    pass


@pytest.mark.parametrize("boundary", [b for b in FAILPOINTS if b != "after-commit"])
def test_failure_inside_the_transaction_leaves_no_facet_and_recovers_the_same_unit(boundary):
    def fail(name):
        if name == boundary:
            raise Interrupted(name)

    store = enrolled(failpoint=fail)
    request = request_for(observation())
    with pytest.raises(Interrupted):
        consume_observation(store, request, context_for(store, request))
    assert witness() == NONE
    fresh = SqliteLogicalCommitments()
    assert reconcile(fresh, request).kind == "not_committed"
    assert consume_observation(fresh, request, context_for(fresh, request)).kind == "accepted"
    assert witness() == ONE


def test_storage_failure_inside_the_transaction_suspends_then_absence_is_proven():
    def fail(name):
        if name == "after-effect":
            raise sqlite3.OperationalError("disk I/O error")

    store = enrolled(failpoint=fail)
    request = request_for(observation())
    result = consume_observation(store, request, context_for(store, request))
    assert result.kind == "suspended" and witness() == NONE
    assert reconcile(SqliteLogicalCommitments(), request).kind == "not_committed"


def test_o2_8_lost_acknowledgement_suspends_and_reconciles_to_the_committed_decision():
    def lose(name):
        if name == "after-commit":
            raise sqlite3.OperationalError("connection reset")

    store = enrolled(failpoint=lose)
    request = request_for(observation())
    result = consume_observation(store, request, context_for(store, request))
    assert result.kind == "suspended" and result.reason == "commit_unknown"
    assert witness() == ONE
    recovered = reconcile(SqliteLogicalCommitments(), request)
    assert recovered.kind == "replay" and recovered.decision["committed_revision"] == 1
    assert witness() == ONE


def test_unreadable_store_is_unknown_not_absent(monkeypatch):
    store = enrolled()
    request = request_for(observation())
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: (_ for _ in ()).throw(sqlite3.OperationalError("io")))
    assert reconcile(store, request).kind == "suspended"


# --- crash in a child process, recovery in a fresh one ----------------------

@pytest.mark.parametrize(("boundary", "expected"), [
    ("after-decision", NONE), ("after-effect", NONE), ("after-progress", NONE),
    ("before-commit", NONE), ("after-commit", ONE),
])
def test_process_crash_at_each_boundary_recovers_in_a_fresh_process(boundary, expected):
    enrolled()
    code, _, stderr = finish(start_child(boundary=boundary))
    assert code == 17, stderr[-2000:]
    assert witness() == expected
    store = SqliteLogicalCommitments()
    request = request_for(observation())
    recovered = reconcile(store, request)
    assert recovered.kind == ("replay" if expected == ONE else "not_committed")
    final = consume_observation(store, request, context_for(store, request))
    assert final.kind == ("replay" if expected == ONE else "accepted")
    assert witness() == ONE
    assert final.decision["profile"] == PILOT_PROFILE


@pytest.mark.parametrize("name", FAILPOINTS)
def test_a_cancellation_wins_up_to_the_commit_and_never_after_it(name):
    cancelled = []
    store = enrolled(
        failpoint=lambda reached: cancelled.append(reached) if reached == name else None,
        cancelled=lambda: bool(cancelled),
    )
    request = request_for(observation())
    if name == "after-commit":  # the request lost the race: the commit stands
        assert consume_observation(store, request, context_for(store, request)).kind == "accepted"
        assert witness() == ONE
        return
    with pytest.raises(ToolboxOperationCancelled):
        consume_observation(store, request, context_for(store, request))
    assert witness() == NONE
