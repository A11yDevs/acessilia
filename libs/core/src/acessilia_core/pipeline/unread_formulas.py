"""Formulas nobody read: delivered as the source's text, never as a formula.

A PDF's text layer keeps the characters of a formula and loses its structure:
½at² arrives as ``1 2 a t 2``. ``math.convert`` and ``math.verbalize`` accept
that text as LaTeX and give valid MathML and a fluent sentence with another
meaning, so nothing downstream can tell. A formula is therefore converted only
when its LaTeX has a known origin (:func:`formula_latex_is_known`).

The others (every reading refused, a failed provider, no crop, a recognition
that did not run) keep the text the extractor gave, as a paragraph that says
first that the formula was not recognized. The change is made on the elements,
before any block is built (:func:`with_unread_as_text`), so whatever builds the
blocks receives a paragraph. Their conversion is work for a person
(:func:`send_unread_to_review`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from acessilia_core.i18n import locale_for_user, t
from acessilia_core.manifest.builder import DEFAULT_METHOD_COSTS
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.enrichment.formula_evidence import has_read_latex
from acessilia_sdk.i18n.context import reset_request_locale, set_request_locale

#: Canonical English msgid of an unread formula's paragraph, in the document's
#: language; {text} is what the extractor read. The notice comes first so that a
#: screen reader says it before the text.
MSG_UNREAD_FORMULA_TEXT: str = (
    "Formula not recognized. The following text may have lost fractions, "
    "exponents and subscripts: {text}"
)

#: Canonical English singular/plural msgids of the document's warning.
MSG_FORMULAS_NOT_READ: tuple[str, str] = (
    "{count} formula was not recognized: delivered as the original text, with a notice.",
    "{count} formulas were not recognized: delivered as the original text, with a notice.",
)

#: Marks the paragraph an unread formula became, in the block's metadata.
UNREAD_FORMULA = "unread_formula"

_HUMAN_REVIEW = "human-review"
#: What a formula's metadata says about reading or converting it. None of it
#: describes the paragraph; a conversion made from the flattened text is wrong.
_FORMULA_METADATA = frozenset({"mathml", "verbalization", "latex_normalized", "equation_number"})


def _read_from_pages(media_type: str) -> bool:
    """Whether the text came from a page's characters or from OCR, or may have.

    Wider than what ``pdf.render`` opens: a TIFF is read by OCR too, and no
    recognition reads its formulas. A source of unknown type is not trusted.
    """
    return media_type.startswith("image/") or media_type in {"application/pdf", "application/octet-stream"}


def formula_latex_is_known(element: ManifestElement, media_type: str) -> bool:
    """Whether ``element``'s text is LaTeX by its origin, not by its look.

    It is when an accepted reading, by ``math.recognize`` or the vision model,
    wrote it, when the text carries LaTeX markup
    (``formula_evidence.has_read_latex``), or when the source is a DOCX or an
    HTML page: the extractor writes LaTeX from their equations, whose ``x=2``
    has no markup to show for it.
    """
    return (
        not _read_from_pages(media_type)
        or has_read_latex(element)
        # A picture the vision model read as a formula: its text is the model's.
        or bool(element.metadata.get("vision_description_complete"))
    )


def is_unread_formula(element: ManifestElement, media_type: str) -> bool:
    """A formula with text whose origin is not a reading or the extractor's LaTeX."""
    return (
        element.type == "formula"
        and bool((element.text or "").strip("$ \t\n"))
        and not formula_latex_is_known(element, media_type)
    )


def _as_text(element: ManifestElement, template: str) -> ManifestElement:
    text = (element.text or "").strip()
    if number := element.metadata.get("equation_number"):
        text = f"{text} ({number})"  # the label was taken out of the text
    metadata: dict[str, Any] = {
        key: value
        for key, value in element.metadata.items()
        if key not in _FORMULA_METADATA and not key.startswith("formula_")
    }
    metadata[UNREAD_FORMULA] = True
    return element.model_copy(
        update={"type": "paragraph", "text": template.format(text=text), "metadata": metadata}
    )


def with_unread_as_text(
    elements: Iterable[ManifestElement], manifest: ProcessingManifest
) -> list[ManifestElement]:
    """``elements`` with each unread formula as a paragraph; the manifest does not change."""
    items = list(elements)
    unread = {
        item.id for item in items
        if is_unread_formula(item, manifest.source.media_type)
    }
    if not unread:
        return items
    token = set_request_locale(locale_for_user(manifest.language))
    try:
        template = t(MSG_UNREAD_FORMULA_TEXT)
    finally:
        reset_request_locale(token)
    return [_as_text(item, template) if item.id in unread else item for item in items]


def send_unread_to_review(
    manifest: ProcessingManifest, targets: frozenset[str] | None = None
) -> list[str]:
    """Leave the conversion of each unread formula to a person; the ids changed.

    A conversion still to be done keeps only ``human-review``, whatever was
    tried before, as for a region the classification cannot tell
    (``formulas._escalate_unresolved_formula``).
    One already satisfied, by a checkpoint from before this rule or by the
    causal profile, is open again: what satisfied it is not delivered.
    ``targets`` limits it to those formulas.
    """
    unread = {
        element.id for element in manifest.elements
        if (targets is None or element.id in targets)
        and is_unread_formula(element, manifest.source.media_type)
    }
    changed: list[str] = []
    for obligation in manifest.obligations:
        if obligation.kind != "verbalize-formula" or not unread.intersection(obligation.target_ids):
            continue
        if obligation.status == "satisfied":
            if _HUMAN_REVIEW not in obligation.admissible_methods:
                obligation.admissible_methods.append(_HUMAN_REVIEW)
                obligation.method_costs.setdefault(_HUMAN_REVIEW, DEFAULT_METHOD_COSTS[_HUMAN_REVIEW])
            obligation.status = "failed"
            obligation.selected = True
            obligation.deferred_reason = None
        elif obligation.status == "failed" or obligation.admissible_methods == [_HUMAN_REVIEW]:
            continue
        else:
            obligation.admissible_methods = [_HUMAN_REVIEW]
            obligation.method_costs = {_HUMAN_REVIEW: DEFAULT_METHOD_COSTS[_HUMAN_REVIEW]}
        changed.append(obligation.id)
    return changed


__all__ = [
    "MSG_FORMULAS_NOT_READ",
    "MSG_UNREAD_FORMULA_TEXT",
    "UNREAD_FORMULA",
    "formula_latex_is_known",
    "is_unread_formula",
    "send_unread_to_review",
    "with_unread_as_text",
]
