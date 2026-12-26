"""Check what the vision model read of a formula, on the Toolbox (#1305).

``math.recognize@2`` separates the equation number of its own reading and scores
it against the text layer. ``document.visual.context@1`` does the same for a
reading the vision model gave; which reading to accept stays in the Core.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_core.manifest.toolbox_docstruct_capabilities import (
    PROPAGATING_ERRORS,
    invalid_answer,
    open_client,
    verified_binding,
    verified_document,
)
from acessilia_core.manifest.visual_context_wire import (
    COMPOSITION,
    CONTRACT,
    formula_reading_request,
)
from acessilia_sdk.toolbox import ToolboxError
from acessilia_sdk.toolbox.clients import ToolboxVisualContextClient

_LABEL = "formula reading check"


@dataclass(frozen=True)
class FormulaReading:
    """A formula's LaTeX without its equation number, and what was observed of it."""

    latex: str
    equation_number: str | None
    #: From 0 to 1; ``None`` when there was nothing to compare.
    agreement: float | None


async def check_formula_reading(
    latex: str, text_layer: str | None, *, toolbox: ToolboxConfig
) -> FormulaReading | None:
    """``latex`` checked against ``text_layer``, or ``None`` without an answer.

    An unavailable or refused call is logged and gives ``None``; an authority,
    cancellation or contract error propagates (ADR-0040). Empty LaTeX asks
    nothing.
    """
    if not latex.strip():
        return FormulaReading("", None, None)
    try:
        request = formula_reading_request(latex, text_layer)
        async with open_client(ToolboxVisualContextClient, toolbox) as client:
            envelope = await client.execute_document(
                request, use_remote_cache=toolbox.use_remote_cache
            )
            document = verified_document(
                envelope, contract=CONTRACT, operation=request["operation"], capability=_LABEL
            )
            verified_binding(document, request, composition=COMPOSITION, capability=_LABEL)
            return _reading(document)
    except PROPAGATING_ERRORS:
        raise
    except (ToolboxError, OSError, ValueError) as error:
        logger.warning("formula reading check refused: {}: {}", type(error).__name__, error)
        return None


def _reading(document: dict[str, Any]) -> FormulaReading:
    latex, number = document.get("latex"), document.get("equation_number")
    score = document.get("text_layer_agreement")
    if not isinstance(latex, str) or not (number is None or isinstance(number, str) and number):
        raise invalid_answer(_LABEL, "answered without a reading and its equation number")
    if score is not None and (
        isinstance(score, bool) or not isinstance(score, (int, float)) or not 0 <= score <= 1
    ):
        raise invalid_answer(_LABEL, "answered an agreement that is not between 0 and 1")
    return FormulaReading(latex, number, score)


__all__ = ["FormulaReading", "check_formula_reading"]
