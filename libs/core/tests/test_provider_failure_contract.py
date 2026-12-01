"""The pinned provider adapters map onto the agent degradation allowlist (#1032).

These are contract tests, not live provider calls: they construct the exception
types the pinned Agno, OpenAI, Ollama and HTTP clients raise for the common
failure shapes. The agent boundary must keep degrading those, while a plain
``RuntimeError`` with no provider type or status is a local defect.
"""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from agno.exceptions import (
    ContextWindowExceededError,
    ModelAuthenticationError,
    ModelProviderError,
    ModelRateLimitError,
    RemoteServerUnavailableError,
)
from agno.models.message import Message
from agno.models.openai.like import OpenAILike
from ollama import ResponseError
from ollama._types import ChatResponse
from openai import (
    APIConnectionError,
    APIResponseValidationError,
    APITimeoutError,
    AuthenticationError,
    RateLimitError,
)
from pydantic import ValidationError

from acessilia_core.agents.failures import should_degrade

_REQUEST = httpx.Request("POST", "https://provider.test/v1/chat")
_AUTH_RESPONSE = httpx.Response(401, request=_REQUEST, json={"error": "unauthorized"})
_RATE_RESPONSE = httpx.Response(429, request=_REQUEST, json={"error": "rate limited"})


def _validation_error() -> ValidationError:
    return ValidationError.from_exception_data(
        "AgentOutput",
        [{"type": "missing", "loc": ("kind",), "input": {}}],
    )


@pytest.mark.parametrize(
    "factory",
    [
        lambda: ModelAuthenticationError("invalid API key"),
        lambda: ModelRateLimitError("429 too many requests"),
        lambda: ContextWindowExceededError("maximum context length exceeded"),
        lambda: ModelProviderError("HTTP 500 from the provider"),
        lambda: RemoteServerUnavailableError("connection refused"),
        lambda: AuthenticationError(
            "unauthorized", response=_AUTH_RESPONSE, body={"error": "unauthorized"}
        ),
        lambda: RateLimitError(
            "rate limited", response=_RATE_RESPONSE, body={"error": "rate limited"}
        ),
        lambda: APITimeoutError(request=_REQUEST),
        lambda: APIConnectionError(request=_REQUEST),
        lambda: APIResponseValidationError(_RATE_RESPONSE, {"error": "malformed"}),
        lambda: ResponseError("rate limited", status_code=429),
        lambda: httpx.ReadTimeout("timed out"),
        lambda: httpx.ConnectError("connection refused"),
        lambda: ConnectionError("socket failed"),
        _validation_error,
        lambda: TimeoutError("provider gave up"),
    ],
    ids=[
        "agno-authentication",
        "agno-rate-limit",
        "agno-context-overflow",
        "agno-provider",
        "agno-unavailable",
        "openai-authentication",
        "openai-rate-limit",
        "openai-timeout",
        "openai-connection",
        "openai-response-validation",
        "ollama-response",
        "httpx-timeout",
        "httpx-connection",
        "builtin-connection",
        "pydantic-validation",
        "builtin-timeout",
    ],
)
def test_pinned_provider_failures_stay_on_the_degradation_path(factory):
    assert should_degrade(factory())


def test_a_plain_runtime_error_is_not_a_provider_failure():
    """No provider type and no status: the caller must see the local defect."""
    assert not should_degrade(RuntimeError("local invariant failed"))


def test_a_local_file_error_is_not_a_provider_failure():
    """OSError is not blanket-degradable: local I/O defects must surface."""
    assert not should_degrade(FileNotFoundError("missing prompt"))


def test_the_openai_adapter_wraps_an_empty_choices_response():
    """The real Agno OpenAI adapter turns a malformed response into a typed error."""

    class Completions:
        def create(self, **_kwargs):
            return SimpleNamespace(choices=[])

    class Client:
        def __init__(self) -> None:
            self.chat = SimpleNamespace(completions=Completions())

        def is_closed(self) -> bool:
            return False

    model = OpenAILike(id="contract-model", api_key="contract-key")
    model.client = Client()

    with pytest.raises(ModelProviderError):
        model.invoke(
            [Message(role="user", content="hello")],
            Message(role="assistant"),
        )


def test_the_ollama_response_schema_requires_a_message():
    """A malformed Ollama payload fails as a structured-output ValidationError."""
    with pytest.raises(ValidationError):
        ChatResponse.model_validate({"model": "llama3", "done": True})
