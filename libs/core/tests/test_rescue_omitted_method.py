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
from pddl_support import build_orchestrator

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
from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS
from acessilia_core.pipeline.handlers.rescue import (
    _handle_rescue_omitted_method,
    _primary_elements,
)
from acessilia_core.pipeline.judge import _candidate_texts, _judge_candidates
from acessilia_core.pipeline.obligations import NON_CRITICAL_OBLIGATION_KINDS
from acessilia_core.pipeline.secondary import _load_secondary_extraction
from acessilia_core.planning.planner_agent import PlannerAgent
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


def _invalid_primary_row(element_id, order, page=1):
    row = _row(element_id, "paragraph", LOST, LOWER, order, page=page)
    row["page_number"] = "not-a-page"
    return row


def _assert_unreadable_result(manifest, result, before, fusion_compare):
    assert result.success is False
    assert result.validated is False
    assert "unreadable" in (result.message or "").lower()
    assert manifest.model_dump() == before
    assert fusion_compare.requests == []
    assert all(LOST not in (element.text or "") for element in manifest.elements)
    assert result.artifacts
    payloads = [json.loads(Path(artifact.path).read_text()) for artifact in result.artifacts]
    detail = next(payload["detail"] for payload in payloads if "detail" in payload)
    assert detail["count"] >= 1
    assert detail["pages"]
    assert len(detail["invalid_rows"]) == detail["count"]
    assert all({"page", "index", "id"} <= row.keys() for row in detail["invalid_rows"])


def test_invalid_primary_row_is_reported_without_rescue(tmp_path, fusion_compare):
    manifest = _hierarchy_manifest(tmp_path, [_invalid_primary_row("d-bad", 1)])
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)


def test_secondary_keeps_raw_rows_and_filters_them_for_consumers(tmp_path):
    bad = _invalid_primary_row("d-bad", 1)
    valid_late = _row("d-late", "paragraph", "Late", LOWER, 9)
    valid_early = _row("d-early", "paragraph", "Early", TOP, 2)
    manifest = _manifest(
        tmp_path,
        [_adopted("m-1", "paragraph", "Existing text", MIDDLE, 1)],
        replaced={1: [bad, valid_late, "malformed", valid_early]},
    )
    secondary, problem = _load_secondary_extraction(manifest)

    assert problem == ""
    assert secondary is not None
    assert secondary.raw_replaced_primary[1] == [bad, valid_late, "malformed", valid_early]
    # The historical consumer view filters non-dictionaries, then orders all
    # dictionaries. Model-invalid dictionaries are diagnosed by rescue itself.
    assert [row["id"] for row in secondary.replaced_primary[1]] == [
        "d-bad", "d-early", "d-late",
    ]


@pytest.mark.parametrize(
    ("ordered_rows", "expected_ids", "expected_candidate"),
    [
        (
            [("d-2", "2", "Second block"), ("d-1", "1", "First block")],
            ["d-1", "d-2"],
            "First block\n\nSecond block",
        ),
        (
            [
                ("d-10", "10", "Tenth block"),
                ("d-2", "2", "Second block"),
                ("d-1", "1", "First block"),
            ],
            ["d-1", "d-2", "d-10"],
            "First block\n\nSecond block\n\nTenth block",
        ),
        (
            [
                ("d-2-int", 2, "Second integer block"),
                ("d-10-string", "10", "Tenth string block"),
                ("d-1-int", 1, "First integer block"),
                ("d-2-string", "2", "Second string block"),
            ],
            ["d-1-int", "d-2-int", "d-2-string", "d-10-string"],
            "First integer block\n\nSecond integer block\n\n"
            "Second string block\n\nTenth string block",
        ),
    ],
    ids=["textual-two-one", "textual-ten-two-one", "mixed-integer-and-text"],
)
def test_numeric_reading_order_strings_reach_vlm_in_numeric_order(
    tmp_path, ordered_rows, expected_ids, expected_candidate
):
    rows = [
        _row(element_id, "paragraph", text, MIDDLE, order)
        for element_id, order, text in ordered_rows
    ]
    manifest = _manifest(
        tmp_path,
        [_adopted("m-1", "paragraph", "Adopted secondary text", MIDDLE, 1)],
        replaced={1: rows},
    )
    secondary, problem = _load_secondary_extraction(manifest)

    assert problem == ""
    assert secondary is not None
    candidates = _judge_candidates(manifest, secondary, 1)
    assert candidates is not None
    _, _, other_blocks = candidates
    _, candidate_text = _candidate_texts(manifest.elements, other_blocks)

    assert [row["id"] for row in other_blocks] == expected_ids
    assert candidate_text == expected_candidate


