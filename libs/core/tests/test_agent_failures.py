"""Agent defects surface instead of becoming a silent missing region (#1025).

Provider failures, timeouts, validation errors and admission pressure keep the
existing degradation. A defect in the agent's own code, or a fatal local
failure, must reach the caller, where it is visible and testable instead of
being logged as a region failure.
"""

from __future__ import annotations

import importlib
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from agno.exceptions import ModelProviderError
from core_config_support import model_config, toolbox_config
from pydantic import ValidationError

from acessilia_core.agents.failures import (
    AgentInvariantError,
    AgentOutputMismatch,
    is_agent_defect,
    should_degrade,
)
from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.agents.run_helpers import AgentRunError, RunIncompleteError

_VALIDATION_ERROR = ValidationError.from_exception_data(
    "AgentOutput",
    [{"type": "missing", "loc": ("kind",), "input": {}}],
)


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


class _RejectingRunner:
    """A runner that rejects the call before any provider work starts."""

    def __init__(self, error: BaseException) -> None:
        self.error = error

    async def run(self, call, *, timeout: float, label: str):
        raise self.error


async def _invoke(module, runner=None):
    """Call the agent entry point exercised by the module."""
    if module.__name__.endswith("vision_agent"):
        return await module.VisionAgent(
            region_cache=None,
            toolbox=toolbox_config(),
            models=model_config(),
            model_calls=runner,
        ).describe_region(b"image", "embedded_image")
    return await module.DataAgent(
        models=model_config(),
        toolbox=toolbox_config(),
        model_calls=runner,
    ).process_region(b"image", "table")


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["vision_agent", "data_agent"])
@pytest.mark.parametrize(
    "error",
    [
        TypeError("agent defect"),
        ValueError("agent defect"),
        AttributeError("agent defect"),
        KeyError("agent defect"),
        AssertionError("agent defect"),
        ImportError("agent defect"),
        NotImplementedError("agent defect"),
        RecursionError("agent defect"),
        AgentInvariantError("agent defect"),
    ],
    ids=[
        "type",
        "value",
        "attribute",
        "key",
        "assertion",
        "import",
        "not-implemented",
        "recursion",
        "invariant",
    ],
)
async def test_a_programming_error_is_not_degraded(monkeypatch, agent_name, error):
    module = importlib.import_module(f"acessilia_core.agents.{agent_name}")
    _install_failing_agent(monkeypatch, module, error)

    with pytest.raises(type(error), match="agent defect"):
        await _invoke(module)


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["vision_agent", "data_agent"])
@pytest.mark.parametrize("error_type", [MemoryError, SystemError])
async def test_a_fatal_local_error_is_not_degraded(monkeypatch, agent_name, error_type):
    module = importlib.import_module(f"acessilia_core.agents.{agent_name}")
    _install_failing_agent(monkeypatch, module, error_type("agent defect"))

    with pytest.raises(error_type, match="agent defect"):
        await _invoke(module)


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["vision_agent", "data_agent"])
@pytest.mark.parametrize("error_type", [ModelCallRejected, ModelCallClosed])
async def test_admission_rejection_and_shutdown_propagate(
    monkeypatch, agent_name, error_type
):
    module = importlib.import_module(f"acessilia_core.agents.{agent_name}")
    runner = _RejectingRunner(error_type("no capacity"))

    with pytest.raises(error_type, match="no capacity"):
        await _invoke(module, runner)


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["vision_agent", "data_agent"])
async def test_an_unclassified_runtime_error_is_not_degraded(
    monkeypatch, agent_name
):
    module = importlib.import_module(f"acessilia_core.agents.{agent_name}")
    _install_failing_agent(monkeypatch, module, RuntimeError("agent defect"))

    with pytest.raises(RuntimeError, match="agent defect"):
        await _invoke(module)


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["vision_agent", "data_agent"])
async def test_a_typed_provider_error_still_degrades(monkeypatch, agent_name):
    module = importlib.import_module(f"acessilia_core.agents.{agent_name}")
    _install_failing_agent(
        monkeypatch, module, ModelProviderError("HTTP 500 from the provider")
    )

    assert await _invoke(module) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("agent_name", ["vision_agent", "data_agent"])
@pytest.mark.parametrize(
    "error",
    [
        _VALIDATION_ERROR,
        TimeoutError("provider gave up"),
        AgentRunError("model run failed: unavailable"),
        RunIncompleteError("error", "Invalid API Key"),
        httpx.ReadTimeout("slow provider"),
        AgentOutputMismatch("kind mismatch"),
    ],
    ids=["validation", "timeout", "agent-run", "incomplete", "http", "kind-mismatch"],
)
async def test_expected_failures_still_degrade(monkeypatch, agent_name, error):
    module = importlib.import_module(f"acessilia_core.agents.{agent_name}")
    _install_failing_agent(monkeypatch, module, error)

    assert await _invoke(module) is None


