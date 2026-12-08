"""The agent boundary's failure policy (#1025).

The boundary degrades only failures it can attribute to the provider or to the
answer contract. A defect in the agent's own code, or a fatal local error, must
reach the caller instead of being logged as a missing region.

Provider failures are recognized by a positive allowlist, not by a denylist of
built-in errors: known core wrappers and validation/transport types, plus
exceptions whose type comes from a provider package. A provider adapter that
raises a bare ``AttributeError``, ``KeyError`` or ``TypeError`` for a malformed
answer is treated as a defect; the adapter must translate such payloads into
``AgentRunError``/``RunIncompleteError`` or the provider's own exception type.
A plain ``RuntimeError`` is not degraded either: provider wrappers must raise a
typed provider error (Agno, OpenAI, Ollama, HTTP/transport) so its origin is
explicit. The pinned provider contract is covered in
``tests/test_provider_failure_contract.py``.
"""

from __future__ import annotations

import traceback

from pydantic import ValidationError

from acessilia_core.agents.run_helpers import AgentRunError, RunIncompleteError


class AgentInvariantError(RuntimeError):
    """An internal invariant of the agent did not hold: a local code defect."""


class AgentOutputMismatch(ValueError):
    """A valid answer that does not match the region kind that was requested."""


#: Errors that mean the agent's own code is wrong. They are never reported as
#: a provider failure.
#:
#: ``RecursionError`` is included: a payload too deep to handle is a local
#: parsing defect, not a transient provider failure. ``ImportError`` is
#: included for the same reason: a missing optional dependency is an
#: installation defect the caller must see.
_PROGRAMMING_ERRORS: tuple[type[BaseException], ...] = (
    ArithmeticError,
    AssertionError,
    AttributeError,
    ImportError,
    LookupError,
    NameError,
    NotImplementedError,
    RecursionError,
    SyntaxError,
    TypeError,
)

#: Fatal local failures are not code defects, but they are also not a region
#: that the pipeline may degrade over. ``CancelledError``, ``KeyboardInterrupt``
#: and ``SystemExit`` are ``BaseException`` and never reach this boundary.
_FATAL_LOCAL_ERRORS: tuple[type[BaseException], ...] = (MemoryError, SystemError)

_AGENT_DEFECTS: tuple[type[BaseException], ...] = (
    AgentInvariantError,
    *_FATAL_LOCAL_ERRORS,
    *_PROGRAMMING_ERRORS,
)

#: Failure classes the boundary may degrade. Generic ``RuntimeError`` is not
#: here: a provider wrapper must expose its typed failure, and a local
#: ``RuntimeError`` is a defect the caller must see. ``ConnectionError`` keeps
#: socket-level transport failures degradable; other ``OSError`` subclasses
#: (``FileNotFoundError``, ``PermissionError``) are local and propagate.
_EXPECTED_FAILURES: tuple[type[BaseException], ...] = (
    AgentOutputMismatch,
    AgentRunError,
    RunIncompleteError,
    ValidationError,
    TimeoutError,
    ConnectionError,
)

#: Packages whose exception types are provider/transport failures. This keeps
#: ``httpx.ReadTimeout``, ``openai.APIError``, ``ollama.ResponseError`` and
#: Agno's provider exceptions degradable without importing every optional SDK
#: client into the core's failure policy.
_PROVIDER_PACKAGES = frozenset({"agno", "httpcore", "httpx", "ollama", "openai"})


def is_agent_defect(error: BaseException) -> bool:
    """Whether ``error`` belongs to the known local-defect set.

    Unclassified local errors also propagate; callers deciding whether to
    degrade must use :func:`should_degrade`, not this predicate alone.
    """
    return isinstance(error, _AGENT_DEFECTS)


def is_provider_failure(error: BaseException) -> bool:
    """Whether ``error`` was raised by a provider package or transport.

    A provider-operated HTTP status on the exception, directly or under its
    ``response``, is provider evidence even when the exception type is local
    (the tests' rate-limit doubles use this shape).
    """
    if type(error).__module__.partition(".")[0] in _PROVIDER_PACKAGES:
        return True
    return (
        getattr(error, "status_code", None) is not None
        or getattr(getattr(error, "response", None), "status_code", None) is not None
    )


def should_degrade(error: BaseException) -> bool:
    """Whether the agent boundary may turn ``error`` into a missing region."""
    if is_agent_defect(error):
        return False
    return isinstance(error, _EXPECTED_FAILURES) or is_provider_failure(error)


def format_traceback(error: BaseException) -> str:
    """The exception's full traceback for the operational region-error log."""
    return "".join(traceback.format_exception(error))


def failure_summary(error: BaseException, limit: int = 300) -> str:
    """One line naming a failed call's error, short enough for element metadata."""
    if isinstance(error, ValidationError):
        return f"{type(error).__name__}: {short_validation_error(error, limit)}"
    text = " ".join(f"{type(error).__name__}: {error}".split())
    return text if len(text) <= limit else f"{text[:limit]}…"


def short_validation_error(error: ValidationError, limit: int = 300) -> str:
    """The causes of a validation error on one line, without the rejected answer.

    ``str(error)`` starts with a bare header ("1 validation error for ...") and
    embeds the answer itself, which can be 10 kB long.
    """
    causes = "; ".join(
        f"{'.'.join(map(str, item['loc']))}: {item['msg']}" if item["loc"] else item["msg"]
        for item in error.errors(include_url=False, include_input=False)
    )
    text = " ".join(causes.split()) or type(error).__name__
    return text if len(text) <= limit else f"{text[:limit]}…"
