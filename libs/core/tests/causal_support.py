"""A planner for tests of the causal closed loop, without Fast Downward (#934 PR 3b).

A uniform-cost search over the semantics ``planning.causal_pddl`` reads from
the composed domain: small, and only for tests. Production plans with Fast
Downward (``CausalPlanningEngine``); the plans found here go through the
same reading, construction and independent validation.
"""

from __future__ import annotations

import heapq
import itertools
from collections.abc import Iterable
from types import MappingProxyType

from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.causal_engine import CausalPlanningResult
from acessilia_core.planning.causal_formulas import (
    CausalProblem,
    compile_formula_problem,
)
from acessilia_core.planning.causal_pddl import apply, holds, read_domain, read_problem
from acessilia_core.planning.causal_plan import (
    build_causal_plan,
    parse_causal_plan,
    validate_causal_plan,
)


def search(problem: CausalProblem) -> list[str] | None:
    """The cheapest plan of ``problem`` as planner lines, or ``None`` when there is none."""
    domain = read_domain(problem.domain.text)
    task = read_problem(problem.text, domain)
    ground = [
        (action, dict(zip((variable for variable, _ in action.parameters), objects, strict=True)), objects)
        for action in domain.actions.values()
        for objects in itertools.product(
            *[[symbol for symbol, kind in task.objects.items() if domain.is_a(kind, expected)]
              for _, expected in action.parameters]
        )
    ]
    tie = itertools.count()
    frontier = [(0, next(tie), task.init, [])]
    seen: set[frozenset] = set()
    while frontier:
        cost, _, state, path = heapq.heappop(frontier)
        if task.goal <= state:
            return path
        if state in seen:
            continue
        seen.add(state)
        for action, binding, objects in ground:
            if holds(action.precondition, binding, state):
                line = f"({' '.join((action.name, *objects))})"
                heapq.heappush(
                    frontier, (cost + action.cost, next(tie), apply(action.effect, binding, state), [*path, line])
                )
    return None


class SearchPlanner:
    """A ``CausalPlanner`` for tests: compiles, searches and validates like the engine."""

    def __init__(self) -> None:
        self.calls: list[frozenset[str]] = []

    def plan(
        self,
        manifest: ProcessingManifest,
        *,
        offered: Iterable[str],
        allow_degraded_delivery: bool,
        delivered: Iterable[str] = (),
        review_allowed: bool = False,
    ) -> CausalPlanningResult:
        snapshot = frozenset(offered)
        self.calls.append(snapshot)
        problem = compile_formula_problem(
            manifest, offered=snapshot, allow_degraded_delivery=allow_degraded_delivery, delivered=delivered,
            review_allowed=review_allowed,
        )
        lines = search(problem)
        timings = MappingProxyType({"compile": 0, "search": 0})
        if lines is None:
            return CausalPlanningResult("unsolvable", problem, "test:search", timings, message="no plan")
        plan = build_causal_plan(problem, planner="test:search", steps=parse_causal_plan("\n".join(lines), problem))
        validate_causal_plan(plan, problem)
        return CausalPlanningResult("solved", problem, "test:search", timings, plan)
