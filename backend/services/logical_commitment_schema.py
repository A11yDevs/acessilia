"""Tables of the pilot logical aggregate on ``history.db`` (#640 PL-02).

The guarantees that must hold for any writer are in the schema itself:

- decisions, effects, progress, job pointers and the lineage's identity,
  profile and window refuse ``UPDATE``;
- nothing of a lineage can be deleted before it is retired, and only the
  expiry collection retires one;
- a retired lineage's row is its marker, and stays while a job points at it.

:func:`refuse_incompatible` reads before any write. It covers the whole store,
not one job: an unknown profile, version or schema anywhere refuses it all (S3).
"""

from __future__ import annotations

import sqlite3

from acessilia_core.planning.commitment import (
    PILOT_PROFILE,
    PILOT_PROFILE_VERSION,
    CommitmentProfileError,
)

#: Layout of these tables; not the profile's version. ``1`` was never recorded:
#: it is the unversioned layout keyed by job, which no flow wrote.
SCHEMA_VERSION = 2

_UNVERSIONED_TABLES = (
    "logical_conflict", "logical_progress", "logical_effect", "logical_decision", "logical_aggregate",
)

_FACETS = ("logical_decision", "logical_effect", "logical_progress")

_TABLES = (
    "CREATE TABLE IF NOT EXISTS logical_schema (version INTEGER NOT NULL)",
    """CREATE TABLE IF NOT EXISTS logical_lineage (
           lineage_id TEXT PRIMARY KEY,
           document_sha256 TEXT,
           access_scope TEXT NOT NULL,
           profile TEXT NOT NULL,
           profile_version INTEGER NOT NULL,
           revision INTEGER NOT NULL CHECK (revision >= 0),
           enrolled_at REAL NOT NULL,
           expires_at REAL NOT NULL,
           retired_at REAL
       )""",
    """CREATE TABLE IF NOT EXISTS logical_job (
           task_id TEXT PRIMARY KEY,
           lineage_id TEXT NOT NULL REFERENCES logical_lineage (lineage_id),
           source_task_id TEXT,
           enrolled_at REAL NOT NULL
       )""",
    "CREATE INDEX IF NOT EXISTS logical_job_lineage ON logical_job (lineage_id)",
    """CREATE TABLE IF NOT EXISTS logical_decision (
           lineage_id TEXT NOT NULL REFERENCES logical_lineage (lineage_id),
           consumption_id TEXT NOT NULL,
           semantic_key TEXT NOT NULL,
           evidence_json TEXT NOT NULL,
           decision_json TEXT NOT NULL,
           committed_revision INTEGER NOT NULL,
           committed_at REAL NOT NULL,
           PRIMARY KEY (lineage_id, consumption_id),
           UNIQUE (lineage_id, semantic_key)
       )""",
    *(
        f"""CREATE TABLE IF NOT EXISTS logical_{facet} (
               lineage_id TEXT NOT NULL,
               consumption_id TEXT NOT NULL,
               {facet}_json TEXT NOT NULL,
               PRIMARY KEY (lineage_id, consumption_id),
               FOREIGN KEY (lineage_id, consumption_id)
                   REFERENCES logical_decision (lineage_id, consumption_id)
           )"""
        for facet in ("effect", "progress")
    ),
    """CREATE TABLE IF NOT EXISTS logical_conflict (
           id INTEGER PRIMARY KEY AUTOINCREMENT,
           lineage_id TEXT NOT NULL REFERENCES logical_lineage (lineage_id),
           consumption_id TEXT NOT NULL,
           semantic_key TEXT NOT NULL,
           evidence_json TEXT NOT NULL,
           recorded_at REAL NOT NULL
       )""",
)

_TRIGGERS = (
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_immutable BEFORE UPDATE ON {table}
            BEGIN SELECT RAISE(ABORT, 'committed logical records are immutable'); END"""
        for table in (*_FACETS, "logical_job")
    ),
    """CREATE TRIGGER IF NOT EXISTS logical_lineage_immutable
       BEFORE UPDATE OF lineage_id, access_scope, profile, profile_version, enrolled_at, expires_at
       ON logical_lineage
       BEGIN SELECT RAISE(ABORT, 'a lineage identity, profile and window are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS logical_lineage_retired_immutable
       BEFORE UPDATE ON logical_lineage WHEN OLD.retired_at IS NOT NULL
       BEGIN SELECT RAISE(ABORT, 'a retired lineage is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS logical_lineage_digest_immutable
       BEFORE UPDATE OF document_sha256 ON logical_lineage
       WHEN NEW.document_sha256 IS NOT NULL OR NEW.retired_at IS NULL
       BEGIN SELECT RAISE(ABORT, 'a lineage document is immutable'); END""",
    *(
        f"""CREATE TRIGGER IF NOT EXISTS {table}_retained BEFORE DELETE ON {table}
            WHEN (SELECT retired_at FROM logical_lineage WHERE lineage_id = OLD.lineage_id) IS NULL
            BEGIN SELECT RAISE(ABORT, 'logical records are retained until their lineage expires'); END"""
        for table in (*_FACETS, "logical_conflict", "logical_job")
    ),
    """CREATE TRIGGER IF NOT EXISTS logical_lineage_retained BEFORE DELETE ON logical_lineage
       WHEN OLD.retired_at IS NULL
         OR EXISTS (SELECT 1 FROM logical_job WHERE lineage_id = OLD.lineage_id)
       BEGIN SELECT RAISE(ABORT, 'a lineage marker is retained while a job points at it'); END""",
)


def _tables(connection: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'logical_%'"
        )
    }


def _is_unversioned(tables: set[str]) -> bool:
    return bool(tables) and "logical_schema" not in tables


def has_schema(connection: sqlite3.Connection) -> bool:
    return "logical_schema" in _tables(connection)


def refuse_incompatible(connection: sqlite3.Connection) -> None:
    """Refuse the store, before any write, unless all of it is of this profile."""
    tables = _tables(connection)
    if not tables:
        return
    if _is_unversioned(tables):
        for table in sorted(tables):
            if connection.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone():
                raise CommitmentProfileError(f"{table} holds rows of the unversioned logical layout")
        return
    versions = [row[0] for row in connection.execute("SELECT version FROM logical_schema")]
    if versions != [SCHEMA_VERSION]:
        raise CommitmentProfileError(f"unsupported logical schema version {versions}")
    foreign = connection.execute(
        "SELECT profile, profile_version FROM logical_lineage "
        "WHERE profile IS NOT ? OR profile_version IS NOT ? LIMIT 1",
        (PILOT_PROFILE, PILOT_PROFILE_VERSION),
    ).fetchone()
    if foreign is not None:
        raise CommitmentProfileError(f"unsupported logical profile {foreign[0]!r} version {foreign[1]!r}")


def create(connection: sqlite3.Connection) -> None:
    """Create the tables inside the caller's transaction, after the refusal."""
    refuse_incompatible(connection)
    tables = _tables(connection)
    if _is_unversioned(tables):
        for table in _UNVERSIONED_TABLES:  # proven empty above
            connection.execute(f"DROP TABLE IF EXISTS {table}")
    for statement in (*_TABLES, *_TRIGGERS):
        connection.execute(statement)
    if connection.execute("SELECT 1 FROM logical_schema").fetchone() is None:
        connection.execute("INSERT INTO logical_schema (version) VALUES (?)", (SCHEMA_VERSION,))


__all__ = ["SCHEMA_VERSION", "create", "has_schema", "refuse_incompatible"]
