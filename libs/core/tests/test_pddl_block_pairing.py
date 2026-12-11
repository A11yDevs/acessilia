"""Pairing a manifest element with a secondary provider's block (#402, #1130).

Characterization of the pairing rule the Core used to run in
``pipeline/secondary.py:_pair_block``, written on develop when it was the
orchestrator's, before its matching rule moved to docstruct. Since #1130 the
comparison, pairing included, is the Toolbox's ``document.fusion.compare@1``,
so this pins it where it now lives: the Core's strict projection
(``pipeline/fusion_compare_wire.py``) feeding the capability's own pairing
(``fusion_compare_support.py``, which runs the same docstruct primitives the
published provider does). ``tests/test_fusion_compare_consumer.py`` covers the
four operations end to end.
"""

from __future__ import annotations

import pytest
from fusion_compare_support import _match_positions as pair_positions_from_request
from pddl_support import build_element, build_manifest

from acessilia_core.manifest.models import BoundingBox, PageDescriptor, Provenance
from acessilia_core.pipeline.fusion_compare_wire import (
    element_payload,
    manifest_page_size,
    page_input,
    raw_element_payload,
)

W, H = 600.0, 800.0


def _element(text, box=None):
    element = build_element("e1", "paragraph", text=text)
    element.page_number = 1
    element.provenance = [] if box is None else [Provenance(page_number=1, bbox=BoundingBox(
        left=box[0], top=box[1], right=box[2], bottom=box[3], coord_origin="TOPLEFT"))]
    return element


def _block(text, box=None):
    block = {"type": "text", "text": text, "page_number": 1}
    if box is not None:
        block["provenance"] = [{"page_number": 1, "bbox": {
            "left": box[0], "top": H - box[1], "right": box[2], "bottom": H - box[3],
            "coord_origin": "BOTTOMLEFT"}}]
    return block


def _pair(element, blocks, used=()):
    """The capability's pairing, over the Core's own projection of the page."""
    manifest = build_manifest([element], [])
    manifest.pages = [PageDescriptor(page_number=1, width=W, height=H, element_ids=["e1"])]
    page = page_input(
        1,
        primary=[element_payload(element, page_number=1)],
        secondary=[raw_element_payload(block, page_number=1) for block in blocks],
        primary_size=manifest_page_size(manifest, 1),
        secondary_size={"width": W, "height": H},
    )
    matches = pair_positions_from_request(
        page.payload["primary_elements"],
        page.payload["primary_size"],
        page.payload["secondary_elements"],
        page.payload["secondary_size"],
    )
    assert not used, "the used candidate is covered by the two-source test below"
    return matches.get(0)


BOX = (60, 80, 300, 160)


def test_the_block_with_the_best_overlap_is_paired() -> None:
    blocks = [_block("x", (60, 120, 300, 200)), _block("y", BOX), _block("z", (320, 80, 560, 160))]

    assert _pair(_element("texto", BOX), blocks) == 1


def test_a_block_taken_by_another_element_is_not_paired_again() -> None:
    """Two elements that would both take the same block cannot: the second one
    is offered the candidates the first did not use, exactly as the local rule
    offered a used candidate as ``None``."""
    blocks = [_block("x", (60, 120, 300, 200)), _block("y", BOX)]
    manifest = build_manifest([_element("texto", BOX)], [])
    manifest.pages = [PageDescriptor(page_number=1, width=W, height=H, element_ids=["e1"])]
    page = page_input(
        1,
        primary=[
            element_payload(_element("texto", BOX), page_number=1),
            element_payload(_element("texto", BOX), page_number=1).copy()
            | {"id": "e2"},
        ],
        secondary=[raw_element_payload(block, page_number=1) for block in blocks],
        primary_size=manifest_page_size(manifest, 1),
        secondary_size={"width": W, "height": H},
    )
    matches = pair_positions_from_request(
        page.payload["primary_elements"],
        page.payload["primary_size"],
        page.payload["secondary_elements"],
        page.payload["secondary_size"],
    )

    assert matches[0] == 1
    assert matches.get(1) != 1


def test_an_overlap_below_the_threshold_falls_back_to_the_text() -> None:
    # IoU of (60, 80, 300, 160) and (60, 140, 300, 220) is 20 / 140 < 0.3.
    blocks = [_block("outro", (60, 140, 300, 220)), _block("o mesmo texto aqui", (320, 400, 560, 500))]

    assert _pair(_element("o mesmo texto aqui", BOX), blocks) == 1


def test_without_a_box_the_text_pairs_with_whitespace_folded() -> None:
    blocks = [_block("outra coisa"), _block("  o mesmo\n texto  ")]

    assert _pair(_element("o mesmo texto"), blocks) == 1


@pytest.mark.parametrize(
    ("text", "blocks"),
    [
        pytest.param("   ", [_block("   ")], id="blank-element"),
        pytest.param("abcdefghij", [_block("abcdefg...")], id="ratio-below"),
        pytest.param("abc", [_block(""), {"type": "text", "page_number": 1}], id="no-candidate-text"),
        pytest.param("abc", [], id="no-candidates"),
    ],
)
def test_no_pair(text, blocks) -> None:
    assert _pair(_element(text), blocks) is None


def test_the_text_ratio_threshold_is_inclusive() -> None:
    # Ratio of "abcde" and "abcdx" is 0.8.
    assert _pair(_element("abcde"), [_block("abcdx")]) == 0


def test_ties_go_to_the_later_block() -> None:
    assert _pair(_element("texto", BOX), [_block("a", BOX), _block("b", BOX)]) == 1
    assert _pair(_element("mesmo"), [_block("mesmo"), _block("mesmo")]) == 1


def test_a_reversed_element_box_is_ordered_first() -> None:
    reversed_box = (BOX[2], BOX[3], BOX[0], BOX[1])

    assert _pair(_element("texto", reversed_box), [_block("x", BOX)]) == 0
