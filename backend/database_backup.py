"""Back up ``history.db`` and prepare a restored one (#1068, ADR-0041).

    python -m backend.database_backup backup <new file>
    python -m backend.database_backup mark-restored

A job of the logical commitment pilot is never resumed from a backup: the backup
does not say what was sent after it. ``backup`` therefore ends the unfinished pilot
jobs **in the copy**, so restoring it needs no further step. ``mark-restored`` does
the same in the service's own database, for a copy made any other way.
See ``docs/logical-commitment-pilot.md``.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from acessilia_core.i18n import t
from backend.config.settings import settings
from backend.services.job_checkpoint import fsync_directory
from backend.services.job_store import end_restored_pilot_jobs
from backend.services.runtime_lease import runtime_lease

_TIMEOUT_SECONDS = 30


def _end_pilot_jobs(connection: sqlite3.Connection) -> int:
    return end_restored_pilot_jobs(
        connection, t("Automatic recovery suspended. Reconciliation or a new submission is required.")
    )


def _open(path: Path, mode: str) -> sqlite3.Connection:
    """Open an existing database; a missing one is an error, never a new file."""
    return sqlite3.connect(
        f"{path.resolve().as_uri()}?mode={mode}", uri=True, timeout=_TIMEOUT_SECONDS, isolation_level=None
    )


def back_up(target: Path) -> int:
    """Copy the database to ``target``, a new file; how many pilot jobs ended in the copy.

    The service may be running: SQLite's backup API copies one consistent state,
    with what is still in the WAL. The copy is one file, readable by its owner only,
    and gets its name only when it is complete. A file system without hard links
    refuses that name, and no copy is left.
    """
    descriptor, name = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)  # mode 0600
    os.close(descriptor)
    partial = Path(name)
    try:
        with closing(_open(settings.db_path, "ro")) as source, closing(_open(partial, "rw")) as copy:
            source.backup(copy)
            # The copy inherits WAL, which would keep part of it in a second file.
            copy.execute("PRAGMA journal_mode=DELETE")
            copy.execute("PRAGMA synchronous=FULL")
            ended = _end_pilot_jobs(copy)
            if copy.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise sqlite3.DatabaseError("the copy is damaged")
        with partial.open("rb") as copied:
            os.fsync(copied.fileno())
        os.link(partial, target)  # unlike a rename, never replaces a file
        fsync_directory(target.parent)
    finally:
        for suffix in ("", "-journal", "-wal", "-shm"):
            Path(f"{partial}{suffix}").unlink(missing_ok=True)
    return ended


def mark_restored() -> int:
    """End the unfinished pilot jobs of the service's database, with the service stopped."""
    with runtime_lease(), closing(_open(settings.db_path, "rw")) as connection:
        return _end_pilot_jobs(connection)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.database_backup")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("backup", help="copy the database to a new file").add_argument("target", type=Path)
    commands.add_parser("mark-restored", help="prepare a restored database, with the service stopped")
    options = parser.parse_args(arguments)
    try:
        ended = back_up(options.target) if options.command == "backup" else mark_restored()
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        print(f"Failed, nothing was written: {exc}", file=sys.stderr)
        return 1
    where = f"in {options.target}" if options.command == "backup" else f"in {settings.db_path}"
    print(f"Unfinished pilot jobs ended {where}: {ended}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
