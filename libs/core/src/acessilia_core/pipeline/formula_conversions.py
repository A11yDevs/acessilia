"""Which formula conversions the document's variables affect (#871).

``mathml`` and ``latex-verbalizer`` mark the implicit products of a formula
with the variables the whole document uses (``mark_implicit_products``): a
letter followed by a parenthesis is a product when the document shows that
letter as a variable. The variables come from every display formula and every
inline ``$…$`` span, so a new inline-math mark can change a conversion made
before it.

This module owns the deterministic policy: the document variables, the marked
LaTeX, the per-result provenance and the selective invalidation. The handlers
own the operational calls (the Toolbox) and consume these primitives, so the
policy never imports a handler (#871 review, #1004).

A conversion is dropped only when the new variable evidence would actually
change the LaTeX that was sent for it. The variables a handler used are
recorded next to the result (``metadata["formula_conversion"]``), with a
digest of what it produced, so the invalidation can tell apart:

- a conversion this core produced, whose marked LaTeX changes: it is dropped
  and the canonical build regenerates it;
- a conversion this core produced, whose marked LaTeX is the same: it stays;
- a conversion the extractor provided, a legacy checkpoint from before this
  provenance, or one a later step corrected by hand: no matching provenance,
  or a digest that no longer matches, so it stays (the conservative policy).

The policy is still a projection of the final manifest (ADR-0036): the
``verbalize-formula`` obligation stays satisfied, and the canonical build
computes the dropped results again with the final variables. Those are the ones
the Toolbox reads while it assembles the document, so it also answers which of
the conversions in :func:`recorded_conversions` they change; the core drops them
(:func:`drop_conversions`).
"""

from __future__ import annotations

import hashlib
import re
from typing import Any
from xml.etree import ElementTree

from acessilia_core.manifest.derived import (
    FORMULA_CONVERSION_CONTEXT,
    content_revision,
    record_derived,
)
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.unread_formulas import with_unread_as_text
from docstruct.text.implicit_products import (
    implicit_product_variables,
    mark_implicit_products,
)
from docstruct.text.math_spans import block_prose, inline_math_sources


def _is_callout(element: ManifestElement) -> bool:
    """Whether the assembly writes ``element`` as a note, whatever its own type."""
    return (
        bool(element.metadata.get("callout_id"))
        and str(element.metadata.get("callout_role", "")).lower() != "title"
        and element.metadata.get("slide_role") not in {"slide_heading", "deck_title"}
    )


def _variable_sources(element: ManifestElement) -> list[str]:
    """The LaTeX of ``element`` that can show a letter used as a variable."""
    text = element.text or ""
    callout = _is_callout(element)
    if element.type == "formula" and not callout:
        return [text]
    if element.type == "code":
        return []
    if element.type == "table" and not callout:
        ast = element.metadata.get("table_ast")
        texts = block_prose({"type": "table", "table_ast": ast}) if isinstance(ast, dict) else []
        texts = texts or [text]
    elif element.type == "picture":
        texts = [*([text] if callout else []), *_undescribed_picture_text(element)]
    else:
        texts = [text]
    return [source for item in texts for source in inline_math_sources(item)]


def _undescribed_picture_text(element: ManifestElement) -> list[str]:
    """The slide text a picture took, which returns to the page when nothing describes it."""
    if element.metadata.get("vision_description_complete") and (element.text or "").strip():
        return []
    replaced = element.metadata.get("replaced_text")
    if isinstance(replaced, str) and replaced.strip():
        return replaced.splitlines()
    return list(element.metadata.get("figure_labels") or [])


def document_variables(manifest: ProcessingManifest) -> frozenset[str]:
    """The letters the document uses as variables, from all its formulas.

    Read from every formula with LaTeX and every inline span of the manifest, so
    the handlers mark products consistently during the plan. The delivered
    document's variables come from its assembly instead, which drops content
    the manifest keeps (scene text, for example); the two contexts can differ,
    and the causal pilot must settle which one it plans against before it is
    wired (#1012).
    """
    return implicit_product_variables(
        [
            source
            for element in with_unread_as_text(manifest.elements, manifest)
            for source in _variable_sources(element)
        ]
    )


