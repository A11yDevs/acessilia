"""Regression tests for the durable Core operation correlation journal (#639).

These are automated regression tests reusing the scenario classes exercised by
the disposable W2 experiment (``exp-w2-journal``, not reproduced here: that
worktree was discardable and is gone) against the ratified decisions in
``docs/adr/0044-recoverable-identified-operations.md`` and its
``docs/adr/candidate/HUMAN-RATIFICATION.md``:

- Fail-closed persistence: a storage failure never authorizes submission and
  never proves absence.
- ``authority_id`` + submission intent are durably persisted BEFORE any HTTP
  attempt (``reserve`` then ``mark_submitted``).
- A lost response never mints a new id: ``reserve`` recovers the original row.
- Unknown/legacy authority is never silently inferred on submission.
- Identity survives a process restart (same SQLite file, fresh connection).
- Proven absence is distinguished from unknown state.
- Compatibility with historical 5-column journal rows (pre-#639 schema).
- Explicit, window-bounded retention with conservative (DO-03) accounting.

This module is an automated test (pytest, run in CI and locally), not an
experimental script and not a production qualification: SQLite upstream
version qualification (``>= 3.51.3``) and HTTP/runtime integration qualification
remain separate, out of scope here.
"""

from __future__ import annotations

import sqlite3
import time

import pytest

from backend.config.settings import settings
from backend.services import operation_journal as journal


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    """Point the journal at a throwaway SQLite file and reset process caches."""
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    journal.reset_migration_cache()
    journal.reset_observability_metrics()
    yield
    journal.reset_migration_cache()


