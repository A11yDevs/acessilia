"""Inspect the stdlib SQLite engine actually loaded in this process."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SqliteRuntimeInfo:
    """Module and live SQL signals, plus the upstream source fingerprint."""

    module_version: tuple[int, ...]
    engine_version: tuple[int, ...]
    version: str
    source_id: str


def inspect_sqlite_runtime() -> SqliteRuntimeInfo:
    """Use a memory DB; never create a journal file during qualification."""
    with closing(sqlite3.connect(":memory:")) as connection:
        version, source_id = connection.execute(
            "SELECT sqlite_version(), sqlite_source_id()"
        ).fetchone()
    return SqliteRuntimeInfo(
        module_version=tuple(sqlite3.sqlite_version_info[:3]),
        engine_version=tuple(int(part) for part in version.split(".")),
        version=version,
        source_id=source_id,
    )


class SqliteBuildMismatchError(RuntimeError):
    """The deploy process is not using the image's qualified SQLite build."""


def verify_deploy_sqlite_build(runtime: SqliteRuntimeInfo) -> str | None:
    """Require the image's build manifest when configured; return loaded SHA-256.

    Normal developer hosts still use the journal's upstream floor. Deployment
    images configure a mandatory manifest, including for the legacy profile.
    """
    manifest_path = os.environ.get("ACESSILIA_SQLITE_BUILD_MANIFEST")
    if manifest_path is None:
        return None
    try:
        manifest = json.loads(Path(manifest_path).read_text())
        paths = {
            line.split(maxsplit=5)[5].strip()
            for line in Path("/proc/self/maps").read_text().splitlines()
            if "libsqlite3.so" in line and len(line.split(maxsplit=5)) == 6
        }
        if len(paths) != 1:
            raise SqliteBuildMismatchError("Expected exactly one mapped SQLite library")
        digest = hashlib.sha256(Path(paths.pop()).read_bytes()).hexdigest()
        expected_version = tuple(int(part) for part in manifest["version"].split("."))
        if (
            runtime.module_version != expected_version
            or runtime.engine_version != expected_version
            or runtime.source_id != manifest["source_id"]
            or digest != manifest["library_sha256"]
        ):
            raise SqliteBuildMismatchError(
                f"Loaded SQLite differs from the qualified image build: "
                f"engine={runtime.version}, source_id={runtime.source_id!r}, sha256={digest}"
            )
        return digest
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SqliteBuildMismatchError(f"Cannot verify the deploy SQLite build: {exc}") from exc
