"""The causal plan: its contract, the reading of a plan and the independent validator (#934 PR 3a)."""

from __future__ import annotations

import dataclasses
import hashlib

import pytest
from pddl_support import build_element, build_manifest
from pydantic import ValidationError

from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.planning.causal_formulas import compile_formula_problem
from acessilia_core.planning.causal_plan import (
    PROFILE,
    PROFILE_VERSION,
    CausalPlan,
    CausalPlanError,
    CausalStep,
    build_causal_plan,
    parse_causal_plan,
    validate_causal_plan,
)
from acessilia_core.planning.profiles import CAUSAL_PROFILE

FULL = {"pdf.render@3", "math.recognize@2", "math.convert@2", "math.verbalize@2"}
LATEX = r"\frac{a}{b}"
BOX = BoundingBox(left=10, top=10, right=90, bottom=40, coord_origin="TOPLEFT")
FULL_ROUTE = ["convert-formula-to-mathml", "verbalize-formula", "deliver-formula"]


def _formula(element_id="Eq_1", *, text=LATEX, reading_order=1):
    element = build_element(element_id, "formula", text=text, metadata={}, reading_order=reading_order)
    element.page_number = 1
    element.provenance = [Provenance(page_number=1, bbox=BOX)]
    return element


def _problem(*elements, offered=FULL, allow=True):
    manifest = build_manifest(list(elements), [])
    return compile_formula_problem(manifest, offered=offered, allow_degraded_delivery=allow)


def _sas(*actions, symbol="eq-1"):
    return "".join(f"({action} {symbol})\n" for action in actions) + "; cost = 0 (general cost)\n"


def _plan(problem, *actions, symbol="eq-1"):
    return build_causal_plan(problem, planner="test", steps=parse_causal_plan(_sas(*actions, symbol=symbol), problem))


def _rejected(plan, problem, match):
    with pytest.raises(CausalPlanError, match=match):
        validate_causal_plan(plan, problem)


def _resealed(problem, plan, index, **changes):
    """``plan`` with one step changed, rebuilt so that its digest is consistent again."""
    steps = [step.model_copy(update=changes) if step.index == index else step for step in plan.steps]
    return build_causal_plan(problem, planner=plan.planner, steps=steps)


def _retexted(problem, text):
    return dataclasses.replace(problem, text=text, sha256=hashlib.sha256(text.encode()).hexdigest())


# --- reading a plan ---------------------------------------------------------------


def test_a_plan_maps_symbols_to_elements_and_actions_to_their_bindings():
    problem = _problem(_formula())
    plan = _plan(problem, *FULL_ROUTE)
    assert [step.arguments for step in plan.steps] == [["Eq_1"]] * 3
    assert [step.binding for step in plan.steps] == ["math.convert@2", "math.verbalize@2", None]
    assert [step.expected_cost for step in plan.steps] == [10, 20, 0]
    assert plan.expected_total_cost == 30
    assert (plan.manifest_id, plan.manifest_sha256) == (problem.manifest_id, problem.manifest_sha256)
    assert plan.problem_name == "formula-pilot" and plan.snapshot_sha256 == problem.snapshot_sha256
    assert [fragment.owner for fragment in plan.domain.fragments] == [ref.owner for ref in problem.domain.fragments]


def test_the_plan_profile_is_the_shared_causal_profile():
    assert (PROFILE, str(PROFILE_VERSION)) == (CAUSAL_PROFILE.name, CAUSAL_PROFILE.version)


def test_planner_names_are_case_insensitive():
    steps = parse_causal_plan("(CONVERT-FORMULA-TO-MATHML EQ-1)\n", _problem(_formula()))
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
    with pytest.raises(CausalPlanError, match=match):
        parse_causal_plan(text, _problem(_formula()))


def test_an_action_the_snapshot_does_not_offer_is_not_in_the_plan():
    problem = _problem(_formula(), offered={"math.recognize@2", "math.convert@2"})
    with pytest.raises(CausalPlanError, match="does not compose"):
        parse_causal_plan(_sas("verbalize-formula"), problem)


# --- identity -------------------------------------------------------------------------


def test_the_plan_digest_identifies_the_concrete_plan():
    problem = _problem(_formula())
    first = _plan(problem, *FULL_ROUTE)
    swapped = _plan(problem, "verbalize-formula", "convert-formula-to-mathml", "deliver-formula")
    validate_causal_plan(swapped, problem)
    assert first.plan_sha256 != swapped.plan_sha256 and first.plan_id != swapped.plan_id
    # Rebuilt later, the same plan keeps its identity: the timestamp is not part of it.
    assert _plan(problem, *FULL_ROUTE).plan_sha256 == first.plan_sha256
    assert first.plan_id == f"causal-plan-{first.plan_sha256[:16]}"


