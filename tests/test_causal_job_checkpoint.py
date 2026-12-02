"""The causal loop's checkpoint in the service's job checkpoints (#934 PR 3c-3b, #1040)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from acessilia_core.execution.causal_checkpoint_store import (
    CausalCheckpointStoreError,
    JobCausalCheckpointStore,
)
from acessilia_core.ports import PHASE_CAUSAL, PHASE_MANIFEST
from backend.config.settings import settings
from backend.services import job_checkpoint
from backend.services.job_checkpoint import CheckpointError, FileJobCheckpoints


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    directory = tmp_path / "data"
    monkeypatch.setattr(settings, "data_dir", directory)
    return directory


def _path(data_dir):
    return data_dir / "jobs" / "task-1" / "checkpoints" / f"{PHASE_CAUSAL}.json"


def test_the_causal_checkpoint_is_a_phase_of_the_job(data_dir):
    store = JobCausalCheckpointStore(FileJobCheckpoints("task-1"))
    assert store.load() is None
    store.save({"x": 1})
    assert _path(data_dir).is_file()
    assert JobCausalCheckpointStore(FileJobCheckpoints("task-1")).load() == {"x": 1}
    # The 2.4 recovery checks its own phases; the causal runtime (#1012) checks its own.
    assert job_checkpoint.resumable("task-1") is False
    assert job_checkpoint.resumable("task-1", (PHASE_CAUSAL,)) is True
    job_checkpoint.clear("task-1")
    assert JobCausalCheckpointStore(FileJobCheckpoints("task-1")).load() is None


def test_a_write_that_fails_leaves_the_previous_checkpoint(data_dir, monkeypatch):
    store = JobCausalCheckpointStore(FileJobCheckpoints("task-1"))
    store.load()
    store.save({"x": 1})

    def crash(source, destination):
        raise OSError("killed mid-write")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", crash)
        with pytest.raises(OSError, match="killed"):
            store.save({"x": 2})
    assert JobCausalCheckpointStore(FileJobCheckpoints("task-1")).load() == {"x": 1}
    assert not [p for p in _path(data_dir).parent.iterdir() if p.name.endswith(".tmp")]


def _corrupted(data_dir):
    store = JobCausalCheckpointStore(FileJobCheckpoints("task-1"))
    store.load()
    store.save({"x": 1})
    _path(data_dir).write_text(_path(data_dir).read_text().replace('"x":1', '"x":2'), encoding="utf-8")


def test_a_corrupted_causal_checkpoint_is_an_error_and_the_causal_job_is_not_resumable(data_dir):
    _corrupted(data_dir)
    # The adapter's error, with the service's as its cause (#1063 review).
    with pytest.raises(CausalCheckpointStoreError, match="payload hash") as raised:
        JobCausalCheckpointStore(FileJobCheckpoints("task-1")).load()
    assert isinstance(raised.value.__cause__, CheckpointError)
    assert job_checkpoint.resumable("task-1", (PHASE_CAUSAL,)) is False


def test_a_corrupted_causal_checkpoint_never_blocks_a_2_4_resumption(data_dir):
    job_checkpoint.save("task-1", PHASE_MANIFEST, {"manifest": {}})
    _corrupted(data_dir)
    assert job_checkpoint.resumable("task-1") is True
    assert job_checkpoint.load("task-1", PHASE_MANIFEST) == {"manifest": {}}


def test_an_operator_rolls_back_a_corrupted_causal_checkpoint(data_dir):
    _corrupted(data_dir)
    JobCausalCheckpointStore(FileJobCheckpoints("task-1")).remove(force=True)
    assert not _path(data_dir).exists()
    assert JobCausalCheckpointStore(FileJobCheckpoints("task-1")).load() is None


def test_a_rollback_removes_only_the_causal_phase(data_dir):
    job_checkpoint.save("task-1", "execution", {"kept": True})
    store = JobCausalCheckpointStore(FileJobCheckpoints("task-1"))
    store.load()
    store.save({"x": 1})
    store.remove()
    assert not _path(data_dir).exists()
    assert job_checkpoint.load("task-1", "execution") == {"kept": True}


def test_a_rollback_the_service_could_not_do_is_an_error_and_keeps_the_generation(data_dir, monkeypatch):
    store = JobCausalCheckpointStore(FileJobCheckpoints("task-1"))
    store.load()
    store.save({"x": 1})

    def denied(self, missing_ok=False):
        raise PermissionError("read-only data directory")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", denied)
        # The service logs the OSError and returns (best effort); the store checks the phase is gone.
        with pytest.raises(CausalCheckpointStoreError, match="was not removed"):
            store.remove()
    assert _path(data_dir).is_file() and store.generation == 1
    store.save({"x": 2})
    assert JobCausalCheckpointStore(FileJobCheckpoints("task-1")).load() == {"x": 2}
