"""``rescue-omitted`` restores the primary provider's text a page lost (#236).

The manifest is the primary provider's extraction, except for the pages the
deterministic router took from the secondary provider; the secondary-extraction
artifact keeps the primary elements those pages replaced.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
import unicode_repair_support
from core_config_support import core_config, document_config, toolbox_config
from inline_math_support import InlineMathRecorder

from acessilia_core.i18n import reset_request_locale, set_request_locale
from acessilia_core.manifest.builder import (
    DEFAULT_METHOD_COSTS,
    SECONDARY_EXTRACTION_ARTIFACT_ID,
    SECONDARY_EXTRACTION_KIND,
)
from acessilia_core.manifest.models import (
    Artifact,
    BoundingBox,
    ExtractorRun,
    ManifestElement,
    ManifestSummary,
    Obligation,
    ObligationAttempt,
    PageDescriptor,
    ProcessingManifest,
    Provenance,
    SourceDocument,
    validate_delivered_manifest,
)
from acessilia_core.pipeline.enrichment import inline_math as inline_math_stage
from acessilia_core.pipeline.fusion_compare_answers import RescueInsertion
from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS
from acessilia_core.pipeline.handlers.rescue import (
    _handle_rescue_omitted_method,
    _planned_rescues,
    _renumber,
    _splice_rescued_elements,
)
from acessilia_core.pipeline.obligations import NON_CRITICAL_OBLIGATION_KINDS
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient


@pytest.fixture(autouse=True)
def _fake_toolbox_unicode_repair(monkeypatch):
    """#1118 C-03: the rescued-blocks re-derivation now needs one live
    detect-mode ``document.text.repair_unicode@1`` call."""
    monkeypatch.setattr(ToolboxUnicodeRepairClient, "repair", unicode_repair_support.fake_repair_client)


NOW = datetime(2026, 11, 18, tzinfo=UTC)
W, H = 600.0, 800.0
TOP = (40, 60, 560, 120)
MIDDLE = (40, 200, 560, 300)
LOWER = (40, 400, 560, 500)
BOTTOM = (40, 600, 560, 700)
FOOT = (280, 760, 320, 780)

LOST = "Only the primary provider extracted this paragraph, and the page lost it."


@pytest.fixture(autouse=True)
def _english_messages():
    token = set_request_locale("en_US")
    try:
        yield
    finally:
        reset_request_locale(token)


def _bbox(box) -> dict:
    left, top, right, bottom = box
    return {"left": left, "top": top, "right": right, "bottom": bottom,
            "coord_origin": "TOPLEFT"}


def _el(element_id, kind, text, box, order, page=1, metadata=None) -> ManifestElement:
    return ManifestElement(
        id=element_id,
        type=kind,
        raw_label=kind,
        reading_order=order,
        hierarchy_level=1,
        text=text,
        page_number=page,
        provenance=[Provenance(page_number=page, bbox=BoundingBox(**_bbox(box)))],
        metadata=metadata or {},
    )


def _row(
    element_id, kind, text, box, order, page=1, parent_id=None,
    parent_ref=None, source_ref=None,
) -> dict:
    """A primary (Docling) element the router replaced, as the artifact keeps it."""
    return {
        "id": element_id,
        "type": kind,
        "raw_label": kind,
        "reading_order": order,
        "hierarchy_level": 1,
        "text": text,
        "page_number": page,
        "parent_id": parent_id,
        "parent_ref": parent_ref,
        "source_ref": source_ref,
        "provenance": [{"page_number": page, "bbox": _bbox(box)}],
        "metadata": {},
    }


def _adopted(element_id, kind, text, box, order, page=1, provider="mineru"):
    return _el(element_id, kind, text, box, order, page, {"provider": provider})


def _manifest(
    tmp_path: Path,
    elements: list[ManifestElement],
    *,
    replaced: dict[int, list[dict]] | None = None,
    secondary_provider: str = "mineru",
    with_artifact: bool = True,
    targets: list[str] | None = None,
) -> ProcessingManifest:
    pages = sorted({e.page_number for e in elements})
    artifacts = []
    if with_artifact:
        record = {
            "provider": secondary_provider,
            "document": {"document": {
                "pages": [{"page_number": p, "width": W, "height": H} for p in pages],
                "elements": [],
            }},
        }
        if replaced:
            record["replaced_primary_pages"] = {str(k): v for k, v in replaced.items()}
        content = json.dumps(record).encode()
        path = tmp_path / "secondary.json"
        path.write_bytes(content)
        artifacts.append(Artifact(
            id=SECONDARY_EXTRACTION_ARTIFACT_ID,
            kind=SECONDARY_EXTRACTION_KIND,
            path=str(path),
            media_type="application/json",
            sha256=hashlib.sha256(content).hexdigest(),
        ))
    methods = ["rescue-omitted", "human-review"]
    return ProcessingManifest(
        manifest_id="manifest-rescue",
        created_at=NOW,
        source=SourceDocument(
            document_id="doc", filename="doc.pdf", path=str(tmp_path / "doc.pdf"),
            media_type="application/pdf", byte_size=1, sha256="a" * 64,
        ),
        extractor=ExtractorRun(
            version="1", started_at=NOW, completed_at=NOW, duration_ms=1,
            configuration={"toolbox_provider": "docling"},
        ),
        title="Doc",
        language="pt-BR",
        pages=[
            PageDescriptor(
                page_number=p, width=W, height=H,
                element_ids=[e.id for e in elements if e.page_number == p],
            )
            for p in pages
        ],
        elements=elements,
        obligations=[Obligation(
            id="o-1",
            kind="rescue-omitted-block",
            target_ids=targets or [e.id for e in elements if e.page_number == 1],
            admissible_methods=methods,
            method_costs={m: DEFAULT_METHOD_COSTS[m] for m in methods},
            rationale="test",
        )],
        artifacts=artifacts,
        summary=ManifestSummary(
            page_count=len(pages), element_count=len(elements),
            observation_count=0, obligation_count=1, element_types={},
        ),
    )


@pytest.fixture(autouse=True)
def _fusion_compare_stand_in(fusion_compare):
    """The comparison is the Toolbox's since #1130: every rescue test answers it."""
    return fusion_compare


