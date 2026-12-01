"""The causal profile's closed loop: plan, execute, observe, replan within bounds (#934 PR 3b).

Each round plans the formula pilot from the manifest as it is now, runs the
plan (``execute_causal_plan``, which checks every step before and after it
runs) and ends the job, or plans again:

- a capability that could not serve (``unavailable``) leaves the catalogue
  snapshot for the rest of the job: its availability changed;
- a capability that failed, or whose effect was not observed, spends one unit
  of its **failure budget**, counted per capability across every formula of
  the job; at ``failure_budget`` it leaves the snapshot too. One formula a
  capability cannot handle may thus stop it for the others: a deliberate,
  coarse granularity whose cost #1010 measures. Without the full route,
  degraded delivery is planned when the policy allows it, as the composition
  and the facts state (ADR-0037); the loop orders nothing;
- a step whose preconditions no longer held called nothing and spends
  nothing; a plan made for an older manifest is planned again; a carried-out
  plan with an open goal (a formula found, a result made stale) is a
  discovery. Each of these replans.

Every replan counts toward ``max_replans``. A capability with no handler in
the registry is not offered at all, as the 2.4 profile leaves out methods
without a handler. A handler that raised is a defect: the loop ends with
``error`` instead of spending the capability's budget. A plan the executor's
validator refuses ends it with ``invalid-plan``. Exceptions of the planner
(a usage or configuration error) propagate.

The report gives each formula a final status from the last observation and
the deliveries the executor confirmed, each tied to the content revision it
delivered:

- ``delivered``: a confirmed full delivery of the current content, whose
  MathML and speech are still observed;
- ``delivered-degraded``: a confirmed degraded delivery of the current
  content, whose LaTeX is still observed;
- ``ready``: MathML and speech are observed, but no delivery of this
  content was confirmed;
- ``pending``: none of the above;
- ``needs-review``: classified ``unresolved``, outside the pilot's goals.

``completed`` means the pilot's goals were delivered; ``needs_review`` lists
the formulas left for human review, so an empty plan never reads as full
accessibility (#1012). Nothing here is wired into the runtime (#934 PR 3c).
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
    Delivery,
    StepJournal,
    execute_causal_plan,
)
from acessilia_core.manifest.derived import content_revision
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.causal_engine import CausalPlanningResult
from acessilia_core.planning.causal_formulas import observe_formulas, pilot_formulas
from acessilia_core.planning.causal_plan import CausalPlanError

LoopOutcome = Literal[
    "completed", "unsolvable", "search-incomplete", "resource-limit", "invalid-plan", "error", "replan-limit"
]
FormulaStatus = Literal["delivered", "delivered-degraded", "ready", "pending", "needs-review"]
FULL_DELIVERY = "deliver-formula"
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
    ) -> CausalPlanningResult:
        """The planning result for ``manifest`` under the snapshot ``offered``."""
        raise NotImplementedError


@dataclass(frozen=True)
class CausalRound:
    planning: CausalPlanningResult
    #: The snapshot the round planned under.
    offered: frozenset[str]
    execution: CausalExecution | None = None
    #: Why the executor refused the plan, when it did.
    refused: str = ""


@dataclass(frozen=True)
class CausalRunReport:
    outcome: LoopOutcome
    rounds: tuple[CausalRound, ...]
    #: Capability ref -> why it left the snapshot (``no-handler``,
    #: ``unavailable``, ``failures-exhausted``).
    withdrawn: Mapping[str, str]
    #: Capability ref -> how many times its handler was called.
    calls: Mapping[str, int]
    #: Formula id -> its final status.
    formulas: Mapping[str, FormulaStatus]
    message: str = ""

    @property
    def replans(self) -> int:
        return max(0, len(self.rounds) - 1)

    @property
    def needs_review(self) -> tuple[str, ...]:
        """The formulas left for human review, outside the pilot's goals."""
        return tuple(element_id for element_id, status in self.formulas.items() if status == "needs-review")


