"""Regressions for observability auth, periodic cache cleanup and artifact IDs."""

import asyncio
import json
import multiprocessing
import os
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Event, Thread

import httpx
import pytest
from fastapi import Depends, FastAPI

from acessilia_sdk.toolbox.artifacts import ArtifactRef
from acessilia_sdk.toolbox.errors import ToolboxContractViolation
from backend.api.observability_auth import require_observability_token
from backend.config.settings import settings
from backend.services import cache, cleanup_service


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "token,method,expected",
    [
        (b"invalid", "GET", 401),
        ("inválido".encode(), "GET", 401),
        (b"secret", "GET", 200),
        (b"secret", "HEAD", 200),
        (b"secret", "POST", 403),
        (None, "GET", 401),
    ],
)
async def test_observability_auth_handles_untrusted_token(
    monkeypatch, token, method, expected
):
    monkeypatch.setattr(settings, "observability_api_token", "secret")
    app = FastAPI()

    @app.api_route(
        "/probe",
        methods=["GET", "HEAD", "POST"],
        dependencies=[Depends(require_observability_token)],
    )
    def probe():
        return {"ok": True}

    headers = [(b"Authorization", b"Bearer " + token)] if token is not None else []
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False),
        base_url="http://test",
    ) as client:
        response = await client.request(method, "/probe", headers=headers)
    assert response.status_code == expected
    if expected == 401:
        assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.asyncio
async def test_unconfigured_observability_remains_unavailable(monkeypatch):
    from fastapi import HTTPException, Request

    monkeypatch.setattr(settings, "observability_api_token", "")
    with pytest.raises(HTTPException) as error:
        require_observability_token(Request({"type": "http", "method": "GET"}), None)
    assert error.value.status_code == 503


@pytest.mark.parametrize("prefix", ["", "sha256:"])
@pytest.mark.parametrize("suffix", ["\n", "\r\n", " ", "\t", "\x00"])
def test_artifact_id_rejects_trailing_characters(prefix, suffix):
    with pytest.raises(ToolboxContractViolation):
        ArtifactRef.parse(prefix + "a" * 64 + suffix)


@pytest.mark.parametrize("prefix", ["", "sha256:"])
def test_artifact_id_accepts_exact_digest(prefix):
    ref = ArtifactRef.parse(prefix + "a" * 64)
    assert ref.digest == "a" * 64
    assert ref.artifact_id == prefix + "a" * 64


