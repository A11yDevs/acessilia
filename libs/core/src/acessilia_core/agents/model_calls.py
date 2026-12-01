"""The execution port for synchronous model calls, owned by the application.

Agents accept a runner by composition. A scope supplies the same dependency
to legacy pipeline constructors and across transient event loops; it owns no
threads and reads no settings. A standalone caller supplies its own runner.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Protocol, TypeVar

from acessilia_core.logger import logger

T = TypeVar("T")


class ModelCallTimeout(TimeoutError):
    """The overall call deadline expired, including admission/worker wait."""


class ModelCallRejected(RuntimeError):
    """Execution capacity is full: local admission pressure, not provider health.

    Callers must not count it against a provider breaker, and may retry it once
    as they do a timeout. A closed runner uses the ``ModelCallClosed`` subtype.
    """


class ModelCallClosed(ModelCallRejected):
    """The application closed the runner: lifecycle, not capacity pressure.

    A closed runner rejects every new call and wakes pending/active awaiters.
    This subtype lets callers separate the shutdown path from a transient
    admission rejection: it is not retried and not recorded as a retryable
    object degradation (#590 review).
    """


class ModelCallRunner(Protocol):
    async def run(self, call: Callable[[], T], *, timeout: float, label: str) -> T:
        """Execute one attempt off the caller's event-loop thread.

        Cancellation never joins an abandoned thread.
        """


class AdmissionRetryObserver(Protocol):
    """Optional process counters a runner may expose for admission retries.

    The agent calls :func:`record_admission_retry` with ``recovered=False``
    when a retry is submitted and with ``recovered=True`` when it gets an
    answer; a runner that does not implement the method stays a pure executor
    (#829).
    """

    def record_admission_retry(
        self, *, kind: str, recovered: bool = False
    ) -> None:
        """Record one admission retry, or the recovery of a rejected call."""


def record_admission_retry(
    runner: ModelCallRunner, *, kind: str, recovered: bool = False
) -> None:
    """Tell ``runner`` about an admission retry, if it counts them."""
    record = getattr(runner, "record_admission_retry", None)
    if not callable(record):
        return
    try:
        record(kind=kind, recovered=recovered)
    except Exception:  # noqa: BLE001 - metrics are best effort, never a run failure
        logger.opt(exception=True).debug("admission metrics observer failed; ignored")


class AdmissionRetryTracker:
    """Wrap a runner to count admission retries and their recoveries (#829).

    The agent keeps its own retry budget and sleep; this wrapper observes the
    calls. A retry is counted when the next call is actually submitted after a
    ``ModelCallRejected``, so a rejection the agent does not retry is not
    counted; a recovery is counted when that retry returns an answer. A closed
    runner is lifecycle and is never counted as admission pressure.
    """

    def __init__(self, runner: ModelCallRunner, *, kind: str) -> None:
        self._runner = runner
        self._kind = kind
        self._retry_pending = False
        self._recovering = False

    async def run(self, call: Callable[[], T], *, timeout: float, label: str) -> T:
        if self._retry_pending:
            self._retry_pending = False
            self._recovering = True
            record_admission_retry(self._runner, kind=self._kind, recovered=False)
        try:
            result = await self._runner.run(call, timeout=timeout, label=label)
        except ModelCallClosed:
            self._recovering = False
            raise
        except ModelCallRejected:
            self._recovering = False
            self._retry_pending = True
            raise
        if self._recovering:
            self._recovering = False
            record_admission_retry(self._runner, kind=self._kind, recovered=True)
        return result


_runner: ContextVar[ModelCallRunner | None] = ContextVar("model_call_runner", default=None)


def current_model_calls() -> ModelCallRunner:
    runner = _runner.get()
    if runner is None:
        raise RuntimeError("A model-call runner must be supplied by the application")
    return runner


@contextmanager
def model_call_scope(runner: ModelCallRunner) -> Iterator[None]:
    token = _runner.set(runner)
    try:
        yield
    finally:
        _runner.reset(token)
