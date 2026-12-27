"""The provenance of the formula conversions, and when each still holds (#871, #1305).

A letter followed by a parenthesis is a product when the document shows that
letter as a variable, and ``math.convert`` and ``math.verbalize`` must be told
so: the LaTeX they get carries a mark. Only the whole delivered document says
which letters are variables, so the Toolbox finds them and marks the products
while it assembles the document (``document.canonical.prepare@1``).

During the plan, ``mathml`` and ``latex-verbalizer`` convert a formula's LaTeX
as it is, and record that no variable marked it (``metadata["formula_conversion"]``),
with a digest of what they produced. The assembly answers which of the
conversions in :func:`recorded_conversions` the document's variables change; the
core drops them (:func:`drop_conversions`) and converts again the marked LaTeX
the Toolbox returns. So it can tell apart:

- a conversion this core produced, whose marked LaTeX changes: it is dropped
  and made again;
- a conversion this core produced, whose marked LaTeX is the same: it stays;
- a conversion the extractor provided, a legacy checkpoint from before this
  provenance, or one a later step corrected by hand: no matching provenance,
  or a digest that no longer matches, so it stays (the conservative policy).

A checkpoint from before 0.3.93 may record the variables a conversion was made
under; the Toolbox compares those with the document's in the same way.

The policy is still a projection of the final manifest (ADR-0036): the
``verbalize-formula`` obligation stays satisfied.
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
from docstruct.text.math_spans import block_prose, inline_math_sources


def formula_latex(element: ManifestElement) -> str:
    """The LaTeX the plan sends for ``element``.

    The Toolbox strips the outer delimiters and prepares the named operators
    (``math.convert@2``, ``math.verbalize@2``; #1112), and marks the implicit
    products when it assembles the document (#1305).
    """
    return (element.text or "").strip()


def conversion_digest(value: Any) -> str:
    return hashlib.sha256(str(value).encode("utf-8")).hexdigest()


def record_conversion(element: ManifestElement, key: str, value: Any) -> None:
    """Record what a conversion produced, from which content and that no variable marked it (#871).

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
        "variables": [],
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
    *,
    strict: bool = False,
) -> bool:
    """Whether ``element``'s ``key`` result is valid evidence.

    The read-only form of the invalidation policy, for a projection that must
    not change the manifest (the causal profile, #934; ADR-0037). A result is
    current when it is not empty and:

    - this core produced it (the digest matches). Whether the document's
      variables mark its LaTeX is the assembly's answer, not this one's; or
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
    return _provenance_holds(element, context[key], strict=strict)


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
CONVERSION_KINDS = {"mathml": "mathml", "verbalization": "speech"}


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
        for key, kind in CONVERSION_KINDS.items():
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
        for key, kind in CONVERSION_KINDS.items():
            if (element.id, kind) in stale:
                element.metadata.pop(key, None)
            if not _still_this_core(context, key, element.metadata.get(key)):
                context.pop(key, None)
        if not context.keys() & CONVERSION_KINDS.keys():
            element.metadata.pop(FORMULA_CONVERSION_CONTEXT, None)


__all__ = [
    "CONVERSION_KINDS",
    "carries_inline_math",
    "conversion_digest",
    "conversion_is_current",
    "is_mathml",
    "drop_conversions",
    "formula_latex",
    "record_conversion",
    "recorded_conversions",
]
