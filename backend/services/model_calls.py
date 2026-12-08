"""Process-owned model execution with bounded, removable pending work.

Only worker reservations are submitted to ThreadPoolExecutor. Pending calls
stay in our bounded OrderedDict, so cancellation removes their closures at
once rather than leaving unbounded cancelled items in the executor's queue.
Running abandoned calls retain capacity until their thread exits. No event
loop owns this executor; asyncio.run() never joins it on loop shutdown.

close(wait=False) rejects new work, discards pending calls and wakes active
awaiters with ModelCallClosed. Active provider threads continue; their late
results are discarded and their reservations remain held until they finish.
Closing cannot kill threads or guarantee immediate interpreter exit. Python
still joins executor threads at exit. The service must be stopped externally if a provider never
returns. A closed process owner is replaced only after its workers finish.

The cumulative counters separate what the reservation did from who gave up
(#974). ``abandoned_total`` counts reservations still held in ``_active`` when
their awaiter left or shutdown ran; it follows the ``abandoned`` gauge, so at
the dispatch boundary it is best effort: a caller timeout may observe the
reservation before the worker releases it (counted) or after (not counted) even
though inference never started. ``cancelled_total`` counts caller
cancellations of running or pending calls, not a ``CancelledError`` raised by a
provider, which remains a provider failure. ``closed_total`` counts only calls
that actually received ``ModelCallClosed``; an already terminal call is never
recounted.
"""

from __future__ import annotations

import asyncio
import atexit
import contextvars
import math
import time
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from threading import RLock
from typing import Any, TypeVar, cast

from acessilia_core.agents.model_calls import (
    ModelCallClosed,
    ModelCallRejected,
    ModelCallTimeout,
)
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_MODEL_CALL_ABANDONED,
    LOG_MODEL_CALL_EXPIRED,
    LOG_MODEL_CALL_REJECTED,
    LOG_MODEL_CALL_STATE,
    MSG_MODEL_CALL_CLOSED,
    MSG_MODEL_CALL_DEADLINE,
    MSG_MODEL_CALL_FULL,
)
from acessilia_core.logger import logger
from backend.services.model_call_metrics import model_call_metrics

T = TypeVar("T")


@dataclass(frozen=True)
class ModelCallLimits:
    workers: int
    max_pending: int

    def __post_init__(self):
        if self.workers < 1 or self.max_pending < 0:
            raise ValueError("Model-call workers must be positive and pending capacity nonnegative")


@dataclass
class _Call:
    call: Callable[[], Any] | None
    context: contextvars.Context
    deadline: float
    label: str
    submitted: float = field(default_factory=time.monotonic)
    result: Future = field(default_factory=Future)
    started: float | None = None
    abandoned: bool = False
    expired: bool = False


