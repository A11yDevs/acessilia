"""Lineage, profile and recovery window of the pilot commitment (#1068 S1-S3).

Each race runs in both orders on the real ``history.db``: one side is held
inside its transaction while the other one tries, and the tables are read back
through a separate connection. The clock is injected, so nothing waits 7 days.
"""

from __future__ import annotations

import sqlite3
import threading

import pytest

from acessilia_core.planning.commitment import (
    PILOT_PROFILE,
    PILOT_PROFILE_VERSION,
    CommitmentExpired,
    CommitmentOriginError,
    CommitmentProfileError,
    InheritedLineage,
    NewSubmission,
    consume_observation,
    reconcile,
)
from backend.config.settings import settings
from backend.services import logical_commitment, operation_journal as journal
from backend.services.logical_commitment import (
    CollectionResult,
    SqliteLogicalCommitments,
)
from tests.logical_commitment_support import (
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

COPY = "copied-task"
START = 1_000_000.0
END = START + journal.EXPIRY_SECONDS
TABLES = ("logical_decision", "logical_effect", "logical_progress", "logical_conflict")


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    logical_commitment.reset_migration_cache()
    journal.reset_migration_cache()
    yield
    logical_commitment.reset_migration_cache()
    journal.reset_migration_cache()


def store_at(now, **kwargs) -> SqliteLogicalCommitments:
    return SqliteLogicalCommitments(clock=lambda: now, **kwargs)


def inherited(source=TASK, **changes) -> InheritedLineage:
    return InheritedLineage(**{"source_task_id": source, **SUBMISSION.model_dump(), **changes})


def sql(statement, *args) -> list[tuple]:
    with sqlite3.connect(settings.db_path) as connection:
        return connection.execute(statement, args).fetchall()


def dump() -> list[str]:
    with sqlite3.connect(settings.db_path) as connection:
        return list(connection.iterdump())


def committed():
    """A lineage enrolled at START with one accepted consumption."""
    store = store_at(START)
    lineage = store.enroll(TASK, SUBMISSION).lineage_id
    request = request_for(observation(), lineage_id=lineage)
    result = consume_observation(store, request, context_for(store, request))
    assert result.kind == "accepted"
    return request, result


# --- lineage and access scope (S1) -----------------------------------------


def test_o1_4_copy_with_a_new_uuid_replays_the_original_and_applies_nothing():
    _, first = committed()
    store = store_at(START + 1)
    copy = store.enroll(COPY, inherited())
    assert copy.lineage_id == store.lineage(TASK).lineage_id and copy.revision == 1
    obs = observation("replay", task_id=COPY)
    request = request_for(obs, "consumption-of-the-copy", lineage_id=copy.lineage_id)
    result = consume_observation(store, request, context_for(store, request))
    assert result.kind == "replay" and result.decision == first.decision and witness() == ONE


def test_o2_2_original_and_copy_in_two_processes_apply_one_effect():
    store = SqliteLogicalCommitments()
    store.enroll(TASK, SUBMISSION)
    store.enroll(COPY, inherited())
    children = [
        start_child(overlap=True),
        start_child(overlap=True, task_id=COPY, consumption_id="consumption-of-the-copy",
                    operation_id="operation-of-the-copy"),
    ]
    # Both looked up and found nothing before either is allowed to commit.
    assert [child.stdout.readline().strip() for child in children] == ["absent", "absent"]
    for child in children:
        child.stdin.write("go\n")
        child.stdin.flush()
    results = [finish(child) for child in children]
    assert [code for code, _, _ in results] == [0, 0], results
    assert sorted(kind for _, kind, _ in results) == ["accepted", "replay"]
    assert witness() == ONE


def test_o1_6_two_submissions_of_one_file_are_distinct_lineages():
    store = SqliteLogicalCommitments()
    assert store.enroll(TASK, SUBMISSION).lineage_id != store.enroll("task-b", SUBMISSION).lineage_id
    for task_id in (TASK, "task-b"):
        request = request_for(observation(task_id=task_id))
        assert consume_observation(store, request, context_for(store, request)).kind == "accepted"
    assert sql("SELECT COUNT(*) FROM logical_effect") == [(2,)]


def test_o1_6_a_job_cannot_claim_a_unit_of_another_lineage():
    committed()
    store = store_at(START)
    foreign = store.lineage(TASK).lineage_id
    store.enroll("task-b", SUBMISSION)
    request = request_for(observation(task_id="task-b"), "consumption-b", lineage_id=foreign)
    result = consume_observation(store, request, context_for(store, request))
    assert result.reason == "scope" and result.decision is None


def test_enrollment_is_idempotent_and_resumption_keeps_lineage_and_window():
    first = store_at(START).enroll(TASK, SUBMISSION)
    assert first.expires_at == END
    later = store_at(START + 60)
    for origin in (SUBMISSION, inherited()):
        again = later.enroll(TASK, origin)
        assert (again.lineage_id, again.expires_at) == (first.lineage_id, END)
    later.enroll(COPY, inherited())
    assert later.enroll(COPY, inherited(COPY)).expires_at == END
    assert sql("SELECT COUNT(*) FROM logical_lineage") == [(1,)]


@pytest.mark.parametrize(("task_id", "origin", "error"), [
    (COPY, None, CommitmentOriginError),
    (COPY, inherited("never-enrolled"), CommitmentProfileError),
    (COPY, inherited(document_sha256="b" * 64), CommitmentOriginError),
    (COPY, inherited(access_scope="other-scope"), CommitmentOriginError),
    (TASK, NewSubmission(document_sha256="b" * 64, access_scope="fixture-scope"), CommitmentOriginError),
    (TASK, inherited("another-original"), CommitmentOriginError),
])
def test_enrollment_with_a_missing_or_contradictory_origin_writes_nothing(task_id, origin, error):
    committed()
    before = dump()
    with pytest.raises(error):
        store_at(START).enroll(task_id, origin)
    assert dump() == before


def test_a_copy_cannot_become_a_submission_of_its_own():
    store = SqliteLogicalCommitments()
    store.enroll(TASK, SUBMISSION)
    store.enroll(COPY, inherited())
    with pytest.raises(CommitmentOriginError):
        store.enroll(COPY, SUBMISSION)


@pytest.mark.parametrize("scope", ["", " ", "someone@example.org", "Bearer abc", "x" * 129])
def test_a_missing_or_revealing_access_scope_is_refused(scope):
    with pytest.raises(ValueError):
        NewSubmission(document_sha256="a" * 64, access_scope=scope)


# --- adoption profile (S3) -------------------------------------------------


def test_s3_profile_and_version_are_recorded_apart_and_immutable():
    committed()
    assert sql("SELECT profile, profile_version FROM logical_lineage") == [("logical-commitment-pilot", 1)]
    for change in ("profile = 'other'", "profile_version = 2", "expires_at = expires_at + 1",
                   "access_scope = 'other'", "document_sha256 = 'other'"):
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            sql(f"UPDATE logical_lineage SET {change}")
    with pytest.raises(sqlite3.IntegrityError, match="immutable"):
        sql("UPDATE logical_job SET lineage_id = lineage_id")


def _foreign_lineage(profile, version):
    sql(
        "INSERT INTO logical_lineage VALUES ('foreign', NULL, 's', ?, ?, 0, ?, ?, NULL)",
        profile, version, START, END,
    )


def _unversioned_rows():
    for (kind, name) in sql("SELECT type, name FROM sqlite_master WHERE name LIKE 'logical_%' AND type = 'table'"):
        sql("PRAGMA foreign_keys=OFF")
        sql(f"DROP {kind} {name}")
    sql("CREATE TABLE logical_aggregate (task_id TEXT PRIMARY KEY, profile TEXT, revision INTEGER)")
    sql("INSERT INTO logical_aggregate VALUES ('old', 'core640.logical-commitment.pilot@1', 0)")


@pytest.mark.parametrize("corrupt", [
    lambda: _foreign_lineage("other-profile", PILOT_PROFILE_VERSION),
    lambda: _foreign_lineage(PILOT_PROFILE, PILOT_PROFILE_VERSION + 1),
    lambda: sql("UPDATE logical_schema SET version = 99"),
    _unversioned_rows,
], ids=["profile", "version", "schema", "unversioned"])
@pytest.mark.parametrize("cached", [True, False], ids=["running", "restarted"])
def test_s3_unknown_profile_version_or_layout_is_refused_without_writing(corrupt, cached):
    request, _ = committed()
    context = context_for(store_at(START), request)
    corrupt()
    if not cached:
        logical_commitment.reset_migration_cache()
    before, store = dump(), store_at(END)
    for write in (
        lambda: store.enroll("task-b", SUBMISSION), store.collect_expired, lambda: store.forget_job(TASK),
        lambda: store.record_conflict("any", "c", "k", {}), lambda: store.lineage(TASK),
        lambda: store.find(request.unit.lineage_id, "consumption_id", "consumption-a"),
    ):
        with pytest.raises(CommitmentProfileError):
            write()
    result = consume_observation(store, request, context)
    assert result.kind == "rejected" and result.reason == "profile"
    assert dump() == before


def test_s3_empty_unversioned_tables_do_not_block_the_pilot():
    settings.data_dir.mkdir(parents=True)
    sql("CREATE TABLE logical_aggregate (task_id TEXT PRIMARY KEY)")
    sql("CREATE TABLE logical_decision (task_id TEXT REFERENCES logical_aggregate (task_id))")
    committed()
    assert witness() == ONE


def test_a_job_that_was_not_enrolled_is_refused():
    committed()
    request = request_for(observation(task_id="legacy"), lineage_id="any")
    assert reconcile(store_at(START), request).reason == "profile" and witness() == ONE


# --- recovery window and collection (S2) -----------------------------------


def test_s2_nothing_is_collected_before_the_window_even_for_a_finished_job():
    request, first = committed()
    store = store_at(END - 1)
    assert store.collect_expired() == CollectionResult(0, 0)
    assert store.forget_job(TASK) is False  # the end of a job is not consent to delete
    for table in ("logical_job", "logical_lineage", *TABLES[:3]):
        with pytest.raises(sqlite3.IntegrityError, match="retained"):
            sql(f"DELETE FROM {table}")
    replay = consume_observation(store, request, context_for(store, request))
    assert replay.kind == "replay" and replay.decision == first.decision


def test_s2_activity_and_copies_do_not_extend_the_window():
    committed()
    store = store_at(END - 100)
    assert store.enroll(COPY, inherited()).expires_at == END
    request = request_for(observation(target_id="formula-b", call_id="call-b"), "consumption-b")
    assert consume_observation(store, request, context_for(store, request)).kind == "accepted"
    assert store.lineage(TASK).expires_at == END


def test_s2_collection_leaves_a_marker_without_content_and_never_recreates_the_unit():
    request, _ = committed()
    conflict = request_for(observation("conflict"), lineage_id=request.unit.lineage_id)
    store = store_at(START)
    assert consume_observation(store, conflict, context_for(store, conflict)).kind == "conflict"
    context = context_for(store, request)
    late = store_at(END)
    assert consume_observation(late, request, context).kind == "expired"  # before the collection
    assert late.collect_expired() == CollectionResult(1, 0)
    assert [sql(f"SELECT COUNT(*) FROM {table}") for table in TABLES] == [[(0,)]] * 4
    assert sql("SELECT document_sha256, retired_at FROM logical_lineage") == [(None, END)]
    # A clock set back does not bring it back either: the marker decides.
    for store in (late, store_at(START)):
        assert consume_observation(store, request, context).kind == "expired"
        assert reconcile(store, request).kind == "expired"
        assert store.find(request.unit.lineage_id, "consumption_id", "consumption-a").status == "expired"
        assert store.record_conflict(request.unit.lineage_id, "c", "k", {}) is False
        for task_id, origin in ((TASK, SUBMISSION), (TASK, inherited()), (COPY, inherited())):
            with pytest.raises(CommitmentExpired):
                store.enroll(task_id, origin)
    assert late.collect_expired() == CollectionResult(0, 0)
    assert sql("SELECT COUNT(*) FROM logical_lineage") == [(1,)]


def test_s2_marker_lasts_while_any_job_points_at_it():
    committed()
    store_at(START).enroll(COPY, inherited())
    store = store_at(END)
    store.collect_expired()
    assert store.forget_job(TASK) is True
    assert store.collect_expired() == CollectionResult(0, 0) and store.lineage(COPY).expired
    assert store.forget_job(COPY) is True
    assert store.collect_expired() == CollectionResult(0, 1)
    assert sql("SELECT COUNT(*) FROM logical_lineage") == [(0,)]


def test_s2_collection_touches_neither_the_journal_nor_other_lineages():
    committed()
    journal.reserve(TASK, "primary", authority="authority", candidate_operation_id="operation")
    journal.mark_submitted(TASK, "primary", "operation", authority="authority")
    before = journal.list_task_entries(TASK)
    store_at(END - 1).enroll("task-b", SUBMISSION)
    assert store_at(END).collect_expired() == CollectionResult(1, 0)
    assert journal.list_task_entries(TASK) == before
    assert not store_at(END).lineage("task-b").expired


@pytest.mark.parametrize("boundary", logical_commitment.COLLECTION_FAILPOINTS)
def test_s2_interrupted_collection_changes_nothing(boundary):
    def fail(name):
        if name == boundary:
            raise RuntimeError(name)

    committed()
    before = dump()
    with pytest.raises(RuntimeError):
        store_at(END, failpoint=fail).collect_expired()
    assert dump() == before


# Races. The delivery and the resumption read a clock just inside the window
# and the collection one just past it, as two processes at the deadline would.
# So it is the transaction that has to order them, not the clock alone.


def _new_unit(store):
    request = request_for(observation(target_id="formula-b", call_id="call-b"), "consumption-b")
    context = context_for(store, request)
    object.__setattr__(context, "work_seconds", 0.0)
    return lambda: consume_observation(store, request, context).kind


def _resume(store):
    def resume():
        try:
            return store.enroll(COPY, inherited()).lineage_id and "enrolled"
        except CommitmentExpired:
            return "expired"
    return resume


def _late_replay(store):
    request = request_for(observation("replay"))
    context = context_for(store, request)
    return lambda: consume_observation(store, request, context).kind


ACTIONS = {"commit": (_new_unit, "accepted"), "resume": (_resume, "enrolled"), "replay": (_late_replay, "replay")}


@pytest.mark.parametrize("action", ACTIONS)
def test_s2_action_that_comes_first_completes_and_then_expires(action):
    committed()
    prepare, done = ACTIONS[action]
    act = prepare(store_at(END - 1))
    assert act() == done
    assert store_at(END).collect_expired() == CollectionResult(1, 0)
    assert act() == "expired"
    assert sql("SELECT COUNT(*) FROM logical_effect") == [(0,)]


@pytest.mark.parametrize("action", ACTIONS)
def test_s2_action_that_comes_after_the_collection_is_expired(action):
    committed()
    act = ACTIONS[action][0](store_at(END - 1))
    store_at(END).collect_expired()
    assert act() == "expired"
    assert sql("SELECT COUNT(*) FROM logical_effect") == [(0,)]
    assert sql("SELECT COUNT(*) FROM logical_job") == [(1,)]


def _hold(store_factory, boundary, first, second):
    """Run ``first`` up to ``boundary``, start ``second``, then let ``first`` end."""
    reached, release, results = threading.Event(), threading.Event(), {}

    def failpoint(name):
        if name == boundary:
            reached.set()
            assert release.wait(timeout=5)

    holder = threading.Thread(target=lambda: results.__setitem__("first", first(store_factory(failpoint))))
    other = threading.Thread(target=lambda: results.__setitem__("second", second()))
    holder.start()
    assert reached.wait(timeout=5)
    other.start()
    other.join(timeout=0.3)
    blocked = other.is_alive()
    release.set()
    holder.join(timeout=10)
    other.join(timeout=10)
    return results, blocked


def test_s2_collection_waits_for_a_commit_in_progress_and_then_removes_all_of_it():
    committed()
    results, blocked = _hold(
        lambda failpoint: store_at(END - 1, failpoint=failpoint), "after-effect",
        lambda store: _new_unit(store)(), store_at(END).collect_expired,
    )
    assert blocked and results == {"first": "accepted", "second": CollectionResult(1, 0)}
    assert [sql(f"SELECT COUNT(*) FROM {table}") for table in TABLES] == [[(0,)]] * 4


@pytest.mark.parametrize("action", ["commit", "resume"])
def test_s2_commit_or_resumption_waits_for_a_collection_in_progress_and_is_expired(action):
    committed()
    act = ACTIONS[action][0](store_at(END - 1))
    results, blocked = _hold(
        lambda failpoint: store_at(END, failpoint=failpoint), "collect-after-mark",
        lambda store: store.collect_expired(), act,
    )
    assert blocked and results == {"first": CollectionResult(1, 0), "second": "expired"}
    assert [sql(f"SELECT COUNT(*) FROM {table}") for table in TABLES] == [[(0,)]] * 4
    assert sql("SELECT COUNT(*) FROM logical_job") == [(1,)]


def test_s2_late_delivery_during_a_collection_reads_one_whole_side():
    committed()
    act = _late_replay(store_at(END - 1))
    results, blocked = _hold(
        lambda failpoint: store_at(END, failpoint=failpoint), "collect-before-commit",
        lambda store: store.collect_expired(), act,
    )
    # A reader does not wait: it still sees the complete decision, never absence.
    assert not blocked and results["second"] == "replay" and act() == "expired"
