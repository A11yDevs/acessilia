"""The method that compares the 2.4 and causal profiles (#934 PR 4a, #1010)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from tests.differential import profiles, runner
from tests.differential.profiles import Call, Volatile

FORMULAS = runner.CASES / "formulas" / "case.json"


def _volatile_file(tmp_path, entries):
    path = tmp_path / "volatile.json"
    path.write_text(json.dumps({"volatile": entries}), encoding="utf-8")
    return path


# --- the volatile fields --------------------------------------------------------------------------


def test_the_fixed_volatile_fields_load():
    assert [entry.path for entry in profiles.load_volatile()] == ["/metadata/pddl_causal_formulas"]


@pytest.mark.parametrize(
    "pattern",
    ["/sections/0/children/1/mathml", "/sections*", "/technical_warnings/0", "/*", "/metadata/pages/0",
     "/metadata/pddl_unsatisfied_obligations", "/meta*"],
)
def test_a_volatile_field_never_reaches_what_a_reader_gets(tmp_path, pattern):
    with pytest.raises(ValueError, match="which a reader gets"):
        profiles.load_volatile(_volatile_file(tmp_path, [{"path": pattern, "justification": "x"}]))


@pytest.mark.parametrize("entry", [{"path": "/metadata/x"}, {"path": "/metadata/x", "justification": "  "},
                                   {"path": "metadata/x", "justification": "x"}])
def test_a_volatile_field_needs_a_pointer_and_a_justification(tmp_path, entry):
    with pytest.raises(ValueError):
        profiles.load_volatile(_volatile_file(tmp_path, [entry]))


# --- the comparison -----------------------------------------------------------------------------


def test_documents_differing_only_in_a_volatile_field_are_equivalent():
    volatile = (Volatile("/metadata/pddl_causal_formulas", "the stage's record"),)
    reference = {"sections": [{"text": "x"}], "metadata": {}}
    candidate = {"sections": [{"text": "x"}], "metadata": {"pddl_causal_formulas": {"outcome": "completed"}}}
    verdict = profiles.compare_profiles(reference, candidate, volatile)
    assert verdict["equivalent"] and verdict["volatile"][0]["justification"] == "the stage's record"


def test_a_difference_a_reader_gets_is_never_volatile():
    volatile = (Volatile("/metadata/pddl_causal_formulas", "the stage's record"),)
    reference = {"sections": [{"mathml": "<math><mi>x</mi></math>"}]}
    candidate = {"sections": [{"mathml": "<math><mi>y</mi></math>"}]}
    verdict = profiles.compare_profiles(reference, candidate, volatile)
    assert not verdict["equivalent"] and verdict["differences"] == [{"kind": "changed", "path": "/sections/0/mathml"}]


# --- the calls ----------------------------------------------------------------------------------


def test_calls_are_counted_by_family_capability_phase_and_accepted_result():
    calls = [Call("math.convert", "executor", True), Call("math.convert", "executor", False),
             Call("math.verbalize", "canonical", True), Call("pdf.render", "causal-stage", True),
             Call("pdf.render", "enrichment", True)]
    summary = profiles.summarize(calls)
    assert summary["by_family"]["formulas"]["math.convert"]["executor"] == {"attempts": 2, "accepted": 1}
    assert summary["by_family"]["formulas"]["pdf.render"]["causal-stage"] == {"attempts": 1, "accepted": 1}
    assert summary["by_family"]["shared"]["pdf.render"]["enrichment"] == {"attempts": 1, "accepted": 1}
    assert summary["attempts"] == {"formulas": 4, "shared": 1}
    # The canonical build's call is outside the plan; enrichment is not planned either, but it is not a family call.
    assert summary["outside_plan"] == {"formulas": 1}


def test_calls_that_grow_need_an_exception_with_a_listed_reason():
    reference, candidate = {"attempts": {"formulas": 3}}, {"attempts": {"formulas": 5}}
    assert not profiles.calls_report(reference, candidate)["do_not_grow"]
    explained = profiles.calls_report(reference, candidate,
                                      [{"family": "formulas", "reason": "strict-rederivation"}])
    assert explained["do_not_grow"] and explained["families"]["formulas"]["explained"]
    with pytest.raises(ValueError, match="needs one of"):
        profiles.calls_report(reference, candidate, [{"family": "formulas", "reason": "because"}])


def test_the_unavailable_scenario_withholds_a_capability_from_the_catalogue():
    catalogue = profiles.scenario_catalogue(profiles.SCENARIOS["unavailable"])
    assert "math.convert" not in {item["id"] for item in catalogue["capabilities"]}
    assert all("math.convert" not in item["capabilities"] for item in catalogue["providers"])
    assert profiles.scenario_catalogue(profiles.SCENARIOS["offline"]) is None


# --- whole runs ------------------------------------------------------------------------------------


def test_offline_the_causal_profile_falls_back_to_the_2_4_delivery(tmp_path):
    """The control: with the gate off there is no catalogue, so the causal stage does not run (#1063).

    The document is the 2.4 one; the one difference is the fallback warning,
    which a reader gets and so is never volatile. The calls are the same.
    """
    planner = tmp_path / "fast-downward.py"
    planner.write_text("")
    report = profiles.compare_case(FORMULAS, "offline", fast_downward=planner)
    assert report["causal_stage"]["outcome"] == "unavailable"
    assert report["documents"]["differences"] == [{"kind": "added", "path": "/technical_warnings/0"}]
    assert report["calls"]["obligations@2.4"] == report["calls"]["causal@1"]
    assert report["calls"]["verdict"]["do_not_grow"] and report["unhandled"] == []
    # What ADR-0037 measured: the 2.4 canonical build verbalizes outside the plan.
    assert report["calls"]["obligations@2.4"]["outside_plan"]["formulas"] > 0


def test_the_catalogue_scenario_runs_the_2_4_profile_with_the_gate_on():
    run = profiles.run_profile_case(FORMULAS, profile="obligations@2.4", scenario="catalogue")
    assert run["unhandled"] == []
    assert run["canonical"]["metadata"]["pddl_toolbox_availability"]["mode"] == "enforce"


FAST_DOWNWARD = os.environ.get("ACESSILIA_FAST_DOWNWARD")


@pytest.mark.fast_downward
@pytest.mark.skipif(not FAST_DOWNWARD, reason="ACESSILIA_FAST_DOWNWARD is not set: the causal profile needs it")
@pytest.mark.parametrize("scenario", ["catalogue", "unavailable", "failing"])
@pytest.mark.parametrize("case", ["formulas", "inline-math", "degraded"])
def test_the_profiles_are_compared_with_fast_downward(case, scenario):
    """The comparison itself, recorded whatever it finds: the verdict is the report's, not this test's.

    The test checks that the method ran: the causal stage planned (it did not
    fall back for want of a planner or catalogue) and the report is complete.
    """
    report = profiles.compare_case(runner.CASES / case / "case.json", scenario, fast_downward=Path(FAST_DOWNWARD))
    stage = report["causal_stage"]
    assert stage is not None and stage.get("reason", "").startswith("CausalCatalogueUnavailable") is False
    assert set(report["documents"]) == {"equivalent", "differences", "volatile"}
    assert "do_not_grow" in report["calls"]["verdict"] and report["unhandled"] == []
    out = os.environ.get("PROFILE_COMPARISON_REPORT")
    if out:
        path = Path(out) / f"{case}-{scenario}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(profiles.dumps(report), encoding="utf-8")
