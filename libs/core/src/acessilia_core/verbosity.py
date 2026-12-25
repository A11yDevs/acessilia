"""Which level of detail each processing mode asks of the document (ADR-0028).

This is the Core's decision; the Toolbox only receives the level.
"""

from __future__ import annotations

from typing import Literal

Verbosity = Literal["basic", "detailed", "technical"]

_VERBOSITY_BY_MODE: dict[str, Verbosity] = {
    "baixo": "basic",
    "medio": "detailed",
    "normal": "detailed",
    "ocr": "detailed",
    "detalhado": "technical",
}


def verbosity_for_mode(mode: str) -> Verbosity:
    """The level of ``mode``; ``detailed`` for a mode nobody listed."""
    return _VERBOSITY_BY_MODE.get(mode, "detailed")


__all__ = ["Verbosity", "verbosity_for_mode"]
