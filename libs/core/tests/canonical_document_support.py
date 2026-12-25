"""A canonical document built in the test's own process.

The Core has no builder: the Toolbox assembles the document
(``acessilia_core.pipeline.assembly``). Tests that need a document from a
payload, and the ones on what the Core's enricher does to one, build it here
with Docstruct and :class:`ToolboxMathEnricher`.
"""

from __future__ import annotations

from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.pipeline.canonical_builder import ToolboxMathEnricher
from docstruct import canonical
from docstruct.text.latex import bare_latex


class _Enricher(ToolboxMathEnricher, canonical.MathEnricher):
    """The Core's conversions, as Docstruct's enrichment asks for them."""

    handles_wire_preparation = True

    def normalize(self, latex: str) -> str:
        return bare_latex(latex)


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
        kwargs["math_enricher"] = _Enricher(toolbox)
    enricher = kwargs["math_enricher"]
    document = canonical.build_canonical_document(*args, **kwargs)
    document["source"].pop("path", None)
    # A caller-supplied enricher owns its warnings; only ours reports them here.
    if isinstance(enricher, ToolboxMathEnricher):
        if warnings := enricher.warnings():
            document.setdefault("technical_warnings", []).extend(warnings)
    return document


def enrich_math_blocks(sections: list[dict[str, Any]], toolbox: ToolboxConfig) -> None:
    """Enrich ``sections`` in place, without the enricher's warnings."""
    canonical._enrich_math_blocks(sections, _Enricher(toolbox))


def plain_document(text: str, title: str = "Document") -> dict[str, Any]:
    """The document of ``text``, whose formulas nobody converted."""
    return build_canonical_document(text, title=title, math_enricher=None)
