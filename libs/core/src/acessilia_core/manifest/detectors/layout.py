"""Per-page geometric and textual layout detectors for manifest needs.

The four computations these detectors report used to run here, over
``docstruct.fusion.{xycut,verse,line_numbers,tailjoin}``. Since #1119 (C-04 of
the accepted F2/F3 design for #804) the Toolbox computes them, in the single
``document.structure.repair@1`` capability (``D-F2-1`` Option A), and this
module only projects the published evidence into
:class:`~acessilia_core.manifest.detectors.types.NeedCandidate` values:

1. :func:`layout_repair_inputs` selects, purely from the manifest elements,
   exactly what the capability must see: the positioned elements whose
   XY-cut order a page may need, and the page's text blocks for verse,
   line-number and tail-join detection.
2. ``acessilia_core.manifest.toolbox_structure_repair.layout_evidence``
   sends those inputs in bounded, ``dry_run=True`` calls (detection feeds the
   plan; nothing is applied) and returns the parsed
   :class:`LayoutRepairEvidence`.
3. :func:`detect_page_layout_needs` and the four ``detect_*_need`` functions
   project that evidence. Without evidence -- no Toolbox configured, a
   capability that is unavailable or refuses, or a page group the request
   bounds excluded -- they emit no need: there is no local ``docstruct``
   fallback (fail closed).

The evidence is correlated before it is projected: an ``ordered_ids`` that is
not a permutation of the page's current positioned ids, a plan naming an
element the page no longer has, or a survivor that is gone no longer describes
this document, so the corresponding need is not emitted (ADR-0032: correlate
beyond the target id; the same rule the F1a facts guard applies).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from acessilia_core.manifest.detectors.types import (
    NeedCandidate,
    PageSizes,
    normalized_element_bbox,
)
from acessilia_core.manifest.models import ManifestElement
from acessilia_core.manifest.structure_repair_wire import BlockInput

_NON_TEXT_ELEMENT_TYPES = frozenset({"formula", "table", "picture"})
_ROLE_BY_TYPE = {
    "page_header": "header",
    "page_footer": "footer",
    "page_number": "page_number",
}

#: ``metadata["slide_role"]`` that ``document.structure.arrange@1`` gives the
#: heading opening each slide.
_SLIDE_HEADING = "slide_heading"

BBox4 = tuple[float, float, float, float]


def is_slide_heading(element: ManifestElement) -> bool:
    """Whether ``element`` is the H2 that opens its slide."""
    return element.metadata.get("slide_role") == _SLIDE_HEADING


@dataclass(frozen=True)
class PositionedInput:
    """One element the page's XY-cut reading order may move."""

    id: str
    bbox: BBox4


@dataclass(frozen=True)
class PageLayoutInput:
    """What one page contributes to the capability, in manifest order.

    ``wire_page_number`` is the ``page_number`` the request carries: the
    manifest's own, or a synthetic one for the group of elements the manifest
    left unnumbered (the contract requires ``page_number >= 1`` and unique
    values), so that group keeps being detected as it was before #1119.
    """

    page_number: int | None
    wire_page_number: int
    positioned: tuple[PositionedInput, ...]
    blocks: tuple[BlockInput, ...]


@dataclass(frozen=True)
class LayoutRepairInputs:
    """Every page's inputs, the request material for all four detections."""

    pages: tuple[PageLayoutInput, ...]


@dataclass(frozen=True)
class ReadingOrderEvidence:
    """``xycut_order`` evidence for one page, a permutation of its positioned ids."""

    changed: bool
    ordered_ids: tuple[str, ...]


@dataclass(frozen=True)
class TailJoinEvidence:
    """``join_tail`` evidence for one page: the plan, or ``changed=False``."""

    changed: bool
    position: str | None
    survivor_id: str | None
    removed_ids: tuple[str, ...]
    before_count: int
    after_count: int


@dataclass(frozen=True)
class PageLayoutEvidence:
    """The capability's evidence for one page, per operation.

    An operation the page made no call for (too few positioned elements, no
    text blocks) leaves its field ``None``/empty, and its detector emits
    nothing -- exactly the condition under which the retired local
    computation also found nothing to report.
    """

    reading_order: ReadingOrderEvidence | None = None
    #: Text block id -> chunks the capability would split it into.
    verse_chunks: Mapping[str, int] = field(default_factory=dict)
    #: Text block id -> marginal line numbers the capability would extract.
    line_numbers: Mapping[str, int] = field(default_factory=dict)
    tail_join: TailJoinEvidence | None = None


