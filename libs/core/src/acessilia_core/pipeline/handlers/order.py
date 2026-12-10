"""Deterministic handlers that reorder a page's elements.

``skeleton-order`` follows the secondary provider's reading order (a
Dr.DocBench rule, calibrated on docling + mineru); ``xycut-order`` applies
XY-cut to the elements' boxes. Moved verbatim from the PDDL orchestrator
(#402, phase 3, step 6). Since #1119 (C-04, ``D-F2-1`` Option A) the XY-cut
permutation is computed by the Toolbox's ``document.structure.repair@1``
capability, and ``skeleton-order`` stays out of it (a distinct method, over the
secondary provider's own order).
"""

from __future__ import annotations

from collections.abc import Sequence

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import t
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.manifest.toolbox_structure_repair import (
    PageItemsInput,
    PageOrder,
    call_operation,
    xycut_order,
)
from acessilia_core.pipeline.elements import _element_bbox
from acessilia_core.pipeline.handlers.common import (
    _missing_obligation,
    _target_elements,
)
from acessilia_core.pipeline.handlers.messages import (
    MSG_SKELETON_APPLIED,
    MSG_SKELETON_CONFIRMED,
    MSG_SKELETON_NO_MATCH,
    MSG_XYCUT_APPLIED,
    MSG_XYCUT_NONE,
)
from acessilia_core.pipeline.secondary import _pair_block, _secondary_or_failure
from docstruct.fusion.skeleton import (
    DEFAULT_MIN_SKELETON_MATCH as _MIN_SKELETON_MATCH,
    skeleton_reading_order,
)


def _handle_skeleton_order_method(
    manifest: ProcessingManifest, obligation_id: str
) -> MethodResult:
    """Follow the secondary provider's reading order (MinerU skeleton).

    Page elements are paired with the secondary blocks by position (falling
    back to text); paired elements take the skeleton order and unpaired ones
    stay right after the element that preceded them. A page with fewer than
    half its elements paired is left alone.
    """
    elements = _target_elements(manifest, obligation_id)
    if not elements:
        return _missing_obligation(obligation_id)
    secondary, failure = _secondary_or_failure(manifest)
    if failure is not None:
        return failure
    assert secondary is not None

    by_page: dict[int, list[ManifestElement]] = {}
    for element in elements:
        if element.page_number is not None:
            by_page.setdefault(element.page_number, []).append(element)

    reordered: set[int] = set()
    confirmed: set[int] = set()
    for page_number, page_elements in by_page.items():
        current = sorted(page_elements, key=lambda element: element.reading_order)
        skeleton = secondary.pages.get(page_number, [])
        used: set[int] = set()
        keys: dict[int, int] = {}
        for index, element in enumerate(current):
            match = _pair_block(element, manifest, skeleton, secondary, used)
            if match is not None:
                used.add(match)
                keys[index] = match
        order = skeleton_reading_order(
            len(current), keys, min_match_ratio=_MIN_SKELETON_MATCH
        )
        if order is None:
            continue
        if _apply_page_order(current, order):
            reordered.add(page_number)
        else:
            confirmed.add(page_number)

    if not reordered and not confirmed:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_SKELETON_NO_MATCH),
        )
    _refresh_page_element_ids(manifest, reordered)
    parts = []
    if reordered:
        parts.append(
            t(MSG_SKELETON_APPLIED).format(
                pages=", ".join(map(str, sorted(reordered)))
            )
        )
    if confirmed:
        parts.append(
            t(MSG_SKELETON_CONFIRMED).format(
                pages=", ".join(map(str, sorted(confirmed)))
            )
        )
    return MethodResult(
        success=True,
        validated=True,
        message="; ".join(parts),
    )


