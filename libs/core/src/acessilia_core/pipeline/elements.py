"""Manifest elements as the steps read them: their targets, boxes and table checks.

``_table_element_has_structured_content`` delegates its structural rules to
``docstruct.tables.structured`` (#612), passing explicitly the sentence the
assembly writes in a table without content.
"""

from __future__ import annotations

from typing import Any

from acessilia_core.manifest.models import (
    BoundingBox,
    ManifestElement,
    PageDescriptor,
    ProcessingManifest,
)
from acessilia_core.pipeline.assembly_messages import TABLE_DETECTED
from docstruct.geometry import OrientedBox
from docstruct.tables.structured import table_ast_has_structured_content


def _formula_elements_for_obligation(
    manifest: ProcessingManifest, obligation_id: str
) -> list[ManifestElement]:
    """The formula elements an obligation targets, in manifest order.

    It lives here, not in :mod:`acessilia_core.pipeline.obligations`, so a
    formula handler can read its targets without pulling in the planning
    graph: the inline math step imports the formula conversion policy, and the
    obligations module imports the inline math pending check (#871).
    """
    obligation = next(
        (item for item in manifest.obligations if item.id == obligation_id), None
    )
    if obligation is None:
        return []
    targets = set(obligation.target_ids)
    return [
        element
        for element in manifest.elements
        if element.id in targets and element.type == "formula"
    ]


def _element_bbox(
    element: ManifestElement,
    manifest: ProcessingManifest,
) -> tuple[float, float, float, float] | None:
    """Element bounding box normalized to the unit page expected by docstruct."""
    for item in element.provenance:
        box = getattr(item, "bbox", None)
        if box is None:
            continue
        page = next(
            (
                page
                for page in manifest.pages
                if page.page_number == item.page_number
            ),
            None,
        )
        if page is None:
            return None
        return OrientedBox(
            box.left, box.top, box.right, box.bottom, box.coord_origin
        ).page_fractions(page.width, page.height)
    return None


def source_box(
    box: tuple[float, float, float, float], source: BoundingBox, page: PageDescriptor
) -> BoundingBox:
    """``box``, in page fractions, in the units and origin of ``source``.

    The inverse of :func:`_element_bbox`, for a page whose size is known.
    """
    width, height = page.width or 0.0, page.height or 0.0
    left, top, right, bottom = box[0] * width, box[1] * height, box[2] * width, box[3] * height
    if OrientedBox(source.left, source.top, source.right, source.bottom, source.coord_origin).bottom_left:
        top, bottom = height - top, height - bottom
    return BoundingBox(left=left, top=top, right=right, bottom=bottom, coord_origin=source.coord_origin)


#: Slack, in PDF points, when finding the element a negation slash lies in.
_OVERLAY_HOST_TOLERANCE = 1.5


def _bbox(element: ManifestElement, page: int | None = None) -> tuple[int, Any] | None:
    """``(page, box)`` of the element: on ``page`` when given, else the first boxed one.

    An element can carry provenances on more than one page; a slash is only
    compared with the part of an element that lies on the slash's own page.
    """
    for provenance in element.provenance or []:
        if provenance.bbox is not None and page in (None, provenance.page_number):
            return provenance.page_number, provenance.bbox
    return None


def _table_element_has_structured_content(element: ManifestElement) -> bool:
    metadata = element.metadata or {}
    return table_ast_has_structured_content(
        metadata.get("table_ast"), placeholder=TABLE_DETECTED
    )
