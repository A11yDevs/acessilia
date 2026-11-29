"""Region grouping heuristics (callouts, text bands, gap filling).

Ported from backend/tools/region_extractor.py — pure functions over
Region lists. PyMuPDF page parsing stays in the backend.

Domain-specific callout titles are injected via ``known_titles`` (no
document-specific constants live in the lib).
"""
from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from docstruct.types import Region

MONOSPACE_FONTS = {
    "courier", "consolas", "monaco", "menlo", "monospace", "dejavu sans mono",
    "liberation mono", "courier new", "lucida console", "source code pro",
    "fira code", "sf mono", "jetbrains mono", "cascadia code", "droid sans mono",
    "ubuntu mono", "inconsolata", "anonymous pro",
}

LIST_LINE_PATTERNS = (
    "- ", "* ", "+ ", "• ", "‣ ", "⁃ ", "o ", "§ ", "→ ", "⇒ ",
)

CALLOUT_MIN_GROUP_SIZE = 3
CALLOUT_MIN_INDENT_PX = 8.0
CALLOUT_MIN_INDENT_RATIO = 0.015
CALLOUT_MAX_WIDTH_RATIO = 0.9
CALLOUT_MAX_VERTICAL_GAP = 28.0
ENABLE_PYMUPDF_CALLOUT_MERGE = False



@dataclass(frozen=True)
class CalloutItem:
    """Structural input for grouping without merging or mutating elements.

    Coordinates must share a top-left origin within each page. ``grouped``
    protects groups supplied by a provider. IDs must be unique.
    """

    id: str
    type: str
    text: str
    reading_order: int
    page_number: int | None
    bbox: tuple[float, float, float, float] | None
    enumerated: bool = False
    grouped: bool = False


@dataclass(frozen=True)
class CalloutGroupingOptions:
    """Geometry and title thresholds of the non-merging grouping profile."""

    min_group_size: int = 3
    min_indent_px: float = 8.0
    min_indent_ratio: float = 0.015
    max_vertical_gap: float = 28.0
    min_overlap_ratio: float = 0.55
    max_title_length: int = 95
    min_uppercase_ratio: float = 0.55


@dataclass(frozen=True)
class CalloutGroup:
    """Member IDs in reading order, with the title first."""

    element_ids: tuple[str, ...]
    kind: Literal["known", "auto"]


