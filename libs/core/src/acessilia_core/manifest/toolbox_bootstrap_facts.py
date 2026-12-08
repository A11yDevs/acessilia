"""Bootstrap facts the Toolbox's structural extraction may publish (#804, F1a).

MG-01 of #804 classifies three computations the bootstrap builder still runs
locally, importing ``docstruct`` algorithms directly instead of consuming a
Toolbox capability: structural identity (``docstruct.fusion.payload.normalize_element_ids``),
refined reading order (``docstruct.geometry.order_reading_items``/``reading_role``)
and heading-hierarchy-gap evidence (``docstruct.sections.find_heading_gaps``).
ADR-0032 reserves document computation to the Toolbox; the Core keeps
admission, page scope, logical identity, projection into observations and
obligations, and the extraction call itself (bootstrap stays in Core).

This module documents the minimal, explicit contract shape Core expects once
a Toolbox capability publishes these facts, and parses it defensively. No
shipped Toolbox revision emits ``BOOTSTRAP_FACTS_KEY`` yet (tracked as a
blocked dependency of #804 F1a); until it does, every field below reads back
``None`` and the builder keeps its current local computation as the
transitional fallback (ADR-0032 principle 7). ``read_bootstrap_facts`` never
raises: a missing, mismatched-version or malformed facts block is treated
exactly like an absent one, so a Toolbox response the builder cannot validate
never silently changes behavior.

See ``docs/architecture/bootstrap-facts-f1a.md`` for the full characterization,
the proposed field shapes and the open decisions (presentation/slide facts are
intentionally out of this version; see that document).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Key the outer Toolbox extraction envelope would carry this under, a
#: sibling of ``document``/``provenance`` -- the same placement already used
#: by ``fusion_evidence``, ``fusion_stats`` and ``secondary_extraction``.
BOOTSTRAP_FACTS_KEY = "bootstrap_facts"

#: The only version this reader accepts; a different one is treated as absent
#: rather than guessed at.
BOOTSTRAP_FACTS_VERSION = 1


@dataclass(frozen=True)
class StructuralIdentityFacts:
    """Evidence that the Toolbox already normalized every element id.

    ``ids_normalized=True`` asserts exactly what
    ``docstruct.fusion.payload.normalize_element_ids`` guarantees: every
    element carries a usable id and each page's ``element_ids`` matches its
    elements. The builder does not call that function again once this holds.
    """

    ids_normalized: bool
    algorithm_version: str


@dataclass(frozen=True)
class ReadingOrderFacts:
    """The refined reading order the Toolbox already computed.

    ``element_ids`` lists every element id exactly once, in final reading
    order -- equivalent to what ``docstruct.geometry.order_reading_items``
    would return from the same boxes and roles. Present only for a response
    to a request that asked for refined order.
    """

    element_ids: tuple[str, ...]
    algorithm_version: str


@dataclass(frozen=True)
class HeadingGapFact:
    """One heading-hierarchy break, equivalent to one ``docstruct.sections.HeadingGap``."""

    element_id: str
    previous_level: int
    current_level: int


@dataclass(frozen=True)
class BootstrapFacts:
    """The bootstrap facts an extraction envelope may carry under ``BOOTSTRAP_FACTS_KEY``.

    Each field is independent: the Toolbox may publish one without the
    others, and the builder reads and retires its matching local computation
    on its own. ``None`` means "not supplied by this response" -- the builder
    keeps computing that fact locally.
    """

    structural_identity: StructuralIdentityFacts | None
    reading_order: ReadingOrderFacts | None
    heading_gaps: tuple[HeadingGapFact, ...] | None


_NO_FACTS = BootstrapFacts(structural_identity=None, reading_order=None, heading_gaps=None)


def read_bootstrap_facts(envelope: dict[str, Any]) -> BootstrapFacts:
    """Parse ``envelope[BOOTSTRAP_FACTS_KEY]``, tolerating its absence or malformation.

    ``envelope`` is the outer Toolbox extraction response (``ToolboxExtraction.document``),
    the same dict ``fusion_evidence``/``secondary_extraction`` are already read from.
    """
    facts = envelope.get(BOOTSTRAP_FACTS_KEY)
    if not isinstance(facts, dict) or facts.get("version") != BOOTSTRAP_FACTS_VERSION:
        return _NO_FACTS
    return BootstrapFacts(
        structural_identity=_structural_identity(facts.get("structural_identity")),
        reading_order=_reading_order(facts.get("reading_order")),
        heading_gaps=_heading_gaps(facts.get("heading_gaps")),
    )


def _structural_identity(raw: Any) -> StructuralIdentityFacts | None:
    if not isinstance(raw, dict):
        return None
    normalized = raw.get("ids_normalized")
    version = raw.get("algorithm_version")
    if not isinstance(normalized, bool) or not isinstance(version, str) or not version:
        return None
    return StructuralIdentityFacts(ids_normalized=normalized, algorithm_version=version)


def _reading_order(raw: Any) -> ReadingOrderFacts | None:
    if not isinstance(raw, dict):
        return None
    ids = raw.get("element_ids")
    version = raw.get("algorithm_version")
    if (
        not isinstance(ids, list)
        or not ids
        or not all(isinstance(item, str) and item for item in ids)
        or len(set(ids)) != len(ids)
        or not isinstance(version, str)
        or not version
    ):
        return None
    return ReadingOrderFacts(element_ids=tuple(ids), algorithm_version=version)


def _heading_gaps(raw: Any) -> tuple[HeadingGapFact, ...] | None:
    if not isinstance(raw, list):
        return None
    gaps: list[HeadingGapFact] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        element_id = item.get("element_id")
        previous_level = item.get("previous_level")
        current_level = item.get("current_level")
        if (
            not isinstance(element_id, str)
            or not element_id
            or not isinstance(previous_level, int)
            or not isinstance(current_level, int)
            or isinstance(previous_level, bool)
            or isinstance(current_level, bool)
        ):
            return None
        gaps.append(
            HeadingGapFact(
                element_id=element_id,
                previous_level=previous_level,
                current_level=current_level,
            )
        )
    return tuple(gaps)