def _wait_event(
    event,
    *,
    what: str,
    timeout: float = 60,
    process=None,
    thread=None,
    errors=None,
) -> None:
    """Wait for a synchronization event, failing fast when its owner dies."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if event.wait(0.05):
            return
        if process is not None and not process.is_alive():
            raise AssertionError(f"{what}: child exited with {process.exitcode}")
        if thread is not None and not thread.is_alive():
            detail = f": {errors!r}" if errors else ""
            raise AssertionError(f"{what}: sweep thread exited{detail}")
    raise AssertionError(f"{what}: timed out after {timeout}s")


def _lock_is_held(directory: Path) -> bool:
    import fcntl

    descriptor = os.open(directory, os.O_RDONLY)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        return False
    finally:
        os.close(descriptor)


def _publish_in_process(directory, ready, go, attempting, finished, bypass_lock=False):
    cache.CACHE_DIR = Path(directory)
    original_lock = cache.cache_directory_lock

    @contextmanager
    def recording_lock(lock_directory):
        # The sweep must hold the directory lock before the writer reaches its
        # acquisition. A free probe means the cleanup side dropped its lock.
        if not _lock_is_held(lock_directory):
            raise RuntimeError("the sweep did not hold the cache directory lock")
        attempting.set()
        with original_lock(lock_directory) as value:
            yield value

    if bypass_lock:
        cache._publish_cache = os.replace
    else:
        cache.cache_directory_lock = recording_lock
    ready.set()
    if not go.wait(60):
        raise RuntimeError("the test did not release the writer")
    asyncio.run(cache._write_cached("entry", "fresh"))
    finished.set()


def test_the_sweep_watchdog_names_a_dead_child() -> None:
    class Dead:
        exitcode = 7

        def is_alive(self) -> bool:
            return False

    with pytest.raises(AssertionError, match="child exited with 7"):
        _wait_event(Event(), what="child did not start", process=Dead())


def test_the_sweep_watchdog_names_a_dead_thread() -> None:
    class Dead:
        def is_alive(self) -> bool:
            return False

    with pytest.raises(AssertionError, match=r"sweep thread exited: \['boom'\]"):
        _wait_event(Event(), what="sweep failed", thread=Dead(), errors=["boom"])


def test_the_writer_probe_requires_the_cleanup_lock(tmp_path) -> None:
    """A writer that finds the directory unlocked reports the missing sweep lock."""
    context = multiprocessing.get_context("spawn")
    ready, go = context.Event(), context.Event()
    attempting, finished = context.Event(), context.Event()
    process = context.Process(
        target=_publish_in_process,
        args=(str(tmp_path), ready, go, attempting, finished),
    )
    process.start()
    try:
        _wait_event(ready, what="the child did not start", process=process)
        go.set()
        with pytest.raises(AssertionError, match="child exited"):
            _wait_event(
                attempting,
                what="the writer did not require the cleanup lock",
                timeout=5,
                process=process,
            )
    finally:
        go.set()
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(5)


def test_the_sweep_handshake_requires_the_writer_lock(tmp_path) -> None:
    """A writer that bypasses the lock never signals the handshake (#901)."""
    context = multiprocessing.get_context("spawn")
    ready, go = context.Event(), context.Event()
    attempting, finished = context.Event(), context.Event()
    process = context.Process(
        target=_publish_in_process,
        args=(str(tmp_path), ready, go, attempting, finished, True),
    )
    process.start()
    try:
        _wait_event(ready, what="the child did not start", process=process)
        go.set()
        with pytest.raises(AssertionError, match="child exited"):
            _wait_event(
                attempting,
                what="the writer ignored the lock",
                timeout=5,
                process=process,
            )
    finally:
        go.set()
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(5)


def test_periodic_sweep_serializes_with_writer_in_another_process(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    entry = tmp_path / "entry.json"
    entry.write_text('{"payload": "old"}')
    old = time.time() - cleanup_service.CACHE_MAX_AGE - 60
    os.utime(entry, (old, old))
    inspected, release = Event(), Event()
    original_stat = Path.stat
    captured = False

    def paused_stat(path, *args, **kwargs):
        nonlocal captured
        snapshot = original_stat(path, *args, **kwargs)
        if path == entry and not captured:
            captured = True
            inspected.set()
            if not release.wait(60):
                raise RuntimeError("the test did not release the sweep")
        return snapshot

    monkeypatch.setattr(Path, "stat", paused_stat)
    context = multiprocessing.get_context("spawn")
    ready, go = context.Event(), context.Event()
    attempting, finished = context.Event(), context.Event()
    process = context.Process(
        target=_publish_in_process,
        args=(str(tmp_path), ready, go, attempting, finished),
    )
    errors = []

    def sweep():
        try:
            cleanup_service._clean_cache_directory()
        except BaseException as exc:
            errors.append(exc)

    process.start()
    thread = None
    try:
        # The child is ready before the contention window starts, so process
        # startup latency stays outside the contention window (#901).
        _wait_event(ready, what="the child did not start", process=process)
        thread = Thread(target=sweep)
        thread.start()
        try:
            _wait_event(
                inspected,
                what="the sweep did not reach the cache entry",
                process=process,
                thread=thread,
                errors=errors,
            )
            go.set()
            _wait_event(
                attempting,
                what="the writer did not observe the held lock",
                process=process,
            )
            assert not finished.is_set(), (
                "writer published while sweep held the lock"
            )
        finally:
            release.set()
            if thread.is_alive():
                thread.join(10)
    finally:
        go.set()
        if process.pid is not None:
            process.join(20)
            if process.is_alive():
                process.terminate()
                process.join(5)
    assert not thread.is_alive()
    assert not errors
    assert process.exitcode == 0
    assert finished.is_set()
    assert json.loads(entry.read_text())["payload"] == "fresh"
    # A later sweep observes and preserves the new version.
    cleanup_service._clean_cache_directory()
    assert entry.exists()
