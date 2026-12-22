"""The crop of a formula region, as the core creates and reads it (#639, #804)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FormulaCrop:
    """A formula's crop, or why there is none (``reason``).

    ``clip`` is the region the Toolbox applied, in its units. ``artifact_id``
    is the stored PNG, which ``math.recognize@2`` takes by reference; a crop
    read back from disk has none. ``image`` holds the bytes as well, for that
    case and for the vision fallback. The object is never persisted: only its
    bytes are.
    """

    image: bytes | None
    page_number: int
    clip: tuple[float, float, float, float] | None = None
    reason: str | None = None
    artifact_id: str | None = None
