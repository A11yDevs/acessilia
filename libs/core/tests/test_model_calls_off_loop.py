"""The agents' synchronous model calls run off the caller's event-loop thread.

The ``ModelCallRunner`` contract is thread identity, not event-loop
responsiveness: a synchronous model call must not execute on the loop thread.
Timing the loop under load measures the machine, not the contract (#1013).
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from queue import Empty, SimpleQueue
from threading import get_ident
from types import SimpleNamespace
from typing import Any

import pytest
from core_config_support import model_config, toolbox_config

from acessilia_core.agents import data_agent, vision_agent
from acessilia_core.agents.output_schemas import (
    DataCell,
    DataOutput,
    DataRow,
    VisionOutput,
)

VISION_DESCRIPTION = "A sentinel description recorded by the fake model."
DATA_CELL_TEXT = "sentinel cell text"


def _vision_output() -> VisionOutput:
    """A fresh vision result, so a test cannot mutate another test's output."""
    return VisionOutput(
        kind="description",
        description=VISION_DESCRIPTION,
        language="en",
        confidence=0.9,
    )


def _data_output() -> DataOutput:
    """A fresh data result, so a test cannot mutate another test's output."""
    return DataOutput(
        kind="table",
        rows=[DataRow(cells=[DataCell(text=DATA_CELL_TEXT)])],
        language="en",
        confidence=0.9,
    )


@pytest.fixture
def recorded_threads() -> SimpleQueue[int]:
    """The thread identities recorded by one test's fake ``Agent.run``."""
    return SimpleQueue()


def _recording_agent(
    output: VisionOutput | DataOutput, calls: SimpleQueue[int]
) -> type[Any]:
    """A fake Agno agent recording the thread of the actual synchronous call."""

    class RecordingAgent:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def run(self, **_kwargs: object) -> Any:
            calls.put(get_ident())
            return SimpleNamespace(content=output)

    return RecordingAgent


class _InlineRunner:
    """A deliberately incorrect runner: it executes the call on the loop thread."""

    async def run(self, call: Callable[[], Any], *, timeout: float, label: str) -> Any:
        return call()


async def _assert_inference_runs_off_loop(
    inference: Callable[[], Awaitable[Any]],
    expected_type: type,
    calls: SimpleQueue[int],
) -> Any:
    """Await an inference and require every model call to run off this thread."""
    loop_thread = get_ident()
    result = await inference()
    observed: list[int] = []
    while True:
        try:
            observed.append(calls.get_nowait())
        except Empty:
            break
    assert isinstance(result, expected_type)
    assert observed, "No synchronous model call was observed"
    assert loop_thread not in observed, (
        f"Model call ran on the event-loop thread {loop_thread}"
    )
    return result


@pytest.mark.asyncio
async def test_vision_inference_runs_off_event_loop_thread(
    monkeypatch, recorded_threads
):
    monkeypatch.setattr(
        vision_agent, "Agent", _recording_agent(_vision_output(), recorded_threads)
    )
    monkeypatch.setattr(vision_agent, "get_agno_model", lambda *_args, **_kwargs: object())
    agent = vision_agent.VisionAgent(
        region_cache=None, toolbox=toolbox_config(), models=model_config()
    )

    result = await _assert_inference_runs_off_loop(
        lambda: agent.describe_region(b"image", "embedded_image"),
        VisionOutput,
        recorded_threads,
    )

    assert result.kind == "description"
    assert result.description == VISION_DESCRIPTION


@pytest.mark.asyncio
async def test_data_inference_runs_off_event_loop_thread(
    monkeypatch, recorded_threads
):
    monkeypatch.setattr(
        data_agent, "Agent", _recording_agent(_data_output(), recorded_threads)
    )
    monkeypatch.setattr(data_agent, "get_agno_model", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(data_agent, "load_region_prompt", lambda _key: "prompt")
    agent = data_agent.DataAgent(models=model_config(), toolbox=toolbox_config())

    result = await _assert_inference_runs_off_loop(
        lambda: agent.process_region(b"image", "table"),
        DataOutput,
        recorded_threads,
    )

    assert result.kind == "table"
    assert result.rows[0].cells[0].text == DATA_CELL_TEXT


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_kind", ["vision", "data"])
async def test_inference_on_the_event_loop_thread_is_rejected(
    monkeypatch, recorded_threads, agent_kind
):
    runner = _InlineRunner()

    if agent_kind == "vision":
        monkeypatch.setattr(
            vision_agent, "Agent", _recording_agent(_vision_output(), recorded_threads)
        )
        monkeypatch.setattr(
            vision_agent, "get_agno_model", lambda *_args, **_kwargs: object()
        )
        agent = vision_agent.VisionAgent(
            region_cache=None,
            toolbox=toolbox_config(),
            models=model_config(),
            model_calls=runner,
        )
        inference = functools.partial(agent.describe_region, b"image", "embedded_image")
        expected_type = VisionOutput
    else:
        monkeypatch.setattr(
            data_agent, "Agent", _recording_agent(_data_output(), recorded_threads)
        )
        monkeypatch.setattr(
            data_agent, "get_agno_model", lambda *_args, **_kwargs: object()
        )
        monkeypatch.setattr(data_agent, "load_region_prompt", lambda _key: "prompt")
        agent = data_agent.DataAgent(
            models=model_config(), toolbox=toolbox_config(), model_calls=runner
        )
        inference = functools.partial(agent.process_region, b"image", "table")
        expected_type = DataOutput

    with pytest.raises(
        AssertionError, match="Model call ran on the event-loop thread"
    ):
        await _assert_inference_runs_off_loop(
            inference, expected_type, recorded_threads
        )
