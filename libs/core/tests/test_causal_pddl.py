"""The causal profile's PDDL reader: the supported subset and its invariants (#934 PR 3a)."""

from __future__ import annotations

import pytest
from pddl_support import build_element, build_manifest

from acessilia_core.planning.causal_formulas import compile_formula_problem
from acessilia_core.planning.causal_pddl import (
    CausalDomain,
    CausalPddlError,
    read_domain,
    read_problem,
)

FULL = {"math.recognize@1", "math.convert@2", "math.verbalize@2"}


@pytest.fixture(scope="module")
def problem():
    formula = build_element("f1", "formula", text=r"\frac{a}{b}", metadata={}, reading_order=1)
    manifest = build_manifest([formula], [])
    return compile_formula_problem(manifest, offered=FULL, allow_degraded_delivery=True)


def test_the_production_domain_and_problem_are_read(problem):
    domain = read_domain(problem.domain.text)
    task = read_problem(problem.text, domain)
    assert domain.is_a("formula", "element") and domain.is_a("formula", "object")
    assert domain.predicates["has-latex"] == ("formula",)
    assert domain.actions["recognize-formula"].cost == 15
    assert task.goal == {("formula-delivered", "f1")} and ("has-latex", "f1") in task.init


_CONVERT = "    :precondition (has-latex ?f)\n    :effect (and (has-mathml ?f) (increase (total-cost) 10))"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("(:requirements :action-costs", "(:requirements :action-costs :conditional-effects",
                     id="requirement"),
        pytest.param("  (:predicates", "  (:constants x - formula)\n  (:predicates", id="section"),
        pytest.param("  (:functions (total-cost) - number)\n",
                     "  (:functions (total-cost) - number)\n  (:functions (total-cost) - number)\n",
                     id="repeated-section"),
        pytest.param("formula - element", "formula - shape\n    shape - formula", id="type-cycle"),
        pytest.param("formula - element", "formula - thing", id="undeclared-parent"),
        pytest.param("element - object", "- object", id="malformed-typed-list"),
        pytest.param("(has-latex ?a0 - formula)", "(has-latex ?a0 - shape)", id="predicate-type"),
        pytest.param(":precondition (has-latex ?f)", ":precondition (or (has-latex ?f))", id="or"),
        pytest.param(":precondition (has-latex ?f)", ":precondition (not (has-mathml ?f))",
                     id="negation-without-requirement"),
        pytest.param(":precondition (has-latex ?f)", ":precondition (= ?f ?f)", id="equality-without-requirement"),
        pytest.param(":precondition (has-latex ?f)", ":precondition (has-latex nowhere)", id="constant"),
        pytest.param(":precondition (has-latex ?f)", ":precondition (has-latex ?g)", id="undeclared-variable"),
        pytest.param(":parameters (?f - formula)\n    :precondition (has-latex ?f)\n    :effect (and (has-mathml",
                     ":parameters (?f - formula ?f - formula)\n    :precondition (has-latex ?f)\n"
                     "    :effect (and (has-mathml", id="duplicate-parameter"),
        pytest.param(_CONVERT, "    :precondition (has-latex ?f)", id="missing-effect"),
        pytest.param("(increase (total-cost) 10)", "(increase (total-cost) (cost ?f))", id="numeric-cost"),
        pytest.param("(increase (total-cost) 10)", "(= ?f ?f)", id="equality-effect"),
        pytest.param("(define (domain", "(define (domain (", id="unclosed"),
    ],
)
def test_constructions_outside_the_subset_are_rejected(problem, old, new):
    assert old in problem.domain.text
    with pytest.raises(CausalPddlError):
        read_domain(problem.domain.text.replace(old, new, 1))


def test_equality_needs_its_requirement_and_declared_parameters(problem):
    text = problem.domain.text.replace("(:requirements :action-costs", "(:requirements :action-costs :equality")
    read_domain(text.replace(":precondition (has-latex ?f)", ":precondition (and (has-latex ?f) (= ?f ?f))", 1))
    with pytest.raises(CausalPddlError, match="two declared parameters"):
        read_domain(text.replace(":precondition (has-latex ?f)", ":precondition (= ?f nowhere)", 1))


def test_a_negation_applies_to_an_atom_only(problem):
    text = problem.domain.text.replace(
        "(:requirements :action-costs", "(:requirements :action-costs :negative-preconditions"
    )
    read_domain(text.replace(":precondition (has-latex ?f)", ":precondition (not (has-mathml ?f))", 1))
    with pytest.raises(CausalPddlError, match="unknown predicate in \\(not"):
        read_domain(text.replace(":precondition (has-latex ?f)", ":precondition (not (not (has-latex ?f)))", 1))


def test_cost_needs_the_total_cost_function(problem):
    text = problem.domain.text.replace("  (:functions (total-cost) - number)\n", "")
    with pytest.raises(CausalPddlError, match="increase"):
        read_domain(text)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("  (:domain acessilia-causal-formulas)\n", "", id="no-domain"),
        pytest.param("(:domain acessilia-causal-formulas)", "(:domain other)", id="other-domain"),
        pytest.param("  (:metric minimize (total-cost))\n", "", id="no-metric"),
        pytest.param("(:objects f1 - formula)", "(:objects f1 - formula f1 - formula)", id="duplicate-object"),
        pytest.param("(:objects f1 - formula)", "(:objects f1 - shape)", id="object-type"),
        pytest.param("(:objects f1 - formula)", "(:objects f1 - element)", id="fact-type"),
        pytest.param("    (has-latex f1)", "    (has-latex f2)", id="undeclared-fact-object"),
        pytest.param("    (has-latex f1)", "    (not (has-mathml f1))", id="negative-fact"),
        pytest.param("(:goal (and (formula-delivered f1)))",
                     "(:goal (and (formula-delivered f1)))\n  (:goal (and))", id="two-goals"),
    ],
)
def test_problems_outside_the_compiler_form_are_rejected(problem, old, new):
    domain = read_domain(problem.domain.text)
    assert old in problem.text
    with pytest.raises(CausalPddlError):
        read_problem(problem.text.replace(old, new, 1), domain)


def test_an_empty_goal_and_no_objects_are_read():
    manifest = build_manifest([build_element("p", "paragraph", text="x")], [])
    empty = compile_formula_problem(manifest, offered=FULL, allow_degraded_delivery=True)
    task = read_problem(empty.text, read_domain(empty.domain.text))
    assert not task.objects and not task.goal


def test_subtyping_terminates_on_a_cyclic_hierarchy():
    domain = CausalDomain("d", frozenset(), {"a": "b", "b": "a"}, {}, False, {})
    assert not domain.is_a("a", "element")
