"""The shared Fast Downward run and the causal planning engine, with a stand-in planner (#934 PR 3a).

The real planner runs in CI (``test_fast_downward_domain.py``); here a small
script in its place exits with each code the driver documents, so every
outcome is checked without Docker.
"""

from __future__ import annotations

import json
import os
import subprocess
import textwrap
import time
from pathlib import Path

import pytest
from pddl_support import build_element, build_manifest
from test_pddl_state_projection import _manifest, _obligation

from acessilia_core.planning.causal_engine import CausalPlanningEngine
from acessilia_core.planning.causal_plan import validate_causal_plan
from acessilia_core.planning.fast_downward import (
    EXHAUSTED_STATE_SPACE,
    run_fast_downward,
)
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.planning.profiles import (
    CAUSAL_PROFILE,
    OBLIGATIONS_PROFILE,
    UnsupportedPlanningProfile,
    require_backend,
)

FULL = {"math.recognize@1", "math.convert@1", "math.verbalize@1"}
VALID = "(convert-formula-to-mathml f1)\n(verbalize-formula f1)\n(deliver-formula f1)\n; cost = 30 (general cost)\n"


def _planner(
    tmp_path: Path, *, code: int = 0, plan: str | None = None, sleep: float = 0,
    plans: dict[str, str] | None = None, stdout: str = "", child: bool = False,
) -> Path:
    """A stand-in for ``fast-downward.py``: records its arguments, writes plan files, exits with ``code``.

    With ``child``, it starts a grandchild that writes a marker file after
    ``sleep`` seconds, to check that a timeout kills the whole process group.
    """
    files = {**({"sas_plan": plan} if plan is not None else {}), **(plans or {})}
    script = tmp_path / "fake-downward.py"
    script.write_text(textwrap.dedent(f"""
        import json, subprocess, sys, time
        from pathlib import Path
        Path({str(tmp_path / "argv.json")!r}).write_text(json.dumps(sys.argv[1:]))
        if {child!r}:
            marker = {str(tmp_path / "orphan")!r}
            subprocess.Popen([sys.executable, "-c",
                              f"import time, pathlib; time.sleep({sleep}); pathlib.Path({{marker!r}}).touch()"])
        time.sleep({sleep})
        for name, text in {files!r}.items():
            Path(name).write_text(text)
        print("Expanded 4 state(s).")
        print("Plan cost: 30")
        print({stdout!r})
        sys.stderr.write("planner said why")
        sys.exit({code})
    """), encoding="utf-8")
    return script


def _arguments(tmp_path: Path) -> list[str]:
    return json.loads((tmp_path / "argv.json").read_text(encoding="utf-8"))


def _signal_planner(tmp_path: Path, *, ignore: bool = False) -> tuple[Path, Path]:
    """A stand-in that records SIGTERM, and optionally ignores it until SIGKILL."""
    marker = tmp_path / "sigterm"
    script = tmp_path / "signal-downward.py"
    script.write_text(textwrap.dedent(f"""
        import pathlib, signal, time
        marker = pathlib.Path({str(marker)!r})
        def handle(signum, frame):
            marker.write_text("term")
            if {ignore!r}:
                return
            raise SystemExit(143)
        signal.signal(signal.SIGTERM, handle)
        time.sleep(30)
    """), encoding="utf-8")
    return script, marker


def _resistant_child_planner(tmp_path: Path) -> tuple[Path, Path]:
    """A leader that exits on SIGTERM while a redirecting child ignores it."""
    marker = tmp_path / "resistant-child"
    script = tmp_path / "resistant-child-downward.py"
    script.write_text(textwrap.dedent(f"""
        import subprocess, sys, time
        child = (
            "import pathlib, signal, time; "
            "signal.signal(signal.SIGTERM, lambda *_: None); "
            "time.sleep(1.5); "
            f"pathlib.Path({str(marker)!r}).write_text('alive')"
        )
        subprocess.Popen(
            [sys.executable, "-c", child],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(30)
    """), encoding="utf-8")
    return script, marker