def _rescue(manifest, obligation_id="o-1", *, legacy_unicode_repair="off"):
    config = core_config(document={"legacy_unicode_repair": legacy_unicode_repair})
    return _handle_rescue_omitted_method(
        manifest, obligation_id, config=config, ports=RunPorts.none()
    )


def _routed_page(tmp_path, **kwargs):
    """Page 1 taken from MinerU, page 2 kept from Docling."""
    elements = [
        _adopted("m-1", "heading", "Introduction", TOP, 1),
        _adopted("m-2", "paragraph", "The first paragraph of the body text.", MIDDLE, 2),
        _adopted("m-3", "table", "a | b", BOTTOM, 3),
        _el("d-9", "paragraph", "The text of page two.", MIDDLE, 4, page=2),
    ]
    replaced = {1: [
        _row("d-1", "heading", "Introduction", TOP, 1),
        _row("d-2", "paragraph", "The first paragraph of the body text.", MIDDLE, 2),
        _row("d-3", "paragraph", LOST, LOWER, 3),
        _row("d-4", "paragraph", "7", FOOT, 4),
    ]}
    return _manifest(tmp_path, elements, replaced=replaced, **kwargs)


def _texts(manifest, page=1):
    return [
        e.text for e in sorted(manifest.elements, key=lambda e: e.reading_order)
        if e.page_number == page
    ]


def test_the_method_is_registered_and_its_kind_is_critical():
    assert "rescue-omitted" in METHOD_HANDLERS
    assert "rescue-omitted-block" not in NON_CRITICAL_OBLIGATION_KINDS


def test_restores_the_primary_block_a_routed_page_lost(tmp_path):
    manifest = _routed_page(tmp_path)

    result = _rescue(manifest)

    assert result.success and result.validated
    assert "Blocks restored from the primary provider: 1 (pages 1)" in result.message
    # Inserted after the block paired with the one before it; the page number
    # stays out.
    assert _texts(manifest) == [
        "Introduction", "The first paragraph of the body text.", LOST, "a | b",
    ]
    rescued = next(e for e in manifest.elements if e.text == LOST)
    assert rescued.id == "element-rescued-p1-d-3"
    assert rescued.metadata["provider"] == "docling"
    assert rescued.metadata["rescued_by"] == "rescue-omitted"
    assert [e.reading_order for e in manifest.elements] == list(range(1, 6))
    assert manifest.pages[0].element_ids == ["m-1", "m-2", rescued.id, "m-3"]
    assert manifest.summary.element_count == 5


