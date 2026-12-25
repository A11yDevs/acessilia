"""Durable, fail-closed operation correlation journal in SQLite (#407, #639).

Single Core-owned journal reusing the existing SQLite database (``history.db``):
- No second concurrent journal, no new services, no new packages.
- Core retains logical authority over ``(task_id, slot) <-> (operation_id, authority)``;
  Toolbox retains operational execution and terminal outcome (ADR-0019, ADR-0020).
- Every SQLite/OS error propagates as :class:`OperationJournalUnavailableError` (or is
  surfaced as ``status="unknown"`` by :func:`lookup`): storage failure is never coerced
  into proven absence.
- Identity reservation (:func:`reserve`) and submission intent (:func:`mark_submitted`)
  run inside explicit ``BEGIN IMMEDIATE`` transactions under ``PRAGMA journal_mode=WAL``
  and ``PRAGMA synchronous=FULL`` so correlation and operational authority are durably
  persisted BEFORE first submission and an existing ``operation_id`` is never overwritten
  or silently rebound to a different authority.
- Additive schema evolution preserves compatibility with legacy 5-column rows; legacy
  rows without a bound authority are never silently inferred on submission.
- Explicit window-bounded retention (no ``UUIDv7``/watermark in 0.3.0), conservative
  DO-03 accounting of possibly-active states, SQLite ``>= 3.51.3`` version inspection,
  and minimum WAL/contention/latency/disk observability are provided in-module.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal

from acessilia_core.logger import logger
from acessilia_sdk.toolbox.operation import authority_ids_match, normalize_authority_id
from backend.config.settings import settings
from backend.services.sqlite_runtime import inspect_sqlite_runtime

#: A journal row is only useful while its job can still resume. After the
#: longest cache retention (7 days) it cannot be, so the sweep may drop it.
EXPIRY_SECONDS = 7 * 24 * 60 * 60

#: Ratified SQLite WAL baseline parameters (single-host pilot, #639).
BUSY_TIMEOUT_SECONDS = 5.0
JOURNAL_SIZE_LIMIT_BYTES = 64 * 1024 * 1024  # 64 MiB
MMAP_SIZE_BYTES = 0
SYNCHRONOUS_MODE: Literal["FULL", "NORMAL"] = "FULL"

#: Ratified upstream SQLite floor including the WAL-reset corruption fix.
MIN_SQLITE_VERSION: tuple[int, int, int] = (3, 51, 3)

LookupStatus = Literal["found", "absent", "unknown"]

#: Conservative DO-03 state taxonomy: lease/timeout/cancel-request never proves
#: physical termination until a confirmed terminal state is recorded.
TERMINAL_STATES: frozenset[str] = frozenset({"finished", "cancelled", "failed"})
UNCERTAIN_STATES: frozenset[str] = frozenset(
    {"submitted", "started", "unresolved", "cancel_requested"}
)
POSSIBLY_ACTIVE_STATES: frozenset[str] = frozenset({"reserved"}) | UNCERTAIN_STATES

_MIGRATED: set[tuple[str, int, int]] = set()
_MIGRATION_LOCK = threading.Lock()

_ADDITIVE_COLUMNS: tuple[tuple[str, str], ...] = (
    ("authority", "TEXT"),
    ("capability", "TEXT"),
    ("request_fingerprint", "TEXT"),
    ("created_at", "REAL"),
    ("submitted_at", "REAL"),
    ("attempt_count", "INTEGER NOT NULL DEFAULT 0"),
    ("last_attempt_id", "TEXT"),
    # Old rows predate profile tracking: protect them from silent downgrade.
    ("verify_authority", "INTEGER NOT NULL DEFAULT 1"),
)

_LEGACY_SELECT_COLUMNS = (
    "task_id, slot, operation_id, state, updated_at, "
    "NULL, NULL, NULL, NULL, NULL, 0, NULL, 1"
)

_SELECT_COLUMNS = (
    "task_id, slot, operation_id, state, updated_at, "
    "authority, capability, request_fingerprint, "
    "created_at, submitted_at, attempt_count, last_attempt_id, verify_authority"
)


class OperationJournalError(RuntimeError):
    """Base error for durable operation journal failures."""


class OperationJournalUnavailableError(OperationJournalError):
    """SQLite storage could not be read or committed; state is UNKNOWN, never absent."""


class OperationAuthorityMismatchError(OperationJournalError):
    """Attempted to reuse or submit an operation against a different or unknown authority."""


class OperationCorrelationConflictError(OperationJournalError):
    """Attempted to overwrite an immutable operation_id or bind a conflicting request."""


class SqliteVersionUnsupportedError(OperationJournalError):
    """Effective loaded SQLite library is below the ratified minimum version."""


@dataclass(frozen=True)
class JournalRetentionPolicy:
    """Explicit Core journal retention windows (window-bounded; no UUIDv7/watermark).

    Core stores operational correlation and states only; Toolbox owns result
    payloads, deduplication tombstones, and live operational artifacts.
    """

    terminal_retention_seconds: float = EXPIRY_SECONDS
    unresolved_retention_seconds: float = EXPIRY_SECONDS


DEFAULT_RETENTION_POLICY = JournalRetentionPolicy()


@dataclass(frozen=True)
class RetentionSweepResult:
    """Outcome of a policy-driven retention sweep distinguishing state classes."""

    terminal_removed: int
    unresolved_removed: int

    @property
    def total_removed(self) -> int:
        return self.terminal_removed + self.unresolved_removed


@dataclass(frozen=True)
class JournalEntry:
    """One durable Core-to-Toolbox operation correlation record."""

    task_id: str
    slot: str
    operation_id: str
    state: str
    updated_at: float
    authority: str | None = None
    capability: str | None = None
    request_fingerprint: str | None = None
    created_at: float | None = None
    submitted_at: float | None = None
    attempt_count: int = 0
    last_attempt_id: str | None = None
    verify_authority: bool = True


@dataclass(frozen=True)
class JournalLookup:
    """Explicit three-state lookup result separating proven absence from unknown state."""

    status: LookupStatus
    entry: JournalEntry | None = None
    error: str | None = None

    @property
    def is_found(self) -> bool:
        return self.status == "found" and self.entry is not None

    @property
    def is_proven_absent(self) -> bool:
        return self.status == "absent"

    @property
    def is_unknown(self) -> bool:
        return self.status == "unknown"


@dataclass(frozen=True)
class JournalReservation:
    """Result of an atomic pre-submission reservation."""

    entry: JournalEntry
    created: bool


class _JournalMetrics:
    """Minimal thread-safe observability counters for the SQLite WAL journal."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self.write_transactions_total = 0
            self.read_queries_total = 0
            self.write_latency_ms_total = 0.0
            self.write_latency_ms_max = 0.0
            self.write_latency_ms_last = 0.0
            self.lock_contention_total = 0
            self.storage_errors_total = 0
            self.authority_mismatch_total = 0
            self.correlation_conflict_total = 0
            self.wal_checkpoint_runs = 0
            self.wal_checkpoint_stalls = 0
            self.wal_checkpoint_last_busy = 0
            self.wal_checkpoint_last_log = 0
            self.wal_checkpoint_last_checkpointed = 0

    def record_write(self, duration_ms: float) -> None:
        with self._lock:
            self.write_transactions_total += 1
            self.write_latency_ms_total += duration_ms
            self.write_latency_ms_last = duration_ms
            if duration_ms > self.write_latency_ms_max:
                self.write_latency_ms_max = duration_ms

    def record_read(self) -> None:
        with self._lock:
            self.read_queries_total += 1

    def record_storage_error(self, exc: BaseException) -> None:
        message = str(exc).lower()
        is_lock = "locked" in message or "busy" in message
        with self._lock:
            self.storage_errors_total += 1
            if is_lock:
                self.lock_contention_total += 1

    def record_authority_mismatch(self) -> None:
        with self._lock:
            self.authority_mismatch_total += 1

    def record_correlation_conflict(self) -> None:
        with self._lock:
            self.correlation_conflict_total += 1

    def record_checkpoint(self, busy: int, log_frames: int, checkpointed: int) -> None:
        stalled = busy > 0 or (log_frames > 0 and checkpointed < log_frames)
        with self._lock:
            self.wal_checkpoint_runs += 1
            if stalled:
                self.wal_checkpoint_stalls += 1
            self.wal_checkpoint_last_busy = busy
            self.wal_checkpoint_last_log = log_frames
            self.wal_checkpoint_last_checkpointed = checkpointed

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "write_transactions_total": self.write_transactions_total,
                "read_queries_total": self.read_queries_total,
                "write_latency_ms_total": round(self.write_latency_ms_total, 3),
                "write_latency_ms_max": round(self.write_latency_ms_max, 3),
                "write_latency_ms_last": round(self.write_latency_ms_last, 3),
                "lock_contention_total": self.lock_contention_total,
                "storage_errors_total": self.storage_errors_total,
                "authority_mismatch_total": self.authority_mismatch_total,
                "correlation_conflict_total": self.correlation_conflict_total,
                "wal_checkpoint_runs": self.wal_checkpoint_runs,
                "wal_checkpoint_stalls": self.wal_checkpoint_stalls,
                "wal_checkpoint_last_busy": self.wal_checkpoint_last_busy,
                "wal_checkpoint_last_log": self.wal_checkpoint_last_log,
                "wal_checkpoint_last_checkpointed": self.wal_checkpoint_last_checkpointed,
            }


