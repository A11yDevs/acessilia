"""``document.structure.repair@1`` detection, for the manifest's layout needs.

The Core's four per-page layout detections -- XY-cut reading order, verse
chunking, marginal line numbers and the tail join -- run in the Toolbox since
#1119 (C-04 of the accepted F2/F3 design for #804, ``D-F2-1`` Option A). This
module collects their evidence before planning, with the same capability, the
same request builders and the same parsers the handlers apply with
(:mod:`acessilia_core.manifest.toolbox_structure_repair`), which is what makes
``dry_run`` meaningful: detection and application are one engine, and the flag
says which one a call is.

Three properties shape it:

- **The page is the atomic unit, the batch is bounded.** ``xycut_order``
  answers a permutation per page and ``join_tail`` a plan per page, so a page
  group is never split across requests; the requests themselves are packed up
  to the published array, total-item and payload bounds
  (:func:`acessilia_core.manifest.structure_repair_wire.bounded_requests`), so
  a large document takes several valid requests instead of one refused one.
- **Degradation is per page and explicit.** A page that alone exceeds the
  published bounds is excluded from that detection and reported through an
  ``Observation`` on the elements whose need is lost, the channel
  ``document.text.repair_unicode@1``'s detection already uses (#1118 D4). A
  capability that refuses one call family does not silence the other three:
  each detection is isolated, and the refusal is logged. Nothing is computed
  locally instead.
- **No evidence is a valid answer.** A Toolbox that is absent or refuses
  everything yields no evidence, and the detectors then emit no layout need at
  all: there is no local ``docstruct`` fallback left (#804 MG-07). Authority,
  cancellation and contract-violation errors propagate unconverted.

``detect_heading_gaps`` is published by the same capability but not collected
here: ``D-F2-1`` Option A keeps ``manifest/builder._local_heading_gaps`` behind
the F1a facts correlation guard, unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from acessilia_core.config import ToolboxConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    MSG_OBSERVATION_LAYOUT_DETECTION_BATCH_EXCLUDED,
    MSG_OBSERVATION_LAYOUT_DETECTION_BLOCK_EXCLUDED,
    MSG_OBSERVATION_LAYOUT_DETECTION_RECOVERY_SKIPPED,
)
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
from acessilia_core.manifest.models import Observation, ProcessingManifest
from acessilia_core.manifest.toolbox_structure_repair import (
    PROPAGATING_ERRORS,
    ExcludedUnit,
    PageBlocksInput,
    PageItemsInput,
    execute_requests,
    join_tail_requests,
    line_number_requests,
    parse_chunk_verse,
    parse_extract_line_numbers,
    parse_join_tail,
    parse_xycut_order,
    parser_for_request,
    verse_requests,
    xycut_requests,
)
from acessilia_sdk.toolbox.errors import ToolboxError
from acessilia_sdk.toolbox.recovery import is_automatic_recovery

#: Observation kind emitted when a page alone exceeds the published request
#: bounds of one layout detection (follows the
#: ``UNICODE_REPAIR_BATCH_OVERFLOW_OBSERVATION_KIND`` precedent, #1118).
LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND = "layout-detection-batch-excluded"

#: Observation kind emitted when the four layout detections are skipped
#: because the manifest is being rebuilt from a retained extraction during
#: automatic recovery (#1142): a new Toolbox submission is forbidden, so the
#: skip must stay visible instead of looking identical to an absent Toolbox
#: (payload.py's ``_is_payload_cacheable`` reads this kind to keep the
#: result out of the cache).
LAYOUT_DETECTION_RECOVERY_SKIPPED_OBSERVATION_KIND = "layout-detection-recovery-skipped"


@dataclass(frozen=True)
class LayoutDetection:
    """What the layout detections yielded, and what they could not.

    ``evidence`` is ``None`` when nothing at all could be collected -- no
    Toolbox to call, or every call family refused -- and the detectors then
    emit no need. ``observations`` reports the pages an exclusion cost, so the
    degradation is visible in the manifest instead of swallowed.
    """

    evidence: LayoutRepairEvidence | None
    observations: tuple[Observation, ...] = ()


@dataclass(frozen=True)
class _Exclusion:
    """One unit excluded from one detection, with the elements it affected.

    A unit is a page for ``xycut_order``/``join_tail`` and a single block for
    ``chunk_verse``/``extract_line_numbers``; both are reported through the
    same observation kind, so no detection loses work without a record.
    """

    #: "page" or "block": which granularity was dropped, and how it is reported.
    scope: Literal["page", "block"]
    operation: str
    page_number: int | None
    #: The page number the request used, or 0 for a block.
    wire_page_number: int
    element_ids: tuple[str, ...]
    items: int
    limit: str
    #: Serialized size of the unit that broke the bound, never its content.
    payload_bytes: int


@dataclass
class _Collected:
    """Per-operation results while the four families are collected."""

    reading_order: dict[int | None, ReadingOrderEvidence] = field(default_factory=dict)
    tail_join: dict[int | None, TailJoinEvidence] = field(default_factory=dict)
    verse: dict[str, int] = field(default_factory=dict)
    line_numbers: dict[str, int] = field(default_factory=dict)
    exclusions: list[_Exclusion] = field(default_factory=list)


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


def _collect_reading_order(
    inputs: LayoutRepairInputs, *, toolbox: ToolboxConfig, collected: _Collected
) -> None:
    pages, keys = _reading_order_pages(inputs)
    if not pages:
        return
    bounded = xycut_requests(pages, dry_run=True)
    collected.exclusions.extend(
        _Exclusion(
            scope="page",
            operation="xycut_order",
            page_number=keys.get(unit.page_number) if unit.page_number else None,
            wire_page_number=unit.page_number or 0,
            element_ids=unit.element_ids,
            items=unit.items,
            limit=unit.limit,
            payload_bytes=unit.payload_bytes,
        )
        for unit in bounded.excluded
    )
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="xycut_order",
        dry_run=True,
        parse=parser_for_request(pages, lambda page: str(page.page_number), parse_xycut_order),
    )
    for orders in parsed:
        for order in orders:
            key = keys.get(order.page_number)
            if key is None and order.page_number not in keys:
                continue
            collected.reading_order[key] = ReadingOrderEvidence(
                changed=order.changed, ordered_ids=order.ordered_ids
            )


def _collect_tail_join(
    inputs: LayoutRepairInputs, *, toolbox: ToolboxConfig, collected: _Collected
) -> None:
    pages, keys = _tail_join_pages(inputs)
    if not pages:
        return
    bounded = join_tail_requests(pages, dry_run=True)
    collected.exclusions.extend(
        _Exclusion(
            scope="page",
            operation="join_tail",
            page_number=keys.get(unit.page_number) if unit.page_number else None,
            wire_page_number=unit.page_number or 0,
            element_ids=unit.element_ids,
            items=unit.items,
            limit=unit.limit,
            payload_bytes=unit.payload_bytes,
        )
        for unit in bounded.excluded
    )
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="join_tail",
        dry_run=True,
        parse=parser_for_request(pages, lambda page: str(page.page_number), parse_join_tail),
    )
    for plans in parsed:
        for plan in plans:
            key = keys.get(plan.page_number)
            if key is None and plan.page_number not in keys:
                continue
            collected.tail_join[key] = TailJoinEvidence(
                changed=plan.changed,
                position=plan.position,
                survivor_id=plan.survivor_id,
                removed_ids=plan.removed_ids,
                before_count=plan.before_count,
                after_count=plan.after_count,
            )


def _block_exclusion(operation: str, unit: ExcludedUnit) -> _Exclusion:
    """One block-scoped detection's exclusion, as the same record a page uses."""
    return _Exclusion(
        scope="block",
        operation=operation,
        page_number=unit.page_number,
        wire_page_number=unit.page_number or 0,
        element_ids=unit.element_ids,
        items=unit.items,
        limit=unit.limit,
        payload_bytes=unit.payload_bytes,
    )


