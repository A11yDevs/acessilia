"""Which formula conversions the document's variables affect (#871).

``mathml`` and ``latex-verbalizer`` mark the implicit products of a formula
with the variables the whole document uses (``mark_implicit_products``): a
letter followed by a parenthesis is a product when the document shows that
letter as a variable. The variables come from every display formula and every
inline ``$…$`` span, so a new inline-math mark can change a conversion made
before it.

A conversion is dropped only when the new variable evidence would actually
change the LaTeX that was sent for it. The variables a handler used are
recorded next to the result (``metadata["formula_conversion"]``), with a
digest of what it produced, so the invalidation can tell apart:

- a conversion this core produced, whose marked LaTeX changes: it is dropped
  and the canonical build regenerates it;
- a conversion this core produced, whose marked LaTeX is the same: it stays;
- a conversion the extractor provided, or one a later step corrected by hand:
  no matching provenance, or a digest that no longer matches, so it stays.

The policy is still a projection of the final manifest (ADR-0036): the
``verbalize-formula`` obligation stays satisfied, and the canonical build
recomputes the dropped results with the final variables.

The formula construction (the document's variables, the marked LaTeX and the
provenance write) stays in :mod:`acessilia_core.pipeline.handlers.formula`,
which already reads those ``docstruct`` modules; this module adds no new
import of them (ADR-0028, #764).
"""

from __future__ import annotations

from acessilia_core.manifest.derived import (
    FORMULA_CONVERSION_CONTEXT,
    FORMULA_CONVERSION_KEYS,
)
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.handlers.formula import (
    carries_inline_math,
    conversion_digest,
    document_variables,
    marked_latex,
    record_conversion,
)


def _recorded_variables(context: dict[str, object], key: str) -> frozenset[str] | None:
    entry = context.get(key)
    if not isinstance(entry, dict):
        return None
    previous = entry.get("variables")
    if not isinstance(previous, list):
        return None
    return frozenset(str(item) for item in previous)


def _affected_by(
    element: ManifestElement,
    old: frozenset[str] | None,
    variables: frozenset[str],
    marked: dict[frozenset[str], str],
) -> bool:
    """Whether the old and the final variables change the sent LaTeX.

    ``marked`` caches the marked LaTeX per variable set: both conversion keys
    usually share it, and the formula is normalized once instead of once per
    key.
    """
    if old is None or old == variables:
        return False
    for item in (old, variables):
        if item not in marked:
            marked[item] = marked_latex(element, item)
    return marked[old] != marked[variables]


def _still_this_core(context: dict[str, object], key: str, value: object) -> bool:
    entry = context.get(key)
    return isinstance(entry, dict) and entry.get("sha256") == conversion_digest(value)


def invalidate_affected_conversions(manifest: ProcessingManifest) -> None:
    """Drop the formula conversions the new variables change (#871).

    For each formula-produced ``mathml`` or ``verbalization``, compare the
    marked LaTeX under the variables it used with the marked LaTeX under the
    document's current variables. When they are the same, the conversion is
    kept; when they differ, the result is dropped only if it is still the one
    this core wrote (the digest matches). A result without provenance, or with
    a digest that no longer matches, is preserved: it came from the extractor
    or was corrected outside the plan, and the document's variables are not
    evidence against it.

    The canonical build regenerates what is dropped from the final manifest
    (ADR-0036).
    """
    if not getattr(manifest, "elements", None):
        # The payload tests build a partial manifest for an unrelated branch.
        return
    variables = document_variables(manifest)
    for element in manifest.elements:
        if element.type != "formula" or not (element.text or "").strip():
            continue
        context = element.metadata.get(FORMULA_CONVERSION_CONTEXT)
        if not isinstance(context, dict):
            continue
        marked: dict[frozenset[str], str] = {}
        for key in FORMULA_CONVERSION_KEYS:
            if key not in element.metadata:
                context.pop(key, None)
                continue
            old = _recorded_variables(context, key)
            if not _affected_by(element, old, variables, marked):
                continue
            if not _still_this_core(context, key, element.metadata[key]):
                # Corrected outside this core: keep the value, and forget the
                # provenance that would still claim it as the core's own.
                context.pop(key, None)
                continue
            del element.metadata[key]
            context.pop(key, None)
        if not any(key in context for key in FORMULA_CONVERSION_KEYS):
            element.metadata.pop(FORMULA_CONVERSION_CONTEXT, None)


__all__ = [
    "carries_inline_math",
    "document_variables",
    "invalidate_affected_conversions",
    "marked_latex",
    "record_conversion",
]
