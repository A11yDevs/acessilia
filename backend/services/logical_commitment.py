"""Pilot logical commitment store on ``history.db`` (#640 PL-02, ADR-0041).

The application side of :class:`acessilia_core.planning.commitment.LogicalCommitments`.
One SQLite transaction holds a consumption's decision, its effect, its
progress and the lineage's logical revision. These are domain tables of the
logical aggregate, in the same database as the operation journal. They are
not a second journal: the operation journal stays the only correlation
between a call and its remote operation, and the Toolbox keeps the outcome.

- Opt-in per new job (:meth:`SqliteLogicalCommitments.enroll`), which must say
  where the job comes from. Only a new submission creates a lineage; a resumed
  or copied job points at the original's, so both share one uniqueness guard
  (S1, #1068). A job that was not enrolled cannot commit.
- The lineage keeps its profile and version. An unknown one, or an unknown
  layout, is refused before any write; there is no backfill or migration (S3).
- The recovery window is the journal's ``EXPIRY_SECONDS`` from the submission,
  and nothing extends it (S2). :meth:`SqliteLogicalCommitments.collect_expired`
  is the only deletion. It leaves a marker without document content, so a
  later delivery reads ``expired`` and never absence. It frees no physical
  capacity and does not touch the operation journal.
- ``BEGIN IMMEDIATE`` under WAL and ``synchronous=FULL``, as the journal.
  Enrollment, commit and collection check the window inside it, so they
  serialize in either order.
- Any SQLite or OS error is :class:`CommitmentStoreUnavailable`: unknown
  state, never absence.

Only a job of the pilot uses this module (``backend/services/commitment_pilot.py``).
``failpoint`` and ``clock`` are test seams. The
failpoint is called by name at each boundary inside and just after a
transaction, so a test can interrupt it there.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal

from acessilia_core.planning.commitment import (
    PILOT_PROFILE,
    PILOT_PROFILE_VERSION,
    CommitmentExpired,
    CommitmentLookup,
    CommitmentOriginError,
    CommitmentProfileError,
    CommitmentStoreUnavailable,
    CommitOutcome,
    CommittedConsumption,
    DeliveryEvidence,
    InheritedLineage,
    LineageOrigin,
    LineageState,
    LookupKey,
    NewSubmission,
)
from acessilia_sdk.toolbox.errors import ToolboxOperationCancelled
from backend.config.settings import settings
from backend.services import (
    logical_commitment_schema as schema,
    operation_journal as journal,
)

#: Boundaries of ``commit`` where the failpoint is called.
FAILPOINTS: tuple[str, ...] = (
    "before-decision",
    "after-decision",
    "after-effect",
    "after-progress",
    "before-commit",
    "after-commit",
)
#: Boundaries of ``collect_expired`` where the failpoint is called.
COLLECTION_FAILPOINTS: tuple[str, ...] = ("collect-after-mark", "collect-before-commit")

_SELECT_RECORD = """
    SELECT d.consumption_id, d.semantic_key, d.evidence_json, d.decision_json,
           e.effect_json, p.progress_json, d.committed_revision
      FROM logical_decision d
      LEFT JOIN logical_effect e
        ON e.lineage_id = d.lineage_id AND e.consumption_id = d.consumption_id
      LEFT JOIN logical_progress p
        ON p.lineage_id = d.lineage_id AND p.consumption_id = d.consumption_id
     WHERE d.lineage_id = ? AND d.{column} = ?
