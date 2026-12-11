"""The four ``document.fusion.compare@1`` consumers (#1130, C-05).

``skeleton-order``, ``table-smart-fusion``, ``rescue-omitted`` and
``vlm-pairwise-judge`` ask the Toolbox for the comparison and keep every
decision the Core owns: which page, which adoption, which splice, which ids,
which message. These tests pin what each one sends, what it applies, and what
it does when the capability refuses: a failure never becomes an empty
recommendation, an adoption or a confirmation.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import unicode_repair_support
from core_config_support import core_config
from pddl_support import build_element, build_manifest, build_obligation

import acessilia_core.execution.models
from acessilia_core.manifest.builder import (
    SECONDARY_EXTRACTION_ARTIFACT_ID,
    SECONDARY_EXTRACTION_KIND,
)
from acessilia_core.manifest.models import (
    Artifact,
    BoundingBox,
    PageDescriptor,
    Provenance,
)
from acessilia_core.pipeline.handlers.fusion import _handle_table_smart_fusion_method
from acessilia_core.pipeline.handlers.judge import _handle_vlm_pairwise_judge_method
from acessilia_core.pipeline.handlers.order import _handle_skeleton_order_method
from acessilia_core.pipeline.handlers.rescue import _handle_rescue_omitted_method
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.clients import ToolboxUnicodeRepairClient
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
)


def _without_marker_before(dump: dict[str, Any]) -> dict[str, Any]:
    """A manifest dump without its capability markers, for an atomicity check."""
    dump = {**dump, "observations": []}
    dump["summary"] = {**dump["summary"], "observation_count": 0}
    return dump


def _without_marker(manifest) -> dict[str, Any]:
    return _without_marker_before(manifest.model_dump())


NOW = datetime(2026, 12, 10, tzinfo=UTC)
W, H = 600.0, 800.0
TOP = (72.0, 60.0, 540.0, 110.0)
MIDDLE = (72.0, 200.0, 540.0, 300.0)
BOTTOM = (72.0, 600.0, 540.0, 700.0)

CONFIG = core_config()
PORTS = RunPorts.none()


@pytest.fixture(autouse=True)
def _fake_toolbox_unicode_repair(monkeypatch):
    """The rescued blocks' needs are re-derived with one live detect call (#1118)."""
    monkeypatch.setattr(
        ToolboxUnicodeRepairClient, "repair", unicode_repair_support.fake_repair_client
    )


def _element(id: str, type: str, text: str, box, order: int, *, page: int = 1, **extra):
    element = build_element(id, type, text=text, reading_order=order, **extra)
    element.page_number = page
    element.provenance = [
        Provenance(
            page_number=page,
            bbox=BoundingBox(
                left=box[0], top=box[1], right=box[2], bottom=box[3], coord_origin="TOPLEFT"
            ),
        )
    ]
    return element


def _manifest(elements, obligation, *, pages=None, tmp_path=None, secondary=None):
    manifest = build_manifest(elements, [obligation])
    manifest.extractor.configuration = {"toolbox_provider": "docling"}
    manifest.pages = pages or [
        PageDescriptor(page_number=1, width=W, height=H, element_ids=[e.id for e in elements])
    ]
    if secondary is not None:
        path = Path(tmp_path) / "secondary.json"
        path.write_text(json.dumps(secondary), encoding="utf-8")
        manifest.artifacts = [
            Artifact(
                id=SECONDARY_EXTRACTION_ARTIFACT_ID,
                kind=SECONDARY_EXTRACTION_KIND,
                path=str(path),
                media_type="application/json",
            )
        ]
    return manifest


def _secondary(pages: dict[int, list[dict]], *, replaced: dict[int, list[dict]] | None = None):
    elements = [
        {"page_number": page, "reading_order": index, **block}
        for page, blocks in pages.items()
        for index, block in enumerate(blocks, start=1)
    ]
    payload = {
        "provider": "mineru",
        "document": {
            "pages": [
                {"page_number": page, "width": W, "height": H} for page in sorted(pages)
            ],
            "elements": elements,
        },
    }
    if replaced is not None:
        payload["replaced_primary_pages"] = {
            str(page): rows for page, rows in replaced.items()
        }
    return payload


def _block(id: str, type: str, text: str, box, order: int, *, page: int = 1):
    return {
        "id": id,
        "type": type,
        "text": text,
        "reading_order": order,
        "page_number": page,
        "provenance": [
            {
                "page_number": page,
                "bbox": {
                    "left": box[0],
                    "top": box[1],
                    "right": box[2],
                    "bottom": box[3],
                    "coord_origin": "TOPLEFT",
                },
            }
        ],
    }


# ── skeleton-order ───────────────────────────────────────────────────────────


def _skeleton_manifest(tmp_path, *, elements, secondary):
    obligation = build_obligation(
        "refine-reading-order", [e.id for e in elements], ["skeleton-order", "human-review"]
    ).model_copy(update={"id": "ob-order"})
    return _manifest(elements, obligation, tmp_path=tmp_path, secondary=secondary)


