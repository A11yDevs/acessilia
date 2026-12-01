"""The causal profile's closed loop: plan, execute, observe, replan within bounds (#934 PR 3b).

Each round plans the formula pilot from the manifest as it is now, runs the
plan (``execute_causal_plan``, which confirms every effect by observation)
and ends the job, or plans again:

- a capability that could not serve (``unavailable``) leaves the catalogue
  snapshot for the rest of the job: its availability changed;
- a capability that failed, or whose effect was not observed, spends one
  attempt; at ``attempt_budget`` it leaves the snapshot too. Without the full
  route, degraded delivery is planned when the policy allows it, as the
  composition and the facts state (ADR-0037); the loop orders nothing;
- a plan carried out while a goal is still open (a result made stale, a
  formula found) is a discovery.

Every replan counts toward ``max_replans``. A capability with no handler in
the registry is not offered at all, as the 2.4 profile leaves out methods
without a handler. Budgets, attempts and the snapshot are Python policy;
what to call, and in which order, is the plan's.

The report gives each formula of the manifest a final status from the last
observation: ``delivered`` (MathML and speech), ``delivered-degraded`` (its
LaTeX, under the policy), or ``pending``. A formula classified ``unresolved``
is outside the pilot's goals and stays ``pending`` for human review, so an
empty plan never reads as full accessibility (#1012). Nothing here is wired
into the runtime (#934 PR 3c).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal, Protocol

from acessilia_core.execution.causal_actions import CausalActionRegistry
from acessilia_core.execution.causal_executor import (
    CausalExecution,
    StepJournal,
    execute_causal_plan,
)
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.causal_engine import CausalPlanningResult
from acessilia_core.planning.causal_formulas import observe_formulas, pilot_formulas

LoopOutcome = Literal[
    "completed", "unsolvable", "search-incomplete", "resource-limit", "invalid-plan", "error", "replan-limit"
]
FormulaStatus = Literal["delivered", "delivered-degraded", "pending"]
DEGRADED_DELIVERY = "deliver-formula-degraded"
#: A planning outcome without a plan ends the loop with the same name.
_NO_PLAN: Mapping[str, LoopOutcome] = MappingProxyType({
    "unsolvable": "unsolvable",
    "search-incomplete": "search-incomplete",
    "resource-limit": "resource-limit",
    "invalid-plan": "invalid-plan",
    "error": "error",
})


class CausalPlanner(Protocol):
    """What the loop needs from a planner: ``CausalPlanningEngine.plan``."""

    def plan(
        self, manifest: ProcessingManifest, *, offered: Iterable[str], allow_degraded_delivery: bool
    ) -> CausalPlanningResult: ...


@dataclass(frozen=True)
class CausalRound:
    planning: CausalPlanningResult
    #: The snapshot the round planned under.
    offered: frozenset[str]
    execution: CausalExecution | None = None


@dataclass(frozen=True)
class CausalRunReport:
    outcome: LoopOutcome
    rounds: tuple[CausalRound, ...]
    #: Capability ref -> why it left the snapshot (``no-handler``,
    #: ``unavailable``, ``attempts-exhausted``).
    withdrawn: Mapping[str, str]
    #: Capability ref -> how many times its handler was called.
    calls: Mapping[str, int]
    #: Formula id -> its final status.
    formulas: Mapping[str, FormulaStatus]

    @property
    def replans(self) -> int:
        return max(0, len(self.rounds) - 1)


def run_causal_loop(
    manifest: ProcessingManifest,
    planner: CausalPlanner,
    registry: CausalActionRegistry,
    *,
    offered: Iterable[str],
    allow_degraded_delivery: bool,
    max_replans: int = 2,
    attempt_budget: int = 2,
    on_step: StepJournal | None = None,
) -> CausalRunReport:
    """Run the pilot on ``manifest`` (changed in place) until it is delivered or a bound is reached."""
    if offered is None:
        raise ValueError("The catalogue snapshot is required (#1012)")
    requested = frozenset(offered)
    withdrawn = {ref: "no-handler" for ref in sorted(requested - registry.refs())}
    snapshot = set(requested & registry.refs())
    attempts: Counter[str] = Counter()
    calls: Counter[str] = Counter()
    rounds: list[CausalRound] = []
    deliveries: dict[str, str] = {}
    outcome: LoopOutcome = "replan-limit"
    for _ in range(max(0, max_replans) + 1):
        planning = planner.plan(manifest, offered=frozenset(snapshot), allow_degraded_delivery=allow_degraded_delivery)
        if planning.plan is None:
            rounds.append(CausalRound(planning, frozenset(snapshot)))
            outcome = _NO_PLAN.get(planning.outcome, "error")
            break
        execution = execute_causal_plan(manifest, planning.plan, planning.problem, registry, on_step=on_step)
        rounds.append(CausalRound(planning, frozenset(snapshot), execution))
        calls.update(step.binding for step in execution.steps if step.binding and step.binding in registry.refs())
        deliveries.update(execution.deliveries)
        if execution.outcome == "stale-plan":
            outcome = "error"
            break
        failed = execution.failed_step
        if failed is not None and failed.binding is not None:
            if failed.status == "unavailable":
                withdrawn[failed.binding] = "unavailable"
            else:
                attempts[failed.binding] += 1
                if attempts[failed.binding] >= attempt_budget:
                    withdrawn[failed.binding] = "attempts-exhausted"
            if failed.binding in withdrawn:
                snapshot.discard(failed.binding)
        if failed is None and _all_delivered(manifest, deliveries):
            outcome = "completed"
            break
    return CausalRunReport(
        outcome, tuple(rounds), MappingProxyType(withdrawn), MappingProxyType(dict(calls)),
        MappingProxyType(_statuses(manifest, deliveries)),
    )


def _statuses(manifest: ProcessingManifest, deliveries: Mapping[str, str]) -> dict[str, FormulaStatus]:
    """Each formula's status from the last observation and the last delivery recorded for it."""
    formulas = [element.id for element in manifest.elements if element.type == "formula"]
    goals = {element.id for element in pilot_formulas(manifest)}
    observed = observe_formulas(manifest, formulas)
    statuses: dict[str, FormulaStatus] = {}
    for element_id in formulas:
        facts = observed[element_id]
        if element_id not in goals:
            statuses[element_id] = "pending"
        elif {"has-mathml", "has-speech"} <= facts:
            statuses[element_id] = "delivered"
        elif deliveries.get(element_id) == DEGRADED_DELIVERY and "has-latex" in facts:
            statuses[element_id] = "delivered-degraded"
        else:
            statuses[element_id] = "pending"
    return statuses


def _all_delivered(manifest: ProcessingManifest, deliveries: Mapping[str, str]) -> bool:
    goals = {element.id for element in pilot_formulas(manifest)}
    statuses = _statuses(manifest, deliveries)
    return all(statuses[element_id] != "pending" for element_id in goals)
