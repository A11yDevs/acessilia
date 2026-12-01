"""The shared Fast Downward run and the causal planning engine, with a stand-in planner (#934 PR 3a).

The real planner runs in CI (``test_fast_downward_domain.py``); here a small
script in its place exits with each code the driver documents, so every
outcome is checked without Docker.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

import pytest
from pddl_support import build_element, build_manifest

from acessilia_core.planning.causal_engine import (
    CausalPlanningEngine,
    UnsupportedPlanningProfile,
    require_backend,
)
from acessilia_core.planning.causal_plan import validate_causal_plan
from acessilia_core.planning.fast_downward import run_fast_downward

FULL = {"math.recognize@1", "math.convert@1", "math.verbalize@1"}
VALID = "(convert-formula-to-mathml f1)\n(verbalize-formula f1)\n(deliver-formula f1)\n; cost = 30 (general cost)\n"


def _planner(tmp_path: Path, *, code: int = 0, plan: str | None = None, sleep: float = 0) -> Path:
    """A stand-in for ``fast-downward.py``: records its arguments, writes ``plan``, exits with ``code``."""
    script = tmp_path / "fake-downward.py"
    script.write_text(textwrap.dedent(f"""
        import json, sys, time
        from pathlib import Path
        Path({str(tmp_path / "argv.json")!r}).write_text(json.dumps(sys.argv[1:]))
        time.sleep({sleep})
        plan = {plan!r}
        if plan is not None:
            Path("sas_plan").write_text(plan)
        print("Expanded 4 state(s).")
        print("Plan cost: 30")
        sys.stderr.write("planner said why")
        sys.exit({code})
    """), encoding="utf-8")
    return script


def _arguments(tmp_path: Path) -> list[str]:
    return json.loads((tmp_path / "argv.json").read_text(encoding="utf-8"))


# --- the shared run ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "plan", "outcome"),
    [
        pytest.param(0, "(a)\n", "solved", id="solved"),
        pytest.param(0, None, "error", id="no-plan-file"),
        pytest.param(10, None, "unsolvable", id="translator-unsolvable"),
        pytest.param(11, None, "unsolvable", id="search-unsolvable"),
        pytest.param(12, None, "unsolvable", id="incomplete-search"),
        pytest.param(22, None, "resource-limit", id="out-of-memory"),
        pytest.param(23, None, "resource-limit", id="out-of-time"),
        pytest.param(1, None, "error", id="crash"),
        pytest.param(33, None, "error", id="input-error"),
    ],
)
def test_each_exit_code_is_its_own_outcome(tmp_path, code, plan, outcome):
    run = run_fast_downward(_planner(tmp_path, code=code, plan=plan), "(define)", "(define)")
    assert (run.outcome, run.returncode) == (outcome, code)
    assert (run.plan_text is not None) == (outcome == "solved")
    assert run.statistics["expanded_states"] == 4 and run.statistics["return_code"] == code
    assert run.detail == "planner said why"


def test_a_run_past_its_timeout_is_a_resource_limit(tmp_path):
    run = run_fast_downward(_planner(tmp_path, sleep=5), "(define)", "(define)", timeout_seconds=1)
    assert (run.outcome, run.returncode) == ("resource-limit", None)


def test_the_limits_go_to_the_driver_before_the_files(tmp_path):
    run_fast_downward(_planner(tmp_path, plan="(a)\n"), "(define)", "(define)", time_limit="60s", memory_limit="2G")
    arguments = _arguments(tmp_path)
    assert arguments[:4] == ["--overall-time-limit", "60s", "--overall-memory-limit", "2G"]
    assert arguments[-2:] == ["--search", "astar(blind())"]
    assert Path(arguments[4]).name == "domain.pddl" and Path(arguments[5]).name == "problem.pddl"


# --- the engine ------------------------------------------------------------------------


@pytest.mark.parametrize("backend", ["internal", "both"])
def test_the_internal_planner_refuses_the_causal_profile(tmp_path, backend):
    with pytest.raises(UnsupportedPlanningProfile, match="no fallback"):
        CausalPlanningEngine(fast_downward=_planner(tmp_path), backend=backend)


def test_the_2_4_profile_keeps_every_backend():
    for backend in ("internal", "fast-downward", "both"):
        require_backend("obligations-2.4", backend)
    with pytest.raises(UnsupportedPlanningProfile, match="unknown"):
        require_backend("causal-9", "fast-downward")


def _plan(tmp_path, **planner):
    manifest = build_manifest([build_element("f1", "formula", text=r"\frac{a}{b}", metadata={}, reading_order=1)], [])
    engine = CausalPlanningEngine(fast_downward=_planner(tmp_path, **planner))
    return engine.plan(manifest, offered=FULL, allow_degraded_delivery=True)


def test_a_solved_plan_is_returned_validated(tmp_path):
    result = _plan(tmp_path, plan=VALID)
    assert result.outcome == "solved" and result.plan is not None
    assert [step.action for step in result.plan.steps][-1] == "deliver-formula"
    assert result.plan.planner == result.planner == "fast-downward:search=astar(blind())"
    validate_causal_plan(result.plan, result.problem)
    assert "--overall-time-limit" in _arguments(tmp_path)


@pytest.mark.parametrize(
    ("planner", "outcome"),
    [
        pytest.param({"code": 11}, "unsolvable", id="unsolvable"),
        pytest.param({"code": 23}, "resource-limit", id="resource-limit"),
        pytest.param({"code": 1}, "error", id="error"),
        # A plan the validator rejects is never returned.
        pytest.param({"plan": "(deliver-formula f1)\n"}, "invalid-plan", id="precondition"),
        pytest.param({"plan": "(summon-formula f1)\n"}, "invalid-plan", id="unknown-action"),
    ],
)
def test_no_plan_is_returned_unless_solved_and_valid(tmp_path, planner, outcome):
    result = _plan(tmp_path, **planner)
    assert result.outcome == outcome and result.plan is None
    assert result.message


def test_a_missing_planner_is_an_error_before_compiling(tmp_path):
    engine = CausalPlanningEngine(fast_downward=tmp_path / "missing.py")
    with pytest.raises(FileNotFoundError):
        engine.plan(build_manifest([], []), offered=FULL, allow_degraded_delivery=True)
