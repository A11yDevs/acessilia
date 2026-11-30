"""Domain fragments: the planning/domain-fragment@1 contract and composition (#640, ADR-0038)."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from acessilia_core.planning.fragments import (
    DomainFragment,
    FragmentCompositionError,
    compose,
)
from acessilia_core.planning.pddl_sexpr import (
    PddlSyntaxError,
    parse,
    parse_one,
    typed_list,
)

FIXTURES = Path(__file__).parent / "fixtures" / "fragments"
CAPABILITIES = ("math-recognize-1", "math-convert-1", "math-verbalize-1")


def _document(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _base(document: dict | None = None) -> DomainFragment:
    return DomainFragment.from_document(document or _document("core-workflow-test"))


def _capabilities() -> list[DomainFragment]:
    return [DomainFragment.from_document(_document(name)) for name in CAPABILITIES]


def _with_action(document: dict, pddl: str, **changes) -> dict:
    changed = copy.deepcopy(document)
    changed["actions"][0]["pddl"] = pddl
    changed.update(changes)
    return changed


def _refused(base: DomainFragment, fragments, match: str, **kwargs) -> None:
    with pytest.raises(FragmentCompositionError, match=match):
        compose(base, fragments, **kwargs)


# --- the reader -------------------------------------------------------------


def test_reader_ignores_comments_and_case():
    assert parse("(:ACTION Go ; a comment\n :parameters (?x - T))") == [
        [":action", "go", ":parameters", ["?x", "-", "t"]]
    ]


@pytest.mark.parametrize("text", ["(and (p ?x)", "(p ?x))", "(a) (b)"])
def test_reader_refuses_unbalanced_or_several_expressions(text):
    with pytest.raises(PddlSyntaxError, match="line 1"):
        parse_one(text)


def test_typed_lists_apply_each_type_to_the_names_before_it():
    assert typed_list(["?a", "?b", "-", "t", "?c"]) == [("?a", "t"), ("?b", "t"), ("?c", "object")]
    with pytest.raises(ValueError):
        typed_list(["-", "t"])


# --- the schema --------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "where"),
    [
        pytest.param(lambda d: d.update(extra=1), "(root)", id="extra-field"),
        pytest.param(lambda d: d.update(schema="planning/domain-fragment@2"), "schema", id="wrong-schema"),
        pytest.param(lambda d: d["owner"].update(version="1.0.0"), "owner", id="version-not-an-integer"),
        pytest.param(lambda d: d.update(revision=0), "revision", id="revision-below-one"),
        pytest.param(lambda d: d.update(requirements=[":adl"]), "requirements/0", id="requirement-not-allowed"),
        pytest.param(lambda d: d["predicates"].update(Bad=[]), "predicates", id="name-not-lowercase"),
        pytest.param(lambda d: d.update(functions={"other": []}), "functions", id="function-other-than-cost"),
    ],
)
def test_the_schema_refuses_invalid_documents(change, where):
    document = _document("math-convert-1")
    change(document)
    with pytest.raises(FragmentCompositionError, match=f"at {re.escape(where)}"):
        DomainFragment.from_document(document)


def test_fragment_digest_is_canonical_and_changes_with_content():
    document = _document("math-convert-1")
    reordered = json.loads(json.dumps(document, sort_keys=True))
    assert DomainFragment.from_document(reordered).sha256 == DomainFragment.from_document(document).sha256
    document["revision"] = 2
    assert DomainFragment.from_document(document).sha256 != DomainFragment.from_document(reordered).sha256


# --- composition ---------------------------------------------------------------


def test_composition_holds_every_fragment_and_does_not_depend_on_order():
    composed = compose(_base(), _capabilities())
    assert "(:action recognize-formula" in composed.text
    assert "(:action convert-formula-to-mathml" in composed.text
    assert "(:action verbalize-formula" in composed.text
    assert "(:action record-accessible-formula" in composed.text
    assert "formula - element" in composed.text
    assert "(:functions (total-cost) - number)" in composed.text
    assert [owner for owner, *_ in composed.fragments] == [
        "workflow-test", "math.convert", "math.recognize", "math.verbalize"
    ]
    assert compose(_base(), list(reversed(_capabilities()))).sha256 == composed.sha256


def test_conversion_and_verbalization_are_independent_routes_from_latex():
    # ADR-0037: math.verbalize reads LaTeX, not MathML; no artificial chain.
    composed = compose(_base(), _capabilities())
    verbalize = composed.text.split("(:action verbalize-formula", 1)[1].split("\n  )", 1)[0]
    assert ":precondition (has-latex ?f)" in verbalize
    assert "has-mathml" not in verbalize


def test_a_changed_fragment_changes_the_composed_identity():
    changed = _document("math-convert-1")
    changed["revision"] = 2
    fragments = [*_capabilities()[:1], DomainFragment.from_document(changed), *_capabilities()[2:]]
    assert compose(_base(), fragments).sha256 != compose(_base(), _capabilities()).sha256


def test_the_catalogue_snapshot_must_offer_each_capability_at_its_exact_version():
    offered = {("math.recognize", 1), ("math.convert", 1), ("math.verbalize", 1)}
    assert compose(_base(), _capabilities(), offered=offered).text
    _refused(_base(), _capabilities(), "Not offered.*math.verbalize@1",
             offered={("math.recognize", 1), ("math.convert", 1), ("math.verbalize", 2)})


def test_a_capability_is_composed_once():
    convert = DomainFragment.from_document(_document("math-convert-1"))
    _refused(_base(), [convert, convert], "math.convert: composed twice")


def test_the_base_is_the_core_fragment_and_only_it():
    convert = DomainFragment.from_document(_document("math-convert-1"))
    _refused(convert, [], "the base must be the core fragment")
    _refused(_base(), [_base()], "only one core fragment")


def test_types_must_agree_be_declared_and_acyclic():
    conflict = _document("math-convert-1")
    conflict["types"]["formula"] = "object"
    _refused(_base(), [DomainFragment.from_document(conflict)], "type formula has parent object, but .* declares element")

    undeclared = _document("math-convert-1")
    undeclared["types"]["region"] = "page"
    _refused(_base(), [DomainFragment.from_document(undeclared)], "type region has undeclared parent page")

    cyclic = _document("math-convert-1")
    cyclic["types"].update({"a": "b", "b": "a"})
    _refused(_base(), [DomainFragment.from_document(cyclic)], "type cycle")


def test_predicates_must_agree_and_use_declared_types():
    conflict = _document("math-convert-1")
    conflict["predicates"]["has-latex"] = ["element"]
    _refused(_base(), [DomainFragment.from_document(conflict)], r"predicate has-latex\['element'\] conflicts")

    undeclared = _document("math-convert-1")
    undeclared["predicates"]["on-page"] = ["page"]
    _refused(_base(), [DomainFragment.from_document(undeclared)], "undeclared types")


_CONVERT = "(:action convert-formula-to-mathml :parameters (?f - formula) {})"


@pytest.mark.parametrize(
    ("body", "match"),
    [
        pytest.param(":precondition (has-latex ?f) :effect (and (has-mathml ?f) (increase (total-cost) 5))",
                     None, id="valid"),
        pytest.param(":effect (has-html ?f)", "unknown predicate has-html", id="unknown-predicate"),
        pytest.param(":effect (has-mathml)", "takes 1 arguments, got 0", id="arity"),
        pytest.param(":effect (has-mathml ?g)", r"\?g .* is not a declared parameter", id="undeclared-variable"),
        pytest.param(":precondition (not (has-mathml ?f)) :effect (has-mathml ?f)",
                     "needs :negative-preconditions", id="negative-without-requirement"),
        pytest.param(":effect (and (has-mathml ?f) (increase (total-cost) ?f))",
                     "only \\(increase \\(total-cost\\)", id="cost-not-a-number"),
        pytest.param(":precondition (has-latex ?f)", "missing :effect", id="no-effect"),
        pytest.param(":effect (has-mathml ?f) :effect (has-latex ?f)", "repeated section", id="repeated-section"),
    ],
)
def test_actions_are_checked_by_name_arity_and_variables(body, match):
    document = _with_action(_document("math-convert-1"), _CONVERT.format(body))
    fragments = [DomainFragment.from_document(document)]
    if match is None:
        assert compose(_base(), fragments).text
    else:
        _refused(_base(), fragments, match)


def test_a_parameter_must_be_a_subtype_of_what_the_predicate_expects():
    document = _with_action(
        _document("math-convert-1"),
        "(:action convert-formula-to-mathml :parameters (?e - element) :effect (has-mathml ?e))",
    )
    _refused(_base(), [DomainFragment.from_document(document)], "\\?e is element, but has-mathml expects formula")


def test_the_pddl_name_must_match_the_declared_action():
    document = _with_action(_document("math-convert-1"), "(:action other :effect (and))")
    _refused(_base(), [DomainFragment.from_document(document)], "PDDL names it other")


def test_action_names_are_unique_across_fragments():
    clash = _document("math-convert-1")
    clash["actions"][0]["name"] = "verbalize-formula"
    clash["actions"][0]["pddl"] = clash["actions"][0]["pddl"].replace("convert-formula-to-mathml", "verbalize-formula")
    fragments = [DomainFragment.from_document(clash), DomainFragment.from_document(_document("math-verbalize-1"))]
    _refused(_base(), fragments, "action verbalize-formula is already defined")


def test_capability_actions_are_bound_to_their_owner_and_core_actions_are_symbolic():
    other = _document("math-convert-1")
    other["actions"][0]["binding"] = {"capability": "math.verbalize", "version": 1}
    _refused(_base(), [DomainFragment.from_document(other)], "not to its owner math.convert@1")

    symbolic = _document("math-convert-1")
    symbolic["actions"][0]["binding"] = "symbolic"
    _refused(_base(), [DomainFragment.from_document(symbolic)], "bound to symbolic")

    bound_base = _document("core-workflow-test")
    bound_base["actions"][0]["binding"] = {"capability": "math.convert", "version": 1}
    _refused(_base(bound_base), [], "a core action is symbolic")


def test_a_syntax_error_names_the_fragment_and_action():
    document = _with_action(_document("math-convert-1"), "(:action convert-formula-to-mathml")
    with pytest.raises(FragmentCompositionError, match="math.convert@1: action convert-formula-to-mathml: unclosed"):
        DomainFragment.from_document(document)
