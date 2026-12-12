"""Heading-hierarchy gap evidence: F1a facts, or the structure-repair capability.

Two sources answer the same question, and this module picks between them:

- ``bootstrap_facts.heading_gaps``, published by the extraction (#804 F1a);
- ``detect_heading_gaps`` of ``document.structure.repair@1`` (#1119, C-04 of the
  accepted F2/F3 design, ``D-F2-1`` Option A), published exactly for the
  post-layout and post-splice paths the bootstrap facts cannot cover.

Facts win while they still correlate with the manifest's elements; otherwise
the capability is asked. Nothing is computed locally: ``docstruct.sections``
is no longer imported here, and a Toolbox that is absent or refuses means no
heading-gap need, never a local fallback (#804 MG-07).

Correlation is the F1a guard, unchanged (#804 F1a RV-02, ADR-0032: correlate
beyond the target id): a fact or answer naming an element this document no
longer has, or a level its element no longer reports, is not projected.
"""

from __future__ import annotations

from collections.abc import Sequence

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ManifestElement
from acessilia_core.manifest.structure_repair_wire import HeadingGap, HeadingInput
from acessilia_core.manifest.toolbox_bootstrap_facts import HeadingGapFact
from acessilia_core.manifest.toolbox_structure_repair import (
    call_operation,
    detect_heading_gaps,
)
from acessilia_sdk.toolbox.recovery import is_automatic_recovery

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
    """Whether every gap still names an actual heading at its reported level."""
    by_id = {element.id: element for element in elements}
    for gap in gaps:
        element = by_id.get(gap.element_id)
        if element is None or element.type not in HEADING_TYPES:
            return False
        effective_level = 1 if element.type == "title" else element.hierarchy_level
        if effective_level != gap.current_level:
            return False
    return True


def _detected(
    elements: Sequence[ManifestElement], *, toolbox: ToolboxConfig | None
) -> tuple[HeadingGap, ...]:
    """The capability's gaps, or none when it cannot be asked or declines."""
    if toolbox is None:
        return ()
    if is_automatic_recovery():
        # A resumed run rebuilding from a retained extraction must not submit a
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
    heading_gap_facts: Sequence[HeadingGapFact] | None,
    *,
    toolbox: ToolboxConfig | None,
) -> tuple[HeadingGap, ...]:
    """The heading gaps to project: correlating F1a facts, else the capability."""
    if heading_gap_facts is not None:
        from_facts = tuple(
            HeadingGap(fact.element_id, fact.previous_level, fact.current_level)
            for fact in heading_gap_facts
        )
        if correlates(elements, from_facts):
            return from_facts
        logger.debug(
            "Bootstrap heading-gap facts no longer correlate with this document; "
            "asking the structure-repair capability"
        )
    return _detected(elements, toolbox=toolbox)


__all__ = [
    "HEADING_TYPES",
    "correlates",
    "heading_gap_evidence",
    "headings_in_reading_order",
]