# --- the shared run ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "has_plan", "outcome"),
    [
        pytest.param(0, True, "solved", id="0-plan"),
        pytest.param(0, False, "error", id="0-no-plan"),
        *[pytest.param(code, True, "solved-at-limit", id=f"{code}-plan") for code in (1, 2, 3)],
        *[pytest.param(code, False, "error", id=f"{code}-no-plan") for code in (1, 2, 3)],
        pytest.param(10, False, "unsolvable", id="10-translator-unsolvable"),
        pytest.param(11, False, "unsolvable", id="11-search-unsolvable"),
        pytest.param(12, False, "search-incomplete", id="12-unsolved-incomplete"),
        pytest.param(13, False, "search-incomplete", id="13-unsolvable-within-bound"),
        *[pytest.param(code, False, "resource-limit", id=f"{code}-limit") for code in range(20, 25)],
        *[pytest.param(code, False, "error", id=f"{code}-error") for code in range(30, 38)],
        pytest.param(1, False, "error", id="crash"),
        pytest.param(10, True, "unsolvable", id="no-plan-read-unless-found"),
    ],
)
def test_each_exit_code_is_its_own_outcome(tmp_path, code, has_plan, outcome):
    run = run_fast_downward(_planner(tmp_path, code=code, plan="(a)\n" if has_plan else None), "(define)", "(define)")
    assert (run.outcome, run.returncode) == (outcome, code)
    assert (run.plan_text is not None) == (outcome in {"solved", "solved-at-limit"})
    assert run.statistics["expanded_states"] == 4 and run.statistics["return_code"] == code
    assert run.detail == "planner said why" and run.exception is None


def test_the_last_numbered_plan_file_is_read(tmp_path):
    plans = {"sas_plan.1": "(a)\n", "sas_plan.2": "(b)\n", "sas_plan.10": "(c)\n"}
    assert run_fast_downward(_planner(tmp_path, plans=plans), "(define)", "(define)").plan_text == "(c)\n"


def test_an_exhausted_state_space_is_reported(tmp_path):
    run = run_fast_downward(_planner(tmp_path, code=12, stdout=EXHAUSTED_STATE_SPACE), "(define)", "(define)")
    assert run.outcome == "search-incomplete" and run.exhausted


def test_a_timeout_kills_the_process_group_and_keeps_the_exception(tmp_path):
    started = time.monotonic()
    run = run_fast_downward(_planner(tmp_path, sleep=3, child=True), "(define)", "(define)", timeout_seconds=1)
    assert (run.outcome, run.returncode) == ("resource-limit", None)
    assert isinstance(run.exception, subprocess.TimeoutExpired) and time.monotonic() - started < 3
    if os.name == "posix":
        time.sleep(3)
        assert not (tmp_path / "orphan").exists(), "the planner's child outlived the timeout"


def test_a_timeout_lets_the_planner_handle_sigterm_before_sigkill(tmp_path):
    executable, marker = _signal_planner(tmp_path)
    started = time.monotonic()
    run = run_fast_downward(executable, "(define)", "(define)", timeout_seconds=2)
    assert (run.outcome, run.returncode) == ("resource-limit", None)
    assert marker.read_text(encoding="utf-8") == "term"
    assert time.monotonic() - started < 5


def test_a_timeout_escalates_when_sigterm_does_not_stop_the_planner(tmp_path, monkeypatch):
    from acessilia_core.planning import fast_downward as module

    monkeypatch.setattr(module, "CLEANUP_TIMEOUT_SECONDS", 0.2)
    executable, marker = _signal_planner(tmp_path, ignore=True)
    started = time.monotonic()
    run = run_fast_downward(executable, "(define)", "(define)", timeout_seconds=2)
    assert (run.outcome, run.returncode) == ("resource-limit", None)
    assert marker.read_text(encoding="utf-8") == "term"
    assert time.monotonic() - started < 4


def test_a_timeout_kills_a_descendant_that_ignores_sigterm(tmp_path):
    executable, marker = _resistant_child_planner(tmp_path)
    run = run_fast_downward(executable, "(define)", "(define)", timeout_seconds=1)
    assert (run.outcome, run.returncode) == ("resource-limit", None)
    time.sleep(2)
    assert not marker.exists(), "a descendant outlived the planner's process group"


def test_a_planner_that_cannot_start_is_an_error(tmp_path):
    binary = tmp_path / "fast-downward"
    binary.write_text("not a program", encoding="utf-8")
    run = run_fast_downward(binary, "(define)", "(define)")
    assert (run.outcome, run.returncode) == ("error", None) and isinstance(run.exception, OSError)


def test_the_limits_go_to_the_driver_before_the_files(tmp_path):
    run = run_fast_downward(_planner(tmp_path, plan="(a)\n"), "(define)", "(define)", time_limit="60s",
                            memory_limit="2G")
    arguments = _arguments(tmp_path)
    assert arguments[:4] == ["--overall-time-limit", "60s", "--overall-memory-limit", "2G"]
    assert arguments[-2:] == ["--search", "astar(blind())"]
    assert Path(arguments[4]).name == "domain.pddl" and Path(arguments[5]).name == "problem.pddl"
    assert run.configuration == "search=astar(blind());time-limit=60s;memory-limit=2G"


# --- the 2.4 backend keeps its behaviour --------------------------------------------


def test_the_2_4_backend_raises_the_original_timeout(tmp_path):
    from acessilia_core.planning.pddl_processor import FastDownwardPlanner

    planner = FastDownwardPlanner(_planner(tmp_path, sleep=5), timeout_seconds=1)
    with pytest.raises(subprocess.TimeoutExpired) as caught:
        planner.solve(*_compiled_2_4())
    assert isinstance(caught.value.cmd, list) and str(planner.executable) in caught.value.cmd


