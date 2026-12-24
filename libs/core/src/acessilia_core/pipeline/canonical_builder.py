"""Canonical document builder.

Core migrated to docstruct.canonical; this bridge preserves the backend
contract: uuid-based document ids and LaTeX enrichment through the Toolbox
(``math.convert`` for MathML, ``math.verbalize`` for the spoken text, see
ADR-0007). There is no local fallback: when a capability is unavailable the
formulas keep their LaTeX and the document says so in ``technical_warnings``,
as it does for formulas whose LaTeX the Toolbox rejected.
"""
from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any
from uuid import uuid4

from acessilia_core.config import ToolboxConfig
from acessilia_core.export.delivery_operations import delivery_operation
from acessilia_core.formula_tools import label_spoken_formula
from acessilia_core.i18n import t
from acessilia_core.logger import logger
from acessilia_core.toolbox.toolbox_client import toolbox_endpoints
from acessilia_core.toolbox.toolbox_math_tools import (
    MSG_MATHML_REJECTED,
    MSG_MATHML_UNAVAILABLE,
    MSG_SPEECH_REJECTED,
    MSG_SPEECH_UNAVAILABLE,
    MathCapabilityUnavailable,
    toolbox_convert_latex,
    toolbox_verbalize_latex,
)
from acessilia_sdk.toolbox.config import MATH_TRANSFORM_PROVIDER_KEY
from docstruct.canonical import (
    MathEnricher,
    build_canonical_document as _lib_build,
    sanitize_canonical_document as _lib_sanitize,
)
from docstruct.text.latex import bare_latex as normalize_latex


def latex_to_mathml(latex: str, toolbox: ToolboxConfig) -> str:
    """MathML of a normalized formula via ``math.convert`` ('' if rejected)."""
    return toolbox_convert_latex(latex, toolbox=toolbox)


def verbalize_latex(latex: str, toolbox: ToolboxConfig) -> str:
    """Labelled pt-BR speech of a formula via ``math.verbalize`` ('' if rejected)."""
    return label_spoken_formula(toolbox_verbalize_latex(latex, toolbox=toolbox))


def verbalize_inline_latex(latex: str, toolbox: ToolboxConfig) -> str:
    """pt-BR speech of a formula inside a sentence, without the formula label."""
    return toolbox_verbalize_latex(latex, toolbox=toolbox).strip()


