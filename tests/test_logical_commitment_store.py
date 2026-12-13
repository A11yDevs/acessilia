"""PL-02 pilot commitment on the real ``history.db`` transaction (#640, ADR-0041).

Witnesses are independent of the adapter's own answer: each check reads the
tables with a separate raw ``sqlite3`` connection, and the crash cases kill a
child process inside the transaction and recover in this, fresh, process.
These are unit tests on the developer's SQLite; they qualify neither the
deploy SQLite build, host power loss, backup/restore nor the G07/G08 run.
"""

from __future__ import annotations

import copy
import json
import os
import sqlite3
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from acessilia_core.observations import CallBinding, read_correlated_observation
from acessilia_core.planning.commitment import (
    PILOT_PROFILE,
    CommitmentProfileError,
    ConsumptionRequest,
    ConsumptionUnit,
    CurrentContext,
    PlanAuthorization,
    consume_observation,
    decide_continuation,
    reconcile,
)
from backend.config.settings import settings
from backend.services import logical_commitment, operation_journal as journal
from backend.services.logical_commitment import FAILPOINTS, SqliteLogicalCommitments

ROOT = Path(__file__).resolve().parents[1]
ENVELOPES_PATH = ROOT / "libs/core/tests/fixtures/core640-pl02/v1/observations.json"
ENVELOPES = json.loads(ENVELOPES_PATH.read_text())["observations"]
TASK = "fixture-task"


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    logical_commitment.reset_migration_cache()
    journal.reset_migration_cache()
    yield
    logical_commitment.reset_migration_cache()


def observation(label="original", **call_changes):
    payload = copy.deepcopy(ENVELOPES[label])
    payload["call"].update(call_changes)
    return read_correlated_observation(payload)


def request_for(obs, consumption_id="consumption-a", effect_kind="formula.latex"):
    call = obs.call
    unit = ConsumptionUnit(
        task_id=obs.task_id, effect_kind=effect_kind, target_id=call.target_id,
        capability_id=call.capability_id, capability_version=call.capability_version,
        input_fingerprint=call.input_fingerprint, context_fingerprint=call.context_fingerprint,
    )
    return ConsumptionRequest(
        consumption_id, unit, obs,
        effect={"target_id": call.target_id, "latex": obs.outcome.payload["latex"]},
        progress={"satisfied": [call.target_id]},
    )


def context_for(store, *requests, calls=None):
    revision = store.revision(TASK)
    return CurrentContext(
        task_id=TASK, revision=revision,
        plan=PlanAuthorization(
            plan_id="plan-1", step_index=1, basis_revision=revision,
            units=frozenset(r.unit.semantic_key() for r in requests),
        ),
        calls=calls if calls is not None else {r.unit.target_id: r.observation.call for r in requests},
    )


def witness(task_id=TASK) -> dict:
    """Independent inspection of every facet, through a separate connection."""
    with sqlite3.connect(settings.db_path) as connection:
        count = lambda table: connection.execute(  # noqa: E731
            f"SELECT COUNT(*) FROM {table} WHERE task_id = ?", (task_id,)
        ).fetchone()[0]
        revision = connection.execute(
            "SELECT revision FROM logical_aggregate WHERE task_id = ?", (task_id,)
        ).fetchone()
        return {
            "decisions": count("logical_decision"),
            "effects": count("logical_effect"),
            "progress": count("logical_progress"),
            "conflicts": count("logical_conflict"),
            "revision": revision[0] if revision else None,
        }


NONE = {"decisions": 0, "effects": 0, "progress": 0, "conflicts": 0, "revision": 0}
ONE = {"decisions": 1, "effects": 1, "progress": 1, "conflicts": 0, "revision": 1}


def enrolled(**kwargs) -> SqliteLogicalCommitments:
    store = SqliteLogicalCommitments(**kwargs)
    assert store.enroll(TASK) == 0
    return store


