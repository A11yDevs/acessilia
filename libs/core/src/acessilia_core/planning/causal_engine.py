"""Planning under the causal profile, with Fast Downward as its backend (#934 PR 3a).

ADR-0037: Fast Downward is the reference backend of the causal profile, and
the internal planner rejects it explicitly, with no silent fallback
(``planning.profiles``). The engine compiles the formula pilot's problem,
solves it, reads the plan and validates it apart from the search.

Outcomes, which the closed loop handles differently (#934 PR 3b):

- ``solved``: a plan, validated;
- ``solved-at-limit``: a plan a portfolio found while another component hit
  a limit (exits 1–3), validated, and not claimed optimal;
- ``unsolvable``: proved unsolvable (exits 10, 11), or a search that is
  complete under this configuration (:data:`COMPLETE_SEARCHES`, no alias)
  reported an exhausted state space (exit 12). Only this outcome is a proof;
- ``search-incomplete``: the search ended without a plan and without proof;
- ``resource-limit``: the time or memory limits, or the process timeout;
- ``invalid-plan``: the planner's output is not a valid plan of the problem;
- ``error``: any other failure of the run, including a planner that could
  not start.

Failure contract: a usage or configuration error (an unsupported backend, a
missing planner, an invalid catalogue snapshot) raises when the engine is
built or the problem compiled; what happens to one planning call is a
result. Nothing here is wired into the runtime (#1012), and the engine does
not implement the 2.4 ``PlanningEngine`` protocol: adapting that seam is part
of the wiring (#934 PR 3c).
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
    CausalPlan,
    CausalPlanError,
    build_causal_plan,
    parse_causal_plan,
    validate_causal_plan,
)
from acessilia_core.planning.fast_downward import (
    DEFAULT_SEARCH,
    FastDownwardRun,
    Statistics,
    run_fast_downward,
)
from acessilia_core.planning.profiles import CAUSAL_PROFILE, require_backend

CausalOutcome = Literal[
    "solved", "solved-at-limit", "unsolvable", "search-incomplete", "resource-limit", "invalid-plan", "error"
]
#: Searches that are complete for this profile's tasks: when one reports an
#: exhausted state space, no plan exists. An alias (possibly a portfolio of
#: incomplete searches) is never taken as one.
COMPLETE_SEARCHES = frozenset({DEFAULT_SEARCH})
#: Provisional limits of one planning call; #1009 fixes the definitive ones.
DEFAULT_TIME_LIMIT = "60s"
DEFAULT_MEMORY_LIMIT = "2G"


@dataclass(frozen=True)
class CausalPlanningResult:
    """How one planning call ended. ``plan`` is set, and validated, only with a plan outcome."""

    outcome: CausalOutcome
    problem: CausalProblem
    #: The backend and its effective configuration, limits included.
    planner: str
    #: Compilation, search (the planner process), and reading plus validation.
    timings_ms: Mapping[str, int]
    plan: CausalPlan | None = None
    statistics: Statistics = field(default_factory=lambda: MappingProxyType({}))
    message: str = ""

    @property
    def runtime_ms(self) -> int:
        """The whole planning latency, compilation included."""
        return sum(self.timings_ms.values())


class CausalPlanningEngine:
    """Plans the formula pilot with Fast Downward under explicit limits."""

    profile = CAUSAL_PROFILE.key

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
        if not fast_downward.is_file():
            raise FileNotFoundError(f"Fast Downward not found: {fast_downward}")
        self.fast_downward = fast_downward
        self.search = search
        self.alias = alias
        self.time_limit = time_limit
        self.memory_limit = memory_limit
        self.timeout_seconds = timeout_seconds

    def plan(
        self,
        manifest: ProcessingManifest,
        *,
        offered: Iterable[str],
        allow_degraded_delivery: bool,
        delivered: Iterable[str] = (),
        review_allowed: bool = False,
    ) -> CausalPlanningResult:
        clock = perf_counter()
        problem = compile_formula_problem(
            manifest, offered=offered, allow_degraded_delivery=allow_degraded_delivery, delivered=delivered,
            review_allowed=review_allowed,
        )
        timings = {"compile": _since(clock)}
        clock = perf_counter()
        run = run_fast_downward(
            self.fast_downward, problem.domain.text, problem.text,
            search=self.search, alias=self.alias, time_limit=self.time_limit,
            memory_limit=self.memory_limit, timeout_seconds=self.timeout_seconds,
        )
        timings["search"] = _since(clock)
        planner = f"fast-downward:{run.configuration}"

        def result(outcome: CausalOutcome, plan: CausalPlan | None = None, message: str = "") -> CausalPlanningResult:
            return CausalPlanningResult(
                outcome, problem, planner, MappingProxyType(timings), plan, run.statistics, message or run.detail
            )

        if run.outcome not in {"solved", "solved-at-limit"} or run.plan_text is None:
            return result(self._without_plan(run))
        clock = perf_counter()
        try:
            steps = parse_causal_plan(run.plan_text, problem)
            plan = build_causal_plan(problem, planner=planner, steps=steps)
            validate_causal_plan(plan, problem)
        except (CausalPlanError, ValueError) as exc:
            timings["validate"] = _since(clock)
            return result("invalid-plan", message=str(exc))
        timings["validate"] = _since(clock)
        return result("solved" if run.outcome == "solved" else "solved-at-limit", plan)

    def _without_plan(self, run: FastDownwardRun) -> CausalOutcome:
        complete = self.alias is None and self.search in COMPLETE_SEARCHES
        if run.outcome == "search-incomplete" and run.returncode == 12 and run.exhausted and complete:
            return "unsolvable"
        if run.outcome in {"unsolvable", "search-incomplete", "resource-limit"}:
            return run.outcome
        return "error"


def _since(clock: float) -> int:
    return max(0, round((perf_counter() - clock) * 1000))
