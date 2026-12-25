"""Durable checkpoints of a job's pipeline, so a restart can continue it (#407, #639).

Each phase of the PDDL pipeline writes one JSON document under
``data_dir/jobs/<task_id>/checkpoints``. The document carries a schema version,
outer ``phase`` (and ``task_id`` on new writes), and the SHA-256 of its payload,
so a checkpoint written by another version, swapped across phases/jobs, or left
half-written is never used as if it were valid. Writes replace the file
atomically (write temp -> fsync file -> os.replace -> fsync parent dir).

Hardening (#639):
- ``load()`` validates the outer ``document["phase"] == phase`` (100% compatible
  with historical v1 checkpoints, which always wrote ``phase``) and validates
  ``document["task_id"] == task_id`` when present (backward-compatible with
  historical v1 checkpoints without ``task_id``).
- ``load()`` distinguishes proven absence (``FileNotFoundError`` -> ``None``),
  a transient access failure on a file it never read
  (``EACCES``/``EIO``/... -> :class:`CheckpointUnavailableError`), and
  untrusted content it did read (bad JSON, hash, version, phase, task id,
  or a non-regular path -> :class:`CheckpointError`).
- ``inspect_resumability()`` distinguishes ``resumable``, ``absent``, ``untrusted``,
  and ``unavailable`` (e.g. ``EACCES`` on the checkpoint directory or on one of
  its files), while ``resumable()`` uses ``os.scandir`` instead of silent
  ``Path.glob``. Callers defer (no ``clear()``) on ``unavailable``; only
  ``untrusted`` content is cleared (#1084 AR-04).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from acessilia_core.logger import logger
from acessilia_core.ports import CHECKPOINT_PHASES, STORED_PHASES, JobCheckpoints
from backend.config.settings import settings

#: Version of the checkpoint document. A job never resumes on another version:
#: the caller treats the phase as absent, or the recovery fails the job.
CHECKPOINT_VERSION = 1

#: Phase names the core writes: the 2.4 run's, in order, then the causal
#: loop's (#934); the core names them.
PHASES = STORED_PHASES

#: Retained inputs of identified remote calls (#1068), by the digest of their
#: journal slot. They live and die with the job's checkpoints, with the same
#: integrity checks, but no phase resumes from them: ``inspect_resumability``
#: skips them and the caller that needs one handles its absence.
_CALL_INPUT = re.compile(r"^call-input-[0-9a-f]{64}$")

#: Task ids reach a path, so only the shape the API generates is accepted.
_TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

ResumabilityStatus = Literal["resumable", "absent", "untrusted", "unavailable"]


class CheckpointError(RuntimeError):
    """A checkpoint exists or cannot be accessed safely, so the phase cannot resume."""


class CheckpointUnavailableError(CheckpointError):
    """A transient storage failure (``EACCES``, ``EIO``, ...) kept a checkpoint file
    from being read; its content was never inspected, so it is not proven bad
    (#1084 AR-04). Callers defer instead of clearing durable state."""


def _directory(task_id: str) -> Path:
    if not _TASK_ID.fullmatch(task_id):
        raise CheckpointError(f"invalid task id for a checkpoint: {task_id!r}")
    return settings.data_dir / "jobs" / task_id / "checkpoints"


def _path(task_id: str, phase: str) -> Path:
    if phase not in PHASES and not _CALL_INPUT.fullmatch(phase):
        raise ValueError(f"unknown checkpoint phase: {phase!r}")
    return _directory(task_id) / f"{phase}.json"


def _digest(payload: dict[str, Any]) -> str:
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def fsync_directory(directory: Path) -> None:
    """Best-effort fsync of the parent directory after a file gets its name there (POSIX durability)."""
    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY
    try:
        fd = os.open(directory, flags)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def save(task_id: str, phase: str, payload: dict[str, Any]) -> None:
    """Replace the checkpoint of ``phase`` atomically and durably.

    A failure is the caller's to handle: callers that require durable state
    (e.g. strict checkpoints) propagate the exception.
    """
    destination = _path(task_id, phase)
    destination.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "version": CHECKPOINT_VERSION,
        "task_id": task_id,
        "phase": phase,
        "saved_at": time.time(),
        "sha256": _digest(payload),
        "payload": payload,
    }
    data = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    temporary = destination.with_name(f".{phase}.{uuid.uuid4().hex}.tmp")
    try:
        with open(temporary, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
        fsync_directory(destination.parent)
    finally:
        temporary.unlink(missing_ok=True)


def load(task_id: str, phase: str) -> dict[str, Any] | None:
    """The payload of ``phase``, ``None`` ONLY when proven absent (``FileNotFoundError``).

    Raises:
        CheckpointUnavailableError: The file could not be accessed
            (``EACCES``/``EIO``/...); it was never read, so its content is
            not proven bad.
        CheckpointError: The file is not a regular file, is not valid JSON,
            or its content (version, phase, task id, payload hash) does not
            match what was expected.
    """
    path = _path(task_id, phase)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError as exc:
        # EACCES/EIO/etc: the file was never read, so its content is not
        # proven bad -- a transient access failure, not untrusted content.
        raise CheckpointUnavailableError(f"{path} is not accessible: {exc}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise CheckpointError(f"{path} is not a regular checkpoint file")

    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise CheckpointUnavailableError(f"{path} is not readable: {exc}") from exc
    try:
        document = json.loads(raw)
    except ValueError as exc:
        raise CheckpointError(f"{path} is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise CheckpointError(f"{path} is not a checkpoint object")
    if document.get("version") != CHECKPOINT_VERSION:
        raise CheckpointError(
            f"{path} was written by checkpoint version {document.get('version')!r}, "
            f"not {CHECKPOINT_VERSION}"
        )
    stored_phase = document.get("phase")
    if stored_phase != phase:
        raise CheckpointError(
            f"{path} declares phase {stored_phase!r}, expected {phase!r}"
        )
    stored_task_id = document.get("task_id")
    if stored_task_id is not None and stored_task_id != task_id:
        raise CheckpointError(
            f"{path} belongs to task {stored_task_id!r}, expected {task_id!r}"
        )
    payload = document.get("payload")
    if not isinstance(payload, dict):
        raise CheckpointError(f"{path} has no payload object")
    if document.get("sha256") != _digest(payload):
        raise CheckpointError(f"{path} does not match its payload hash")
    return payload


def inspect_resumability(
    task_id: str, phases: tuple[str, ...] = CHECKPOINT_PHASES
) -> ResumabilityStatus:
    """Classify resumability separating proven absence from unreadable/untrusted storage."""
    try:
        directory = _directory(task_id)
    except CheckpointError:
        return "untrusted"
    try:
        with os.scandir(directory) as entries:
            names = sorted(
                entry.name for entry in entries if entry.name.endswith(".json")
            )
    except FileNotFoundError:
        return "absent"
    except OSError as exc:
        logger.warning(
            "Job {}: checkpoint directory {} is unavailable: {}",
            task_id,
            directory,
            exc,
        )
        return "unavailable"

    found = False
    for name in names:
        stem = name[:-5]
        if stem not in phases:
            continue
        found = True
        try:
            load(task_id, stem)
        except CheckpointUnavailableError as exc:
            logger.warning(
                "Job {}: checkpoint {} storage is unavailable: {}", task_id, name, exc
            )
            return "unavailable"
        except CheckpointError as exc:
            logger.warning("Job {}: checkpoint {} is not usable: {}", task_id, name, exc)
            return "untrusted"
    return "resumable" if found else "absent"


def resumable(task_id: str, phases: tuple[str, ...] = CHECKPOINT_PHASES) -> bool:
    """Whether a job has at least one checkpoint of ``phases`` and every one can be trusted."""
    return inspect_resumability(task_id, phases) == "resumable"


def remove(task_id: str, phase: str) -> None:
    """Remove one phase's checkpoint, keeping the others (a replan replaces it)."""
    try:
        path = _path(task_id, phase)
    except (CheckpointError, ValueError):
        return
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Job {}: checkpoint {} not removed: {}", task_id, phase, exc)


def clear(task_id: str) -> None:
    """Remove every checkpoint of a job that no longer needs to resume."""
    try:
        directory = _directory(task_id)
    except CheckpointError:
        return
    shutil.rmtree(directory.parent, ignore_errors=True)


class FileJobCheckpoints(JobCheckpoints):
    """The core's ``JobCheckpoints`` port for one job, on these files
    (ADR-0016, step 4)."""

    def __init__(
        self, job_id: str, options: Mapping[str, Mapping[str, Any]] | None = None
    ) -> None:
        self.job_id = job_id
        #: The service's own processing options, by stage (#549).
        self.options = dict(options or {})

    def load(self, phase: str) -> dict[str, Any] | None:
        return load(self.job_id, phase)

    def save(self, phase: str, payload: dict[str, Any]) -> None:
        save(self.job_id, phase, payload)

    def remove(self, phase: str) -> None:
        remove(self.job_id, phase)


def expire(max_age_seconds: float, now: float | None = None) -> int:
    """Remove job checkpoint directories untouched for longer than ``max_age_seconds``."""
    root = settings.data_dir / "jobs"
    if not root.is_dir():
        return 0
    current = now if now is not None else time.time()
    removed = 0
    for job_dir in root.iterdir():
        if not job_dir.is_dir():
            continue
        try:
            newest = max(
                (path.stat().st_mtime for path in job_dir.rglob("*") if path.is_file()),
                default=job_dir.stat().st_mtime,
            )
        except OSError:
            continue
        if current - newest <= max_age_seconds:
            continue
        shutil.rmtree(job_dir, ignore_errors=True)
        removed += 1
    return removed


__all__ = [
    "CHECKPOINT_VERSION",
    "PHASES",
    "CheckpointError",
    "CheckpointUnavailableError",
    "FileJobCheckpoints",
    "ResumabilityStatus",
    "clear",
    "expire",
    "inspect_resumability",
    "load",
    "remove",
    "resumable",
    "save",
]