_METRICS = _JournalMetrics()


def check_sqlite_version(
    *,
    min_version: tuple[int, int, int] = MIN_SQLITE_VERSION,
    enforce: bool = True,
) -> tuple[bool, str]:
    """Inspect the effective loaded SQLite library against the ratified version floor."""
    try:
        runtime = inspect_sqlite_runtime()
    except sqlite3.Error as exc:
        _METRICS.record_storage_error(exc)
        raise OperationJournalUnavailableError(
            f"Could not inspect the effective SQLite runtime: {exc}"
        ) from exc
    effective = min(runtime.module_version, runtime.engine_version)
    version_str = runtime.version
    ok = effective >= min_version
    if not ok and enforce:
        expected = ".".join(str(part) for part in min_version)
        raise SqliteVersionUnsupportedError(
            f"Loaded SQLite {version_str} is below the ratified minimum {expected} "
            f"(missing upstream WAL-reset corruption fix); source_id={runtime.source_id!r}"
        )
    return ok, version_str


def _row_to_entry(row: tuple[Any, ...]) -> JournalEntry:
    return JournalEntry(
        task_id=str(row[0]),
        slot=str(row[1]),
        operation_id=str(row[2]),
        state=str(row[3]),
        updated_at=float(row[4]),
        authority=str(row[5]) if row[5] is not None else None,
        capability=str(row[6]) if row[6] is not None else None,
        request_fingerprint=str(row[7]) if row[7] is not None else None,
        created_at=float(row[8]) if row[8] is not None else None,
        submitted_at=float(row[9]) if row[9] is not None else None,
        attempt_count=int(row[10]) if row[10] is not None else 0,
        last_attempt_id=str(row[11]) if row[11] is not None else None,
        verify_authority=bool(row[12]),
    )


