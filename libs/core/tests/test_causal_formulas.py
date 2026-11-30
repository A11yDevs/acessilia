"""The causal formula pilot: facts and goals projected from observed formulas (#934 PR 2)."""

from __future__ import annotations

import pytest
from pddl_support import build_element, build_manifest

from acessilia_core.manifest.builder import DEFAULT_METHOD_COSTS
from acessilia_core.pipeline.formula_conversions import (
    conversion_is_current,
    document_variables,
    record_conversion,
)
from acessilia_core.planning.causal_formulas import (
    DOMAIN_NAME,
    compile_formula_problem,
    production_fragments,
)
from acessilia_core.planning.fragments import ActionBinding
from acessilia_core.planning.toolbox_gate import capability_ref

FULL = {"math.recognize@1", "math.convert@1", "math.verbalize@1"}
LATEX = r"\frac{a}{b}"


def _formula(element_id="f1", *, text=LATEX, reading_order=1, **metadata):
    return build_element(element_id, "formula", text=text, metadata=metadata, reading_order=reading_order)


def _facts(*elements, offered=FULL):
    return set(compile_formula_problem(build_manifest(list(elements), []), offered=offered).facts)


def _converted(element, variables, *, key="mathml", value="<math/>"):
    element.metadata[key] = value
    record_conversion(element, key, value, variables)
    return element


# --- production fragments -------------------------------------------------


def test_production_fragments_bind_the_sdk_contract_versions():
    base, capabilities = production_fragments()
    assert base.owner.kind == "core"
    for fragment in capabilities:
        assert fragment.owner.label == capability_ref(fragment.owner.name)


@pytest.mark.parametrize(
    ("action", "cost_key"),
    [
        ("recognize-formula", "formula-recognizer"),
        ("convert-formula-to-mathml", "mathml"),
        ("verbalize-formula", "latex-verbalizer"),
    ],
)
def test_action_costs_match_the_legacy_method_costs(action, cost_key):
    # The legacy route stays comparable: the same preference, stated as action costs.
    text = compile_formula_problem(build_manifest([], []), offered=FULL).domain.text
    block = text.split(f"(:action {action}", 1)[1].split("\n  )", 1)[0]
    assert f"(increase (total-cost) {DEFAULT_METHOD_COSTS[cost_key]})" in block


def test_the_composed_domain_resolves_actions_to_capability_versions():
    problem = compile_formula_problem(build_manifest([], []), offered=FULL)
    assert problem.domain.name == DOMAIN_NAME
    assert problem.domain.bindings["verbalize-formula"] == ActionBinding("math.verbalize", 1)
    assert problem.domain.bindings["deliver-formula"] is None


# --- facts and goals ------------------------------------------------------------


def test_one_goal_per_formula_and_no_obligation_or_order():
    manifest = build_manifest([_formula("f1"), _formula("f2", reading_order=2), build_element("p", "paragraph", text="x")], [])
    problem = compile_formula_problem(manifest, offered=FULL)
    assert "(:goal (and (formula-delivered f1) (formula-delivered f2)))" in problem.text
    assert dict(problem.objects) == {"f1": "f1", "f2": "f2"}
    assert "obligation" not in problem.text


def test_a_formula_without_latex_has_only_its_region():
    assert _facts(_formula(text="x mais y")) == {"(has-region f1)"}


def test_latex_comes_from_the_markup_or_the_recorded_flag():
    assert "(has-latex f1)" in _facts(_formula())
    assert "(has-latex f1)" in _facts(_formula(text="x = y", latex_markup=True))


def test_no_region_once_recognized_or_without_a_page():
    assert "(has-region f1)" not in _facts(_formula(text="x", formula_recognition={"status": "failed"}))
    page_less = _formula(text="x")
    page_less.page_number = None
    assert "(has-region f1)" not in _facts(page_less)


def test_no_region_in_a_source_that_cannot_be_rendered():
    manifest = build_manifest([_formula(text="x")], [])
    manifest.source.media_type = "text/html"
    assert "(has-region f1)" not in compile_formula_problem(manifest, offered=FULL).facts


