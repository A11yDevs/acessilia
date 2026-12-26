"""PL-04 of #640: cause-aware eligibility and bounded replanning budgets.

The executor classifies the failure of an obligation step before deciding
whether its method counts as ``tried``:

- transient unavailability, only when provably before admission (a connect
  timeout or connect error): not ``tried``; the obligation stays ``pending``
  and the step is deferred under the failure budget (``max_replans``), never
  the discovery one;
- a timeout or transport failure after the request left the client, or a
  502, 503 or 504 answer to an operation call (except the pre-admission 503):
  an uncertain outcome; no attempt, no retry, no replan: the run suspends for
  recovery by the operation identity (``ToolboxRecoveryRequired``);
- semantic rejection and invalid provider output (ADR-0040): ``tried``;
- permanent incompatibility (the Toolbox does not publish, know or bind the
  capability): ``tried``, so the binding is excluded for the obligation;
- cancellation (#1003): terminal, never a retry, fallback or replan.

The two budgets stay separate and finite (``max_replans=2``,
``max_discovery_replans=3``); the plan checkpoint keeps their counters,
their limits and the deferrals, so a restart cannot reset them.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from core_config_support import core_config
from pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    build_orchestrator,
)
from test_changed_obligations import _run, _Store

from acessilia_core.execution.executor import ExecutorAgent, MethodRegistry
from acessilia_core.execution.models import MethodResult
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.checkpointing import RunCheckpoints
from acessilia_core.pipeline.dual_extraction import DualFusionUnavailable
from acessilia_core.pipeline.obligations import replan_roots
from acessilia_core.pipeline.orchestrator import (
    DEFAULT_MAX_DISCOVERY_REPLANS,
    PddlAccessibilityOrchestrator,
)
from acessilia_core.planning import toolbox_gate
from acessilia_core.planning.catalogue_refresh import refresh_trigger
from acessilia_core.planning.domain_bundle import DomainBundle
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import PHASE_PLAN, NoRegionCache, RunPorts
from acessilia_sdk.toolbox import (
    ToolboxCapabilityNotFound,
    ToolboxContractViolation,
    ToolboxError,
    ToolboxIncompatibleEndpoint,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderNotBound,
    ToolboxProviderNotFound,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
    ToolboxUnavailable,
    raise_for_error,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

PRIMARY = "vision-description"
ALTERNATIVE = "human-review"


def _manifest() -> ProcessingManifest:
    obligation = build_obligation("review-structure", ["a"], [PRIMARY, ALTERNATIVE])
    obligation.method_costs = {PRIMARY: 1, ALTERNATIVE: 100}
    return build_manifest([build_element("a", "paragraph", text="a")], [obligation])


def _obligation(manifest: ProcessingManifest, obligation_id: str = "o-1"):
    return next(item for item in manifest.obligations if item.id == obligation_id)


def _plan(manifest: ProcessingManifest):
    _, plan = PlannerAgent().plan(manifest)
    return plan


def _step(report, obligation_id: str = "o-1"):
    return next(step for step in report.steps if step.obligation_id == obligation_id)


def _executor(handler) -> ExecutorAgent:
    registry = MethodRegistry()
    registry.register(PRIMARY, handler)
    registry.register(ALTERNATIVE, lambda _m, _o: MethodResult(success=True, validated=True))
    return ExecutorAgent(registry, domain=DomainBundle.load())


def _raising(exc: Exception):
    def handler(_manifest: ProcessingManifest, _obligation_id: str) -> MethodResult:
        raise exc

    return handler


def _execute(exc: Exception):
    manifest = _manifest()
    return _executor(_raising(exc)).execute(_plan(manifest), manifest)


def _caused(exc: Exception, cause: BaseException) -> Exception:
    """``exc`` as the SDK raises it: ``raise exc from cause``."""
    exc.__cause__ = cause
    return exc


def _connect_timeout() -> Exception:
    return _caused(ToolboxTimeout("connect timed out"), httpx.ConnectTimeout("connect"))


def _connect_error() -> Exception:
    return _caused(ToolboxProviderUnavailable("refused"), httpx.ConnectError("refused"))


#: Provably before admission: the connection was never established.
TRANSIENT = [
    pytest.param(_connect_timeout(), id="connect-timeout"),
    pytest.param(_connect_error(), id="connect-error"),
    pytest.param(
        ToolboxUnavailable([("http://a", _connect_timeout()), ("http://b", _connect_error())]),
        id="every-endpoint-unreachable",
    ),
]

#: After the request left the client: the outcome is uncertain.
UNCERTAIN = [
    pytest.param(_caused(ToolboxTimeout("read timed out"), httpx.ReadTimeout("read")), id="read-timeout"),
    pytest.param(_caused(ToolboxTimeout("write timed out"), httpx.WriteTimeout("write")), id="write-timeout"),
    pytest.param(_caused(ToolboxProviderUnavailable("reset"), httpx.ReadError("reset")), id="read-error"),
    pytest.param(
        _caused(ToolboxProviderUnavailable("protocol"), httpx.RemoteProtocolError("eof")),
        id="remote-protocol-error",
    ),
    pytest.param(
        ToolboxUnavailable([
            ("http://a", _connect_timeout()),
            ("http://b", _caused(ToolboxTimeout("read"), httpx.ReadTimeout("read"))),
        ]),
        id="one-endpoint-after-submission",
    ),
]


# Eligibility: which failures mark the method tried.


@pytest.mark.parametrize("exc", TRANSIENT)
def test_transient_unavailability_does_not_mark_the_method_tried(exc) -> None:
    """Regression: a timeout or an unavailable provider used to be recorded as
    a ``failed`` attempt, projected as ``(tried o m)``, so the replan never
    ran the method again and fell back to the alternative."""
    updated, report = _execute(exc)

    step = _step(report)
    assert step.status == "failed"
    assert step.failure_kind == "provider_unavailable"
    assert type(exc).__name__ in (step.message or "")
    assert report.status == "replan-required"

    obligation = _obligation(updated)
    assert obligation.status == "pending"
    assert obligation.attempts == []
    replanned = next(item for item in _plan(updated).steps if item.obligation_id == "o-1")
    assert replanned.method == PRIMARY


@pytest.mark.parametrize("exc", UNCERTAIN)
def test_a_failure_after_submission_suspends_without_marking_the_method_tried(exc) -> None:
    """Regression: a read timeout or a transport failure after the request
    left the client may hide an admitted operation; it is not retried, not
    replanned and not a method failure."""
    manifest = _manifest()
    with pytest.raises(ToolboxRecoveryRequired) as raised:
        _executor(_raising(exc)).execute(_plan(manifest), manifest)

    assert raised.value.reason == "uncertain_outcome"
    assert raised.value.__cause__ is exc


def test_a_wait_timeout_suspends_the_run() -> None:
    """RV-01 (#1320): the admitted operation may still be running."""
    exc = ToolboxOperationWaitTimeout("late")
    manifest = _manifest()
    with pytest.raises(ToolboxRecoveryRequired) as raised:
        _executor(_raising(exc)).execute(_plan(manifest), manifest)
    assert (raised.value.reason, raised.value.__cause__) == ("operation_wait_timeout", exc)


def test_a_read_timeout_on_execute_neither_re_executes_nor_replans(monkeypatch, tmp_path) -> None:
    calls: list[str] = []
    alternative: list[str] = []
    orchestrator = build_orchestrator(max_replans=2)

    def read_timeout(_manifest: ProcessingManifest, obligation_id: str) -> MethodResult:
        calls.append(obligation_id)
        raise _caused(
            ToolboxTimeout("Timeout ao executar math.recognize via Toolbox"),
            httpx.ReadTimeout("read"),
        )

    orchestrator.executor.registry.register(PRIMARY, read_timeout)
    orchestrator.executor.registry.register(
        ALTERNATIVE,
        lambda _m, o: alternative.append(o) or MethodResult(success=True, validated=True),
    )
    store = _Store()
    ports = RunPorts(region_cache=NoRegionCache(), checkpoints=store, operations=None)

    with pytest.raises(ToolboxRecoveryRequired):
        _run(orchestrator, _manifest(), tmp_path, monkeypatch, ports=ports)

    assert calls == ["o-1"]
    assert alternative == []
    plan_state = store.payloads[PHASE_PLAN]
    assert (plan_state["replans"], plan_state["discoveries"]) == (0, 0)


def _sdk_answer(response: httpx.Response) -> Exception:
    """The error the SDK raises for an answer to an operation call."""
    try:
        raise_for_error(response, "vision-description", operation=True)
    except ToolboxError as exc:
        return exc
    raise AssertionError("the answer was not an error")


PRE_ADMISSION = {"admission_committed": False, "refusal_stage": "pre_admission"}


@pytest.mark.parametrize(
    "response",
    [
        pytest.param(
            httpx.Response(504, json={"code": "provider_timeout", "message": "slow"}),
            id="504-provider-timeout",
        ),
        pytest.param(httpx.Response(503, json={"message": "busy"}), id="503-without-marker"),
        pytest.param(httpx.Response(502, json={"message": "gateway"}), id="502-gateway"),
    ],
)
def test_an_http_answer_after_the_call_is_an_uncertain_outcome(response) -> None:
    """Regression (#640 PL-04, Architect follow-up): a 502, 503 or 504 answer to
    an operation call means the request left the client, so the outcome is
    uncertain and the run suspends for recovery by identity, not replanned."""
    exc = _sdk_answer(response)
    manifest = _manifest()
    with pytest.raises(ToolboxRecoveryRequired) as raised:
        _executor(_raising(exc)).execute(_plan(manifest), manifest)

    assert raised.value.reason == "uncertain_outcome"
    assert raised.value.__cause__ is exc


def test_a_pre_admission_503_is_transient_and_does_not_mark_the_method_tried() -> None:
    """The Toolbox's explicit pre-admission refusal: nothing was admitted, so
    the step is deferred under the failure budget like a connect failure."""
    exc = _sdk_answer(httpx.Response(
        503, json={"code": "operation_authority_unavailable", "details": PRE_ADMISSION},
    ))
    updated, report = _execute(exc)

    assert _step(report).failure_kind == "provider_unavailable"
    assert report.status == "replan-required"
    assert _obligation(updated).attempts == []
    replanned = next(item for item in _plan(updated).steps if item.obligation_id == "o-1")
    assert replanned.method == PRIMARY


def test_a_provider_execution_failure_on_502_marks_the_method_tried() -> None:
    """502 ``provider_execution_failed`` is the provider failing on the document
    (#608): an ordinary method failure, not an uncertain outcome."""
    exc = _sdk_answer(httpx.Response(502, json={"code": "provider_execution_failed"}))
    updated, report = _execute(exc)

    assert _step(report).failure_kind is None
    assert [(item.method, item.status) for item in _obligation(updated).attempts] == [(PRIMARY, "failed")]
    assert next(item for item in _plan(updated).steps if item.obligation_id == "o-1").method == ALTERNATIVE


def test_a_nested_failover_of_connect_errors_is_transient() -> None:
    """A dual-fusion provider with several endpoints reports a nested
    ``ToolboxUnavailable``; when every leaf failed before sending, the step is
    still transient and the method is not marked tried."""
    nested = ToolboxUnavailable([
        ("http://a", _connect_timeout()),
        ("http://b", _connect_error()),
    ])
    exc = DualFusionUnavailable({"docling": nested, "mineru": _connect_error()})
    updated, report = _execute(exc)

    assert _step(report).failure_kind == "provider_unavailable"
    assert _obligation(updated).attempts == []


def test_a_nested_failover_with_an_uncertain_leaf_suspends() -> None:
    """One uncertain leaf anywhere in the nested aggregate is enough to suspend
    for recovery; it must not hide behind the outer connect errors."""
    nested = ToolboxUnavailable([
        ("http://a", _caused(ToolboxTimeout("read timed out"), httpx.ReadTimeout("read"))),
        ("http://b", _connect_error()),
    ])
    exc = DualFusionUnavailable({"docling": nested, "mineru": _connect_error()})
    manifest = _manifest()
    with pytest.raises(ToolboxRecoveryRequired) as raised:
        _executor(_raising(exc)).execute(_plan(manifest), manifest)

    assert raised.value.reason == "uncertain_outcome"


def test_a_mixed_aggregate_with_a_non_transport_failure_marks_the_method_tried() -> None:
    """A connect error beside a contract violation is not transient: the
    provider answered outside its contract, so the method counts as tried."""
    exc = DualFusionUnavailable({
        "docling": _connect_error(),
        "mineru": ToolboxContractViolation("provider answered outside its contract"),
    })
    updated, report = _execute(exc)

    assert _step(report).failure_kind is None
    assert [(item.method, item.status) for item in _obligation(updated).attempts] == [(PRIMARY, "failed")]
    assert next(item for item in _plan(updated).steps if item.obligation_id == "o-1").method == ALTERNATIVE


def test_an_unavailability_with_a_non_availability_cause_stays_an_ordinary_failure() -> None:
    """No provider completed the request, but not only for lack of one: the
    SDK does not assert unavailability, so neither does the executor."""
    exc = ToolboxUnavailable([
        ("http://a", _connect_timeout()),
        ("http://b", ToolboxError("HTTP 500")),
    ])
    updated, report = _execute(exc)

    assert _step(report).failure_kind is None
    obligation = _obligation(updated)
    assert [(item.method, item.status) for item in obligation.attempts] == [(PRIMARY, "failed")]
    assert next(item for item in _plan(updated).steps if item.obligation_id == "o-1").method == ALTERNATIVE


def test_a_semantic_rejection_marks_the_method_tried() -> None:
    updated, report = _executor(
        lambda _m, _o: MethodResult(success=False, validated=False, message="insufficient")
    ).execute(_plan(_manifest()), _manifest())

    assert _step(report).failure_kind is None
    obligation = _obligation(updated)
    assert [(item.method, item.status) for item in obligation.attempts] == [(PRIMARY, "failed")]
    assert obligation.status == "pending"  # the alternative stays eligible
    assert next(item for item in _plan(updated).steps if item.obligation_id == "o-1").method == ALTERNATIVE


def test_invalid_provider_output_marks_the_method_tried_without_a_replan() -> None:
    """ADR-0040: tried, and no implicit alternative-method replan."""
    updated, report = _execute(ToolboxProviderOutputInvalid("schema mismatch"))

    assert _step(report).failure_kind is None
    assert report.replan_required is False
    obligation = _obligation(updated)
    assert [(item.method, item.status) for item in obligation.attempts] == [(PRIMARY, "failed")]
    assert obligation.status == "failed"


@pytest.mark.parametrize(
    "exc",
    [
        ToolboxCapabilityNotFound("capability_not_found"),
        ToolboxProviderNotFound("provider_not_found"),
        ToolboxProviderNotBound("provider_not_bound"),
        ToolboxIncompatibleEndpoint("incompatible"),
    ],
    ids=["capability-not-found", "provider-not-found", "provider-not-bound", "incompatible-endpoint"],
)
def test_a_permanent_incompatibility_excludes_the_binding(exc) -> None:
    updated, report = _execute(exc)

    assert _step(report).failure_kind is None
    obligation = _obligation(updated)
    assert [(item.method, item.status) for item in obligation.attempts] == [(PRIMARY, "failed")]
    replanned = [item.method for item in _plan(updated).steps if item.obligation_id == "o-1"]
    assert replanned == [ALTERNATIVE]


def test_a_cancellation_is_not_misclassified_as_unavailability() -> None:
    """#1003: terminal for the method; no deferral, retry, fallback or replan."""
    updated, report = _execute(ToolboxOperationCancelled("operation_cancelled"))

    assert _step(report).failure_kind is None
    assert report.replan_required is False
    assert report.status == "failed"
    obligation = _obligation(updated)
    assert obligation.status == "failed"
    assert [(item.method, item.status) for item in obligation.attempts] == [(PRIMARY, "failed")]


def test_a_cancellation_never_replans_in_the_orchestrator(monkeypatch, tmp_path) -> None:
    calls: list[str] = []
    orchestrator = build_orchestrator(max_replans=2)

    def cancelled(_manifest: ProcessingManifest, obligation_id: str) -> MethodResult:
        calls.append(obligation_id)
        raise ToolboxOperationCancelled("operation_cancelled")

    alternative: list[str] = []
    orchestrator.executor.registry.register(PRIMARY, cancelled)
    orchestrator.executor.registry.register(
        ALTERNATIVE,
        lambda _m, o: alternative.append(o) or MethodResult(success=True, validated=True),
    )

    with pytest.raises(RuntimeError):
        _run(orchestrator, _manifest(), tmp_path, monkeypatch)

    assert calls == ["o-1"]
    assert alternative == []


def test_transient_unavailability_still_asks_for_a_catalogue_observation() -> None:
    """A pre-submission deferral keeps the #940 refresh point an ordinary
    Toolbox failure had; a cancellation never asks for one."""
    updated, report = _execute(_connect_timeout())
    availability = SimpleNamespace(enforced=True, requirements={PRIMARY: ("cap", "prov")})

    assert refresh_trigger(report.steps, updated, availability) == [PRIMARY]
    cancelled, cancelled_report = _execute(ToolboxOperationCancelled("operation_cancelled"))
    assert refresh_trigger(cancelled_report.steps, cancelled, availability) == []


# Budgets: separate, finite, persisted.


def test_the_budget_limits_are_unchanged() -> None:
    defaults = PddlAccessibilityOrchestrator.__init__.__kwdefaults__
    assert defaults["max_replans"] == 2
    assert defaults["max_discovery_replans"] == DEFAULT_MAX_DISCOVERY_REPLANS == 3


def test_a_recovered_provider_is_retried_with_the_same_method(monkeypatch, tmp_path) -> None:
    calls: list[str] = []
    orchestrator = build_orchestrator(max_replans=2)

    def flaky(_manifest: ProcessingManifest, obligation_id: str) -> MethodResult:
        calls.append(obligation_id)
        if len(calls) == 1:
            raise _connect_timeout()
        return MethodResult(success=True, validated=True)

    orchestrator.executor.registry.register(PRIMARY, flaky)

    _run(orchestrator, _manifest(), tmp_path, monkeypatch)

    assert calls == ["o-1", "o-1"]


@pytest.mark.parametrize(("max_replans", "executions"), [(0, 1), (2, 3)])
def test_a_connect_timeout_consumes_the_failure_budget_without_marking_tried(
    monkeypatch, tmp_path, max_replans: int, executions: int
) -> None:
    """The failure budget bounds the retries; the discovery budget does not
    extend it, and the goal stays open with its termination cause."""
    calls: list[str] = []
    orchestrator = build_orchestrator(max_replans=max_replans)

    def down(_manifest: ProcessingManifest, obligation_id: str) -> MethodResult:
        calls.append(obligation_id)
        raise _connect_timeout()

    orchestrator.executor.registry.register(PRIMARY, down)
    store = _Store()
    ports = RunPorts(region_cache=NoRegionCache(), checkpoints=store, operations=None)

    with pytest.raises(RuntimeError):
        _run(orchestrator, _manifest(), tmp_path, monkeypatch, ports=ports)

    assert len(calls) == executions
    plan_state = store.payloads[PHASE_PLAN]
    assert plan_state["replans"] == max_replans
    assert plan_state["discoveries"] == 0
    assert plan_state["max_replans"] == max_replans
    assert plan_state["max_discovery_replans"] == DEFAULT_MAX_DISCOVERY_REPLANS


def test_failure_and_discovery_budgets_alternate_and_are_persisted(monkeypatch, tmp_path) -> None:
    """A transient failure spends the failure budget; the work its recovery
    found spends the discovery budget; each counter keeps its own limit."""
    calls: list[str] = []
    orchestrator = build_orchestrator(max_replans=1)

    def handler(manifest: ProcessingManifest, obligation_id: str) -> MethodResult:
        calls.append(obligation_id)
        if obligation_id == "o-1" and calls.count("o-1") == 1:
            raise _connect_error()
        if obligation_id == "o-1":
            found = build_obligation("review-structure", ["a"], [PRIMARY, ALTERNATIVE])
            found.id = "o-found"
            found.selected = True
            found.method_costs = {PRIMARY: 1, ALTERNATIVE: 100}
            manifest.obligations.append(found)
            manifest.summary.obligation_count = len(manifest.obligations)
        return MethodResult(success=True, validated=True)

    orchestrator.executor.registry.register(PRIMARY, handler)
    store = _Store()
    ports = RunPorts(region_cache=NoRegionCache(), checkpoints=store, operations=None)

    _run(orchestrator, _manifest(), tmp_path, monkeypatch, ports=ports)

    assert calls == ["o-1", "o-1", "o-found"]
    plan_state = store.payloads[PHASE_PLAN]
    assert (plan_state["replans"], plan_state["discoveries"]) == (1, 1)
    assert plan_state["admission_deferred_ids"] == ["o-1"]


def test_a_discovery_after_the_failure_budget_does_not_retry_a_deferred_goal(
    monkeypatch, tmp_path
) -> None:
    """Independent discovery still runs once the failure budget is spent, but
    it does not bypass that budget for the unavailable goal."""
    calls: list[str] = []
    orchestrator = build_orchestrator(max_replans=0)
    unavailable = build_obligation("review-structure", ["b"], [PRIMARY, ALTERNATIVE])
    unavailable.id = "o-down"
    unavailable.method_costs = {PRIMARY: 1, ALTERNATIVE: 100}
    finder = build_obligation("review-structure", ["a"], [ALTERNATIVE])
    finder.id = "o-1"
    manifest = build_manifest(
        [build_element("a", "paragraph", text="a"), build_element("b", "heading", text="b")],
        [finder, unavailable],
    )

    def down(_manifest: ProcessingManifest, obligation_id: str) -> MethodResult:
        calls.append(f"{obligation_id}:{PRIMARY}")
        raise _connect_timeout()

    def finding(current: ProcessingManifest, obligation_id: str) -> MethodResult:
        calls.append(f"{obligation_id}:{ALTERNATIVE}")
        if obligation_id == "o-1":
            found = build_obligation("review-structure", ["a"], [ALTERNATIVE])
            found.id = "o-found"
            found.selected = True
            current.obligations.append(found)
            current.summary.obligation_count = len(current.obligations)
        return MethodResult(success=True, validated=True)

    orchestrator.executor.registry.register(PRIMARY, down)
    orchestrator.executor.registry.register(ALTERNATIVE, finding)

    with pytest.raises(RuntimeError):
        _run(orchestrator, manifest, tmp_path, monkeypatch)

    assert "o-found:human-review" in calls
    assert calls.count(f"o-down:{PRIMARY}") == 1
    assert f"o-down:{ALTERNATIVE}" not in calls


def test_a_restart_keeps_a_spent_failure_budget_and_its_transient_deferrals() -> None:
    """The restored counters and deferrals keep the unavailable goal out of a
    discovery replan, though it has no recorded attempt."""
    manifest = _manifest()
    _obligation(manifest).selected = True
    config = core_config()
    store = _Store()
    checkpoints = RunCheckpoints(store, config)
    availability = toolbox_gate.AvailabilityDecision.from_metadata({}, config.toolbox)
    asyncio.run(checkpoints.save_plan(
        _plan(manifest), None, manifest, availability, [], 2, discoveries=1,
        admission_deferred_ids={"o-1"},
        max_replans=2, max_discovery_replans=3,
    ))

    ctx = SimpleNamespace(checkpoints=checkpoints, config=config, status_callback=None)
    state = asyncio.run(build_orchestrator(max_replans=2)._load_or_build_plan(ctx, manifest))

    assert (state.replans, state.discoveries, state.admission_deferred_ids) == (2, 1, ("o-1",))
    assert _obligation(manifest).attempts == []
    assert replan_roots(manifest, failure_budget_spent=True, excluded=state.admission_deferred_ids) == []
    assert _obligation(manifest).deferred_reason == "failure-budget-exhausted"


def test_a_dual_fusion_aggregate_with_an_uncertain_failure_suspends() -> None:
    """Regression (#640 PL-04, R1): the aggregate is classified by its
    per-provider failures, so one uncertain 503 is not hidden by the other
    provider's connect error."""
    exc = DualFusionUnavailable({
        "docling": _sdk_answer(httpx.Response(503, json={"message": "busy"})),
        "mineru": _connect_error(),
    })
    manifest = _manifest()
    with pytest.raises(ToolboxRecoveryRequired) as raised:
        _executor(_raising(exc)).execute(_plan(manifest), manifest)

    assert raised.value.reason == "uncertain_outcome"
    assert raised.value.__cause__ is exc


def test_a_dual_fusion_aggregate_of_connect_errors_is_transient() -> None:
    exc = DualFusionUnavailable({"docling": _connect_error(), "mineru": _connect_error()})
    updated, report = _execute(exc)

    step = _step(report)
    assert step.failure_kind == "provider_unavailable"
    assert _obligation(updated).attempts == []
