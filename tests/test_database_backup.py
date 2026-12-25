"""A pilot job never comes back from a backup of the database (#1068)."""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest

from backend import database_backup
from backend.api import worker
from backend.api.worker import ApiJob, durable_request
from backend.config.settings import settings
from backend.services import (
    cleanup_service,
    job_checkpoint,
    job_store,
    operation_journal as journal,
)
from backend.services.runtime_lease import runtime_lease
from tests.test_job_resume import isolated_worker  # noqa: F401

PILOT, ORDINARY = "pilot-job", "ordinary-job"


@pytest.fixture(autouse=True)
def queue(isolated_worker):  # noqa: F811
    journal.reset_migration_cache()
    yield isolated_worker
    journal.reset_migration_cache()


@pytest.fixture
def copy(tmp_path) -> Path:
    return tmp_path / "copy.db"


def submit(tmp_path, task, status="processing", *, scope: str | None = "scope-1") -> Path:
    """A job as the service records it, with a checkpoint and an operation sent."""
    source = tmp_path / f"{task}.pdf"
    source.write_bytes(b"%PDF")
    job_store.save_request(
        task, "token", durable_request(ApiJob(task, source, "doc.pdf", commitment_scope=scope)),
        {"task_id": task, "status": status})
    if status != "queued":
        job_store.save_attempt_start(
            task, {"id": "attempt-1", "captured_at": "2026-12-24T00:00:00Z", "resumed": False}, {})
        job_checkpoint.save(task, "manifest", {"manifest": {}})
        journal.reserve(task, "primary")
    return source


def restore(copy: Path) -> None:
    """What the guide says: remove the three files, put the copy in their place."""
    for suffix in ("", "-wal", "-shm"):
        Path(f"{settings.db_path}{suffix}").unlink(missing_ok=True)
    shutil.copyfile(copy, settings.db_path)
    journal.reset_migration_cache()


def status_of(task) -> tuple[str, str | None]:
    status = job_store.load_record(task)["status"]
    return status["status"], status.get("recovery_required")


@pytest.mark.asyncio
@pytest.mark.parametrize("status", ["queued", "processing"])
async def test_a_restored_copy_never_resumes_an_unfinished_pilot_job(tmp_path, queue, copy, status):
    source = submit(tmp_path, PILOT, status)
    assert database_backup.back_up(copy) == 1
    assert status_of(PILOT) == (status, None)  # the service's own database is as it was
    journal.reserve(PILOT, "sent-after-the-backup")

    restore(copy)
    await worker.recover_pending_jobs()

    assert queue.qsize() == 0
    assert status_of(PILOT) == ("error", "database_restored")
    assert source.exists()
    if status == "processing":
        assert job_store.load_latest_attempt(PILOT)["state"] == "interrupted"
        assert job_checkpoint.resumable(PILOT)
        assert [entry.slot for entry in journal.list_task_entries(PILOT)] == ["primary"]


@pytest.mark.asyncio
async def test_an_ordinary_job_and_a_new_pilot_job_are_not_affected(tmp_path, queue, copy):
    submit(tmp_path, ORDINARY, scope=None)
    submit(tmp_path, PILOT)
    before = job_store.load_record(ORDINARY)
    assert database_backup.back_up(copy) == 1
    restore(copy)
    assert job_store.load_record(ORDINARY) == before
    assert job_store.load_latest_attempt(ORDINARY)["state"] == "started"
    submit(tmp_path, "new-pilot-job", "queued", scope="scope-2")
    await worker.recover_pending_jobs()
    assert {item.task_id for item in queue._queue} == {ORDINARY, "new-pilot-job"}


@pytest.mark.parametrize("status", ["done", "error", "cancelled"])
def test_a_job_that_had_ended_keeps_its_status(tmp_path, copy, status):
    submit(tmp_path, PILOT, status)
    assert database_backup.back_up(copy) == 0
    restore(copy)
    assert status_of(PILOT) == (status, None)