def find_callout_groups(
    items: Sequence[CalloutItem],
    *,
    known_titles: frozenset[str] = frozenset(),
    options: CalloutGroupingOptions = CalloutGroupingOptions(),
) -> list[CalloutGroup]:
    """Find page-local callouts, preserving source elements and reading order.

    Known titles open groups with at least two members. Otherwise, a group
    needs an indented title and ``min_group_size`` members. Lists only join
    groups opened by a heading, known title or mostly uppercase title.
    This profile preserves the Toolbox normalizer's grouping semantics; the
    older ``_merge_callout_groups`` profile still merges visual regions.
    No titles are built into the library. Whitespace and case are normalized
    in both the configuration and the input.
    """
    titles = frozenset(_normalize_text_key(title) for title in known_titles)
    if len({item.id for item in items}) != len(items):
        raise ValueError("callout item IDs must be unique")
    if type(options.min_group_size) is not int or options.min_group_size < 2:
        raise ValueError("min_group_size must be at least two")
    if not all(math.isfinite(value) for value in (
        options.min_indent_px, options.min_indent_ratio, options.max_vertical_gap,
        options.min_overlap_ratio, options.min_uppercase_ratio,
    )):
        raise ValueError("callout options must be finite")
    if min(options.min_indent_px, options.min_indent_ratio, options.max_vertical_gap) < 0:
        raise ValueError("callout distances must be non-negative")
    if not 0 <= options.min_overlap_ratio <= 1 or not 0 <= options.min_uppercase_ratio <= 1:
        raise ValueError("callout ratios must lie between zero and one")
    if type(options.max_title_length) is not int or options.max_title_length < 1:
        raise ValueError("max_title_length must be positive")

    pages: dict[int, list[CalloutItem]] = {}
    for item in items:
        page_number = item.page_number
        if page_number is not None:
            # Invalid geometry blocks inference at that position, as missing
            # geometry does; retain the item so known-title groups cannot leap
            # across it. This does not mutate the caller's immutable inputs.
            if item.bbox is not None:
                left, top, right, bottom = item.bbox
                if not all(math.isfinite(value) for value in item.bbox) or (
                    right <= left or bottom <= top
                ):
                    item = replace(item, bbox=None)
            pages.setdefault(page_number, []).append(item)
    result: list[CalloutGroup] = []
    for page_number in sorted(pages):
        ordered = sorted(pages[page_number], key=lambda item: item.reading_order)
        used = {item.id for item in ordered if item.grouped}

        def same_cluster(previous: CalloutItem, current: CalloutItem) -> bool:
            return (
                previous.bbox is not None and current.bbox is not None
                and _callout_boxes_match(
                    previous.bbox, current.bbox,
                    max_vertical_gap=options.max_vertical_gap,
                    min_overlap_ratio=options.min_overlap_ratio,
                )
            )

        def known(item: CalloutItem) -> bool:
            return _is_known_callout_title(item.text, titles)

        def title_candidate(item: CalloutItem, *, strong: bool = False) -> bool:
            if item.type == "heading":
                return True
            if item.type != "paragraph":
                return False
            text = item.text.strip()
            if known(item):
                return True
            if not text or len(text) > options.max_title_length:
                return False
            letters = [char for char in text if char.isalpha()]
            uppercase = sum(char.isupper() for char in letters) / len(letters) if letters else 0.0
            return uppercase >= options.min_uppercase_ratio or (
                not strong and text.endswith(("?", ":"))
            )

        def add(group: list[CalloutItem], kind: Literal["known", "auto"]) -> None:
            result.append(CalloutGroup(tuple(item.id for item in group), kind))
            used.update(item.id for item in group)

        for index, title in enumerate(ordered):
            if title.id in used or not known(title) or title.bbox is None:
                continue
            group = [title]
            for candidate in ordered[index + 1:]:
                if candidate.id in used:
                    continue
                if candidate.type in {"heading", "title"} and not known(candidate):
                    break
                if not same_cluster(group[-1], candidate):
                    break
                group.append(candidate)
            if len(group) >= 2:
                add(group, "known")

        text_like = [
            item for item in ordered
            if item.type in {"heading", "paragraph", "list_item", "group", "unknown"}
            and item.bbox is not None and item.text.strip() and item.id not in used
        ]
        if len(text_like) < options.min_group_size:
            continue
        left, right = _text_band([item.bbox for item in text_like if item.bbox is not None])
        if right <= left:
            continue
        indent = max(options.min_indent_px, (right - left) * options.min_indent_ratio)
        candidates = [
            item for item in text_like if item.bbox is not None and item.bbox[0] >= left + indent
        ]
        current: list[CalloutItem] = []

        def finish() -> None:
            if len(current) >= options.min_group_size and title_candidate(current[0]):
                add(current, "auto")

        for candidate in candidates:
            is_list = candidate.type == "list_item" or candidate.enumerated
            if current and same_cluster(current[-1], candidate) and (
                not is_list or title_candidate(current[0], strong=True)
            ):
                current.append(candidate)
            else:
                finish()
                current = [] if is_list else [candidate]
        finish()
    return result


def _text_band(boxes: Sequence[tuple[float, float, float, float]]) -> tuple[float, float]:
    if not boxes:
        return (0.0, 0.0)
    max_width = max(box[2] - box[0] for box in boxes)
    reference = [box for box in boxes if box[2] - box[0] >= max_width * 0.75] or boxes
    return min(box[0] for box in reference), max(box[2] for box in reference)


