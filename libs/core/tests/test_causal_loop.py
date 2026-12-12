"""The causal closed loop: rounds, budgets, the snapshot and the final report (#934 PR 3b)."""

from __future__ import annotations

from dataclasses import replace
from types import MappingProxyType

import pytest
from causal_support import SearchPlanner
from pddl_support import build_element, build_manifest

from acessilia_core.execution.causal_actions import ActionOutcome, CausalActionRegistry
from acessilia_core.execution.causal_executor import Delivery
from acessilia_core.execution.causal_loop import _status, run_causal_loop
from acessilia_core.manifest.derived import record_derived
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.planning.causal_engine import CausalPlanningResult

FULL = frozenset({"math.recognize@2", "math.convert@2", "math.verbalize@2"})
LATEX = r"a(b+c) = \frac{1}{2}"


def _formula(element_id="f1", text=LATEX, reading_order=1, **metadata):
    return build_element(element_id, "formula", text=text, metadata=metadata, reading_order=reading_order)


def _writer(key, value):
    def handler(manifest, element_ids):
        variables = document_variables(manifest)
        for element in manifest.elements:
            if element.id in element_ids:
                element.metadata[key] = value
                record_conversion(element, key, value, variables)
        return ActionOutcome("succeeded")

    return handler


def _registry(**overrides):
    handlers = {"math.convert@2": _writer("mathml", "<math/>"), "math.verbalize@2": _writer("verbalization", "fala")}
    handlers.update(overrides)
    return CausalActionRegistry(handlers)


def _run(*elements, registry=None, offered=FULL, allow=True, **kwargs):
    manifest = build_manifest(list(elements or [_formula()]), [])
    planner = SearchPlanner()
    report = run_causal_loop(
        manifest, planner, registry or _registry(), offered=offered, allow_degraded_delivery=allow, **kwargs
    )
    return report, planner, manifest


def _failing(status, times=None):
    """A handler that fails ``times`` times (always, by default), then writes speech."""
    calls = []

    def handler(manifest, element_ids):
        calls.append(element_ids)
        if times is None or len(calls) <= times:
            return ActionOutcome(status, "no")
        return _writer("verbalization", "fala")(manifest, element_ids)

    return handler


def test_a_formula_is_converted_verbalized_and_delivered():
    report, planner, _ = _run()
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert report.calls == {"math.convert@2": 1, "math.verbalize@2": 1} and report.replans == 0
    # Recognition has no handler, so it is never offered.
    assert report.withdrawn == {"math.recognize@2": "no-handler"}
    assert planner.calls == [frozenset({"math.convert@2", "math.verbalize@2"})]


def test_current_results_are_reused_without_a_call():
    formula = _formula()
    variables = document_variables(build_manifest([formula], []))
    for key, value in (("mathml", "<math/>"), ("verbalization", "fala")):
        formula.metadata[key] = value
        record_conversion(formula, key, value, variables)
    report, _, _ = _run(formula)
    assert report.outcome == "completed" and report.calls == {}
    assert [step.action for step in report.rounds[0].execution.steps] == ["deliver-formula"]


def test_an_unavailable_capability_leaves_the_snapshot_and_the_policy_degrades():
    report, planner, _ = _run(registry=_registry(**{"math.verbalize@2": _failing("unavailable")}))
    assert report.withdrawn["math.verbalize@2"] == "unavailable"
    assert planner.calls[1] == frozenset({"math.convert@2"})
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered-degraded"}
    assert report.calls["math.verbalize@2"] == 1


def test_with_a_restrictive_policy_an_unavailable_route_is_unsolvable():
    report, _, _ = _run(registry=_registry(**{"math.verbalize@2": _failing("unavailable")}), allow=False)
    assert report.outcome == "unsolvable" and report.formulas == {"f1": "pending"}


def test_a_failing_capability_is_retried_within_its_budget():
    report, _, _ = _run(registry=_registry(**{"math.verbalize@2": _failing("failed", times=1)}))
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert report.calls["math.verbalize@2"] == 2 and "math.verbalize@2" not in report.withdrawn
    # The MathML of the first round is reused, not converted again.
    assert report.calls["math.convert@2"] == 1


