"""The Toolbox cuts the repetition of a salvaged vision answer (#1305)."""

from __future__ import annotations

import json

import pytest
from core_config_support import toolbox_config
from pydantic import ValidationError
from visual_context_support import unavailable

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.salvage import salvage_truncated_description
from acessilia_core.manifest.visual_context_wire import MAX_COLLAPSE_CHARS
from acessilia_core.toolbox.repetition import collapse_repetition
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)

TOOLBOX = toolbox_config()
INTRO = "The table of the elements, on a blue background."


def _cut_answer(description: str) -> ValidationError:
    """The error of an answer cut off inside ``description``."""
    raw = '{"kind": "description", "description": ' + json.dumps(description)[:-1]
    with pytest.raises(ValidationError) as info:
        VisionOutput.model_validate_json(raw)
    return info.value


@pytest.mark.asyncio
async def test_the_request_carries_only_the_text(visual_context) -> None:
    assert await collapse_repetition("one " * 20 + "two", toolbox=TOOLBOX) == "one two"
    [request] = visual_context.requests
    assert request["collapse_repetition"] is True
    assert request["scene_text"] == request["surrounding_text"] == request["mentioned_elements"] == []


@pytest.mark.asyncio
async def test_a_loop_longer_than_one_request_still_leaves_one_copy(visual_context) -> None:
    text = f"{INTRO} " + "Ununennium, " * 1500

    assert await collapse_repetition(text, toolbox=TOOLBOX) == f"{INTRO} Ununennium,"
    assert len(visual_context.requests) > 1
    assert all(len(request["description"]) <= MAX_COLLAPSE_CHARS for request in visual_context.requests)


@pytest.mark.asyncio
@pytest.mark.parametrize("length", [1, 5_999, 6_000, 6_001, 30_000])
async def test_a_long_text_without_a_loop_comes_back_whole(visual_context, length) -> None:
    text = " ".join(f"word{index}" for index in range(length))[:length]
    assert await collapse_repetition(text, toolbox=TOOLBOX) == text.strip()


@pytest.mark.asyncio
async def test_a_last_sentence_that_ended_is_kept(visual_context) -> None:
    salvaged = await salvage_truncated_description(_cut_answer(f"{INTRO} It has colours. "), toolbox=TOOLBOX)
    assert salvaged is not None and salvaged.description == f"{INTRO} It has colours."


@pytest.mark.asyncio
async def test_without_the_toolbox_nothing_is_salvaged(visual_context) -> None:
    visual_context.fail_with = unavailable()
    assert await salvage_truncated_description(_cut_answer(f"{INTRO} And"), toolbox=TOOLBOX) is None


@pytest.mark.asyncio
async def test_a_fragment_is_dropped_without_a_call(visual_context) -> None:
    assert await salvage_truncated_description(_cut_answer("A table."), toolbox=TOOLBOX) is None
    assert visual_context.requests == []


@pytest.mark.asyncio
async def test_a_cancellation_and_an_invalid_answer_propagate(visual_context) -> None:
    visual_context.mutate = lambda document: document.pop("repetition_collapsed")
    with pytest.raises(ToolboxProviderOutputInvalid):
        await collapse_repetition(INTRO, toolbox=TOOLBOX)
    visual_context.fail_with = ToolboxOperationCancelled("cancelled")
    with pytest.raises(ToolboxOperationCancelled):
        await collapse_repetition(INTRO, toolbox=TOOLBOX)