@pytest.mark.asyncio
async def test_a_restored_cancellation_ends_and_sends_nothing(tmp_path, queue, copy, monkeypatch):
    """The one unfinished job the mark leaves alone: its recovery makes no call at all."""
    sent = []

    async def send(_transport, request):
        sent.append(request.url)
        raise httpx.ConnectError("no call is expected")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda _transport, request: sent.append(request.url)
    )
    submit(tmp_path, PILOT, "cancelling")
    assert database_backup.back_up(copy) == 0
    restore(copy)
    await worker.recover_pending_jobs()
    assert queue.qsize() == 0 and status_of(PILOT) == ("cancelled", None)
    assert len(journal.list_task_entries(PILOT)) == 1
    assert sent == []


def test_the_journal_of_an_ended_job_leaves_with_the_ordinary_sweep(tmp_path, copy, monkeypatch):
    submit(tmp_path, PILOT)
    database_backup.back_up(copy)
    restore(copy)
    cleanup_service._clean_operation_journal()
    assert len(journal.list_task_entries(PILOT)) == 1
    later = time.time() + journal.EXPIRY_SECONDS + 60
    monkeypatch.setattr(journal.time, "time", lambda: later)
    cleanup_service._clean_operation_journal()
    assert journal.list_task_entries(PILOT) == []


def test_the_copy_is_one_private_file_with_what_was_in_the_wal(tmp_path, copy):
    submit(tmp_path, PILOT)
    with sqlite3.connect(settings.db_path) as open_connection:  # keeps the WAL from being merged
        open_connection.execute("SELECT 1 FROM api_jobs").fetchall()
        journal.reserve(PILOT, "in-the-wal")
        assert Path(f"{settings.db_path}-wal").stat().st_size > 0
        database_backup.back_up(copy)
    open_connection.close()
    assert [path.name for path in tmp_path.iterdir() if "copy.db" in path.name] == ["copy.db"]
    if os.name == "posix":
        assert copy.stat().st_mode & 0o777 == 0o600
    alone = tmp_path / "elsewhere" / "alone.db"
    alone.parent.mkdir()
    shutil.copyfile(copy, alone)
    with sqlite3.connect(alone) as connection:
        assert connection.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        slots = {row[0] for row in connection.execute("SELECT slot FROM operation_journal")}
    connection.close()
    assert slots == {"primary", "in-the-wal"}


def test_a_copy_made_while_the_service_writes_is_consistent(tmp_path, copy):
    """Two rows are always written together, so no copy may hold only one."""
    submit(tmp_path, PILOT)
    stop = threading.Event()

    def write():
        with sqlite3.connect(settings.db_path, timeout=30) as connection:
            connection.execute("CREATE TABLE pair (side TEXT, number INTEGER)")
            number = 0
            while not stop.is_set():
                number += 1
                connection.executemany("INSERT INTO pair VALUES (?, ?)", [("a", number), ("b", number)])
                connection.commit()
        connection.close()

    writer = threading.Thread(target=write)
    writer.start()
    try:
        time.sleep(0.05)
        for index in range(5):
            database_backup.back_up(tmp_path / f"copy-{index}.db")
    finally:
        stop.set()
        writer.join()
    for index in range(5):
        connection = sqlite3.connect(tmp_path / f"copy-{index}.db")
        sides = dict(connection.execute("SELECT side, COUNT(*) FROM pair GROUP BY side"))
        connection.close()
        assert sides.get("a", 0) == sides.get("b", 0)


def test_an_existing_file_is_never_replaced(tmp_path, copy):
    submit(tmp_path, PILOT)
    copy.write_bytes(b"another backup")
    assert database_backup.main(["backup", str(copy)]) == 1
    assert copy.read_bytes() == b"another backup"
    assert [path.name for path in tmp_path.iterdir() if "copy.db" in path.name] == ["copy.db"]


def test_a_failure_in_the_middle_leaves_no_file(tmp_path, copy, monkeypatch):
    submit(tmp_path, PILOT)

    def fail(*_args):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(database_backup, "end_restored_pilot_jobs", fail)
    assert database_backup.main(["backup", str(copy)]) == 1
    assert [path.name for path in tmp_path.iterdir() if "copy.db" in path.name] == []