def _collect_verse(
    blocks: Sequence[BlockInput], *, toolbox: ToolboxConfig, collected: _Collected
) -> None:
    if not blocks:
        return
    bounded = verse_requests(blocks, dry_run=True)
    collected.exclusions.extend(
        _block_exclusion("chunk_verse", unit) for unit in bounded.excluded
    )
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="chunk_verse",
        dry_run=True,
        parse=parser_for_request(blocks, lambda block: block.id, parse_chunk_verse),
    )
    collected.verse.update(
        {split.id: len(split.chunks) for splits in parsed for split in splits}
    )


def _collect_line_numbers(
    blocks: Sequence[BlockInput], *, toolbox: ToolboxConfig, collected: _Collected
) -> None:
    if not blocks:
        return
    bounded = line_number_requests(blocks, dry_run=True)
    collected.exclusions.extend(
        _block_exclusion("extract_line_numbers", unit) for unit in bounded.excluded
    )
    parsed = execute_requests(
        toolbox,
        bounded.requests,
        operation="extract_line_numbers",
        dry_run=True,
        parse=parser_for_request(blocks, lambda block: block.id, parse_extract_line_numbers),
    )
    collected.line_numbers.update(
        {
            result.id: len(result.line_numbers)
            for results in parsed
            for result in results
            if result.changed
        }
    )