def marked_latex(element: ManifestElement, variables: frozenset[str]) -> str:
    """The LaTeX the conversion sends for ``element`` under ``variables``.

    The handlers and the invalidation share it, so the comparison of the old
    and the new variables reads exactly what the conversion sent. Outer
    delimiter stripping (``bare_latex``) and named-operator preparation run on
    the Toolbox under ``math.convert@2`` and ``math.verbalize@2`` (#1112), so
    the core only applies document-level implicit-product marking (ADR-0036)
    without stripping outer delimiters twice.
    """
    text = (element.text or "").strip()
    if not text:
        return ""
    return mark_implicit_products(text, variables)


def conversion_digest(value: Any) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def record_conversion(
    element: ManifestElement, key: str, value: Any, variables: frozenset[str]
) -> None:
    """Record which variables a conversion used, what it produced, and from which content (#871).

    ``key`` is one of :data:`acessilia_core.manifest.derived.FORMULA_CONVERSION_KEYS`.
    The digest lets the invalidation preserve a result a later step corrected:
    the value no longer matches what this core wrote, so the core must not
    decide it is stale. ``revision`` is the content revision the conversion
    read (``content_revision``), so a reader of the manifest can tell a result
    of replaced content without relying on the invalidation having run (#1012).
    """
    context = element.metadata.get(FORMULA_CONVERSION_CONTEXT)
    if not isinstance(context, dict):
        context = {}
    context[key] = {
        "variables": sorted(variables),
        "sha256": conversion_digest(value),
        "revision": content_revision(element),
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


#: The MathML namespace; a root without a namespace is accepted too.
MATHML_NAMESPACE = "http://www.w3.org/1998/Math/MathML"
#: Longer text is not read as MathML evidence.
MAX_MATHML_LENGTH = 1_000_000
_DECLARATION = re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.IGNORECASE)


def is_mathml(value: object) -> bool:
    """Whether ``value`` is structurally MathML: well-formed XML whose root is ``<math>``.

    The root may carry the MathML namespace or none. A document type or an
    entity declaration is refused before parsing, so no entity is ever
    expanded, and text longer than :data:`MAX_MATHML_LENGTH` is refused.
    This is a structural check, deterministic and local; it says nothing of
    whether the MathML means what the LaTeX means.
    """
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_MATHML_LENGTH:
        return False
    if _DECLARATION.search(value):
        return False
    try:
        root = ElementTree.fromstring(value.strip())  # noqa: S314 - declarations refused above
    except ElementTree.ParseError:
        return False
    return root.tag in {"math", f"{{{MATHML_NAMESPACE}}}math"}


