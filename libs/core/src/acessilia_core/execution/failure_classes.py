"""Which method failures leave the method eligible (#640 PL-04).

The executor records a ``failed`` attempt, projected as ``(tried o m)``, for
a semantic failure, invalid provider output (ADR-0040), a permanent
incompatibility and a cancellation (#1003). A transient unavailability is not
evidence about the method: it records no attempt, and the failure budget
bounds its retries (``failure_kind="provider_unavailable"``).
"""

from __future__ import annotations

from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.execution.models import MethodFailureKind
from acessilia_sdk.toolbox import (
    ToolboxProviderUnavailable,
    ToolboxTimeout,
    ToolboxUnavailable,
)


def transiently_unavailable(exc: BaseException) -> bool:
    """A Toolbox timeout or unavailable provider, and nothing else.

    ``ToolboxUnavailable`` qualifies only when every cause is itself one: with
    any other cause (a contract violation, an unmapped server error) the SDK
    does not assert unavailability, and neither does the executor. A
    cancellation, an operation-wait timeout or an authority refusal is none of
    these types (#1003, ADR-0035, #639).
    """
    if isinstance(exc, ToolboxUnavailable):
        return bool(exc.causes) and all(transiently_unavailable(cause) for _, cause in exc.causes)
    return isinstance(exc, (ToolboxTimeout, ToolboxProviderUnavailable))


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
