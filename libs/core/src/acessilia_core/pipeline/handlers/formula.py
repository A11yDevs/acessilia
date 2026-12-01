"""Formula handlers: MathML and spoken text for formula obligations.

``mathml`` and ``latex-verbalizer`` convert and speak each target formula
through the Toolbox (``toolbox_convert_latex`` and ``toolbox_verbalize_latex``,
which call the SDK's formula steps, ADR-0017); an unavailable capability fails
the method explicitly so the executor can try another one or replan. Both mark
implicit products with the variables the whole document uses, as the canonical
build does, and normalize the few named operators whose printed name a
recognizer may space out (``\\operatorname{D o m}``), so the speech applies the
operator instead of reading a product of letters (#546). Moved verbatim from
the PDDL orchestrator once ADR-0017 was accepted (#402, phase 3, step 6).
``latex-normalizer`` was retired in Core 0.3.37 (#804): its stripped LaTeX had
no consumer, and both conversions strip the delimiters from their own input.
"""

from __future__ import annotations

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
from acessilia_core.toolbox.toolbox_math_tools import (
    MSG_MATHML_UNAVAILABLE,
    MSG_SPEECH_UNAVAILABLE,
    MathCapabilityUnavailable,
    toolbox_convert_latex,
    toolbox_verbalize_latex,
)
from docstruct.text.named_operators import speak_named_operators


def _record(element: ManifestElement, key: str, value: str, variables: frozenset[str]) -> None:
    element.metadata[key] = value
    record_conversion(element, key, value, variables)
    record_derived(element, key)


def convert_formula(element: ManifestElement, variables: frozenset[str], *, toolbox: ToolboxConfig) -> str:
    """Convert ``element``'s marked LaTeX to MathML via ``math.convert`` and record it.

    Returns the MathML, or ``""`` when the formula has no LaTeX or the
    Toolbox rejected it (nothing is recorded then). Raises
    :class:`MathCapabilityUnavailable` when the capability cannot serve.
    Shared by the ``mathml`` method and the causal profile's
    ``math.convert@1`` action (#934).
    """
    latex = marked_latex(element, variables)
    mathml = toolbox_convert_latex(latex, toolbox=toolbox) if latex else ""
    if mathml:
        _record(element, "mathml", mathml, variables)
    return mathml


def verbalize_formula(element: ManifestElement, variables: frozenset[str], *, toolbox: ToolboxConfig) -> str:
    """Speak ``element``'s marked LaTeX (pt-BR) via ``math.verbalize`` and record it.

    Same contract as :func:`convert_formula`, for ``metadata.verbalization``:
    shared by the ``latex-verbalizer`` method and the ``math.verbalize@1``
    action (#934).
    """
    latex = marked_latex(element, variables)
    spoken = (
        label_spoken_formula(toolbox_verbalize_latex(speak_named_operators(latex), toolbox=toolbox))
        if latex
        else ""
    )
    if spoken:
        _record(element, "verbalization", spoken, variables)
    return spoken


def _handle_mathml_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Convert the target formulas' LaTeX to MathML (metadata.mathml) via math.convert.

    An unavailable math.convert fails the method explicitly (no local
    conversion, ADR-0007), so the executor can try another method or replan.
    """
    elements = _formula_elements_for_obligation(manifest, obligation_id)
    if not elements:
        return MethodResult(success=False, validated=False, message=t(step_messages.MSG_MATH_NO_FORMULA))
    converted = 0
    variables = document_variables(manifest)
    for element in elements:
        try:
            mathml = convert_formula(element, variables, toolbox=config.toolbox)
        except MathCapabilityUnavailable as exc:
            logger.warning("Handler mathml: {}", exc)
            return MethodResult(
                success=False,
                validated=False,
                message=t(MSG_MATHML_UNAVAILABLE).format(reason=exc.reason),
            )
        if mathml:
            converted += 1
    if converted == len(elements):
        return MethodResult(
            success=True,
            validated=True,
            message=n(*step_messages.MSG_MATHML_GENERATED, converted).format(count=converted),
        )
    return MethodResult(
        success=False,
        validated=False,
        message=n(*step_messages.MSG_MATHML_GENERATED_PARTIAL, len(elements)).format(
            done=converted, total=len(elements)
        ),
    )


def _handle_latex_verbalizer_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Generate the pt-BR verbalization of the formulas (metadata.verbalization) via math.verbalize.

    An unavailable math.verbalize fails the method explicitly (no local
    verbalizer, ADR-0007).
    """
    elements = _formula_elements_for_obligation(manifest, obligation_id)
    if not elements:
        return MethodResult(success=False, validated=False, message=t(step_messages.MSG_MATH_NO_FORMULA))
    verbalized = 0
    variables = document_variables(manifest)
    for element in elements:
        try:
            spoken = verbalize_formula(element, variables, toolbox=config.toolbox)
        except MathCapabilityUnavailable as exc:
            logger.warning("Handler latex-verbalizer: {}", exc)
            return MethodResult(
                success=False,
                validated=False,
                message=t(MSG_SPEECH_UNAVAILABLE).format(reason=exc.reason),
            )
        if spoken:
            verbalized += 1
    if verbalized == len(elements):
        return MethodResult(
            success=True,
            validated=True,
            message=n(*step_messages.MSG_VERBALIZATION_GENERATED, verbalized).format(
                count=verbalized
            ),
        )
    return MethodResult(
        success=False,
        validated=False,
        message=n(*step_messages.MSG_VERBALIZATION_GENERATED_PARTIAL, len(elements)).format(
            done=verbalized, total=len(elements)
        ),
    )