def _softly(operation: str, collect: Any) -> bool:
    """Run one detection's calls, isolating its refusal from the other three.

    A refused or unavailable call family loses its own detection and nothing
    else: the needs of the other three still reach the plan, and the refusal is
    logged with the operation that declined. Authority, cancellation,
    wait-timeout and contract-violation errors propagate: an uncertain
    operation is not a refusal (ADR-0040).
    """
    try:
        collect()
    except PROPAGATING_ERRORS:
        raise
    except (ToolboxError, ValueError) as exc:
        logger.warning("Structure repair {} detection refused: {}", operation, exc)
        return False
    return True


def _page_observation(exclusion: _Exclusion) -> Observation:
    page = (
        str(exclusion.page_number)
        if exclusion.page_number is not None
        else f"unnumbered ({exclusion.wire_page_number})"
    )
    return Observation(
        id=(
            f"observation-{LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND}"
            f"-{exclusion.operation}-{exclusion.wire_page_number:04d}"
        ),
        kind=LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND,
        severity="error",
        message=t(MSG_OBSERVATION_LAYOUT_DETECTION_BATCH_EXCLUDED).format(
            page=page,
            operation=exclusion.operation,
            items=exclusion.items,
            limit=exclusion.limit,
        ),
        target_ids=list(exclusion.element_ids),
        evidence={
            "page_number": exclusion.page_number,
            "operation": exclusion.operation,
            "items": exclusion.items,
            "limit": exclusion.limit,
        },
    )


def _block_observation(element_id: str, entries: Sequence[_Exclusion]) -> Observation:
    """One block the block-scoped detections could not carry, with its sizes.

    Both operations may skip the same block; one record names them together, so
    the block whose verse or line-number need is gone is reported once, with
    the serialized size that broke the bound and never its text.
    """
    operations = sorted({entry.operation for entry in entries})
    payload_bytes = max(entry.payload_bytes for entry in entries)
    limit = sorted({entry.limit for entry in entries})[0]
    return Observation(
        id=(
            f"observation-{LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND}"
            f"-block-{element_id}"
        ),
        kind=LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND,
        severity="error",
        message=t(MSG_OBSERVATION_LAYOUT_DETECTION_BLOCK_EXCLUDED).format(
            element=element_id,
            operations=", ".join(operations),
            payload_bytes=payload_bytes,
            limit=limit,
        ),
        target_ids=[element_id],
        evidence={
            "element_id": element_id,
            "operations": operations,
            "items": max(entry.items for entry in entries),
            "payload_bytes": payload_bytes,
            "limit": limit,
        },
    )


def exclusion_observations(
    exclusions: Sequence[_Exclusion],
) -> tuple[Observation, ...]:
    """One ``layout-detection-batch-excluded`` observation per excluded unit.

    The unit whose detection is lost is reported on the elements it would have
    needed, so the plan and the payload show the degradation instead of a
    document that looks as though the algorithm found nothing. A page is
    reported per operation; a block is reported once, naming every
    block-scoped detection that skipped it.
    """
    observations: list[Observation] = []
    blocks: dict[str, list[_Exclusion]] = {}
    for exclusion in exclusions:
        if exclusion.scope == "block":
            for element_id in exclusion.element_ids:
                blocks.setdefault(element_id, []).append(exclusion)
            continue
        observations.append(_page_observation(exclusion))
    observations.extend(
        _block_observation(element_id, entries) for element_id, entries in blocks.items()
    )
    return tuple(observations)