def test_the_restored_block_is_marked_by_the_inline_math_step(tmp_path, monkeypatch):
    """#599: the real rescue handler restores a block the second pass marks."""
    text = "The relation h = 0 holds."
    elements = [
        _adopted("m-1", "heading", "Introduction", TOP, 1),
        _adopted("m-2", "paragraph", "The first paragraph of the body text.", MIDDLE, 2),
        _adopted("m-3", "table", "a | b", BOTTOM, 3),
    ]
    replaced = {1: [
        _row("d-1", "heading", "Introduction", TOP, 1),
        _row("d-2", "paragraph", "The first paragraph of the body text.", MIDDLE, 2),
        _row("d-3", "paragraph", text, LOWER, 3),
    ]}
    manifest = _manifest(tmp_path, elements, replaced=replaced)
    _rescue(manifest)

    def span(value, font, x, baseline=450.0, size=11.96):
        width = max(len(value), 1) * size * 0.5
        return {
            "text": value, "font": font, "size": size, "flags": 4,
            "bbox": [x, baseline - size * 0.75, x + width, baseline + size * 0.25],
            "origin": [x, baseline],
        }

    InlineMathRecorder(spans={1: {
        "page_number": 1, "width": W, "height": H, "rotation": 0,
        "lines": [{"bbox": [0, 0, 0, 0], "spans": [
            span("The relation ", "CMR12", 40),
            span("h", "CMMI12", 117.74),
            span("̸", "CMSY10", 123.72),
            span(" = 0", "CMR12", 123.72),
            span(" holds.", "CMR12", 147.64),
        ]}],
    }}).install(monkeypatch)

    # The inline math step of the replan (#640, M4b) marks the restored block.
    asyncio.run(inline_math_stage._enrich_inline_math(
        manifest, tmp_path / "doc.pdf", document_config(),
        toolbox=toolbox_config(), ports=RunPorts.none(),
    ))

    rescued = next(e for e in manifest.elements if e.text and "relation" in e.text)
    assert rescued.text == r"The relation $h\neq0$ holds."
    assert manifest.extractor.configuration["inline_math_detection"] == "fonts"


def test_a_second_run_restores_nothing(tmp_path):
    manifest = _routed_page(tmp_path)
    _rescue(manifest)
    before = [e.id for e in manifest.elements]

    result = _rescue(manifest)

    assert result.success
    assert "already carry the primary provider's text" in result.message
    assert [e.id for e in manifest.elements] == before


def test_text_the_secondary_merged_into_another_block_is_not_duplicated(tmp_path):
    first, second = "The first sentence of the paragraph.", "And its second sentence."
    elements = [_adopted("m-1", "paragraph", f"{first} {second}", MIDDLE, 1)]
    replaced = {1: [
        _row("d-1", "paragraph", first, (40, 200, 560, 240), 1),
        _row("d-2", "paragraph", second, (40, 400, 560, 440), 2),
    ]}
    manifest = _manifest(tmp_path, elements, replaced=replaced)

    result = _rescue(manifest)

    assert result.success
    assert _texts(manifest) == [f"{first} {second}"]


@pytest.mark.parametrize(("first", "second"), [("Fig. 2", "Note 1"), ("fig. 2", "NOTE  1")])
def test_short_text_the_secondary_merged_into_another_block_is_not_duplicated(tmp_path, first, second):
    """#891 review: below ``_MIN_CONTAINED_TEXT`` characters the containment
    is a whole-word match, case and spacing folded."""
    elements = [_adopted("m-1", "paragraph", "Fig. 2 Note 1", MIDDLE, 1)]
    replaced = {1: [
        _row("d-1", "paragraph", first, (40, 200, 560, 240), 1),
        _row("d-2", "paragraph", second, (40, 400, 560, 440), 2),
    ]}
    manifest = _manifest(tmp_path, elements, replaced=replaced)

    result = _rescue(manifest)

    assert result.success
    assert _texts(manifest) == ["Fig. 2 Note 1"]


def test_a_short_text_inside_a_longer_word_is_still_rescued(tmp_path):
    """``Note 1`` is not carried by ``Notes 12``: the match is on whole words."""
    elements = [_adopted("m-1", "paragraph", "Notes 12 and more", MIDDLE, 1)]
    replaced = {1: [_row("d-1", "paragraph", "Note 1", (40, 400, 560, 440), 1)]}
    manifest = _manifest(tmp_path, elements, replaced=replaced)

    _rescue(manifest)

    assert "Note 1" in _texts(manifest)


def test_text_inside_a_primary_picture_is_not_rescued(tmp_path):
    elements = [_adopted("m-1", "picture", "", MIDDLE, 1)]
    replaced = {1: [
        _row("d-1", "picture", "", MIDDLE, 1),
        _row("d-2", "paragraph", "A legible label inside the figure", MIDDLE, 2,
             parent_id="d-1"),
    ]}
    manifest = _manifest(tmp_path, elements, replaced=replaced)

    result = _rescue(manifest)

    assert result.success
    assert len(manifest.elements) == 1


