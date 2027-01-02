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
from acessilia_core.pipeline.fusion_compare_answers import RescueInsertion
from acessilia_core.pipeline.fusion_compare_wire import MAX_ELEMENT_ID_LENGTH
from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS
from acessilia_core.pipeline.handlers.rescue import (
    _build_rescued_element,
    _handle_rescue_omitted_method,
    _planned_rescues,
    _primary_elements,
    _renumber,
    _splice_rescued_elements,
)
from acessilia_core.pipeline.judge import _candidate_texts, _judge_candidates
from acessilia_core.pipeline.obligations import NON_CRITICAL_OBLIGATION_KINDS
from acessilia_core.pipeline.secondary import _load_secondary_extraction
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient
from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid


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


def test_diagnostic_artifact_write_failure_keeps_unreadable_result(
    tmp_path, fusion_compare, monkeypatch
):
    manifest = _hierarchy_manifest(tmp_path, [_invalid_primary_row("d-bad", 1)])
    before = manifest.model_dump()

    def fail_write(*args, **kwargs):
        raise OSError("disk unavailable")

    monkeypatch.setattr(
        "acessilia_core.pipeline.handlers.rescue.write_atomic_artifact", fail_write
    )
    result = _rescue(manifest)

    assert result.success is False
    assert result.validated is False
    assert "unreadable" in (result.message or "").lower()
    assert result.artifacts == []
    assert manifest.model_dump() == before
    assert fusion_compare.requests == []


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


