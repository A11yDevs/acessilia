"""Bound an awaited call by the time left before a deadline.

One helper shared by the stages that must hand the extraction-wide deadline to
their own sub-calls (#603, #1123): it awaits a coroutine, or raises the
Toolbox's typed timeout once the budget passes, so a hung provider degrades or
fails instead of outliving the extraction.
"""

from __future__ import annotations

import asyncio
from typing import Any

from acessilia_sdk.toolbox import ToolboxTimeout


async def within(budget: float | None, call: Any, *, provider: str) -> Any:
    """Await ``call``, or raise ``ToolboxTimeout`` once ``budget`` seconds pass.

    ``None`` is no budget of its own: the caller's wider deadline applies.
    ``call`` must be a coroutine, closed if the budget is already spent so it
    cannot warn as never awaited.
    """
    if budget is None:
        return await call
    message = (
        f"{provider} did not answer within the {max(budget, 0):.0f} s left "
        "before the extraction deadline"
    )
    if budget <= 0:
        call.close()
        raise ToolboxTimeout(message)
    try:
        return await asyncio.wait_for(call, timeout=budget)
    except TimeoutError as exc:
        raise ToolboxTimeout(message) from exc


__all__ = ["within"]