def test_an_exhausted_budget_withdraws_the_capability_then_degrades():
    report, _, _ = _run(registry=_registry(**{"math.verbalize@2": _failing("failed")}), failure_budget=2)
    assert report.withdrawn["math.verbalize@2"] == "failures-exhausted"
    assert report.calls["math.verbalize@2"] == 2
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered-degraded"}


def test_an_effect_not_observed_spends_an_attempt():
    liar = lambda manifest, ids: ActionOutcome("succeeded")  # noqa: E731
    report, _, _ = _run(registry=_registry(**{"math.verbalize@2": liar}), failure_budget=1)
    assert report.withdrawn["math.verbalize@2"] == "failures-exhausted"
    assert report.rounds[0].execution.failed_step.status == "effect-not-observed"


def test_replans_are_bounded():
    report, _, _ = _run(registry=_registry(**{"math.verbalize@2": _failing("failed")}),
                        failure_budget=10, max_replans=2)
    assert report.outcome == "replan-limit" and report.replans == 2
    assert report.formulas == {"f1": "pending"}


def test_a_formula_found_while_the_plan_ran_is_a_discovery():
    # A step finds a new formula (as recognition or a description may): the
    # plan is carried out, a goal is still open, so the loop plans again.
    convert = _writer("mathml", "<math/>")

    def convert_and_find(manifest, element_ids):
        if not any(element.id == "f2" for element in manifest.elements):
            manifest.elements.append(_formula("f2", text=r"\sqrt{x}", reading_order=2))
        return convert(manifest, element_ids)

    report, _, _ = _run(registry=_registry(**{"math.convert@2": convert_and_find}))
    assert report.outcome == "completed" and report.replans == 1
    assert report.rounds[0].execution.outcome == "completed"
    assert report.formulas == {"f1": "delivered", "f2": "delivered"}
    assert report.calls == {"math.convert@2": 2, "math.verbalize@2": 2}


def test_an_unresolved_formula_stays_pending_for_review():
    report, _, _ = _run(_formula(), _formula("f2", reading_order=2, formula_classification={"status": "unresolved"}))
    assert report.outcome == "completed"
    assert report.formulas == {"f1": "delivered", "f2": "needs-review"} and report.needs_review == ("f2",)


def test_only_unresolved_formulas_is_not_full_accessibility():
    report, _, _ = _run(_formula(formula_classification={"status": "unresolved"}))
    assert report.outcome == "completed" and report.formulas == {"f1": "needs-review"}


@pytest.mark.parametrize("outcome", ["search-incomplete", "resource-limit", "invalid-plan", "error"])
def test_a_planning_outcome_without_a_plan_ends_the_loop_with_its_name(outcome):
    class Stuck:
        def plan(self, manifest, *, offered, allow_degraded_delivery, delivered=(), review_allowed=False):
            problem = SearchPlanner().plan(manifest, offered=offered, allow_degraded_delivery=True).problem
            return CausalPlanningResult(outcome, problem, "stuck", MappingProxyType({}))

    manifest = build_manifest([_formula()], [])
    report = run_causal_loop(manifest, Stuck(), _registry(), offered=FULL, allow_degraded_delivery=True)
    assert report.outcome == outcome and len(report.rounds) == 1


def test_the_snapshot_is_required():
    with pytest.raises(ValueError, match="snapshot is required"):
        run_causal_loop(build_manifest([], []), SearchPlanner(), _registry(), offered=None,  # type: ignore[arg-type]
                        allow_degraded_delivery=True)


# --- review of #1030 ---------------------------------------------------------------------


def test_legacy_text_that_is_not_mathml_is_converted_again():
    formula = _formula(mathml="not mathml at all", verbalization="fala")
    report, _, manifest = _run(formula)
    assert report.calls == {"math.convert@2": 1} and report.formulas == {"f1": "delivered"}
    assert manifest.elements[0].metadata["mathml"] == "<math/>"


def test_a_plan_the_executor_refuses_ends_the_loop_with_invalid_plan():
    class Tampering(SearchPlanner):
        def plan(self, manifest, *, offered, allow_degraded_delivery, delivered=(), review_allowed=False):
            result = super().plan(manifest, offered=offered, allow_degraded_delivery=allow_degraded_delivery,
                                  delivered=delivered)
            return replace(result, plan=result.plan.model_copy(update={"expected_total_cost": 0}))

    manifest = build_manifest([_formula()], [])
    report = run_causal_loop(manifest, Tampering(), _registry(), offered=FULL, allow_degraded_delivery=True)
    assert report.outcome == "invalid-plan" and "add up to" in report.rounds[0].refused
    assert report.calls == {}


