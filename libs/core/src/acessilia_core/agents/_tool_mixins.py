"""Shared body of the agents' tail-join Agno tool envelope."""

from __future__ import annotations

from typing import Protocol


class _JoinTail(Protocol):
    def __call__(
        self, blocks: list[str], mode: str, max_len: int, k: int
    ) -> list[str]: ...


class _TailJoin3(Protocol):
    def __call__(
        self,
        blocks: list[str],
        position: str | None,
        max_len: int,
        k: int,
        bot: str,
    ) -> list[str]: ...


def join_tail_tool(
    join_tail: _JoinTail,
    tailjoin3: _TailJoin3,
    blocks: list[str],
    mode: str,
    max_len: int,
    k: int,
    position: str | None,
    bot: str,
) -> list[str]:
    """Apply the plain tail-join or the position-conditioned ``tj3`` rule."""
    if position is not None:
        return tailjoin3(blocks, position, max_len, k, bot)
    return join_tail(blocks, mode, max_len, k)
