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

import hashlib
from typing import Any

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.formula_tools import label_spoken_formula
from acessilia_core.i18n import n, t
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import FORMULA_CONVERSION_CONTEXT, record_derived
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.elements import (
    _element_to_block,
    _formula_elements_for_obligation,
    _text_kept_by_picture,
)
from acessilia_core.pipeline.handlers import messages as step_messages
from acessilia_core.toolbox.toolbox_math_tools import (
    MSG_MATHML_UNAVAILABLE,
    MSG_SPEECH_UNAVAILABLE,
    MathCapabilityUnavailable,
    toolbox_convert_latex,
    toolbox_verbalize_latex,
)
from docstruct.text.implicit_products import (
    implicit_product_variables,
    mark_implicit_products,
)
from docstruct.text.latex import bare_latex as normalize_latex
from docstruct.text.math_spans import block_prose, inline_math_sources
from docstruct.text.named_operators import (
    normalize_named_operators,
    speak_named_operators,
)


def document_variables(manifest: ProcessingManifest) -> frozenset[str]:
    """The letters the document uses as variables, from all its formulas.

    Read from every formula element and every inline span of the manifest, the
    same sources the canonical build reads, so a formula converted here and
    one converted there mark the same products.
    """
    sources: list[str] = []
    for element in manifest.elements:
        blocks = [
            _element_to_block(item)
            for item in [element, *_text_kept_by_picture(element)]
        ]
        for block in blocks:
            if block.get("type") == "math":
                sources.append(str(block.get("text") or ""))
            for text in block_prose(block):
                sources.extend(inline_math_sources(text))
    return implicit_product_variables(sources)


def marked_latex(element: ManifestElement, variables: frozenset[str]) -> str:
    """The LaTeX the conversion sends for ``element`` under ``variables``.

    The handlers and the invalidation share it, so the comparison of the old
    and the new variables reads exactly what the conversion sent.
    """
    return mark_implicit_products(
        normalize_named_operators(normalize_latex(element.text or "")), variables
    )


def conversion_digest(value: Any) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def record_conversion(
    element: ManifestElement, key: str, value: Any, variables: frozenset[str]
) -> None:
    """Record which variables a conversion used, and what it produced (#871).

    ``key`` is one of :data:`acessilia_core.manifest.derived.FORMULA_CONVERSION_KEYS`.
    The digest lets the invalidation preserve a result a later step corrected:
    the value no longer matches what this core wrote, so the core must not
    decide it is stale.
    """
    context = element.metadata.get(FORMULA_CONVERSION_CONTEXT)
    if not isinstance(context, dict):
        context = {}
    context[key] = {
        "variables": sorted(variables),
        "sha256": conversion_digest(value),
    }
    element.metadata[FORMULA_CONVERSION_CONTEXT] = context
    record_derived(element, FORMULA_CONVERSION_CONTEXT)


def _prose_texts(element: ManifestElement) -> list[str]:
    """The strings of ``element`` that can carry an inline ``$…$`` span.

    A table's prose is its caption and each cell, as the exporters read it;
    its ``text`` is empty. Every other element's prose is its text.
    """
    if element.type != "table":
        return [element.text or ""]
    table_ast = element.metadata.get("table_ast")
    texts = (
        block_prose({"type": "table", "table_ast": table_ast})
        if isinstance(table_ast, dict)
        else []
    )
    if element.text:
        # A table without a parsed AST can still carry prose in its text; the
        # old check read it, and the evidence must not disappear (#871 review).
        texts.append(element.text)
    return texts


def carries_inline_math(element: ManifestElement) -> bool:
    """Whether a block already carries an inline math span (#871).

    The spans are the ones ``docstruct.text.math_spans`` recognizes, not the
    bare ``$`` character: Portuguese currency (``R$ 10,00``) has the delimiter
    but is not variable evidence.
    """
    return any(inline_math_sources(text) for text in _prose_texts(element))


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
        latex = marked_latex(element, variables)
        try:
            mathml = toolbox_convert_latex(latex, toolbox=config.toolbox) if latex else ""
        except MathCapabilityUnavailable as exc:
            logger.warning("Handler mathml: {}", exc)
            return MethodResult(
                success=False,
                validated=False,
                message=t(MSG_MATHML_UNAVAILABLE).format(reason=exc.reason),
            )
        if mathml:
            element.metadata["mathml"] = mathml
            record_conversion(element, "mathml", mathml, variables)
            record_derived(element, "mathml")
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
        latex = marked_latex(element, variables)
        try:
            spoken = (
                label_spoken_formula(
                    toolbox_verbalize_latex(speak_named_operators(latex), toolbox=config.toolbox)
                )
                if latex
                else ""
            )
        except MathCapabilityUnavailable as exc:
            logger.warning("Handler latex-verbalizer: {}", exc)
            return MethodResult(
                success=False,
                validated=False,
                message=t(MSG_SPEECH_UNAVAILABLE).format(reason=exc.reason),
            )
        if spoken:
            element.metadata["verbalization"] = spoken
            record_conversion(element, "verbalization", spoken, variables)
            record_derived(element, "verbalization")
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