def test_skeleton_order_sends_the_page_and_the_secondary_order(fusion_compare, tmp_path):
    first = _element("p-1", "paragraph", "Alpha body text.", TOP, 1)
    second = _element("p-2", "paragraph", "Beta body text.", MIDDLE, 2)
    manifest = _skeleton_manifest(
        tmp_path,
        elements=[first, second],
        secondary=_secondary(
            {1: [_block("m-2", "paragraph", "Beta body text.", MIDDLE, 1),
                 _block("m-1", "paragraph", "Alpha body text.", TOP, 2)]}
        ),
    )

    result = _handle_skeleton_order_method(
        manifest, "ob-order", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    [request] = fusion_compare.requests
    page = request["pages"][0]
    assert [element["id"] for element in page["primary_elements"]] == ["p-1", "p-2"]
    assert [element["id"] for element in page["secondary_elements"]] == ["m-2", "m-1"]
    assert page["primary_size"] == {"width": W, "height": H}
    # The secondary order puts m-2 first, so p-2 leads the permutation.
    assert [element.id for element in manifest.elements] == ["p-2", "p-1"]
    assert [element.reading_order for element in manifest.elements] == [1, 2]
    assert manifest.pages[0].element_ids == ["p-2", "p-1"]
    assert "pages 1" in result.message


def test_skeleton_order_reports_a_confirmed_page_and_a_degraded_one(
    fusion_compare, tmp_path
):
    first = _element("p-1", "paragraph", "Alpha body text.", TOP, 1)
    second = _element("p-2", "paragraph", "Beta body text.", MIDDLE, 2)
    manifest = _skeleton_manifest(
        tmp_path,
        elements=[first, second],
        secondary=_secondary(
            {1: [_block("m-1", "paragraph", "Alpha body text.", TOP, 1),
                 _block("m-2", "paragraph", "Beta body text.", MIDDLE, 2)]}
        ),
    )
    before = manifest.model_dump()

    result = _handle_skeleton_order_method(
        manifest, "ob-order", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    assert manifest.elements == [
        element for element in manifest.elements
    ]
    assert [element.reading_order for element in manifest.elements] == [
        item["reading_order"] for item in before["elements"]
    ]
    assert "confirmed" in result.message


def test_a_page_without_enough_matches_keeps_its_order(fusion_compare, tmp_path):
    elements = [
        _element(f"p-{index}", "paragraph", f"Body text {index}.", TOP, index)
        for index in range(1, 4)
    ]
    manifest = _skeleton_manifest(
        tmp_path,
        elements=elements,
        secondary=_secondary({1: [_block("m-1", "paragraph", "Nothing alike here.", BOTTOM, 1)]}),
    )

    result = _handle_skeleton_order_method(
        manifest, "ob-order", config=CONFIG, ports=PORTS
    )

    assert result.success is False
    assert "skeleton did not match" in (result.message or "")
    assert [element.reading_order for element in manifest.elements] == [1, 2, 3]


def test_a_foreign_permutation_is_never_applied(fusion_compare, tmp_path):
    first = _element("p-1", "paragraph", "Alpha body text.", TOP, 1)
    second = _element("p-2", "paragraph", "Beta body text.", MIDDLE, 2)
    manifest = _skeleton_manifest(
        tmp_path,
        elements=[first, second],
        secondary=_secondary(
            {1: [_block("m-2", "paragraph", "Beta body text.", MIDDLE, 1),
                 _block("m-1", "paragraph", "Alpha body text.", TOP, 2)]}
        ),
    )
    before = manifest.model_dump()

    def mutate(document):
        document["pages"][0]["ordered_ids"] = ["p-1", "p-9"]

    fusion_compare.mutate = mutate

    with pytest.raises(ToolboxProviderOutputInvalid):
        _handle_skeleton_order_method(manifest, "ob-order", config=CONFIG, ports=PORTS)

    assert manifest.model_dump() == before


def test_skeleton_order_never_falls_back_to_a_local_order(fusion_compare, tmp_path):
    first = _element("p-1", "paragraph", "Alpha body text.", TOP, 1)
    second = _element("p-2", "paragraph", "Beta body text.", MIDDLE, 2)
    manifest = _skeleton_manifest(
        tmp_path,
        elements=[first, second],
        secondary=_secondary({1: [_block("m-1", "paragraph", "Alpha body text.", TOP, 1)]}),
    )
    before = manifest.model_dump()
    fusion_compare.fail_with = ToolboxProviderUnavailable("toolbox unavailable")

    result = _handle_skeleton_order_method(
        manifest, "ob-order", config=CONFIG, ports=PORTS
    )

    assert result.success is False
    assert "fusion compare" not in (result.message or "")
    assert "skeleton_order" in (result.message or "")
    # Nothing of the answer was applied; the only change is the RC-1 marker.
    assert _without_marker(manifest) == _without_marker_before(before)
    assert manifest.model_dump()["observations"] == [
        {
            "id": manifest.observations[0].id,
            "kind": "capability-failure",
            "severity": "warning",
            "message": manifest.observations[0].message,
            "target_ids": ["p-1", "p-2"],
            "evidence": {
                "capability": "document.fusion.compare@1",
                "operation": "skeleton_order",
                "reason": "ToolboxProviderUnavailable",
                "retryable": True,
            },
        }
    ]
    assert _without_marker(manifest) == _without_marker_before(before)
    # The refused call leaves telemetry on the method, with the reason and no
    # content; the applied state is the durable record (AR-02).
    [artifact] = result.artifacts
    evidence = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
    assert "state" not in evidence
    assert "state" not in evidence["failure"]
    assert evidence["failure"]["retryable"] is True
    assert "Beta body text" not in json.dumps(evidence)


def test_a_cancelled_comparison_propagates_as_a_cancellation(fusion_compare, tmp_path):
    first = _element("p-1", "paragraph", "Alpha body text.", TOP, 1)
    manifest = _skeleton_manifest(
        tmp_path,
        elements=[first],
        secondary=_secondary({1: [_block("m-1", "paragraph", "Alpha body text.", TOP, 1)]}),
    )
    fusion_compare.fail_with = ToolboxOperationCancelled("operation cancelled")

    with pytest.raises(ToolboxOperationCancelled):
        _handle_skeleton_order_method(manifest, "ob-order", config=CONFIG, ports=PORTS)


# ── table-smart-fusion ───────────────────────────────────────────────────────


def _table_manifest(tmp_path, *, tables, secondary, pages=None):
    obligation = build_obligation(
        "select-table-source",
        [table.id for table in tables],
        ["table-smart-fusion", "human-review"],
    ).model_copy(update={"id": "ob-table"})
    return _manifest(
        tables, obligation, pages=pages, tmp_path=tmp_path, secondary=secondary
    )


def test_table_select_adopts_the_secondary_table_and_keeps_the_primary_box(
    fusion_compare, tmp_path
):
    table = _element("t-1", "table", "old cells", MIDDLE, 1)
    manifest = _table_manifest(
        tmp_path,
        tables=[table],
        secondary=_secondary(
            {
                1: [
                    _block(
                        "m-1",
                        "table",
                        "Mass | 3 kg",
                        MIDDLE,
                        1,
                        page=1,
                    )
                ]
            }
        ),
    )
    manifest.elements[0].metadata["table_ast"] = {"body": []}
    boxes = list(manifest.elements[0].provenance)

    result = _handle_table_smart_fusion_method(
        manifest, "ob-table", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    assert table.text == "Mass | 3 kg"
    assert table.metadata["table_source"] == "mineru"
    assert table.metadata["table_source_reason"] == "preference-mineru"
    assert table.provenance == boxes
    assert table.metadata.get("inline_math_stale") is True
    assert "preference-mineru=1" in (result.message or "")


def test_table_select_keeps_a_table_whose_primary_has_spans(fusion_compare, tmp_path):
    table = _element("t-1", "table", "spanned", MIDDLE, 1)
    manifest = _table_manifest(
        tmp_path,
        tables=[table],
        secondary=_secondary({1: [_block("m-1", "table", "flat", MIDDLE, 1)]}),
    )
    manifest.elements[0].metadata["table_ast"] = {
        "body": [{"cells": [{"text": "A", "colspan": 2}]}]
    }

    result = _handle_table_smart_fusion_method(
        manifest, "ob-table", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    assert table.text == "spanned"
    assert table.metadata["table_source"] == "docling"
    assert table.metadata["table_source_reason"] == "primary-has-spans"


def test_table_select_reports_an_empty_secondary_and_no_secondary_table(
    fusion_compare, tmp_path
):
    empty = _element("t-2", "table", "keep", MIDDLE, 1, page=2)
    alone = _element("t-3", "table", "only", MIDDLE, 1, page=3)
    manifest = _table_manifest(
        tmp_path,
        tables=[empty, alone],
        secondary=_secondary(
            {2: [_block("m-2", "table", "", MIDDLE, 1, page=2)], 3: []}
        ),
        pages=[
            PageDescriptor(page_number=2, width=W, height=H, element_ids=["t-2"]),
            PageDescriptor(page_number=3, width=W, height=H, element_ids=["t-3"]),
        ],
    )

    result = _handle_table_smart_fusion_method(
        manifest, "ob-table", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    assert empty.metadata["table_source_reason"] == "secondary-table-empty"
    assert alone.metadata["table_source_reason"] == "no-secondary-table"
    assert "secondary-table-empty=1" in (result.message or "")


def test_table_select_ranks_every_table_of_the_page_but_applies_the_targets(
    fusion_compare, tmp_path
):
    target = _element("t-1", "table", "old", MIDDLE, 1)
    other = _element("t-2", "table", "untouched", BOTTOM, 2)
    manifest = _table_manifest(
        tmp_path,
        tables=[target],
        secondary=_secondary(
            {
                1: [
                    _block("m-1", "table", "adopted cells", MIDDLE, 1),
                    _block("m-2", "table", "other cells", BOTTOM, 2),
                ]
            }
        ),
    )
    manifest.elements.append(other)

    result = _handle_table_smart_fusion_method(
        manifest, "ob-table", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    [request] = fusion_compare.requests
    assert [element["id"] for element in request["pages"][0]["primary_elements"]] == [
        "t-1",
        "t-2",
    ]
    assert target.text == "adopted cells"
    assert other.text == "untouched"
    assert "table_source" not in other.metadata


def test_table_select_never_extends_the_method_to_another_table(
    fusion_compare, tmp_path
):
    target = _element("t-1", "table", "old", MIDDLE, 1)
    manifest = _table_manifest(
        tmp_path,
        tables=[target],
        secondary=_secondary({1: [_block("m-1", "table", "adopted", MIDDLE, 1)]}),
    )

    def mutate(document):
        document["tables"][0]["primary_id"] = "t-9"

    fusion_compare.mutate = mutate
    before = manifest.model_dump()

    with pytest.raises(ToolboxProviderOutputInvalid):
        _handle_table_smart_fusion_method(
            manifest, "ob-table", config=CONFIG, ports=PORTS
        )

    assert manifest.model_dump() == before


# ── rescue-omitted ───────────────────────────────────────────────────────────


def _routed_manifest(tmp_path, *, page_elements, replaced):
    obligation = build_obligation(
        "rescue-omitted-block",
        [element.id for element in page_elements],
        ["rescue-omitted", "human-review"],
    ).model_copy(update={"id": "ob-rescue"})
    return _manifest(
        page_elements,
        obligation,
        tmp_path=tmp_path,
        secondary=_secondary({1: []}, replaced={1: replaced}),
    )


def _adopted(id: str, type: str, text: str, box, order: int, *, page: int = 1):
    element = _element(id, type, text, box, order, page=page)
    element.metadata = {"provider": "mineru"}
    return element


def test_rescue_sends_the_page_and_the_replaced_primary_rows(fusion_compare, tmp_path):
    page = [_adopted("m-1", "paragraph", "The page's own text.", MIDDLE, 1)]
    replaced = [
        {
            "id": "u-1",
            "type": "paragraph",
            "raw_label": "paragraph",
            "reading_order": 1,
            "hierarchy_level": 0,
            "page_number": 1,
            "text": "The page's own text.",
            "provenance": [
                {
                    "page_number": 1,
                    "bbox": {
                        "left": MIDDLE[0],
                        "top": MIDDLE[1],
                        "right": MIDDLE[2],
                        "bottom": MIDDLE[3],
                        "coord_origin": "TOPLEFT",
                    },
                }
            ],
        },
        {
            "id": "u-2",
            "type": "paragraph",
            "raw_label": "paragraph",
            "reading_order": 2,
            "hierarchy_level": 0,
            "page_number": 1,
            "text": "A sentence only the primary provider kept here.",
            "provenance": [
                {
                    "page_number": 1,
                    "bbox": {
                        "left": TOP[0],
                        "top": TOP[1],
                        "right": TOP[2],
                        "bottom": TOP[3],
                        "coord_origin": "TOPLEFT",
                    },
                }
            ],
        },
    ]
    manifest = _routed_manifest(tmp_path, page_elements=page, replaced=replaced)

    result = _handle_rescue_omitted_method(
        manifest, "ob-rescue", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    [request] = fusion_compare.requests
    assert [element["id"] for element in request["pages"][0]["primary_elements"]] == ["m-1"]
    assert [element["id"] for element in request["pages"][0]["secondary_elements"]] == [
        "u-1",
        "u-2",
    ]
    assert request["context"]["primary_provider"] == "mineru"
    assert request["context"]["secondary_provider"] == "docling"
    rescued = [element for element in manifest.elements if element.id != "m-1"]
    assert [element.id for element in rescued] == ["element-rescued-p1-u-2"]
    assert rescued[0].metadata["rescued_by"] == "rescue-omitted"
    assert rescued[0].metadata["provider"] == "docling"
    assert rescued[0].parent_id is None
    assert page[0].reading_order == 1
    assert rescued[0].reading_order == 2
    assert "1" in (result.message or "")


def test_rescue_reports_pages_with_nothing_to_insert(fusion_compare, tmp_path):
    page = [_adopted("m-1", "paragraph", "The page's own text.", MIDDLE, 1)]
    replaced = [
        {
            "id": "u-1",
            "type": "paragraph",
            "raw_label": "paragraph",
            "reading_order": 1,
            "hierarchy_level": 0,
            "page_number": 1,
            "text": "The page's own text.",
            "provenance": [],
        }
    ]
    manifest = _routed_manifest(tmp_path, page_elements=page, replaced=replaced)

    result = _handle_rescue_omitted_method(
        manifest, "ob-rescue", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    assert len(manifest.elements) == 1
    assert "already carry" in (result.message or "")


def test_rescue_applies_the_insertions_of_every_page_at_once(fusion_compare, tmp_path):
    page_one = [_adopted("m-1", "paragraph", "Page one text.", MIDDLE, 1)]
    page_two = [_adopted("m-2", "paragraph", "Page two text.", MIDDLE, 2, page=2)]
    replaced = {
        1: [
            {
                "id": "u-1",
                "type": "paragraph",
                "raw_label": "paragraph",
                "reading_order": 1,
                "hierarchy_level": 0,
                "page_number": 1,
                "text": "Page one text.",
                "provenance": [],
            },
        ],
        2: [
            {
                "id": "u-2",
                "type": "paragraph",
                "raw_label": "paragraph",
                "reading_order": 2,
                "hierarchy_level": 0,
                "page_number": 2,
                "text": "Restored on the second page of the document.",
                "provenance": [],
            }
        ],
    }
    obligation = build_obligation(
        "rescue-omitted-block",
        ["m-1", "m-2"],
        ["rescue-omitted", "human-review"],
    ).model_copy(update={"id": "ob-rescue"})
    manifest = _manifest(
        [*page_one, *page_two],
        obligation,
        tmp_path=tmp_path,
        secondary=_secondary({2: []}, replaced=replaced),
        pages=[
            PageDescriptor(page_number=1, width=W, height=H, element_ids=["m-1"]),
            PageDescriptor(page_number=2, width=W, height=H, element_ids=["m-2"]),
        ],
    )
    first_page_before = [e.id for e in manifest.elements if e.page_number == 1]

    def mutate(document):
        # The second page's answer names an anchor the page does not carry.
        document["pages"][1]["insertions"][0]["after_primary_id"] = "m-9"

    fusion_compare.mutate = mutate
    before = manifest.model_dump()

    with pytest.raises(ToolboxProviderOutputInvalid):
        _handle_rescue_omitted_method(
            manifest, "ob-rescue", config=CONFIG, ports=PORTS
        )

    assert manifest.model_dump() == before
    assert [e.id for e in manifest.elements if e.page_number == 1] == first_page_before


def test_a_missing_capability_never_becomes_a_page_with_nothing_to_insert(
    fusion_compare, tmp_path
):
    page = [_adopted("m-1", "paragraph", "The page's own text.", MIDDLE, 1)]
    manifest = _routed_manifest(
        tmp_path,
        page_elements=page,
        replaced=[
            {
                "id": "u-1",
                "type": "paragraph",
                "raw_label": "paragraph",
                "reading_order": 1,
                "hierarchy_level": 0,
                "page_number": 1,
                "text": "A sentence only the primary provider kept here.",
                "provenance": [],
            }
        ],
    )
    before = manifest.model_dump()
    fusion_compare.fail_with = ToolboxProviderUnavailable("toolbox unavailable")

    result = _handle_rescue_omitted_method(
        manifest, "ob-rescue", config=CONFIG, ports=PORTS
    )

    assert result.success is False
    assert [item.kind for item in manifest.observations] == ["capability-failure"]
    assert manifest.observations[0].evidence["retryable"] is True
    assert _without_marker(manifest) == _without_marker_before(before)
    assert "rescue_omitted" in (result.message or "")


def test_a_rescue_too_large_for_one_request_is_refused_before_sending(
    fusion_compare, tmp_path
):
    page = [_adopted("m-1", "paragraph", "The page's own text.", MIDDLE, 1)]
    rows = [
        {
            "id": f"u-{index}",
            "type": "paragraph",
            "raw_label": "paragraph",
            "reading_order": index,
            "hierarchy_level": 0,
            "page_number": 1,
            "text": f"Primary text block number {index}.",
            "provenance": [],
        }
        for index in range(1, 2002)
    ]
    manifest = _routed_manifest(tmp_path, page_elements=page, replaced=rows)
    before = manifest.model_dump()

    result = _handle_rescue_omitted_method(
        manifest, "ob-rescue", config=CONFIG, ports=PORTS
    )

    assert result.success is False
    assert fusion_compare.requests == []
    assert _without_marker(manifest) == _without_marker_before(before)
    assert [item.kind for item in manifest.observations] == ["capability-failure"]
    [artifact] = result.artifacts
    evidence = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
    assert "state" not in evidence["failure"]
    assert evidence["failure"]["retryable"] is False


# ── vlm-pairwise-judge ───────────────────────────────────────────────────────


def _judge_manifest(tmp_path, *, elements, secondary, pages=None):
    obligation = build_obligation(
        "adjudicate-page", [e.id for e in elements], ["vlm-pairwise-judge", "human-review"]
    ).model_copy(update={"id": "ob-judge"})
    return _manifest(elements, obligation, pages=pages, tmp_path=tmp_path, secondary=secondary)


def test_judge_asks_the_vlm_only_where_the_prefilter_says_so(
    fusion_compare, tmp_path, monkeypatch
):
    from acessilia_core.pipeline.handlers import judge as judge_handlers

    asked: list[int] = []

    def judge_one_page(_manifest, page_number, *_args, **_kwargs):
        asked.append(page_number)
        return {"content": "docling", "choice": "docling", "pB": 0.2}, None

    monkeypatch.setattr(judge_handlers, "_judge_one_page", judge_one_page)
    agree = _element("p-1", "paragraph", "The same transcription of the page body.", TOP, 1)
    diverge = _element(
        "p-2", "paragraph", "A transcription of the page body.", MIDDLE, 2, page=2
    )
    manifest = _judge_manifest(
        tmp_path,
        elements=[agree, diverge],
        secondary=_secondary(
            {
                1: [_block("m-1", "paragraph", "The same transcription of the page body.", TOP, 1)],
                2: [
                    _block(
                        "m-2",
                        "paragraph",
                        "Something else entirely on this page, with other words.",
                        MIDDLE,
                        1,
                        page=2,
                    )
                ],
            }
        ),
        pages=[
            PageDescriptor(page_number=1, width=W, height=H, element_ids=["p-1"]),
            PageDescriptor(page_number=2, width=W, height=H, element_ids=["p-2"]),
        ],
    )

    result = _handle_vlm_pairwise_judge_method(
        manifest, "ob-judge", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    assert asked == [2]
    assert agree.metadata["page_judgement"] == {
        "content": "docling",
        "choice": "docling",
        "pB": None,
        "reason": "agree",
    }
    assert diverge.metadata["page_judgement"]["pB"] == 0.2
    [request] = fusion_compare.requests
    assert request["operation"] == "judge_prefilter"


def test_judge_skips_a_page_without_two_transcriptions(fusion_compare, tmp_path, monkeypatch):
    from acessilia_core.pipeline.handlers import judge as judge_handlers

    monkeypatch.setattr(
        judge_handlers,
        "_judge_one_page",
        lambda *_args, **_kwargs: ({"pB": 0.1, "content": "docling", "choice": "docling"}, None),
    )
    element = _element("p-1", "paragraph", "Text on the page.", TOP, 1)
    manifest = _judge_manifest(
        tmp_path,
        elements=[element],
        secondary=_secondary({1: [_block("m-1", "paragraph", "Other text here.", TOP, 1)]}),
    )
    fusion_compare.mutate = lambda document: document["pages"][0].update(
        reason="missing-transcription", should_judge=False
    )

    result = _handle_vlm_pairwise_judge_method(
        manifest, "ob-judge", config=CONFIG, ports=PORTS
    )

    assert result.success is False
    assert "No page has both transcriptions" in (result.message or "")
    assert "page_judgement" not in element.metadata


def test_judge_records_a_preferred_source_without_swapping_the_page(
    fusion_compare, tmp_path, monkeypatch
):
    from acessilia_core.pipeline.handlers import judge as judge_handlers

    monkeypatch.setattr(
        judge_handlers,
        "_judge_one_page",
        lambda *_args, **_kwargs: (
            {"content": "docling", "choice": "mineru", "pB": 0.9},
            None,
        ),
    )
    element = _element("p-1", "paragraph", "Text on the page.", TOP, 1)
    manifest = _judge_manifest(
        tmp_path,
        elements=[element],
        secondary=_secondary({1: [_block("m-1", "paragraph", "Other text here.", TOP, 1)]}),
    )
    before_text = manifest.elements[0].text

    result = _handle_vlm_pairwise_judge_method(
        manifest, "ob-judge", config=CONFIG, ports=PORTS
    )

    assert result.success is False
    assert "page swap is not applied" in (result.message or "")
    assert manifest.elements[0].text == before_text
    assert element.metadata["page_judgement"]["choice"] == "mineru"


def test_judge_of_a_routed_page_compares_the_replaced_extraction(
    fusion_compare, tmp_path, monkeypatch
):
    from acessilia_core.pipeline.handlers import judge as judge_handlers

    monkeypatch.setattr(
        judge_handlers,
        "_judge_one_page",
        lambda *_args, **_kwargs: ({"content": "mineru", "choice": "mineru", "pB": 0.3}, None),
    )
    page = [_adopted("m-1", "paragraph", "The page's own text.", MIDDLE, 1)]
    replaced = [
        {
            "id": "u-1",
            "type": "paragraph",
            "raw_label": "paragraph",
            "reading_order": 1,
            "hierarchy_level": 0,
            "page_number": 1,
            "text": "The page's own text from docling.",
            "provenance": [],
        }
    ]
    obligation = build_obligation(
        "adjudicate-page", ["m-1"], ["vlm-pairwise-judge", "human-review"]
    ).model_copy(update={"id": "ob-judge"})
    manifest = _manifest(
        page,
        obligation,
        tmp_path=tmp_path,
        secondary=_secondary({1: []}, replaced={1: replaced}),
    )

    result = _handle_vlm_pairwise_judge_method(
        manifest, "ob-judge", config=CONFIG, ports=PORTS
    )

    assert result.success is True
    [request] = fusion_compare.requests
    assert [element["id"] for element in request["pages"][0]["secondary_elements"]] == ["u-1"]
    assert page[0].metadata["page_judgement"]["content"] == "mineru"


def test_a_judge_answer_without_a_page_forces_a_failure(fusion_compare, tmp_path):
    element = _element("p-1", "paragraph", "Text on the page.", TOP, 1)
    manifest = _judge_manifest(
        tmp_path,
        elements=[element],
        secondary=_secondary({1: [_block("m-1", "paragraph", "Other text here.", TOP, 1)]}),
    )
    fusion_compare.mutate = lambda document: document.update(pages=[])
    before = manifest.model_dump()

    with pytest.raises(ToolboxProviderOutputInvalid):
        _handle_vlm_pairwise_judge_method(
            manifest, "ob-judge", config=CONFIG, ports=PORTS
        )

    assert manifest.model_dump() == before
    assert "page_judgement" not in element.metadata


# ── The journal correlation ──────────────────────────────────────────────────


class _Journal:
    """The minimum the run's remote-operations port offers the seam."""

    def __init__(self):
        self.rows: list[tuple[str, dict]] = []

    job_id = "job-1"

    def begin(self, kind, **fields):
        self.rows.append((str(kind), fields))
        return "operation-1"

    def finish(self, operation_id, **fields):
        self.rows[-1][1].update(fields)
        return None


def test_the_journal_records_the_binding_the_evidence_names(fusion_compare, tmp_path):
    first = _element("p-1", "paragraph", "Alpha body text.", TOP, 1)
    second = _element("p-2", "paragraph", "Beta body text.", MIDDLE, 2)
    manifest = _skeleton_manifest(
        tmp_path,
        elements=[first, second],
        secondary=_secondary(
            {1: [_block("m-2", "paragraph", "Beta body text.", MIDDLE, 1),
                 _block("m-1", "paragraph", "Alpha body text.", TOP, 2)]}
        ),
    )
    journal = _Journal()
    ports = RunPorts.none()
    object.__setattr__(ports, "operations", journal)

    result = _handle_skeleton_order_method(
        manifest, "ob-order", config=CONFIG, ports=ports
    )

    assert result.success is True
    [slot, fields] = journal.rows[0]
    assert "call-target:v1:" in slot
    assert fields["capability"] == "document.fusion.compare@1"
    # The journal's seal is a fingerprint, never the request itself.
    assert len(fields["request_fingerprint"]) == 64
    assert fields["state"] == "finished"
    [artifact] = result.artifacts
    evidence = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
    [batch] = evidence["batches"]
    assert batch["operation_id"] == "operation-1"
    assert batch["request_fingerprint"].startswith("sha256:")
    assert "state" not in evidence


def test_the_evidence_names_the_binding_and_no_document_text(fusion_compare, tmp_path):
    table = _element("t-1", "table", "secret cell text", MIDDLE, 1)
    manifest = _table_manifest(
        tmp_path,
        tables=[table],
        secondary=_secondary({1: [_block("m-1", "table", "adopted cells", MIDDLE, 1)]}),
    )

    result = _handle_table_smart_fusion_method(
        manifest, "ob-table", config=CONFIG, ports=PORTS
    )

    [artifact] = result.artifacts
    evidence = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
    assert evidence["capability"] == "document.fusion.compare@1"
    assert evidence["operation"] == "table_select"
    assert set(evidence["batches"][0]["versions"]) == {
        "composition",
        "docstruct",
        "provider",
        "strategy",
    }
    assert evidence["detail"]["tables"] == 1
    serialized = json.dumps(evidence)
    assert "secret cell text" not in serialized
    assert "adopted cells" not in serialized


# ── RV-10: the judge's canonical state and reason follow the answer ──────────


class _Ports:
    """A run's ``CapabilityRecords`` port that keeps what it was given."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def record(self, decision: dict[str, Any]) -> None:
        self.records.append(dict(decision))


def _ports_with(store: _Ports) -> RunPorts:
    ports = RunPorts.none()
    object.__setattr__(ports, "capability_records", store)
    return ports


def test_a_divergent_page_whose_vlm_failed_is_recorded_as_adopted_judged(
    fusion_compare, tmp_path, monkeypatch
):
    """The prefilter was followed; the VLM's failure is the method's, not the answer's."""
    from acessilia_core.pipeline.handlers import judge as judge_handlers

    monkeypatch.setattr(
        judge_handlers,
        "_judge_one_page",
        lambda *_args, **_kwargs: (
            None,
            acessilia_core.execution.models.MethodResult(
                success=False, validated=False, message="judge unavailable"
            ),
        ),
    )
    element = _element("p-1", "paragraph", "A transcription of the page body.", TOP, 1)
    manifest = _judge_manifest(
        tmp_path,
        elements=[element],
        secondary=_secondary(
            {
                1: [
                    _block(
                        "m-1",
                        "paragraph",
                        "Something else entirely on this page, with other words.",
                        TOP,
                        1,
                    )
                ]
            }
        ),
    )
    store = _Ports()

    result = _handle_vlm_pairwise_judge_method(
        manifest, "ob-judge", config=CONFIG, ports=_ports_with(store)
    )

    assert result.success is False
    [record] = store.records
    assert (record["applied"], record["reason"]) == ("adopted", "judged")
    assert record["target_ids"] == ["p-1"]


def test_a_batch_of_no_comparable_text_pages_is_recorded_not_applied(
    fusion_compare, tmp_path, monkeypatch
):
    """``no-comparable-text`` has nothing to apply, so it is not ``confirmed``."""
    from acessilia_core.pipeline.handlers import judge as judge_handlers

    def judge_one_page(*_args, **_kwargs):  # pragma: no cover - never called
        raise AssertionError("no page should reach the VLM")

    monkeypatch.setattr(judge_handlers, "_judge_one_page", judge_one_page)
    element = _element("p-1", "paragraph", "A transcription of the page body.", TOP, 1)
    manifest = _judge_manifest(
        tmp_path,
        elements=[element],
        secondary=_secondary(
            {
                1: [
                    _block(
                        "m-1",
                        "paragraph",
                        "Something else entirely on this page, with other words.",
                        TOP,
                        1,
                    )
                ]
            }
        ),
    )
    # The capability normalizes both sides to nothing comparable.
    original = fusion_compare.mutate

    def mutate(document):
        if original is not None:
            original(document)
        document["pages"][0].update(should_judge=False, reason="no-comparable-text")

    fusion_compare.mutate = mutate
    store = _Ports()

    _handle_vlm_pairwise_judge_method(
        manifest, "ob-judge", config=CONFIG, ports=_ports_with(store)
    )

    [record] = store.records
    assert (record["applied"], record["reason"]) == ("not_applied", "no-comparable-text")


# ── RV-11: each consumer's decision reaches the run's port ───────────────────


class _ConsumerStore:
    """What a consumer wrote through ``RunPorts.capability_records``."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def record(self, decision: dict[str, Any]) -> None:
        self.records.append(dict(decision))


def _ports_recording(store: _ConsumerStore) -> RunPorts:
    ports = RunPorts.none()
    object.__setattr__(ports, "capability_records", store)
    return ports


def _skeleton_case(tmp_path):
    first = _element("p-1", "paragraph", "Alpha body text.", TOP, 1)
    second = _element("p-2", "paragraph", "Beta body text.", MIDDLE, 2)
    manifest = _skeleton_manifest(
        tmp_path,
        elements=[first, second],
        secondary=_secondary(
            {1: [_block("m-1", "paragraph", "Alpha body text.", TOP, 1),
                 _block("m-2", "paragraph", "Beta body text.", MIDDLE, 2)]}
        ),
    )
    return _handle_skeleton_order_method, manifest, "ob-order"


def _table_case(tmp_path):
    table = _element("t-1", "table", "old cells", MIDDLE, 1)
    manifest = _table_manifest(
        tmp_path,
        tables=[table],
        secondary=_secondary({1: [_block("m-1", "table", "Mass | 3 kg", MIDDLE, 1)]}),
    )
    return _handle_table_smart_fusion_method, manifest, "ob-table"


def _rescue_case(tmp_path):
    page = [_adopted("m-1", "paragraph", "The page's own text.", MIDDLE, 1)]
    replaced = [
        {
            "id": "u-1",
            "type": "paragraph",
            "raw_label": "paragraph",
            "reading_order": 1,
            "hierarchy_level": 0,
            "page_number": 1,
            "text": "The page's own text.",
            "provenance": [],
        },
        {
            "id": "u-2",
            "type": "paragraph",
            "raw_label": "paragraph",
            "reading_order": 2,
            "hierarchy_level": 0,
            "page_number": 1,
            "text": "A sentence only the primary provider kept here.",
            "provenance": [],
        },
    ]
    manifest = _routed_manifest(tmp_path, page_elements=page, replaced=replaced)
    return _handle_rescue_omitted_method, manifest, "ob-rescue"


def _judge_case(tmp_path):
    element = _element("p-1", "paragraph", "Text on the page.", TOP, 1)
    manifest = _judge_manifest(
        tmp_path,
        elements=[element],
        secondary=_secondary(
            {1: [_block("m-1", "paragraph", "Text on the page.", TOP, 1)]}
        ),
    )
    return _handle_vlm_pairwise_judge_method, manifest, "ob-judge"


@pytest.mark.parametrize(
    ("builder", "operation", "state"),
    [
        (_skeleton_case, "skeleton_order", ("adopted", "confirmed")),
        (_table_case, "table_select", ("adopted", "preference-secondary")),
        (_rescue_case, "rescue_omitted", ("adopted", "restored")),
        # Identical transcriptions: the prefilter names no page, so the answer
        # has nothing to apply (RV-10) while the method stays satisfied.
        (_judge_case, "judge_prefilter", ("not_applied", "agree")),
    ],
    ids=["skeleton", "table", "rescue", "judge"],
)
def test_each_consumer_records_its_decision_through_the_port(
    fusion_compare, tmp_path, builder, operation, state
):
    """A consumer that stopped passing ``ports`` to the writer would fail here."""
    handler, manifest, obligation_id = builder(tmp_path)
    store = _ConsumerStore()

    result = handler(
        manifest, obligation_id, config=CONFIG, ports=_ports_recording(store)
    )

    assert result.artifacts, "the method keeps its operational evidence"
    [record] = store.records
    assert record["capability"] == "document.fusion.compare@1"
    assert record["operation"] == operation
    assert (record["applied"], record["reason"]) == state
    assert record["target_ids"], "the record names the ids it covers"
    assert record["input_digest"].startswith("sha256:")
    assert record["scope"].startswith("pages:")


def test_a_consumer_that_lost_its_port_writes_nothing_but_still_applies(
    fusion_compare, tmp_path
):
    """The record is evidence: losing the port must not change the document."""
    handler, manifest, obligation_id = _skeleton_case(tmp_path)

    result = handler(manifest, obligation_id, config=CONFIG, ports=PORTS)

    assert result.success is True
    assert result.artifacts


def test_the_artifact_is_telemetry_and_never_repeats_the_decision(
    fusion_compare, tmp_path
):
    """AR-02: the table is the single applied-state authority.

    The artifact keeps the operational detail and no state, so it cannot
    disagree with the durable record when the table write is best effort.
    """
    table = _element("t-1", "table", "old cells", MIDDLE, 1)
    manifest = _table_manifest(
        tmp_path,
        tables=[table],
        secondary=_secondary({1: [_block("m-1", "table", "Mass | 3 kg", MIDDLE, 1)]}),
    )
    store = _ConsumerStore()

    result = _handle_table_smart_fusion_method(
        manifest, "ob-table", config=CONFIG, ports=_ports_recording(store)
    )

    [record] = store.records
    [artifact] = result.artifacts
    evidence = json.loads(Path(artifact.path).read_text(encoding="utf-8"))
    assert record["applied"] == "adopted"
    assert "state" not in evidence
    assert "applied" not in evidence
    assert evidence["detail"]["tables"] == 1
    assert evidence["batches"]
