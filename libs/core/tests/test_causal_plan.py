"""The causal plan: its contract, the reading of a plan and the independent validator (#934 PR 3a)."""

from __future__ import annotations

import pytest
from pddl_support import build_element, build_manifest
from pydantic import ValidationError

from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.planning.causal_formulas import compile_formula_problem
from acessilia_core.planning.causal_pddl import CausalPddlError, read_domain
from acessilia_core.planning.causal_plan import (
    CausalPlan,
    CausalPlanError,
    CausalStep,
    build_causal_plan,
    parse_causal_plan,
    validate_causal_plan,
)

FULL = {"math.recognize@1", "math.convert@1", "math.verbalize@1"}
LATEX = r"\frac{a}{b}"
BOX = BoundingBox(left=10, top=10, right=90, bottom=40, coord_origin="TOPLEFT")
FULL_ROUTE = ["convert-formula-to-mathml", "verbalize-formula", "deliver-formula"]


def _formula(element_id="Eq_1", *, text=LATEX, reading_order=1):
    element = build_element(element_id, "formula", text=text, metadata={}, reading_order=reading_order)
    element.page_number = 1
    element.provenance = [Provenance(page_number=1, bbox=BOX)]
    return element


def _setup(*elements, offered=FULL, allow=True):
    manifest = build_manifest(list(elements), [])
    return manifest, compile_formula_problem(manifest, offered=offered, allow_degraded_delivery=allow)


def _sas(*actions, symbol="eq-1"):
    return "".join(f"({action} {symbol})\n" for action in actions) + "; cost = 0 (general cost)\n"


def _plan(manifest, problem, *actions, symbol="eq-1"):
    steps = parse_causal_plan(_sas(*actions, symbol=symbol), problem)
    return build_causal_plan(manifest, problem, planner="test", steps=steps)


def _rejected(plan, problem, match):
    with pytest.raises(CausalPlanError, match=match):
        validate_causal_plan(plan, problem)


# --- reading a plan ---------------------------------------------------------------


def test_a_plan_maps_symbols_to_elements_and_actions_to_their_bindings():
    manifest, problem = _setup(_formula())
    plan = _plan(manifest, problem, *FULL_ROUTE)
    assert [step.arguments for step in plan.steps] == [["Eq_1"]] * 3
    assert [step.binding for step in plan.steps] == ["math.convert@1", "math.verbalize@1", None]
    assert [step.expected_cost for step in plan.steps] == [10, 20, 0]
    assert plan.expected_total_cost == 30
    assert plan.profile == "causal" and plan.profile_version == 1
    assert plan.snapshot_sha256 == problem.snapshot_sha256
    assert [fragment.owner for fragment in plan.domain.fragments] == [
        ref.owner for ref in problem.domain.fragments
    ]


def test_planner_names_are_case_insensitive():
    manifest, problem = _setup(_formula())
    steps = parse_causal_plan("(CONVERT-FORMULA-TO-MATHML EQ-1)\n", problem)
    assert steps[0].action == "convert-formula-to-mathml" and steps[0].arguments == ["Eq_1"]


@pytest.mark.parametrize(
    ("text", "match"),
    [
        pytest.param("(summon-formula eq-1)\n", "does not compose", id="unknown-action"),
        pytest.param("(verbalize-formula eq-2)\n", "does not declare", id="unknown-object"),
        pytest.param("(verbalize-formula eq-1 eq-1)\n", "takes 1 arguments", id="arity"),
        pytest.param("verbalize-formula eq-1\n", "not a plan step", id="not-a-step"),
    ],
)
def test_output_that_is_not_a_plan_of_the_problem_is_an_error(text, match):
    _, problem = _setup(_formula())
    with pytest.raises(CausalPlanError, match=match):
        parse_causal_plan(text, problem)


def test_an_action_the_snapshot_does_not_offer_is_not_in_the_plan():
    _, problem = _setup(_formula(), offered={"math.recognize@1", "math.convert@1"})
    with pytest.raises(CausalPlanError, match="does not compose"):
        parse_causal_plan(_sas("verbalize-formula"), problem)


# --- plans the validator accepts ------------------------------------------------


def test_valid_plans_of_the_pilot_states_pass():
    manifest, problem = _setup(_formula())
    validate_causal_plan(_plan(manifest, problem, *FULL_ROUTE), problem)

    manifest, problem = _setup(_formula(text="x mais y"))
    validate_causal_plan(_plan(manifest, problem, "recognize-formula", *FULL_ROUTE), problem)

    manifest, problem = _setup(_formula(), offered={"math.recognize@1", "math.convert@1"})
    validate_causal_plan(_plan(manifest, problem, "deliver-formula-degraded"), problem)


def test_a_document_without_formulas_has_a_valid_empty_plan():
    manifest, problem = _setup(build_element("p", "paragraph", text="x"))
    plan = build_causal_plan(manifest, problem, planner="test", steps=[])
    validate_causal_plan(plan, problem)
    assert plan.expected_total_cost == 0


# --- plans the validator rejects ------------------------------------------------