def test_a_block_omitted_at_the_top_goes_before_the_first_element(tmp_path):
    elements = [_adopted("m-1", "paragraph", "The body text of the page.", MIDDLE, 1)]
    replaced = {1: [
        _row("d-1", "paragraph", LOST, TOP, 1),
        _row("d-2", "paragraph", "The body text of the page.", MIDDLE, 2),
    ]}
    manifest = _manifest(tmp_path, elements, replaced=replaced)

    _rescue(manifest)

    assert _texts(manifest) == [LOST, "The body text of the page."]


def test_a_page_that_kept_the_primary_extraction_is_left_alone(tmp_path):
    elements = [_el("d-1", "paragraph", "Text from Docling.", MIDDLE, 1)]
    manifest = _manifest(tmp_path, elements)

    result = _rescue(manifest)

    assert result.success and result.validated
    assert "Pages 1 keep the primary provider's extraction" in result.message
    assert _texts(manifest) == ["Text from Docling."]


def test_does_not_require_the_calibrated_pair(tmp_path):
    manifest = _routed_page(tmp_path, secondary_provider="mineru-hyb")
    for element in manifest.elements:
        if element.metadata.get("provider") == "mineru":
            element.metadata["provider"] = "mineru-hyb"

    result = _rescue(manifest)

    assert result.success
    assert LOST in _texts(manifest)


def test_a_page_the_text_fusion_rewrote_fails(tmp_path):
    elements = [
        _el("d-1", "paragraph", "Fused text.", MIDDLE, 1,
            metadata={"fusion_provider": "docling+mineru"}),
    ]
    manifest = _manifest(tmp_path, elements)

    result = _rescue(manifest)

    assert not result.success
    assert "rewritten by the text fusion" in result.message


def test_an_adopted_page_without_the_replaced_primary_fails(tmp_path):
    elements = [_adopted("m-1", "paragraph", "Text from MinerU.", MIDDLE, 1)]
    manifest = _manifest(tmp_path, elements)

    result = _rescue(manifest)

    assert not result.success
    assert "came from mineru" in result.message
    assert len(manifest.elements) == 1


def test_a_failure_on_one_page_leaves_every_page_unchanged(tmp_path):
    """Review of #592: page 1 could be rescued, but page 2 cannot.

    The executor does not roll back a failed attempt, so the method must not
    leave page 1's rescue behind when it fails for page 2.
    """
    elements = [
        _adopted("m-1", "paragraph", "The first paragraph of the body text.", MIDDLE, 1),
        _adopted("m-2", "paragraph", "Text from MinerU.", MIDDLE, 2, page=2),
    ]
    replaced = {1: [
        _row("d-1", "paragraph", "The first paragraph of the body text.", MIDDLE, 1),
        _row("d-2", "paragraph", LOST, LOWER, 2),
    ]}
    manifest = _manifest(
        tmp_path, elements, replaced=replaced, targets=["m-1", "m-2"]
    )
    before = manifest.model_dump()

    result = _rescue(manifest)

    assert not result.success
    assert "Pages 2 came from mineru" in result.message
    assert manifest.model_dump() == before


def test_fails_without_the_secondary_extraction(tmp_path):
    elements = [_el("d-1", "paragraph", "Some text.", MIDDLE, 1)]
    manifest = _manifest(tmp_path, elements, with_artifact=False)

    result = _rescue(manifest)

    assert not result.success


def test_an_unknown_obligation_fails(tmp_path):
    manifest = _routed_page(tmp_path)

    assert not _rescue(manifest, "o-missing").success


# --- hierarchy rebuilt from donors selected in this rescue batch (#1230) ---


def _hierarchy_manifest(tmp_path, rows, *, pages=None, elements=None, targets=None):
    """Build the usual routed fixture with hierarchy-bearing primary donors."""
    elements = elements or [_adopted("m-1", "paragraph", "Existing body text.", MIDDLE, 1)]
    pages = pages or {1: rows}
    return _manifest(
        tmp_path, elements, replaced=pages, targets=targets or [e.id for e in elements]
    )


