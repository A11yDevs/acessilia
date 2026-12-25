"""Selective invalidation of formula conversions (#871).

The variables of the prose's inline math mark implicit products in display
formulas. A new mark drops only the conversions its variables change; a
conversion the extractor provided, or one a later step corrected, keeps its
result.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from pddl_support import READ, build_element, build_manifest

from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.canonical_builder import build_canonical_document
from acessilia_core.pipeline.formula_conversions import (
    carries_inline_math,
    document_variables,
    invalidate_affected_conversions,
    record_conversion,
)
from acessilia_core.pipeline.payload import build_pddl_structured_payload
from docstruct.canonical import payload_math_variables
from docstruct.text.implicit_products import INVISIBLE_TIMES


class _RecordingEnricher:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def normalize(self, latex: str) -> str:
        return latex

    def to_mathml(self, latex: str) -> str:
        self.calls.append(("to_mathml", latex))
        return "<math/>"

    def verbalize(self, latex: str) -> str:
        self.calls.append(("verbalize", latex))
        return "fala"


def _payload(manifest: ProcessingManifest) -> dict:
    return build_pddl_structured_payload(
        file_path=Path("/tmp/doc.pdf"),
        manifest=manifest,
        plan=SimpleNamespace(plan_id="p", planner="internal", expected_total_cost=0),
        planner_backend="internal",
        execution_report=SimpleNamespace(status="completed", execution_id="e"),
        comparison=None,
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
    # The corrected value is no longer the core's; its stale provenance goes.
    assert "formula_conversion" not in formula.metadata


def test_a_legacy_normalized_latex_is_left_alone() -> None:
    manifest = _manifest(formula="h(12+h)", evidence="seja $h \\neq 0$")
    formula = manifest.elements[0]
    _converted(formula)
    formula.metadata["latex_normalized"] = "h(12+h)"

    invalidate_affected_conversions(manifest)

    assert formula.metadata["latex_normalized"] == "h(12+h)"


def test_each_key_keeps_the_variables_it_used() -> None:
    """``mathml`` and ``verbalization`` can be produced at different times:
    each result is compared with the variables of its own provenance."""
    manifest = _manifest(formula="h(12+h)", evidence="seja $h \\neq 0$")
    formula = manifest.elements[0]
    formula.metadata.update({"mathml": "<math/>", "verbalization": "fala antiga"})
    record_conversion(formula, "mathml", "<math/>", frozenset())
    record_conversion(formula, "verbalization", "fala antiga", frozenset({"h"}))

    invalidate_affected_conversions(manifest)

    assert "mathml" not in formula.metadata
    assert formula.metadata["verbalization"] == "fala antiga"
    assert formula.metadata["formula_conversion"]["verbalization"]["variables"] == ["h"]


def test_provenance_survives_a_checkpoint_round_trip() -> None:
    manifest = _manifest(formula="h(12+h)", evidence="seja $h \\neq 0$")
    _converted(manifest.elements[0])
    restored = ProcessingManifest.model_validate(manifest.model_dump(mode="json"))

    invalidate_affected_conversions(restored)

    formula = restored.elements[0]
    assert "mathml" not in formula.metadata
    assert "verbalization" not in formula.metadata
    assert "formula_conversion" not in formula.metadata


def test_the_payload_projects_the_final_variables_and_the_canonical_result() -> None:
    """Evidence a later step adds still invalidates the conversion, and the
    delivered canonical document regenerates it with the final variables."""
    formula = build_element("f1", "formula", text="g(12+g)", reading_order=1, metadata=dict(READ))
    _converted(formula)
    unaffected = build_element(
        "f2",
        "formula",
        text="x = 1",
        reading_order=2,
        metadata={**READ, "mathml": "<math>kept</math>", "verbalization": "x igual a 1"},
    )
    evidence = build_element("f3", "formula", text="g = 7", reading_order=3, metadata=dict(READ))
    manifest = build_manifest([formula, unaffected, evidence], [])

    payload = _payload(manifest)
    enricher = _RecordingEnricher()
    build_canonical_document(payload, title="t", math_enricher=enricher)

    assert "mathml" not in formula.metadata
    assert "verbalization" not in formula.metadata
    assert "formula_conversion" not in formula.metadata
    assert unaffected.metadata["mathml"] == "<math>kept</math>"
    marked = [latex for method, latex in enricher.calls if method == "to_mathml"]
    assert "g" + INVISIBLE_TIMES + "(12+g)" in marked
    assert all("x = 1" not in latex for latex in marked)


def test_removing_evidence_invalidates_at_the_projection() -> None:
    manifest = _manifest(formula="h(12+h)")
    formula = manifest.elements[0]
    _converted(formula, variables=frozenset({"h"}))

    _payload(manifest)

    assert "mathml" not in formula.metadata
    assert "verbalization" not in formula.metadata


def test_payload_math_variables_are_the_canonical_context() -> None:
    payload = {
        "pages": [
            {
                "blocks": [
                    {"type": "paragraph", "text": "seja $h \\neq 0$", "metadata": {}},
                    {"type": "math", "text": "h(1+h)", "metadata": {}},
                    {"type": "paragraph", "text": "$g = 7$", "metadata": {}},
                ]
            }
        ]
    }
    enricher = _RecordingEnricher()

    build_canonical_document(payload, title="t", math_enricher=enricher)

    assert payload_math_variables(payload) == frozenset({"g", "h"})
    assert "h" + INVISIBLE_TIMES + "(1+h)" in [
        latex for method, latex in enricher.calls if method == "to_mathml"
    ]


def test_scene_text_is_not_a_page_block_or_conversion_evidence() -> None:
    """#1007: a scene_text ``h != 0`` never reaches the canonical math context.

    The formula ``h(12+h)`` alone reads ``h`` as a function, not a variable;
    only the scene text would establish it. The projection drops the
    scene_text element as a page block, though its residue may stay in the
    picture's alt text. The conversion must survive the real
    manifest -> payload -> canonical boundary without the enricher receiving
    marked LaTeX.
    """
    formula = build_element("f1", "formula", text="h(12+h)", reading_order=1, metadata=dict(READ))
    _converted(formula)
    picture = build_element(
        "pic-1", "picture", text="A photographed bench.", reading_order=2
    )
    scene = build_element(
        "st-1",
        "paragraph",
        text="seja $h \\neq 0$",
        reading_order=3,
        metadata={
            "visual_text_ownership": {
                "role": "scene_text",
                "confidence": 1.0,
                "reason": "standalone_scene_ocr",
                "owner_id": "pic-1",
            }
        },
    )
    manifest = build_manifest([formula, picture, scene], [])

    # Precondition: the raw manifest sees h as a variable.
    assert document_variables(manifest) == frozenset({"h"})

    payload = _payload(manifest)
    enricher = _RecordingEnricher()
    canonical = build_canonical_document(payload, title="t", math_enricher=enricher)

    blocks = [block for page in payload["pages"] for block in page["blocks"]]
    assert all(
        block.get("metadata", {}).get("manifest_element_id") != "st-1"
        for block in blocks
    )
    picture_block = next(
        block
        for block in blocks
        if block.get("metadata", {}).get("manifest_element_id") == "pic-1"
    )
    assert "h \\neq 0" in picture_block["alt_text"]
    assert payload_math_variables(payload) == frozenset()
    assert formula.metadata["mathml"] == "<math/>"
    assert formula.metadata["verbalization"] == "fala antiga"
    assert enricher.calls == []

    math_blocks = [
        block
        for section in canonical["sections"]
        for block in section["blocks"]
        if block.get("type") == "math"
    ]
    assert len(math_blocks) == 1
    assert math_blocks[0]["text"] == "h(12+h)"
    assert math_blocks[0]["metadata"]["mathml"] == "<math/>"
    assert math_blocks[0]["alt_text"] == "fala antiga"


def test_payload_math_variables_ignore_content_outside_the_projection() -> None:
    """A scene text excluded from the pages is not evidence for the canonical
    build; the invalidation must use the same context."""
    payload = {
        "text": "outside the projection: $g = 7$",
        "pages": [{"blocks": [{"type": "paragraph", "text": "no math"}]}],
    }

    assert payload_math_variables(payload) == frozenset()


def test_a_legacy_checkpoint_without_provenance_is_preserved() -> None:
    manifest = _manifest(formula="h(12+h)", evidence="seja $h \\neq 0$")
    formula = manifest.elements[0]
    formula.metadata.update({"mathml": "<math/>", "verbalization": "legado"})
    restored = ProcessingManifest.model_validate(manifest.model_dump(mode="json"))

    invalidate_affected_conversions(restored)

    formula = restored.elements[0]
    assert formula.metadata["mathml"] == "<math/>"
    assert formula.metadata["verbalization"] == "legado"


def test_external_provenance_is_removed_without_context_change() -> None:
    manifest = _manifest(formula="x = 1")
    formula = manifest.elements[0]
    _converted(formula)
    formula.metadata["verbalization"] = "revisado por uma pessoa"

    invalidate_affected_conversions(manifest)

    assert formula.metadata["verbalization"] == "revisado por uma pessoa"
    assert "mathml" in formula.metadata
    assert "mathml" in formula.metadata["formula_conversion"]
    assert "verbalization" not in formula.metadata["formula_conversion"]


def test_a_table_without_an_ast_still_carries_text_evidence() -> None:
    table = build_element("t1", "table", text="seja $h \\neq 0$")

    assert carries_inline_math(table) is True


def test_marked_latex_preserves_delimiters_and_named_operators_for_toolbox_v2() -> None:
    """#1112: Core only applies implicit-product marking; Toolbox @2 owns
    bare_latex and named_operators so outer delimiters are never stripped twice."""
    from acessilia_core.pipeline.formula_conversions import marked_latex

    nested = build_element("f1", "formula", text="$$$a$$$", reading_order=1)
    spaced = build_element(
        "f2", "formula", text=r"$ \operatorname{D o m}(h) + h(12 + h) $", reading_order=2
    )
    blank = build_element("f3", "formula", text="   ", reading_order=3)

    assert marked_latex(nested, frozenset({"a"})) == "$$$a$$$"
    assert (
        marked_latex(spaced, frozenset({"h", "m"}))
        == r"$ \operatorname{D o m}(h) + h" + INVISIBLE_TIMES + "(12 + h) $"
    )
    assert marked_latex(blank, frozenset({"h"})) == ""


def test_selective_invalidation_works_on_delimited_and_named_operator_formulas() -> None:
    """ADR-0036 selective invalidation stays intact without local bare_latex or
    normalize_named_operators."""
    affected = build_element("f1", "formula", text="$ h(12+h) $", reading_order=1)
    unaffected = build_element("f2", "formula", text=r"$ \operatorname{D o m}(x) $", reading_order=2)
    evidence = build_element("p1", "paragraph", text=r"seja $h \neq 0$ e $m = 2$", reading_order=3)
    _converted(affected)
    _converted(unaffected)
    manifest = build_manifest([affected, unaffected, evidence], [])

    assert invalidate_affected_conversions(manifest) is True
    assert "mathml" not in affected.metadata
    assert "verbalization" not in affected.metadata
    assert unaffected.metadata["mathml"] == "<math/>"
    assert unaffected.metadata["verbalization"] == "fala antiga"
