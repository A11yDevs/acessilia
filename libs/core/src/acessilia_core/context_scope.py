"""One way to give a context variable a value for the length of a block."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TypeVar

T = TypeVar("T")


@contextmanager
def scoped(variable: ContextVar[T], value: T) -> Iterator[None]:
    """``variable`` holds ``value`` inside the block, and its earlier value after it."""
    token = variable.set(value)
    try:
        yield
    finally:
        variable.reset(token)


__all__ = ["scoped"]
