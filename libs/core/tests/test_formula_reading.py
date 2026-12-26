"""The Toolbox checks what the vision model read of a formula (#1305)."""

from __future__ import annotations

import pytest
from core_config_support import toolbox_config
from operations_support import FakeOperations
from pddl_support import build_element
from visual_context_support import region_owner, unavailable

from acessilia_core.capability_records import capability_failure_counts
from acessilia_core.manifest.visual_context_wire import MAX_FORMULA_CHARS
from acessilia_core.pipeline.enrichment.formula_check import (
    FormulaReading,
    check_formula_reading,
)
from acessilia_core.pipeline.enrichment.formula_recording import separate_read_number
from acessilia_sdk.toolbox.errors import (
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxOperationWaitTimeout,
    ToolboxProviderOutputInvalid,
)

TOOLBOX = toolbox_config()


@pytest.mark.asyncio
async def test_the_number_does_not_lower_the_agreement(visual_context) -> None:
    """RV-04 (#1131): ``x = 1 (123)`` scored 0.667 with its number compared."""
    reading = await check_formula_reading("x = 1 (123)", "x = 1", owner=region_owner(), toolbox=TOOLBOX)

    assert reading == FormulaReading("x = 1", "123", 1.0)
    [request] = visual_context.requests
    assert (request["operation"], request["latex"], request["text_layer"]) == (
        "check_formula_reading", "x = 1 (123)", "x = 1",
    )


@pytest.mark.asyncio
async def test_without_a_text_layer_there_is_no_score(visual_context) -> None:
    assert await check_formula_reading(r"x=y\tag{1}", None, owner=region_owner(), toolbox=TOOLBOX) == FormulaReading("x=y", "1", None)


@pytest.mark.asyncio
async def test_an_empty_reading_asks_nothing(visual_context) -> None:
    assert await check_formula_reading(" ", "x", owner=region_owner(), toolbox=TOOLBOX) == FormulaReading("", None, None)
    assert visual_context.requests == []


@pytest.mark.asyncio
async def test_only_an_outage_leaves_the_reading_for_another_try(visual_context) -> None:
    """An input that would be refused again comes back as it was, with no evidence for it."""
    too_long = "x" * (MAX_FORMULA_CHARS + 1)
    owner = region_owner()
    assert await check_formula_reading(too_long, "x", owner=owner, toolbox=TOOLBOX) == FormulaReading(too_long, None, None)
    assert [record["applied"] for record in owner.ports.capability_records] == ["degraded"]
    visual_context.fail_with = ToolboxInvalidInput("refused")
    assert await check_formula_reading("x (1)", "x", owner=region_owner(), toolbox=TOOLBOX) == FormulaReading("x (1)", None, None)
    visual_context.fail_with = unavailable()
    assert await check_formula_reading("x", None, owner=region_owner(), toolbox=TOOLBOX) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wrong", [{"latex": None}, {"equation_number": 1}, {"equation_number": ""},
              {"text_layer_agreement": 1.5}, {"text_layer_agreement": True},
              {"text_layer_agreement": float("nan")}, {"text_layer_agreement": float("inf")},
              {"latex": "x" * (MAX_FORMULA_CHARS + 1)}, {"note": "another field"}],
)
async def test_an_invalid_answer_propagates(visual_context, wrong) -> None:
    visual_context.mutate = lambda document: document.update(wrong)
    with pytest.raises(ToolboxProviderOutputInvalid):
        await check_formula_reading("x = 1", "x = 1", owner=region_owner(), toolbox=TOOLBOX)


@pytest.mark.asyncio
@pytest.mark.parametrize("missing", ["latex", "equation_number", "text_layer_agreement"])
async def test_a_missing_field_is_not_a_null_one(visual_context, missing) -> None:
    """RV-03 (#1320): the published schema requires the three, ``null`` or not."""
    visual_context.mutate = lambda document: document.pop(missing)
    owner = region_owner()
    with pytest.raises(ToolboxProviderOutputInvalid):
        await check_formula_reading("x = 1", None, owner=owner, toolbox=TOOLBOX)
    assert "adopted" not in [record["applied"] for record in owner.ports.capability_records]