def _callout_boxes_match(
    previous: tuple[float, float, float, float],
    current: tuple[float, float, float, float],
    *,
    max_vertical_gap: float = CALLOUT_MAX_VERTICAL_GAP,
    min_overlap_ratio: float = 0.55,
) -> bool:
    prev_left, _, prev_right, prev_bottom = previous
    curr_left, curr_top, curr_right, _ = current
    if curr_top - prev_bottom > max_vertical_gap:
        return False
    overlap = max(0.0, min(prev_right, curr_right) - max(prev_left, curr_left))
    min_width = max(1.0, min(prev_right - prev_left, curr_right - curr_left))
    return overlap / min_width >= min_overlap_ratio


def _starts_with_list_marker(text: str) -> bool:
    stripped = text.strip()
    for pattern in LIST_LINE_PATTERNS:
        if stripped.startswith(pattern):
            return True
    # numbered list: "1." or "1)" but NOT "9.1" (section heading)
    if len(stripped) > 1 and stripped[0].isdigit() and stripped[1] in (".", ")"):
        if len(stripped) > 2 and stripped[2].isdigit():
            return False
        return True
    if (
        len(stripped) > 2
        and stripped[0].isalpha()
        and stripped[1] in (".", ")")
        and stripped[2] == " "
    ):
        return True
    return False



def _merge_callout_groups(
    regions: list[Region],
    page_width: float,
    known_titles: frozenset[str] = frozenset(),
) -> list[Region]:
    text_regions = [
        region
        for region in regions
        if region.type == "text"
        and region.text.strip()
        and region.metadata.get("subtype") not in {"code"}
    ]
    if len(text_regions) < 2:
        return regions

    main_left, main_right = _estimate_main_text_band(text_regions)
    band_width = main_right - main_left
    if band_width <= 0:
        return regions

    indent_threshold = max(
        CALLOUT_MIN_INDENT_PX,
        max(page_width, band_width) * CALLOUT_MIN_INDENT_RATIO,
    )

    candidates: list[Region] = []
    for region in sorted(text_regions, key=lambda item: (item.bbox[1], item.bbox[0])):
        left, top, right, bottom = region.bbox
        width = max(1.0, right - left)
        left_indent = left - main_left
        right_indent = main_right - right
        combined_indent = max(0.0, left_indent) + max(0.0, right_indent)
        if (
            max(left_indent, right_indent) < indent_threshold
            and combined_indent < (indent_threshold * 1.35)
        ):
            continue
        if width > band_width * CALLOUT_MAX_WIDTH_RATIO:
            continue
        if top >= bottom:
            continue
        candidates.append(region)

    if len(candidates) < 2:
        return regions

    groups: list[list[Region]] = []
    current: list[Region] = [candidates[0]]
    for region in candidates[1:]:
        previous = current[-1]
        if _is_same_callout_cluster(previous, region):
            current.append(region)
        else:
            groups.append(current)
            current = [region]
    groups.append(current)

    groups = [group for group in groups if len(group) >= (
        2 if _is_known_callout_title(_extract_callout_title(group[0], known_titles), known_titles)
        else CALLOUT_MIN_GROUP_SIZE
    )]
    grouped_ids = {
        id(region)
        for group in groups
        for region in group
    }
    result: list[Region] = [region for region in regions if id(region) not in grouped_ids]

    for index, group in enumerate(groups, start=1):
        sorted_group = sorted(group, key=lambda item: (item.bbox[1], item.bbox[0]))
        callout_title = _extract_callout_title(sorted_group[0], known_titles)
        x0 = min(region.bbox[0] for region in sorted_group)
        y0 = min(region.bbox[1] for region in sorted_group)
        x1 = max(region.bbox[2] for region in sorted_group)
        y1 = max(region.bbox[3] for region in sorted_group)
        merged_text = "\n".join(region.text.strip() for region in sorted_group if region.text.strip())

        merged = Region(
            bbox=(x0, y0, x1, y1),
            type="text",
            text=merged_text,
            image_bytes=None,
            confidence=max(region.confidence for region in sorted_group),
            page_num=sorted_group[0].page_num,
            metadata={
                "total_chars": sum(int(region.metadata.get("total_chars", 0)) for region in sorted_group),
                "text_density": max(float(region.metadata.get("text_density", 0.0)) for region in sorted_group),
                "avg_font_size": max(float(region.metadata.get("avg_font_size", 0.0)) for region in sorted_group),
                "line_count": sum(int(region.metadata.get("line_count", 1)) for region in sorted_group),
                "subtype": "callout",
                "callout_id": f"callout-p{sorted_group[0].page_num}-{index}",
                "callout_type": "note",
                "callout_title": callout_title,
                "callout_source": "pymupdf-geometry",
            },
        )
        result.append(merged)

    return result



