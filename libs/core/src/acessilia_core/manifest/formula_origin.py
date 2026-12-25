"""Which formulas the extractor itself read.

A formula's text is LaTeX, or the characters of the PDF's text layer, and
``x = 2`` looks the same in both. So the origin is recorded when the manifest is
built, from the label the extractor gave the block.
"""

from __future__ import annotations

from acessilia_core.manifest.models import ManifestElement

#: Extractor labels of a block its own formula recognition read, as MinerU does:
#: the text is LaTeX, or empty when the provider omits it. Docling labels its
#: formulas ``formula``, whose text on a PDF is the text layer. With its
#: recognition off, MinerU gives these labels no text, so text under them is
#: always a reading.
_RECOGNIZED_FORMULA_LABELS = frozenset({"equation", "interline_equation", "inline_equation"})


def record_extractor_latex(element: ManifestElement) -> None:
    """Mark the formula as LaTeX (``latex_markup``) when the extractor read it.

    The causal profile's strict evidence does not accept the mark
    (``formula_evidence.has_read_latex``): there such a formula is read again,
    because only a reading with its record can be delivered.
    """
    if (
        element.type == "formula"
        and element.raw_label in _RECOGNIZED_FORMULA_LABELS
        and (element.text or "").strip()
    ):
        element.metadata["latex_markup"] = True


__all__ = ["record_extractor_latex"]
