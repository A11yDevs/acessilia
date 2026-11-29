"""Non-merging callouts characterized from Toolbox develop before migration."""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from docstruct.regions.grouping import (
    CalloutGroupingOptions,
    CalloutItem,
    find_callout_groups,
)

CASES = json.loads(
    (Path(__file__).parent / "fixtures" / "callout-characterization.json").read_text()
)
# Frozen Toolbox d53e334 characterization: "note" is its only vocabulary
# trigger. A future case using another known title must inject that title too.
TITLES = frozenset({"note"})


def items_for(case: dict) -> list[CalloutItem]:
    items = []
    for element in case["input"]:
        provenance = element.get("provenance", [])
        box = provenance[0].get("bbox") if provenance else None
        metadata = element.get("metadata", {})
        items.append(CalloutItem(
            id=element["id"], type=element["type"], text=element.get("text", ""),
            reading_order=element["reading_order"], page_number=element.get("page_number"),
            bbox=tuple(box[key] for key in ("left", "top", "right", "bottom")) if box else None,
            enumerated=bool(metadata.get("enumerated")),
            grouped=bool(metadata.get("callout_id")),
        ))
    return items


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_toolbox_characterization(case: dict) -> None:
    items = items_for(case)
    original = copy.deepcopy(items)
    groups = find_callout_groups(items, known_titles=TITLES)
    actual = {}
    for group in groups:
        title = next(item for item in items if item.id == group.element_ids[0])
        group_id = f"callout-{group.kind}-{title.reading_order:06d}"
        for item_id in group.element_ids:
            actual[item_id] = group_id
    expected = {
        element["id"]: result["metadata"]["callout_id"]
        for element, result in zip(case["input"], case["expected"], strict=True)
        if result["metadata"].get("callout_id")
        and not element.get("metadata", {}).get("callout_id")
    }
    assert actual == expected
    assert items == original


def test_titles_are_injected_and_normalized() -> None:
    items = items_for(next(case for case in CASES if case["name"] == "heading-demotion"))
    items[0] = replace(items[0], type="paragraph", text="  Bespoke\nTitle  ")
    assert find_callout_groups(items) == []
    assert find_callout_groups(items, known_titles=frozenset({" BESPOKE title "}))[0].kind == "known"


def test_geometry_options_are_used() -> None:
    items = items_for(next(case for case in CASES if case["name"] == "heading-demotion"))
    assert find_callout_groups(items, known_titles=TITLES)
    assert not find_callout_groups(
        items, known_titles=TITLES, options=CalloutGroupingOptions(max_vertical_gap=7.99),
    )
    items[1] = replace(items[1], bbox=(300, 20, 800, 32))
    assert not find_callout_groups(items, known_titles=TITLES)
    assert find_callout_groups(
        items, known_titles=TITLES, options=CalloutGroupingOptions(min_overlap_ratio=0.4),
    )


@pytest.mark.parametrize("options", [
    CalloutGroupingOptions(min_group_size=4),
    CalloutGroupingOptions(min_indent_px=9),
    CalloutGroupingOptions(min_indent_ratio=0.03),
    CalloutGroupingOptions(max_title_length=1),
])
def test_automatic_group_thresholds_are_configurable(options: CalloutGroupingOptions) -> None:
    items = items_for(next(case for case in CASES if case["name"] == "indent-8"))
    assert find_callout_groups(items)
    assert not find_callout_groups(items, options=options)


def test_uppercase_threshold_is_configurable() -> None:
    items = items_for(next(case for case in CASES if case["name"] == "indent-8"))
    items[2] = replace(items[2], text="A Title")
    assert not find_callout_groups(items)
    assert find_callout_groups(items, options=CalloutGroupingOptions(min_uppercase_ratio=0.3))


@pytest.mark.parametrize("options", [
    CalloutGroupingOptions(min_group_size=1),
    CalloutGroupingOptions(min_indent_px=-1),
    CalloutGroupingOptions(min_overlap_ratio=1.1),
    CalloutGroupingOptions(min_uppercase_ratio=-0.1),
    CalloutGroupingOptions(max_title_length=0),
])
def test_invalid_options_fail(options: CalloutGroupingOptions) -> None:
    with pytest.raises(ValueError):
        find_callout_groups([], options=options)


def test_duplicate_ids_fail() -> None:
    items = items_for(CASES[0])
    with pytest.raises(ValueError, match="IDs must be unique"):
        find_callout_groups([items[0], items[0]])


def test_known_groups_precede_earlier_automatic_groups_on_each_page() -> None:
    items = items_for(next(case for case in CASES if case["name"] == "indent-8"))
    items += [
        CalloutItem("known", "paragraph", "Note", 6, 1, (0, 500, 400, 512)),
        CalloutItem("body", "paragraph", "Body.", 7, 1, (0, 520, 400, 532)),
    ]
    groups = find_callout_groups(items, known_titles=TITLES)
    assert [(g.kind, g.element_ids) for g in groups] == [
        ("known", ("known", "body")),
        ("auto", ("element-000003", "element-000004", "element-000005")),
    ]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -float("inf")])
@pytest.mark.parametrize("field", [
    "min_indent_px", "min_indent_ratio", "max_vertical_gap",
    "min_overlap_ratio", "min_uppercase_ratio",
])
def test_nonfinite_options_are_rejected(field: str, value: float) -> None:
    with pytest.raises(ValueError, match="finite"):
        find_callout_groups([], options=replace(CalloutGroupingOptions(), **{field: value}))


@pytest.mark.parametrize("box", [
    (0, float("nan"), 100, 100), (0, 0, float("inf"), 100),
    (0, 100, 100, 0), (0, 0, 0, 100), (0, 0, 100, 0),
])
def test_unusable_boxes_block_known_groups_without_mutating_input(box: tuple) -> None:
    items = items_for(next(case for case in CASES if case["name"] == "heading-demotion"))
    items[1] = replace(items[1], bbox=box)
    original = copy.deepcopy(items)
    assert not find_callout_groups(items, known_titles=TITLES)
    assert items == original