def _estimate_main_text_band(regions: list[Region]) -> tuple[float, float]:
    return _text_band([region.bbox for region in regions])


def _is_same_callout_cluster(previous: Region, current: Region) -> bool:
    return _callout_boxes_match(previous.bbox, current.bbox)



def _extract_callout_title(region: Region, known_titles: frozenset[str] = frozenset()) -> str:
    text = region.text.strip()
    if not text:
        return ""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    first_line = lines[0]
    if _is_known_callout_title(first_line, known_titles):
        return first_line
    if len(first_line) <= 90 and int(region.metadata.get("line_count", 1)) <= 2:
        return first_line
    return ""



def _normalize_text_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())



def _is_known_callout_title(text: str, known_titles: frozenset[str] = frozenset()) -> bool:
    return _normalize_text_key(text) in known_titles



def _fill_gaps_with_unknown(
    page: Any,
    regions: list[Region],
    page_num: int,
) -> None:
    page_rect = page.rect
    page_w = page_rect.width
    page_h = page_rect.height

    if not regions:
        regions.append(
            Region(
                bbox=(0, 0, page_w, page_h),
                type="unknown",
                text="",
                image_bytes=None,
                confidence=0.0,
                page_num=page_num,
            )
        )
        return

    # Preserve the union of actual rectangles, including gaps between columns.
    covered = [r.bbox for r in regions]

    _add_unknown_gaps(covered, page_w, page_h, regions, page_num)



def _merge_bboxes(
    bboxes: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    if not bboxes:
        return []
    sorted_b = sorted(bboxes, key=lambda b: (b[1], b[0]))
    merged = [list(sorted_b[0])]
    for b in sorted_b[1:]:
        if b[1] <= merged[-1][3] + 5:
            merged[-1][2] = max(merged[-1][2], b[2])
            merged[-1][3] = max(merged[-1][3], b[3])
        else:
            merged.append(list(b))
    return [(b[0], b[1], b[2], b[3]) for b in merged]



def _add_unknown_gaps(
    covered: list[tuple[float, float, float, float]],
    page_w: float,
    page_h: float,
    regions: list[Region],
    page_num: int,
) -> None:
    y_stops = sorted({0, page_h} | {max(0, min(page_h, y)) for c in covered for y in (c[1], c[3])})
    for i in range(len(y_stops) - 1):
        y0 = y_stops[i]
        y1 = y_stops[i + 1]
        gap_height = y1 - y0
        if gap_height < 20:
            continue

        gap_x_stops = sorted(
            {0, page_w} | {max(0, min(page_w, x)) for c in covered
                           if c[1] < y1 and c[3] > y0 for x in (c[0], c[2])}
        )
        for j in range(len(gap_x_stops) - 1):
            x0 = gap_x_stops[j]
            x1 = gap_x_stops[j + 1]
            if any(c[0] < x1 and c[2] > x0 and c[1] < y1 and c[3] > y0 for c in covered):
                continue
            gap_width = x1 - x0
            if gap_width < 30:
                continue

            gap_area = gap_width * gap_height
            if gap_area < 500:
                continue

            regions.append(
                Region(
                    bbox=(x0, y0, x1, y1),
                    type="unknown",
                    text="",
                    image_bytes=None,
                    confidence=0.0,
                    page_num=page_num,
                )
            )


