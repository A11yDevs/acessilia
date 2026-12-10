"""Parity of ``document.fusion.compare@1`` against real documents (#1130).

The phase-1 delivery could not exercise the projection against real manifests;
this module closes that gap, and it is deliberately separate from the unit
tests of the four operations (``libs/core/tests/test_fusion_compare_*``):

- a **captured manifest** (``libs/core/tests/fixtures/manifests/
  two-pages-refined.json``, a real extraction with its own page geometry and
  ``BOTTOMLEFT`` provenance) is projected element by element, so the primary
  side is provably *the page the manifest carries* and nothing else;
- a **routed document** -- the differential ``dual-provider`` case, whose page
  three the deterministic router took from MinerU and whose primary rows are
  kept as the replaced extraction -- is run end to end, and every capability
  request is inspected: which side is the manifest page, which side is the
  compared transcription, and which one is the replaced primary for
  ``rescue_omitted``.

The end-to-end *result* of that same run is compared with the historical
references, byte for byte on the canonical document, by
``tests/test_differential_canonical.py``; this module is about what was sent.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fusion_compare_support import fake_fusion_compare

from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.fusion_compare_wire import (
    element_payload,
    manifest_page_size,
    page_input,
    pages_digest,
    raw_element_payload,
    recorded_page_size,
)

HERE = Path(__file__).resolve().parents[1]
CAPTURED = HERE / "libs" / "core" / "tests" / "fixtures" / "manifests" / "two-pages-refined.json"


def _captured_manifest() -> ProcessingManifest:
    return ProcessingManifest.model_validate_json(CAPTURED.read_text(encoding="utf-8"))


def test_a_captured_manifest_projects_element_by_element() -> None:
    """Every field the comparison sees is the manifest's own, page by page."""
    manifest = _captured_manifest()
    assert manifest.elements, "the fixture must carry a real extraction"

    for page in manifest.pages:
        elements = [
            element
            for element in sorted(manifest.elements, key=lambda item: item.reading_order)
            if element.page_number == page.page_number
        ]
        projected = [
            element_payload(element, page_number=page.page_number) for element in elements
        ]

        assert [item["id"] for item in projected] == [element.id for element in elements]
        assert [item["type"] for item in projected] == [element.type for element in elements]
        assert [item["text"] for item in projected] == [element.text for element in elements]
        assert [item["parent_id"] for item in projected] == [
            element.parent_id for element in elements
        ]
        # The provenance travels as the box the manifest recorded, with its own
        # coordinate origin, and only for the page the element belongs to.
        for item, element in zip(projected, elements):
            box = element.provenance[0].bbox if element.provenance else None
            if box is None:
                assert item["bbox"] is None
                continue
            assert item["bbox"] == {
                "left": box.left,
                "top": box.top,
                "right": box.right,
                "bottom": box.bottom,
                "coord_origin": box.coord_origin,
            }
        # And the request carries the page geometry the boxes are normalized by.
        assert manifest_page_size(manifest, page.page_number) == {
            "width": page.width,
            "height": page.height,
        }


def test_the_captured_manifest_is_a_projection_the_capability_accepts() -> None:
    """The whole captured document, as one request, passes the stand-in."""
    manifest = _captured_manifest()
    pages = [
        page_input(
            page.page_number,
            primary=[
                element_payload(element, page_number=page.page_number)
                for element in sorted(manifest.elements, key=lambda item: item.reading_order)
                if element.page_number == page.page_number
            ],
            secondary=[
                raw_element_payload(
                    {
                        "id": f"secondary-{element.id}",
                        "type": element.type,
                        "text": element.text,
                    },
                    page_number=page.page_number,
                )
                for element in sorted(manifest.elements, key=lambda item: item.reading_order)
                if element.page_number == page.page_number
            ],
            primary_size=manifest_page_size(manifest, page.page_number),
            secondary_size=recorded_page_size({}, page.page_number),
        )
        for page in manifest.pages
    ]
    request = {
        "contract": "fusion-compare@1",
        "operation": "skeleton_order",
        "strategy": "default",
        "context": {
            "document_id": manifest.source.document_id,
            "revision": str(manifest.revision),
            "primary_provider": "docling",
            "secondary_provider": "mineru",
            "input_digest": pages_digest([page.payload for page in pages]),
        },
        "pages": [page.payload for page in pages],
    }

    document = fake_fusion_compare(request)

    assert [page["status"] for page in document["pages"]] == [
        "confirmed" for _ in pages
    ]


@pytest.mark.slow
def test_a_routed_document_compares_the_manifest_page_with_the_other_side(
    fusion_compare,
) -> None:
    """The three operations of a real routed run, request by request.

    Page one is adjudicated (``judge_prefilter`` compares the manifest page
    with MinerU's), page two's table is ranked (``table_select`` sends the whole
    page on both sides, because the recommendation names a secondary index), and
    page three -- routed to MinerU -- is rescued from *the primary rows it
    replaced*, never from the ordinary secondary extraction, which would invert
    the recovery.
    """
    from tests.differential.runner import CASES, run_case

    run_case(CASES / "dual-provider" / "case.json")

    by_operation: dict[str, list[dict]] = {}
    for request in fusion_compare.requests:
        by_operation.setdefault(request["operation"], []).append(request)

    assert set(by_operation) >= {"table_select", "rescue_omitted", "judge_prefilter"}

    page_two = next(
        page
        for request in by_operation["table_select"]
        for page in request["pages"]
        if page["page_number"] == 2
    )
    assert [element["id"] for element in page_two["primary_elements"]] == ["q1", "t1"]
    assert any(element["type"] == "table" for element in page_two["secondary_elements"])

    [page_three] = [page for request in by_operation["rescue_omitted"] for page in request["pages"]]
    assert page_three["page_number"] == 3
    assert [element["id"] for element in page_three["primary_elements"]] == [
        "mineru-v1",
        "mineru-v2",
        "mineru-v4",
        "mineru-v3",
    ]
    # The recovered side is the replaced primary extraction, not MinerU's page.
    assert [element["id"] for element in page_three["secondary_elements"]] == [
        "u1",
        "u2",
        "u3",
    ]
    assert by_operation["rescue_omitted"][0]["context"]["primary_provider"] == "mineru"

    page_one = next(
        page
        for request in by_operation["judge_prefilter"]
        for page in request["pages"]
        if page["page_number"] == 1
    )
    assert [element["id"] for element in page_one["primary_elements"]] == ["p1", "p2", "p3"]
    assert [element["id"] for element in page_one["secondary_elements"]] != ["p1", "p2", "p3"]