def test_rescue_diagnostics_keep_source_indices_after_valid_rows_are_sorted(tmp_path, fusion_compare):
    # The artifact keeps source order; valid donor extraction sorts by reading
    # order. The diagnostic index must still point at the original raw row.
    rows = [
        _row("d-late", "paragraph", "Later block", LOWER, "8"),
        _row("d-bad-first", "paragraph", LOST, MIDDLE, "bad"),
        _row("d-early", "paragraph", "Earlier block", TOP, "2"),
        _row("d-bad-second", "paragraph", LOST, BOTTOM, None),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)
    detail = json.loads(Path(result.artifacts[0].path).read_text())["detail"]
    assert [row["index"] for row in detail["invalid_rows"]] == [1, 3]
    assert [row["id"] for row in detail["invalid_rows"]] == [
        "d-bad-first", "d-bad-second",
    ]
    secondary, problem = _load_secondary_extraction(manifest)
    assert problem == ""
    assert secondary is not None
    assert secondary.raw_replaced_primary[1] == rows
    assert [row["id"] for row in secondary.replaced_primary[1]] == [
        "d-early", "d-late", "d-bad-first", "d-bad-second",
    ]


def test_malformed_reading_order_is_diagnosed_before_toolbox_comparison(
    tmp_path, fusion_compare
):
    rows = [
        _row("d-valid", "paragraph", "Valid donor", TOP, 1),
        _row("d-bad-order", "paragraph", LOST, LOWER, 2),
    ]
    rows[1]["reading_order"] = "bad"
    manifest = _hierarchy_manifest(tmp_path, rows)
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)
    detail = json.loads(Path(result.artifacts[0].path).read_text())["detail"]
    assert detail["invalid_rows"] == [{
        "page": 1,
        "index": 1,
        "id": "d-bad-order",
        "reason": "int_parsing",
    }]


def test_valid_primary_elements_are_sorted_by_reading_order():
    rows = [
        _row("d-late", "paragraph", "Later", LOWER, 8),
        _row("d-early", "paragraph", "Earlier", TOP, 2),
    ]

    elements, diagnostics = _primary_elements(rows, 1)

    assert diagnostics == []
    assert [element.id for element in elements] == ["d-early", "d-late"]


@pytest.mark.parametrize("invalid_page_number", [0, False, "", []])
def test_invalid_falsey_page_numbers_are_diagnosed(
    tmp_path, fusion_compare, invalid_page_number
):
    row = _row("d-bad-page", "paragraph", LOST, LOWER, 1)
    row["page_number"] = invalid_page_number
    manifest = _hierarchy_manifest(tmp_path, [row])
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)
    detail = json.loads(Path(result.artifacts[0].path).read_text())["detail"]
    assert detail["count"] == 1
    assert detail["invalid_rows"][0]["index"] == 0
    assert detail["invalid_rows"][0]["id"] == "d-bad-page"


@pytest.mark.parametrize("page_number", ["missing", None])
def test_absent_or_null_page_number_uses_the_container_page(page_number):
    row = _row("d-fallback", "paragraph", "Fallback donor", LOWER, 1)
    if page_number == "missing":
        row.pop("page_number")
    else:
        row["page_number"] = None

    elements, diagnostics = _primary_elements([row], 3)

    assert diagnostics == []
    assert len(elements) == 1
    assert elements[0].page_number == 3


