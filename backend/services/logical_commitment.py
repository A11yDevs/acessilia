"""Pilot logical commitment store on ``history.db`` (#640 PL-02, ADR-0041).

The application side of :class:`acessilia_core.planning.commitment.LogicalCommitments`.
One SQLite transaction holds a consumption's decision, its effect, its
progress and the job's logical revision. These are domain tables of the
logical aggregate, in the same database as the operation journal. They are
not a second journal: the operation journal stays the only correlation
between a call and its remote operation, and the Toolbox keeps the outcome.

- Opt-in per new job (:meth:`SqliteLogicalCommitments.enroll`). The job's
  profile is stored with it and is never upgraded, downgraded or backfilled.
  A job that was not enrolled cannot commit.
- ``BEGIN IMMEDIATE`` under WAL and ``synchronous=FULL``, as the journal.
- The decision, effect and progress rows are immutable: triggers refuse any
  ``UPDATE``. Deletion belongs to the retention policy that S2 has yet to
  decide; this module deletes nothing.
- Any SQLite or OS error is :class:`CommitmentStoreUnavailable`: unknown
  state, never absence.

``failpoint`` is a test seam: it is called by name at each boundary inside
and just after the transaction, so a test can interrupt the commit there.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from acessilia_core.planning.commitment import (
    PILOT_PROFILE,
    CommitmentLookup,
    CommitmentProfileError,
    CommitmentStoreUnavailable,
    CommitOutcome,
    CommittedConsumption,
)
from backend.config.settings import settings
from backend.services import operation_journal as journal

#: Boundaries where :class:`SqliteLogicalCommitments` calls its failpoint.
FAILPOINTS: tuple[str, ...] = (
    "before-decision",
    "after-decision",
    "after-effect",
    "after-progress",
    "before-commit",
    "after-commit",
)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS logical_aggregate (
           task_id TEXT PRIMARY KEY,
           profile TEXT NOT NULL,
           revision INTEGER NOT NULL CHECK (revision >= 0),
           created_at REAL NOT NULL,
           updated_at REAL NOT NULL
       )""",
    """CREATE TABLE IF NOT EXISTS logical_decision (
           task_id TEXT NOT NULL REFERENCES logical_aggregate (task_id),
           consumption_id TEXT NOT NULL,
           semantic_key TEXT NOT NULL,
           operation_id TEXT NOT NULL,
           authority_id TEXT NOT NULL,
           outcome_sha256 TEXT NOT NULL,
           effect_sha256 TEXT NOT NULL,
           decision_json TEXT NOT NULL,
           committed_revision INTEGER NOT NULL,
           committed_at REAL NOT NULL,
           PRIMARY KEY (task_id, consumption_id),
           UNIQUE (task_id, semantic_key)
       )""",
    """CREATE TABLE IF NOT EXISTS logical_effect (
           task_id TEXT NOT NULL,
           consumption_id TEXT NOT NULL,
           effect_json TEXT NOT NULL,
           PRIMARY KEY (task_id, consumption_id),
           FOREIGN KEY (task_id, consumption_id)
               REFERENCES logical_decision (task_id, consumption_id)
       )""",
    """CREATE TABLE IF NOT EXISTS logical_progress (
           task_id TEXT NOT NULL,
           consumption_id TEXT NOT NULL,
           progress_json TEXT NOT NULL,
           PRIMARY KEY (task_id, consumption_id),
           FOREIGN KEY (task_id, consumption_id)
               REFERENCES logical_decision (task_id, consumption_id)
       )""",
    """CREATE TABLE IF NOT EXISTS logical_conflict (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           task_id TEXT NOT NULL,
           consumption_id TEXT NOT NULL,
           semantic_key TEXT NOT NULL,
           evidence_json TEXT NOT NULL,
           recorded_at REAL NOT NULL
       )""",
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_immutable
            BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT, 'committed logical records are immutable'); END"""
        for table in ("logical_decision", "logical_effect", "logical_progress")
    ),
)

_SELECT_RECORD = """
    SELECT d.consumption_id, d.semantic_key, d.operation_id, d.authority_id,
           d.outcome_sha256, d.effect_sha256, d.decision_json,
           e.effect_json, p.progress_json, d.committed_revision
      FROM logical_decision d
      LEFT JOIN logical_effect e
        ON e.task_id = d.task_id AND e.consumption_id = d.consumption_id
      LEFT JOIN logical_progress p
        ON p.task_id = d.task_id AND p.consumption_id = d.consumption_id
     WHERE d.task_id = ? AND d.{column} = ?