@dataclass
class _Loop:
    """The state one job's rounds share."""

    snapshot: set[str]
    withdrawn: dict[str, str]
    failure_budget: int
    failures: Counter[str]
    calls: Counter[str]
    deliveries: dict[str, Delivery]

    def account(self, execution: CausalExecution) -> LoopOutcome | None:
        """Update the budget and the snapshot from one execution; an outcome ends the loop."""
        self.calls.update(step.binding for step in execution.steps if step.called and step.binding)
        self.deliveries.update(execution.deliveries)
        failed = execution.failed_step
        if failed is None or failed.binding is None:
            return None
        if failed.status == "error":
            return "error"
        if failed.status == "unavailable":
            self.withdrawn[failed.binding] = "unavailable"
        elif failed.status in {"failed", "effect-not-observed"}:
            self.failures[failed.binding] += 1
            if self.failures[failed.binding] >= self.failure_budget:
                self.withdrawn[failed.binding] = "failures-exhausted"
        self.snapshot -= set(self.withdrawn)
        return None


def run_causal_loop(
    manifest: ProcessingManifest,
    planner: CausalPlanner,
    registry: CausalActionRegistry,
    *,
    offered: Iterable[str],
    allow_degraded_delivery: bool,
    max_replans: int = 2,
    failure_budget: int = 2,
    on_step: StepJournal | None = None,
) -> CausalRunReport:
    """Run the pilot on ``manifest`` (changed in place) until it is delivered or a bound is reached."""
    if offered is None:
        raise ValueError("The catalogue snapshot is required (#1012)")
    if max_replans < 0 or failure_budget < 1:
        raise ValueError(f"max_replans must be >= 0 and failure_budget >= 1, got {max_replans}, {failure_budget}")
    requested = frozenset(offered)
    loop = _Loop(
        set(requested & registry.refs()), {ref: "no-handler" for ref in sorted(requested - registry.refs())},
        failure_budget, Counter(), Counter(), {},
    )
    rounds: list[CausalRound] = []
    outcome: LoopOutcome = "replan-limit"
    message = ""
    for _ in range(max_replans + 1):
        snapshot = frozenset(loop.snapshot)
        planning = planner.plan(manifest, offered=snapshot, allow_degraded_delivery=allow_degraded_delivery)
        if planning.plan is None:
            rounds.append(CausalRound(planning, snapshot))
            outcome, message = _NO_PLAN.get(planning.outcome, "error"), planning.message
            break
        try:
            execution = execute_causal_plan(manifest, planning.plan, planning.problem, registry, on_step=on_step)
        except CausalPlanError as exc:
            rounds.append(CausalRound(planning, snapshot, refused=str(exc)))
            outcome, message = "invalid-plan", str(exc)
            break
        rounds.append(CausalRound(planning, snapshot, execution))
        ended = loop.account(execution)
        if ended is not None:
            outcome, message = ended, execution.message
            break
        if execution.outcome == "completed" and _all_delivered(manifest, loop.deliveries):
            outcome = "completed"
            break
    return CausalRunReport(
        outcome, tuple(rounds), MappingProxyType(loop.withdrawn), MappingProxyType(dict(loop.calls)),
        MappingProxyType(_statuses(manifest, loop.deliveries)), message,
    )


def _status(delivery: Delivery | None, revision: str, facts: frozenset[str]) -> FormulaStatus:
    """A goal formula's status: a confirmed delivery counts only for the content it delivered."""
    full = {"has-mathml", "has-speech"} <= facts
    if delivery is not None and delivery.revision == revision:
        if delivery.action == FULL_DELIVERY and full:
            return "delivered"
        if delivery.action == DEGRADED_DELIVERY and "has-latex" in facts:
            return "delivered-degraded"
    return "ready" if full else "pending"


def _statuses(manifest: ProcessingManifest, deliveries: Mapping[str, Delivery]) -> dict[str, FormulaStatus]:
    """Each formula's status from the last observation and the confirmed deliveries."""
    formulas = {element.id: element for element in manifest.elements if element.type == "formula"}
    goals = {element.id for element in pilot_formulas(manifest)}
    observed = observe_formulas(manifest, formulas)
    return {
        element_id: (
            _status(deliveries.get(element_id), content_revision(element), observed[element_id])
            if element_id in goals else "needs-review"
        )
        for element_id, element in formulas.items()
    }


def _all_delivered(manifest: ProcessingManifest, deliveries: Mapping[str, Delivery]) -> bool:
    statuses = _statuses(manifest, deliveries)
    return all(statuses[element.id] in {"delivered", "delivered-degraded"} for element in pilot_formulas(manifest))
