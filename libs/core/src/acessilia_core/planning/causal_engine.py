"""Planning under the causal profile, with Fast Downward as its backend (#934 PR 3a).

ADR-0037: Fast Downward is the reference backend of the causal profile, and
the internal planner rejects it explicitly, with no silent fallback. The
engine compiles the formula pilot's problem, solves it, reads the plan and
validates it apart from the search. Its result tells apart a plan, a problem
with no solution, a run stopped by its limits, a plan the validator rejected
and any other failure, because the closed loop handles each differently.

It is not wired into the runtime (#1012) and does not implement the 2.4
``PlanningEngine`` protocol; adapting the seam is part of the wiring.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from types import MappingProxyType
from typing import Literal

from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.causal_formulas import (
    CausalProblem,
    compile_formula_problem,
)
from acessilia_core.planning.causal_plan import (
    PROFILE,
    PROFILE_VERSION,
    CausalPlan,
    CausalPlanError,
    build_causal_plan,
    parse_causal_plan,
    validate_causal_plan,
)
from acessilia_core.planning.fast_downward import (
    DEFAULT_SEARCH,
    Statistics,
    run_fast_downward,
)

CausalOutcome = Literal["solved", "unsolvable", "resource-limit", "invalid-plan", "error"]

#: The backends each planning profile supports (ADR-0037). The internal
#: planner is a topological search over obligations, not a PDDL planner.
SUPPORTED_BACKENDS: Mapping[str, frozenset[str]] = MappingProxyType({
    "obligations-2.4": frozenset({"internal", "fast-downward", "both"}),
    f"{PROFILE}-{PROFILE_VERSION}": frozenset({"fast-downward"}),
})
#: Provisional limits of one planning call; #1009 fixes the definitive ones.
DEFAULT_TIME_LIMIT = "60s"
DEFAULT_MEMORY_LIMIT = "2G"


class UnsupportedPlanningProfile(ValueError):
    """A backend asked to plan a profile it does not support."""


def require_backend(profile: str, backend: str) -> None:
    """Refuse ``backend`` for ``profile`` unless the profile supports it."""
    supported = SUPPORTED_BACKENDS.get(profile)
    if supported is None:
        raise UnsupportedPlanningProfile(f"unknown planning profile {profile!r}")
    if backend not in supported:
        raise UnsupportedPlanningProfile(
            f"the {backend!r} backend does not support the {profile} profile; "
            f"use one of {sorted(supported)} (no fallback, ADR-0037)"
        )


@dataclass(frozen=True)
class CausalPlanningResult:
    """How one planning call ended. ``plan`` is set, and validated, only when solved."""

    outcome: CausalOutcome
    problem: CausalProblem
    planner: str
    runtime_ms: int
    plan: CausalPlan | None = None
    statistics: Statistics = field(default_factory=lambda: MappingProxyType({}))
    message: str = ""


class CausalPlanningEngine:
    """Plans the formula pilot with Fast Downward under explicit limits."""

    profile = f"{PROFILE}-{PROFILE_VERSION}"

    def __init__(
        self,
        *,
        fast_downward: Path,
        backend: str = "fast-downward",
        search: str = DEFAULT_SEARCH,
        alias: str | None = None,
        time_limit: str | None = DEFAULT_TIME_LIMIT,
        memory_limit: str | None = DEFAULT_MEMORY_LIMIT,
        timeout_seconds: int = 300,
    ) -> None:
        require_backend(self.profile, backend)
        self.fast_downward = fast_downward
        self.search = search
        self.alias = alias
        self.time_limit = time_limit
        self.memory_limit = memory_limit
        self.timeout_seconds = timeout_seconds

    def plan(
        self, manifest: ProcessingManifest, *, offered: Iterable[str], allow_degraded_delivery: bool
    ) -> CausalPlanningResult:
        if not self.fast_downward.is_file():
            raise FileNotFoundError(f"Fast Downward not found: {self.fast_downward}")
        problem = compile_formula_problem(manifest, offered=offered, allow_degraded_delivery=allow_degraded_delivery)
        started = perf_counter()
        run = run_fast_downward(
            self.fast_downward, problem.domain.text, problem.text,
            search=self.search, alias=self.alias, time_limit=self.time_limit,
            memory_limit=self.memory_limit, timeout_seconds=self.timeout_seconds,
        )
        planner = f"fast-downward:{run.configuration}"

        def result(outcome: CausalOutcome, plan: CausalPlan | None = None, message: str = "") -> CausalPlanningResult:
            runtime_ms = max(0, round((perf_counter() - started) * 1000))
            return CausalPlanningResult(outcome, problem, planner, runtime_ms, plan, run.statistics, message)

        if run.outcome != "solved" or run.plan_text is None:
            return result(run.outcome, message=run.detail)
        try:
            steps = parse_causal_plan(run.plan_text, problem)
            plan = build_causal_plan(manifest, problem, planner=planner, steps=steps)
            validate_causal_plan(plan, problem)
        except (CausalPlanError, ValueError) as exc:
            return result("invalid-plan", message=str(exc))
        return result("solved", plan)