# --- profile ---------------------------------------------------------------


def test_job_must_be_enrolled_and_keeps_its_profile():
    store = SqliteLogicalCommitments()
    request = request_for(observation())
    with pytest.raises(CommitmentProfileError):
        store.revision(TASK)
    store.enroll(TASK)
    with pytest.raises(CommitmentProfileError):
        SqliteLogicalCommitments(profile="other@1").enroll(TASK)
    other = SqliteLogicalCommitments(profile="other@1")
    context = CurrentContext(TASK, 0, PlanAuthorization(
        plan_id="p", step_index=0, basis_revision=0, units=frozenset({request.unit.semantic_key()}),
    ), {"formula-a": request.observation.call})
    assert consume_observation(other, request, context).reason == "profile"
    assert witness() == NONE
    assert store.enroll(TASK) == 0  # idempotent, nothing moved


# --- atomic commitment and replay ------------------------------------------


def test_commit_is_atomic_and_replay_after_revision_advance_returns_the_same_decision():
    store = enrolled()
    request = request_for(observation())
    result = consume_observation(store, request, context_for(store, request))
    assert result.kind == "accepted" and witness() == ONE
    other = request_for(observation(target_id="formula-b", call_id="call-b"), "consumption-b")
    assert consume_observation(store, other, context_for(store, other)).kind == "accepted"
    late = request_for(observation("replay"))
    replay = consume_observation(store, late, CurrentContext(TASK, 2, None, {}))
    assert replay.kind == "replay" and replay.decision == result.decision
    assert witness()["decisions"] == 2 and witness()["revision"] == 2


def test_conflict_is_recorded_without_touching_the_committed_effect():
    store = enrolled()
    request = request_for(observation())
    consume_observation(store, request, context_for(store, request))
    conflict = request_for(observation("conflict"))
    result = consume_observation(store, conflict, context_for(store, conflict))
    assert result.kind == "conflict"
    assert witness() == {**ONE, "conflicts": 1}
    assert store.find_by_id(TASK, "consumption-a").record.effect["latex"] == "x + y"


def test_committed_records_are_immutable():
    store = enrolled()
    request = request_for(observation())
    consume_observation(store, request, context_for(store, request))
    with sqlite3.connect(settings.db_path) as connection:
        for table, column in (("logical_decision", "decision_json"), ("logical_effect", "effect_json"),
                              ("logical_progress", "progress_json")):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                connection.execute(f"UPDATE {table} SET {column} = '{{}}'")


def test_stale_observation_writes_nothing():
    store = enrolled()
    stale = request_for(observation())
    current = CallBinding(**{**stale.observation.call.model_dump(), "manifest_revision": 4})
    result = consume_observation(store, stale, context_for(store, stale, calls={"formula-a": current}))
    assert result.reason == "stale_observation" and witness() == NONE
    assert decide_continuation(result, state_changed=False, replans=0, max_replans=2).kind == "no_plan"


def test_fan_out_and_partial_progress_across_units():
    store = enrolled()
    obs = observation()
    a, b = request_for(obs, "consumption-a"), request_for(obs, "consumption-b", "formula.alt-text")
    calls = {"formula-a": obs.call}
    assert consume_observation(store, a, context_for(store, a, b, calls=calls)).kind == "accepted"
    retried = [consume_observation(store, r, context_for(store, a, b, calls=calls)).kind for r in (a, b)]
    assert retried == ["replay", "accepted"]
    assert witness() == {**ONE, "decisions": 2, "effects": 2, "progress": 2, "revision": 2}


