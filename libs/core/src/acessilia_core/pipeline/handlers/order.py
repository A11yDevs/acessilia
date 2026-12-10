"""Deterministic handlers that reorder a page's elements.

``skeleton-order`` follows the secondary provider's reading order (a
Dr.DocBench rule, calibrated on docling + mineru); ``xycut-order`` applies
XY-cut to the elements' boxes. Moved verbatim from the PDDL orchestrator
(#402, phase 3, step 6).

XY-cut is the Toolbox's ``document.structure.repair@1`` since #1119 (C-04,
``D-F2-1`` Option A). ``skeleton-order``'s comparison is the Toolbox's
``document.fusion.compare@1`` since #1130 (C-05, ``D-F2-3``):
``operation="skeleton_order"`` carries the page as the manifest has it and the
secondary provider's own order, and returns the permutation. The Core only
applies it -- the reading-order slots, the ids of the touched pages and every
failure/message stay here.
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
from acessilia_core.pipeline.fusion_compare_answers import SkeletonPage
from acessilia_core.pipeline.fusion_compare_evidence import decide, failure_result
from acessilia_core.pipeline.fusion_compare_wire import (
    PageInput,
    element_payload,
    manifest_page_size,
    page_input,
    raw_element_payload,
    recorded_page_size,
)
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
from acessilia_core.pipeline.secondary import (
    _secondary_or_failure,
    _SecondaryExtraction,
)
from acessilia_core.pipeline.toolbox_fusion_compare import (
    compare_context,
    compare_operation,
)
from acessilia_core.ports import RunPorts


def _handle_skeleton_order_method(
    manifest: ProcessingManifest,
    obligation_id: str,
    *,
    config: CoreConfig,
    ports: RunPorts,
) -> MethodResult:
    """Follow the secondary provider's reading order (MinerU skeleton).

    ``document.fusion.compare@1``'s ``skeleton_order`` pairs the page's
    elements with the secondary blocks by position (falling back to text) and
    returns the order they take; unpaired elements stay right after the element
    that preceded them. The Core applies the permutation of a ``reordered``
    page, records a ``confirmed`` one, and leaves an ``insufficient_match``
    page alone, exactly as the local rule did. A capability that refuses or is
    unavailable fails the method: no local computation stands in for it.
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
    current_pages = {
        page: sorted(page_elements, key=lambda element: element.reading_order)
        for page, page_elements in by_page.items()
    }
    outcome = compare_operation(
        _skeleton_page_inputs(manifest, secondary, current_pages),
        operation="skeleton_order",
        context=compare_context(
            manifest,
            primary_provider=_primary_provider(manifest),
            secondary_provider=secondary.provider,
        ),
        toolbox=config.toolbox,
        ports=ports,
        target_id=obligation_id,
        target_ids=_page_targets(current_pages),
    )
    if outcome.failure is not None:
        return failure_result(
            manifest,
            obligation_id,
            outcome,
            ports=ports,
            data_dir=config.paths.data_dir,
        )

    reordered, confirmed = _apply_skeleton_answers(current_pages, outcome.pages)
    state, reason = _skeleton_state(reordered, confirmed)
    artifact = decide(
        manifest,
        obligation_id,
        outcome,
        applied=state,
        reason=reason,
        applied_detail={
            "reordered_pages": sorted(reordered),
            "confirmed_pages": sorted(confirmed),
        },
        ports=ports,
        data_dir=config.paths.data_dir,
    )
    if not reordered and not confirmed:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_SKELETON_NO_MATCH),
            artifacts=[artifact],
        )
    _refresh_page_element_ids(manifest, reordered)
    return MethodResult(
        success=True,
        validated=True,
        message=_skeleton_message(reordered, confirmed),
        artifacts=[artifact],
    )


def _primary_provider(manifest: ProcessingManifest) -> str:
    """The provider the manifest was extracted by: the run's provenance."""
    return str((manifest.extractor.configuration or {}).get("toolbox_provider") or "")


def _skeleton_page_inputs(
    manifest: ProcessingManifest,
    secondary: _SecondaryExtraction,
    current_pages: dict[int, list[ManifestElement]],
) -> list[PageInput]:
    """One request page per page of the obligation's targets.

    The primary side is the page as the manifest carries it and the secondary
    side is the provider's own order, whole; the page geometry travels with
    each side, because the pairing normalizes their boxes with it.
    """
    return [
        page_input(
            page_number,
            primary=[
                element_payload(element, page_number=page_number)
                for element in current
            ],
            secondary=[
                raw_element_payload(block, page_number=page_number)
                for block in secondary.pages.get(page_number, [])
            ],
            primary_size=manifest_page_size(manifest, page_number),
            secondary_size=recorded_page_size(secondary.sizes, page_number),
        )
        for page_number, current in current_pages.items()
    ]


def _skeleton_message(reordered: set[int], confirmed: set[int]) -> str:
    """The method's message for the pages it reordered and the ones it confirmed."""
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
    return "; ".join(parts)


def _page_targets(
    current_pages: dict[int, list[ManifestElement]],
) -> dict[int, tuple[str, ...]]:
    """The ids each page's decision covers (H3): the targets the request carried."""
    return {
        page: tuple(element.id for element in current)
        for page, current in current_pages.items()
    }


def _skeleton_state(reordered: set[int], confirmed: set[int]) -> tuple[str, str | None]:
    """The canonical state and reason code of one ``skeleton_order`` answer.

    An order the Core followed is ``adopted``; an ``insufficient_match`` page is
    a valid domain answer with nothing to apply, so it is ``not_applied``, never
    ``degraded`` (spec §6 forbids it for a valid result).
    """
    if reordered:
        return "adopted", "reordered"
    if confirmed:
        return "adopted", "confirmed"
    return "not_applied", "insufficient_match"


def _apply_skeleton_answers(
    current_pages: dict[int, list[ManifestElement]],
    answers: Sequence[SkeletonPage],
) -> tuple[set[int], set[int]]:
    """Apply each page's permutation; preflight every page before the first.

    The parser already refused an order that is not a permutation of what the
    request carried; this is the second guard, on the manifest as it is now. A
    page whose elements changed since the request is dropped rather than
    reordered, so no half-applied answer reaches the manifest.
    """
    planned: list[tuple[int, list[ManifestElement], list[int]]] = []
    reordered: set[int] = set()
    confirmed: set[int] = set()
    for answer in answers:
        current = current_pages.get(answer.page_number)
        if current is None:
            continue
        index_by_id = {element.id: index for index, element in enumerate(current)}
        if len(answer.ordered_ids) != len(current) or set(answer.ordered_ids) != set(
            index_by_id
        ):
            continue
        if answer.status == "insufficient_match":
            continue
        if answer.status == "confirmed":
            confirmed.add(answer.page_number)
            continue
        slots = [index_by_id[element_id] for element_id in answer.ordered_ids]
        if slots == list(range(len(current))):
            confirmed.add(answer.page_number)
            continue
        planned.append((answer.page_number, current, slots))
    for page_number, current, slots in planned:
        if _apply_page_order(current, slots):
            reordered.add(page_number)
        else:  # pragma: no cover - a moving permutation always moves
            confirmed.add(page_number)
    return reordered, confirmed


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
