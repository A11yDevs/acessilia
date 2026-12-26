"""The presentation of spoken formulas.

Recognition, MathML conversion and speech run on the Toolbox
(``math.recognize``, ``math.convert``, ``math.verbalize``; see
libs/core/src/acessilia_core/toolbox/toolbox_math_tools.py and ADR-0007).
"""

from __future__ import annotations

__all__ = ["label_spoken_formula"]


def label_spoken_formula(spoken: str) -> str:
    """Prefix the spoken text of a formula with the core's "Fórmula:" label.

    The spoken text comes from ``math.verbalize``; the label is how the core
    presents it in alt text and plain-text exports.
    """
    spoken = spoken.strip()
    return f"Fórmula: {spoken}" if spoken else ""
