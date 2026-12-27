"""Check what the vision model read of a formula, on the Toolbox (#1305).

``math.recognize@2`` separates the equation number of its own reading and scores
it against the text layer. ``document.visual.context@1`` does the same for a
reading the vision model gave; which reading to accept stays in the Core.
"""

from __future__ import annotations

from acessilia_core.agents.salvage import RegionOwner
from acessilia_core.config import ToolboxConfig
from acessilia_core.manifest.toolbox_visual_context import read_formula
from acessilia_core.manifest.visual_context_wire import FormulaReading


async def check_formula_reading(
    latex: str, text_layer: str | None, *, owner: RegionOwner, toolbox: ToolboxConfig
) -> FormulaReading | None:
    """``latex`` checked against ``text_layer``, or ``None`` without an answer.

    The call is journaled and its decision recorded for ``owner``. A call
    without an answer is recorded as ``degraded``. ``None`` means that another
    try may answer (an outage). An input the Toolbox refuses, or one over its
    bound, would be refused again: the LaTeX comes back as it was, with no
    number and no agreement, so a formula with a text layer has no evidence
    for the reading and refuses it. An authority, cancellation, timeout,
    recovery or contract error propagates (ADR-0040). Empty LaTeX asks nothing.
    """
    if not latex.strip():
        return FormulaReading("", None, None)
    outcome = await read_formula(
        owner.manifest,
        element_id=owner.target_id,
        latex=latex,
        text_layer=text_layer,
        toolbox=toolbox,
        ports=owner.ports,
    )
    # What was observed is adopted whatever the caller then decides of the
    # LaTeX: a refused reading is recorded on the element with its agreement.
    outcome.settle(
        owner.manifest,
        applied="degraded" if outcome.answer is None else "adopted",
        ports=owner.ports,
        mark=owner.is_element,
    )
    if outcome.failure is not None and not outcome.failure.retryable:
        return FormulaReading(latex, None, None)
    return outcome.answer


__all__ = ["FormulaReading", "check_formula_reading"]