class ModelCallExecutor:
    def __init__(self, limits: ModelCallLimits):
        self.limits = limits
        self._pool = ThreadPoolExecutor(max_workers=limits.workers, thread_name_prefix="model-call")
        self._lock = RLock()
        self._active: dict[int, _Call] = {}
        self._pending: OrderedDict[int, _Call] = OrderedDict()
        self._closed = False
        self._started_at = time.monotonic()
        self._submitted = 0
        self._admitted = 0
        self._completed = 0
        self._failed = 0
        self._rejected_capacity = 0
        self._rejected_closed = 0
        self._expirations = 0
        self._abandoned_total = 0
        self._cancelled_total = 0
        self._closed_total = 0

    def snapshot(self) -> dict[str, int | bool | float]:
        with self._lock:
            return {
                "active": len(self._active), "pending": len(self._pending),
                "abandoned": sum(c.abandoned for c in self._active.values()),
                "rejections": self._rejected_capacity + self._rejected_closed,
                "expirations": self._expirations,
                "closed": self._closed,
                "workers": self.limits.workers,
                "max_pending": self.limits.max_pending,
                "uptime_seconds": round(time.monotonic() - self._started_at, 3),
                "submitted": self._submitted,
                "admitted": self._admitted,
                "completed": self._completed,
                "failed": self._failed,
                "rejected_capacity": self._rejected_capacity,
                "rejected_closed": self._rejected_closed,
                "abandoned_total": self._abandoned_total,
                "cancelled_total": self._cancelled_total,
                "closed_total": self._closed_total,
            }

    def record_admission_retry(self, *, kind: str, recovered: bool = False) -> None:
        """Count a retry, or its recovery, after a local rejection (#829)."""
        model_call_metrics.record_admission_retry(kind=kind, recovered=recovered)

    def _log(self, message: str, label: str, *, warning: bool = False, **fields: Any):
        values: dict[str, Any] = self.snapshot()
        values.update(fields, label=label)
        (logger.warning if warning else logger.debug)(t(message).format(**values))

    async def run(self, call: Callable[[], T], *, timeout: float, label: str) -> T:
        # Absolute monotonic time also lets a worker refuse an expired call
        # when its caller's event loop is delayed and has not processed a timer.
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError("A model call requires a finite nonnegative timeout")
        submitted = time.monotonic()
        entry = _Call(call, contextvars.copy_context(), submitted + timeout, label, submitted=submitted)
        rejected = None
        closed = False
        with self._lock:
            self._submitted += 1
            if self._closed:
                # Lifecycle, not capacity pressure: a deploy or shutdown must
                # not inflate the admission-rejection signal (#829).
                self._rejected_closed += 1
                self._closed_total += 1
                rejected = MSG_MODEL_CALL_CLOSED
                closed = True
            elif (
                len(self._active) >= self.limits.workers
                and len(self._pending) >= self.limits.max_pending
            ):
                self._rejected_capacity += 1
                rejected = MSG_MODEL_CALL_FULL
            elif len(self._active) < self.limits.workers:
                self._dispatch(entry)
                self._admitted += 1
            else:
                self._pending[id(entry)] = entry
                self._admitted += 1
        if rejected is not None:
            self._log(LOG_MODEL_CALL_REJECTED, label, warning=True)
            error = ModelCallClosed if closed else ModelCallRejected
            raise error(t(rejected))
        wrapped = asyncio.wrap_future(entry.result)
        # An awaiter can disappear just as a provider fails. Consume a late
        # exception even in that race; it must never publish an abandoned result.
        wrapped.add_done_callback(lambda f: None if f.cancelled() else f.exception())
        timer = asyncio.timeout(max(0, entry.deadline - time.monotonic()))
        try:
            async with timer:
                return await asyncio.shield(wrapped)
        except TimeoutError:
            if not timer.expired():
                raise  # The provider's TimeoutError keeps its original cause.
            self._abandon(entry, expired=True)
            raise ModelCallTimeout(t(MSG_MODEL_CALL_DEADLINE).format(seconds=timeout)) from None
        except asyncio.CancelledError:
            # A provider may raise CancelledError of its own; _invoke then
            # publishes it as a provider failure. Only a cancellation requested
            # on the awaiter's task is a caller cancellation (#974 review).
            self._abandon_if_caller_cancelled(entry)
            raise

    def _dispatch(self, entry: _Call):
        self._active[id(entry)] = entry
        try:
            # Never expose this future to asyncio cancellation. The reservation
            # is released by _invoke, including a cancelled pre-start wrapper.
            self._pool.submit(entry.context.run, self._invoke, entry)
        except BaseException:
            self._active.pop(id(entry), None)
            entry.call = None
            raise

    def _invoke(self, entry: _Call):
        expired = False
        completed = False
        value: Any = None
        failure: BaseException | None = None
        try:
            with self._lock:
                if entry.abandoned or self._closed:
                    return
                if time.monotonic() >= entry.deadline:
                    expired = self._expire(entry)
                else:
                    entry.started = time.monotonic()
                    call = entry.call
            if entry.started is None:
                if expired:
                    self._log_expired(entry)
                return
            self._log(LOG_MODEL_CALL_STATE, entry.label, event="started",
                      queue_wait=entry.started - entry.submitted, execution=0)
            try:
                value = cast(Callable[[], Any], call)()
            except BaseException as error:
                # A worker is an exception-transfer boundary, like
                # concurrent.futures: even SystemExit/CancelledError must reach
                # the awaiter. Otherwise its result stays unresolved until the
                # deadline. This does not suppress the provider's exception.
                failure = error
            completed = True
        finally:
            expired_pending = []
            with self._lock:
                entry.call = None
                self._active.pop(id(entry), None)
                while self._pending and not self._closed and len(self._active) < self.limits.workers:
                    _, pending = self._pending.popitem(last=False)
                    if time.monotonic() >= pending.deadline:
                        if self._expire(pending):
                            expired_pending.append(pending)
                        pending.call = None
                    else:
                        self._dispatch(pending)
                # Publish only after releasing the completed reservation, so
                # a caller can immediately submit its next attempt, even with
                # a zero pending budget. Abandoned results stay cancelled.
                if completed and not entry.result.done():
                    if failure is not None:
                        entry.result.set_exception(failure)
                        self._failed += 1
                    else:
                        entry.result.set_result(value)
                        self._completed += 1
            self._log(LOG_MODEL_CALL_STATE, entry.label, event="finished",
                      queue_wait=(entry.started or time.monotonic()) - entry.submitted,
                      execution=time.monotonic() - entry.started if entry.started else 0)
            for pending in expired_pending:
                self._log_expired(pending)

    def _expire(self, entry: _Call):
        changed = not entry.expired
        if not entry.expired:
            entry.expired = True
            self._expirations += 1
        if not entry.result.done():
            entry.result.set_exception(ModelCallTimeout(t(MSG_MODEL_CALL_DEADLINE).format(
                seconds=entry.deadline - entry.submitted)))
        return changed

    def _log_expired(self, entry: _Call):
        self._log(LOG_MODEL_CALL_EXPIRED, entry.label, warning=True,
                  queue_wait=(entry.started or time.monotonic()) - entry.submitted)

    def _abandon_if_caller_cancelled(self, entry: _Call):
        """Abandon only a cancellation requested on the awaiter's task.

        A provider can raise ``CancelledError`` too; ``_invoke`` publishes that
        as a provider failure, so the exception type alone is not evidence of a
        caller cancellation (#974 review).
        """
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            self._abandon(entry, expired=False)

    def _abandon(self, entry: _Call, *, expired: bool):
        changed = False
        with self._lock:
            # "Running" is a worker reservation still held, matching the
            # abandoned gauge; it does not require inference to have started.
            running = id(entry) in self._active
            first = not entry.abandoned
            entry.abandoned = True
            if first:
                if not expired:
                    self._cancelled_total += 1
                if running:
                    self._abandoned_total += 1
            if self._pending.pop(id(entry), None) is not None:
                entry.call = None
            if expired:
                # Cancel the result first: the awaiter already received the
                # timeout and must not acquire an unobserved exception.
                entry.result.cancel()
                changed = self._expire(entry)
            else:
                entry.result.cancel()
        if changed:
            self._log_expired(entry)
        self._log(LOG_MODEL_CALL_ABANDONED, entry.label, warning=True)

    def close(self, *, wait: bool = False):
        abandoned = []
        with self._lock:
            self._closed = True
            for entry in list(self._pending.values()):
                if entry.result.done():
                    # A terminal result already left this entry; close cannot
                    # publish ModelCallClosed for it (#974 review).
                    continue
                entry.call = None
                entry.abandoned = True
                entry.result.set_exception(ModelCallClosed(t(MSG_MODEL_CALL_CLOSED)))
                self._closed_total += 1
            self._pending.clear()
            for entry in self._active.values():
                if entry.result.done():
                    # The worker or the caller's timer already resolved it
                    # (a dispatched call expired before it started, for
                    # example). It is not a shutdown abandonment or closure.
                    continue
                if not entry.abandoned:
                    abandoned.append(entry)
                    self._abandoned_total += 1
                    self._closed_total += 1
                entry.abandoned = True
                entry.result.set_exception(ModelCallClosed(t(MSG_MODEL_CALL_CLOSED)))
        for entry in abandoned:
            self._log(LOG_MODEL_CALL_ABANDONED, entry.label, warning=True)
        self._pool.shutdown(wait=wait)


