"""Formula handlers: MathML and spoken text for formula obligations.

``mathml`` and ``latex-verbalizer`` convert and speak each target formula
through the Toolbox (``toolbox_convert_latex`` and ``toolbox_verbalize_latex``,
which call the SDK's formula steps, ADR-0017); an unavailable capability fails
the method explicitly so the executor can try another one or replan. Both mark
implicit products with the variables the whole document uses (ADR-0036), while
outer-delimiter stripping and named-operator preparation (``bare_latex``,
``normalize_named_operators``, and pt-BR ``speak_named_operators``, #546) run
inside the Toolbox under ``math.convert@2`` and ``math.verbalize@2`` (#980,
#1112). Moved verbatim from the PDDL orchestrator once ADR-0017 was accepted
(#402, phase 3, step 6). ``latex-normalizer`` was retired in Core 0.3.37
(#804): its stripped LaTeX had no consumer.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

from acessilia_core.config import CoreConfig, ToolboxConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.formula_tools import label_spoken_formula
from acessilia_core.i18n import n, t
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import record_derived
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.elements import _formula_elements_for_obligation
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    marked_latex,
    record_conversion,
)
from acessilia_core.pipeline.handlers import messages as step_messages
from acessilia_core.pipeline.unread_formulas import is_unread_formula
from acessilia_core.toolbox.toolbox_math_tools import (
    MSG_MATHML_UNAVAILABLE,
    MSG_SPEECH_UNAVAILABLE,
    MathCapabilityUnavailable,
    toolbox_convert_latex,
    toolbox_verbalize_latex,
)


def _record(element: ManifestElement, key: str, value: str, variables: frozenset[str]) -> None:
    element.metadata[key] = value
    record_conversion(element, key, value, variables)
    record_derived(element, key)


def convert_formula(element: ManifestElement, variables: frozenset[str], *, toolbox: ToolboxConfig) -> str:
    """Convert ``element``'s marked LaTeX to MathML via ``math.convert@2`` and record it.

    Returns the MathML, or ``""`` when the formula has no LaTeX or the
    Toolbox rejected it (nothing is recorded then). Raises
    :class:`MathCapabilityUnavailable` when the capability cannot serve.
    Shared by the ``mathml`` method and the causal profile's
    ``math.convert@2`` action (#934, #1112).
    """
    latex = marked_latex(element, variables)
    mathml = toolbox_convert_latex(latex, toolbox=toolbox) if latex else ""
    if mathml:
        _record(element, "mathml", mathml, variables)
    return mathml


def verbalize_formula(element: ManifestElement, variables: frozenset[str], *, toolbox: ToolboxConfig) -> str:
    """Speak ``element``'s marked LaTeX (pt-BR) via ``math.verbalize@2`` and record it.

    Same contract as :func:`convert_formula`, for ``metadata.verbalization``:
    shared by the ``latex-verbalizer`` method and the ``math.verbalize@2``
    action (#934, #1112). ``label_spoken_formula`` keeps the core's display
    formula prefix while ``math.verbalize@2`` handles delimiter stripping and
    pt-BR named-operator speech on the Toolbox side.
    """
    latex = marked_latex(element, variables)
    spoken = (
        label_spoken_formula(toolbox_verbalize_latex(latex, toolbox=toolbox))
        if latex
        else ""
    )
    if spoken:
        _record(element, "verbalization", spoken, variables)
    return spoken


class FormulaProduction(Protocol):
    """A per-formula production: :func:`convert_formula` or :func:`verbalize_formula`."""

    def __call__(self, element: ManifestElement, variables: frozenset[str], *, toolbox: ToolboxConfig) -> str: ...


class FormulaMethodHandler(Protocol):
    """An executor handler of a formula method, bound to the run's config."""

    def __call__(self, manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig) -> MethodResult: ...


@dataclass(frozen=True)
class _FormulaMethod:
    """What tells the ``mathml`` and ``latex-verbalizer`` methods apart."""

    name: str
    produce: FormulaProduction
    unavailable: str
    generated: tuple[str, str]
    partial: tuple[str, str]


_MATHML = _FormulaMethod(
    "mathml", convert_formula, MSG_MATHML_UNAVAILABLE,
    step_messages.MSG_MATHML_GENERATED, step_messages.MSG_MATHML_GENERATED_PARTIAL,
)
_SPEECH = _FormulaMethod(
    "latex-verbalizer", verbalize_formula, MSG_SPEECH_UNAVAILABLE,
    step_messages.MSG_VERBALIZATION_GENERATED, step_messages.MSG_VERBALIZATION_GENERATED_PARTIAL,
)


def _formula_method_handler(method: _FormulaMethod, name: str, doc: str) -> FormulaMethodHandler:
    """The executor handler of ``method``, under its historical name."""

    def handler(manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig) -> MethodResult:
        # Each target formula; an unavailable capability fails the method (ADR-0007).
        elements = _formula_elements_for_obligation(manifest, obligation_id)
        if not elements:
            return MethodResult(success=False, validated=False, message=t(step_messages.MSG_MATH_NO_FORMULA))
        produced = 0
        variables = document_variables(manifest)
        for element in elements:
            if is_unread_formula(element, manifest.source.media_type):
                continue  # its text is not LaTeX: a conversion would change the meaning
            try:
                produced += bool(method.produce(element, variables, toolbox=config.toolbox))
            except MathCapabilityUnavailable as exc:
                logger.warning("Handler {}: {}", method.name, exc)
                return MethodResult(
                    success=False, validated=False, message=t(method.unavailable).format(reason=exc.reason)
                )
        if produced == len(elements):
            return MethodResult(
                success=True, validated=True, message=n(*method.generated, produced).format(count=produced)
            )
        return MethodResult(
            success=False,
            validated=False,
            message=n(*method.partial, len(elements)).format(done=produced, total=len(elements)),
        )

    handler.__name__ = handler.__qualname__ = name
    handler.__doc__ = doc
    return handler


_handle_mathml_method = _formula_method_handler(
    _MATHML,
    "_handle_mathml_method",
    """Convert the target formulas' LaTeX to MathML (metadata.mathml) via math.convert.

    An unavailable math.convert fails the method explicitly (no local
    conversion, ADR-0007), so the executor can try another method or replan.
    """,
)
_handle_latex_verbalizer_method = _formula_method_handler(
    _SPEECH,
    "_handle_latex_verbalizer_method",
    """Generate the pt-BR verbalization of the formulas (metadata.verbalization) via math.verbalize.

    An unavailable math.verbalize fails the method explicitly (no local
    verbalizer, ADR-0007).
    """,
)

#: The formula methods by name, as the executor's registry binds them.
FORMULA_METHOD_HANDLERS: Mapping[str, FormulaMethodHandler] = MappingProxyType({
    "mathml": _handle_mathml_method,
    "latex-verbalizer": _handle_latex_verbalizer_method,
})
