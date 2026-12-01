"""The agent boundary's failure policy (#1025).

Provider and validation failures degrade to a missing region answer; a defect
in the agent's own code must reach the caller instead of being logged as one of
those failures. The provider exceptions are intentionally not enumerated here:
Agno and its model clients raise a broad, version-dependent set of types, and
the region path must keep degrading all of them.
"""

from __future__ import annotations

import traceback

from pydantic import ValidationError

#: Errors that mean the agent's own code is wrong. They are never reported as
#: a provider failure. ``MemoryError`` and ``SystemError`` are deliberately
#: excluded: they are local fatal errors, not code defects.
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


def is_programming_error(error: BaseException) -> bool:
    """Whether ``error`` is a defect in the agent, not a provider failure."""
    return isinstance(error, _PROGRAMMING_ERRORS)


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