def test_unreadable_recovery_escalates_to_human_review_in_executor_flow(tmp_path):
    manifest = _hierarchy_manifest(tmp_path, [_invalid_primary_row("d-bad", 1)])
    _, plan = PlannerAgent().plan(manifest, selected_roots=["o-1"])
    executor = build_orchestrator(max_replans=0).executor

    failed_manifest, first_report = executor.execute(plan, manifest)
    assert first_report.status == "replan-required"
    assert [attempt.method for attempt in failed_manifest.obligations[0].attempts] == [
        "rescue-omitted",
    ]

    # The executor runs the supplied plan only. The orchestrator's replan loop
    # builds another plan after this report; model that same boundary here.
    _, review_plan = PlannerAgent().plan(failed_manifest, selected_roots=["o-1"])
    updated, report = executor.execute(review_plan, failed_manifest)

    obligation = next(item for item in updated.obligations if item.id == "o-1")
    assert [attempt.method for attempt in obligation.attempts] == [
        "rescue-omitted", "human-review",
    ]
    assert obligation.status == "failed"
    assert report.status == "failed"


def test_all_invalid_primary_rows_are_not_reported_as_nothing_to_rescue(tmp_path, fusion_compare):
    manifest = _hierarchy_manifest(tmp_path, [
        _invalid_primary_row("d-bad-1", 1), _invalid_primary_row("d-bad-2", 2),
    ])
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)
    assert "already carry" not in (result.message or "")


def test_mixed_primary_rows_report_original_indices_and_recoverable_ids(tmp_path, fusion_compare):
    rows = [_row("d-valid", "paragraph", LOST, LOWER, 1),
            _invalid_primary_row("d-bad", 2)]
    manifest = _hierarchy_manifest(tmp_path, rows)
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)
    detail = json.loads(Path(result.artifacts[0].path).read_text())["detail"]
    assert len(detail["invalid_rows"]) == 1
    assert {key: detail["invalid_rows"][0][key] for key in ("page", "index", "id")} == {
        "page": 1, "index": 1, "id": "d-bad",
    }


def test_non_dictionary_replaced_primary_row_is_reported(tmp_path, fusion_compare):
    manifest = _hierarchy_manifest(tmp_path, ["unreadable-row", _row("d-valid", "paragraph", LOST, LOWER, 2)])
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)
    detail = json.loads(Path(result.artifacts[0].path).read_text())["detail"]
    assert detail["invalid_rows"][0]["index"] == 0
    assert detail["invalid_rows"][0]["id"] is None


def test_invalid_row_on_any_page_keeps_all_pages_unchanged(tmp_path, fusion_compare):
    elements = [_adopted("m-1", "paragraph", "Existing page one.", MIDDLE, 1),
                _adopted("m-2", "paragraph", "Existing page two.", MIDDLE, 2, page=2)]
    manifest = _manifest(tmp_path, elements, replaced={
        1: [_row("d-1", "paragraph", LOST, LOWER, 1)],
        2: [_invalid_primary_row("d-bad-p2", 1, page=2)],
    }, targets=["m-1", "m-2"])
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)


@pytest.mark.parametrize("invalid_id", [["text"], {"value": "text"}, "x" * 129, "bad id"])
def test_diagnostic_omits_ambiguous_or_excessive_ids(tmp_path, fusion_compare, invalid_id):
    row = _invalid_primary_row("d-bad", 1)
    row["id"] = invalid_id
    manifest = _hierarchy_manifest(tmp_path, [row])

    result = _rescue(manifest)

    detail = json.loads(Path(result.artifacts[0].path).read_text())["detail"]
    assert fusion_compare.requests == []
    assert detail["invalid_rows"][0]["page"] == 1
    assert detail["invalid_rows"][0]["index"] == 0
    assert detail["invalid_rows"][0]["id"] is None


def test_invalid_row_diagnostics_are_localized_in_english_and_portuguese(
    tmp_path, fusion_compare
):
    manifest = _hierarchy_manifest(tmp_path, [_invalid_primary_row("d-bad", 1)])
    english = _rescue(manifest)
    token = set_request_locale("pt_BR")
    try:
        portuguese = _rescue(manifest)
    finally:
        reset_request_locale(token)

    assert "unreadable" in english.message.lower()
    assert "ilegível" in portuguese.message.lower()
    assert fusion_compare.requests == []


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
