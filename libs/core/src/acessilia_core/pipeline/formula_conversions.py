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
recomputes the dropped results with the final variables. The payload boundary
uses :func:`project_payload_conversions`, which reads the variables from the
same payload the canonical build reads.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from typing import Any
from xml.etree import ElementTree

from acessilia_core.manifest.derived import (
    FORMULA_CONVERSION_CONTEXT,
    FORMULA_CONVERSION_KEYS,
    content_revision,
    record_derived,
)
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.elements import _element_to_block, _text_kept_by_picture
from acessilia_core.pipeline.unread_formulas import with_unread_as_text
from docstruct.canonical import payload_math_variables
from docstruct.text.implicit_products import (
    implicit_product_variables,
    mark_implicit_products,
)
from docstruct.text.math_spans import block_prose, inline_math_sources


def document_variables(manifest: ProcessingManifest) -> frozenset[str]:
    """The letters the document uses as variables, from all its formulas.

    Read from every formula with LaTeX and every inline span of the manifest, so
    the handlers mark products consistently during the plan. The canonical
    build reads the delivered payload instead (``payload_math_variables`` in
    :func:`project_payload_conversions`), which drops content the manifest
    keeps (scene text, for example); the two contexts can differ, and the
    causal pilot must settle which one it plans against before it is wired
    (#1012).
    """
    sources: list[str] = []
    for element in with_unread_as_text(manifest.elements, manifest):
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


def invalidate_affected_conversions(
    manifest: ProcessingManifest,
    *,
    variables: frozenset[str] | None = None,
) -> bool:
    """Drop the formula conversions the new variables change (#871).

    For each formula-produced ``mathml`` or ``verbalization``, compare the
    marked LaTeX under the variables it used with the marked LaTeX under the
    document's current variables. When they are the same, the conversion is
    kept; when they differ, the result is dropped only if it is still the one
    this core wrote (the digest matches). A result without provenance, or with
    a digest that no longer matches, is preserved: its origin is unknown (the
    extractor or a legacy checkpoint) or it was corrected outside the plan,
    and the document's variables are not evidence against it.

    ``variables`` is the context of the projection being delivered. It defaults
    to the manifest's own variables; the payload boundary passes the variables
    the canonical build reads from the payload (``project_payload_conversions``).
    Returns whether any result was dropped.
    """
    if not getattr(manifest, "elements", None):
        # The payload tests build a partial manifest for an unrelated branch.
        return False
    if variables is None:
        variables = document_variables(manifest)
    dropped = False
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
            if not _still_this_core(context, key, element.metadata[key]):
                # Corrected outside this core (or a legacy value): keep it,
                # and forget the provenance that would claim it as ours.
                context.pop(key, None)
                continue
            old = _recorded_variables(context, key)
            if not _affected_by(element, old, variables, marked):
                continue
            del element.metadata[key]
            context.pop(key, None)
            dropped = True
        if not any(key in context for key in FORMULA_CONVERSION_KEYS):
            element.metadata.pop(FORMULA_CONVERSION_CONTEXT, None)
    return dropped


def project_payload_conversions(
    manifest: ProcessingManifest,
    build_pages: Callable[[ProcessingManifest], list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Project the pages with the final canonical math context (#871 review).

    The variables are read from the built pages, not from the manifest alone:
    the payload drops content the manifest still holds (scene text, for
    example), and the canonical build reads the same pages. When a conversion
    is dropped, the pages are built again so the delivered blocks no longer
    carry its result.
    """
    pages = build_pages(manifest)
    variables = payload_math_variables({"pages": pages})
    if not invalidate_affected_conversions(manifest, variables=variables):
        return pages
    return build_pages(manifest)


__all__ = [
    "carries_inline_math",
    "conversion_digest",
    "conversion_is_current",
    "is_mathml",
    "document_variables",
    "invalidate_affected_conversions",
    "marked_latex",
    "project_payload_conversions",
    "record_conversion",
]