@dataclass(frozen=True)
class LayoutRepairEvidence:
    """The four detections' evidence, keyed by the manifest's page number."""

    pages: Mapping[int | None, PageLayoutEvidence] = field(default_factory=dict)


def pages_by_number(
    elements: list[ManifestElement],
) -> dict[int | None, list[ManifestElement]]:
    """The elements grouped by page, in manifest order, ``None`` included."""
    by_page: dict[int | None, list[ManifestElement]] = {}
    for element in elements:
        by_page.setdefault(element.page_number, []).append(element)
    return by_page


def text_blocks_of(page_elements: list[ManifestElement]) -> list[ManifestElement]:
    """The page's text elements: the ones the text detectors may target."""
    return [
        item
        for item in page_elements
        if item.text and item.type not in _NON_TEXT_ELEMENT_TYPES
    ]


def block_inputs(
    text_elements: list[ManifestElement],
    page_sizes: PageSizes | None,
) -> tuple[BlockInput, ...]:
    """The page's text elements as the capability's ``BlockItem`` values."""
    return tuple(
        BlockInput(
            id=item.id,
            type=item.type,
            role=_ROLE_BY_TYPE.get(item.type),
            text=item.text or "",
            bbox=normalized_element_bbox(item, page_sizes),
        )
        for item in text_elements
    )


def positioned_inputs(
    page_elements: list[ManifestElement],
    page_sizes: PageSizes | None,
) -> tuple[PositionedInput, ...]:
    """The elements XY-cut may reorder, in the page's current reading order.

    A slide's own heading opens the slide whatever its box, folding on or off:
    a picture whose crop grew above-left of it would otherwise be read first
    (slides.py, ``_absorb_near_pictures``). The deck title has no box, so it is
    never positioned.
    """
    positioned = [
        (item, box)
        for item in page_elements
        if (box := normalized_element_bbox(item, page_sizes)) is not None
        and not is_slide_heading(item)
    ]
    if len(positioned) <= 1:
        return ()
    positioned.sort(key=lambda pair: pair[0].reading_order)
    return tuple(PositionedInput(id=item.id, bbox=box) for item, box in positioned)


def wire_page_numbers(
    page_keys: Iterable[int | None],
) -> dict[int | None, int]:
    """A ``document.structure.repair@1`` ``page_number`` per page group.

    Real page numbers keep their own value; the unnumbered group, when the
    manifest has one, takes the first number above every real page. The
    contract requires ``page_number >= 1`` and unique values, and the group
    keeps being detected as it was before #1119.
    """
    keys = list(page_keys)
    real = sorted(key for key in keys if key is not None)
    next_number = (real[-1] if real else 0) + 1
    return {key: (next_number if key is None else key) for key in keys}


def layout_repair_inputs(
    by_page: Mapping[int | None, list[ManifestElement]],
    *,
    page_sizes: PageSizes | None,
) -> LayoutRepairInputs:
    """Select the per-page inputs of the four layout detections."""
    wire_numbers = wire_page_numbers(by_page)
    pages: list[PageLayoutInput] = []
    for page_number, page_elements in by_page.items():
        text_elements = text_blocks_of(page_elements)
        pages.append(
            PageLayoutInput(
                page_number=page_number,
                wire_page_number=wire_numbers[page_number],
                positioned=positioned_inputs(page_elements, page_sizes),
                blocks=block_inputs(text_elements, page_sizes),
            )
        )
    return LayoutRepairInputs(pages=tuple(pages))


def detect_reading_order_need(
    page_number: int | None,
    page_elements: list[ManifestElement],
    *,
    page_sizes: PageSizes | None,
    evidence: ReadingOrderEvidence | None,
) -> NeedCandidate | None:
    """Detect when the capability's XY-Cut order differs from the current one."""
    if evidence is None:
        return None
    positioned_pairs = [
        (item, box)
        for item in page_elements
        if (box := normalized_element_bbox(item, page_sizes)) is not None
        and not is_slide_heading(item)
    ]
    if len(positioned_pairs) <= 1:
        return None
    positioned_pairs.sort(key=lambda pair: pair[0].reading_order)
    current = [item for item, _ in positioned_pairs]
    current_ids = [item.id for item in current]
    if not evidence.changed or sorted(evidence.ordered_ids) != sorted(current_ids):
        # A permutation of another id set no longer describes this page.
        return None
    return NeedCandidate(
        "refine-reading-order",
        current,
        {
            "page_number": page_number,
            "order_before": current_ids,
            "order_after": list(evidence.ordered_ids),
        },
    )