_owner: ModelCallExecutor | None = None
_owner_lock = RLock()


def get_model_calls() -> ModelCallExecutor:
    """The application owner; read capacity settings only when starting it.

    Revalidates first, so a construction-derived ``MODEL_CALL_MAX_PENDING``
    left stale by a later change to its inputs cannot be read into a new
    owner (#935, RV-01): ``revalidate()`` refreshes it in place, preserving
    an explicitly configured value. Only runs when actually (re)creating the
    owner, not on every lookup, and never resizes an active executor.
    """
    global _owner
    with _owner_lock:
        if _owner is None or (_owner.snapshot()["closed"] and not _owner.snapshot()["active"]):
            from backend.config.settings import settings
            settings.revalidate()
            _owner = ModelCallExecutor(ModelCallLimits(settings.model_call_workers, settings.model_call_max_pending))
        return _owner


def current_model_calls_owner() -> ModelCallExecutor | None:
    """The current owner, without creating or replacing it (#829 review)."""
    with _owner_lock:
        return _owner


def model_call_snapshot() -> dict[str, int | bool | float]:
    """A read-only owner snapshot; zeros when the process has no owner yet."""
    owner = current_model_calls_owner()
    if owner is not None:
        return owner.snapshot()
    from backend.config.settings import settings

    return {
        "active": 0,
        "pending": 0,
        "abandoned": 0,
        "rejections": 0,
        "expirations": 0,
        "closed": True,
        "workers": settings.model_call_workers,
        "max_pending": settings.model_call_max_pending,
        "uptime_seconds": 0.0,
        "submitted": 0,
        "admitted": 0,
        "completed": 0,
        "failed": 0,
        "rejected_capacity": 0,
        "rejected_closed": 0,
        "abandoned_total": 0,
        "cancelled_total": 0,
        "closed_total": 0,
    }


def shutdown_model_calls():
    with _owner_lock:
        if _owner is not None:
            _owner.close(wait=False)


atexit.register(shutdown_model_calls)
