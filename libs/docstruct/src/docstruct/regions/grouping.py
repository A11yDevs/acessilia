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

from docstruct.geometry.boxes import OrientedBox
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
CALLOUT_MIN_OVERLAP_RATIO = 0.55
ENABLE_PYMUPDF_CALLOUT_MERGE = False



@dataclass(frozen=True)
class CalloutItem:
    """Structural input for grouping without merging or mutating elements.

    ``bbox`` is ``(left, top, right, bottom)`` in a common top-left frame and
    unit system within each page. Absolute thresholds use those same units;
    ``min_indent_px`` does not rescale points or other document units. ``grouped``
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

    min_group_size: int = CALLOUT_MIN_GROUP_SIZE
    min_indent_px: float = CALLOUT_MIN_INDENT_PX
    min_indent_ratio: float = CALLOUT_MIN_INDENT_RATIO
    max_vertical_gap: float = CALLOUT_MAX_VERTICAL_GAP
    min_overlap_ratio: float = CALLOUT_MIN_OVERLAP_RATIO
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
    """Find page-local callouts without merging or mutating source elements.

    Pages are visited in ascending order. On each page known-title groups
    precede automatic groups, in title reading order within each pass. Members
    are always in reading order. This preserves the legacy recognition priority.
    Known titles need two members; automatic groups need an indented title and
    ``min_group_size`` members. Lists require a strong opening title.
    Titles are injected and normalized for case and whitespace. The older
    ``_merge_callout_groups`` profile still merges visual regions separately.
    """
    _validate_callout_options(options)
    if len({item.id for item in items}) != len(items):
        raise ValueError("callout item IDs must be unique")
    titles = frozenset(_normalize_text_key(title) for title in known_titles)
    pages = _callout_items_by_page(items)
    result: list[CalloutGroup] = []
    for page in sorted(pages):
        ordered = sorted(pages[page], key=lambda item: item.reading_order)
        used = {item.id for item in ordered if item.grouped}
        result.extend(_known_callout_groups(ordered, titles, options, used))
        candidates = _automatic_callout_candidates(ordered, options, used)
        result.extend(_automatic_callout_groups(candidates, titles, options))
    return result


def _validate_callout_options(options: CalloutGroupingOptions) -> None:
    if type(options.min_group_size) is not int or options.min_group_size < 2:
        raise ValueError("min_group_size must be at least two")
    distances = (options.min_indent_px, options.min_indent_ratio, options.max_vertical_gap)
    ratios = (options.min_overlap_ratio, options.min_uppercase_ratio)
    if not all(math.isfinite(value) for value in (*distances, *ratios)):
        raise ValueError("callout options must be finite")
    if min(distances) < 0:
        raise ValueError("callout distances must be non-negative")
    if not all(0 <= value <= 1 for value in ratios):
        raise ValueError("callout ratios must lie between zero and one")
    if type(options.max_title_length) is not int or options.max_title_length < 1:
        raise ValueError("max_title_length must be positive")


def _callout_items_by_page(items: Sequence[CalloutItem]) -> dict[int, list[CalloutItem]]:
    pages: dict[int, list[CalloutItem]] = {}
    for item in items:
        page = item.page_number
        if page is None:
            continue
        if item.bbox is not None:
            # Retain unusable items as barriers for the known-title pass.
            box = OrientedBox(*item.bbox, coord_origin="TOPLEFT").top_left()
            if box is None:
                item = replace(item, bbox=None)
        pages.setdefault(page, []).append(item)
    return pages


def _items_share_callout_cluster(
    previous: CalloutItem, current: CalloutItem, options: CalloutGroupingOptions,
) -> bool:
    return (
        previous.bbox is not None and current.bbox is not None
        and _callout_boxes_match(
            previous.bbox, current.bbox,
            max_vertical_gap=options.max_vertical_gap,
            min_overlap_ratio=options.min_overlap_ratio,
        )
    )


def _item_is_callout_title(
    item: CalloutItem, titles: frozenset[str], options: CalloutGroupingOptions,
    *, strong: bool = False,
) -> bool:
    if item.type == "heading":
        return True
    if item.type != "paragraph":
        return False
    text = item.text.strip()
    if _is_known_callout_title(text, titles):
        return True
    if not text or len(text) > options.max_title_length:
        return False
    letters = [char for char in text if char.isalpha()]
    uppercase = sum(char.isupper() for char in letters) / len(letters) if letters else 0.0
    return uppercase >= options.min_uppercase_ratio or (
        not strong and text.endswith(("?", ":"))
    )


def _known_callout_members(
    title: CalloutItem, remaining: Sequence[CalloutItem], titles: frozenset[str],
    options: CalloutGroupingOptions, used: set[str],
) -> list[CalloutItem]:
    group = [title]
    for candidate in remaining:
        if candidate.id in used:
            continue
        if candidate.type in {"heading", "title"} and not _is_known_callout_title(
            candidate.text, titles,
        ):
            break
        if not _items_share_callout_cluster(group[-1], candidate, options):
            break
        group.append(candidate)
    return group


def _known_callout_groups(
    ordered: Sequence[CalloutItem], titles: frozenset[str],
    options: CalloutGroupingOptions, used: set[str],
) -> list[CalloutGroup]:
    result = []
    for index, title in enumerate(ordered):
        if title.id in used or title.bbox is None or not _is_known_callout_title(title.text, titles):
            continue
        members = _known_callout_members(title, ordered[index + 1:], titles, options, used)
        if len(members) >= 2:
            group = CalloutGroup(tuple(item.id for item in members), "known")
            result.append(group)
            used.update(group.element_ids)
    return result


def _automatic_callout_candidates(
    ordered: Sequence[CalloutItem], options: CalloutGroupingOptions, used: set[str],
) -> list[CalloutItem]:
    text_like = [
        item for item in ordered
        if item.type in {"heading", "paragraph", "list_item", "group", "unknown"}
        and item.bbox is not None and item.text.strip() and item.id not in used
    ]
    if len(text_like) < options.min_group_size:
        return []
    left, right = _text_band([item.bbox for item in text_like if item.bbox is not None])
    if right <= left:
        return []
    indent = max(options.min_indent_px, (right - left) * options.min_indent_ratio)
    return [
        item for item in text_like if item.bbox is not None and item.bbox[0] >= left + indent
    ]


def _is_list_callout_item(item: CalloutItem) -> bool:
    return item.type == "list_item" or item.enumerated


def _joins_automatic_callout(
    current: Sequence[CalloutItem], candidate: CalloutItem,
    titles: frozenset[str], options: CalloutGroupingOptions,
) -> bool:
    return bool(current) and _items_share_callout_cluster(current[-1], candidate, options) and (
        not _is_list_callout_item(candidate)
        or _item_is_callout_title(current[0], titles, options, strong=True)
    )


def _completed_automatic_callout(
    members: Sequence[CalloutItem], titles: frozenset[str], options: CalloutGroupingOptions,
) -> CalloutGroup | None:
    if len(members) >= options.min_group_size and _item_is_callout_title(members[0], titles, options):
        return CalloutGroup(tuple(item.id for item in members), "auto")
    return None


def _automatic_callout_groups(
    candidates: Sequence[CalloutItem], titles: frozenset[str], options: CalloutGroupingOptions,
) -> list[CalloutGroup]:
    result = []
    current: list[CalloutItem] = []
    for candidate in candidates:
        if _joins_automatic_callout(current, candidate, titles, options):
            current.append(candidate)
        else:
            if group := _completed_automatic_callout(current, titles, options):
                result.append(group)
            current = [] if _is_list_callout_item(candidate) else [candidate]
    if group := _completed_automatic_callout(current, titles, options):
        result.append(group)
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
    min_overlap_ratio: float = CALLOUT_MIN_OVERLAP_RATIO,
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


