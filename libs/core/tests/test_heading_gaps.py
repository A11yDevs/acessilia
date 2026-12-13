"""The heading-gap source: F1a facts while they correlate, else the capability.

``manifest/heading_gaps.py`` is the one place that decides it, so these tests
pin the decision and its guards: facts retired only by the correlation check
(#804 F1a, RV-02), the capability asked otherwise (#1119 follow-on), no local
computation left, and no need manufactured from a stale or refused answer.
"""

from __future__ import annotations

import pytest
from pddl_support import build_element
from structure_repair_support import MAX_ITEMS, structure_toolbox

from acessilia_core.manifest import heading_gaps as heading_gaps_module
from acessilia_core.manifest.heading_gaps import (
    correlates,
    heading_gap_evidence,
    headings_in_reading_order,
)
from acessilia_core.manifest.structure_repair_wire import HeadingGap
from acessilia_core.manifest.toolbox_bootstrap_facts import HeadingGapFact
from acessilia_sdk.toolbox.errors import (
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
    ToolboxTimeout,
)


def _elements():
    title = build_element("element-000001", "title", text="Doc", reading_order=1)
    heading = build_element("element-000002", "heading", text="Jump", reading_order=2)
    heading.hierarchy_level = 3
    return [title, heading]


def test_the_heading_sequence_is_the_headings_in_reading_order() -> None:
    title = build_element("t", "title", reading_order=2)
    heading = build_element("h", "heading", reading_order=1)
    paragraph = build_element("p", "paragraph", reading_order=3)

    assert [
        item.id for item in headings_in_reading_order([title, heading, paragraph])
    ] == ["h", "t"]


def test_correlating_facts_are_projected_without_asking(structure_repair) -> None:
    facts = (HeadingGapFact("element-000002", 1, 3),)

    gaps = heading_gap_evidence(_elements(), facts, toolbox=structure_toolbox())

    assert gaps == (HeadingGap("element-000002", 1, 3),)
    assert structure_repair.requests == []


def test_an_empty_fact_list_is_an_answer_not_an_absence(structure_repair) -> None:
    gaps = heading_gap_evidence(_elements(), (), toolbox=structure_toolbox())

    assert gaps == ()
    assert structure_repair.requests == []


def test_facts_naming_an_unknown_element_ask_the_capability(structure_repair) -> None:
    facts = (HeadingGapFact("element-nope", 1, 3),)

    gaps = heading_gap_evidence(_elements(), facts, toolbox=structure_toolbox())

    assert structure_repair.operations("detect_heading_gaps")
    assert [gap.element_id for gap in gaps] == ["element-000002"]


def test_facts_with_a_level_mismatch_ask_the_capability(structure_repair) -> None:
    facts = (HeadingGapFact("element-000002", 1, 2),)

    gaps = heading_gap_evidence(_elements(), facts, toolbox=structure_toolbox())

    assert structure_repair.operations("detect_heading_gaps")
    assert [(gap.previous_level, gap.current_level) for gap in gaps] == [(1, 3)]


def test_without_a_toolbox_there_is_no_gap_and_no_local_computation() -> None:
    assert heading_gap_evidence(_elements(), None, toolbox=None) == ()


def test_a_refused_detection_means_no_gaps(structure_repair) -> None:
    structure_repair.fail_with = ToolboxInvalidInput("the request was refused")

    assert heading_gap_evidence(_elements(), None, toolbox=structure_toolbox()) == ()


def test_an_uncertain_operation_propagates(structure_repair) -> None:
    structure_repair.fail_with = ToolboxOperationCancelled("cancelled")

    with pytest.raises(ToolboxOperationCancelled):
        heading_gap_evidence(_elements(), None, toolbox=structure_toolbox())


def test_a_wait_timeout_propagates(structure_repair) -> None:
    structure_repair.fail_with = ToolboxOperationWaitTimeout("operation wait timed out")

    with pytest.raises(ToolboxOperationWaitTimeout):
        heading_gap_evidence(_elements(), None, toolbox=structure_toolbox())


def test_an_ordinary_timeout_means_no_gaps(structure_repair) -> None:
    structure_repair.fail_with = ToolboxTimeout("timed out")

    assert heading_gap_evidence(_elements(), None, toolbox=structure_toolbox()) == ()


def test_a_contract_violation_propagates(structure_repair) -> None:
    def _mutate(document: dict) -> None:
        document["heading_gaps"] = [
            {"element_id": "not-submitted", "previous_level": 1, "current_level": 3}
        ]

    structure_repair.mutate = _mutate

    with pytest.raises(ToolboxProviderOutputInvalid):
        heading_gap_evidence(_elements(), None, toolbox=structure_toolbox())


def test_an_over_cap_sequence_is_refused_without_a_request(structure_repair) -> None:
    elements = []
    for index in range(MAX_ITEMS + 1):
        element = build_element(
            f"element-{index:06d}", "heading", text="H", reading_order=index + 1
        )
        element.hierarchy_level = 1
        elements.append(element)

    assert heading_gap_evidence(elements, None, toolbox=structure_toolbox()) == ()
    assert structure_repair.requests == []


def test_a_recovered_run_submits_nothing(structure_repair, monkeypatch) -> None:
    monkeypatch.setattr(heading_gaps_module, "is_automatic_recovery", lambda: True)

    assert heading_gap_evidence(_elements(), None, toolbox=structure_toolbox()) == ()
    assert structure_repair.requests == []


def test_an_answer_naming_another_element_is_dropped(monkeypatch) -> None:
    monkeypatch.setattr(
        heading_gaps_module,
        "detect_heading_gaps",
        lambda headings, *, toolbox: (HeadingGap("element-nope", 1, 3),),
    )

    assert heading_gap_evidence(_elements(), None, toolbox=structure_toolbox()) == ()


def test_an_answer_with_a_stale_level_is_dropped(monkeypatch) -> None:
    monkeypatch.setattr(
        heading_gaps_module,
        "detect_heading_gaps",
        lambda headings, *, toolbox: (HeadingGap("element-000002", 1, 2),),
    )

    assert heading_gap_evidence(_elements(), None, toolbox=structure_toolbox()) == ()


def test_correlates_needs_a_real_heading_at_its_reported_level() -> None:
    elements = _elements()

    assert correlates(elements, [HeadingGap("element-000002", 1, 3)])
    assert not correlates(elements, [HeadingGap("element-000001", 1, 3)])
    assert not correlates(elements, [HeadingGap("element-000002", 1, 1)])