_RATE_LIMITED_TYPE_ERROR = TypeError("429 rate limit metadata must be an int")
_RATE_LIMITED_TYPE_ERROR.status_code = 429


class _UnknownFailure(Exception):
    """An exception type that is neither a provider nor a known core failure."""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        TypeError("maximum context length must be an int"),
        AttributeError("context length metadata is missing"),
        ValueError("maximum context length must be positive"),
        _UnknownFailure("context length exceeded"),
        _RATE_LIMITED_TYPE_ERROR,
    ],
    ids=[
        "type-context",
        "attribute-context",
        "value-context",
        "unknown-context",
        "type-rate-limit",
    ],
)
async def test_a_defect_matching_a_retry_message_is_not_retried(
    monkeypatch, error
):
    """The retry heuristics must not run before the failure policy (R02-01)."""
    module = importlib.import_module("acessilia_core.agents.vision_agent")
    calls = {"run": 0, "downscale": 0}

    class FailingAgent:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def run(self, **_kwargs: object) -> Any:
            calls["run"] += 1
            raise error

    async def downscale(*_args, **_kwargs):
        calls["downscale"] += 1
        return b"smaller"

    monkeypatch.setattr(module, "Agent", FailingAgent)
    monkeypatch.setattr(module, "get_agno_model", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(module, "_downscale_image", downscale)

    with pytest.raises(type(error)):
        await _invoke(module)

    assert calls == {"run": 1, "downscale": 0}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error",
    [
        ValueError("maximum context length must be positive"),
        _UnknownFailure("context length exceeded"),
    ],
    ids=["value-context", "unknown-context"],
)
async def test_a_validation_error_matching_a_context_retry_message_is_not_retried(
    monkeypatch, error
):
    """The validation path applies the same policy before its context retry."""
    module = importlib.import_module("acessilia_core.agents.vision_agent")
    calls = {"run": 0, "downscale": 0}

    class AnsweringAgent:
        def __init__(self, **_kwargs: object) -> None:
            pass

        def run(self, **_kwargs: object) -> Any:
            calls["run"] += 1
            return SimpleNamespace(content={})

    async def downscale(*_args, **_kwargs):
        calls["downscale"] += 1
        return b"smaller"

    def fail_validation(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(module, "Agent", AnsweringAgent)
    monkeypatch.setattr(module, "get_agno_model", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(module, "_downscale_image", downscale)
    monkeypatch.setattr(module, "validate_structured_run", fail_validation)

    with pytest.raises(type(error)):
        await _invoke(module)

    assert calls == {"run": 1, "downscale": 0}


class _ProviderPackageError(Exception):
    """A fake exception whose type claims a provider package."""


_ProviderPackageError.__module__ = "agno.exceptions"


class _RateLimited(Exception):
    """A provider rejection that carries only its HTTP status."""

    status_code = 429


class _ResponseRateLimited(Exception):
    """A provider rejection whose status sits under an HTTP response object."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.response = SimpleNamespace(status_code=503)


@pytest.mark.parametrize(
    "error",
    [
        TypeError("x"),
        AttributeError("x"),
        KeyError("x"),
        AssertionError("x"),
        ImportError("x"),
        RecursionError("x"),
        AgentInvariantError("x"),
        MemoryError("x"),
        SystemError("x"),
    ],
)
def test_agent_defects_are_classified(error):
    assert is_agent_defect(error)
    assert not should_degrade(error)


@pytest.mark.parametrize(
    "error", [ValueError("x"), RuntimeError("x"), FileNotFoundError("x")]
)
def test_an_unclassified_local_error_does_not_degrade(error):
    """Unclassified local errors propagate unless explicitly classified."""
    assert not is_agent_defect(error)
    assert not should_degrade(error)


@pytest.mark.parametrize(
    "error",
    [
        _VALIDATION_ERROR,
        TimeoutError("x"),
        AgentRunError("x"),
        RunIncompleteError("error", "x"),
        ConnectionError("x"),
        httpx.ReadTimeout("x"),
        _ProviderPackageError("x"),
        _RateLimited("x"),
        _ResponseRateLimited("x"),
        AgentOutputMismatch("x"),
    ],
)
def test_expected_failures_are_classified(error):
    assert not is_agent_defect(error)
    assert should_degrade(error)