def test_an_unresolved_formula_is_left_out():
    problem = compile_formula_problem(
        build_manifest([_formula(formula_classification={"status": "unresolved"})], []), offered=FULL
    )
    assert not problem.objects and "(:goal (and))" in problem.text


def test_results_this_core_produced_are_facts_while_current():
    formula = _formula(text=r"a(b+c) = 2")
    variables = document_variables(build_manifest([formula], []))
    _converted(formula, variables)
    _converted(formula, variables, key="verbalization", value="a vezes b mais c")
    assert {"(has-mathml f1)", "(has-speech f1)"} <= _facts(formula)


def test_a_result_a_new_variable_changes_is_not_a_fact():
    formula = _formula(text=r"a(b+c) = 2")
    _converted(formula, document_variables(build_manifest([formula], [])))
    variable = _formula("f2", text="a = 3", reading_order=2)
    assert "(has-mathml f1)" not in _facts(formula, variable)


@pytest.mark.parametrize("origin", ["unknown", "corrected"])
def test_results_of_unknown_or_corrected_origin_are_kept(origin):
    formula = _formula(text=r"a(b+c) = 2")
    _converted(formula, document_variables(build_manifest([formula], [])))
    if origin == "unknown":
        del formula.metadata["formula_conversion"]
    else:
        formula.metadata["mathml"] = "<math>corrected</math>"
    variable = _formula("f2", text="a = 3", reading_order=2)
    assert "(has-mathml f1)" in _facts(formula, variable)


def test_an_empty_result_is_not_a_fact():
    assert "(has-mathml f1)" not in _facts(_formula(mathml="  "))


def test_conversion_is_current_never_changes_the_manifest():
    formula = _formula(text=r"a(b+c) = 2")
    _converted(formula, frozenset())
    before = dict(formula.metadata)
    assert not conversion_is_current(formula, "mathml", frozenset({"a"}))
    assert formula.metadata == before


# --- snapshot, degradation and identity -----------------------------------


def test_without_the_full_route_degradation_is_allowed_only_with_latex():
    offered = {"math.recognize@1", "math.convert@1"}
    problem = compile_formula_problem(build_manifest([_formula(), _formula("f2", text="x", reading_order=2)], []),
                                      offered=offered)
    assert "(degradation-allowed f1)" in problem.facts and "(degradation-allowed f2)" not in problem.facts
    assert "(:action verbalize-formula" not in problem.domain.text
    assert "verbalize-formula" not in problem.domain.bindings


def test_with_the_full_route_degradation_is_not_allowed():
    assert not any("degradation-allowed" in fact for fact in _facts(_formula()))


def test_the_snapshot_is_required_and_identifies_the_problem():
    manifest = build_manifest([_formula()], [])
    with pytest.raises(ValueError, match="snapshot is required"):
        compile_formula_problem(manifest, offered=None)  # type: ignore[arg-type]
    full = compile_formula_problem(manifest, offered=FULL)
    assert compile_formula_problem(manifest, offered=sorted(FULL)).snapshot_sha256 == full.snapshot_sha256
    assert compile_formula_problem(manifest, offered=FULL - {"math.recognize@1"}).snapshot_sha256 != full.snapshot_sha256
    empty = compile_formula_problem(manifest, offered=())
    assert [ref.owner for ref in empty.domain.fragments] == ["causal-formulas"]


def test_the_problem_is_deterministic_and_bound_to_the_observed_state():
    manifest = build_manifest([_formula()], [])
    first = compile_formula_problem(manifest, offered=FULL)
    assert compile_formula_problem(manifest, offered=FULL).sha256 == first.sha256
    manifest.elements[0].metadata["mathml"] = "<math/>"
    assert compile_formula_problem(manifest, offered=FULL).sha256 != first.sha256


def test_element_ids_become_unique_pddl_symbols():
    manifest = build_manifest([_formula("Eq_1"), _formula("eq-1", reading_order=2)], [])
    problem = compile_formula_problem(manifest, offered=FULL)
    assert sorted(problem.objects.values()) == ["Eq_1", "eq-1"]
    assert len(set(problem.objects)) == 2
