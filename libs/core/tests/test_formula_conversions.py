"""Selective invalidation of formula conversions (#871).

The variables of the prose's inline math mark implicit products in display
formulas. A new mark drops only the conversions its variables change; a
conversion the extractor provided, or one a later step corrected, keeps its
result.
"""

from __future__ import annotations

from pddl_support import build_element, build_manifest

from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    invalidate_affected_conversions,
    record_conversion,
)


def _manifest(*, formula: str, evidence: str = "") -> ProcessingManifest:
    elements = [build_element("f1", "formula", text=formula, reading_order=1)]
    if evidence:
        elements.append(
            build_element("p1", "paragraph", text=evidence, reading_order=2)
        )
    return build_manifest(elements, [])


def _converted(formula, *, variables=frozenset()):
    formula.metadata["mathml"] = "<math/>"
    formula.metadata["verbalization"] = "fala antiga"
    record_conversion(formula, "mathml", formula.metadata["mathml"], variables)
    record_conversion(
        formula, "verbalization", formula.metadata["verbalization"], variables
    )


def test_a_new_variable_drops_only_the_conversion_it_changes() -> None:
    manifest = _manifest(formula="h(12+h)", evidence="seja $h \\neq 0$")
    formula = manifest.elements[0]
    _converted(formula)

    invalidate_affected_conversions(manifest)

    assert document_variables(manifest) == frozenset({"h"})
    assert "mathml" not in formula.metadata
    assert "verbalization" not in formula.metadata
    assert "formula_conversion" not in formula.metadata


def test_a_formula_no_new_variable_affects_keeps_its_conversion() -> None:
    manifest = _manifest(formula="x = 1", evidence="seja $h \\neq 0$")
    formula = manifest.elements[0]
    _converted(formula)

    invalidate_affected_conversions(manifest)

    assert formula.metadata["mathml"] == "<math/>"
    assert formula.metadata["verbalization"] == "fala antiga"
    assert formula.metadata["formula_conversion"]["mathml"]["variables"] == []


def test_a_conversion_without_provenance_is_preserved() -> None:
    manifest = _manifest(formula="h(12+h)", evidence="seja $h \\neq 0$")
    formula = manifest.elements[0]
    formula.metadata.update({"mathml": "<math/>", "verbalization": "do extrator"})

    invalidate_affected_conversions(manifest)

    assert formula.metadata["mathml"] == "<math/>"
    assert formula.metadata["verbalization"] == "do extrator"


def test_an_externally_corrected_result_is_preserved_per_key() -> None:
    manifest = _manifest(formula="h(12+h)", evidence="seja $h \\neq 0$")
    formula = manifest.elements[0]
    _converted(formula)
    formula.metadata["verbalization"] = "revisado por uma pessoa"

    invalidate_affected_conversions(manifest)

    assert "mathml" not in formula.metadata
    assert formula.metadata["verbalization"] == "revisado por uma pessoa"
    assert "verbalization" in formula.metadata["formula_conversion"]


def test_a_legacy_normalized_latex_is_left_alone() -> None:
    manifest = _manifest(formula="h(12+h)", evidence="seja $h \\neq 0$")
    formula = manifest.elements[0]
    _converted(formula)
    formula.metadata["latex_normalized"] = "h(12+h)"

    invalidate_affected_conversions(manifest)

    assert formula.metadata["latex_normalized"] == "h(12+h)"