@pytest.mark.asyncio
async def test_a_cancellation_propagates(visual_context) -> None:
    visual_context.fail_with = ToolboxOperationCancelled("cancelled")
    with pytest.raises(ToolboxOperationCancelled):
        await check_formula_reading("x = 1", None, owner=region_owner(), toolbox=TOOLBOX)


@pytest.mark.asyncio
async def test_a_check_is_journaled_and_recorded_for_its_element(visual_context) -> None:
    operations = FakeOperations()
    owners = [region_owner(operations, target) for target in ("pic-1", "pic-2", "pic-1")]
    for owner in owners:
        await check_formula_reading("x = 1", "x = 1", owner=owner, toolbox=TOOLBOX)

    first, second, resumed = operations.begins
    assert first["capability"] == "document.visual.context@1"
    assert first["kind"] != second["kind"] and first == resumed
    [record] = owners[0].ports.capability_records
    assert (record["operation"], record["applied"], record["target_ids"], record["operation_id"]) == (
        "check_formula_reading", "adopted", ["pic-1"], "op-1",
    )
    assert record["response_fingerprint"] and record["versions"]


@pytest.mark.asyncio
async def test_a_failed_check_is_recorded_and_marked_until_it_answers(visual_context) -> None:
    owner = region_owner()
    visual_context.fail_with = unavailable()
    assert await check_formula_reading("x", None, owner=owner, toolbox=TOOLBOX) is None
    [record] = owner.ports.capability_records
    assert (record["applied"], record["reason"]) == ("degraded", "ToolboxProviderUnavailable")
    assert capability_failure_counts(owner.manifest) == {"ToolboxProviderUnavailable": 1}

    visual_context.fail_with = None
    assert await check_formula_reading("x", None, owner=owner, toolbox=TOOLBOX) is not None
    assert capability_failure_counts(owner.manifest) == {}


@pytest.mark.asyncio
async def test_a_region_of_the_pilot_leaves_no_marker(visual_context) -> None:
    visual_context.fail_with = unavailable()
    owner = region_owner(is_element=False)
    assert await check_formula_reading("x", None, owner=owner, toolbox=TOOLBOX) is None
    assert len(owner.ports.capability_records) == 1 and owner.manifest.observations == []


@pytest.mark.asyncio
async def test_a_timeout_propagates_without_a_decided_state(visual_context) -> None:
    visual_context.fail_with = ToolboxOperationWaitTimeout("late")
    owner = region_owner()
    with pytest.raises(ToolboxOperationWaitTimeout):
        await check_formula_reading("x", None, owner=owner, toolbox=TOOLBOX)
    assert owner.ports.capability_records == []


def test_a_latex_label_alone_still_marks_the_formula_as_latex() -> None:
    element = build_element("f", "formula", text=r"x=y\tag{1}")
    separate_read_number(element, FormulaReading("x=y", "1", None))
    assert element.text == "x=y"
    assert element.metadata["equation_number"] == "1"
    assert element.metadata["latex_markup"] is True


def test_a_plain_label_does_not_and_the_source_number_wins() -> None:
    element = build_element("f", "formula", text="x = y (1)", metadata={"equation_number": "7"})
    separate_read_number(element, FormulaReading("x = y", "1", None))
    assert (element.text, element.metadata["equation_number"]) == ("x = y", "7")
    assert "latex_markup" not in element.metadata


@pytest.mark.parametrize("reading", [None, FormulaReading("x", None, None), FormulaReading("x", "see page 3", None)])
def test_without_a_printable_number_the_text_stays(reading) -> None:
    element = build_element("f", "formula", text=r"x \tag{1}")
    separate_read_number(element, reading)
    assert element.text == r"x \tag{1}"
    assert "equation_number" not in element.metadata