class ToolboxMathEnricher(MathEnricher):
    """Backend enricher: MathML and speech from the Toolbox capabilities.

    Opts into ``handles_wire_preparation = True`` (#1128): ``math.convert@2``
    and ``math.verbalize@2`` perform outer-delimiter stripping (``bare_latex``)
    and named-operator preparation on the Toolbox side, so ``normalize`` is used
    strictly for canonical display / ``no-conversion`` parity (ADR-0026) and
    never stripped a second time before wire calls.

    The first unavailability of a capability stops its calls for the rest of
    the document, so an outage costs one timeout rather than one per formula,
    and is kept in ``unavailable`` for the document's technical warnings.
    Formulas the Toolbox answered with nothing (rejected LaTeX) are counted in
    ``rejected`` so the degradation is reported too, not only logged.

    Each call is an operation of the job being delivered, so a resumed delivery
    names it again and a cancellation reaches it. The identity is given here:
    the plan's own steps use the same conversion functions.

    ``MathCapabilityUnavailable`` is the only failure the conversion functions
    are expected to raise: the SDK maps every transport and HTTP error to a
    ``ToolboxError``, so anything else is a bug and deliberately fails the build.
    """

    handles_wire_preparation: bool = True

    def __init__(self, toolbox: ToolboxConfig) -> None:
        self.toolbox = toolbox
        self.unavailable: dict[str, str] = {}
        self.rejected: dict[str, int] = {}
        #: One call per formula, however often the document repeats it.
        self._answers: dict[tuple[Any, str], str] = {}

    def normalize(self, latex: str) -> str:
        return normalize_latex(latex)

    def to_mathml(self, latex: str) -> str:
        # Module-level lookup so tests can monkeypatch
        # canonical_builder.latex_to_mathml (historical contract).
        return self._call("math.convert", latex_to_mathml, latex)

    def verbalize(self, latex: str) -> str:
        return self._call("math.verbalize", verbalize_latex, latex)

    def verbalize_inline(self, latex: str) -> str:
        return self._call("math.verbalize", verbalize_inline_latex, latex)

    def _call(self, capability: str, function: Any, latex: str) -> str:
        if not latex or capability in self.unavailable:
            return ""
        try:
            result = self._answers.get((function, latex))
            if result is None:
                with self._operation(capability, latex):
                    result = function(latex, self.toolbox)
                self._answers[function, latex] = result
        except MathCapabilityUnavailable as exc:
            logger.warning(
                "{} unavailable; formulas keep their LaTeX ({})", exc.capability, exc
            )
            self.unavailable[capability] = exc.reason
            return ""
        if not result:
            self.rejected[capability] = self.rejected.get(capability, 0) + 1
        return result

    def _operation(self, capability: str, latex: str) -> AbstractContextManager[None]:
        return delivery_operation(
            capability,
            latex.encode("utf-8"),
            toolbox=self.toolbox,
            provider=self.toolbox.providers.get(MATH_TRANSFORM_PROVIDER_KEY),
            authority=toolbox_endpoints(self.toolbox)[0].authority_id,
        )

    def warnings(self) -> list[str]:
        unavailable = {
            "math.convert": MSG_MATHML_UNAVAILABLE,
            "math.verbalize": MSG_SPEECH_UNAVAILABLE,
        }
        rejected = {
            "math.convert": MSG_MATHML_REJECTED,
            "math.verbalize": MSG_SPEECH_REJECTED,
        }
        return [
            t(unavailable[capability]).format(reason=reason)
            for capability, reason in self.unavailable.items()
        ] + [
            t(rejected[capability]).format(count=count)
            for capability, count in self.rejected.items()
        ]


def _backend_id_factory() -> str:
    return f"doc-{uuid4().hex[:12]}"


def build_canonical_document(
    *args: Any, toolbox: ToolboxConfig | None = None, **kwargs: Any
) -> dict[str, Any]:
    """Build a canonical document (uuid ids + formula enrichment, as before).

    The formulas are enriched on the Toolbox of the run's ``toolbox``, which
    is required unless the caller gives its own ``math_enricher``.
    ``source_path`` only tells the source's type: the document is delivered, so
    it carries the source's name and type and never where the file was.

    Raises:
        TypeError: When neither ``toolbox`` nor ``math_enricher`` is given.
    """
    if "math_enricher" not in kwargs:
        if toolbox is None:
            raise TypeError("building a canonical document needs the run's ToolboxConfig")
        kwargs["math_enricher"] = ToolboxMathEnricher(toolbox)
    enricher = kwargs["math_enricher"]
    kwargs.setdefault("id_factory", _backend_id_factory)
    document = _lib_build(*args, **kwargs)
    document["source"].pop("path", None)
    # A caller-supplied enricher owns its warnings; only ours reports them here.
    if isinstance(enricher, ToolboxMathEnricher):
        if warnings := enricher.warnings():
            document.setdefault("technical_warnings", []).extend(warnings)
    return document


def sanitize_canonical_document(document: dict[str, Any]) -> dict[str, Any]:
    return _lib_sanitize(document)


def _enrich_math_blocks(sections: list[dict[str, Any]], toolbox: ToolboxConfig) -> None:
    """Historical internal hook: enriches with the backend enricher.

    For tests only: the enricher's unavailability and rejection warnings are
    discarded. Real callers go through ``build_canonical_document``, which
    reports them in ``technical_warnings``.
    """
    from docstruct.canonical import _enrich_math_blocks as _lib_enrich

    _lib_enrich(sections, ToolboxMathEnricher(toolbox))
