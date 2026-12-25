"""Heading-hierarchy gap evidence: known facts, or the structure-repair capability.

Two answers to the same question, and this module picks between them:

- the facts ``document.structure.arrange@1`` reported with the document it
  arranged (#804 F1a), verified there against that very document;
- ``detect_heading_gaps`` of ``document.structure.repair@1`` (#1119, C-04 of the
  accepted F2/F3 design, ``D-F2-1`` Option A), for a document changed since.

Nothing is computed locally: ``docstruct.sections`` is no longer imported here,
and a structure-repair capability that is absent or refuses means no
heading-gap need, never a local fallback (#804 MG-07).

An answer is adopted only while it correlates (ADR-0032): one naming an element
this document does not have, or levels its headings do not have, is not
projected.
"""

from __future__ import annotations

from collections.abc import Sequence

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ManifestElement
from acessilia_core.manifest.structure_repair_wire import HeadingGap, HeadingInput
from acessilia_core.manifest.toolbox_structure_repair import (
    call_operation,
    detect_heading_gaps,
)
from acessilia_sdk.toolbox.recovery import may_submit

#: The element types the heading sequence carries; a title is level 1.
HEADING_TYPES = frozenset({"title", "heading"})


def headings_in_reading_order(
    elements: Sequence[ManifestElement],
) -> tuple[HeadingInput, ...]:
    """The document's headings, in reading order, as the capability reads them."""
    return tuple(
        HeadingInput(
            id=element.id,
            type=element.type,
            hierarchy_level=element.hierarchy_level,
        )
        for element in sorted(elements, key=lambda item: item.reading_order)
        if element.type in HEADING_TYPES
    )


def correlates(
    elements: Sequence[ManifestElement], gaps: Sequence[HeadingGap]
) -> bool:
    """Whether every gap names a heading at its level, after a heading at the other.

    Which levels break the hierarchy is the capability's answer; the levels
    themselves are the document's. The first heading comes after level 0.
    """
    around: dict[str, tuple[int, int]] = {}
    previous = 0
    for heading in headings_in_reading_order(elements):
        level = 1 if heading.type == "title" else heading.hierarchy_level
        around[heading.id] = (previous, level)
        previous = level
    return all(
        around.get(gap.element_id) == (gap.previous_level, gap.current_level)
        for gap in gaps
    )


def _detected(
    elements: Sequence[ManifestElement], *, toolbox: ToolboxConfig | None
) -> tuple[HeadingGap, ...]:
    """The capability's gaps, or none when it cannot be asked or declines."""
    if toolbox is None:
        return ()
    if not may_submit("document.structure.repair"):
        # A recovery without a permission to repeat calls must not submit a
        # new operation; the layout detection's recovery marker already keeps
        # the payload out of the cache (#1142).
        logger.debug("Heading-gap detection skipped during automatic recovery")
        return ()
    headings = headings_in_reading_order(elements)
    if not headings:
        return ()
    gaps = call_operation(lambda: detect_heading_gaps(headings, toolbox=toolbox))
    if gaps is None:
        return ()
    if not correlates(elements, gaps):
        logger.warning(
            "Structure repair detect_heading_gaps answered for headings this "
            "manifest no longer has; the answer is dropped"
        )
        return ()
    return gaps


def heading_gap_evidence(
    elements: Sequence[ManifestElement],
    known_gaps: Sequence[HeadingGap] | None,
    *,
    toolbox: ToolboxConfig | None,
) -> tuple[HeadingGap, ...]:
    """The heading gaps to project: the arrangement's facts, else the capability's."""
    if known_gaps is not None:
        return tuple(known_gaps)
    return _detected(elements, toolbox=toolbox)


__all__ = [
    "HEADING_TYPES",
    "correlates",
    "heading_gap_evidence",
    "headings_in_reading_order",
]
