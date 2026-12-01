"""Runs a causal plan and confirms each effect by observation (#934 PR 3b).

ADR-0037: a nominal effect is confirmed only by a valid observation after
execution; the executor records it and the plan does not assume it. Before
any step, the plan is checked by ``validate_causal_plan`` (the trust
boundary) and must be for the manifest as it is now.

Each capability step calls the handler of its binding
(:class:`~acessilia_core.execution.causal_actions.CausalActionRegistry`)
inside the derived-write log, so a content change it makes invalidates the
results of the old content (#840). Then the manifest is projected again
(``observe_formulas``): the step is confirmed when the atoms its action adds
are observed and the ones it deletes are not. A symbolic step (delivery)
calls nothing; it is confirmed when its preconditions hold in the observed
state, the policy facts included.

The first step that is not confirmed stops the run, since the rest of the
plan rests on its effect: the run then needs a replan.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Literal

from acessilia_core.execution.causal_actions import ActionStatus, CausalActionRegistry
from acessilia_core.manifest.derived import (
    run_with_derived_writes,
    snapshot_derived_results,
)
from acessilia_core.manifest.models import ProcessingManifest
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

StepStatus = Literal["confirmed", "failed", "unavailable", "effect-not-observed"]
ExecutionOutcome = Literal["completed", "replan-required", "stale-plan"]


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
    #: The representation predicates observed after the step, per element.
    observed: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class CausalExecution:
    outcome: ExecutionOutcome
    plan_sha256: str
    steps: tuple[CausalStepResult, ...] = ()
    message: str = ""
    #: Element id -> the delivery action a confirmed step recorded for it.
    deliveries: dict[str, str] = field(default_factory=dict)

    @property
    def failed_step(self) -> CausalStepResult | None:
        return next((step for step in self.steps if step.status != "confirmed"), None)


StepJournal = Callable[[CausalStepResult], None]


def execute_causal_plan(
    manifest: ProcessingManifest,
    plan: CausalPlan,
    problem: CausalProblem,
    registry: CausalActionRegistry,
    *,
    on_step: StepJournal | None = None,
) -> CausalExecution:
    """Run ``plan`` on ``manifest``, confirming each step by observation.

    ``manifest`` is changed in place by the handlers. Raises
    ``CausalPlanError`` when the plan does not pass the validator; returns
    ``stale-plan``, running nothing, when the manifest changed since the
    problem was compiled.
    """
    validate_causal_plan(plan, problem)
    if manifest_digest(manifest) != problem.manifest_sha256:
        return CausalExecution("stale-plan", plan.plan_sha256, message="the manifest changed after planning")
    domain = read_domain(problem.domain.text)
    policy = frozenset(atom for atom in read_problem(problem.text, domain).init if atom[0] in POLICY_PREDICATES)
    symbols = {element_id: symbol for symbol, element_id in problem.objects.items()}
    results: list[CausalStepResult] = []
    deliveries: dict[str, str] = {}
    for step in plan.steps:
        started = datetime.now(timezone.utc)
        action = domain.actions[step.action]
        ran, message = _run(manifest, step, registry)
        observed = observe_formulas(manifest, step.arguments)
        status: StepStatus = ran if ran != "succeeded" else _confirm(action, step, symbols, observed, policy)
        if status == "effect-not-observed":
            message = f"{message}; the effect of {step.action} was not observed"
        result = CausalStepResult(
            plan.plan_sha256, step.index, step.action, tuple(step.arguments), step.binding, status,
            started, datetime.now(timezone.utc), message.strip("; "),
            tuple((element_id, tuple(sorted(facts))) for element_id, facts in sorted(observed.items())),
        )
        results.append(result)
        if on_step is not None:
            on_step(result)
        if status != "confirmed":
            return CausalExecution("replan-required", plan.plan_sha256, tuple(results), message, deliveries)
        if step.binding is None:
            deliveries.update({element_id: step.action for element_id in step.arguments})
    return CausalExecution("completed", plan.plan_sha256, tuple(results), deliveries=deliveries)


def _run(
    manifest: ProcessingManifest, step: CausalStep, registry: CausalActionRegistry
) -> tuple[ActionStatus, str]:
    if step.binding is None:
        return "succeeded", ""
    handler = registry.get(step.binding)
    if handler is None:
        return "unavailable", f"no handler for {step.binding}"
    arguments = tuple(step.arguments)
    try:
        outcome = run_with_derived_writes(
            manifest, snapshot_derived_results(manifest), lambda: handler(manifest, arguments)
        )
    except Exception as exc:  # noqa: BLE001 - a handler failure is a step outcome, not a crash
        return "failed", f"{type(exc).__name__}: {exc}"
    return outcome.status, outcome.message


def _confirm(
    action: CausalAction,
    step: CausalStep,
    symbols: dict[str, str],
    observed: dict[str, frozenset[str]],
    policy: frozenset[Atom],
) -> StepStatus:
    """``confirmed`` when the observed state is the one the action promises."""
    binding = {variable: symbols[element_id] for (variable, _), element_id in zip(
        action.parameters, step.arguments, strict=True)}
    state = policy | {
        (predicate, symbols[element_id]) for element_id, facts in observed.items() for predicate in facts
    }
    if step.binding is None:
        # A delivery calls nothing: it holds when its preconditions are observed.
        return "confirmed" if holds(action.precondition, binding, state) else "effect-not-observed"
    # The observable part of the effect: what the action adds or deletes on
    # representation predicates must be what the manifest now shows. PDDL
    # applies deletions first, so an atom both deleted and added is added.
    added, deleted = effects(action.effect, binding)
    observable = {atom for atom in added | deleted if atom[0] in REPRESENTATION_PREDICATES}
    ok = all((atom in state) == (atom in added) for atom in observable)
    return "confirmed" if ok else "effect-not-observed"