def test_competing_deliveries_overlap_and_commit_one_effect():
    entered, barrier = [], threading.Barrier(2)

    def overlap(name):
        if name == "before-decision":
            entered.append(threading.current_thread().name)

    store = enrolled(failpoint=overlap)
    requests = [request_for(observation(), "delivery-a"), request_for(observation("replay"), "delivery-b")]
    context = context_for(store, requests[0])
    original_find = store.find_by_unit

    waited = threading.local()

    def find_then_wait(task_id, key):
        found = original_find(task_id, key)
        if not getattr(waited, "done", False):
            waited.done = True
            barrier.wait(timeout=5)  # both looked up (absent) before either commits
        return found

    store.find_by_unit = find_then_wait
    results = {}
    threads = [threading.Thread(name=r.consumption_id, target=lambda r=r: results.__setitem__(
        r.consumption_id, consume_observation(store, r, context))) for r in requests]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
    assert sorted(result.kind for result in results.values()) == ["accepted", "replay"]
    assert results["delivery-a"].decision == results["delivery-b"].decision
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


def test_lost_acknowledgement_suspends_and_reconciles_to_the_committed_decision():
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

CHILD = textwrap.dedent(
    """
    import json, os, sqlite3, sys
    from dataclasses import replace
    args = json.loads(sys.argv[1])
    from backend.config.settings import settings
    from backend.services import operation_journal as journal
    from backend.services.sqlite_runtime import inspect_sqlite_runtime
    # Same unit-logic assumption as tests/conftest.py: a qualified engine.
    if sqlite3.sqlite_version_info < journal.MIN_SQLITE_VERSION:
        sqlite3.sqlite_version_info = journal.MIN_SQLITE_VERSION
        journal.inspect_sqlite_runtime = lambda: replace(
            inspect_sqlite_runtime(), engine_version=journal.MIN_SQLITE_VERSION)
    settings.data_dir = __import__("pathlib").Path(args["data_dir"])
    from acessilia_core.observations import read_correlated_observation
    from acessilia_core.planning.commitment import *
    from backend.services.logical_commitment import SqliteLogicalCommitments
    def crash(name):
        if name == args["boundary"]:
            os._exit(17)
    store = SqliteLogicalCommitments(failpoint=crash)
    obs = read_correlated_observation(json.loads(open(args["envelopes"]).read())["observations"]["original"])
    call = obs.call
    unit = ConsumptionUnit(task_id=obs.task_id, effect_kind="formula.latex", target_id=call.target_id,
        capability_id=call.capability_id, capability_version=call.capability_version,
        input_fingerprint=call.input_fingerprint, context_fingerprint=call.context_fingerprint)
    request = ConsumptionRequest("consumption-a", unit, obs,
        {"target_id": call.target_id, "latex": obs.outcome.payload["latex"]}, {"satisfied": [call.target_id]})
    revision = store.revision(obs.task_id)
    context = CurrentContext(obs.task_id, revision, PlanAuthorization(plan_id="plan-1", step_index=1,
        basis_revision=revision, units=frozenset({unit.semantic_key()})), {call.target_id: call})
    print(consume_observation(store, request, context).kind)
    """
)


@pytest.mark.parametrize(("boundary", "expected"), [
    ("after-decision", NONE), ("after-effect", NONE), ("after-progress", NONE),
    ("before-commit", NONE), ("after-commit", ONE),
])
def test_process_crash_at_each_boundary_recovers_in_a_fresh_process(boundary, expected):
    enrolled()
    child = subprocess.run(
        [sys.executable, "-c", CHILD, json.dumps({
            "data_dir": str(settings.data_dir), "boundary": boundary, "envelopes": str(ENVELOPES_PATH),
        })],
        capture_output=True, text=True, timeout=60, cwd=ROOT, env={**os.environ},
    )
    assert child.returncode == 17, child.stderr[-2000:]
    assert witness() == expected
    store = SqliteLogicalCommitments()
    request = request_for(observation())
    recovered = reconcile(store, request)
    assert recovered.kind == ("replay" if expected == ONE else "not_committed")
    final = consume_observation(store, request, context_for(store, request))
    assert final.kind == ("replay" if expected == ONE else "accepted")
    assert witness() == ONE
    assert final.decision["profile"] == PILOT_PROFILE
