"""Agent defects surface instead of becoming a silent missing region (#1025).

Provider failures, timeouts, validation errors and admission pressure keep the
existing degradation. A defect in the agent's own code must reach the caller,
where it is visible and testable, instead of being logged as a region failure.
"""

from __future__ import annotations

import importlib
from typing import Any

import pytest
from core_config_support import model_config, toolbox_config

from acessilia_core.agents.failures import is_programming_error


def _install_failing_agent(monkeypatch, module, error: BaseException) -> None:
    """Make the module's Agno agent raise ``error`` from its synchronous run."""

    class FailingAgent:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def run(self, **_kwargs: object) -> Any:
            raise error

    monkeypatch.setattr(module, "Agent", FailingAgent)
    monkeypatch.setattr(module, "get_agno_model", lambda *_args, **_kwargs: object())
    if module.__name__.endswith("data_agent"):
        monkeypatch.setattr(module, "load_region_prompt", lambda _key: "prompt")


async def _invoke(module):
    """Call the agent entry point exercised by the module."""
    if module.__name__.endswith("vision_agent"):
        return await module.VisionAgent(
            region_cache=None,
            toolbox=toolbox_config(),
            models=model_config(),
        ).describe_region(b"image", "embedded_image")
    return await module.DataAgent(
        models=model_config(),
        toolbox=toolbox_config(),
    ).process_region(b"image", "table")


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["vision_agent", "data_agent"])
@pytest.mark.parametrize(
    "error_type",
    [TypeError, AttributeError, KeyError, AssertionError, NotImplementedError],
)
async def test_a_programming_error_is_not_degraded(
    monkeypatch, agent_name, error_type
):
    module = importlib.import_module(f"acessilia_core.agents.{agent_name}")
    _install_failing_agent(monkeypatch, module, error_type("agent defect"))

    with pytest.raises(error_type, match="agent defect"):
        await _invoke(module)


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["vision_agent", "data_agent"])
async def test_a_provider_runtime_error_still_degrades(monkeypatch, agent_name):
    module = importlib.import_module(f"acessilia_core.agents.{agent_name}")
    _install_failing_agent(
        monkeypatch, module, RuntimeError("HTTP 500 from the provider")
    )

    assert await _invoke(module) is None


@pytest.mark.parametrize(
    "error", [TypeError("x"), KeyError("x"), AssertionError("x")]
)
def test_programming_errors_are_classified(error):
    assert is_programming_error(error)


@pytest.mark.parametrize(
    "error",
    [ValueError("x"), RuntimeError("x"), TimeoutError("x"), OSError("x")],
)
def test_expected_failure_classes_are_not_programming_errors(error):
    assert not is_programming_error(error)