def _compiled_2_4():
    agent = PlannerAgent()
    manifest = _manifest(_obligation("o-1"))
    compiled, _ = agent.plan(manifest)
    return compiled, manifest, agent.domain


@pytest.mark.parametrize("code", [1, 12])
def test_the_2_4_backend_accepts_only_exit_zero(tmp_path, code):
    from acessilia_core.planning.pddl_processor import FastDownwardPlanner

    planner = FastDownwardPlanner(_planner(tmp_path, code=code, plan="(start-job)\n"))
    with pytest.raises(RuntimeError, match=": planner said why$"):
        planner.solve(*_compiled_2_4())


# --- profiles and the engine -----------------------------------------------------------


@pytest.mark.parametrize("backend", ["internal", "both"])
def test_the_internal_planner_refuses_the_causal_profile(tmp_path, backend):
    with pytest.raises(UnsupportedPlanningProfile, match="no fallback"):
        CausalPlanningEngine(fast_downward=_planner(tmp_path), backend=backend)


def test_profiles_are_named_in_one_place():
    for backend in ("internal", "fast-downward", "both"):
        assert require_backend(OBLIGATIONS_PROFILE.key, backend) is OBLIGATIONS_PROFILE
    assert require_backend(CAUSAL_PROFILE.key, "fast-downward") is CAUSAL_PROFILE
    assert OBLIGATIONS_PROFILE.version == PlannerAgent().domain.version
    with pytest.raises(UnsupportedPlanningProfile, match="unknown"):
        require_backend("causal@9", "fast-downward")


def _engine(tmp_path, *, alias=None, **planner):
    return CausalPlanningEngine(fast_downward=_planner(tmp_path, **planner), alias=alias)


def _plan(tmp_path, *, alias=None, **planner):
    manifest = build_manifest([build_element("f1", "formula", text=r"\frac{a}{b}", metadata={}, reading_order=1)], [])
    return _engine(tmp_path, alias=alias, **planner).plan(manifest, offered=FULL, allow_degraded_delivery=True)


def test_a_solved_plan_is_returned_validated(tmp_path):
    result = _plan(tmp_path, plan=VALID)
    assert result.outcome == "solved" and result.plan is not None
    assert [step.action for step in result.plan.steps][-1] == "deliver-formula"
    assert result.plan.planner == result.planner
    assert result.planner == "fast-downward:search=astar(blind());time-limit=60s;memory-limit=2G"
    validate_causal_plan(result.plan, result.problem)
    assert set(result.timings_ms) == {"compile", "search", "validate"}
    assert result.runtime_ms == sum(result.timings_ms.values())


def test_a_plan_found_at_a_limit_is_validated_and_marked(tmp_path):
    result = _plan(tmp_path, code=2, plan=VALID)
    assert result.outcome == "solved-at-limit" and result.plan is not None


@pytest.mark.parametrize(
    ("alias", "planner", "outcome"),
    [
        pytest.param(None, {"code": 12, "stdout": EXHAUSTED_STATE_SPACE}, "unsolvable", id="complete-search-exhausted"),
        pytest.param(None, {"code": 12}, "search-incomplete", id="no-exhaustion-reported"),
        pytest.param("lama-first", {"code": 12, "stdout": EXHAUSTED_STATE_SPACE}, "search-incomplete",
                     id="alias-is-not-a-proof"),
        pytest.param(None, {"code": 11}, "unsolvable", id="proved"),
        pytest.param(None, {"code": 23}, "resource-limit", id="resource-limit"),
        pytest.param(None, {"code": 1}, "error", id="portfolio-without-plan"),
        pytest.param(None, {"code": 31}, "error", id="input-error"),
        # A plan the validator rejects is never returned.
        pytest.param(None, {"plan": "(deliver-formula f1)\n"}, "invalid-plan", id="precondition"),
        pytest.param(None, {"plan": "(summon-formula f1)\n"}, "invalid-plan", id="unknown-action"),
    ],
)
def test_no_plan_is_returned_unless_found_and_valid(tmp_path, alias, planner, outcome):
    result = _plan(tmp_path, alias=alias, **planner)
    assert result.outcome == outcome and result.plan is None
    assert result.message


def test_a_missing_planner_is_a_configuration_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        CausalPlanningEngine(fast_downward=tmp_path / "missing.py")


def test_an_invalid_snapshot_is_a_usage_error(tmp_path):
    with pytest.raises(ValueError, match="snapshot is required"):
        _engine(tmp_path, plan=VALID).plan(build_manifest([], []), offered=None,  # type: ignore[arg-type]
                                          allow_degraded_delivery=True)
