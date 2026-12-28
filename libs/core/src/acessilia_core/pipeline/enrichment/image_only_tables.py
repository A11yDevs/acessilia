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

from acessilia_core.capability_records import (
    clear_capability_failure,
    mark_capability_failure,
)
from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.manifest.toolbox_docstruct_capabilities import retryable
from acessilia_core.manifest.toolbox_inline_math import page_heights, top_left_bbox
from acessilia_core.pipeline.elements import _table_element_has_structured_content
from acessilia_core.pipeline.enrichment.common import should_retry_vision_failure
from acessilia_core.pipeline.enrichment.inline_math import _capability_absent
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.toolbox.text_spans import fetch_text_spans
from acessilia_sdk.toolbox.clients.pdf import TEXT_SPANS_CAPABILITY
from acessilia_sdk.toolbox.errors import ToolboxError, ToolboxOperationCancelled

#: ``table_review.reason`` of a table read again because its page has no text for it.
NO_TEXT_LAYER = "no_text_layer"

#: Tables of one document read again for this reason. Each takes from one and a half to
#: three minutes on a CPU server, so a long scanned document would hold it for hours; the
#: ones left out are told to the reader.
MAX_IMAGE_TABLE_REREADS = 10

#: The operation the failure marker names: what the text layer was read for.
_OPERATION = "image_only_tables"


async def image_only_tables(
    manifest: ProcessingManifest,
    source_file: Path,
    *,
    visual_review: bool,
    targets: frozenset[str] | None,
    toolbox: ToolboxConfig,
) -> dict[str, str]:
    """The structured tables with no text under them, each with ``NO_TEXT_LAYER``.

    A table the model already read, or whose new reading was refused, is not named
    again when the method runs once more. When the Toolbox cannot read the text
    layer nothing is named: which tables are images is then unknown. The document
    goes on as it was read, marked so that a rerun may ask again
    (``_mark_unread_layer``). With the review off nothing is looked for.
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
    boxes = _boxes(manifest, tables)
    if not boxes:
        return {}
    try:
        pages = await fetch_text_spans(
            source_file,
            sorted({page for page, _ in boxes.values()}),
            toolbox=toolbox,
            artifact_id=_source_artifact_id(manifest),
        )
    except ToolboxOperationCancelled:
        raise  # the job was cancelled: nothing is degraded
    except (ToolboxError, OSError) as error:
        logger.warning("Image-only tables not looked for: {}", type(error).__name__)
        _mark_unread_layer(manifest, boxes, error)
        return {}
    clear_capability_failure(
        manifest, capability=TEXT_SPANS_CAPABILITY, operation=_OPERATION, target_ids=boxes
    )
    return {
        identifier: NO_TEXT_LAYER
        for identifier, (page, box) in boxes.items()
        if page in pages and not _has_text_inside(pages[page], box)
    }


def _mark_unread_layer(
    manifest: ProcessingManifest, targets: Iterable[str], error: Exception
) -> None:
    """Keep the run out of the cache when a rerun may read the text layer (RC-1).

    A Toolbox that does not offer the capability would answer the same, so its
    absence does not; the gate reports it instead.
    """
    absent = _capability_absent(error)
    mark_capability_failure(
        manifest,
        capability=TEXT_SPANS_CAPABILITY,
        operation=_OPERATION,
        target_ids=targets,
        reason="text_layer_unavailable" if absent else "text_layer_failed",
        retryable=not absent and retryable(error),
    )


def reads_the_text_layer(manifest: ProcessingManifest, *, visual_review: bool) -> bool:
    """Whether ``image_only_tables`` will call the Toolbox for this document.

    The gate asks before planning, to report the optional call (#859)."""
    return (
        visual_review
        and manifest.source.media_type == "application/pdf"
        and bool(_boxes(manifest, filter(_may_be_read_again, manifest.elements)))
    )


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
    """A structured table the model has not read, nor refused for good.

    The method may run again on the same manifest (a replan, a resumed job), and
    each reading holds the model for minutes. One kept because the model gave no
    answer may still be read.
    """
    if element.type != "table" or not _table_element_has_structured_content(element):
        return False
    if element.metadata.get("table_linearization_hint") == "data-agent-structured":
        return False
    return _review(element) != (NO_TEXT_LAYER, "kept") or should_retry_vision_failure(
        element.metadata.get("table_read_failure")
    )


def was_read_as_image(element: ManifestElement) -> bool:
    """Whether the model was already asked for this table because it is only an image."""
    review = element.metadata.get("table_review")
    return (
        isinstance(review, dict)
        and review.get("reason") == NO_TEXT_LAYER
        and bool(review.get("attempts"))
    )


def _boxes(
    manifest: ProcessingManifest, tables: Iterable[ManifestElement]
) -> dict[str, tuple[int, list[float]]]:
    heights = page_heights(manifest)
    return {element.id: placed for element in tables if (placed := _placed(element, heights))}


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
    "reads_the_text_layer",
    "unread_image_tables",
    "was_read_as_image",
]