def _apply_page_order(current: list[ManifestElement], order: list[int]) -> bool:
    """Reassign the reading-order slots of ``current`` following ``order``.

    ``order[i]`` is the index in ``current`` of the element that goes to the
    i-th slot. Returns whether anything moved.
    """
    if order == list(range(len(current))):
        return False
    slots = sorted(element.reading_order for element in current)
    for slot, index in zip(slots, order):
        current[index].reading_order = slot
    return True


def _refresh_page_element_ids(
    manifest: ProcessingManifest, page_numbers: set[int]
) -> None:
    manifest.elements.sort(key=lambda element: element.reading_order)
    for page in manifest.pages:
        if page.page_number in page_numbers:
            page.element_ids = [
                element.id
                for element in manifest.elements
                if element.page_number == page.page_number
            ]


def _xycut_page_inputs(
    manifest: ProcessingManifest, elements: list[ManifestElement]
) -> tuple[list[PageItemsInput], dict[int, list[ManifestElement]]]:
    """Each page's XY-cut request group, and its elements in current order.

    Only elements with a normalized box can be reordered, and a page needs at
    least two of them: with one, there is no order to refine.
    """
    by_page: dict[int, list[ManifestElement]] = {}
    for element in elements:
        if element.page_number is not None:
            by_page.setdefault(element.page_number, []).append(element)

    inputs: list[PageItemsInput] = []
    current_pages: dict[int, list[ManifestElement]] = {}
    for page_number, page_elements in by_page.items():
        positioned = sorted(
            (
                (element, box)
                for element in page_elements
                if (box := _element_bbox(element, manifest)) is not None
            ),
            key=lambda pair: pair[0].reading_order,
        )
        if len(positioned) < 2:
            continue
        current_pages[page_number] = [element for element, _ in positioned]
        inputs.append(
            PageItemsInput(
                page_number=page_number,
                items=tuple((element.id, box) for element, box in positioned),
            )
        )
    return inputs, current_pages


def _apply_xycut_orders(
    orders: Sequence[PageOrder],
    current_pages: dict[int, list[ManifestElement]],
) -> set[int]:
    """Apply each page's permutation to its elements' reading-order slots.

    A permutation that does not name exactly the page's current ids -- same
    length, same set -- is stale (the manifest changed after the call) and is
    dropped rather than applied. The parser already refuses a non-permutation
    of the submitted ids; this is the second guard, on the manifest as it is
    now.
    """
    reordered: set[int] = set()
    for order in orders:
        current = current_pages.get(order.page_number)
        if current is None:
            continue
        index_by_id = {element.id: index for index, element in enumerate(current)}
        if len(order.ordered_ids) != len(current) or set(order.ordered_ids) != set(
            index_by_id
        ):
            continue
        slots = [index_by_id[element_id] for element_id in order.ordered_ids]
        if _apply_page_order(current, slots):
            reordered.add(order.page_number)
    return reordered


def _handle_xycut_order_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Apply XY-cut reading order to the evidenced page elements.

    ``document.structure.repair@1``'s ``xycut_order`` operation computes the
    permutation of each page's positioned elements (#1119, C-04) and refuses a
    result that is not an exact permutation of the ids it received; this
    handler maps it back onto the elements' reading-order slots. A capability
    that refuses or is unavailable reports the method's existing no-change
    result.
    """
    elements = _target_elements(manifest, obligation_id)
    if not elements:
        return _missing_obligation(obligation_id)

    inputs, current_pages = _xycut_page_inputs(manifest, elements)
    orders = (
        call_operation(lambda: xycut_order(inputs, toolbox=config.toolbox))
        if inputs
        else None
    )
    reordered_pages = _apply_xycut_orders(orders, current_pages) if orders else set()
    if not reordered_pages:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_XYCUT_NONE),
        )

    _refresh_page_element_ids(manifest, reordered_pages)
    return MethodResult(
        success=True,
        validated=True,
        message=t(MSG_XYCUT_APPLIED).format(
            pages=", ".join(map(str, sorted(reordered_pages)))
        ),
    )