def test_manifests_with_the_same_projection_are_told_apart():
    one = _problem(_formula(), build_element("p", "paragraph", text="one"))
    other = _problem(_formula(), build_element("p", "paragraph", text="other"))
    assert one.text == other.text and one.manifest_sha256 != other.manifest_sha256
    _rejected(_plan(one, *FULL_ROUTE), other, "another manifest")


@pytest.mark.parametrize(
    ("change", "match"),
    [
        pytest.param({"manifest_id": "other"}, "another manifest", id="manifest-id"),
        pytest.param({"manifest_revision": 99}, "another manifest", id="manifest-revision"),
        pytest.param({"manifest_sha256": "0" * 64}, "another manifest", id="manifest-digest"),
        pytest.param({"snapshot_sha256": "0" * 64}, "another catalogue snapshot", id="snapshot"),
    ],
)
def test_a_plan_built_for_another_identity_is_rejected(change, match):
    problem = _problem(_formula())
    steps = _plan(problem, *FULL_ROUTE).steps
    _rejected(build_causal_plan(dataclasses.replace(problem, **change), planner="test", steps=steps), problem, match)


def test_a_plan_for_another_problem_or_fragment_revision_is_rejected():
    problem = _problem(_formula())
    plan = _plan(problem, *FULL_ROUTE)
    _rejected(plan, _problem(_formula("f2")), "another manifest")
    fragments = (dataclasses.replace(problem.domain.fragments[0], revision=9), *problem.domain.fragments[1:])
    revised = dataclasses.replace(problem, domain=dataclasses.replace(problem.domain, fragments=fragments))
    _rejected(plan, revised, "another composed domain")


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"expected_total_cost": 999}, id="total"),
        pytest.param({"planner": "evil"}, id="planner"),
        pytest.param({"problem_name": "other"}, id="problem-name"),
        pytest.param({"manifest_id": "other"}, id="manifest"),
    ],
)
def test_a_plan_changed_after_it_was_built_is_rejected(change):
    # model_copy skips the model's validators; the validator checks again.
    problem = _problem(_formula())
    _rejected(_plan(problem, *FULL_ROUTE).model_copy(update=change), problem, "add up to|digest")


def test_indices_and_steps_changed_in_place_are_rejected():
    problem = _problem(_formula())
    plan = _plan(problem, *FULL_ROUTE)
    plan.steps[1].index = 5
    _rejected(plan, problem, "consecutive")
    plan = _plan(problem, *FULL_ROUTE)
    plan.steps.pop()
    _rejected(plan, problem, "add up to|digest")


def test_texts_that_do_not_match_their_digests_are_rejected():
    problem = _problem(_formula())
    plan = _plan(problem, *FULL_ROUTE)
    _rejected(plan, dataclasses.replace(problem, text=problem.text + " "), "problem text does not match")
    domain = dataclasses.replace(problem.domain, text=problem.domain.text + " ")
    _rejected(plan, dataclasses.replace(problem, domain=domain), "domain text does not match")


def test_a_problem_without_a_goal_is_not_trivially_solved():
    problem = _problem(_formula())
    plan = _plan(problem, "convert-formula-to-mathml")
    lines = [line for line in problem.text.splitlines() if not line.strip().startswith("(:goal")]
    _rejected(plan, _retexted(problem, "\n".join(lines)), "no :goal")


@pytest.mark.parametrize(
    "goal",
    [
        pytest.param("(:goal (= ?x ?x))", id="equality"),
        pytest.param("(:goal (and (not (formula-delivered eq-1))))", id="negation"),
        pytest.param("(:goal (and (formula-delivered f9)))", id="undeclared-object"),
        pytest.param("(:goal (and (formula-delivered ?x)))", id="variable"),
    ],
)
def test_a_goal_must_be_ground_positive_atoms_over_declared_objects(goal):
    problem = _problem(_formula())
    plan = _plan(problem, "convert-formula-to-mathml")
    text = problem.text.replace("(:goal (and (formula-delivered eq-1)))", goal)
    assert text != problem.text
    _rejected(plan, _retexted(problem, text), "outside the supported subset")


# --- plans the validator accepts ------------------------------------------------