def layout_evidence(inputs: LayoutRepairInputs, *, toolbox: ToolboxConfig) -> LayoutDetection:
    """Collect the four layout detections' evidence with ``dry_run=True``.

    Each detection is one bounded call family over the pages that can produce
    it: ``xycut_order`` over the pages with at least two positioned elements,
    ``join_tail`` over the pages with at least two text blocks, and
    ``chunk_verse``/``extract_line_numbers`` over every page's text blocks. The
    families are isolated: one refusal loses its own detection, never the other
    three, and a page the bounds cannot carry is reported as an observation.
    """
    collected = _Collected()
    if not inputs.pages:
        return LayoutDetection(evidence=None)
    all_blocks: list[BlockInput] = [block for page in inputs.pages for block in page.blocks]
    outcomes = [
        _softly(
            "xycut_order",
            lambda: _collect_reading_order(inputs, toolbox=toolbox, collected=collected),
        ),
        _softly(
            "join_tail",
            lambda: _collect_tail_join(inputs, toolbox=toolbox, collected=collected),
        ),
        _softly(
            "chunk_verse",
            lambda: _collect_verse(all_blocks, toolbox=toolbox, collected=collected),
        ),
        _softly(
            "extract_line_numbers",
            lambda: _collect_line_numbers(
                all_blocks, toolbox=toolbox, collected=collected
            ),
        ),
    ]
    observations = exclusion_observations(collected.exclusions)
    if not any(outcomes):
        return LayoutDetection(evidence=None, observations=observations)

    pages: dict[int | None, PageLayoutEvidence] = {}
    for page in inputs.pages:
        page_ids = [block.id for block in page.blocks]
        pages[page.page_number] = PageLayoutEvidence(
            reading_order=collected.reading_order.get(page.page_number),
            verse_chunks={
                element_id: collected.verse[element_id]
                for element_id in page_ids
                if element_id in collected.verse
            },
            line_numbers={
                element_id: collected.line_numbers[element_id]
                for element_id in page_ids
                if element_id in collected.line_numbers
            },
            tail_join=collected.tail_join.get(page.page_number),
        )
    return LayoutDetection(
        evidence=LayoutRepairEvidence(pages=pages), observations=observations
    )


def _recovery_skipped_layout_observation() -> Observation:
    return Observation(
        id=f"observation-{LAYOUT_DETECTION_RECOVERY_SKIPPED_OBSERVATION_KIND}",
        kind=LAYOUT_DETECTION_RECOVERY_SKIPPED_OBSERVATION_KIND,
        severity="warning",
        message=t(MSG_OBSERVATION_LAYOUT_DETECTION_RECOVERY_SKIPPED),
        evidence={"reason": "automatic-recovery"},
    )


def document_layout_evidence(
    manifest: ProcessingManifest,
    *,
    page_sizes: dict[int, tuple[float | None, float | None]],
    toolbox: ToolboxConfig | None,
) -> LayoutDetection:
    """The layout detection result for ``manifest``.

    One line for the builder: it selects the inputs the detectors use and makes
    the capability's bounded ``dry_run=True`` calls, the same way the
    legacy-Unicode detection does (#1118), so the detectors stay pure and
    consume plain evidence. Without a ``toolbox`` to call there is no evidence
    and no layout need; what the bounds excluded is always reported.

    A resumed run recovering a retained extraction never reaches the capability:
    the detection is a new, per-page submission, and automatic recovery
    admits none (#1119, #1142), so this degrades the same way an absent
    ``toolbox`` does instead of raising ``ToolboxRecoveryRequired`` out of
    manifest reconstruction. Unlike the absent-``toolbox`` case, the Toolbox
    here is configured and simply barred by recovery, so the skip is not an
    ordinary negative result: a ``layout-detection-recovery-skipped``
    observation marks it, which also keeps the resulting payload out of the
    cache (#1142 correction, RV-01).
    """
    if toolbox is None:
        return LayoutDetection(evidence=None)
    if is_automatic_recovery():
        return LayoutDetection(
            evidence=None, observations=(_recovery_skipped_layout_observation(),)
        )
    return layout_evidence(
        layout_repair_inputs(pages_by_number(manifest.elements), page_sizes=page_sizes),
        toolbox=toolbox,
    )


__all__ = [
    "LAYOUT_DETECTION_BATCH_EXCLUDED_OBSERVATION_KIND",
    "LAYOUT_DETECTION_RECOVERY_SKIPPED_OBSERVATION_KIND",
    "LayoutDetection",
    "document_layout_evidence",
    "exclusion_observations",
    "layout_evidence",
]
