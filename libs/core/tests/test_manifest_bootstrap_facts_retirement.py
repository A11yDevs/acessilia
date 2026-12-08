"""Retirement guards for #804 F1a: bootstrap facts from the Toolbox.

MG-01 of #804 names three computations the bootstrap builder still runs
locally by importing ``docstruct`` algorithms directly: structural identity
(``normalize_element_ids``), refined reading order (``order_reading_items``/
``reading_role``) and heading-hierarchy-gap evidence (``find_heading_gaps``).
``acessilia_core.manifest.toolbox_bootstrap_facts`` documents the minimal
contract shape Core expects once a Toolbox capability publishes these facts
under ``bootstrap_facts`` in the extraction envelope.

No shipped Toolbox revision emits that key yet (tracked as a blocked
dependency of #804 F1a), so every test here uses a fixture envelope that
supplies the facts directly, standing in for that still-unpublished
capability. These tests prove two things for each fact:

- absent, the builder's current local computation runs unchanged (default
  layout, today's only real path);
- present, the matching ``docstruct`` call never runs again -- proven by a
  monkeypatched spy that fails the test if invoked -- and the manifest it
  builds reflects the supplied facts.

A fourth test covers the resumed/cached path: reloading a manifest checkpoint
must not call any of these functions at all, since it never goes through
``build_processing_manifest`` in the first place.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest
from core_config_support import core_config
from pddl_support import NOW, build_element, build_manifest, build_orchestrator

from acessilia_core.manifest import builder as builder_module
from acessilia_core.manifest.builder import build_processing_manifest
from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction
from acessilia_core.ports import RunPorts

CONFIG = core_config()


def _envelope(document: dict, *, bootstrap_facts: dict | None = None) -> dict:
    envelope = {
        "status": "succeeded",
        "capability": "document.structure.extract@1",
        "provider": "docling",
        "document": document,
        "provenance": {},
    }
    if bootstrap_facts is not None:
        envelope["bootstrap_facts"] = bootstrap_facts
    return envelope


def _extraction(document: dict, *, bootstrap_facts: dict | None = None) -> ToolboxExtraction:
    return ToolboxExtraction(
        document=_envelope(document, bootstrap_facts=bootstrap_facts),
        started_at=NOW,
        completed_at=NOW,
        duration_ms=1,
        version="test",
        configuration={"toolbox_provider": "docling"},
    )


def _document(elements: list[dict], *, title: str = "Doc") -> dict:
    element_ids = [el["id"] for el in elements]
    return {
        "title": title,
        "pages": [{"page_number": 1, "element_ids": list(element_ids)}],
        "elements": elements,
        "summary": {
            "page_count": 1,
            "element_count": len(elements),
            "observation_count": 0,
            "obligation_count": 0,
            "element_types": {},
        },
    }


def _element(
    element_id: str,
    element_type: str,
    *,
    reading_order: int,
    hierarchy_level: int = 1,
    text: str | None = "x",
) -> dict:
    return {
        "id": element_id,
        "type": element_type,
        "raw_label": element_type,
        "reading_order": reading_order,
        "hierarchy_level": hierarchy_level,
        "text": text,
        "page_number": 1,
        "provenance": [],
        "metadata": {},
    }


def _raise(*_args, **_kwargs):
    raise AssertionError("retired local computation must not run once facts are present")


def _source(tmp_path: Path) -> Path:
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.4")
    return source


# --- Structural identity (normalize_element_ids) ---


def test_identity_facts_absent_keeps_normalizing_locally(tmp_path, monkeypatch) -> None:
    called = []
    monkeypatch.setattr(
        builder_module,
        "normalize_element_ids",
        lambda document: called.append(document) or {**document},
    )
    document = _document([_element("element-000001", "paragraph", reading_order=1)])
    build_processing_manifest(_source(tmp_path), _extraction(document))
    assert called, "the default (facts-absent) layout must still call the local pass"


def test_identity_facts_present_retires_the_local_normalization(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(builder_module, "normalize_element_ids", _raise)
    document = _document([_element("element-000001", "paragraph", reading_order=1)])
    facts = {
        "version": 1,
        "structural_identity": {"ids_normalized": True, "algorithm_version": "docstruct-1"},
    }
    manifest = build_processing_manifest(_source(tmp_path), _extraction(document, bootstrap_facts=facts))
    assert [element.id for element in manifest.elements] == ["element-000001"]


# --- Reading order (order_reading_items / reading_role) ---


def test_reading_order_facts_absent_keeps_refining_locally(tmp_path, monkeypatch) -> None:
    called = []
    original = builder_module.order_reading_items

    def _spy(items):
        called.append(list(items))
        return original(items)

    monkeypatch.setattr(builder_module, "order_reading_items", _spy)
    document = _document(
        [
            _element("element-000001", "paragraph", reading_order=2),
            _element("element-000002", "paragraph", reading_order=1),
        ]
    )
    build_processing_manifest(
        _source(tmp_path), _extraction(document), refine_reading_order=True
    )
    assert called, "the default (facts-absent) optional layout must still call the local pass"


def test_reading_order_facts_present_retires_the_local_refinement(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(builder_module, "order_reading_items", _raise)
    monkeypatch.setattr(builder_module, "reading_role", _raise)
    document = _document(
        [
            _element("element-000001", "paragraph", reading_order=2),
            _element("element-000002", "paragraph", reading_order=1),
        ]
    )
    facts = {
        "version": 1,
        "reading_order": {
            "element_ids": ["element-000002", "element-000001"],
            "algorithm_version": "docstruct-1",
        },
    }
    manifest = build_processing_manifest(
        _source(tmp_path),
        _extraction(document, bootstrap_facts=facts),
        refine_reading_order=True,
    )
    assert [element.id for element in manifest.elements] == [
        "element-000002",
        "element-000001",
    ]
    assert [element.reading_order for element in manifest.elements] == [1, 2]


def test_reading_order_facts_not_matching_the_document_are_rejected(tmp_path) -> None:
    document = _document(
        [
            _element("element-000001", "paragraph", reading_order=1),
            _element("element-000002", "paragraph", reading_order=2),
        ]
    )
    facts = {
        "version": 1,
        "reading_order": {
            "element_ids": ["element-000001", "element-nope"],
            "algorithm_version": "docstruct-1",
        },
    }
    with pytest.raises(ValueError, match="do not match"):
        build_processing_manifest(
            _source(tmp_path),
            _extraction(document, bootstrap_facts=facts),
            refine_reading_order=True,
        )


def test_reading_order_facts_are_not_applied_in_a_presentation_layout(
    tmp_path, monkeypatch
) -> None:
    """RV-01: a presentation always runs ``split_across_slides`` before any
    reading-order pass, so Toolbox reading-order facts -- computed on the
    document the Toolbox extracted, before that split -- can no longer be
    the final representation's order (#804 F1a). Even facts whose ids still
    happen to match this document's elements must not be applied in this
    layout: Core refines locally instead, exactly as it does with facts
    absent, until presentation facts have their own contract.
    """
    called = []
    original = builder_module.order_reading_items

    def _spy(items):
        called.append(list(items))
        return original(items)

    monkeypatch.setattr(builder_module, "order_reading_items", _spy)
    document = _document(
        [
            _element("element-000001", "paragraph", reading_order=2),
            _element("element-000002", "paragraph", reading_order=1),
        ]
    )
    facts = {
        "version": 1,
        "reading_order": {
            "element_ids": ["element-000002", "element-000001"],
            "algorithm_version": "docstruct-1",
        },
    }
    manifest = build_processing_manifest(
        _source(tmp_path),
        _extraction(document, bootstrap_facts=facts),
        refine_reading_order=True,
        presentation=True,
    )
    assert called, "a presentation must refine reading order locally, not from facts"
    assert {"element-000001", "element-000002"} <= {
        element.id for element in manifest.elements
    }


# --- Heading-hierarchy gaps (find_heading_gaps) ---


def test_heading_gap_facts_absent_keeps_detecting_locally(tmp_path, monkeypatch) -> None:
    called = []
    original = builder_module.find_heading_gaps

    def _spy(levels):
        called.append(list(levels))
        return original(levels)

    monkeypatch.setattr(builder_module, "find_heading_gaps", _spy)
    document = _document(
        [
            _element("element-000001", "title", reading_order=1, hierarchy_level=1),
            # A level-3 heading right after the title (no level 2) is a gap.
            _element("element-000002", "heading", reading_order=2, hierarchy_level=3),
        ]
    )
    manifest = build_processing_manifest(_source(tmp_path), _extraction(document))
    assert called, "the default (facts-absent) layout must still call the local pass"
    assert any(ob.kind == "repair-heading-hierarchy" for ob in manifest.obligations)


def test_heading_gap_facts_present_retires_the_local_detection(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(builder_module, "find_heading_gaps", _raise)
    document = _document(
        [
            _element("element-000001", "title", reading_order=1, hierarchy_level=1),
            _element("element-000002", "heading", reading_order=2, hierarchy_level=3),
        ]
    )
    facts = {
        "version": 1,
        "heading_gaps": [
            {"element_id": "element-000002", "previous_level": 1, "current_level": 3}
        ],
    }
    manifest = build_processing_manifest(
        _source(tmp_path), _extraction(document, bootstrap_facts=facts)
    )
    gap_obligations = [ob for ob in manifest.obligations if ob.kind == "repair-heading-hierarchy"]
    assert [ob.target_ids for ob in gap_obligations] == [["element-000002"]]
    gap_observations = [
        obs for obs in manifest.observations if obs.kind == "heading-hierarchy-gap"
    ]
    assert gap_observations[0].evidence == {"previous_level": 1, "current_level": 3}


def test_heading_gap_facts_present_but_empty_means_no_gap_found(tmp_path, monkeypatch) -> None:
    """An empty list is a fact (the Toolbox found no gap), not an absent block."""
    monkeypatch.setattr(builder_module, "find_heading_gaps", _raise)
    document = _document(
        [
            _element("element-000001", "title", reading_order=1, hierarchy_level=1),
            _element("element-000002", "heading", reading_order=2, hierarchy_level=3),
        ]
    )
    facts = {"version": 1, "heading_gaps": []}
    manifest = build_processing_manifest(
        _source(tmp_path), _extraction(document, bootstrap_facts=facts)
    )
    assert not any(ob.kind == "repair-heading-hierarchy" for ob in manifest.obligations)


def test_heading_gap_facts_naming_an_unknown_element_fall_back_to_local_detection(
    tmp_path, monkeypatch
) -> None:
    """RV-02: a gap naming an element this document does not have must not
    seed a dangling ``Observation``/``Obligation`` (#804 F1a). Unlike
    ``_apply_reading_order_facts``, the reading-order path's model
    construction never sees these projections -- they are appended after the
    manifest is already built and validated -- so nothing else catches it;
    the whole ``heading_gaps`` field is treated as not correlating with this
    document, and Core falls back to the local computation instead.
    """
    called = []
    original = builder_module.find_heading_gaps

    def _spy(levels):
        called.append(list(levels))
        return original(levels)

    monkeypatch.setattr(builder_module, "find_heading_gaps", _spy)
    document = _document(
        [
            _element("element-000001", "title", reading_order=1, hierarchy_level=1),
            _element("element-000002", "heading", reading_order=2, hierarchy_level=3),
        ]
    )
    facts = {
        "version": 1,
        "heading_gaps": [
            {"element_id": "element-nope", "previous_level": 1, "current_level": 3}
        ],
    }
    manifest = build_processing_manifest(
        _source(tmp_path), _extraction(document, bootstrap_facts=facts)
    )
    assert called, "an unknown target must fall back to the local computation"
    assert not any(
        "element-nope" in ob.target_ids for ob in manifest.obligations
    ), "the unknown target must never reach an obligation"
    assert not any(
        "element-nope" in obs.target_ids for obs in manifest.observations
    ), "the unknown target must never reach an observation"
    gap_obligations = [ob for ob in manifest.obligations if ob.kind == "repair-heading-hierarchy"]
    assert [ob.target_ids for ob in gap_obligations] == [["element-000002"]]


def test_heading_gap_facts_with_a_level_mismatch_fall_back_to_local_detection(
    tmp_path, monkeypatch
) -> None:
    """RV-02: a fact's target id can keep existing while slide restructuring
    or a split changes its level, so id membership alone is not enough
    correlation (#804 F1a; ADR-0032: correlate beyond the target id). A
    level that no longer matches the named element falls back the same way
    an unknown id does.
    """
    called = []
    original = builder_module.find_heading_gaps

    def _spy(levels):
        called.append(list(levels))
        return original(levels)

    monkeypatch.setattr(builder_module, "find_heading_gaps", _spy)
    document = _document(
        [
            _element("element-000001", "title", reading_order=1, hierarchy_level=1),
            _element("element-000002", "heading", reading_order=2, hierarchy_level=3),
        ]
    )
    facts = {
        "version": 1,
        # The document's element-000002 is at hierarchy_level=3, not 2.
        "heading_gaps": [
            {"element_id": "element-000002", "previous_level": 1, "current_level": 2}
        ],
    }
    manifest = build_processing_manifest(
        _source(tmp_path), _extraction(document, bootstrap_facts=facts)
    )
    assert called, "a level mismatch must fall back to the local computation"
    gap_observations = [
        obs for obs in manifest.observations if obs.kind == "heading-hierarchy-gap"
    ]
    assert gap_observations[0].evidence == {"previous_level": 1, "current_level": 3}


# --- RV-03: full-manifest parity between facts-absent and facts-present ---


def _equivalent_facts(document: dict) -> dict:
    """Facts built from ``document`` that mirror what the local computation
    would produce, standing in for the still-unpublished Toolbox capability.
    """
    elements = document["elements"]
    # No element here carries a box, so order_reading_items' fallback keeps
    # each element's existing ``reading_order`` rank (builder.py:546-557);
    # the equivalent fact must reflect that same final order, not insertion
    # order, to actually stand in for the local computation.
    element_ids = [el["id"] for el in sorted(elements, key=lambda item: item["reading_order"])]
    headings = [
        el
        for el in sorted(elements, key=lambda item: item["reading_order"])
        if el["type"] in {"title", "heading"}
    ]
    levels = [1 if el["type"] == "title" else el["hierarchy_level"] for el in headings]
    gaps = []
    previous = None
    for element, level in zip(headings, levels, strict=True):
        if previous is not None and level > previous + 1:
            gaps.append(
                {
                    "element_id": element["id"],
                    "previous_level": previous,
                    "current_level": level,
                }
            )
        previous = level
    return {
        "version": 1,
        "structural_identity": {"ids_normalized": True, "algorithm_version": "docstruct-1"},
        "reading_order": {"element_ids": element_ids, "algorithm_version": "docstruct-1"},
        "heading_gaps": gaps,
    }


def _manifest_shape(manifest) -> dict:
    return {
        "element_ids": [element.id for element in manifest.elements],
        "page_element_ids": {page.page_number: page.element_ids for page in manifest.pages},
        "observation_ids": sorted(obs.id for obs in manifest.observations),
        "obligation_ids": sorted(ob.id for ob in manifest.obligations),
        "summary": manifest.summary.model_dump(),
    }


@pytest.mark.parametrize("refine_reading_order", [False, True])
def test_facts_present_manifest_matches_the_locally_computed_manifest(
    tmp_path, refine_reading_order
) -> None:
    """RV-03: the nine per-fact guards above each prove one output slice, not
    full parity (#804 F1a MG-01: "verify reported facts, stable identities
    and page scope"). A facts-supplied manifest, built from facts equivalent
    to what the local computation would have returned, must equal the
    locally computed one across ids, order, page membership, observations,
    obligations and the summary -- for both the default layout and the
    optional ``refine_reading_order`` one.
    """
    document = _document(
        [
            _element("element-000001", "title", reading_order=1, hierarchy_level=1),
            _element("element-000002", "paragraph", reading_order=3, hierarchy_level=0),
            # Out of reading order on purpose: exercises order_reading_items
            # and order_reading_items-equivalent facts identically.
            _element("element-000003", "heading", reading_order=2, hierarchy_level=3),
        ]
    )
    local_source = tmp_path / "local.pdf"
    local_source.write_bytes(b"%PDF-1.4")
    facts_source = tmp_path / "facts.pdf"
    facts_source.write_bytes(b"%PDF-1.4")
    local_manifest = build_processing_manifest(
        local_source,
        _extraction(document),
        refine_reading_order=refine_reading_order,
    )
    facts_manifest = build_processing_manifest(
        facts_source,
        _extraction(document, bootstrap_facts=_equivalent_facts(document)),
        refine_reading_order=refine_reading_order,
    )
    assert _manifest_shape(facts_manifest) == _manifest_shape(local_manifest)


# --- Cache/resume: a reloaded checkpoint must not reach any of these ---


def test_resuming_a_manifest_checkpoint_never_reaches_the_retired_local_computation(
    monkeypatch,
) -> None:
    from acessilia_core.pipeline.checkpointing import manifest_payload

    monkeypatch.setattr(builder_module, "normalize_element_ids", _raise)
    monkeypatch.setattr(builder_module, "order_reading_items", _raise)
    monkeypatch.setattr(builder_module, "reading_role", _raise)
    monkeypatch.setattr(builder_module, "find_heading_gaps", _raise)

    checkpointed = build_manifest(
        [build_element("element-001", "paragraph", text="kept as is")], []
    )

    class Checkpoints:
        def load(self, phase):
            return {"manifest": manifest_payload(checkpointed)}

        def accept(self, phase):
            return None

    ctx = SimpleNamespace(
        checkpoints=Checkpoints(),
        effective_mode="medio",
        config=CONFIG,
        ports=RunPorts.none(),
        source_path=Path("/tmp/doc.pdf"),
        status_callback=None,
    )

    resumed = asyncio.run(
        build_orchestrator()._load_or_extract_manifest(
            ctx, presentation=False, media_configuration={}
        )
    )
    assert [element.id for element in resumed.elements] == ["element-001"]
