"""Runs a causal plan and confirms each effect by observation (#934 PR 3b).

ADR-0037: a nominal effect is confirmed only by a valid observation after
execution; the executor records it and the plan does not assume it. Before
any step, the plan is checked by ``validate_causal_plan`` (the trust
boundary) and must be for the manifest as it is now.

Each step is checked against the manifest twice:

- **before**, its preconditions must hold in the observed state (the
  representation predicates ``observe_formulas`` projects, plus the policy
  facts of the problem). An earlier step may have changed what the plan
  assumed; then nothing is called, no attempt is spent, and the run stops
  with ``precondition-not-observed``;
- **after**, a capability step is confirmed when the representation atoms
  its action adds are observed and the ones it deletes are not. An action
  with no observable effect is never confirmed. A delivery (symbolic) calls
  nothing: its preconditions were just observed, and it records the
  delivery with the formula's content revision.

A handler's ``declined`` (no result, for a reason local to the target) is
kept only when the observation shows it: the action's precondition no longer
holds for that target (a recorded refusal, a lost crop, a formula that became
a picture). Otherwise it is a failure. A declined step stops the run like any
unconfirmed one.

A capability step calls the handler of its binding
(:class:`~acessilia_core.execution.causal_actions.CausalActionRegistry`)
inside the derived-write log, so a content change it makes invalidates the
results of the old content (#840). A handler states an expected failure as
its outcome (``failed``, ``unavailable``); an exception it raises is a defect,
recorded as ``error`` and never read as a capability failure. An interruption
and the Toolbox errors that must reach the caller (``PROPAGATING_ERRORS``,
ADR-0040) are neither: they leave the run with no step recorded, so the call
stays pending in the checkpoint and a resume reconciles it. Exceptions of
the journal callback and of the observation propagate: they are not the
capability's.

The first step that is not confirmed stops the run, since the rest of the
plan rests on its effect: the run then needs a replan.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal

from acessilia_core.execution.causal_actions import (
    ActionStatus,
    CausalActionRegistry,
    CausalCallInterrupted,
)
from acessilia_core.manifest.derived import (
    content_revision,
    run_with_derived_writes,
    snapshot_derived_results,
)
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.manifest.toolbox_docstruct_capabilities import PROPAGATING_ERRORS
from acessilia_core.planning.causal_formulas import (
    POLICY_PREDICATES,
    REPRESENTATION_PREDICATES,
    CausalProblem,
    manifest_digest,
    observe_formulas,
)
from acessilia_core.planning.causal_pddl import (
    Atom,
    CausalAction,
    effects,
    holds,
    read_domain,
    read_problem,
)
from acessilia_core.planning.causal_plan import (
    CausalPlan,
    CausalStep,
    validate_causal_plan,
)

StepStatus = Literal[
    "confirmed", "declined", "failed", "unavailable", "effect-not-observed", "precondition-not-observed", "error"
]
ExecutionOutcome = Literal["completed", "replan-required", "stale-plan"]


@dataclass(frozen=True)
class Delivery:
    """A confirmed delivery: the action, and the content revision it delivered."""

    action: str
    revision: str


@dataclass(frozen=True)
class CausalStepResult:
    """One executed step, as the journal records it."""

    plan_sha256: str
    index: int
    action: str
    arguments: tuple[str, ...]
    binding: str | None
    status: StepStatus
    started_at: datetime
    completed_at: datetime
    message: str = ""
    #: Whether a capability handler was called (for the call count, #1010).
    called: bool = False
    #: The representation predicates observed after the step, per element.
    observed: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class CausalExecution:
    outcome: ExecutionOutcome
    plan_sha256: str
    steps: tuple[CausalStepResult, ...] = ()
    message: str = ""
    #: Element id -> the delivery a confirmed step recorded for it.
    deliveries: dict[str, Delivery] = field(default_factory=dict)

    @property
    def failed_step(self) -> CausalStepResult | None:
        return next((step for step in self.steps if step.status != "confirmed"), None)


StepJournal = Callable[[CausalStepResult], None]
#: Called right before a capability handler runs, with the step and the
#: manifest it will change: a caller saves the pending call there (#934 PR 3c-1).
CallIntent = Callable[[CausalStep, ProcessingManifest], None]


@dataclass(frozen=True)
class _Context:
    """What every step of one plan is checked against."""

    plan: CausalPlan
    domain_actions: dict[str, CausalAction]
    symbols: dict[str, str]
    policy: frozenset[Atom]
    on_call: CallIntent | None = None


def execute_causal_plan(
    manifest: ProcessingManifest,
    plan: CausalPlan,
    problem: CausalProblem,
    registry: CausalActionRegistry,
    *,
    on_step: StepJournal | None = None,
    on_call: CallIntent | None = None,
) -> CausalExecution:
    """Run ``plan`` on ``manifest``, checking each step before and after it runs.

    ``manifest`` is changed in place by the handlers. Raises
    ``CausalPlanError`` when the plan does not pass the validator; returns
    ``stale-plan``, running nothing, when the manifest changed since the
    problem was compiled.
    """
    validate_causal_plan(plan, problem)
    if manifest_digest(manifest) != problem.manifest_sha256:
        return CausalExecution("stale-plan", plan.plan_sha256, message="the manifest changed after planning")
    domain = read_domain(problem.domain.text)
    context = _Context(
        plan, dict(domain.actions), {element_id: symbol for symbol, element_id in problem.objects.items()},
        frozenset(atom for atom in read_problem(problem.text, domain).init if atom[0] in POLICY_PREDICATES),
        on_call,
    )
    results: list[CausalStepResult] = []
    deliveries: dict[str, Delivery] = {}
    for step in plan.steps:
        result = _step(manifest, step, registry, context)
        results.append(result)
        if on_step is not None:
            on_step(result)
        if result.status != "confirmed":
            return CausalExecution("replan-required", plan.plan_sha256, tuple(results), result.message, deliveries)
        if step.binding is None:
            revisions = {element.id: content_revision(element) for element in manifest.elements
                         if element.id in step.arguments}
            deliveries.update({element_id: Delivery(step.action, revisions[element_id])
                               for element_id in step.arguments})
    return CausalExecution("completed", plan.plan_sha256, tuple(results), deliveries=deliveries)


def _step(
    manifest: ProcessingManifest, step: CausalStep, registry: CausalActionRegistry, context: _Context
) -> CausalStepResult:
    started = datetime.now(timezone.utc)
    action = context.domain_actions[step.action]
    binding = {variable: context.symbols[element_id]
               for (variable, _), element_id in zip(action.parameters, step.arguments, strict=True)}
    called = False
    if not holds(action.precondition, binding, _state(context, observe_formulas(manifest, step.arguments))):
        status: StepStatus = "precondition-not-observed"
        message = f"the precondition of {step.action} no longer holds; nothing was called"
    elif step.binding is None:
        status, message = "confirmed", ""
    else:
        called, (status, message) = _call(manifest, step, registry, context.on_call)
    observed = observe_formulas(manifest, step.arguments)
    if status == "confirmed" and step.binding is not None:
        status = _confirm(action, binding, _state(context, observed))
        if status != "confirmed":
            message = f"{message}; the effect of {step.action} was not observed".strip("; ")
    elif status == "declined" and holds(action.precondition, binding, _state(context, observed)):
        # A decline is local only when it shows: the target no longer offers the action.
        status = "failed"
        message = f"{message}; declined, but the precondition of {step.action} still holds".strip("; ")
    return CausalStepResult(
        context.plan.plan_sha256, step.index, step.action, tuple(step.arguments), step.binding, status,
        started, datetime.now(timezone.utc), message, called,
        tuple((element_id, tuple(sorted(facts))) for element_id, facts in sorted(observed.items())),
    )


def _state(context: _Context, observed: dict[str, frozenset[str]]) -> frozenset[Atom]:
    return context.policy | {
        (predicate, context.symbols[element_id]) for element_id, facts in observed.items() for predicate in facts
    }


_CALLED: dict[ActionStatus, StepStatus] = {
    "succeeded": "confirmed", "declined": "declined", "failed": "failed", "unavailable": "unavailable",
}


def _call(
    manifest: ProcessingManifest, step: CausalStep, registry: CausalActionRegistry, on_call: CallIntent | None
) -> tuple[bool, tuple[StepStatus, str]]:
    """Whether a handler was called, and how it went (``confirmed`` pending observation)."""
    assert step.binding is not None
    handler = registry.get(step.binding)
    if handler is None:
        return False, ("unavailable", f"no handler for {step.binding}")
    arguments = tuple(step.arguments)
    if on_call is not None:
        on_call(step, manifest)
    try:
        outcome = run_with_derived_writes(
            manifest, snapshot_derived_results(manifest), lambda: handler(manifest, arguments)
        )
    except CausalCallInterrupted:
        raise  # a shutdown stops the job; the pending call is reconciled on resume
    except PROPAGATING_ERRORS:
        raise  # the caller decides; the call stays pending, as in a shutdown
    except Exception as exc:  # noqa: BLE001 - recorded as a defect, never as a capability failure
        return True, ("error", f"{type(exc).__name__}: {exc}")
    return True, (_CALLED[outcome.status], outcome.message)


def _confirm(action: CausalAction, binding: dict[str, str], state: frozenset[Atom]) -> StepStatus:
    """``confirmed`` when the observed state is the one the action promises.

    PDDL applies deletions first, so an atom both deleted and added is added.
    An action with no observable effect is never confirmed.
    """
    added, deleted = effects(action.effect, binding)
    observable = {atom for atom in added | deleted if atom[0] in REPRESENTATION_PREDICATES}
    if not observable:
        return "effect-not-observed"
    return "confirmed" if all((atom in state) == (atom in added) for atom in observable) else "effect-not-observed"