def test_rescue_with_hierarchy_is_idempotent(tmp_path):
    rows = [
        _row("d-parent", "list_item", "Parent item", LOWER, 1),
        _row("d-child", "list_item", "Child item", BOTTOM, 2,
             parent_id="d-parent", parent_ref="#/texts/parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 3),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    first = _rescue(manifest)
    after_first = {
        "elements": [
            (
                item.id,
                item.parent_id,
                item.parent_ref,
                item.metadata.get("original_parent_ref"),
            )
            for item in manifest.elements
        ],
        "obligations": [item.model_dump() for item in manifest.obligations],
    }
    second = _rescue(manifest)

    assert first.success and second.success
    assert "already carry the primary provider's text" in second.message
    assert {
        "elements": [
            (
                item.id,
                item.parent_id,
                item.parent_ref,
                item.metadata.get("original_parent_ref"),
            )
            for item in manifest.elements
        ],
        "obligations": [item.model_dump() for item in manifest.obligations],
    } == after_first
    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-child"].parent_id == rescued["d-parent"].id
    assert rescued["d-child"].parent_ref == "#/texts/parent"
    validate_delivered_manifest(manifest)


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


def test_evidence_write_failure_leaves_manifest_unchanged_and_retry_rescues(
    tmp_path, monkeypatch
):
    """Persisting comparison evidence must precede committing the splice."""
    from unittest.mock import Mock

    from acessilia_core.pipeline import fusion_compare_evidence

    manifest = _routed_page(tmp_path)
    before = manifest.model_dump()
    config = core_config(document={"legacy_unicode_repair": "off"})
    ports = RunPorts.none()
    records = Mock()
    object.__setattr__(ports, "capability_records", records)
    with monkeypatch.context() as patch:
        patch.setattr(
            fusion_compare_evidence, "write_atomic_artifact",
            Mock(side_effect=OSError("injected evidence write failure")),
        )
        with pytest.raises(OSError, match="injected evidence write failure"):
            _handle_rescue_omitted_method(manifest, "o-1", config=config, ports=ports)
    assert manifest.model_dump() == before
    records.record.assert_not_called()

    result = _handle_rescue_omitted_method(manifest, "o-1", config=config, ports=ports)

    assert result.success, result.message
    assert _texts(manifest).count(LOST) == 1
    records.record.assert_called_once()
    decision = records.record.call_args.args[0]
    assert (decision["applied"], decision["reason"]) == ("adopted", "restored")
    validate_delivered_manifest(manifest)


def test_executor_records_the_successful_rescue_on_the_live_obligation(tmp_path):
    manifest = _routed_page(tmp_path)
    _, plan = PlannerAgent().plan(manifest, selected_roots=["o-1"])

    updated, _ = build_orchestrator(max_replans=0).executor.execute(plan, manifest)

    obligation = next(item for item in updated.obligations if item.id == "o-1")
    assert obligation.status == "satisfied"
    [attempt] = obligation.attempts
    assert attempt.status == "succeeded"
    assert attempt.method == "rescue-omitted"
    assert _texts(updated).count(LOST) == 1


def test_invalid_answer_on_one_page_does_not_partially_apply_other_page_hierarchy(
    tmp_path, fusion_compare
):
    page_one = [
        _row("d-p1-parent", "list_item", "Page one parent", LOWER, 1, page=1),
        _row("d-p1-child", "list_item", "Page one child", BOTTOM, 2, page=1,
             parent_id="d-p1-parent"),
        _row("d-p1-existing", "paragraph", "Page one body.", MIDDLE, 3, page=1),
    ]
    page_two = [
        _row("d-p2-parent", "list_item", "Page two parent", LOWER, 1, page=2),
        _row("d-p2-child", "list_item", "Page two child", BOTTOM, 2, page=2,
             parent_id="d-p2-parent"),
        _row("d-p2-existing", "paragraph", "Page two body.", MIDDLE, 3, page=2),
    ]
    manifest = _hierarchy_manifest(
        tmp_path,
        page_one,
        pages={1: page_one, 2: page_two},
        elements=[
            _adopted("m-1", "paragraph", "Page one body.", MIDDLE, 1, page=1),
            _adopted("m-2", "paragraph", "Page two body.", MIDDLE, 2, page=2),
        ],
        targets=["m-1", "m-2"],
    )
    before = manifest.model_dump()

    def answer_page_one_and_break_page_two(document):
        request = fusion_compare.requests[-1]
        _select_rescue_sources(
            document,
            request,
            {1: {"d-p1-parent", "d-p1-child"}, 2: {"d-p2-parent", "d-p2-child"}},
        )
        page_two_answer = next(
            page for page in document["pages"] if page["page_number"] == 2
        )
        page_two_answer["insertions"][0]["secondary_source_index"] = 999

    fusion_compare.mutate = answer_page_one_and_break_page_two

    with pytest.raises(
        ToolboxProviderOutputInvalid, match="secondary_source_index outside page 2"
    ):
        _rescue(manifest)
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


def _select_rescue_sources(
    response, request, source_ids_by_page, *, after_primary_by_source=None
):
    """Rewrite the answer from donors actually sent on the wire.

    ``FusionCompareRecorder.mutate`` receives the response document. The paired
    request is supplied separately so source indexes and IDs always come from
    the exact secondary rows the Core sent.
    """
    request_pages = {
        page["page_number"]: page for page in request["pages"]
    }
    anchors = after_primary_by_source or {}
    for answer_page in response["pages"]:
        page_number = answer_page["page_number"]
        request_page = request_pages[page_number]
        selected_ids = source_ids_by_page.get(page_number, set())
        primary_ids = {element["id"] for element in request_page["primary_elements"]}
        insertions = []
        for index, donor in enumerate(request_page["secondary_elements"]):
            source_id = donor["id"]
            if source_id not in selected_ids:
                continue
            anchor = anchors.get(page_number, {}).get(source_id)
            assert anchor is None or anchor in primary_ids
            insertions.append(
                {
                    "after_primary_id": anchor,
                    "secondary_source_index": index,
                    "source_element_id": source_id,
                }
            )
        answer_page["insertions"] = insertions


def _add_unrouted_primary_rows(manifest, page_rows):
    """Record primary-provider identities outside the routed pages.

    ``replaced_primary_pages`` is the artifact's primary-provider evidence.
    ``document.document.elements`` belongs to the secondary provider and must
    not be used to establish a primary donor's identity.
    """
    artifact = next(
        item for item in manifest.artifacts if item.kind == SECONDARY_EXTRACTION_KIND
    )
    path = Path(artifact.path)
    record = json.loads(path.read_text(encoding="utf-8"))
    replaced = record.setdefault("replaced_primary_pages", {})
    replaced.update({str(page): rows for page, rows in page_rows.items()})
    content = json.dumps(record).encode("utf-8")
    path.write_bytes(content)
    artifact.sha256 = hashlib.sha256(content).hexdigest()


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
        _row("d-independent-parent", "list_item", "Independent parent", TOP, 4),
        _row("d-independent-child", "list_item", "Independent child", (40, 140, 560, 180), 5,
             parent_id="d-independent-parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 6),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)
    assert {
        "d-a", "d-b", "d-c", "d-independent-parent", "d-independent-child"
    } <= rescued.keys()
    by_id = {item.id: item for item in rescued.values()}
    assert rescued["d-a"].parent_id == rescued["d-b"].id
    assert rescued["d-b"].parent_id == rescued["d-c"].id
    assert rescued["d-c"].parent_id is None
    assert rescued["d-independent-child"].parent_id == rescued["d-independent-parent"].id
    for start in rescued.values():
        visited = set()
        node = start
        while node.parent_id in by_id:
            assert node.id not in visited
            visited.add(node.id)
            node = by_id[node.parent_id]
    validate_delivered_manifest(manifest)


def test_explicit_parent_ref_to_other_same_page_identity_blocks_selected_parent(
    tmp_path, fusion_compare
):
    rows = [
        _row("d-other", "list_item", "Other identity", TOP, 1,
             source_ref="#/texts/other"),
        _row("d-local", "list_item", "Selected local parent", LOWER, 2,
             source_ref="#/texts/local"),
        _row("d-child", "list_item", "Child with conflicting reference", BOTTOM, 3,
             parent_id="d-local", parent_ref="#/texts/other"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 4),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)
    fusion_compare.mutate = lambda document: _select_rescue_sources(
        document,
        fusion_compare.requests[-1],
        {1: {"d-local", "d-child"}},
    )

    result = _rescue(manifest)

    assert result.success, result.message
    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-local"].source_ref == "#/texts/local"
    assert rescued["d-child"].parent_id is None
    assert rescued["d-child"].parent_ref is None
    validate_delivered_manifest(manifest)


def test_ambiguous_ids_conflicting_reference_and_independent_hierarchy_coexist(
    tmp_path, fusion_compare
):
    invalid_duplicate = _row(
        "d-ambiguous-parent", "list_item", "Duplicate parent", FOOT, 2
    )
    rows = [
        _row("d-ambiguous-parent", "list_item", "Valid ambiguous parent", LOWER, 1),
        invalid_duplicate,
        _row("d-ambiguous-child", "list_item", "Child of ambiguous parent", BOTTOM, 3,
             parent_id="d-ambiguous-parent"),
        _row(
            "d-conflicting-parent", "list_item", "Conflicting local parent",
            (40, 740, 560, 750), 4, source_ref="#/texts/local-parent",
        ),
        _row("d-conflicting-child", "list_item", "Conflicting child", FOOT, 5,
             parent_id="d-conflicting-parent", parent_ref="#/texts/remote-parent"),
        _row("d-remote-parent", "list_item", "Remote identity", (40, 750, 560, 758), 6,
             source_ref="#/texts/remote-parent"),
        _row("d-independent-parent", "list_item", "Independent parent", TOP, 7,
             source_ref="#/texts/independent-parent"),
        _row("d-independent-child", "list_item", "Independent child", (40, 140, 560, 180), 8,
             parent_id="d-independent-parent", parent_ref="#/texts/independent-parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 9),
    ]
    manifest = _hierarchy_manifest(tmp_path, rows)

    def select_non_invalid_rows(document):
        request = fusion_compare.requests[-1]
        request_page = request["pages"][0]
        wanted = {
            "Valid ambiguous parent",
            "Child of ambiguous parent",
            "Conflicting local parent",
            "Conflicting child",
            "Independent parent",
            "Independent child",
        }
        document["pages"][0]["insertions"] = [
            {
                "after_primary_id": None,
                "secondary_source_index": index,
                "source_element_id": donor["id"],
            }
            for index, donor in enumerate(request_page["secondary_elements"])
            if donor["text"] in wanted
        ]

    fusion_compare.mutate = select_non_invalid_rows

    result = _rescue(manifest)

    assert result.success, result.message
    rescued = {
        item.text: item for item in manifest.elements
        if item.metadata.get("rescued_by") == "rescue-omitted"
    }
    assert rescued["Child of ambiguous parent"].parent_id is None
    assert rescued["Child of ambiguous parent"].parent_ref is None
    assert rescued["Conflicting child"].parent_id is None
    assert rescued["Conflicting child"].parent_ref is None
    assert rescued["Independent child"].parent_id == rescued["Independent parent"].id
    assert rescued["Independent child"].parent_ref == rescued["Independent parent"].source_ref
    assert len([item for item in manifest.elements if item.metadata.get("rescued_by")]) == 6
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


@pytest.mark.parametrize("duplicate_identity", ["parent", "child"])
@pytest.mark.parametrize("invalid_first", [False, True])
def test_invalid_duplicates_fail_before_hierarchy_reconstruction(
    tmp_path, fusion_compare, duplicate_identity, invalid_first
):
    invalid_id = "d-parent" if duplicate_identity == "parent" else "d-child"
    invalid = _row(invalid_id, "unsupported-type", "Invalid duplicate", FOOT, 1)
    rows = [
        _row("d-parent", "list_item", "Valid parent", LOWER, 1),
        _row("d-child", "list_item", "Valid child", BOTTOM, 2, parent_id="d-parent"),
        invalid,
        _row("d-independent-parent", "list_item", "Independent parent", LOWER, 10),
        _row("d-independent-child", "list_item", "Independent child", BOTTOM, 11,
             parent_id="d-independent-parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 12),
    ]
    if invalid_first:
        rows.remove(invalid)
        rows.insert(0, invalid)
    for order, row in enumerate(rows, start=1):
        row["reading_order"] = order
    invalid_index = rows.index(invalid)
    manifest = _hierarchy_manifest(tmp_path, rows)
    before = manifest.model_dump()

    result = _rescue(manifest)

    _assert_unreadable_result(manifest, result, before, fusion_compare)
    detail = json.loads(Path(result.artifacts[0].path).read_text())["detail"]
    assert detail["invalid_rows"][0]["index"] == invalid_index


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


@pytest.mark.parametrize(
    ("reference_case", "remote_location", "should_link"),
    [
        ("other-page", "routed-but-unselected", False),
        ("other-page", "outside-routed-pages", False),
        ("shared", "routed-but-unselected", False),
        ("local", "replaced-but-unselected", True),
        ("legacy", None, True),
    ],
)
def test_parent_identity_uses_page_and_parent_ref_evidence(
    tmp_path, fusion_compare, reference_case, remote_location, should_link
):
    local_ref = "#/pages/2/parent"
    remote_ref = (
        "#/pages/1/parent"
        if remote_location in {"routed-but-unselected", "replaced-but-unselected"}
        else "#/pages/3/parent"
    )
    child_ref = {
        "other-page": remote_ref,
        "shared": remote_ref,
        "local": local_ref,
        "legacy": "#/old/parent",
    }[reference_case]
    local_parent = _row(
        "d-parent", "list_item", "Local page two parent", LOWER, 1, page=2,
        source_ref=remote_ref if reference_case == "shared" else local_ref,
    )
    child = _row(
        "d-child", "list_item", "Page two child", BOTTOM, 2, page=2,
        parent_id="d-parent", parent_ref=child_ref,
    )
    existing_row = _row(
        "d-existing", "paragraph", "Existing page two body text.", MIDDLE, 3,
        page=2,
    )
    page_two_rows = [local_parent, child, existing_row]
    adopted = _adopted(
        "m-2", "paragraph", "Existing page two body text.", MIDDLE, 1, page=2
    )
    replaced = {2: page_two_rows}
    unrouted_primary_rows = {}
    if remote_location in {"routed-but-unselected", "replaced-but-unselected"}:
        replaced[1] = [
            _row("d-parent", "list_item", "Page one parent", LOWER, 1, page=1,
                 source_ref=remote_ref)
        ]
    elif remote_location == "outside-routed-pages":
        unrouted_primary_rows[3] = [
            _row(
                "d-parent", "list_item", "Page three parent", LOWER, 1, page=3,
                source_ref=remote_ref,
            )
        ]

    elements = [adopted]
    targets = ["m-2"]
    unrelated_secondary = None
    if remote_location == "routed-but-unselected":
        elements.insert(
            0,
            _adopted(
                "m-1", "paragraph", "Existing page one body text.", MIDDLE, 1,
                page=1,
            ),
        )
        targets.insert(0, "m-1")
    if reference_case == "local":
        unrelated_secondary = _adopted(
            "secondary-parent", "list_item", "Unrelated secondary parent", TOP,
            4, page=3, provider="mineru",
        ).model_copy(update={"source_ref": local_ref})
        elements.append(unrelated_secondary)
    manifest = _hierarchy_manifest(
        tmp_path, page_two_rows, pages=replaced, elements=elements, targets=targets
    )
    if unrouted_primary_rows:
        _add_unrouted_primary_rows(manifest, unrouted_primary_rows)

    def select_page_two_donors(document):
        request = fusion_compare.requests[-1]
        page_two = next(page for page in request["pages"] if page["page_number"] == 2)
        source_ids = {
            row["id"]
            for row in page_two["secondary_elements"]
            if row.get("text") in {"Local page two parent", "Page two child"}
        }
        _select_rescue_sources(document, request, {2: source_ids})

    fusion_compare.mutate = select_page_two_donors

    result = _rescue(manifest)

    assert result.success, result.message
    if remote_location == "replaced-but-unselected":
        remote_parent = replaced[1][0]
        assert remote_parent["id"] == local_parent["id"]
        assert remote_parent["source_ref"] != local_parent["source_ref"]
    if unrelated_secondary is not None:
        assert unrelated_secondary.metadata["provider"] == "mineru"
        assert unrelated_secondary.source_ref == local_ref
    if reference_case == "shared":
        assert replaced[1][0]["id"] == local_parent["id"]
        assert replaced[1][0]["source_ref"] == local_parent["source_ref"] == child_ref
    if remote_location == "routed-but-unselected":
        assert any(
            page["page_number"] == 1
            for request in fusion_compare.requests
            for page in request["pages"]
        )
        assert not any(
            element.text == "Page one parent"
            and element.metadata.get("rescued_by") == "rescue-omitted"
            for element in manifest.elements
        )
    rescued = _rescued_by_source_id(manifest)
    rescued_parent = rescued["d-parent"]
    rescued_child = rescued["d-child"]
    if should_link:
        assert rescued_child.parent_id == rescued_parent.id
        if reference_case == "legacy":
            assert rescued_child.parent_ref == local_ref
            assert rescued_child.metadata["original_parent_ref"] == "#/old/parent"
        else:
            assert rescued_child.parent_ref == local_ref
    else:
        assert rescued_child.parent_id is None
        assert rescued_child.parent_ref is None
    assert rescued_parent.id != rescued_child.id
    assert len({element.id for element in manifest.elements}) == len(manifest.elements)
    assert [element.reading_order for element in manifest.elements] == list(
        range(1, len(manifest.elements) + 1)
    )
    for page in manifest.pages:
        assert page.element_ids == [
            element.id
            for element in manifest.elements
            if element.page_number == page.page_number
        ]
    expected_ids = [
        rescued_parent.id,
        rescued_child.id,
        "m-2",
    ]
    if remote_location == "routed-but-unselected":
        expected_ids.insert(0, "m-1")
    if unrelated_secondary is not None:
        expected_ids.append(unrelated_secondary.id)
    assert [element.id for element in manifest.elements] == expected_ids
    validate_delivered_manifest(manifest)


@pytest.mark.parametrize(
    "explicit_primary_provider", [True, False],
    ids=["provider-tagged", "routing-provenance"],
)
def test_retained_primary_page_parent_ref_blocks_local_rescue_link(
    tmp_path, fusion_compare, explicit_primary_provider
):
    """A kept primary page can prove that a page-local donor ID is remote."""
    remote_ref = "#/pages/1/parent"
    local_parent = _row(
        "d-parent", "list_item", "Local page two parent", LOWER, 1, page=2,
        source_ref="#/pages/2/parent",
    )
    child = _row(
        "d-child", "list_item", "Page two child", BOTTOM, 2, page=2,
        parent_id="d-parent", parent_ref=remote_ref,
    )
    existing_row = _row(
        "d-existing", "paragraph", "Existing page two body text.", MIDDLE, 3,
        page=2,
    )
    rows = [local_parent, child, existing_row]
    if explicit_primary_provider:
        retained_parent = _adopted(
            "d-parent", "list_item", "Primary page one parent", LOWER, 1,
            page=1, provider="docling",
        ).model_copy(update={"source_ref": remote_ref})
    else:
        retained_parent = _el(
            "d-parent", "list_item", "Primary page one parent", LOWER, 1, page=1
        ).model_copy(update={"source_ref": remote_ref})
        assert "provider" not in retained_parent.metadata
    adopted = _adopted(
        "m-2", "paragraph", "Existing page two body text.", MIDDLE, 1, page=2
    )
    manifest = _hierarchy_manifest(
        tmp_path,
        rows,
        pages={2: rows},
        elements=[retained_parent, adopted],
        targets=["m-2"],
    )

    def select_page_two_donors(document):
        request = fusion_compare.requests[-1]
        page_two = next(page for page in request["pages"] if page["page_number"] == 2)
        source_ids = {
            row["id"]
            for row in page_two["secondary_elements"]
            if row.get("text") in {"Local page two parent", "Page two child"}
        }
        _select_rescue_sources(document, request, {2: source_ids})

    fusion_compare.mutate = select_page_two_donors

    result = _rescue(manifest)

    assert result.success, result.message
    rescued = _rescued_by_source_id(manifest)
    assert rescued["d-parent"].text == "Local page two parent"
    assert rescued["d-child"].parent_id is None
    assert rescued["d-child"].parent_ref is None
    assert any(
        element.id == "d-parent" and element.source_ref == remote_ref
        for element in manifest.elements
    )
    assert {element.id for element in manifest.elements} >= {
        "d-parent", rescued["d-parent"].id, rescued["d-child"].id, "m-2"
    }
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


def test_rescued_parent_ref_does_not_replace_existing_original_ref(tmp_path):
    rows = [
        _row("d-parent", "list_item", "Parent item", LOWER, 1, source_ref="#/texts/1"),
        _row("d-child", "list_item", "Child item", BOTTOM, 2, parent_id="d-parent",
             parent_ref="#/old/parent"),
        _row("d-existing", "paragraph", "Existing body text.", MIDDLE, 3),
    ]
    rows[1]["metadata"] = {"original_parent_ref": "#/earlier/original"}
    manifest = _hierarchy_manifest(tmp_path, rows)

    assert _rescue(manifest).success

    rescued = _rescued_by_source_id(manifest)["d-child"]
    assert rescued.parent_ref == "#/texts/1"
    assert rescued.metadata["original_parent_ref"] == "#/earlier/original"
    validate_delivered_manifest(manifest)


def test_long_rescued_ids_are_bounded_stable_and_collision_safe():
    source_id = "d" * 256
    donor = ManifestElement(
        id=source_id, type="paragraph", raw_label="paragraph", reading_order=1,
        hierarchy_level=1, text="Recovered paragraph.", page_number=1,
    )
    first = _build_rescued_element(
        donor, page=1, existing_ids=set(), provider="docling"
    )
    repeated = _build_rescued_element(
        donor, page=1, existing_ids=set(), provider="docling"
    )
    collision = _build_rescued_element(
        donor, page=1, existing_ids={first.id}, provider="docling"
    )

    assert len(first.id) <= MAX_ELEMENT_ID_LENGTH
    assert first.id == repeated.id
    assert len(collision.id) <= MAX_ELEMENT_ID_LENGTH
    assert collision.id != first.id
    assert collision.id.endswith("-2")


def test_256_character_rescue_id_survives_second_comparison_without_duplicate(
    tmp_path, fusion_compare
):
    source_id = "d" * 256
    manifest = _hierarchy_manifest(
        tmp_path, [_row(source_id, "paragraph", LOST, LOWER, 1)]
    )

    def select_only_unrepresented_donor(response):
        request = fusion_compare.requests[-1]
        primary_texts = {
            element["text"]
            for page in request["pages"]
            for element in page["primary_elements"]
        }
        selected = set() if LOST in primary_texts else {source_id}
        _select_rescue_sources(response, request, {1: selected})

    fusion_compare.mutate = select_only_unrepresented_donor
    first_result = _rescue(manifest)
    second_result = _rescue(manifest)

    assert first_result.success, first_result.message
    assert second_result.success, second_result.message
    assert len(fusion_compare.requests) == 2
    second_primary = fusion_compare.requests[1]["pages"][0]["primary_elements"]
    rescued_ids = [
        element["id"] for element in second_primary if element["text"] == LOST
    ]
    assert len(rescued_ids) == 1
    assert len(rescued_ids[0]) <= MAX_ELEMENT_ID_LENGTH
    assert _texts(manifest).count(LOST) == 1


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