def _rescued_by_source_id(manifest):
    """Index rescued elements by the donor id recorded in the fixture artifact.

    Generated manifest ids can gain a collision suffix (``-2``), so removing
    only the generated-id prefix leaves the wrong key. Resolve against the
    original donor ids instead; this also avoids confusing a donor id that
    itself ends in ``-2`` with a collision suffix.
    """
    artifact = next(
        item for item in manifest.artifacts
        if item.id == SECONDARY_EXTRACTION_ARTIFACT_ID
    )
    record = json.loads(Path(artifact.path).read_text())
    source_rows_by_page = {
        int(page): rows
        for page, rows in record.get("replaced_primary_pages", {}).items()
    }
    rescued = {}
    for element in manifest.elements:
        if element.metadata.get("rescued_by") != "rescue-omitted":
            continue
        prefix = f"element-rescued-p{element.page_number}-"
        assert element.id.startswith(prefix)
        generated_tail = element.id[len(prefix):]
        source_rows = source_rows_by_page.get(element.page_number, [])
        matches = [
            row["id"] for row in source_rows
            if element.source_ref is not None
            and row.get("source_ref") == element.source_ref
        ]
        if len(matches) != 1:
            matches = [
                row["id"] for row in source_rows
                if generated_tail == row["id"]
                or generated_tail.startswith(row["id"] + "-")
            ]
        assert len(matches) == 1, (element.id, matches)
        rescued[matches[0]] = element
    return rescued


