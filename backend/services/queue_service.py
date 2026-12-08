import asyncio
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Coroutine

from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_QUEUE_ITEM_ENQUEUED,
    LOG_WORKER_STARTED,
    LOG_WORKER_TASK_COMPLETED,
    LOG_WORKER_TASK_ERROR,
    LOG_WORKER_TASK_STARTING,
)
from acessilia_core.logger import logger
from backend.config.settings import (
    MULTI_JOB_GATE_MESSAGE,
    Settings,
    multi_job_execution_authorized,
    settings,
)
from backend.services.job_outcomes import JobOutcome
from backend.services.shutdown import shutting_down


@dataclass
class QueueItem:
    file_path: Path
    filename: str
    source: str
    callback: Callable[..., Coroutine[Any, Any, JobOutcome | None]]
    callback_args: dict[str, Any] = field(default_factory=dict)
    task_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    added_at: float = field(default_factory=time.monotonic)
    #: A pending/reserved item already counted as cancelled before it started;
    #: the task must not add a second outcome if it is scheduled anyway.
    cancel_counted: bool = False


class UnifiedQueue:
    def __init__(self, max_concurrent: int = 1, *, allow_multi_job: bool = False):
        if max_concurrent < 1:
            raise ValueError(f"max_concurrent must be positive, got {max_concurrent}")
        # The factory passes the configured experimental opt-in; direct
        # construction (tests or future callers) must request it explicitly
        # with the boolean True, not a truthy string or number.
        if not multi_job_execution_authorized(max_concurrent, allow_multi_job):
            raise ValueError(MULTI_JOB_GATE_MESSAGE)
        self._queue: deque[QueueItem] = deque()
        self._active_items: dict[str, QueueItem] = {}
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._started_items: set[str] = set()
        self._processing_count = 0
        self._max_concurrent = max_concurrent
        self._completed = 0
        self._failed = 0
        self._cancelled = 0
        self._cancelled_queued = 0
        self._interrupted = 0
        self._wait_seconds = 0.0
        self._run_seconds = 0.0
        self._lock = asyncio.Lock()
        self._worker_task: asyncio.Task | None = None

    @property
    def max_concurrent(self) -> int:
        """The nominal, queue-local job limit the model-call capacity is sized for."""
        return self._max_concurrent

    def start_worker(self):
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._worker())
            logger.info(t(LOG_WORKER_STARTED))

    async def enqueue(self, item: QueueItem) -> int:
        async with self._lock:
            self._queue.append(item)
            pos = len(self._queue)
            logger.info(
                t(LOG_QUEUE_ITEM_ENQUEUED).format(
                    filename=item.filename, source=item.source, position=pos
                )
            )
            return pos

    def cancel(self, task_id: str) -> bool:
        for item in list(self._queue):
            if item.task_id == task_id:
                self._queue.remove(item)
                self._cancelled_queued += 1
                try:
                    item.file_path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not remove cancelled upload {}: {}", item.file_path, exc)
                logger.info("Fila Unificada: tarefa {} cancelada antes do processamento", task_id)
                return True
        task = self._active_tasks.get(task_id)
        if task is not None and not task.done():
            if task_id not in self._started_items:
                active_item = self._active_items.get(task_id)
                if active_item is not None and not active_item.cancel_counted:
                    active_item.cancel_counted = True
                    self._cancelled_queued += 1
                try:
                    self._active_items[task_id].file_path.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("Could not remove cancelled upload {}: {}", task_id, exc)
            if not task.cancelling():
                task.cancel()
            return True
        return False

    def _finish_item(self, task_id: str) -> None:
        if self._active_items.pop(task_id, None) is not None:
            self._processing_count -= 1
        self._active_tasks.pop(task_id, None)
        self._started_items.discard(task_id)

    def _record_outcome(self, outcome: JobOutcome) -> None:
        if outcome == "done":
            self._completed += 1
        elif outcome == "error":
            self._failed += 1
        elif outcome == "interrupted":
            self._interrupted += 1
        else:
            self._cancelled += 1

    async def _process_item(self, item: QueueItem):
        if item.cancel_counted:
            # The item was cancelled while reserved but before its coroutine
            # started; cancel() already counted it as queued cancellation.
            return
        started_at = time.monotonic()
        self._wait_seconds += max(0.0, started_at - item.added_at)
        self._started_items.add(item.task_id)
        outcome: JobOutcome = "done"
        try:
            logger.info(t(LOG_WORKER_TASK_STARTING).format(filename=item.filename, source=item.source))
            # The callback owns the job's authoritative result: the worker
            # handles errors and user cancellation internally and returns the
            # outcome instead of leaking it as an exception (#829 review).
            outcome = await item.callback(**item.callback_args) or "done"
        except asyncio.CancelledError:
            # A graceful shutdown preserves the job for resume; that is not a
            # user cancellation even though the task is cancelled.
            outcome = "interrupted" if shutting_down() else "cancelled"
        except Exception as exc:
            outcome = "error"
            logger.error(t(LOG_WORKER_TASK_ERROR).format(filename=item.filename, error=exc))
        finally:
            self._run_seconds += max(0.0, time.monotonic() - started_at)
            self._record_outcome(outcome)
            self._finish_item(item.task_id)
            logger.info(t(LOG_WORKER_TASK_COMPLETED).format(filename=item.filename))

    def _can_start_item(self) -> bool:
        # The configured limit is nominal and local to this queue. Retain
        # cancelling tasks (and their protected files) until they join blocking
        # work, but allow one replacement to run in the meantime. The total cap
        # prevents repeated cancellations spawning unbounded work (#830).
        cancelling = sum(
            bool(task.cancelling())
            for task in self._active_tasks.values() if not task.done()
        )
        return (
            self._processing_count < self._max_concurrent + 1
            and self._processing_count - cancelling < self._max_concurrent
        )

    async def _worker(self):
        try:
            while True:
                async with self._lock:
                    while self._queue and self._can_start_item():
                        item = self._queue.popleft()
                        self._processing_count += 1
                        self._active_items[item.task_id] = item
                        task = asyncio.create_task(self._process_item(item))
                        self._active_tasks[item.task_id] = task
                        def on_done(
                            _task: asyncio.Future, key: str = item.task_id
                        ) -> None:
                            self._finish_item(key)

                        task.add_done_callback(on_done)
                await asyncio.sleep(0.05)
        finally:
            tasks = list(self._active_tasks.values())
            for task in tasks:
                if not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    def get_position(self, task_id: str) -> int:
        for i, item in enumerate(self._queue):
            if item.task_id == task_id:
                return i + 1
        return 0

    def qsize(self) -> int:
        return len(self._queue)

    def stats(self) -> dict[str, int | float]:
        """The queue's current depth and cumulative timing (#829).

        ``queued`` is waiting work; ``active`` is what the worker started and
        has not finished, including a task still cancelling. ``max_concurrent``
        is the configured nominal limit; the cancellation overlap can keep one
        extra item processing, so ``active`` may exceed it by one.
        """
        return {
            "queued": len(self._queue),
            "active": len(self._active_items),
            "started": len(self._started_items),
            "processing": self._processing_count,
            "max_concurrent": self._max_concurrent,
            "completed": self._completed,
            "failed": self._failed,
            "cancelled": self._cancelled,
            "cancelled_queued": self._cancelled_queued,
            "interrupted": self._interrupted,
            "wait_seconds_total": round(self._wait_seconds, 3),
            "run_seconds_total": round(self._run_seconds, 3),
        }

    def protected_file_paths(self) -> set[Path]:
        return {
            item.file_path.resolve()
            for item in [*self._queue, *self._active_items.values()]
        }


def create_unified_queue(configured: Settings | None = None) -> UnifiedQueue:
    """Build a queue with the configured job concurrency.

    Kept as a factory so tests can exercise a custom ``Settings`` without
    reloading the module; the process owner is built from the service settings.
    Revalidates every invariant, not just the multi-job gate, because
    ``Settings`` is mutable after construction (#830, #935).
    """
    source = settings if configured is None else configured
    source.revalidate()
    return UnifiedQueue(
        max_concurrent=source.queue_max_concurrent,
        allow_multi_job=source.queue_multi_job_experimental,
    )


unified_queue = create_unified_queue()