def test_valid_plans_of_the_pilot_states_pass():
    problem = _problem(_formula())
    validate_causal_plan(_plan(problem, *FULL_ROUTE), problem)

    problem = _problem(_formula(text="x mais y"))
    validate_causal_plan(_plan(problem, "crop-formula-region", "recognize-formula", *FULL_ROUTE), problem)

    problem = _problem(_formula(), offered={"math.recognize@2", "math.convert@2"})
    validate_causal_plan(_plan(problem, "deliver-formula-degraded"), problem)


def test_a_document_without_formulas_has_a_valid_empty_plan():
    problem = _problem(build_element("p", "paragraph", text="x"))
    plan = build_causal_plan(problem, planner="test", steps=[])
    validate_causal_plan(plan, problem)
    assert plan.expected_total_cost == 0


# --- plans the validator rejects ------------------------------------------------


def test_an_action_whose_precondition_does_not_hold_is_rejected():
    # Converting needs LaTeX; a formula with only a region has none yet.
    problem = _problem(_formula(text="x mais y"))
    _rejected(_plan(problem, *FULL_ROUTE), problem, r"step 0: the precondition of convert")


def test_a_result_recognition_dropped_cannot_be_delivered():
    formula = _formula(text="x mais y")
    variables = document_variables(build_manifest([formula], []))
    for key, value in (("mathml", "<math/>"), ("verbalization", "x mais y")):
        formula.metadata[key] = value
        record_conversion(formula, key, value, variables)
    problem = _problem(formula)
    assert {"(has-mathml eq-1)", "(has-speech eq-1)"} <= set(problem.facts)
    # Recognition replaces the LaTeX and drops MathML and speech (its effects).
    _rejected(
        _plan(problem, "crop-formula-region", "recognize-formula", "deliver-formula"), problem, "step 2: the precondition"
    )


def test_a_plan_that_does_not_reach_the_goal_is_rejected():
    problem = _problem(_formula())
    _rejected(_plan(problem, "convert-formula-to-mathml"), problem, "goal")


def test_degraded_delivery_needs_the_policy():
    problem = _problem(_formula(), offered={"math.recognize@2", "math.convert@2"}, allow=False)
    _rejected(_plan(problem, "deliver-formula-degraded"), problem, "precondition of deliver-formula-degraded")


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        pytest.param({"expected_cost": 1}, "costs 10, not 1", id="step-cost"),
        pytest.param({"binding": "math.verbalize@2"}, "bound to math.convert@2", id="binding"),
        pytest.param({"binding": None}, "bound to math.convert@2, not None", id="binding-dropped"),
        pytest.param({"arguments": ["f9"]}, "not an object of the problem", id="unknown-element"),
        pytest.param({"arguments": []}, "takes 1 arguments", id="arity"),
        pytest.param({"action": "summon-formula"}, "not an action", id="unknown-action"),
    ],
)
def test_a_step_that_does_not_match_the_domain_is_rejected(changes, match):
    problem = _problem(_formula())
    _rejected(_resealed(problem, _plan(problem, *FULL_ROUTE), 0, **changes), problem, match)


def test_an_object_of_another_type_is_not_an_argument():
    problem = _problem(_formula())
    # A problem that also declares an element that is not a formula.
    text = problem.text.replace("(:objects eq-1 - formula)", "(:objects eq-1 - formula p - element)")
    other = dataclasses.replace(_retexted(problem, text), objects={**problem.objects, "p": "p"})
    plan = _resealed(other, _plan(other, *FULL_ROUTE), 0, arguments=["p"])
    _rejected(plan, other, "'p' is a element, not a formula")


# --- the contract ------------------------------------------------------------------


def test_the_contract_checks_its_fields():
    payload = _plan(_problem(_formula()), *FULL_ROUTE).model_dump(by_alias=True)
    with pytest.raises(ValidationError, match="consecutive"):
        CausalPlan.model_validate({**payload, "steps": payload["steps"][1:]})
    with pytest.raises(ValidationError, match="add up to 30"):
        CausalPlan.model_validate({**payload, "expected_total_cost": 31})
    with pytest.raises(ValidationError, match="schema"):
        CausalPlan.model_validate({**payload, "$schema": "urn:a11y-devs:schema:nominal-plan:1.0.0"})
    with pytest.raises(ValidationError):
        CausalStep(index=0, action="verbalize-formula", arguments=["f1"], binding="math.verbalize", expected_cost=20)
    with pytest.raises(ValidationError, match="binding"):
        CausalStep.model_validate({"index": 0, "action": "deliver-formula", "arguments": ["f1"], "expected_cost": 0})
    plan = CausalPlan.model_validate(payload)
    assert CausalPlan.model_validate_json(plan.model_dump_json(by_alias=True)) == plan
