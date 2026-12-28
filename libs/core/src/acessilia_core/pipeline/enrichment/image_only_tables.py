"""Tables whose cells were recognized from an image, not read from the PDF's text.

Text recognition does not keep superscripts and subscripts: on 006.pdf, slide 6,
10⁸ was delivered as "108" and 10¹⁷ as "1011", and slides 4 and 33 lost units and
charges, with no notice (#1364). The table has a good shape, so the garble
assessment does not name it. The vision model reads these tables right, so they
are read again from their image; one that keeps its first reading is told to the
reader (``unread_image_tables``).

A table counts as image-only when the PDF has no visible text inside its box, or
when the source is itself an image.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.manifest.toolbox_inline_math import page_heights, top_left_bbox
from acessilia_core.pipeline.elements import _table_element_has_structured_content
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.toolbox.text_spans import fetch_text_spans
from acessilia_sdk.toolbox.errors import ToolboxError

#: ``table_review.reason`` of a table read again because its page has no text for it.
NO_TEXT_LAYER = "no_text_layer"

#: Tables of one document read again for this reason. Each takes from one and a half to
#: three minutes on a CPU server, so a long scanned document would hold it for hours; the
#: ones left out are told to the reader.
MAX_IMAGE_TABLE_REREADS = 10


async def image_only_tables(
    manifest: ProcessingManifest,
    source_file: Path,
    *,
    visual_review: bool,
    targets: frozenset[str] | None,
    toolbox: ToolboxConfig,
) -> dict[str, str]:
    """The structured tables with no text under them, each with ``NO_TEXT_LAYER``.

    A table already replaced by a reading from its image is not named again. When
    the Toolbox cannot read the text layer nothing is named: which tables are
    images is then unknown, and the document goes on as it was read. With
    the review off nothing is looked for.
    """
    if not visual_review:
        return {}
    tables = [
        element for element in manifest.elements
        if (targets is None or element.id in targets) and _may_be_read_again(element)
    ]
    media_type = manifest.source.media_type or ""
    if media_type.startswith("image/"):
        return {element.id: NO_TEXT_LAYER for element in tables}
    if media_type != "application/pdf":
        return {}
    return await _without_text(manifest, tables, source_file, toolbox=toolbox)


async def _without_text(
    manifest: ProcessingManifest,
    tables: list[ManifestElement],
    source_file: Path,
    *,
    toolbox: ToolboxConfig,
) -> dict[str, str]:
    """The tables of a PDF whose box has no visible text."""
    heights = page_heights(manifest)
    boxes = {element.id: placed for element in tables if (placed := _placed(element, heights))}
    if not boxes:
        return {}
    try:
        pages = await fetch_text_spans(
            source_file,
            sorted({page for page, _ in boxes.values()}),
            toolbox=toolbox,
            artifact_id=_source_artifact_id(manifest),
        )
    except (ToolboxError, OSError) as error:
        logger.warning("Image-only tables not looked for: {}", type(error).__name__)
        return {}
    return {
        identifier: NO_TEXT_LAYER
        for identifier, (page, box) in boxes.items()
        if page in pages and not _has_text_inside(pages[page], box)
    }


def unread_image_tables(manifest: ProcessingManifest) -> dict[str, Any] | None:
    """How many image-only tables keep the recognized text, and their pages.

    ``pipeline.validators.reading_warnings`` tells it to the reader.
    """
    kept = [
        element for element in getattr(manifest, "elements", [])
        if element.type == "table" and _review(element) == (NO_TEXT_LAYER, "kept")
    ]
    if not kept:
        return None
    pages = {element.page_number for element in kept if element.page_number is not None}
    return {"count": len(kept), "pages": sorted(pages)}


def _review(element: ManifestElement) -> tuple[Any, Any]:
    review = element.metadata.get("table_review")
    return (review.get("reason"), review.get("outcome")) if isinstance(review, dict) else (None, None)


def _may_be_read_again(element: ManifestElement) -> bool:
    return (
        element.type == "table"
        and _table_element_has_structured_content(element)
        and _review(element) != (NO_TEXT_LAYER, "replaced")
    )


def _placed(
    element: ManifestElement, heights: Mapping[int, float | None]
) -> tuple[int, list[float]] | None:
    """The table's page and TOPLEFT box: the first one, the box its crop uses."""
    first = element.provenance[0] if element.provenance else None
    if first is None or first.bbox is None:
        return None
    box = top_left_bbox(first.bbox, heights.get(first.page_number))
    return None if box is None else (first.page_number, box)


def _has_text_inside(page: Mapping[str, Any], box: list[float]) -> bool:
    left, top, right, bottom = box
    return any(
        left <= (x0 + x1) / 2 <= right and top <= (y0 + y1) / 2 <= bottom
        for x0, y0, x1, y1 in _span_boxes(page.get("lines") or ())
    )


def _span_boxes(lines: Iterable[Mapping[str, Any]]) -> Iterable[list[float]]:
    return (span["bbox"] for line in lines for span in line["spans"])


__all__ = [
    "MAX_IMAGE_TABLE_REREADS",
    "NO_TEXT_LAYER",
    "image_only_tables",
    "unread_image_tables",
]