def _db_identity() -> tuple[str, int, int] | None:
    try:
        st = os.stat(settings.db_path)
    except OSError:
        return None
    return (str(settings.db_path), st.st_dev, st.st_ino)


def _apply_connection_pragmas(
    connection: sqlite3.Connection, *, write: bool
) -> None:
    connection.execute(f"PRAGMA busy_timeout={int(BUSY_TIMEOUT_SECONDS * 1000)}")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute(f"PRAGMA mmap_size={MMAP_SIZE_BYTES}")
    if write:
        connection.execute(f"PRAGMA synchronous={SYNCHRONOUS_MODE}")
        connection.execute(f"PRAGMA journal_size_limit={JOURNAL_SIZE_LIMIT_BYTES}")


def _ensure_schema(connection: sqlite3.Connection) -> None:
    ident = _db_identity()
    if ident is not None and ident in _MIGRATED:
        return
    with _MIGRATION_LOCK:
        ident = _db_identity()
        if ident is not None and ident in _MIGRATED:
            return
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute(f"PRAGMA synchronous={SYNCHRONOUS_MODE}")
        connection.execute("BEGIN IMMEDIATE")
        try:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS operation_journal (
                       task_id TEXT NOT NULL,
                       slot TEXT NOT NULL,
                       operation_id TEXT NOT NULL,
                       state TEXT NOT NULL,
                       updated_at REAL NOT NULL,
                       authority TEXT,
                       capability TEXT,
                       request_fingerprint TEXT,
                       created_at REAL,
                       submitted_at REAL,
                       attempt_count INTEGER NOT NULL DEFAULT 0,
                       last_attempt_id TEXT,
                       PRIMARY KEY (task_id, slot)
                   )"""
            )
            columns = {
                row[1]
                for row in connection.execute("PRAGMA table_info(operation_journal)")
            }
            for name, definition in _ADDITIVE_COLUMNS:
                if name in columns:
                    continue
                try:
                    connection.execute(
                        f"ALTER TABLE operation_journal ADD COLUMN {name} {definition}"
                    )
                except sqlite3.OperationalError as exc:
                    if "duplicate column" not in str(exc).lower():
                        raise
            connection.execute("COMMIT")
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        ident = _db_identity()
        if ident is not None:
            _MIGRATED.add(ident)


def _rollback_quietly(connection: sqlite3.Connection) -> None:
    if connection.in_transaction:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.Error:
            pass


@contextmanager
def _connection(*, write: bool = False) -> Iterator[sqlite3.Connection]:
    """Open a managed SQLite connection that always closes and enforces durability."""
    started = time.perf_counter()
    if write:
        check_sqlite_version(enforce=True)
    try:
        if write:
            settings.data_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            settings.db_path,
            timeout=BUSY_TIMEOUT_SECONDS,
            isolation_level=None,
        )
    except (sqlite3.Error, OSError) as exc:
        _METRICS.record_storage_error(exc)
        raise OperationJournalUnavailableError(
            f"Operation journal could not connect to {settings.db_path}: {exc}"
        ) from exc

    try:
        _apply_connection_pragmas(conn, write=write)
        if write:
            _ensure_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            if write and conn.in_transaction:
                conn.execute("COMMIT")
                _METRICS.record_write((time.perf_counter() - started) * 1000.0)
            elif not write:
                _METRICS.record_read()
        except OperationJournalError:
            _rollback_quietly(conn)
            raise
        except (sqlite3.Error, OSError) as exc:
            _rollback_quietly(conn)
            _METRICS.record_storage_error(exc)
            logger.warning("Operation journal SQLite failure: {}", exc)
            raise OperationJournalUnavailableError(
                f"Operation journal SQLite operation failed: {exc}"
            ) from exc
        except BaseException:
            _rollback_quietly(conn)
            raise
    except OperationJournalError:
        raise
    except (sqlite3.Error, OSError) as exc:
        _METRICS.record_storage_error(exc)
        logger.warning("Operation journal initialization failure: {}", exc)
        raise OperationJournalUnavailableError(
            f"Operation journal initialization failed: {exc}"
        ) from exc
    finally:
        conn.close()


@contextmanager
def read_transaction() -> Iterator[sqlite3.Connection]:
    """One consistent read of ``history.db``; a file that is gone is unknown state."""
    if _db_identity() is None:
        raise OperationJournalUnavailableError("operation journal store is not readable")
    with _connection(write=False) as conn:
        conn.execute("BEGIN")
        try:
            yield conn
        finally:
            _rollback_quietly(conn)


def _readonly_select_columns(connection: sqlite3.Connection) -> str | None:
    columns = {
        row[1]
        for row in connection.execute("PRAGMA table_info(operation_journal)")
    }
    if not columns:
        return None
    if "authority" not in columns:
        return _LEGACY_SELECT_COLUMNS
    if "verify_authority" not in columns:
        return _SELECT_COLUMNS.rsplit(", ", 1)[0] + ", 1"
    return _SELECT_COLUMNS


def _fetch_entry_readonly(
    connection: sqlite3.Connection, task_id: str, slot: str
) -> JournalEntry | None:
    """Read an entry without issuing DDL (safe on read-only DBs and legacy 5-col schemas)."""
    select_cols = _readonly_select_columns(connection)
    if select_cols is None:
        return None
    row = connection.execute(
        f"SELECT {select_cols} FROM operation_journal WHERE task_id=? AND slot=?",
        (task_id, slot),
    ).fetchone()
    return _row_to_entry(row) if row is not None else None


def _fetch_entry(
    connection: sqlite3.Connection, task_id: str, slot: str
) -> JournalEntry | None:
    row = connection.execute(
        f"SELECT {_SELECT_COLUMNS} FROM operation_journal WHERE task_id=? AND slot=?",
        (task_id, slot),
    ).fetchone()
    return _row_to_entry(row) if row is not None else None


def _normalize_binding_authority(
    authority: str | None,
    existing: JournalEntry | None,
    verify_authority: bool | None = None,
) -> str | None:
    """Normalize against the persisted profile, including an explicit upgrade."""
    verified = (
        existing.verify_authority or bool(verify_authority)
        if existing is not None else verify_authority is not False
    )
    return normalize_authority_id(authority, verified=verified)


def _validate_binding(
    existing: JournalEntry,
    *,
    authority: str | None,
    request_fingerprint: str | None,
) -> None:
    if (
        existing.authority is not None
        and authority is not None
        and existing.authority != authority
        and (not existing.verify_authority or not authority_ids_match(existing.authority, authority))
    ):
        _METRICS.record_authority_mismatch()
        raise OperationAuthorityMismatchError(
            f"task {existing.task_id} slot {existing.slot} operation "
            f"{existing.operation_id} is bound to authority {existing.authority!r}, "
            f"refusing switch to {authority!r}"
        )
    if (
        existing.request_fingerprint is not None
        and request_fingerprint is not None
        and existing.request_fingerprint != request_fingerprint
    ):
        _METRICS.record_correlation_conflict()
        raise OperationCorrelationConflictError(
            f"task {existing.task_id} slot {existing.slot} operation "
            f"{existing.operation_id} is bound to fingerprint "
            f"{existing.request_fingerprint!r}, refusing conflicting "
            f"{request_fingerprint!r}"
        )


def lookup(task_id: str, slot: str, *, store_required: bool = False) -> JournalLookup:
    """Inspect ``(task_id, slot)`` distinguishing found, proven absent, and unknown.

    A missing store file is ``absent`` by default (legacy callers). With
    ``store_required=True`` a missing file or journal table is ``unknown``: a lost store proves nothing about
    earlier admissions, so it cannot authorize a new identity (#639 SDK-01).
    """
    try:
        os.stat(settings.db_path)
    except FileNotFoundError as exc:
        if store_required:
            _METRICS.record_storage_error(exc)
            return JournalLookup(status="unknown", entry=None, error=f"journal store missing: {exc}")
        return JournalLookup(status="absent", entry=None, error=None)
    except OSError as exc:
        _METRICS.record_storage_error(exc)
        return JournalLookup(status="unknown", entry=None, error=str(exc))

    try:
        with _connection(write=False) as conn:
            if store_required and _readonly_select_columns(conn) is None:
                # A file without the journal table (e.g. recreated empty by the
                # history store after a loss) cannot prove an operation never existed.
                return JournalLookup(
                    status="unknown", entry=None, error="journal table missing from store"
                )
            entry = _fetch_entry_readonly(conn, task_id, slot)
    except OperationJournalUnavailableError as exc:
        return JournalLookup(status="unknown", entry=None, error=str(exc))
    if entry is None:
        return JournalLookup(status="absent", entry=None, error=None)
    return JournalLookup(status="found", entry=entry, error=None)


def operation_id(task_id: str, slot: str) -> str | None:
    """Return the persisted operation id, ``None`` ONLY on proven absence.

    Raises:
        OperationJournalUnavailableError: Storage could not be read; state is
            unknown and callers must not mint a replacement id.
    """
    result = lookup(task_id, slot)
    if result.is_unknown:
        raise OperationJournalUnavailableError(
            f"Operation journal unavailable for task {task_id} slot {slot}: {result.error}"
        )
    return result.entry.operation_id if result.entry is not None else None


def list_task_entries(task_id: str) -> list[JournalEntry]:
    """Return all persisted journal rows for ``task_id``, failing closed on storage errors."""
    try:
        os.stat(settings.db_path)
    except FileNotFoundError:
        return []
    except OSError as exc:
        _METRICS.record_storage_error(exc)
        raise OperationJournalUnavailableError(
            f"Operation journal unavailable for task {task_id}: {exc}"
        ) from exc

    with _connection(write=False) as conn:
        select_cols = _readonly_select_columns(conn)
        if select_cols is None:
            return []
        rows = conn.execute(
            f"SELECT {select_cols} FROM operation_journal WHERE task_id=?",
            (task_id,),
        ).fetchall()
    return [_row_to_entry(row) for row in rows]


def has_unresolved_operations(task_id: str) -> bool:
    """Whether ``task_id`` has any persisted operation in a non-terminal uncertain state."""
    return any(entry.state in UNCERTAIN_STATES for entry in list_task_entries(task_id))


def _require_never_sent(
    connection: sqlite3.Connection, proof: Callable[[sqlite3.Connection], None] | None
) -> None:
    """A recovery reserves a missing row only when ``proof`` holds in this transaction."""
    if proof is None:
        raise OperationCorrelationConflictError("Automatic recovery requires an existing correlation")
    proof(connection)


def reserve(
    task_id: str,
    slot: str,
    *,
    authority: str | None = None,
    capability: str | None = None,
    request_fingerprint: str | None = None,
    candidate_operation_id: str | None = None,
    verify_authority: bool | None = None,
    allow_create: bool = True,
    absence_proof: Callable[[sqlite3.Connection], None] | None = None,
) -> JournalReservation:
    """Atomically recover or durably reserve an operation identity BEFORE 1st submission.

    Core callers pass an explicit verification profile. ``None`` preserves an
    existing profile; new direct reservations default to protected verification.
    An admitted profile is never silently downgraded or upgraded.
    ``allow_create=False`` requires an existing correlation, atomically: a
    restart cannot turn an expired/missing row into permission for a new ID.
    ``absence_proof`` is the exception: called in this transaction when the row
    is missing, it raises unless that proves that nothing was ever sent.

    Runs inside ``BEGIN IMMEDIATE``:
    - Existing row -> returns the original ``operation_id`` without overwriting it,
      enforcing authority and fingerprint bindings.
    - Proven absent -> inserts a new durable row in state ``reserved`` and commits
      before returning.
    - Any SQLite/OS failure -> rolls back and raises :class:`OperationJournalUnavailableError`
      so submission cannot proceed without durable correlation.
    """
    now = time.time()
    with _connection(write=True) as conn:
        existing = _fetch_entry(conn, task_id, slot)
        norm_authority = _normalize_binding_authority(authority, existing, verify_authority)
        if existing is not None:
            _validate_binding(
                existing,
                authority=norm_authority,
                request_fingerprint=request_fingerprint,
            )
            if verify_authority and not existing.verify_authority:
                if existing.state != "reserved" or existing.submitted_at is not None:
                    raise OperationAuthorityMismatchError(
                        "An admitted legacy operation requires explicit reconciliation before profile upgrade"
                    )
                conn.execute(
                    "UPDATE operation_journal SET verify_authority=1 WHERE task_id=? AND slot=?",
                    (task_id, slot),
                )
                existing = _fetch_entry(conn, task_id, slot) or existing
            # Only bind authority onto a still-unsubmitted reservation; never guess
            # authority for a legacy row that may already have been submitted elsewhere.
            if (
                existing.authority is None
                and norm_authority is not None
                and existing.state == "reserved"
            ):
                conn.execute(
                    "UPDATE operation_journal SET authority=?, updated_at=? "
                    "WHERE task_id=? AND slot=?",
                    (norm_authority, now, task_id, slot),
                )
                existing = _fetch_entry(conn, task_id, slot) or existing
            return JournalReservation(entry=existing, created=False)

        if not allow_create:
            _require_never_sent(conn, absence_proof)
        profile = verify_authority is not False
        op_id = candidate_operation_id or uuid.uuid4().hex
        conn.execute(
            """INSERT INTO operation_journal (
                   task_id, slot, operation_id, state, updated_at,
                   authority, capability, request_fingerprint,
                   created_at, submitted_at, attempt_count, last_attempt_id, verify_authority
               ) VALUES (?, ?, ?, 'reserved', ?, ?, ?, ?, ?, NULL, 0, NULL, ?)""",
            (
                task_id,
                slot,
                op_id,
                now,
                norm_authority,
                capability,
                request_fingerprint,
                now,
                int(profile),
            ),
        )
        entry = _fetch_entry(conn, task_id, slot)
        assert entry is not None
        return JournalReservation(entry=entry, created=True)


def mark_submitted(
    task_id: str,
    slot: str,
    operation_id: str,
    *,
    attempt_id: str | None = None,
    authority: str | None = None,
    window_proof: Callable[[sqlite3.Connection], None] | None = None,
) -> JournalEntry:
    """Persist submission intent & authority binding BEFORE placing bytes on the wire.

    ``window_proof`` is called in this transaction and raises when the recovery
    window that allowed the submission has ended.

    Refuses:
    - Unreserved or mismatched ``operation_id`` (:class:`OperationCorrelationConflictError`).
    - Cross-authority switches (:class:`OperationAuthorityMismatchError`).
    - Legacy rows with unknown authority or submissions without an authority
      (:class:`OperationAuthorityMismatchError`).
    - Re-submitting an already cancelled operation (:class:`OperationCorrelationConflictError`).
    """
    now = time.time()
    with _connection(write=True) as conn:
        existing = _fetch_entry(conn, task_id, slot)
        if existing is None or existing.operation_id != operation_id:
            _METRICS.record_correlation_conflict()
            raise OperationCorrelationConflictError(
                f"Cannot submit unreserved operation {operation_id!r} for task "
                f"{task_id} slot {slot}"
            )
        if window_proof is not None:
            window_proof(conn)
        if existing.state == "cancelled":
            _METRICS.record_correlation_conflict()
            raise OperationCorrelationConflictError(
                f"Refusing to resubmit terminally cancelled operation {operation_id!r} "
                f"for task {task_id} slot {slot}"
            )
        norm_authority = _normalize_binding_authority(authority, existing)
        _validate_binding(
            existing,
            authority=norm_authority,
            request_fingerprint=None,
        )
        effective_authority = existing.authority
        if effective_authority is None:
            if norm_authority is not None and existing.state == "reserved":
                effective_authority = norm_authority
            else:
                _METRICS.record_authority_mismatch()
                raise OperationAuthorityMismatchError(
                    f"Operation {operation_id!r} (state={existing.state!r}) has no "
                    f"bound authority; refusing silent submission to {norm_authority!r}"
                )
        next_state = (
            "submitted" if existing.state in {"reserved", "started"} else existing.state
        )
        submitted_at = existing.submitted_at if existing.submitted_at is not None else now
        next_attempt_count = existing.attempt_count + 1
        conn.execute(
            """UPDATE operation_journal
               SET state=?, updated_at=?, authority=?, submitted_at=?,
                   attempt_count=?, last_attempt_id=?
               WHERE task_id=? AND slot=? AND operation_id=?""",
            (
                next_state,
                now,
                effective_authority,
                submitted_at,
                next_attempt_count,
                attempt_id or existing.last_attempt_id,
                task_id,
                slot,
                operation_id,
            ),
        )
        updated = _fetch_entry(conn, task_id, slot)
        assert updated is not None
        return updated


def record(
    task_id: str,
    slot: str,
    operation_id: str,
    state: str = "started",
    *,
    authority: str | None = None,
    capability: str | None = None,
    request_fingerprint: str | None = None,
) -> JournalEntry:
    """Durably record an operation id without ever overwriting an existing distinct id."""
    now = time.time()
    with _connection(write=True) as conn:
        existing = _fetch_entry(conn, task_id, slot)
        norm_authority = _normalize_binding_authority(authority, existing)
        if existing is not None:
            if existing.operation_id != operation_id:
                _METRICS.record_correlation_conflict()
                raise OperationCorrelationConflictError(
                    f"Refusing to overwrite operation_id {existing.operation_id!r} "
                    f"with {operation_id!r} for task {task_id} slot {slot}"
                )
            _validate_binding(
                existing,
                authority=norm_authority,
                request_fingerprint=request_fingerprint,
            )
            eff_auth = (
                existing.authority
                if existing.authority is not None
                else (norm_authority if existing.state == "reserved" else None)
            )
            conn.execute(
                """UPDATE operation_journal
                   SET state=?, updated_at=?, authority=COALESCE(authority, ?),
                       capability=COALESCE(capability, ?),
                       request_fingerprint=COALESCE(request_fingerprint, ?)
                   WHERE task_id=? AND slot=? AND operation_id=?""",
                (
                    state,
                    now,
                    eff_auth,
                    capability,
                    request_fingerprint,
                    task_id,
                    slot,
                    operation_id,
                ),
            )
            updated = _fetch_entry(conn, task_id, slot)
            assert updated is not None
            return updated

        conn.execute(
            """INSERT INTO operation_journal (
                   task_id, slot, operation_id, state, updated_at,
                   authority, capability, request_fingerprint,
                   created_at, submitted_at, attempt_count, last_attempt_id
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0, NULL)""",
            (
                task_id,
                slot,
                operation_id,
                state,
                now,
                norm_authority,
                capability,
                request_fingerprint,
                now,
            ),
        )
        created = _fetch_entry(conn, task_id, slot)
        assert created is not None
        return created


def set_state(task_id: str, operation_id: str, state: str) -> bool:
    """Update the state of an operation, failing closed on SQLite errors."""
    with _connection(write=True) as conn:
        cursor = conn.execute(
            """UPDATE operation_journal SET state=?, updated_at=?
               WHERE task_id=? AND operation_id=?
                 AND (state NOT IN ('finished', 'cancelled', 'failed') OR state=?)""",
            (state, time.time(), task_id, operation_id, state),
        )
        return cursor.rowcount > 0


def forget(task_id: str) -> int:
    """Drop every row of a job that reached a terminal state; fails closed on error."""
    with _connection(write=True) as conn:
        cursor = conn.execute(
            "DELETE FROM operation_journal WHERE task_id=?", (task_id,)
        )
        return max(0, cursor.rowcount)


def _delete_expired_for_states(
    conn: sqlite3.Connection,
    *,
    states: Collection[str],
    cutoff: float,
    protected_task_ids: Collection[str],
) -> int:
    if not states:
        return 0
    state_list = sorted(states)
    state_placeholders = ",".join("?" for _ in state_list)
    params: list[Any] = [cutoff, *state_list]
    sql = (
        f"DELETE FROM operation_journal "
        f"WHERE updated_at < ? AND state IN ({state_placeholders})"
    )
    protected = sorted(set(protected_task_ids))
    if protected:
        task_placeholders = ",".join("?" for _ in protected)
        sql += f" AND task_id NOT IN ({task_placeholders})"
        params.extend(protected)
    cursor = conn.execute(sql, tuple(params))
    return max(0, cursor.rowcount)


def expire_with_policy(
    policy: JournalRetentionPolicy = DEFAULT_RETENTION_POLICY,
    *,
    now: float | None = None,
    protected_task_ids: Collection[str] = (),
) -> RetentionSweepResult:
    """Sweep expired rows distinguishing terminal records from unresolved operational states.

    Rows belonging to ``protected_task_ids`` (e.g. active in-process jobs) are
    never swept. Window-bounded retention only; expired rows never authorize
    automatic replay.
    """
    current = now if now is not None else time.time()
    with _connection(write=True) as conn:
        terminal_removed = _delete_expired_for_states(
            conn,
            states=TERMINAL_STATES,
            cutoff=current - policy.terminal_retention_seconds,
            protected_task_ids=protected_task_ids,
        )
        unresolved_removed = _delete_expired_for_states(
            conn,
            states=POSSIBLY_ACTIVE_STATES,
            cutoff=current - policy.unresolved_retention_seconds,
            protected_task_ids=protected_task_ids,
        )
        # Sweep any unrecognized legacy state under the unresolved window.
        known = sorted(TERMINAL_STATES | POSSIBLY_ACTIVE_STATES)
        known_placeholders = ",".join("?" for _ in known)
        extra_params: list[Any] = [current - policy.unresolved_retention_seconds, *known]
        extra_sql = (
            f"DELETE FROM operation_journal "
            f"WHERE updated_at < ? AND state NOT IN ({known_placeholders})"
        )
        protected = sorted(set(protected_task_ids))
        if protected:
            task_placeholders = ",".join("?" for _ in protected)
            extra_sql += f" AND task_id NOT IN ({task_placeholders})"
            extra_params.extend(protected)
        extra_removed = max(0, conn.execute(extra_sql, tuple(extra_params)).rowcount)
    return RetentionSweepResult(
        terminal_removed=terminal_removed,
        unresolved_removed=unresolved_removed + extra_removed,
    )


def expire(
    max_age_seconds: float = EXPIRY_SECONDS,
    now: float | None = None,
    *,
    protected_task_ids: Collection[str] = (),
) -> int:
    """Remove rows untouched for longer than ``max_age_seconds``; fails closed on error."""
    policy = JournalRetentionPolicy(
        terminal_retention_seconds=max_age_seconds,
        unresolved_retention_seconds=max_age_seconds,
    )
    return expire_with_policy(
        policy, now=now, protected_task_ids=protected_task_ids
    ).total_removed


def checkpoint_wal(
    mode: Literal["PASSIVE", "TRUNCATE"] = "PASSIVE",
) -> dict[str, int]:
    """Run ``PRAGMA wal_checkpoint`` and record progress/stalls for observability."""
    if mode not in {"PASSIVE", "TRUNCATE"}:
        raise ValueError(f"Unsupported WAL checkpoint mode: {mode!r}")
    with _connection(write=False) as conn:
        row = conn.execute(f"PRAGMA wal_checkpoint({mode})").fetchone()
    busy, log_frames, checkpointed = (
        (int(row[0]), int(row[1]), int(row[2])) if row is not None else (0, 0, 0)
    )
    _METRICS.record_checkpoint(busy, log_frames, checkpointed)
    if busy > 0 or (log_frames > 0 and checkpointed < log_frames):
        logger.warning(
            "Operation journal WAL checkpoint ({}) stalled: busy={}, log={}, checkpointed={}",
            mode,
            busy,
            log_frames,
            checkpointed,
        )
    return {
        "busy": busy,
        "log_frames": log_frames,
        "checkpointed_frames": checkpointed,
    }


def _file_size(path_str: str) -> int:
    try:
        return os.stat(path_str).st_size
    except OSError:
        return 0


def _disk_headroom() -> tuple[int, int]:
    target = settings.data_dir if settings.data_dir.exists() else settings.data_dir.parent
    try:
        usage = shutil.disk_usage(target)
        return usage.free, usage.total
    except OSError:
        return 0, 0


def _state_counts() -> dict[str, int]:
    try:
        os.stat(settings.db_path)
    except OSError:
        return {}
    try:
        with _connection(write=False) as conn:
            if _readonly_select_columns(conn) is None:
                return {}
            rows = conn.execute(
                "SELECT state, COUNT(*) FROM operation_journal GROUP BY state"
            ).fetchall()
        return {str(row[0]): int(row[1]) for row in rows}
    except OperationJournalUnavailableError:
        return {}


def observability_snapshot(*, include_db_counts: bool = True) -> dict[str, Any]:
    """Minimal operational observability snapshot for the SQLite WAL journal."""
    sqlite_ok, sqlite_ver = check_sqlite_version(enforce=False)
    db_path_str = str(settings.db_path)
    disk_free, disk_total = _disk_headroom()
    counts = _state_counts() if include_db_counts else {}
    possibly_active = sum(
        count for state, count in counts.items() if state in POSSIBLY_ACTIVE_STATES
    )
    unresolved = sum(
        count for state, count in counts.items() if state in UNCERTAIN_STATES
    )
    snapshot = _METRICS.snapshot()
    snapshot.update(
        {
            "sqlite_version": sqlite_ver,
            "sqlite_version_ok": sqlite_ok,
            "sqlite_source_id": inspect_sqlite_runtime().source_id,
            "min_sqlite_version": ".".join(str(part) for part in MIN_SQLITE_VERSION),
            "db_size_bytes": _file_size(db_path_str),
            "wal_size_bytes": _file_size(f"{db_path_str}-wal"),
            "shm_size_bytes": _file_size(f"{db_path_str}-shm"),
            "disk_free_bytes": disk_free,
            "disk_total_bytes": disk_total,
            "rows_by_state": counts,
            "possibly_active_total": possibly_active,
            "unresolved_total": unresolved,
        }
    )
    return snapshot


def reset_migration_cache() -> None:
    """Clear the per-path migration cache (for tests/benchmarks)."""
    with _MIGRATION_LOCK:
        _MIGRATED.clear()


def reset_observability_metrics() -> None:
    """Reset in-process journal observability counters (for tests)."""
    _METRICS.reset()


__all__ = [
    "BUSY_TIMEOUT_SECONDS",
    "DEFAULT_RETENTION_POLICY",
    "EXPIRY_SECONDS",
    "JOURNAL_SIZE_LIMIT_BYTES",
    "MIN_SQLITE_VERSION",
    "MMAP_SIZE_BYTES",
    "POSSIBLY_ACTIVE_STATES",
    "SYNCHRONOUS_MODE",
    "TERMINAL_STATES",
    "UNCERTAIN_STATES",
    "JournalEntry",
    "JournalLookup",
    "JournalReservation",
    "JournalRetentionPolicy",
    "LookupStatus",
    "OperationAuthorityMismatchError",
    "OperationCorrelationConflictError",
    "OperationJournalError",
    "OperationJournalUnavailableError",
    "RetentionSweepResult",
    "SqliteVersionUnsupportedError",
    "check_sqlite_version",
    "checkpoint_wal",
    "expire",
    "expire_with_policy",
    "forget",
    "has_unresolved_operations",
    "list_task_entries",
    "lookup",
    "mark_submitted",
    "observability_snapshot",
    "operation_id",
    "record",
    "reserve",
    "reset_migration_cache",
    "reset_observability_metrics",
    "set_state",
]
