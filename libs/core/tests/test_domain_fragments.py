"""Domain fragments: the planning/domain-fragment@1 contract and composition (#640, ADR-0038)."""

from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

import pytest

from acessilia_core.hashing import json_sha256
from acessilia_core.planning.fragments import (
    ActionBinding,
    DomainFragment,
    FragmentCompositionError,
    FragmentRef,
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
SNAPSHOT = {"math.recognize@1", "math.convert@1", "math.verbalize@1"}


def _document(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _base(document: dict | None = None) -> DomainFragment:
    return DomainFragment.from_document(document or _document("core-workflow-test"))


def _capabilities() -> list[DomainFragment]:
    return [DomainFragment.from_document(_document(name)) for name in CAPABILITIES]


def _convert(pddl: str | None = None, **changes) -> DomainFragment:
    document = _document("math-convert-1")
    if pddl is not None:
        document["actions"][0]["pddl"] = pddl
    document.update(changes)
    return DomainFragment.from_document(document)


def _refused(base: DomainFragment, fragments, match: str, *, offered=None, **kwargs) -> None:
    with pytest.raises(FragmentCompositionError, match=match):
        compose(base, fragments, offered=offered, **kwargs)


# --- the reader -------------------------------------------------------------


def test_reader_ignores_comments_and_case_and_returns_immutable_trees():
    assert parse("(:ACTION Go ; a comment\n :parameters (?x - T))") == (
        (":action", "go", ":parameters", ("?x", "-", "t")),
    )


@pytest.mark.parametrize("text", ["(and (p ?x)", "(p ?x))", "(a) (b)"])
def test_reader_refuses_unbalanced_or_several_expressions(text):
    with pytest.raises(PddlSyntaxError, match="line 1"):
        parse_one(text)


def test_typed_lists_apply_each_type_to_the_names_before_it_and_keep_duplicates():
    assert typed_list(("?a", "?b", "-", "t", "?c")) == [("?a", "t"), ("?b", "t"), ("?c", "object")]
    assert typed_list(("?f", "-", "a", "?f", "-", "b")) == [("?f", "a"), ("?f", "b")]
    for invalid in (("-", "t"), ("?a", "-"), ("?a", "-", ("t",))):
        with pytest.raises(ValueError):
            typed_list(invalid)


# --- the schema and the fragment's identity -----------------------------------


@pytest.mark.parametrize(
    ("change", "where"),
    [
        pytest.param(lambda d: d.update(extra=1), "(root)", id="extra-field"),
        pytest.param(lambda d: d.update(schema="planning/domain-fragment@2"), "schema", id="wrong-schema"),
        pytest.param(lambda d: d["owner"].update(version="1.0.0"), "owner", id="version-not-an-integer"),
        pytest.param(lambda d: d["owner"].update(version=1.0), "owner/version", id="version-written-as-float"),
        pytest.param(lambda d: d.update(revision=1.0), "revision", id="revision-written-as-float"),
        pytest.param(lambda d: d["actions"][0]["binding"].update(version=1.0), "actions/0/binding/version",
                     id="binding-version-written-as-float"),
        pytest.param(lambda d: d.update(revision=0), "revision", id="revision-below-one"),
        pytest.param(lambda d: d.update(requirements=[":adl"]), "requirements/0", id="requirement-not-allowed"),
        pytest.param(lambda d: d.update(requirements=[]), "requirements", id="no-requirement"),
        pytest.param(lambda d: d["predicates"].update(Bad=[]), "predicates", id="name-not-lowercase"),
        pytest.param(lambda d: d.update(functions={"other": []}), "functions", id="function-other-than-cost"),
    ],
)
def test_the_schema_refuses_invalid_documents(change, where):
    document = _document("math-convert-1")
    change(document)
    with pytest.raises(FragmentCompositionError, match=f"at {re.escape(where)}"):
        DomainFragment.from_document(document)


@pytest.mark.parametrize(
    ("change", "missing"),
    [
        pytest.param(lambda d: d["requirements"].remove(":strips"), ":strips", id="strips"),
        pytest.param(lambda d: d["requirements"].remove(":typing"), ":typing", id="types-without-typing"),
        pytest.param(lambda d: d["requirements"].remove(":action-costs"), ":action-costs",
                     id="total-cost-without-action-costs"),
    ],
)
def test_declarations_need_their_requirements(change, missing):
    document = _document("math-convert-1")
    change(document)
    with pytest.raises(FragmentCompositionError, match=f"declarations need {missing}"):
        DomainFragment.from_document(document)


def test_the_digest_is_the_core_canonical_json_hash_and_changes_with_content():
    document = _document("math-convert-1")
    fragment = DomainFragment.from_document(json.loads(json.dumps(document, sort_keys=True)))
    assert fragment.sha256 == DomainFragment.from_document(document).sha256 == json_sha256(document)
    document["revision"] = 2
    assert DomainFragment.from_document(document).sha256 != fragment.sha256


def test_a_fragment_cannot_be_changed_after_it_was_validated():
    fragment = _convert()
    with pytest.raises(TypeError):
        fragment.types["formula"] = "object"  # type: ignore[index]
    with pytest.raises(TypeError):
        fragment.predicates["has-html"] = ("formula",)  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        fragment.sha256 = "0" * 64  # type: ignore[misc]
    assert isinstance(fragment.actions[0].expression, tuple)
    assert hash(fragment) == hash(_convert())


def test_a_read_only_mapping_is_accepted_as_a_document():
    from types import MappingProxyType

    assert DomainFragment.from_document(MappingProxyType(_document("math-convert-1"))) == _convert()


def test_a_fragment_is_built_from_canonical_content_only():
    canonical = _convert().canonical
    assert DomainFragment(canonical).sha256 == _convert().sha256
    with pytest.raises(FragmentCompositionError, match="not canonical JSON"):
        DomainFragment(canonical.replace(",", ", ", 1))
    with pytest.raises(FragmentCompositionError, match="not JSON"):
        DomainFragment("{")


def test_loading_a_file_that_is_not_json_is_a_composition_error(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(FragmentCompositionError, match="broken.json: not JSON"):
        DomainFragment.load(broken)


# --- composition ---------------------------------------------------------------


def test_composition_holds_every_fragment_and_does_not_depend_on_order():
    composed = compose(_base(), _capabilities(), offered=SNAPSHOT)
    for action in ("recognize-formula", "convert-formula-to-mathml", "verbalize-formula", "record-accessible-formula"):
        assert f"(:action {action}" in composed.text
    assert "formula - element" in composed.text
    assert "(:functions (total-cost) - number)" in composed.text
    assert composed.fragments[0] == FragmentRef("core", "workflow-test", 1, 1, _base().sha256)
    assert [ref.owner for ref in composed.fragments] == [
        "workflow-test", "math.convert", "math.recognize", "math.verbalize"
    ]
    assert compose(_base(), list(reversed(_capabilities())), offered=SNAPSHOT).sha256 == composed.sha256


def test_the_composition_resolves_each_action_to_its_binding():
    bindings = compose(_base(), _capabilities(), offered=SNAPSHOT).bindings
    assert bindings["verbalize-formula"] == ActionBinding("math.verbalize", 1)
    assert bindings["record-accessible-formula"] is None
    with pytest.raises(TypeError):
        bindings["other"] = None  # type: ignore[index]


def test_conversion_and_verbalization_are_independent_routes_from_latex():
    # ADR-0037: math.verbalize reads LaTeX, not MathML; no artificial chain.
    composed = compose(_base(), _capabilities(), offered=None)
    verbalize = composed.text.split("(:action verbalize-formula", 1)[1].split("\n  )", 1)[0]
    assert ":precondition (has-latex ?f)" in verbalize
    assert "has-mathml" not in verbalize


def test_a_changed_fragment_changes_the_composed_identity():
    changed = _convert(revision=2)
    fragments = [*_capabilities()[:1], changed, *_capabilities()[2:]]
    assert compose(_base(), fragments, offered=None).sha256 != compose(_base(), _capabilities(), offered=None).sha256


def test_the_catalogue_snapshot_must_offer_each_capability_at_its_exact_version():
    assert compose(_base(), _capabilities(), offered=SNAPSHOT).text
    _refused(_base(), _capabilities(), "Not offered.*math.verbalize@1",
             offered={"math.recognize@1", "math.convert@1", "math.verbalize@2"})
    _refused(_base(), _capabilities(), "Not offered.*math.recognize@1", offered={"math.convert@1", "math.verbalize@1"})


def test_the_catalogue_snapshot_is_a_required_decision():
    with pytest.raises(TypeError):
        compose(_base(), _capabilities())  # type: ignore[call-arg]


@pytest.mark.parametrize("name", ["", "Composed", "a domain", "1st"])
def test_the_domain_name_must_be_a_pddl_name(name):
    _refused(_base(), [], "Invalid domain name", name=name)


def test_a_capability_is_composed_once():
    _refused(_base(), [_convert(), _convert(revision=2)], "math.convert: composed twice")


def test_the_base_is_the_core_fragment_and_only_it():
    _refused(_convert(), [], "the base must be the core fragment")
    _refused(_base(), [_base()], "only one core fragment")


def _with_types(**types) -> DomainFragment:
    document = _document("math-convert-1")
    document["types"].update(types)
    return DomainFragment.from_document(document)


def test_types_must_agree_be_declared_and_acyclic():
    _refused(_base(), [_with_types(formula="object")], "type formula has parent object, but .* declares element")
    _refused(_base(), [_with_types(region="page")], "type region has undeclared parent page")
    _refused(_base(), [_with_types(a="b", b="a")], "type cycle")


@pytest.mark.parametrize(
    "types",
    [
        pytest.param({"a": "b", "b": "missing"}, id="child-first"),
        pytest.param({"b": "missing", "a": "b"}, id="parent-first"),
    ],
)
def test_an_undeclared_ancestor_is_refused_in_any_order(types):
    _refused(_base(), [_with_types(**types)], "math.convert@1 r1: type b has undeclared parent missing")


def test_an_ancestor_declared_by_another_fragment_is_found():
    area = _document("math-verbalize-1")
    area["types"]["area"] = "element"
    fragments = [_with_types(region="area"), DomainFragment.from_document(area)]
    assert "region - area" in compose(_base(), fragments, offered=None).text
    _refused(_base(), fragments[:1], "type region has undeclared parent area")


def test_predicates_must_agree_and_use_declared_types():
    conflict = _document("math-convert-1")
    conflict["predicates"]["has-latex"] = ["element"]
    _refused(_base(), [DomainFragment.from_document(conflict)], r"predicate has-latex\['element'\] conflicts")

    undeclared = _document("math-convert-1")
    undeclared["predicates"]["on-page"] = ["page"]
    _refused(_base(), [DomainFragment.from_document(undeclared)], "undeclared types")


# --- actions -------------------------------------------------------------------

_CONVERT = "(:action convert-formula-to-mathml :parameters (?f - formula) {})"
_EQUALITY = [":strips", ":typing", ":action-costs", ":equality"]


@pytest.mark.parametrize(
    ("body", "requirements", "match"),
    [
        pytest.param(":precondition (has-latex ?f) :effect (and (has-mathml ?f) (increase (total-cost) 5))",
                     None, None, id="valid"),
        pytest.param(":effect (and (has-mathml ?f) (increase (total-cost) 0))", None, None, id="zero-cost"),
        pytest.param(":effect (has-html ?f)", None, "unknown predicate has-html", id="unknown-predicate"),
        pytest.param(":effect (has-mathml)", None, "takes 1 arguments, got 0", id="arity"),
        pytest.param(":effect (has-mathml ?g)", None, r"\?g .* is not a declared parameter", id="undeclared-variable"),
        pytest.param(":effect ((has-mathml ?f))", None, "unknown predicate", id="nested-atom"),
        pytest.param(":precondition (not (has-mathml ?f)) :effect (has-mathml ?f)", None,
                     "needs :negative-preconditions", id="negative-without-requirement"),
        pytest.param(":effect (and (has-mathml ?f) (increase (total-cost) ?f))", None,
                     r"only \(increase \(total-cost\)", id="cost-not-a-number"),
        pytest.param(":effect (and (has-mathml ?f) (increase (total-cost) -1))", None,
                     r"only \(increase \(total-cost\)", id="negative-cost"),
        pytest.param(":effect (and (has-mathml ?f) (increase (total-cost) 1.5))", None,
                     r"only \(increase \(total-cost\)", id="decimal-cost"),
        pytest.param(":effect (and (has-mathml ?f) (increase (total-cost) ²))", None,
                     r"only \(increase \(total-cost\)", id="non-ascii-digit-cost"),
        pytest.param(":precondition (has-latex ?f)", None, "missing :effect", id="no-effect"),
        pytest.param(":effect (has-mathml ?f) :effect (has-latex ?f)", None, "repeated section", id="repeated-section"),
        pytest.param("(unexpected) (and) :effect (and)", None, r"unexpected or repeated section \(unexpected\)",
                     id="list-in-keyword-position"),
        pytest.param(":precondition (= ?f ?f) :effect (has-mathml ?f)", None, "= needs :equality",
                     id="equality-without-requirement"),
        pytest.param(":precondition (= ?f ?f) :effect (has-mathml ?f)", _EQUALITY, None, id="equality"),
        pytest.param(":precondition (not (= ?f ?f)) :effect (has-mathml ?f)", _EQUALITY, None, id="not-equality"),
        pytest.param(":precondition (= (?f) ?f) :effect (has-mathml ?f)", _EQUALITY,
                     "= compares two declared parameters", id="equality-nested-operand"),
        pytest.param(":precondition (= (total-cost) 0) :effect (has-mathml ?f)", _EQUALITY,
                     "= compares two declared parameters", id="equality-on-a-function"),
        pytest.param(":precondition (= ?f) :effect (has-mathml ?f)", _EQUALITY,
                     "= compares two declared parameters", id="equality-one-operand"),
    ],
)
def test_actions_are_checked_by_name_arity_and_variables(body, requirements, match):
    changes = {"requirements": requirements} if requirements else {}
    fragments = [_convert(_CONVERT.format(body), **changes)]
    if match is None:
        assert compose(_base(), fragments, offered=None).text
    else:
        _refused(_base(), fragments, match)


@pytest.mark.parametrize(
    ("parameters", "match"),
    [
        pytest.param("?f - element ?f - formula", r"parameter \?f is declared twice", id="duplicate-other-type"),
        pytest.param("?f - formula ?f - formula", r"parameter \?f is declared twice", id="duplicate-same-type"),
        pytest.param("?f! - formula", "is not a variable", id="invalid-character"),
        pytest.param("? - formula", "is not a variable", id="bare-question-mark"),
        pytest.param("f - formula", "is not a variable", id="no-question-mark"),
        pytest.param("?f - page", "has undeclared type page", id="undeclared-type"),
    ],
)
def test_parameters_are_unique_well_formed_variables(parameters, match):
    pddl = f"(:action convert-formula-to-mathml :parameters ({parameters}) :effect (has-mathml ?f))"
    _refused(_base(), [_convert(pddl)], match)


def test_a_parameter_may_be_a_subtype_but_not_a_supertype_of_what_the_predicate_expects():
    subtype = _document("math-convert-1")
    subtype["types"]["display-formula"] = "formula"
    subtype["actions"][0]["pddl"] = (
        "(:action convert-formula-to-mathml :parameters (?d - display-formula) :effect (has-mathml ?d))"
    )
    assert compose(_base(), [DomainFragment.from_document(subtype)], offered=None).text

    supertype = "(:action convert-formula-to-mathml :parameters (?e - element) :effect (has-mathml ?e))"
    _refused(_base(), [_convert(supertype)], r"\?e is element, but has-mathml expects formula")


def test_the_pddl_name_must_match_the_declared_action():
    _refused(_base(), [_convert("(:action other :effect (and))")], "PDDL names it other")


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
    with pytest.raises(FragmentCompositionError, match="math.convert@1: action convert-formula-to-mathml: unclosed"):
        _convert("(:action convert-formula-to-mathml")


def test_a_fragment_without_predicates_renders_no_empty_section():
    document = _document("core-workflow-test")
    document.update(predicates={}, types={}, functions={}, requirements=[":strips"])
    document["actions"][0]["pddl"] = "(:action record-accessible-formula :effect (and))"
    composed = compose(DomainFragment.from_document(document), [], offered=None)
    assert "(:predicates" not in composed.text and "(:types" not in composed.text
    assert "(:requirements :strips)" in composed.text
