"""The method that compares the 2.4 and causal profiles (#934 PR 4a, #1010)."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import httpx
import pytest

from tests.differential import profiles, runner
from tests.differential.profiles import Call, CatalogueToolbox, PhaseMeter, Volatile

FORMULAS = runner.CASES / "formulas" / "case.json"


# --- the volatile fields --------------------------------------------------------------------------


def test_the_fixed_volatile_fields_load():
    assert [entry.path for entry in profiles.load_volatile()] == ["/metadata/pddl_causal_formulas"]


@pytest.mark.parametrize(
    ("path", "error"),
    [
        pytest.param("/sections", "technical metadata", id="a-section"),
        pytest.param("/sections/0/children/1/mathml", "technical metadata", id="a-block-field"),
        pytest.param("/technical_warnings/0", "technical metadata", id="a-warning"),
        pytest.param("/metadata/pddl_unsatisfied_obligations", "reviewed", id="unsatisfied"),
        pytest.param("/metadata/pages", "reviewed", id="pages"),
        # Metadata a reader does not get may still not be volatile unless reviewed (#1065 re-review).
        pytest.param("/metadata/pddl_execution_status", "reviewed", id="execution-status"),
        pytest.param("/metadata/pddl_validation_only", "reviewed", id="validation-only"),
        pytest.param("/metadata/pddl_toolbox_availability", "reviewed", id="availability"),
        pytest.param("/metadata/pddl_comparison_verdict", "reviewed", id="comparison-verdict"),
        pytest.param("/metadata", "technical metadata", id="the-whole-metadata"),
        pytest.param("/metadata/pddl_*", "without wildcards", id="a-glob"),
    ],
)
def test_a_volatile_field_never_reaches_what_a_reader_gets_however_it_is_built(path, error):
    # Checked when the entry is built: compare_profiles cannot be handed one that bypasses the file's checks.
    with pytest.raises(ValueError, match=error):
        Volatile(path, "a reason")


def test_a_volatile_field_needs_a_justification():
    with pytest.raises(ValueError, match="no justification"):
        Volatile("/metadata/x", "  ")


def test_the_comparator_takes_only_checked_volatile_fields():
    with pytest.raises(TypeError):
        profiles.compare_profiles({}, {}, ({"path": "/sections", "justification": "x"},))  # type: ignore[arg-type]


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


# --- the experiment --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stage", "valid", "result"),
    [
        pytest.param({"profile": "causal@1", "outcome": "completed"}, True, "completed", id="completed"),
        pytest.param({"outcome": "incomplete", "fallback": "obligations@2.4", "reason": "replan-limit"}, True,
                     "incomplete", id="incomplete-is-a-causal-result"),
        pytest.param({"outcome": "unavailable", "fallback": "obligations@2.4", "reason": "CausalCatalogueUnavailable"},
                     False, "fallback", id="no-catalogue"),
        pytest.param({"outcome": "error", "fallback": "obligations@2.4", "reason": "OSError: disk"}, False, "error",
                     id="infrastructure-error"),
        pytest.param({"outcome": "error", "fallback": "obligations@2.4", "reason": "CausalStageFailed: defect"},
                     False, "error", id="handler-defect"),
        pytest.param({"outcome": "skipped", "reason": "dry run"}, False, "skipped", id="dry-run"),
        pytest.param(None, False, "missing", id="no-record"),
    ],
)
def test_a_fallback_or_an_error_is_never_the_causal_profiles_result(stage, valid, result):
    experiment = profiles.experiment_of(stage)
    assert (experiment["valid"], experiment["causal_result"]) == (valid, result)
    # Only a completed run may count toward switching a family; an incomplete one is a valid negative result.
    assert experiment["eligible"] is (result == "completed")


# --- the calls ----------------------------------------------------------------------------------


def test_calls_are_counted_by_family_capability_and_phase_with_their_transport_answer():
    calls = [Call("math.convert", "executor", True), Call("math.convert", "executor", False),
             Call("math.verbalize", "canonical", True), Call("math.recognize", "enrichment", True),
             Call("pdf.render", "causal-stage", True), Call("pdf.render", "enrichment", True)]
    summary = profiles.summarize(calls)
    assert summary["by_family"]["formulas"]["math.convert"]["executor"] == {"attempts": 2, "transport_ok": 1}
    assert summary["by_family"]["formulas"]["pdf.render"]["causal-stage"] == {"attempts": 1, "transport_ok": 1}
    assert summary["by_family"]["unattributed"]["pdf.render"]["enrichment"] == {"attempts": 1, "transport_ok": 1}
    assert summary["total"] == 6 and summary["by_capability"]["pdf.render"] == 2
    assert summary["by_family_capability"]["formulas/pdf.render"] == 1
    assert summary["by_family_capability"]["unattributed/pdf.render"] == 1
    # Outside the plan: every phase but the executor and the causal stage, enrichment included.
    assert summary["outside_plan"] == {"formulas": {"math.recognize@enrichment": 1, "math.verbalize@canonical": 1},
                                       "unattributed": {"pdf.render@enrichment": 1}}


def _summary(**by_family_capability):
    """A summary from ``family/capability`` counts (``formulas__math_convert`` spells ``formulas/math.convert``)."""
    counts = {key.replace("__", "/").replace("_", "."): value for key, value in by_family_capability.items()}
    capabilities: dict[str, int] = {}
    for key, value in counts.items():
        capabilities[key.split("/", 1)[1]] = capabilities.get(key.split("/", 1)[1], 0) + value
    return {"by_family_capability": counts, "by_capability": capabilities, "total": sum(counts.values()),
            "outside_plan": {}}


def _growth(**changes):
    entry = {"family": "formulas", "capability": "math.convert", "case": "formulas", "scenario": "catalogue",
             "reason": "strict-rederivation", "max_delta": 2, "justification": "provenance-less MathML",
             "evidence": "the extractor's MathML has no provenance"}
    return {**entry, **changes}


def test_growth_is_reported_raw_and_explained_only_within_an_exceptions_scope_and_delta():
    reference, candidate = _summary(formulas__math_convert=1), _summary(formulas__math_convert=3)
    plain = profiles.calls_report(reference, candidate, case="formulas", scenario="catalogue")
    assert plain["grew"] and not plain["do_not_grow"] and plain["totals"]["delta"] == 2
    explained = profiles.calls_report(reference, candidate, case="formulas", scenario="catalogue", growth=[_growth()])
    assert explained["grew"] and explained["do_not_grow"]
    for other in (_growth(case="degraded"), _growth(scenario="failing"), _growth(max_delta=1),
                  _growth(capability="math.verbalize"), _growth(family="unattributed")):
        report = profiles.calls_report(reference, candidate, case="formulas", scenario="catalogue", growth=[other])
        assert not report["do_not_grow"]


@pytest.mark.parametrize(
    "entry",
    [_growth(reason="because"), _growth(max_delta=0), _growth(max_delta=True), _growth(max_delta="2"),
     _growth(justification=" "), _growth(justification=None), _growth(evidence=True), _growth(family="tables"),
     {key: value for key, value in _growth().items() if key != "evidence"}, {**_growth(), "extra": "x"}],
)
def test_a_growth_exception_is_refused_unless_complete_and_listed(entry):
    with pytest.raises(ValueError):
        profiles.calls_report(_summary(), _summary(), case="formulas", scenario="catalogue", growth=[entry])


def test_calls_outside_the_plan_are_judged_apart_and_listed_with_an_owner_and_an_exit():
    candidate = {**_summary(), "outside_plan": {"formulas": {"math.verbalize@canonical": 3}}}
    report = profiles.calls_report(_summary(), candidate, case="formulas", scenario="catalogue")
    assert not report["outside_plan_zero_or_listed"]
    listed = [{"family": "formulas", "capability": "math.verbalize", "phase": "canonical", "scope": "canonical build",
               "justification": "ADR-0036", "owner": "core", "exit_criterion": "#934 PR 5"}]
    report = profiles.calls_report(_summary(), candidate, case="formulas", scenario="catalogue", outside=listed)
    assert report["outside_plan_zero_or_listed"]
    # The exception lists its phase only: the same capability in enrichment is still unlisted.
    both = {**_summary(), "outside_plan": {"formulas": {"math.verbalize@canonical": 1,
                                                        "math.verbalize@enrichment": 1}}}
    report = profiles.calls_report(_summary(), both, case="formulas", scenario="catalogue", outside=listed)
    assert not report["outside_plan_zero_or_listed"]
    assert report["outside_plan"]["formulas"]["unlisted"] == {"math.verbalize@enrichment": 1}
    for bad in ({**listed[0], "phase": "executor"}, {**listed[0], "owner": ""}, {**listed[0], "phase": None}):
        with pytest.raises(ValueError):
            profiles.calls_report(_summary(), both, case="formulas", scenario="catalogue", outside=[bad])


def test_a_call_moved_between_families_is_a_family_growth_not_hidden_by_the_capability_total():
    reference = _summary(unattributed__pdf_render=2)
    candidate = _summary(unattributed__pdf_render=1, formulas__pdf_render=1)
    report = profiles.calls_report(reference, candidate, case="formulas", scenario="catalogue")
    assert report["by_capability"]["pdf.render"] == {"reference": 2, "candidate": 2, "delta": 0, "reallocated": True}
    assert report["by_family_capability"]["formulas/pdf.render"]["delta"] == 1
    assert report["grew"] and not report["do_not_grow"]


def test_concurrent_calls_are_each_recorded_once_with_their_phase():
    meter = PhaseMeter()
    fake = CatalogueToolbox({}, catalogue=None, meter=meter)
    barrier = threading.Barrier(8)
    url = "http://toolbox.differential.test/v1/capabilities/math.convert:execute"

    def call():
        barrier.wait()
        fake.handle(httpx.Request("POST", url))

    meter.phase = "executor"
    threads = [threading.Thread(target=call) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(fake.records) == len(fake.calls) == 8
    assert {record.phase for record in fake.records} == {"executor"}


def test_the_unavailable_scenario_withholds_a_capability_from_the_catalogue():
    catalogue = profiles.scenario_catalogue(profiles.SCENARIOS["unavailable"])
    assert "math.convert" not in {item["id"] for item in catalogue["capabilities"]}
    assert all("math.convert" not in item["capabilities"] for item in catalogue["providers"])
    assert profiles.scenario_catalogue(profiles.SCENARIOS["offline"]) is None


# --- whole runs ------------------------------------------------------------------------------------


def test_offline_the_causal_profile_falls_back_and_the_experiment_is_invalid(tmp_path):
    """The control: with the gate off there is no catalogue, so the causal stage does not run (#1063).

    The document is the 2.4 one plus the fallback warning, which a reader gets
    and so is never volatile; the calls are the same. And the experiment is
    invalid: a fallback is never the causal profile's result.
    """
    planner = tmp_path / "fast-downward.py"
    planner.write_text("")
    report = profiles.compare_case(FORMULAS, "offline", fast_downward=planner)
    assert report["experiment"] == {"valid": False, "causal_result": "fallback", "eligible": False,
                                    "reason": report["causal_stage"]["reason"]}
    assert report["documents"]["differences"] == [{"kind": "added", "path": "/technical_warnings/0"}]
    assert report["calls"]["obligations@2.4"] == report["calls"]["causal@1"] and report["unhandled"] == []
    # What ADR-0037 measured: the 2.4 canonical build verbalizes outside the plan.
    assert report["calls"]["obligations@2.4"]["outside_plan"]["formulas"]["math.verbalize@canonical"] > 0
    assert report["method"]["harness"] == runner.identity()
    assert report["method"]["inherited_volatile"]["pointers"] == sorted(runner.VOLATILE_POINTERS)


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
    """The comparison itself, recorded whatever it finds.

    The test requires a valid experiment: the causal stage planned and its
    loop ended (completed, or incomplete, which is the causal profile's
    result in an adverse scenario). A fallback for want of a catalogue or a
    planner, or an error of the infrastructure, fails it. Equivalence and the
    call criteria are the report's, not this test's.
    """
    report = profiles.compare_case(runner.CASES / case / "case.json", scenario, fast_downward=Path(FAST_DOWNWARD))
    out = os.environ.get("PROFILE_COMPARISON_REPORT")
    if out:  # written first, so a failing run still leaves its evidence
        path = Path(out) / f"{case}-{scenario}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(profiles.dumps(report), encoding="utf-8")
    assert report["experiment"]["valid"], report["experiment"]
    assert set(report["documents"]) == {"equivalent", "differences", "volatile"}
    assert {"do_not_grow", "outside_plan_zero_or_listed"} <= set(report["calls"]["verdict"])
    assert report["unhandled"] == []
    json.dumps(report)  # the report is plain JSON
