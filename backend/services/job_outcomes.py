"""The outcome a job callback returns to the queue (#829 review)."""

from __future__ import annotations

from typing import Literal

#: The queue counts the callback's own result, not the job's status inferred
#: from whether an exception escaped: the worker handles user cancellation and
#: pipeline errors and returns normally. ``interrupted`` is a graceful
#: shutdown that preserves the job for resume, distinct from a cancellation.
JobOutcome = Literal["done", "error", "cancelled", "interrupted"]

__all__ = ["JobOutcome"]