def test_a_planner_error_propagates():
    class Broken:
        def plan(self, manifest, *, offered, allow_degraded_delivery, delivered=(), review_allowed=False):
            raise FileNotFoundError("planner")

    with pytest.raises(FileNotFoundError):
        run_causal_loop(build_manifest([_formula()], []), Broken(), _registry(), offered=FULL,
                        allow_degraded_delivery=True)


def test_a_plan_for_an_older_manifest_is_planned_again():
    class Racing(SearchPlanner):
        def plan(self, manifest, *, offered, allow_degraded_delivery, delivered=(), review_allowed=False):
            result = super().plan(manifest, offered=offered, allow_degraded_delivery=allow_degraded_delivery,
                                  delivered=delivered)
            if len(self.calls) == 1:
                manifest.elements[0].metadata["note"] = "changed after planning"
            return result

    manifest = build_manifest([_formula()], [])
    report = run_causal_loop(manifest, Racing(), _registry(), offered=FULL, allow_degraded_delivery=True)
    assert report.rounds[0].execution.outcome == "stale-plan"
    assert report.outcome == "completed" and report.replans == 1


def test_a_lost_precondition_spends_no_budget_and_no_call():
    def convert_and_lose_the_latex(manifest, ids):
        element = manifest.elements[0]
        element.text = "x mais y"
        outcome = _writer("mathml", "<math/>")(manifest, ids)
        record_derived(element, "mathml")
        return outcome

    verbalized = []
    registry = _registry(**{"math.convert@2": convert_and_lose_the_latex,
                            "math.verbalize@2": lambda manifest, ids: verbalized.append(ids) or ActionOutcome("failed")})
    formula = _formula()
    report, _, _ = _run(formula, registry=registry)
    steps = [step for round_ in report.rounds if round_.execution for step in round_.execution.steps]
    assert [step.status for step in steps] == ["confirmed", "precondition-not-observed"]
    assert "math.verbalize@2" not in report.withdrawn and not verbalized
    assert report.outcome == "unsolvable" and report.formulas == {"f1": "pending"}


def test_representations_without_a_confirmed_delivery_are_ready_not_delivered():
    def speak_then_report_failure(manifest, ids):
        _writer("verbalization", "fala")(manifest, ids)
        return ActionOutcome("failed", "said it failed")

    report, _, _ = _run(registry=_registry(**{"math.verbalize@2": speak_then_report_failure}), max_replans=0)
    assert report.outcome == "replan-limit" and report.formulas == {"f1": "ready"}


def test_a_delivery_counts_only_for_the_content_it_delivered():
    facts = frozenset({"has-latex", "has-mathml", "has-speech"})
    assert _status(Delivery("deliver-formula", "r1"), "r1", facts) == "delivered"
    assert _status(Delivery("deliver-formula", "r1"), "r2", facts) == "ready"
    assert _status(Delivery("deliver-formula-degraded", "r1"), "r1", frozenset({"has-latex"})) == "delivered-degraded"
    assert _status(Delivery("deliver-formula-degraded", "r1"), "r2", frozenset({"has-latex"})) == "pending"


@pytest.mark.parametrize("bounds", [{"failure_budget": 0}, {"max_replans": -1}])
def test_the_bounds_are_checked(bounds):
    with pytest.raises(ValueError, match="failure_budget"):
        _run(**bounds)


def test_failures_of_one_formula_spend_the_budget_for_all():
    # The documented granularity: per capability, across the job's formulas.
    def verbalize_only_f2(manifest, ids):
        if ids == ("f1",):
            return ActionOutcome("failed", "f1 rejected")
        return _writer("verbalization", "fala")(manifest, ids)

    report, _, _ = _run(_formula(), _formula("f2", text=r"\sqrt{x}", reading_order=2),
                        registry=_registry(**{"math.verbalize@2": verbalize_only_f2}), failure_budget=1)
    assert report.withdrawn["math.verbalize@2"] == "failures-exhausted"