"""

_MIGRATED: set[tuple[str, int, int]] = set()
_MIGRATION_LOCK = threading.Lock()


def reset_migration_cache() -> None:
    """Forget which databases were migrated (tests point at a fresh file)."""
    with _MIGRATION_LOCK:
        _MIGRATED.clear()


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _ensure_schema(connection: sqlite3.Connection) -> None:
    with _MIGRATION_LOCK:
        if journal._db_identity() in _MIGRATED:
            return
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("BEGIN IMMEDIATE")
        try:
            schema.create(connection)
            connection.execute("COMMIT")
        except BaseException:
            journal._rollback_quietly(connection)
            raise
        identity = journal._db_identity()
        if identity is not None:
            _MIGRATED.add(identity)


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
        schema.refuse_incompatible(connection)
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


@contextmanager
def _transaction() -> Iterator[sqlite3.Connection]:
    """One write transaction on a store that is still of this profile."""
    with _connection(write=True) as connection:
        connection.execute("BEGIN IMMEDIATE")
        schema.refuse_incompatible(connection)
        yield connection
        connection.execute("COMMIT")


@contextmanager
def _snapshot() -> Iterator[sqlite3.Connection | None]:
    """One consistent read, or ``None`` when no logical table was ever created."""
    if not _store_exists():
        yield None
        return
    with _connection(write=False) as connection:
        connection.execute("BEGIN")
        yield connection if schema.has_schema(connection) else None
        connection.execute("ROLLBACK")


def _has_tables() -> bool:
    with _snapshot() as connection:
        return connection is not None


def _record(row: tuple[Any, ...]) -> CommittedConsumption | None:
    if row[4] is None or row[5] is None:
        return None  # cannot happen in one transaction; refuse to read it as complete
    return CommittedConsumption(
        consumption_id=row[0],
        semantic_key=row[1],
        evidence=DeliveryEvidence.model_validate_json(row[2]),
        decision=json.loads(row[3]),
        effect=json.loads(row[4]),
        progress=json.loads(row[5]),
        committed_revision=int(row[6]),
    )


@dataclass(frozen=True)
class CollectionResult:
    """What one expiry collection did."""

    lineages_retired: int
    markers_removed: int


class SqliteLogicalCommitments:
    """The pilot ``LogicalCommitments`` port on the application's ``history.db``."""

    def __init__(
        self,
        *,
        failpoint: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.time,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> None:
        self._failpoint = failpoint or (lambda _name: None)
        self._clock = clock
        self._cancelled = cancelled

    # --- lineage ------------------------------------------------------------

    def enroll(self, task_id: str, origin: LineageOrigin) -> LineageState:
        """Point a job at its lineage; idempotent for the same job and origin.

        A :class:`NewSubmission` creates a lineage, and its window starts now.
        An :class:`InheritedLineage` (resumption or copy) joins the original's,
        with the window that is left. Raises :class:`CommitmentOriginError`
        when the origin is missing or contradicts what is recorded,
        :class:`CommitmentProfileError` when the original was never enrolled
        and :class:`CommitmentExpired` after the window. None of them writes.
        """
        if not isinstance(origin, (NewSubmission, InheritedLineage)):
            raise CommitmentOriginError(f"job {task_id} does not say where it comes from")
        if not task_id.strip():
            raise CommitmentOriginError("a job needs an identifier")
        with _transaction() as connection:
            now = self._clock()
            lineage_id = self._recorded_lineage(connection, task_id, origin)
            if lineage_id is None:
                lineage_id = self._join(connection, task_id, origin, now)
            state = self._state(connection, lineage_id, now)
            if state is None:
                raise sqlite3.IntegrityError(f"job {task_id} points at a missing lineage")
            self._check_origin(connection, state, origin)
            return state

    @staticmethod
    def _recorded_lineage(
        connection: sqlite3.Connection, task_id: str, origin: LineageOrigin
    ) -> str | None:
        """The lineage this job already has, if ``origin`` agrees with it."""
        row = connection.execute(
            "SELECT lineage_id, source_task_id FROM logical_job WHERE task_id = ?", (task_id,)
        ).fetchone()
        if row is None:
            return None
        if isinstance(origin, NewSubmission):
            agrees = row[1] is None  # a copy cannot become a submission of its own
        else:
            agrees = origin.source_task_id in (task_id, row[1])
        if not agrees:
            raise CommitmentOriginError(f"job {task_id} is already enrolled with another origin")
        return str(row[0])

    @staticmethod
    def _join(connection: sqlite3.Connection, task_id: str, origin: LineageOrigin, now: float) -> str:
        source = None
        if isinstance(origin, NewSubmission):
            lineage_id = uuid.uuid4().hex
            connection.execute(
                "INSERT INTO logical_lineage (lineage_id, document_sha256, access_scope, profile, "
                "profile_version, revision, enrolled_at, expires_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
                (
                    lineage_id, origin.document_sha256, origin.access_scope, PILOT_PROFILE,
                    PILOT_PROFILE_VERSION, now, now + journal.EXPIRY_SECONDS,
                ),
            )
        else:
            source = origin.source_task_id
            row = connection.execute(
                "SELECT lineage_id FROM logical_job WHERE task_id = ?", (source,)
            ).fetchone()
            if row is None:
                raise CommitmentProfileError(f"original job {source} is not enrolled")
            lineage_id = str(row[0])
        connection.execute(
            "INSERT INTO logical_job (task_id, lineage_id, source_task_id, enrolled_at) VALUES (?, ?, ?, ?)",
            (task_id, lineage_id, source, now),
        )
        return lineage_id

    @staticmethod
    def _check_origin(connection: sqlite3.Connection, state: LineageState, origin: LineageOrigin) -> None:
        """Scope first, so that another scope learns nothing about the lineage."""
        if origin.access_scope != state.access_scope:
            raise CommitmentOriginError("the lineage belongs to another access scope")
        if state.expired:
            raise CommitmentExpired(f"lineage {state.lineage_id} is past its recovery window")
        (digest,) = connection.execute(
            "SELECT document_sha256 FROM logical_lineage WHERE lineage_id = ?", (state.lineage_id,)
        ).fetchone()
        if origin.document_sha256 != digest:
            raise CommitmentOriginError("the lineage belongs to another document")

    @staticmethod
    def _state(connection: sqlite3.Connection, lineage_id: str, now: float) -> LineageState | None:
        row = connection.execute(
            "SELECT access_scope, revision, expires_at, retired_at FROM logical_lineage WHERE lineage_id = ?",
            (lineage_id,),
        ).fetchone()
        if row is None:
            return None
        return LineageState(
            lineage_id=lineage_id, access_scope=row[0], revision=int(row[1]),
            expires_at=float(row[2]), observed_at=now, retired=row[3] is not None,
        )

    def lineage(self, task_id: str) -> LineageState:
        with _snapshot() as connection:
            row = None
            if connection is not None:
                row = connection.execute(
                    "SELECT lineage_id FROM logical_job WHERE task_id = ?", (task_id,)
                ).fetchone()
            if connection is None or row is None:
                raise CommitmentProfileError(f"job {task_id} is not enrolled in {PILOT_PROFILE!r}")
            state = self._state(connection, row[0], self._clock())
        if state is None:
            raise CommitmentStoreUnavailable(f"job {task_id} points at a missing lineage")
        return state

    def confirm_window(self, connection: sqlite3.Connection, task_id: str) -> None:
        """Raise unless ``task_id``'s lineage is within its window, read on the
        caller's own transaction on ``history.db``. It writes nothing."""
        schema.refuse_incompatible(connection)
        row = None
        if schema.has_schema(connection):
            row = connection.execute(
                "SELECT lineage_id FROM logical_job WHERE task_id = ?", (task_id,)
            ).fetchone()
        state = None if row is None else self._state(connection, row[0], self._clock())
        if state is None:
            raise CommitmentProfileError(f"job {task_id} is not enrolled in {PILOT_PROFILE!r}")
        if state.expired:
            raise CommitmentExpired(f"lineage {state.lineage_id} is past its recovery window")

    # --- lookup and commitment ----------------------------------------------

    def find(self, lineage_id: str, by: LookupKey, value: str) -> CommitmentLookup:
        try:
            with _snapshot() as connection:
                state = None
                if connection is not None:
                    state = self._state(connection, lineage_id, self._clock())
                if connection is None or state is None:
                    # The lineage itself is missing: that proves nothing about its units.
                    return CommitmentLookup("unknown", error="lineage missing from the store")
                if state.expired:
                    return CommitmentLookup("expired")
                row = connection.execute(_SELECT_RECORD.format(column=by), (lineage_id, value)).fetchone()
        except CommitmentStoreUnavailable as exc:
            return CommitmentLookup("unknown", error=str(exc))
        if row is None:
            return CommitmentLookup("absent")
        record = _record(row)
        if record is None:
            return CommitmentLookup("unknown", error="incomplete committed record")
        return CommitmentLookup("found", record=record)

    def plan_basis(self, lineage_id: str, plan_id: str) -> int | None:
        with _snapshot() as connection:
            if connection is None or self._state(connection, lineage_id, self._clock()) is None:
                raise CommitmentStoreUnavailable("lineage missing from the store")
            row = connection.execute(
                "SELECT json_extract(decision_json, '$.plan_basis_revision') FROM logical_decision "
                "WHERE lineage_id = ? AND json_extract(decision_json, '$.plan_id') = ? LIMIT 1",
                (lineage_id, plan_id),
            ).fetchone()
        return None if row is None else int(row[0])

    def commit(self, lineage_id: str, record: CommittedConsumption, *, expected_revision: int) -> CommitOutcome:
        """Write one decision, its effect and its progress, or none of them.

        A job cancelled up to the last check writes nothing. A request that
        arrives after it lost the race: the commit stands, and the cancelled job
        still delivers nothing.
        """
        with _transaction() as connection:
            now = self._clock()
            refusal = self._guard(connection, lineage_id, record, expected_revision, now)
            if refusal is not None:
                return refusal
            self._write(connection, lineage_id, record, expected_revision, now)
            self._failpoint("before-commit")
            if self._cancelled():
                raise ToolboxOperationCancelled("the job was cancelled before the commit")
        try:
            self._failpoint("after-commit")
        except Exception as exc:
            # Committed, but the caller cannot know: a lost acknowledgement.
            raise CommitmentStoreUnavailable(f"commit acknowledgement lost: {exc}") from exc
        return "committed"

    def _guard(
        self,
        connection: sqlite3.Connection,
        lineage_id: str,
        record: CommittedConsumption,
        expected_revision: int,
        now: float,
    ) -> Literal["expired", "duplicate", "revision_conflict"] | None:
        state = self._state(connection, lineage_id, now)
        if state is None:
            raise CommitmentProfileError(f"lineage {lineage_id} is not enrolled in {PILOT_PROFILE!r}")
        if state.expired:
            return "expired"
        existing = connection.execute(
            "SELECT 1 FROM logical_decision WHERE lineage_id = ? AND (consumption_id = ? OR semantic_key = ?)",
            (lineage_id, record.consumption_id, record.semantic_key),
        ).fetchone()
        if existing is not None:
            return "duplicate"
        if state.revision != expected_revision or record.committed_revision != expected_revision + 1:
            return "revision_conflict"
        return None

    def _write(
        self,
        connection: sqlite3.Connection,
        lineage_id: str,
        record: CommittedConsumption,
        expected_revision: int,
        now: float,
    ) -> None:
        self._failpoint("before-decision")
        connection.execute(
            "INSERT INTO logical_decision (lineage_id, consumption_id, semantic_key, evidence_json, "
            "decision_json, committed_revision, committed_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                lineage_id, record.consumption_id, record.semantic_key,
                _dumps(record.evidence.model_dump(mode="json")), _dumps(record.decision),
                record.committed_revision, now,
            ),
        )
        self._failpoint("after-decision")
        connection.execute(
            "INSERT INTO logical_effect (lineage_id, consumption_id, effect_json) VALUES (?, ?, ?)",
            (lineage_id, record.consumption_id, _dumps(record.effect)),
        )
        self._failpoint("after-effect")
        connection.execute(
            "INSERT INTO logical_progress (lineage_id, consumption_id, progress_json) VALUES (?, ?, ?)",
            (lineage_id, record.consumption_id, _dumps(record.progress)),
        )
        self._failpoint("after-progress")
        updated = connection.execute(
            "UPDATE logical_lineage SET revision = ? WHERE lineage_id = ? AND revision = ?",
            (record.committed_revision, lineage_id, expected_revision),
        ).rowcount
        if updated != 1:
            raise sqlite3.IntegrityError("logical revision changed inside the transaction")

    def record_conflict(
        self, lineage_id: str, consumption_id: str, semantic_key: str, evidence: dict[str, Any]
    ) -> bool:
        with _transaction() as connection:
            now = self._clock()
            state = self._state(connection, lineage_id, now)
            if state is None or state.expired:
                return False
            connection.execute(
                "INSERT INTO logical_conflict (lineage_id, consumption_id, semantic_key, evidence_json, "
                "recorded_at) VALUES (?, ?, ?, ?, ?)",
                (lineage_id, consumption_id, semantic_key, _dumps(evidence), now),
            )
        return True

    # --- retention ----------------------------------------------------------

    def collect_expired(self) -> CollectionResult:
        """Delete the content of expired lineages and leave their markers (S2).

        One transaction: a concurrent commit or enrollment happens entirely
        before it, or reads ``expired`` after it. Only the window counts, so a
        cancelled or finished job loses nothing earlier. A marker is removed
        once no job points at it. A store without these tables stays without them.
        """
        if not _has_tables():
            return CollectionResult(0, 0)
        with _transaction() as connection:
            now = self._clock()
            expired = connection.execute(
                "SELECT lineage_id FROM logical_lineage WHERE retired_at IS NULL AND expires_at <= ?", (now,)
            ).fetchall()
            connection.executemany(
                "UPDATE logical_lineage SET retired_at = ?, document_sha256 = NULL WHERE lineage_id = ?",
                [(now, lineage_id) for (lineage_id,) in expired],
            )
            self._failpoint("collect-after-mark")
            for table in ("logical_conflict", "logical_progress", "logical_effect", "logical_decision"):
                connection.executemany(f"DELETE FROM {table} WHERE lineage_id = ?", expired)
            removed = connection.execute(
                "DELETE FROM logical_lineage WHERE retired_at IS NOT NULL AND NOT EXISTS "
                "(SELECT 1 FROM logical_job j WHERE j.lineage_id = logical_lineage.lineage_id)"
            ).rowcount
            self._failpoint("collect-before-commit")
        return CollectionResult(lineages_retired=len(expired), markers_removed=removed)

    def retired_jobs(self) -> list[str]:
        """The jobs that still point at a collected lineage."""
        with _snapshot() as connection:
            if connection is None:
                return []
            rows = connection.execute(
                "SELECT j.task_id FROM logical_job j JOIN logical_lineage l ON l.lineage_id = j.lineage_id "
                "WHERE l.retired_at IS NOT NULL ORDER BY j.task_id"
            ).fetchall()
        return [str(task_id) for (task_id,) in rows]

    def forget_job(self, task_id: str) -> bool:
        """Drop the pointer of a job that no longer exists, so its marker can go.

        ``False``, and nothing is written, while the lineage was not collected:
        the end or cancellation of a job is not consent to delete earlier.
        """
        if not _has_tables():
            return False
        with _transaction() as connection:
            deleted = connection.execute(
                "DELETE FROM logical_job WHERE task_id = ? AND EXISTS (SELECT 1 FROM logical_lineage l "
                "WHERE l.lineage_id = logical_job.lineage_id AND l.retired_at IS NOT NULL)",
                (task_id,),
            ).rowcount
        return deleted == 1


__all__ = [
    "COLLECTION_FAILPOINTS",
    "FAILPOINTS",
    "CollectionResult",
    "SqliteLogicalCommitments",
    "reset_migration_cache",
]
