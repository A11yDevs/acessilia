"""Admission metrics for sizing the runner and the queue (#829)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.pipeline.visual_failures import _visual_failures
from backend.services.model_call_metrics import (
    ModelCallMetrics,
    model_call_metrics,
    record_payload_metadata,
)
from backend.services.model_calls import (
    ModelCallExecutor,
    ModelCallLimits,
    model_call_snapshot,
)
from backend.services.queue_service import QueueItem, UnifiedQueue
from backend.services.run_ports import service_run_ports
from backend.services.shutdown import begin_shutdown, reset as reset_shutdown


@pytest.mark.asyncio
async def test_capacity_and_shutdown_rejections_are_counted_separately():
    executor = ModelCallExecutor(ModelCallLimits(1, 0))
    started = threading.Event()
    release = threading.Event()

    def blocked():
        started.set()
        release.wait(2)
        return "answer"

    running = asyncio.create_task(executor.run(blocked, timeout=2, label="running"))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        with pytest.raises(ModelCallRejected):
            await executor.run(lambda: "second", timeout=1, label="full")

        snapshot = executor.snapshot()
        assert snapshot["workers"] == 1
        assert snapshot["max_pending"] == 0
        assert snapshot["submitted"] == 2
        assert snapshot["admitted"] == 1
        assert snapshot["rejected_capacity"] == 1
        assert snapshot["rejected_closed"] == 0
        assert snapshot["rejections"] == 1
    finally:
        release.set()
        assert await running == "answer"
        executor.close(wait=True)

    with pytest.raises(ModelCallClosed):
        await executor.run(lambda: "closed", timeout=1, label="closed")

    snapshot = executor.snapshot()
    assert snapshot["closed"] is True
    assert snapshot["rejected_closed"] == 1
    assert snapshot["rejected_capacity"] == 1
    assert snapshot["rejections"] == 2
    assert snapshot["completed"] == 1
    assert snapshot["submitted"] == 3
    assert snapshot["closed_total"] == 1
    assert snapshot["abandoned_total"] == 0


def test_metrics_count_retries_recovery_and_deferred_targets():
    metrics = ModelCallMetrics()

    metrics.record_admission_retry(kind="vision")
    metrics.record_admission_retry(kind="vision", recovered=True)
    metrics.record_deferred_step(method="picture-description", kind="pictures", targets=2)
    metrics.record_deferred_step(method="formula-recognizer", kind="formulas", targets=1)
    metrics.record_degraded({
        "pictures": {"admission_rejected": 3, "model_failed": 4},
        "tables": {"admission_rejected": 1},
        "formulas": {"model_failed": 2},
    })

    snapshot = metrics.snapshot()
    assert snapshot["admission_retries"] == 1
    assert snapshot["admission_retry_recovered"] == 1
    assert snapshot["retries_by_kind"] == {"vision": 1}
    assert snapshot["recovered_by_kind"] == {"vision": 1}
    assert snapshot["deferred_steps"] == 2
    assert snapshot["deferred_targets"] == 3
    assert snapshot["deferred_by_method"] == {
        "formula-recognizer": 1,
        "picture-description": 1,
    }
    assert snapshot["deferred_by_kind"] == {"formulas": 1, "pictures": 2}
    assert snapshot["degraded_targets"] == 4
    assert snapshot["degraded_by_kind"] == {"pictures": 3, "tables": 1}
    assert snapshot["degraded_by_reason"] == {"admission_rejected": 4}


def test_degraded_ignores_missing_and_other_reasons():
    metrics = ModelCallMetrics()

    metrics.record_degraded(None)
    metrics.record_degraded({})
    metrics.record_degraded({"pictures": {"model_failed": 2}})
    metrics.record_degraded({"pictures": ["malformed"]})
    metrics.record_degraded({"pictures": {"admission_rejected": "2"}})

    snapshot = metrics.snapshot()
    assert snapshot["degraded_targets"] == 0
    assert snapshot["degraded_by_kind"] == {}
    assert snapshot["degraded_by_reason"] == {}


def test_the_payload_aggregator_projects_only_the_current_failure_per_object():
    from tests.pddl_support import build_element

    elements = [
        build_element(
            "p1", "picture",
            metadata={
                "vision_failure_reason": "model_failed",
                "formula_recognition_failure": "admission_rejected",
            },
        ),
        build_element(
            "t1", "table",
            metadata={
                "table_read_failure": "admission_rejected",
                "vision_failure_reason": "model_failed",
            },
        ),
        build_element(
            "f1", "formula",
            metadata={"formula_recognition_failure": "admission_rejected"},
        ),
        # A stale-only key from a previous type is obsolete: it counts nothing,
        # so it cannot hide or duplicate the current failure (#974/#975 review).
        build_element(
            "p2", "picture",
            metadata={"formula_recognition_failure": "admission_rejected"},
        ),
    ]

    failures = _visual_failures(SimpleNamespace(elements=elements))
    assert failures == {
        "pictures": {"model_failed": 1},
        "tables": {"admission_rejected": 1},
        "formulas": {"admission_rejected": 1},
    }

    metrics = ModelCallMetrics()
    metrics.record_degraded(failures)
    snapshot = metrics.snapshot()
    assert snapshot["degraded_targets"] == 2
    assert snapshot["degraded_by_kind"] == {"formulas": 1, "tables": 1}
    assert snapshot["degraded_by_reason"] == {"admission_rejected": 2}


def test_a_type_without_a_visual_category_uses_its_first_recorded_failure():
    from tests.pddl_support import build_element

    element = build_element(
        "x1", "unknown",
        metadata={
            "table_read_failure": "crop_unavailable",
            "vision_failure_reason": "model_failed",
        },
    )

    assert _visual_failures(SimpleNamespace(elements=[element])) == {
        "pictures": {"model_failed": 1}
    }


def test_unknown_degraded_categories_fold_into_one_bounded_label():
    metrics = ModelCallMetrics()

    metrics.record_degraded({
        "pictures": {"admission_rejected": 1},
        "some-future-kind": {"admission_rejected": 2},
    })

    snapshot = metrics.snapshot()
    assert snapshot["degraded_targets"] == 3
    assert snapshot["degraded_by_kind"] == {"other": 2, "pictures": 1}


def test_a_metrics_failure_does_not_discard_the_payload_metadata(monkeypatch):
    def broken(_failures):
        raise RuntimeError("metrics store is down")

    monkeypatch.setattr(model_call_metrics, "record_degraded", broken)
    metadata = {"pddl_visual_failures": {"pictures": {"admission_rejected": 1}}}

    assert record_payload_metadata(metadata) is metadata


@pytest.mark.asyncio
async def test_queue_stats_track_depth_and_finished_items(tmp_path: Path):
    queue = UnifiedQueue(max_concurrent=1)

    async def callback():
        return None

    item = QueueItem(
        file_path=tmp_path / "job.pdf",
        filename="job.pdf",
        source="test",
        callback=callback,
    )
    await queue.enqueue(item)
    assert queue.stats()["queued"] == 1
    assert queue.stats()["active"] == 0

    # The worker pops before starting the item; mirror that and run it.
    queue._queue.popleft()
    queue._processing_count = 1
    queue._active_items[item.task_id] = item
    await queue._process_item(item)

    stats = queue.stats()
    assert stats["queued"] == 0
    assert stats["active"] == 0
    assert stats["completed"] == 1
    assert stats["failed"] == 0
    assert stats["cancelled"] == 0
    assert stats["wait_seconds_total"] >= 0
    assert stats["run_seconds_total"] >= 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("result", "counter"),
    [
        ("done", "completed"),
        ("error", "failed"),
        ("cancelled", "cancelled"),
        ("interrupted", "interrupted"),
        (None, "completed"),
    ],
)
async def test_the_queue_counts_the_callback_outcome(tmp_path: Path, result, counter):
    queue = UnifiedQueue(max_concurrent=1)

    async def callback():
        return result

    item = QueueItem(
        file_path=tmp_path / "outcome.pdf",
        filename="outcome.pdf",
        source="test",
        callback=callback,
    )
    queue._processing_count = 1
    queue._active_items[item.task_id] = item
    await queue._process_item(item)

    assert queue.stats()[counter] == 1


@pytest.mark.asyncio
async def test_a_graceful_shutdown_is_counted_as_interrupted(tmp_path: Path):
    queue = UnifiedQueue(max_concurrent=1)

    async def callback():
        raise asyncio.CancelledError

    item = QueueItem(
        file_path=tmp_path / "shutdown.pdf",
        filename="shutdown.pdf",
        source="test",
        callback=callback,
    )
    queue._processing_count = 1
    queue._active_items[item.task_id] = item
    begin_shutdown()
    try:
        await queue._process_item(item)
    finally:
        reset_shutdown()

    stats = queue.stats()
    assert stats["interrupted"] == 1
    assert stats["cancelled"] == 0


@pytest.mark.asyncio
async def test_cancelling_a_queued_item_counts_it_before_start(tmp_path: Path):
    queue = UnifiedQueue(max_concurrent=1)

    async def callback():
        return "done"

    item = QueueItem(
        file_path=tmp_path / "queued.pdf",
        filename="queued.pdf",
        source="test",
        callback=callback,
    )
    await queue.enqueue(item)

    assert queue.cancel(item.task_id) is True

    stats = queue.stats()
    assert stats["queued"] == 0
    assert stats["cancelled_queued"] == 1
    assert stats["cancelled"] == 0


@pytest.mark.asyncio
async def test_cancelling_a_reserved_item_counts_it_once(tmp_path: Path):
    queue = UnifiedQueue(max_concurrent=1)

    async def callback():
        return "done"

    item = QueueItem(
        file_path=tmp_path / "reserved.pdf",
        filename="reserved.pdf",
        source="test",
        callback=callback,
    )
    task = asyncio.create_task(asyncio.sleep(30))
    queue._processing_count = 1
    queue._active_items[item.task_id] = item
    queue._active_tasks[item.task_id] = task

    assert queue.cancel(item.task_id) is True
    with pytest.raises(asyncio.CancelledError):
        await task

    assert queue.stats()["cancelled_queued"] == 1
    # The coroutine may still be scheduled; it must not add a second outcome.
    await queue._process_item(item)
    assert queue.stats()["cancelled_queued"] == 1
    assert queue.stats()["cancelled"] == 0


@pytest.mark.asyncio
async def test_model_call_snapshot_does_not_create_an_owner(monkeypatch):
    from backend.services import model_calls as module

    monkeypatch.setattr(module, "_owner", None)

    snapshot = model_call_snapshot()

    assert snapshot["closed"] is True
    assert snapshot["submitted"] == 0
    assert snapshot["uptime_seconds"] == 0.0
    assert module._owner is None


def test_model_call_snapshot_field_parity(monkeypatch):
    from backend.api.schemas import ModelCallSnapshot
    from backend.services import model_calls as module

    monkeypatch.setattr(module, "_owner", None)
    zeros = model_call_snapshot()

    executor = ModelCallExecutor(ModelCallLimits(1, 0))
    try:
        actual = executor.snapshot()
    finally:
        executor.close(wait=True)

    # snapshot(), the no-owner zeros and the API model must not drift apart.
    assert set(actual) == set(zeros) == set(ModelCallSnapshot.model_fields)


def test_service_run_ports_exposes_the_process_metrics_sink():
    assert service_run_ports(None).admission is model_call_metrics


def test_metrics_reset_starts_from_zero():
    metrics = ModelCallMetrics()
    metrics.record_admission_retry(kind="data")
    metrics.record_deferred_step(method="table-enrichment", kind="tables", targets=1)

    metrics.reset()

    snapshot = metrics.snapshot()
    assert snapshot["admission_retries"] == 0
    assert snapshot["deferred_steps"] == 0
    assert snapshot["deferred_targets"] == 0
