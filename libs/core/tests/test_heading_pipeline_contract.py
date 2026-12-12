"""Heading repair and validation must agree on canonical section headings."""

import pytest
from core_config_support import toolbox_config
from pddl_support import (
    build_element as _element,
    build_manifest as _manifest,
    build_orchestrator as _orchestrator,
)
from structure_repair_support import structure_toolbox

from acessilia_core.manifest.builder import _derive_processing_needs
from acessilia_core.pipeline.canonical_builder import build_canonical_document
from acessilia_core.pipeline.payload import build_pddl_structured_payload
from docstruct.export.html import document_to_html
from docstruct.validation import (
    MSG_HEADING_LEVELS_SKIPPED,
    MSG_MISSING_FIRST_H1,
    MSG_MULTIPLE_H1,
    validate_canonical_document,
)


@pytest.mark.parametrize("levels", [[1, 4, 5], [1, 3, 4], [1, 4, 5, 6]])
@pytest.mark.parametrize("reverse", [False, True])
def test_heading_repairs_do_not_leave_new_gaps(levels, reverse, tmp_path, structure_repair):
    elements = [_element(f"heading-{i}", "heading", text=f"Heading {i}", reading_order=i+1) for i in range(len(levels))]
    for element, level in zip(elements, levels):
        element.hierarchy_level = level
    if reverse:
        elements.reverse()
    observations, obligations = _derive_processing_needs(elements, toolbox=structure_toolbox())
    manifest = _manifest(elements, obligations)
    manifest.observations = observations
    orchestrator = _orchestrator()
    plan, _ = orchestrator._build_plan(manifest)
    updated, report = orchestrator.executor.execute(plan, manifest, dry_run=False)
    assert report.status == "completed"
    ordered = sorted(updated.elements, key=lambda element: element.reading_order)
    assert [element.hierarchy_level for element in ordered] == list(range(1, len(levels)+1))
    assert not _derive_processing_needs(updated.elements, toolbox=structure_toolbox())[1]
    payload = build_pddl_structured_payload(
        file_path=tmp_path / "headings.pdf", manifest=updated, plan=plan,
        planner_backend="internal", execution_report=report, comparison=None,
    )
    assert not validate_canonical_document(build_canonical_document(payload, toolbox=toolbox_config()))


def test_title_is_heading_predecessor_when_deriving_repairs(structure_repair):
    title = _element("title", "title", text="Title")
    heading = _element("heading", "heading", text="Section", reading_order=2)
    heading.hierarchy_level = 4
    _, obligations = _derive_processing_needs(
        [title, heading], toolbox=structure_toolbox()
    )
    assert len(obligations) == 1
    assert obligations[0].target_ids == ["heading"]


@pytest.mark.parametrize("levels,finding", [
    ([1, 4], MSG_HEADING_LEVELS_SKIPPED),
    ([2, 3], MSG_MISSING_FIRST_H1), ([1, 1], MSG_MULTIPLE_H1),
])
def test_section_heading_levels_are_validated(levels, finding):
    # The builder normalizes levels, so the invalid sequence is written directly.
    canonical = build_canonical_document("Body content.", toolbox=toolbox_config())
    canonical["sections"] = [
        {"id": f"h{i}", "title": f"Heading {i}", "level": level,
         "blocks": [], "children": []}
        for i, level in enumerate(levels)
    ]
    findings = validate_canonical_document(canonical)
    assert any(message == finding for message, _ in findings)
    rendered = document_to_html(canonical, profile="html")
    assert all(f"<h{level}" in rendered for level in levels)


def test_legacy_explicit_heading_is_not_counted_twice():
    document = build_canonical_document("# Heading\n\nBody content.", toolbox=toolbox_config())
    section = document["sections"][0]
    section["blocks"].insert(0, {"id": "legacy-title", "type": "heading", "level": 1, "text": section["title"]})
    assert not validate_canonical_document(document)


@pytest.mark.parametrize("levels,expected", [
    ([1, 1, 1], [1, 2, 2]),
    ([2, 3], [1, 2]),
    ([1, 4, 5], [1, 2, 3]),
    ([1, 2, 1, 3], [1, 2, 2, 3]),
])
def test_builder_normalizes_heading_levels_for_the_audit(levels, expected):
    # Extractors report every section header as level 1; with PDDL in dry-run
    # the heading repair never runs, so the builder must yield one H1.
    canonical = build_canonical_document({"pages": [{"blocks": [
        {"id": f"h{i}", "type": "heading", "level": level, "text": f"Heading {i}"}
        for i, level in enumerate(levels)
    ]}]}, toolbox=toolbox_config())

    found: list[int] = []

    def walk(sections):
        for section in sections:
            found.append(section["level"])
            walk(section["children"])

    walk(canonical["sections"])
    assert found == expected
    assert not validate_canonical_document(canonical)
    first = canonical["sections"][0]
    assert first["metadata"].get("original_heading_level") == (
        levels[0] if levels[0] != 1 else None
    )


def test_builder_stores_levels_as_int_and_keeps_only_changed_originals():
    canonical = build_canonical_document({"pages": [{"blocks": [
        {"id": "h0", "type": "heading", "level": "1", "text": "Heading 0"},
        {"id": "h1", "type": "heading", "level": "2", "text": "Heading 1"},
        {"id": "h2", "type": "heading", "level": "1", "text": "Heading 2"},
        {"id": "h3", "type": "heading", "level": "x", "text": "Heading 3"},
    ]}]}, toolbox=toolbox_config())

    sections = [canonical["sections"][0], *canonical["sections"][0]["children"]]
    assert [section["level"] for section in sections] == [1, 2, 2, 2]
    originals = [
        section["metadata"].get("original_heading_level") for section in sections
    ]
    # "1" and "2" are unchanged levels; "1" -> 2 changed; "x" is unreadable.
    assert originals == [None, None, "1", "x"]
