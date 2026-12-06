"""Bounding boxes that carry their coordinate origin.

Pure: zero external dependencies, standard library only.

Providers disagree on where y starts: PyMuPDF uses the top-left corner,
PDF and Docling the bottom-left one, and some say nothing. A box therefore
travels with its ``coord_origin`` (``TOPLEFT``, ``BOTTOMLEFT`` or
``UNKNOWN``), and every conversion below states which frame it returns.
"""
from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal, Protocol

from docstruct.types import BBox


def is_bottom_left(coord_origin: str | None, top: float, bottom: float) -> bool:
    """Whether a box's y axis grows upwards (the PDF/Docling default).

    An explicit origin wins. An unknown or missing one is decided by the
    geometry: with y growing upwards the top edge has the larger value.
    """
    origin = str(coord_origin or "UNKNOWN").upper()
    if origin == "BOTTOMLEFT":
        return True
    if origin == "TOPLEFT":
        return False
    return top > bottom


@dataclass(frozen=True)
class OrientedBox:
    """A box as a provider stored it, with the origin of its y axis."""

    left: float
    top: float
    right: float
    bottom: float
    coord_origin: str | None = "UNKNOWN"

    @property
    def bottom_left(self) -> bool:
        return is_bottom_left(self.coord_origin, self.top, self.bottom)

    def top_down(self) -> BBox:
        """``(x0, y0, x1, y1)`` with y growing downwards, whatever the origin.

        A bottom-left box is mirrored (``y -> -y``), which keeps every
        comparison between boxes right without knowing the page height.
        Only differences and orderings are meaningful: a mirrored ``y0`` or
        ``y1`` is negative, so never compare it with a fixed position such as
        ``0``. ``page_fractions`` gives positions on the page instead.
        """
        if self.bottom_left:
            return (self.left, -self.top, self.right, -self.bottom)
        return (self.left, self.top, self.right, self.bottom)

    def top_left(self, height: float | None = None) -> BBox | None:
        """A valid finite box in a common page frame, without guessing origin.

        Unlike ``top_down``, this method also supports comparisons between
        mixed origins on a page. BOTTOMLEFT needs the matching positive finite
        page height; TOPLEFT does not. UNKNOWN, non-finite coordinates and
        reversed or zero-area boxes return ``None`` for conservative callers.
        Coordinates and height must use the same units. The source is immutable.
        """
        box = (self.left, self.top, self.right, self.bottom)
        if not all(math.isfinite(value) for value in box):
            return None
        if self.coord_origin == "BOTTOMLEFT":
            if height is None or not math.isfinite(height) or height <= 0:
                return None
            box = (self.left, height - self.top, self.right, height - self.bottom)
        elif self.coord_origin != "TOPLEFT":
            return None
        left, top, right, bottom = box
        if not all(math.isfinite(value) for value in box) or right <= left or bottom <= top:
            return None
        return box

    def page_fractions(self, width: float | None, height: float | None) -> BBox | None:
        """``(x0, y0, x1, y1)`` as fractions of the page, top-left origin.

        ``None`` when the page size is unknown or zero.
        """
        if not width or not height:
            return None
        top, bottom = self.top, self.bottom
        if self.bottom_left:
            top, bottom = height - top, height - bottom
        return (self.left / width, top / height, self.right / width, bottom / height)


class VerticalBox(Protocol):
    """What :func:`downward_edges` reads of a box (read-only)."""

    @property
    def top(self) -> float: ...

    @property
    def bottom(self) -> float: ...

    @property
    def coord_origin(self) -> str | None: ...


def downward_edges(box: VerticalBox) -> tuple[float, float]:
    """``(upper, lower)`` edges in a downward axis, whatever the box's origin."""
    if box.coord_origin == "BOTTOMLEFT":
        return -box.top, -box.bottom
    return min(box.top, box.bottom), max(box.top, box.bottom)


class PageBox(VerticalBox, Protocol):
    """A box on a page, with its four edges and origin (read-only)."""

    @property
    def left(self) -> float: ...

    @property
    def right(self) -> float: ...


def holds_point(box: BBox, x: float, y: float, margin: float) -> bool:
    """Whether ``(x, y)`` lies in ``box``, or within ``margin`` of it.

    ``box`` is ``(left, top, right, bottom)`` in one frame with the point; its
    vertical edges may come in either order.
    """
    left, top, right, bottom = box
    top, bottom = min(top, bottom), max(top, bottom)
    return left - margin <= x <= right + margin and top - margin <= y <= bottom + margin