def _page_total(
    text_elements: list[ManifestElement], counts: Mapping[str, int]
) -> int:
    """The capability's count over this page's own text elements, summed.

    Evidence keyed by an element another page owns never contributes: a stale
    element id must not raise a need here, the same correlation rule the
    reading-order and tail-join detectors apply.
    """
    page_ids = {item.id for item in text_elements}
    return sum(value for element_id, value in counts.items() if element_id in page_ids)


#: The counted detections: need kind, and the evidence key the caller expects
#: (``docs``/``#612`` keep both shapes stable).
_COUNTED_NEEDS: tuple[tuple[str, str], ...] = (
    ("chunk-verse", "chunks"),
    ("extract-line-numbers", "count"),
)


def detect_counted_page_needs(
    text_elements: list[ManifestElement],
    *,
    verse_chunks: Mapping[str, int],
    line_numbers: Mapping[str, int],
) -> list[NeedCandidate]:
    """The page's counted detections: verse/record chunks and marginal numbers.

    One function for both because they read the same evidence the same way --
    the capability's per-block count, summed over this page's own blocks -- and
    differ only in the need kind and the evidence key. Each is emitted on its
    own condition, so a page may need either, both or neither.
    """
    counts = {"chunks": verse_chunks, "count": line_numbers}
    found: list[NeedCandidate] = []
    for kind, key in _COUNTED_NEEDS:
        total = _page_total(text_elements, counts[key])
        if total:
            found.append(NeedCandidate(kind, text_elements, {key: total}))
    return found


def detect_tail_join_need(
    text_elements: list[ManifestElement],
    *,
    evidence: TailJoinEvidence | None,
) -> NeedCandidate | None:
    """Detect short trailing blocks (headers, footers, page numbers) to join."""
    if evidence is None or not evidence.changed or evidence.survivor_id is None:
        return None
    tail_ids = {evidence.survivor_id, *evidence.removed_ids}
    by_id = {item.id: item for item in text_elements}
    if evidence.survivor_id not in by_id or any(
        removed not in by_id for removed in evidence.removed_ids
    ):
        # The plan names an element this page no longer has.
        return None
    tail_targets = [item for item in text_elements if item.id in tail_ids]
    return NeedCandidate(
        "join-tail-blocks",
        tail_targets,
        {
            "position": evidence.position,
            "before_count": evidence.before_count,
            "after_count": evidence.after_count,
        },
    )


def detect_page_layout_needs(
    by_page: dict[int | None, list[ManifestElement]],
    *,
    page_sizes: PageSizes | None,
    evidence: LayoutRepairEvidence | None = None,
) -> list[NeedCandidate]:
    """Project the capability's per-page evidence into layout needs.

    ``evidence`` is what
    ``acessilia_core.manifest.toolbox_structure_repair.layout_evidence``
    collected before planning. ``None`` -- no Toolbox configured, or a
    capability that could not be reached -- yields no need at all: the Core no
    longer computes any of these detections itself (#1119).
    """
    if evidence is None:
        return []
    candidates: list[NeedCandidate] = []
    for page_number, page_elements in by_page.items():
        page_evidence = evidence.pages.get(page_number)
        if page_evidence is None:
            continue
        reading_order = detect_reading_order_need(
            page_number,
            page_elements,
            page_sizes=page_sizes,
            evidence=page_evidence.reading_order,
        )
        if reading_order is not None:
            candidates.append(reading_order)

        text_elements = text_blocks_of(page_elements)
        if not text_elements:
            continue
        candidates.extend(
            detect_counted_page_needs(
                text_elements,
                verse_chunks=page_evidence.verse_chunks,
                line_numbers=page_evidence.line_numbers,
            )
        )
        tail_join = detect_tail_join_need(
            text_elements, evidence=page_evidence.tail_join
        )
        if tail_join is not None:
            candidates.append(tail_join)
    return candidates


__all__ = [
    "BBox4",
    "BlockInput",
    "LayoutRepairEvidence",
    "LayoutRepairInputs",
    "PageLayoutEvidence",
    "PageLayoutInput",
    "PositionedInput",
    "ReadingOrderEvidence",
    "TailJoinEvidence",
    "block_inputs",
    "detect_counted_page_needs",
    "detect_page_layout_needs",
    "detect_reading_order_need",
    "detect_tail_join_need",
    "layout_repair_inputs",
    "pages_by_number",
    "positioned_inputs",
    "text_blocks_of",
    "wire_page_numbers",
]