def test_an_action_whose_precondition_does_not_hold_is_rejected():
    # Converting needs LaTeX; a formula with only a region has none yet.
    manifest, problem = _setup(_formula(text="x mais y"))
    _rejected(_plan(manifest, problem, *FULL_ROUTE), problem, r"step 0: the precondition of convert")


def test_a_result_recognition_dropped_cannot_be_delivered():
    formula = _formula(text="x mais y")
    variables = document_variables(build_manifest([formula], []))
    for key, value in (("mathml", "<math/>"), ("verbalization", "x mais y")):
        formula.metadata[key] = value
        record_conversion(formula, key, value, variables)
    manifest, problem = _setup(formula)
    assert {"(has-mathml eq-1)", "(has-speech eq-1)"} <= set(problem.facts)
    # Recognition replaces the LaTeX and drops MathML and speech (its effects).
    _rejected(_plan(manifest, problem, "recognize-formula", "deliver-formula"), problem, "step 1: the precondition")


def test_a_plan_that_does_not_reach_the_goal_is_rejected():
    manifest, problem = _setup(_formula())
    _rejected(_plan(manifest, problem, "convert-formula-to-mathml"), problem, "goal")


def test_degraded_delivery_needs_the_policy():
    manifest, problem = _setup(_formula(), offered={"math.recognize@1", "math.convert@1"}, allow=False)
    _rejected(_plan(manifest, problem, "deliver-formula-degraded"), problem, "precondition of deliver-formula-degraded")


def _tampered(plan, index, **changes):
    steps = [step.model_copy(update=changes) if step.index == index else step for step in plan.steps]
    return plan.model_copy(update={"steps": steps, "expected_total_cost": sum(s.expected_cost for s in steps)})


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        pytest.param({"expected_cost": 1}, "costs 10, not 1", id="step-cost"),
        pytest.param({"binding": "math.verbalize@1"}, "bound to math.convert@1", id="binding"),
        pytest.param({"binding": None}, "bound to math.convert@1, not None", id="binding-dropped"),
        pytest.param({"arguments": ["f9"]}, "not a formula of the problem", id="unknown-element"),
        pytest.param({"arguments": []}, "takes 1 arguments", id="arity"),
        pytest.param({"action": "summon-formula"}, "not an action", id="unknown-action"),
    ],
)
def test_a_step_that_does_not_match_the_domain_is_rejected(changes, match):
    manifest, problem = _setup(_formula())
    _rejected(_tampered(_plan(manifest, problem, *FULL_ROUTE), 0, **changes), problem, match)


def test_an_element_of_another_type_is_not_a_formula():
    manifest, problem = _setup(_formula())
    # The symbol table only declares formulas; a paragraph id is no argument.
    plan = _tampered(_plan(manifest, problem, *FULL_ROUTE), 0, arguments=["p"])
    _rejected(plan, problem, "is not a formula")


def test_a_plan_for_another_problem_snapshot_or_domain_is_rejected():
    manifest, problem = _setup(_formula())
    plan = _plan(manifest, problem, *FULL_ROUTE)
    _, other = _setup(_formula("f2"))
    _rejected(plan, other, "another problem")
    _rejected(plan.model_copy(update={"snapshot_sha256": "0" * 64}), problem, "another catalogue snapshot")
    fragments = [plan.domain.fragments[0].model_copy(update={"revision": 9}), *plan.domain.fragments[1:]]
    tampered = plan.model_copy(update={"domain": plan.domain.model_copy(update={"fragments": fragments})})
    _rejected(tampered, problem, "another composed domain")


# --- the supported subset -----------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(("(:requirements :action-costs", "(:requirements :action-costs :conditional-effects"),
                     id="requirement"),
        pytest.param(("(:predicates", "(:constants x - formula)\n  (:predicates"), id="section"),
        pytest.param((":precondition (has-latex ?f)", ":precondition (or (has-latex ?f))"), id="or"),
        pytest.param(("(increase (total-cost) 10)", "(increase (total-cost) (cost ?f))"), id="numeric"),
    ],
)
def test_constructions_outside_the_fragment_contract_are_rejected(change):
    _, problem = _setup(_formula())
    old, new = change
    assert old in problem.domain.text
    with pytest.raises(CausalPddlError):
        read_domain(problem.domain.text.replace(old, new, 1))


# --- the contract ------------------------------------------------------------------


def test_the_contract_checks_indices_and_the_total_cost():
    manifest, problem = _setup(_formula())
    payload = _plan(manifest, problem, *FULL_ROUTE).model_dump(by_alias=True)
    with pytest.raises(ValidationError, match="consecutive"):
        CausalPlan.model_validate({**payload, "steps": payload["steps"][1:]})
    with pytest.raises(ValidationError, match="add up to 30"):
        CausalPlan.model_validate({**payload, "expected_total_cost": 31})
    with pytest.raises(ValidationError):
        CausalStep(index=0, action="verbalize-formula", arguments=["f1"], binding="math.verbalize", expected_cost=20)
    assert CausalPlan.model_validate(payload) == CausalPlan.model_validate_json(
        CausalPlan.model_validate(payload).model_dump_json(by_alias=True)
    )
