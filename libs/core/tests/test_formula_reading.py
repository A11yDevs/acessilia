"""The Toolbox checks what the vision model read of a formula (#1305)."""

from __future__ import annotations

import pytest
from core_config_support import toolbox_config
from pddl_support import build_element
from visual_context_support import unavailable

from acessilia_core.manifest.visual_context_wire import MAX_FORMULA_CHARS
from acessilia_core.pipeline.enrichment.formula_recording import separate_read_number
from acessilia_core.toolbox.formula_reading import FormulaReading, check_formula_reading
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)

TOOLBOX = toolbox_config()


@pytest.mark.asyncio
async def test_the_number_does_not_lower_the_agreement(visual_context) -> None:
    """RV-04 (#1131): ``x = 1 (123)`` scored 0.667 with its number compared."""
    reading = await check_formula_reading("x = 1 (123)", "x = 1", toolbox=TOOLBOX)

    assert reading == FormulaReading("x = 1", "123", 1.0)
    [request] = visual_context.requests
    assert (request["operation"], request["latex"], request["text_layer"]) == (
        "check_formula_reading", "x = 1 (123)", "x = 1",
    )


@pytest.mark.asyncio
async def test_without_a_text_layer_there_is_no_score(visual_context) -> None:
    assert await check_formula_reading(r"x=y\tag{1}", None, toolbox=TOOLBOX) == FormulaReading("x=y", "1", None)


@pytest.mark.asyncio
async def test_an_empty_reading_asks_nothing(visual_context) -> None:
    assert await check_formula_reading(" ", "x", toolbox=TOOLBOX) == FormulaReading("", None, None)
    assert visual_context.requests == []


@pytest.mark.asyncio
async def test_no_answer_and_a_formula_too_long_give_none(visual_context) -> None:
    assert await check_formula_reading("x" * (MAX_FORMULA_CHARS + 1), None, toolbox=TOOLBOX) is None
    visual_context.fail_with = unavailable()
    assert await check_formula_reading("x", None, toolbox=TOOLBOX) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "wrong", [{"latex": None}, {"equation_number": 1}, {"equation_number": ""},
              {"text_layer_agreement": 1.5}, {"text_layer_agreement": True}],
)
async def test_an_invalid_answer_propagates(visual_context, wrong) -> None:
    visual_context.mutate = lambda document: document.update(wrong)
    with pytest.raises(ToolboxProviderOutputInvalid):
        await check_formula_reading("x = 1", "x = 1", toolbox=TOOLBOX)


@pytest.mark.asyncio
async def test_a_cancellation_propagates(visual_context) -> None:
    visual_context.fail_with = ToolboxOperationCancelled("cancelled")
    with pytest.raises(ToolboxOperationCancelled):
        await check_formula_reading("x = 1", None, toolbox=TOOLBOX)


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
