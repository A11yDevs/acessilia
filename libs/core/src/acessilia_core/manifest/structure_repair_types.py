"""The typed inputs and results of ``document.structure.repair@1``.

What :mod:`acessilia_core.manifest.structure_repair_wire` builds its requests
from and parses the answers into. Pure data: no client, no call.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

TailPosition = Literal["top", "bot"]
BBox4 = tuple[float, float, float, float]


@dataclass(frozen=True)
class BlockInput:
    """One text block as ``document.structure.repair@1`` receives it.

    ``bbox`` is already normalized to page fractions, the convention every
    structural algorithm in the capability reads.
    """

    id: str
    type: str
    role: str | None
    text: str
    bbox: BBox4 | None


@dataclass(frozen=True)
class HeadingInput:
    """One title/heading, in reading order, as ``repair_headings`` reads it."""

    id: str
    type: str
    hierarchy_level: int


@dataclass(frozen=True)
class HeadingUpdate:
    """The repaired level of one heading, and whether a title must be demoted."""

    id: str
    new_level: int
    demote_title_to_heading: bool
    changed: bool


@dataclass(frozen=True)
class HeadingGap:
    """One heading whose level breaks the hierarchy, and the levels around it."""

    element_id: str
    previous_level: int
    current_level: int


@dataclass(frozen=True)
class LineNumbersResult:
    """``extract_line_numbers`` for one block."""

    id: str
    changed: bool
    text: str
    line_numbers: tuple[str, ...]


@dataclass(frozen=True)
class VerseSplitResult:
    """``chunk_verse`` for one block: its chunks, in order.

    ``boxes`` has one page-fraction box per chunk: each chunk's share of the
    block's box, or ``None`` when the request carried no box.
    """

    id: str
    chunks: tuple[str, ...]
    boxes: tuple[BBox4 | None, ...]


@dataclass(frozen=True)
class TailJoinPagePlan:
    """``join_tail``'s plan for one page."""

    page_number: int
    position: TailPosition | None
    changed: bool
    survivor_id: str | None
    removed_ids: tuple[str, ...]
    joined_text: str | None
    before_count: int
    after_count: int


@dataclass(frozen=True)
class PageOrder:
    """``xycut_order``'s permutation for one page."""

    page_number: int
    changed: bool
    ordered_ids: tuple[str, ...]


@dataclass(frozen=True)
class PageBlocksInput:
    """One page group for ``join_tail``.

    ``target_ids`` is the scope the caller authorizes that page's plan to
    touch; ``blocks`` is the page's text, in reading order.
    """

    page_number: int
    target_ids: tuple[str, ...]
    blocks: tuple[BlockInput, ...]


@dataclass(frozen=True)
class PageItemsInput:
    """One page group for ``xycut_order``, in current reading order."""

    page_number: int
    items: tuple[tuple[str, BBox4], ...]