def test_rescued_child_points_to_parent_rescued_in_the_same_batch(tmp_path):
    rows = [
        _row("d-parent", "list_item", "Parent item", LOWER, 1),
        _row("d-child", "list_item", "Child item", BOTTOM, 2, parent_id="d-parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 3),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-child"].parent_id == rescued["d-parent"].id
    assert rescued["d-child"].parent_ref is None


def test_child_selected_before_parent_is_linked_after_batch_reconstruction(tmp_path):
    rows = [
        _row("d-child", "list_item", "Child item", LOWER, 1, parent_id="d-parent"),
        _row("d-parent", "list_item", "Parent item", BOTTOM, 2),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 3),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-child"].parent_id == rescued["d-parent"].id


def test_rescued_hierarchy_rebuilds_three_or_more_levels(tmp_path):
    rows = [
        _row("d-root", "list_item", "Root", LOWER, 1),
        _row("d-middle", "list_item", "Middle", BOTTOM, 2, parent_id="d-root"),
        _row("d-leaf", "list_item", "Leaf", FOOT, 3, parent_id="d-middle"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 4),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-middle"].parent_id == rescued["d-root"].id
    assert rescued["d-leaf"].parent_id == rescued["d-middle"].id
    validate_delivered_manifest(manifest)


@pytest.mark.parametrize("parent_id", ["d-not-selected", "d-missing"])
def test_unselected_or_missing_parent_stays_cleared(tmp_path, parent_id):
    rows = [
        _row("d-child", "list_item", "Child item", LOWER, 1, parent_id=parent_id,
             parent_ref="#/texts/parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 2),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    child = _rescued_by_source_id(manifest)["d-child"]
    assert child.parent_id is None
    assert child.parent_ref is None


def test_rescued_self_reference_is_cleared(tmp_path):
    rows = [
        _row("d-self", "list_item", "Self-parent item", LOWER, 1, parent_id="d-self"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 2),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    self_item = _rescued_by_source_id(manifest)["d-self"]
    assert self_item.parent_id is None
    assert self_item.parent_ref is None
    validate_delivered_manifest(manifest)


def test_rescued_multi_element_cycle_is_broken_before_delivery(tmp_path):
    rows = [
        _row("d-a", "list_item", "First cycle item", LOWER, 1, parent_id="d-b"),
        _row("d-b", "list_item", "Second cycle item", BOTTOM, 2, parent_id="d-c"),
        _row("d-c", "list_item", "Third cycle item", FOOT, 3, parent_id="d-a"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 4),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert {"d-a", "d-b", "d-c"} <= rescued.keys()
    by_id = {item.id: item for item in rescued.values()}
    assert rescued["d-a"].parent_id == rescued["d-b"].id
    assert rescued["d-b"].parent_id == rescued["d-c"].id
    assert rescued["d-c"].parent_id is None
    for start in rescued.values():
        visited = set()
        node = start
        while node.parent_id in by_id:
            assert node.id not in visited
            visited.add(node.id)
            node = by_id[node.parent_id]
    validate_delivered_manifest(manifest)


def test_duplicate_donor_id_selected_once_is_preserved_without_ambiguous_parent(tmp_path, fusion_compare):
    rows = [
        _row("d-dup", "list_item", "Selected duplicate", LOWER, 1, parent_id="d-parent-a", source_ref="source-selected"),
        _row("d-dup", "list_item", "Unselected duplicate", BOTTOM, 2, parent_id="d-parent-b", source_ref="source-unselected"),
        _row("d-parent-a", "list_item", "Parent A", FOOT, 3),
        _row("d-parent-b", "list_item", "Parent B", (40, 740, 560, 750), 4),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 5),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows, targets=["m-1"])
    def select_only_first_duplicate(document):
        for page in document["pages"]:
            if page["page_number"] != 1:
                continue
            page["insertions"] = [item for item in page["insertions"]
                                  if item["secondary_source_index"] in {0, 2, 3}]
    fusion_compare.mutate = select_only_first_duplicate
    assert _rescue(manifest).success
    rescued = [e for e in manifest.elements if e.metadata.get("rescued_by") == "rescue-omitted"]
    assert len(rescued) == 3
    by_text = {e.text: e for e in rescued}
    assert set(by_text) == {"Selected duplicate", "Parent A", "Parent B"}
    assert by_text["Selected duplicate"].parent_id is None
    assert by_text["Parent A"].id != by_text["Parent B"].id
    validate_delivered_manifest(manifest)


def test_child_parent_id_ambiguous_on_page_is_not_rebuilt(tmp_path):
    rows = [
        _row("d-parent", "list_item", "Parent one", LOWER, 1, source_ref="parent-one"),
        _row("d-parent", "list_item", "Parent two", BOTTOM, 2, source_ref="parent-two"),
        _row("d-child", "list_item", "Child", FOOT, 3, parent_id="d-parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 4),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)
    assert _rescue(manifest).success
    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-child"].parent_id is None
    assert rescued["d-child"].parent_ref is None
    assert len([e for e in manifest.elements if e.metadata.get("rescued_by") == "rescue-omitted"]) == 3
    validate_delivered_manifest(manifest)


def test_duplicate_ids_on_separate_pages_do_not_make_parent_ambiguous(tmp_path):
    page1 = [
        _row("d-parent", "list_item", "Page one parent", LOWER, 1, page=1, source_ref="parent-page-one"),
        _row("d-child", "list_item", "Page one child", BOTTOM, 2, page=1, parent_id="d-parent"),
    ]
    page2 = [
        _row("d-parent", "list_item", "Page two parent", LOWER, 1, page=2, source_ref="parent-page-two"),
        _row("d-child-2", "list_item", "Page two child", BOTTOM, 2, page=2, parent_id="d-parent"),
    ]
    page2_existing = _adopted("m-2", "paragraph", "Existing page two body.", MIDDLE, 4, page=2)
    manifest = _hierarchy_manifest(
        tmp_path, page1, pages={1: page1, 2: page2},
        elements=[_adopted("m-1", "paragraph", "Existing page one body.", MIDDLE, 1), page2_existing],
        targets=["m-1", "m-2"],
    )
    donors = {1: [ManifestElement.model_validate(row) for row in page1],
              2: [ManifestElement.model_validate(row) for row in page2]}
    answers = {
        1: (RescueInsertion(after_primary_id=None, secondary_source_index=0, source_element_id="d-parent"),
            RescueInsertion(after_primary_id=None, secondary_source_index=1, source_element_id="d-child")),
        2: (RescueInsertion(after_primary_id=None, secondary_source_index=0, source_element_id="d-parent"),
            RescueInsertion(after_primary_id=None, secondary_source_index=1, source_element_id="d-child-2")),
    }
    planned = _planned_rescues(manifest, [1, 2], donors, answers,
                               {element.id for element in manifest.elements})
    for page in (1, 2):
        _splice_rescued_elements(manifest, [e for e in manifest.elements if e.page_number == page], planned[page])
    _renumber(manifest, {1, 2})
    rescued = [e for e in manifest.elements if e.metadata.get("rescued_by") == "rescue-omitted"]
    assert len(rescued) == 4
    first_parent = next(e for e in rescued if e.text == "Page one parent")
    first_child = next(e for e in rescued if e.text == "Page one child")
    second_parent = next(e for e in rescued if e.text == "Page two parent")
    second_child = next(e for e in rescued if e.text == "Page two child")
    assert first_child.parent_id == first_parent.id
    assert second_child.parent_id == second_parent.id
    assert second_parent.id != first_parent.id
    assert first_child.parent_id != second_parent.id
    assert second_child.parent_id != first_parent.id
    assert len({e.id for e in rescued}) == 4
    assert [e.reading_order for e in manifest.elements] == list(range(1, len(manifest.elements) + 1))
    validate_delivered_manifest(manifest)


def test_parent_on_another_page_is_not_inferred_from_unselected_elements(tmp_path):
    existing_parent = _el("d-parent", "list_item", "Existing parent", MIDDLE, 1)
    adopted = _adopted("m-2", "paragraph", "Existing page two text.", MIDDLE, 2, page=2)
    rows = [
        _row("d-child", "list_item", "Child item", LOWER, 1, page=2, parent_id="d-parent"),
        _row("d-existing", "paragraph", "Existing page two text.", MIDDLE, 2, page=2),
    ]
    manifest = _hierarchy_manifest(
        tmp_path, rows, pages={2: rows},
        elements=[existing_parent, adopted], targets=["m-2"]
    )

    assert _rescue(manifest).success

    child = _rescued_by_source_id(manifest)["d-child"]
    assert child.parent_id is None
    assert child.parent_ref is None
    validate_delivered_manifest(manifest)


def test_rescued_parent_collision_uses_the_suffixed_generated_id(tmp_path):
    collision_id = "element-rescued-p1-d-parent"
    existing = [
        _el(collision_id, "paragraph", "Existing unrelated element", TOP, 1),
        _adopted("m-1", "paragraph", "Existing body text.", MIDDLE, 2),
    ]
    rows = [
        _row("d-parent", "list_item", "Parent item", LOWER, 1,
             source_ref="#/texts/parent"),
        _row("d-parent-2", "list_item", "Second parent item", BOTTOM, 2,
             source_ref="#/texts/parent-2"),
        _row("d-child", "list_item", "Child item", FOOT, 3, parent_id="d-parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 4),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows, elements=existing, targets=["m-1"])

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-parent"].id == collision_id + "-2"
    assert rescued["d-parent-2"].id == collision_id + "-2-2"
    assert rescued["d-parent"].source_ref == "#/texts/parent"
    assert rescued["d-parent-2"].source_ref == "#/texts/parent-2"
    assert rescued["d-child"].parent_id == rescued["d-parent"].id
    assert rescued["d-parent-2"].parent_id is None
    assert next(e for e in manifest.elements if e.id == collision_id).parent_id is None


def test_rescued_parent_ref_tracks_source_ref_and_keeps_original_ref(tmp_path):
    rows = [
        _row("d-parent", "list_item", "Parent item", LOWER, 1, source_ref="#/texts/1"),
        _row("d-child", "list_item", "Child item", BOTTOM, 2, parent_id="d-parent",
             parent_ref="#/old/parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 3),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-child"].parent_id == rescued["d-parent"].id
    assert rescued["d-child"].parent_ref == rescued["d-parent"].source_ref == "#/texts/1"
    assert rescued["d-child"].metadata["original_parent_ref"] == "#/old/parent"
    validate_delivered_manifest(manifest)


def test_rescued_parent_ref_is_preserved_when_parent_has_no_source_ref(tmp_path):
    rows = [
        _row("d-parent", "list_item", "Parent item", LOWER, 1),
        _row("d-child", "list_item", "Child item", BOTTOM, 2, parent_id="d-parent",
             parent_ref="#/external/parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 3),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-child"].parent_id == rescued["d-parent"].id
    assert rescued["d-child"].parent_ref == "#/external/parent"
    validate_delivered_manifest(manifest)


def test_rescued_parent_ref_stays_null_when_only_parent_has_source_ref(tmp_path):
    rows = [
        _row("d-parent", "list_item", "Parent item", LOWER, 1, source_ref="#/texts/1"),
        _row("d-child", "list_item", "Child item", BOTTOM, 2, parent_id="d-parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 3),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-child"].parent_id == rescued["d-parent"].id
    assert rescued["d-child"].parent_ref is None
    validate_delivered_manifest(manifest)


def test_matching_rescued_parent_ref_does_not_record_original_ref(tmp_path):
    rows = [
        _row("d-parent", "list_item", "Parent item", LOWER, 1, source_ref="#/texts/1"),
        _row("d-child", "list_item", "Child item", BOTTOM, 2, parent_id="d-parent",
             parent_ref="#/texts/1"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 3),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-child"].parent_id == rescued["d-parent"].id
    assert rescued["d-child"].parent_ref == "#/texts/1"
    assert "original_parent_ref" not in rescued["d-child"].metadata
    validate_delivered_manifest(manifest)


# --- processing needs of the restored blocks (#594) -------------------------


def _single_rescue(tmp_path, row, *, extra=(), obligations=()):
    """Page 1 taken from MinerU, which lost the primary block ``row``."""
    elements = [
        _adopted("m-1", "paragraph", "The first paragraph of the body text.", MIDDLE, 1),
        *extra,
    ]
    replaced = {1: [
        _row("d-1", "paragraph", "The first paragraph of the body text.", MIDDLE, 1),
        row,
    ]}
    manifest = _manifest(tmp_path, elements, replaced=replaced, targets=["m-1"])
    manifest.obligations.extend(obligations)
    manifest.summary.obligation_count = len(manifest.obligations)
    return manifest


def _new_obligations(manifest):
    return [item for item in manifest.obligations if item.id != "o-1"]


def test_a_restored_block_gets_its_text_normalized(tmp_path):
    manifest = _single_rescue(
        tmp_path, _row("d-2", "paragraph", "A restored\u00a0paragraph of text.", LOWER, 2)
    )

    assert _rescue(manifest).success

    [obligation] = _new_obligations(manifest)
    assert obligation.kind == "normalize-text"
    assert obligation.target_ids == ["element-rescued-p1-d-2"]
    assert any(item.kind == "normalize-text-detected" for item in manifest.observations)
    assert manifest.summary.obligation_count == len(manifest.obligations)


@pytest.mark.parametrize(("mode", "expected"), [("repair", True), ("off", False)])
def test_a_restored_block_gets_its_legacy_unicode_repaired(tmp_path, mode, expected):
    legacy = "The capital moved to Bras\u0131\u0301lia in the sixties."
    manifest = _single_rescue(tmp_path, _row("d-2", "paragraph", legacy, LOWER, 2))

    assert _rescue(manifest, legacy_unicode_repair=mode).success

    repairs = [
        item for item in _new_obligations(manifest) if item.kind == "repair-legacy-unicode"
    ]
    assert bool(repairs) is expected
    if expected:
        assert repairs[0].target_ids == ["element-rescued-p1-d-2"]


def test_layout_needs_are_not_derived_over_the_restored_blocks(tmp_path):
    """Two restored blocks out of XY order would be a reading-order need."""
    elements = [_adopted("m-1", "paragraph", "The body text of the page.", MIDDLE, 1)]
    replaced = {1: [
        _row("d-1", "paragraph", "A first restored block, on the right.", (320, 400, 560, 500), 1),
        _row("d-2", "paragraph", "A second restored block, on the left.", (40, 400, 280, 500), 2),
        _row("d-3", "paragraph", "The body text of the page.", MIDDLE, 3),
    ]}
    manifest = _manifest(tmp_path, elements, replaced=replaced)

    assert _rescue(manifest).success

    assert len(manifest.elements) == 3
    [goal] = _new_obligations(manifest)
    assert goal.kind == "normalize-text"
    assert goal.target_ids == ["element-rescued-p1-d-1", "element-rescued-p1-d-2"]


def test_a_restored_heading_that_skips_a_level_gets_its_repair(tmp_path, structure_repair):
    heading = _row("d-2", "heading", "Background", LOWER, 2)
    heading["hierarchy_level"] = 3
    manifest = _single_rescue(tmp_path, heading)

    assert _rescue(manifest).success

    [obligation] = [item for item in _new_obligations(manifest) if item.kind == "repair-heading-hierarchy"]
    assert obligation.kind == "repair-heading-hierarchy"
    assert obligation.target_ids == ["element-rescued-p1-d-2"]


def test_an_obligation_an_enrichment_removed_does_not_come_back(tmp_path):
    """A picture with no describe-image obligation keeps having none."""
    picture = _el("d-9", "picture", "", MIDDLE, 2, page=2)
    manifest = _single_rescue(
        tmp_path, _row("d-2", "paragraph", LOST, LOWER, 2), extra=[picture]
    )

    assert _rescue(manifest).success

    [goal] = _new_obligations(manifest)
    assert goal.kind == "normalize-text"
    assert goal.target_ids == ["element-rescued-p1-d-2"]


def test_an_existing_obligation_and_its_attempts_are_kept(tmp_path, structure_repair):
    """The derivation finds the gap again; the live obligation is not replaced."""
    gap = _adopted("m-h", "heading", "Results", BOTTOM, 2)
    gap.hierarchy_level = 3
    existing = Obligation(
        id="obligation-repair-heading-m-h",
        kind="repair-heading-hierarchy",
        target_ids=["m-h"],
        admissible_methods=["deterministic-heading-repair", "human-review"],
        method_costs={"deterministic-heading-repair": 5, "human-review": 100},
        rationale="gap",
        status="pending",
        attempts=[ObligationAttempt(
            method="deterministic-heading-repair", status="failed",
            started_at=NOW, completed_at=NOW, message="kept",
        )],
    )
    manifest = _single_rescue(
        tmp_path,
        _row("d-2", "paragraph", LOST, LOWER, 2),
        extra=[gap],
        obligations=[existing],
    )

    assert _rescue(manifest).success

    same = [item for item in manifest.obligations if item.kind == "repair-heading-hierarchy"]
    assert same == [existing]
    assert same[0].attempts[0].message == "kept"
