"""``document.structure.repair@1`` detection, for the manifest's layout needs.

The Core's four per-page layout detections -- XY-cut reading order, verse
chunking, marginal line numbers and the tail join -- run in the Toolbox since
#1119 (C-04 of the accepted F2/F3 design for #804, ``D-F2-1`` Option A). This
module collects their evidence before planning, with the same capability and
the same request builders the handlers apply with
(:mod:`acessilia_core.manifest.toolbox_structure_repair`), which is what makes
``dry_run`` meaningful: detection and application are one engine, and the flag
says which one a call is.

Two properties shape it:

- **The page is the atomic unit.** ``xycut_order`` answers a permutation per
  page and ``join_tail`` a plan per page, so a page group is never split across
  requests. What cannot fit the published bounds is skipped and logged: one
  unusable page never suppresses the needs of the others (#1118 D4), and
  nothing is computed locally instead.
- **No evidence is a valid answer.** A Toolbox that is absent, refuses or is
  unavailable yields ``None`` for the whole set, and the detectors then emit no
  layout need at all: there is no local ``docstruct`` fallback left (#804
  MG-07). Authority, cancellation and contract-violation errors propagate
  unconverted.

``detect_heading_gaps`` is published by the same capability but not collected
here: ``D-F2-1`` Option A keeps ``manifest/builder._local_heading_gaps`` behind
the F1a facts correlation guard, unchanged.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, TypeVar

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.detectors.layout import (
    BlockInput,
    LayoutRepairEvidence,
    LayoutRepairInputs,
    PageLayoutEvidence,
    ReadingOrderEvidence,
    TailJoinEvidence,
    layout_repair_inputs,
    pages_by_number,
)
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.manifest.toolbox_structure_repair import (
    MAX_PAYLOAD_BYTES,
    PROPAGATING_ERRORS,
    PageBlocksInput,
    PageItemsInput,
    block_payload,
    bounded_requests,
    chunk_verse_request,
    execute_requests,
    extract_line_numbers_request,
    join_tail_request,
    parse_chunk_verse,
    parse_extract_line_numbers,
    parse_join_tail,
    parse_xycut_order,
    serialized_bytes,
    xycut_order_request,
)
from acessilia_sdk.toolbox.errors import ToolboxError

T = TypeVar("T")



def _reading_order_pages(
    inputs: LayoutRepairInputs,
) -> tuple[list[PageItemsInput], dict[int, int | None]]:
    """The page groups with at least two positioned elements, and their keys."""
    pages: list[PageItemsInput] = []
    keys: dict[int, int | None] = {}
    for page in inputs.pages:
        if not page.positioned:
            continue
        pages.append(
            PageItemsInput(
                page_number=page.wire_page_number,
                items=tuple((item.id, item.bbox) for item in page.positioned),
            )
        )
        keys[page.wire_page_number] = page.page_number
    return pages, keys


def _tail_join_pages(
    inputs: LayoutRepairInputs,
) -> tuple[list[PageBlocksInput], dict[int, int | None]]:
    """The page groups with at least two text blocks, and their keys."""
    pages: list[PageBlocksInput] = []
    keys: dict[int, int | None] = {}
    for page in inputs.pages:
        if len(page.blocks) < 2:
            continue
        pages.append(
            PageBlocksInput(
                page_number=page.wire_page_number,
                target_ids=tuple(block.id for block in page.blocks),
                blocks=page.blocks,
            )
        )
        keys[page.wire_page_number] = page.page_number
    return pages, keys


def _reading_order_evidence(
    pages: Sequence[PageItemsInput],
    *,
    keys: dict[int, int | None],
    toolbox: ToolboxConfig,
) -> dict[int | None, ReadingOrderEvidence]:
    if not pages:
        return {}
    requests = bounded_requests(
        list(pages),
        item_payload=lambda page: {
            "page_number": page.page_number,
            "items": [
                {"id": element_id, "bbox": [float(value) for value in bbox]}
                for element_id, bbox in page.items
            ],
        },
        build=lambda batch: xycut_order_request(batch, dry_run=True),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="xycut_order",
        dry_run=True,
        parse=parse_xycut_order,
    )
    return {
        keys[order.page_number]: ReadingOrderEvidence(
            changed=order.changed, ordered_ids=order.ordered_ids
        )
        for orders in parsed
        for order in orders
        if order.page_number in keys
    }


def _tail_join_evidence(
    pages: Sequence[PageBlocksInput],
    *,
    keys: dict[int, int | None],
    toolbox: ToolboxConfig,
) -> dict[int | None, TailJoinEvidence]:
    if not pages:
        return {}
    requests = bounded_requests(
        list(pages),
        item_payload=lambda page: {
            "page_number": page.page_number,
            "target_ids": list(page.target_ids),
            "blocks": [block_payload(block) for block in page.blocks],
        },
        build=lambda batch: join_tail_request(batch, dry_run=True),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="join_tail",
        dry_run=True,
        parse=parse_join_tail,
    )
    return {
        keys[plan.page_number]: TailJoinEvidence(
            changed=plan.changed,
            position=plan.position,
            survivor_id=plan.survivor_id,
            removed_ids=plan.removed_ids,
            before_count=plan.before_count,
            after_count=plan.after_count,
        )
        for plans in parsed
        for plan in plans
        if plan.page_number in keys
    }


def _verse_split_counts(
    blocks: Sequence[BlockInput], *, toolbox: ToolboxConfig
) -> dict[str, int]:
    """Text block id -> chunks the capability would split it into."""
    if not blocks:
        return {}
    requests = bounded_requests(
        list(blocks),
        item_payload=block_payload,
        build=lambda batch: chunk_verse_request(batch, dry_run=True),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="chunk_verse",
        dry_run=True,
        parse=parse_chunk_verse,
    )
    return {split.id: len(split.chunks) for splits in parsed for split in splits}


def _line_number_counts(
    blocks: Sequence[BlockInput], *, toolbox: ToolboxConfig
) -> dict[str, int]:
    """Text block id -> marginal line numbers the capability would extract."""
    if not blocks:
        return {}
    requests = bounded_requests(
        list(blocks),
        item_payload=block_payload,
        build=lambda batch: extract_line_numbers_request(batch, dry_run=True),
    )
    parsed = execute_requests(
        toolbox,
        requests,
        operation="extract_line_numbers",
        dry_run=True,
        parse=parse_extract_line_numbers,
    )
    return {
        result.id: len(result.line_numbers)
        for results in parsed
        for result in results
        if result.changed
    }


def _skip_oversized(
    units: Sequence[T],
    *,
    item_payload: Callable[[T], dict[str, Any]],
    build: Callable[[Sequence[T]], dict[str, Any]],
) -> list[T]:
    """Drop the units that alone exceed the payload bound, keeping the others.

    Detection degrades per unit, as ``document.text.repair_unicode@1``'s
    detection does (#1118 D4): one unusable page never suppresses the needs of
    the rest, and nothing is ever split or computed locally instead.
    """
    empty = serialized_bytes(build(()))
    kept: list[T] = []
    for unit in units:
        if empty + serialized_bytes(item_payload(unit)) > MAX_PAYLOAD_BYTES:
            logger.warning(
                "Structure repair detection skipped a unit that alone exceeds "
                "the published request payload bound"
            )
            continue
        kept.append(unit)
    return kept


def _page_items_payload(page: PageItemsInput) -> dict[str, Any]:
    return {
        "page_number": page.page_number,
        "items": [
            {"id": element_id, "bbox": [float(value) for value in bbox]}
            for element_id, bbox in page.items
        ],
    }


def _page_blocks_payload(page: PageBlocksInput) -> dict[str, Any]:
    return {
        "page_number": page.page_number,
        "target_ids": list(page.target_ids),
        "blocks": [block_payload(block) for block in page.blocks],
    }


def layout_evidence(
    inputs: LayoutRepairInputs, *, toolbox: ToolboxConfig
) -> LayoutRepairEvidence | None:
    """Collect the four layout detections' evidence with ``dry_run=True``.

    Each detection is one bounded call family over the pages that can produce
    it: ``xycut_order`` over the pages with at least two positioned elements,
    ``join_tail`` over the pages with at least two text blocks, and
    ``chunk_verse``/``extract_line_numbers`` over every page's text blocks.
    A refused or unavailable capability returns ``None`` for the whole set, and
    the caller emits no layout need: there is no local fallback (#1119).
    Authority, cancellation and contract-violation errors propagate.
    """
    if not inputs.pages:
        return None
    reading_pages, reading_keys = _reading_order_pages(inputs)
    tail_pages, tail_keys = _tail_join_pages(inputs)
    reading_pages = _skip_oversized(
        reading_pages,
        item_payload=_page_items_payload,
        build=lambda batch: xycut_order_request(batch, dry_run=True),
    )
    tail_pages = _skip_oversized(
        tail_pages,
        item_payload=_page_blocks_payload,
        build=lambda batch: join_tail_request(batch, dry_run=True),
    )
    all_blocks = _skip_oversized(
        [block for page in inputs.pages for block in page.blocks],
        item_payload=block_payload,
        build=lambda batch: chunk_verse_request(batch, dry_run=True),
    )
    try:
        reading_order = _reading_order_evidence(
            reading_pages, keys=reading_keys, toolbox=toolbox
        )
        tail_join = _tail_join_evidence(tail_pages, keys=tail_keys, toolbox=toolbox)
        verse = _verse_split_counts(all_blocks, toolbox=toolbox)
        line_numbers = _line_number_counts(all_blocks, toolbox=toolbox)
    except PROPAGATING_ERRORS:
        raise
    except (ToolboxError, ValueError) as exc:
        logger.warning("Structure repair detection refused: {}", exc)
        return None

    pages: dict[int | None, PageLayoutEvidence] = {}
    for page in inputs.pages:
        page_ids = [block.id for block in page.blocks]
        pages[page.page_number] = PageLayoutEvidence(
            reading_order=reading_order.get(page.page_number),
            verse_chunks={
                element_id: verse[element_id]
                for element_id in page_ids
                if element_id in verse
            },
            line_numbers={
                element_id: line_numbers[element_id]
                for element_id in page_ids
                if element_id in line_numbers
            },
            tail_join=tail_join.get(page.page_number),
        )
    return LayoutRepairEvidence(pages=pages)


def document_layout_evidence(
    manifest: ProcessingManifest,
    *,
    page_sizes: dict[int, tuple[float | None, float | None]],
    toolbox: ToolboxConfig | None,
) -> LayoutRepairEvidence | None:
    """The layout detection evidence for ``manifest``, or ``None``.

    One line for the builder: it selects the inputs the detectors use and makes
    the capability's bounded ``dry_run=True`` calls, the same way the
    legacy-Unicode detection does (#1118), so the detectors stay pure and
    consume plain evidence. Without a ``toolbox`` to call there is no evidence
    and no layout need.
    """
    if toolbox is None:
        return None
    return layout_evidence(
        layout_repair_inputs(pages_by_number(manifest.elements), page_sizes=page_sizes),
        toolbox=toolbox,
    )


__all__ = [
    "document_layout_evidence",
    "layout_evidence",
]