def boxes_overlap(first: BBox, second: BBox) -> bool:
    """Whether two boxes share an area, not only an edge or a corner.

    Both are ``(left, top, right, bottom)`` in one frame, with
    ``left <= right`` and ``top <= bottom``. Moved from the core's slide
    layout (``manifest/slides.py``, #470).
    """
    return (
        min(first[2], second[2]) > max(first[0], second[0])
        and min(first[3], second[3]) > max(first[1], second[1])
    )


def union_area(boxes: Sequence[BBox]) -> float:
    """The area ``boxes`` cover together, where they overlap counted once.

    Each box is ``(left, top, right, bottom)`` in one frame, with
    ``left <= right`` and ``top <= bottom``. A sweep over the boxes' vertical
    edges: in each band between two of them, the covered height is the union
    of the spans of the boxes that cross the whole band. Moved from the core's
    slide layout (``manifest/slides.py``, #470).

    Any coordinates work, including the negative ones of
    :meth:`OrientedBox.top_down` for a bottom-left box: the vertical sweep
    starts below every box, not at 0 (review of #596). The core's copy started
    at 0, which gives the same areas for page coordinates, all of them >= 0.
    """
    xs = sorted({x for box in boxes for x in (box[0], box[2])})
    area = 0.0
    for left, right in pairwise(xs):
        spans = sorted(
            (box[1], box[3]) for box in boxes if box[0] <= left and box[2] >= right
        )
        covered, reach = 0.0, -math.inf
        for top, bottom in spans:
            top = max(top, reach)
            if bottom > top:
                covered += bottom - top
                reach = bottom
        area += (right - left) * covered
    return area


def expand_box(box: BBox, margin: float) -> BBox:
    """Return ``box`` expanded outwards by ``margin`` on all four sides."""
    left, top, right, bottom = box
    return (left - margin, top - margin, right + margin, bottom + margin)


def spans_horizontally(first: BBox, second: BBox) -> bool:
    """Whether ``first`` and ``second`` share a non-empty horizontal projection."""
    return min(first[2], second[2]) > max(first[0], second[0])


def boxes_side_by_side(boxes: Sequence[BBox]) -> bool:
    """Whether all ``boxes`` share a common non-empty horizontal band."""
    if not boxes:
        return False
    return min(box[3] for box in boxes) > max(box[1] for box in boxes)


def box_distance(first: BBox, second: BBox) -> float:
    """L1 (Manhattan) gap between two axis-aligned boxes; ``0.0`` if touching or overlapping."""
    dx = max(0.0, max(first[0], second[0]) - min(first[2], second[2]))
    dy = max(0.0, max(first[1], second[1]) - min(first[3], second[3]))
    return dx + dy


def box_contains_center(container: BBox, inner: BBox) -> bool:
    """Whether the geometric centre of ``inner`` lies inside ``container``."""
    cx = (inner[0] + inner[2]) / 2.0
    cy = (inner[1] + inner[3]) / 2.0
    return container[0] <= cx <= container[2] and container[1] <= cy <= container[3]


def best_effort_clip(
    bbox: PageBox | None,
) -> tuple[BBox | None, Literal["TOPLEFT", "BOTTOMLEFT"]]:
    """The region of ``bbox`` to render and its origin; ``None`` means the whole page.

    For best-effort crops (a picture, a formula chip): a box that cannot be
    used (absent, or with a non-finite coordinate) degrades to the whole page
    instead of failing, and an unknown origin is inferred
    (:func:`is_bottom_left`). The box is returned as it is, in its own frame:
    the renderer converts it. A crop that certifies what it shows must refuse
    both cases instead.
    """
    if bbox is None:
        return None, "TOPLEFT"
    left, top, right, bottom = (
        float(bbox.left), float(bbox.top), float(bbox.right), float(bbox.bottom)
    )
    if not all(math.isfinite(value) for value in (left, top, right, bottom)):
        return None, "TOPLEFT"
    origin: Literal["TOPLEFT", "BOTTOMLEFT"] = (
        "BOTTOMLEFT"
        if is_bottom_left(bbox.coord_origin, top, bottom)
        else "TOPLEFT"
    )
    return (left, top, right, bottom), origin


__all__ = [
    "OrientedBox",
    "PageBox",
    "best_effort_clip",
    "box_contains_center",
    "box_distance",
    "boxes_overlap",
    "boxes_side_by_side",
    "VerticalBox",
    "downward_edges",
    "expand_box",
    "holds_point",
    "is_bottom_left",
    "spans_horizontally",
    "union_area",
]