def conversion_is_current(
    element: ManifestElement,
    key: str,
    variables: frozenset[str],
    marked: dict[frozenset[str], str] | None = None,
    *,
    strict: bool = False,
) -> bool:
    """Whether ``element``'s ``key`` result is valid evidence under ``variables``.

    The read-only form of the invalidation policy, for a projection that must
    not change the manifest (the causal profile, #934; ADR-0037). A result is
    current when it is not empty and:

    - this core produced it (the digest matches) and the variables it used
      mark the same LaTeX as ``variables``; or
    - its origin is unknown (no provenance: the extractor or a legacy
      checkpoint) or it was corrected outside this core (the digest no longer
      matches): it is kept conservatively, as the invalidation keeps it.

    The presence of the key alone is not evidence, and only non-empty text
    is a representation: a boolean, a list or a dict under the key is not.
    MathML must also be structurally MathML (:func:`is_mathml`), whatever
    produced it; its semantic equivalence to the LaTeX is not checked.
    A result this core produced is also stale when its recorded content
    revision is not the element's current one: the content was replaced
    without the #840 invalidation (a restored manifest, an external edit).
    A record from before the revision was recorded is read as before,
    relying on that invalidation (#1012).

    ``strict`` (the causal profile's strict evidence mode, #1053) keeps only
    what this core produced for the current content: a result without
    provenance, corrected outside the core, recorded without a content
    revision, or without a well-formed variable context (a list of names;
    an empty list is a valid empty context) is no evidence, so it is derived
    again. The check is structural: the hashes say this core produced the
    result for this content, not that it is mathematically equivalent.
    """
    value = element.metadata.get(key)
    if not isinstance(value, str) or not value.strip():
        return False
    if key == "mathml" and not is_mathml(value):
        return False
    context = element.metadata.get(FORMULA_CONVERSION_CONTEXT)
    if not isinstance(context, dict) or not _still_this_core(context, key, value):
        return not strict
    if not _provenance_holds(element, context[key], strict=strict):
        return False
    old = _recorded_variables(context, key)
    return not _affected_by(element, old, variables, {} if marked is None else marked)


def _provenance_holds(element: ManifestElement, entry: dict[str, Any], *, strict: bool) -> bool:
    """Whether a result this core produced was produced for ``element``'s current content.

    Its recorded revision must be the current one; a record without one is
    read as before, unless ``strict``. Strict, the variables it was converted
    under must be recorded as a list of names (an empty list is a valid
    empty context): unknown variables are no evidence that it still holds.
    """
    revision = entry.get("revision")
    if revision is None:
        if strict:
            return False
    elif revision != content_revision(element):
        return False
    names = entry.get("variables")
    return not strict or (isinstance(names, list) and all(isinstance(item, str) for item in names))


#: The name ``document.canonical.prepare`` gives each recorded conversion.
_CONVERSION_KINDS = {"mathml": "mathml", "verbalization": "speech"}


def recorded_conversions(manifest: ProcessingManifest) -> list[dict[str, Any]]:
    """The conversions this core made and may have to redo, with their variables.

    The Toolbox answers whether the document's final variables change the LaTeX
    each was made from. One without provenance, corrected since, or recorded
    without its variables is kept whatever the variables, so it is not asked about.
    """
    found: list[dict[str, Any]] = []
    for element in manifest.elements:
        context = element.metadata.get(FORMULA_CONVERSION_CONTEXT)
        if element.type != "formula" or not (element.text or "").strip() or not isinstance(context, dict):
            continue
        for key, kind in _CONVERSION_KINDS.items():
            variables = _recorded_variables(context, key)
            if variables is not None and _still_this_core(context, key, element.metadata.get(key)):
                found.append({"element_id": element.id, "kind": kind, "variables": sorted(variables)})
    return found


def drop_conversions(manifest: ProcessingManifest, stale: set[tuple[str, str]]) -> None:
    """Drop from ``manifest`` each ``(element id, kind)`` conversion and its provenance.

    A value corrected since this core wrote it stays, and only the provenance
    that would claim it as the core's is forgotten.
    """
    for element in manifest.elements:
        context = element.metadata.get(FORMULA_CONVERSION_CONTEXT)
        if element.type != "formula" or not isinstance(context, dict):
            continue
        for key, kind in _CONVERSION_KINDS.items():
            if (element.id, kind) in stale:
                element.metadata.pop(key, None)
            if not _still_this_core(context, key, element.metadata.get(key)):
                context.pop(key, None)
        if not context.keys() & _CONVERSION_KINDS.keys():
            element.metadata.pop(FORMULA_CONVERSION_CONTEXT, None)


__all__ = [
    "carries_inline_math",
    "conversion_digest",
    "conversion_is_current",
    "is_mathml",
    "document_variables",
    "drop_conversions",
    "marked_latex",
    "record_conversion",
    "recorded_conversions",
]
