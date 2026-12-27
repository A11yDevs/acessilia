"""Which method failures leave the method eligible (#640 PL-04).

The executor records a ``failed`` attempt, projected as ``(tried o m)``, for
a semantic failure, invalid provider output (ADR-0040), a permanent
incompatibility and a cancellation (#1003). Two Toolbox failures record none:

- **transient**, provably before admission: the connection was never
  established (a connect timeout or connect error, the SDK's
  ``sent_before_failure``). It says
  nothing of the method, and the failure budget bounds its retries
  (``failure_kind="provider_unavailable"``);
- **uncertain**, after the request left the client: a read or write timeout,
  a read error, a protocol error. The operation may have been admitted, so
  nothing retries or replans for it; the run suspends for recovery by the
  operation identity (``ToolboxRecoveryRequired``, PL-03).

An HTTP answer to an operation call (502, 503 or 504, other than
``provider_execution_failed`` and the pre-admission 503) is an uncertain
outcome, classified by the SDK's ``sent_before_failure``; the pre-admission 503
is transient, and any other HTTP answer keeps its ordinary policy.
"""

from __future__ import annotations

from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.execution.models import MethodFailureKind
from acessilia_core.pipeline.dual_extraction import DualFusionUnavailable
from acessilia_sdk.toolbox import ToolboxUnavailable
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationWaitTimeout,
    sent_before_failure,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired


def _causes(exc: BaseException) -> list[BaseException]:
    """One failure per endpoint or provider, opened recursively: a failover's
    causes, a dual fusion's per-provider failures (each of which may itself be
    a failover, #640 PL-04 follow-up), or the failure itself."""
    if isinstance(exc, ToolboxUnavailable):
        return [leaf for _, cause in exc.causes for leaf in _causes(cause)]
    if isinstance(exc, DualFusionUnavailable):
        return [leaf for failure in exc.failures.values() for leaf in _causes(failure)]
    return [exc]


def transiently_unavailable(exc: BaseException) -> bool:
    """Every endpoint failed before the request was sent."""
    causes = _causes(exc)
    return bool(causes) and all(sent_before_failure(cause) is False for cause in causes)


def uncertain_outcome(exc: BaseException) -> bool:
    """Some endpoint failed in transport after the request may have left."""
    return any(sent_before_failure(cause) is True for cause in _causes(exc))


def recovery_suspension(exc: BaseException) -> ToolboxRecoveryRequired | None:
    """The suspension that replaces a failure whose operation may still be
    running, or ``None``: an uncertain outcome, or a synchronous wait that
    ended before the admitted operation did."""
    if isinstance(exc, ToolboxOperationWaitTimeout):
        return ToolboxRecoveryRequired("operation_wait_timeout", http_status=504)
    return ToolboxRecoveryRequired("uncertain_outcome") if uncertain_outcome(exc) else None


def deferred_failure_kind(exc: BaseException) -> MethodFailureKind | None:
    """The ``failure_kind`` of a raised failure that leaves the method
    eligible, or ``None`` when the method counts as tried.

    A local admission rejection never reached the provider (#828); a closed
    runner is lifecycle, not capacity, and stays a failure (#590 review).
    """
    if isinstance(exc, ModelCallRejected) and not isinstance(exc, ModelCallClosed):
        return "admission_rejected"
    if transiently_unavailable(exc):
        return "provider_unavailable"
    return None