def test_the_name_of_the_copy_is_flushed_to_the_disk(tmp_path, copy, monkeypatch):
    """Without it, a power loss after the success message could lose the file's name."""
    submit(tmp_path, PILOT)
    flushed = []
    monkeypatch.setattr(
        database_backup, "fsync_directory", lambda directory: flushed.append((directory, copy.exists()))
    )
    database_backup.back_up(copy)
    assert flushed == [(tmp_path, True)]


def test_a_file_system_without_hard_links_is_an_error_and_leaves_no_file(tmp_path, copy, monkeypatch, capsys):
    submit(tmp_path, PILOT)

    def refuse(*_args):
        raise PermissionError("hard links are not supported")

    monkeypatch.setattr(database_backup.os, "link", refuse)
    assert database_backup.main(["backup", str(copy)]) == 1
    assert "hard links" in capsys.readouterr().err
    assert [path.name for path in tmp_path.iterdir() if "copy.db" in path.name] == []


def test_a_database_older_than_the_attempts_is_marked_too(tmp_path):
    submit(tmp_path, PILOT)
    with sqlite3.connect(settings.db_path) as connection:
        connection.execute("DROP TABLE job_attempts")
    connection.close()
    assert database_backup.main(["mark-restored"]) == 0
    assert status_of(PILOT) == ("error", "database_restored")


@pytest.mark.parametrize("command", [["backup", "copy.db"], ["mark-restored"]])
def test_a_missing_database_is_an_error_and_not_a_new_one(tmp_path, monkeypatch, command):
    monkeypatch.chdir(tmp_path)
    assert database_backup.main(command) == 1
    assert not settings.db_path.exists() and not Path("copy.db").exists()


def test_the_mark_covers_a_copy_made_another_way_and_can_be_repeated(tmp_path, capsys):
    submit(tmp_path, PILOT)
    submit(tmp_path, ORDINARY, scope=None)
    assert database_backup.main(["mark-restored"]) == 0
    assert capsys.readouterr().out.strip().endswith(": 1")
    marked = job_store.load_record(PILOT)
    assert status_of(PILOT) == ("error", "database_restored")
    assert status_of(ORDINARY) == ("processing", None)
    assert database_backup.main(["mark-restored"]) == 0
    assert capsys.readouterr().out.strip().endswith(": 0")
    assert job_store.load_record(PILOT) == marked


def test_the_mark_refuses_a_running_service(tmp_path):
    submit(tmp_path, PILOT)
    with runtime_lease():
        ran = subprocess.run(
            [sys.executable, "-m", "backend.database_backup", "mark-restored"],
            env={**os.environ, "DATA_DIR": str(settings.data_dir)}, capture_output=True, text=True, timeout=60)
    assert ran.returncode == 1 and "Only one API worker" in ran.stderr
    assert status_of(PILOT) == ("processing", None)


def test_the_mark_holds_the_lease_until_it_ends(tmp_path, monkeypatch):
    submit(tmp_path, PILOT)
    held = []

    def during(*_args):
        with pytest.raises(RuntimeError), runtime_lease():
            pass
        held.append(True)
        return 0

    monkeypatch.setattr(database_backup, "end_restored_pilot_jobs", during)
    assert database_backup.mark_restored() == 0 and held == [True]


def test_a_failed_mark_changes_nothing(tmp_path):
    submit(tmp_path, PILOT)
    with sqlite3.connect(settings.db_path) as connection:
        connection.execute(
            "CREATE TRIGGER refuse BEFORE UPDATE ON job_attempts BEGIN SELECT RAISE(ABORT, 'refused'); END")
    connection.close()
    assert database_backup.main(["mark-restored"]) == 1
    assert status_of(PILOT) == ("processing", None)


def test_the_request_of_a_pilot_job_names_its_scope():
    """The mark finds a pilot job by this field of the stored request."""
    request = durable_request(ApiJob(PILOT, Path("doc.pdf"), "doc.pdf", commitment_scope="scope-1"))
    assert json.loads(json.dumps(request))["commitment_scope"] == "scope-1"