def _legacy_insert(task_id: str, slot: str, operation_id: str, state: str = "started") -> None:
    """Write a bare pre-#639, 5-column row (no authority/capability/fingerprint)."""
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(settings.db_path, isolation_level=None) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS operation_journal (
                   task_id TEXT NOT NULL,
                   slot TEXT NOT NULL,
                   operation_id TEXT NOT NULL,
                   state TEXT NOT NULL,
                   updated_at REAL NOT NULL,
                   PRIMARY KEY (task_id, slot)
               )"""
        )
        conn.execute(
            "INSERT INTO operation_journal (task_id, slot, operation_id, state, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (task_id, slot, operation_id, state, time.time()),
        )


# --- reservation precedes submission (ratified decision 1) -----------------


def test_reserve_persists_authority_before_first_submission():
    reservation = journal.reserve(
        "task-1", "primary", authority="http://toolbox.test", capability="math.recognize@1"
    )
    assert reservation.created is True
    assert reservation.entry.state == "reserved"
    assert reservation.entry.authority == "http://toolbox.test"
    assert reservation.entry.submitted_at is None

    entry = journal.mark_submitted(
        "task-1", "primary", reservation.entry.operation_id, attempt_id="attempt-1",
        authority="http://toolbox.test",
    )
    assert entry.state == "submitted"
    assert entry.submitted_at is not None
    assert entry.attempt_count == 1
    assert entry.last_attempt_id == "attempt-1"


def test_mark_submitted_refuses_an_unreserved_operation_id():
    with pytest.raises(journal.OperationCorrelationConflictError):
        journal.mark_submitted("task-x", "primary", "never-reserved", authority="a")


def test_verified_authority_is_opaque_across_journal_restart():
    reservation = journal.reserve("task-opaque", "primary", verify_authority=True)
    operation_id = reservation.entry.operation_id
    journal.mark_submitted("task-opaque", "primary", operation_id, authority="store-a/")
    journal.reset_migration_cache()
    recovered = journal.reserve("task-opaque", "primary", authority="store-a/")
    assert not recovered.created
    assert recovered.entry.operation_id == operation_id
    assert recovered.entry.authority == "store-a/"
    journal.mark_submitted("task-opaque", "primary", operation_id, authority="store-a")
    assert journal.reserve("task-opaque", "primary", authority="store-a").entry.authority == "store-a/"
    journal.record("task-opaque", "primary", operation_id, authority="store-a")
    with pytest.raises(journal.OperationAuthorityMismatchError):
        journal.mark_submitted("task-opaque", "primary", operation_id, authority="store-other")
    with pytest.raises(journal.OperationAuthorityMismatchError):
        journal.reserve("task-opaque", "primary", authority="store-other")
    with pytest.raises(journal.OperationAuthorityMismatchError):
        journal.record("task-opaque", "primary", operation_id, authority="store-other")
    assert journal.lookup("task-opaque", "primary").entry.authority == "store-a/"


def test_unverified_url_placeholder_keeps_legacy_normalization():
    reservation = journal.reserve(
        "task-legacy-url", "primary", authority="http://toolbox.test/", verify_authority=False,
    )
    submitted = journal.mark_submitted(
        "task-legacy-url", "primary", reservation.entry.operation_id, authority="http://toolbox.test/",
    )
    assert submitted.authority == "http://toolbox.test"
    assert submitted.verify_authority is False


# --- a lost response never mints a new id (ratified decision 1) ------------


def test_a_retry_after_a_lost_response_recovers_the_same_id_not_a_new_one():
    first = journal.reserve("task-2", "primary", authority="a")
    second = journal.reserve("task-2", "primary", authority="a")

    assert second.created is False
    assert second.entry.operation_id == first.entry.operation_id


def test_operation_id_never_mints_a_replacement_when_storage_is_unavailable(monkeypatch):
    journal.record("task-3", "primary", "op-abc")

    def _boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(sqlite3, "connect", _boom)
    with pytest.raises(journal.OperationJournalUnavailableError):
        journal.operation_id("task-3", "primary")


# --- unknown/legacy authority is never silently inferred -------------------


def test_mark_submitted_refuses_to_infer_authority_on_an_already_submitted_legacy_row():
    """A pre-#639 row already past ``reserved`` predates authority tracking:
    its silent submission elsewhere must never be guessed at on resubmission."""
    _legacy_insert("task-legacy", "primary", "legacy-op", state="started")

    with pytest.raises(journal.OperationAuthorityMismatchError):
        journal.mark_submitted("task-legacy", "primary", "legacy-op", authority="http://new.test")


def test_reserve_refuses_to_switch_an_existing_operation_to_another_authority():
    journal.reserve("task-4", "primary", authority="http://a.test")

    with pytest.raises(journal.OperationAuthorityMismatchError):
        journal.reserve("task-4", "primary", authority="http://b.test")


def test_mark_submitted_refuses_a_cross_authority_switch():
    reservation = journal.reserve("task-5", "primary", authority="http://a.test")
    with pytest.raises(journal.OperationAuthorityMismatchError):
        journal.mark_submitted(
            "task-5", "primary", reservation.entry.operation_id, authority="http://b.test"
        )


def test_mark_submitted_refuses_resubmission_of_a_terminally_cancelled_operation():
    reservation = journal.reserve("task-6", "primary", authority="a")
    journal.set_state("task-6", reservation.entry.operation_id, "cancelled")

    with pytest.raises(journal.OperationCorrelationConflictError):
        journal.mark_submitted(
            "task-6", "primary", reservation.entry.operation_id, authority="a"
        )


# --- cross-task collision on the same operation_id keyspace ----------------


def test_record_refuses_to_overwrite_an_existing_distinct_operation_id():
    journal.record("task-7", "primary", "op-1")
    with pytest.raises(journal.OperationCorrelationConflictError):
        journal.record("task-7", "primary", "op-2")


def test_reserve_refuses_a_conflicting_request_fingerprint():
    journal.reserve("task-8", "primary", request_fingerprint="fp-1")
    with pytest.raises(journal.OperationCorrelationConflictError):
        journal.reserve("task-8", "primary", request_fingerprint="fp-2")


# --- proven absence vs unknown state (ratified decision 1) -----------------


def test_lookup_distinguishes_proven_absence_from_unknown_storage(monkeypatch):
    absent = journal.lookup("task-never-seen", "primary")
    assert absent.status == "absent"
    assert absent.is_proven_absent is True
    assert absent.is_unknown is False

    journal.record("task-9", "primary", "op-9")

    def _boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sqlite3, "connect", _boom)
    unknown = journal.lookup("task-9", "primary")
    assert unknown.status == "unknown"
    assert unknown.is_unknown is True
    assert unknown.entry is None


def test_list_task_entries_fails_closed_instead_of_reporting_an_empty_task(monkeypatch):
    journal.record("task-10", "primary", "op-10")

    def _boom(*_args, **_kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(sqlite3, "connect", _boom)
    with pytest.raises(journal.OperationJournalUnavailableError):
        journal.list_task_entries("task-10")


# --- identity survives a process restart ------------------------------------


def test_identity_survives_a_simulated_restart_same_file_fresh_connection():
    reservation = journal.reserve("task-11", "primary", authority="a")
    journal.mark_submitted(
        "task-11", "primary", reservation.entry.operation_id, authority="a"
    )

    # Simulate a process restart: drop in-process caches, keep the file.
    journal.reset_migration_cache()

    recovered = journal.operation_id("task-11", "primary")
    assert recovered == reservation.entry.operation_id
    entry = journal.lookup("task-11", "primary").entry
    assert entry.state == "submitted"
    assert entry.authority == "a"


# --- compatibility with historical checkpoints (5-column legacy rows) ------


def test_legacy_five_column_rows_are_read_without_a_schema_migration_error():
    _legacy_insert("task-legacy-2", "primary", "legacy-op-2", state="finished")

    result = journal.lookup("task-legacy-2", "primary")
    assert result.status == "found"
    assert result.entry.operation_id == "legacy-op-2"
    assert result.entry.authority is None


def test_record_additively_migrates_a_legacy_table_without_losing_its_row():
    _legacy_insert("task-legacy-3", "primary", "legacy-op-3", state="started")

    # A write path (e.g. a new slot for the same task) must run the additive
    # migration without disturbing the pre-existing legacy row.
    journal.record("task-legacy-3", "secondary", "new-op-3", authority="a")

    legacy = journal.lookup("task-legacy-3", "primary").entry
    fresh = journal.lookup("task-legacy-3", "secondary").entry
    assert legacy.operation_id == "legacy-op-3"
    assert fresh.operation_id == "new-op-3"
    assert fresh.authority == "a"


# --- no second concurrent journal / single SQLite file ---------------------


def test_every_entry_point_shares_the_same_single_sqlite_file():
    journal.reserve("task-12", "primary", authority="a")
    assert settings.db_path.is_file()
    # No sibling journal database is created by any entry point.
    siblings = {p.name for p in settings.data_dir.iterdir() if p.is_file()}
    assert all(name.startswith("history.db") for name in siblings)


# --- conservative DO-03 state taxonomy --------------------------------------


def test_do03_state_taxonomy_treats_uncertain_states_as_possibly_active():
    assert "reserved" in journal.POSSIBLY_ACTIVE_STATES
    assert "cancel_requested" in journal.POSSIBLY_ACTIVE_STATES
    assert "unresolved" in journal.POSSIBLY_ACTIVE_STATES
    assert journal.POSSIBLY_ACTIVE_STATES.isdisjoint(journal.TERMINAL_STATES)


def test_has_unresolved_operations_is_true_until_a_terminal_state_is_recorded():
    reservation = journal.reserve("task-13", "primary", authority="a")
    journal.mark_submitted(
        "task-13", "primary", reservation.entry.operation_id, authority="a"
    )
    assert journal.has_unresolved_operations("task-13") is True

    journal.set_state("task-13", reservation.entry.operation_id, "finished")
    assert journal.has_unresolved_operations("task-13") is False


# --- explicit, window-bounded retention -------------------------------------


def test_expire_with_policy_separates_terminal_from_unresolved_windows():
    journal.reserve("task-terminal", "primary", authority="a")
    journal.set_state("task-terminal", journal.lookup("task-terminal", "primary").entry.operation_id, "finished")
    journal.reserve("task-unresolved", "primary", authority="a")

    past = time.time() - journal.EXPIRY_SECONDS - 1
    with journal._connection(write=True) as conn:  # noqa: SLF001 - test-only backdating
        conn.execute(
            "UPDATE operation_journal SET updated_at=? WHERE task_id=?",
            (past, "task-terminal"),
        )

    policy = journal.JournalRetentionPolicy(
        terminal_retention_seconds=10, unresolved_retention_seconds=journal.EXPIRY_SECONDS
    )
    swept = journal.expire_with_policy(policy, now=time.time())

    assert swept.terminal_removed == 1
    assert swept.unresolved_removed == 0
    assert journal.lookup("task-unresolved", "primary").status == "found"


def test_expire_with_policy_never_sweeps_a_protected_task_id():
    journal.reserve("task-protected", "primary", authority="a")
    past = time.time() - journal.EXPIRY_SECONDS - 1
    with journal._connection(write=True) as conn:  # noqa: SLF001 - test-only backdating
        conn.execute("UPDATE operation_journal SET updated_at=?", (past,))

    swept = journal.expire_with_policy(
        journal.DEFAULT_RETENTION_POLICY, protected_task_ids={"task-protected"}
    )

    assert swept.total_removed == 0
    assert journal.lookup("task-protected", "primary").status == "found"


# --- SQLite upstream version guard (ratified baseline) ----------------------


def test_check_sqlite_version_flags_a_below_floor_library(monkeypatch):
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 0))
    ok, _version = journal.check_sqlite_version(enforce=False)
    assert ok is False
    with pytest.raises(journal.SqliteVersionUnsupportedError):
        journal.check_sqlite_version(enforce=True)


def test_a_below_floor_library_refuses_every_write_before_wal_or_a_byte_is_written(
    monkeypatch,
):
    """#1084 AR-01: the guard gates actual USE (open/enable/write), not only the
    passive ``observability_snapshot(enforce=False)`` report."""
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 0))
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.40.0")

    with pytest.raises(journal.SqliteVersionUnsupportedError):
        journal.reserve("task-unqualified", "primary", authority="a")

    # Refused before WAL was even enabled or a row was written: proven
    # absent, not merely unknown, and nothing was left half-committed.
    assert journal.lookup("task-unqualified", "primary").status == "absent"


def test_a_below_floor_library_refuses_mark_submitted_too(monkeypatch):
    reservation = journal.reserve("task-unqualified-2", "primary", authority="a")

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 0))
    with pytest.raises(journal.SqliteVersionUnsupportedError):
        journal.mark_submitted(
            "task-unqualified-2", "primary", reservation.entry.operation_id, authority="a"
        )

    # The prior reservation (written while qualified) is untouched; still
    # "reserved", not advanced to "submitted" by the refused call.
    entry = journal.lookup("task-unqualified-2", "primary").entry
    assert entry.state == "reserved"


def test_a_qualified_build_writes_normally_the_positive_path(monkeypatch):
    """Positive path: at or above the ratified floor, writes succeed."""
    monkeypatch.setattr(sqlite3, "sqlite_version_info", journal.MIN_SQLITE_VERSION)

    reservation = journal.reserve("task-qualified", "primary", authority="a")
    journal.mark_submitted(
        "task-qualified", "primary", reservation.entry.operation_id, authority="a"
    )

    assert journal.lookup("task-qualified", "primary").entry.state == "submitted"


def test_the_version_guard_never_blocks_a_read(monkeypatch):
    """Reads (lookup) stay available for observability even below the floor;
    only submission/mutation is refused."""
    journal.reserve("task-readable", "primary", authority="a")

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 0))
    result = journal.lookup("task-readable", "primary")

    assert result.status == "found"
    assert result.entry.operation_id is not None


# --- minimum observability --------------------------------------------------


def test_observability_snapshot_reports_possibly_active_and_sqlite_health():
    reservation = journal.reserve("task-obs", "primary", authority="a")
    journal.mark_submitted(
        "task-obs", "primary", reservation.entry.operation_id, authority="a"
    )

    snapshot = journal.observability_snapshot()

    assert snapshot["possibly_active_total"] >= 1
    assert snapshot["write_transactions_total"] >= 2
    assert "sqlite_version" in snapshot and "sqlite_version_ok" in snapshot


def test_sqlite_guard_checks_live_engine_even_if_module_claims_qualified(monkeypatch):
    from backend.services.sqlite_runtime import SqliteRuntimeInfo

    monkeypatch.setattr(journal, "inspect_sqlite_runtime", lambda: SqliteRuntimeInfo(
        module_version=(3, 54, 1), engine_version=(3, 46, 1),
        version="3.46.1", source_id="below-floor-engine",
    ))
    with pytest.raises(journal.SqliteVersionUnsupportedError, match="below-floor-engine"):
        journal.reserve("task-real-engine", "primary", verify_authority=False)
    assert not settings.db_path.exists()


def test_startup_refuses_unsupported_sqlite_before_configuring_logger(monkeypatch):
    from acessilia_core import logger as core_logger
    from backend.config.process_setup import setup_process

    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 0))
    configured = []
    monkeypatch.setattr(core_logger, "setup_logger", lambda **kwargs: configured.append(kwargs))
    with pytest.raises(journal.SqliteVersionUnsupportedError):
        setup_process()
    assert configured == []
    assert not settings.db_path.exists()


def test_failed_runtime_inspection_refuses_write_without_creating_database(monkeypatch):
    def unavailable():
        raise sqlite3.OperationalError("runtime inspection unavailable")

    monkeypatch.setattr(journal, "inspect_sqlite_runtime", unavailable)
    with pytest.raises(journal.OperationJournalUnavailableError, match="runtime inspection unavailable"):
        journal.reserve("task-no-runtime", "primary", verify_authority=False)
    assert not settings.db_path.exists()