"""

_MIGRATED: set[str] = set()
_MIGRATION_LOCK = threading.Lock()


def reset_migration_cache() -> None:
    """Forget which databases were migrated (tests point at a fresh file)."""
    with _MIGRATION_LOCK:
        _MIGRATED.clear()


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _ensure_schema(connection: sqlite3.Connection) -> None:
    key = str(settings.db_path)
    with _MIGRATION_LOCK:
        if key in _MIGRATED:
            return
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in _SCHEMA:
                connection.execute(statement)
            connection.execute("COMMIT")
        except BaseException:
            journal._rollback_quietly(connection)
            raise
        _MIGRATED.add(key)


@contextmanager
def _connection(*, write: bool) -> Iterator[sqlite3.Connection]:
    """A managed connection; storage errors become unknown state, never absence."""
    try:
        if write:
            journal.check_sqlite_version(enforce=True)
            settings.data_dir.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(settings.db_path, timeout=journal.BUSY_TIMEOUT_SECONDS, isolation_level=None)
    except (sqlite3.Error, OSError, journal.OperationJournalError) as exc:
        raise CommitmentStoreUnavailable(f"logical commitment store unavailable: {exc}") from exc
    try:
        journal._apply_connection_pragmas(connection, write=write)
        if write:
            _ensure_schema(connection)
        yield connection
    except (sqlite3.Error, OSError) as exc:
        journal._rollback_quietly(connection)
        raise CommitmentStoreUnavailable(f"logical commitment store failed: {exc}") from exc
    except BaseException:
        journal._rollback_quietly(connection)
        raise
    finally:
        connection.close()


def _store_exists() -> bool:
    """``False`` only when the database file is proven absent, as the journal."""
    try:
        os.stat(settings.db_path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise CommitmentStoreUnavailable(f"logical commitment store unavailable: {exc}") from exc
    return True


def _has_schema(connection: sqlite3.Connection) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'logical_decision'"
    ).fetchone()
    return row is not None


def _record(row: tuple[Any, ...]) -> CommittedConsumption | None:
    if row[7] is None or row[8] is None:
        return None  # cannot happen in one transaction; refuse to read it as complete
    return CommittedConsumption(
        consumption_id=row[0],
        semantic_key=row[1],
        operation_id=row[2],
        authority_id=row[3],
        outcome_sha256=row[4],
        effect_sha256=row[5],
        decision=json.loads(row[6]),
        effect=json.loads(row[7]),
        progress=json.loads(row[8]),
        committed_revision=int(row[9]),
    )


class SqliteLogicalCommitments:
    """The pilot ``LogicalCommitments`` port on the application's ``history.db``."""

    def __init__(self, *, profile: str = PILOT_PROFILE, failpoint: Callable[[str], None] | None = None) -> None:
        self.profile = profile
        self._failpoint = failpoint or (lambda _name: None)

    def enroll(self, task_id: str) -> int:
        """Opt a NEW job into the profile; idempotent. Returns its revision.

        A job already enrolled under another profile is refused, never moved.
        """
        now = time.time()
        with _connection(write=True) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT OR IGNORE INTO logical_aggregate (task_id, profile, revision, created_at, updated_at) "
                "VALUES (?, ?, 0, ?, ?)",
                (task_id, self.profile, now, now),
            )
            profile, revision = connection.execute(
                "SELECT profile, revision FROM logical_aggregate WHERE task_id = ?", (task_id,)
            ).fetchone()
            connection.execute("COMMIT")
        if profile != self.profile:
            raise CommitmentProfileError(f"job {task_id} is enrolled in {profile!r}, not {self.profile!r}")
        return int(revision)

    def revision(self, task_id: str) -> int:
        row = None
        if not _store_exists():
            raise CommitmentProfileError(f"job {task_id} is not enrolled in {self.profile!r}")
        with _connection(write=False) as connection:
            if _has_schema(connection):
                row = connection.execute(
                    "SELECT profile, revision FROM logical_aggregate WHERE task_id = ?", (task_id,)
                ).fetchone()
        if row is None or row[0] != self.profile:
            raise CommitmentProfileError(f"job {task_id} is not enrolled in {self.profile!r}")
        return int(row[1])

    def _find(self, task_id: str, column: str, value: str) -> CommitmentLookup:
        try:
            if not _store_exists():
                return CommitmentLookup("absent")
            with _connection(write=False) as connection:
                if not _has_schema(connection):
                    return CommitmentLookup("absent")
                row = connection.execute(_SELECT_RECORD.format(column=column), (task_id, value)).fetchone()
        except CommitmentStoreUnavailable as exc:
            return CommitmentLookup("unknown", error=str(exc))
        if row is None:
            return CommitmentLookup("absent")
        record = _record(row)
        if record is None:
            return CommitmentLookup("unknown", error="incomplete committed record")
        return CommitmentLookup("found", record=record)

    def find_by_id(self, task_id: str, consumption_id: str) -> CommitmentLookup:
        return self._find(task_id, "consumption_id", consumption_id)

    def find_by_unit(self, task_id: str, semantic_key: str) -> CommitmentLookup:
        return self._find(task_id, column="semantic_key", value=semantic_key)

    def commit(self, task_id: str, record: CommittedConsumption, *, expected_revision: int) -> CommitOutcome:
        with _connection(write=True) as connection:
            connection.execute("BEGIN IMMEDIATE")
            outcome = self._guard(connection, task_id, record, expected_revision)
            if outcome is not None:
                connection.execute("ROLLBACK")
                return outcome
            self._write(connection, task_id, record, expected_revision)
            self._failpoint("before-commit")
            connection.execute("COMMIT")
        try:
            self._failpoint("after-commit")
        except Exception as exc:
            # Committed, but the caller cannot know: a lost acknowledgement.
            raise CommitmentStoreUnavailable(f"commit acknowledgement lost: {exc}") from exc
        return "committed"

    def _guard(
        self, connection: sqlite3.Connection, task_id: str, record: CommittedConsumption, expected_revision: int
    ) -> CommitOutcome | None:
        state = connection.execute(
            "SELECT profile, revision FROM logical_aggregate WHERE task_id = ?", (task_id,)
        ).fetchone()
        if state is None or state[0] != self.profile:
            connection.execute("ROLLBACK")
            raise CommitmentProfileError(f"job {task_id} is not enrolled in {self.profile!r}")
        existing = connection.execute(
            "SELECT 1 FROM logical_decision WHERE task_id = ? AND (consumption_id = ? OR semantic_key = ?)",
            (task_id, record.consumption_id, record.semantic_key),
        ).fetchone()
        if existing is not None:
            return "duplicate"
        if int(state[1]) != expected_revision or record.committed_revision != expected_revision + 1:
            return "revision_conflict"
        return None

    def _write(
        self, connection: sqlite3.Connection, task_id: str, record: CommittedConsumption, expected_revision: int
    ) -> None:
        now = time.time()
        self._failpoint("before-decision")
        connection.execute(
            "INSERT INTO logical_decision (task_id, consumption_id, semantic_key, operation_id, authority_id, "
            "outcome_sha256, effect_sha256, decision_json, committed_revision, committed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task_id, record.consumption_id, record.semantic_key, record.operation_id, record.authority_id,
                record.outcome_sha256, record.effect_sha256, _dumps(record.decision),
                record.committed_revision, now,
            ),
        )
        self._failpoint("after-decision")
        connection.execute(
            "INSERT INTO logical_effect (task_id, consumption_id, effect_json) VALUES (?, ?, ?)",
            (task_id, record.consumption_id, _dumps(record.effect)),
        )
        self._failpoint("after-effect")
        connection.execute(
            "INSERT INTO logical_progress (task_id, consumption_id, progress_json) VALUES (?, ?, ?)",
            (task_id, record.consumption_id, _dumps(record.progress)),
        )
        self._failpoint("after-progress")
        updated = connection.execute(
            "UPDATE logical_aggregate SET revision = ?, updated_at = ? WHERE task_id = ? AND revision = ?",
            (record.committed_revision, now, task_id, expected_revision),
        ).rowcount
        if updated != 1:
            raise sqlite3.IntegrityError("logical revision changed inside the transaction")

    def record_conflict(self, task_id: str, consumption_id: str, semantic_key: str, evidence: dict[str, Any]) -> None:
        with _connection(write=True) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO logical_conflict (task_id, consumption_id, semantic_key, evidence_json, recorded_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (task_id, consumption_id, semantic_key, _dumps(evidence), time.time()),
            )
            connection.execute("COMMIT")


__all__ = ["FAILPOINTS", "SqliteLogicalCommitments", "reset_migration_cache"]
