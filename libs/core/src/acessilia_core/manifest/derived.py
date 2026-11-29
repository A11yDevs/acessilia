"""Content revisions and invalidation of derived element metadata (#840).

An element's derived results describe the content they were computed from.
When a handler replaces that content, the results that depend on it must go:
a table's adopted cells cannot keep the inline-math mark of the cells they
replaced, and a formula's new LaTeX cannot keep the MathML or speech of the
old one. The inverse is as important: an element whose content did not change
keeps its results, so a handler that rewrote nothing does not force another
Toolbox or model call.

The revision is local and cheap: a hash of the element's text and table AST,
not a new persisted field or a remote identity. Handlers that need to know
whether they changed content call :func:`invalidate_derived_results` with the
revision captured before the rewrite. The executor also applies it at each
step boundary, so a handler that forgets the notification cannot leave a stale
result behind.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from acessilia_core.manifest.models import ManifestElement, ProcessingManifest

#: Metadata computed from an element's content. A handler that changes the
#: text or table AST drops these when the revision differs.
#: ``latex_normalized`` is no longer produced since #804; it stays in the set
#: so a legacy checkpoint cannot keep it after its content changes.
DERIVED_CONTENT_KEYS = frozenset(
    {
        "inline_math_detection",
        "mathml",
        "verbalization",
        "latex_normalized",
    }
)

#: Formula conversions whose result depends on the document's variables. A
#: new inline-math mark can change the implicit products even when the formula
#: text is the same, so these are invalidated separately from content.
FORMULA_CONVERSION_KEYS = frozenset({"mathml", "verbalization"})


def _drop_derived_key(element: ManifestElement, key: str) -> bool:
    """Remove one derived key; a table whose mark goes stale is re-queued.

    The inline math step only revisits tables flagged ``inline_math_stale``
    (``inline_math_pending`` does not include every unmarked table), so a mark
    dropped by any handler must set the flag or the table is never re-marked.
    """
    if key not in element.metadata:
        return False
    del element.metadata[key]
    if key == "inline_math_detection" and element.type == "table":
        element.metadata["inline_math_stale"] = True
    return True


def content_revision(element: ManifestElement) -> str:
    """A stable hash of the content derived results are computed from.

    Text is what prose, formulas and code carry. A table's content lives in
    ``metadata["table_ast"]`` (caption, cells and spans), so it joins the hash;
    metadata that describes the source rather than the content is left out.
    """
    payload: dict[str, Any] = {
        "text": element.text,
        "table_ast": element.metadata.get("table_ast"),
    }
    serialized = json.dumps(
        payload, ensure_ascii=True, sort_keys=True, default=str
    )
    return hashlib.sha256(serialized.encode("ascii")).hexdigest()


def invalidate_derived_results(
    element: ManifestElement,
    *,
    before: str | None = None,
    keys: Iterable[str] | None = None,
) -> bool:
    """Drop derived metadata if the element's content changed.

    ``before`` is :func:`content_revision` captured before the handler rewrote
    the element. When it matches the current revision, nothing is dropped and
    the derived results stay, so an unchanged element makes no new work.
    ``None`` means the caller already knows the content changed and wants the
    keys dropped unconditionally.

    ``keys`` narrows the invalidation to a dependency class; the default is
    every content-derived key. Returns whether the content changed.
    """
    changed = before is None or content_revision(element) != before
    if not changed:
        return False
    for key in DERIVED_CONTENT_KEYS if keys is None else keys:
        _drop_derived_key(element, key)
    return True


@dataclass(frozen=True)
class DerivedSnapshot:
    """The content revision and derived values of one element before a step.

    ``values`` keeps the original objects so the safety net can tell an
    untouched key (same object) from one the handler reassigned. ``copies``
    keeps deep copies so an in-place mutation is not mistaken for an untouched
    value.
    """

    revision: str
    values: Mapping[str, Any]
    copies: Mapping[str, Any]


def snapshot_derived_results(
    manifest: ProcessingManifest,
) -> dict[str, DerivedSnapshot]:
    """Capture the derived state of every element that carries any, before a step.

    Only elements with derived metadata are hashed and copied: an unchanged
    element therefore costs one comparison, not another Toolbox or model call.
    """
    snapshot: dict[str, DerivedSnapshot] = {}
    for element in manifest.elements:
        values = {
            key: element.metadata[key]
            for key in DERIVED_CONTENT_KEYS
            if key in element.metadata
        }
        if values:
            snapshot[element.id] = DerivedSnapshot(
                content_revision(element),
                values,
                {key: deepcopy(value) for key, value in values.items()},
            )
    return snapshot


def invalidate_changed_results(
    manifest: ProcessingManifest,
    before: Mapping[str, DerivedSnapshot],
) -> set[str]:
    """Drop the derived state a step left behind on elements whose content changed.

    The executor's safety net for a handler that rewrites content without
    calling :func:`invalidate_derived_results`. A key the handler reassigned or
    mutated during the step is kept; only a value that is still the original
    object and still equal to its pre-step copy is stale, so the handler's own
    fresh work is not thrown away. Returns the ids whose derived state changed.
    """
    changed: set[str] = set()
    for element in manifest.elements:
        previous = before.get(element.id)
        if previous is None or content_revision(element) == previous.revision:
            continue
        for key, original in previous.values.items():
            if key not in element.metadata or element.metadata[key] is not original:
                continue
            if element.metadata[key] == previous.copies[key]:
                if _drop_derived_key(element, key):
                    changed.add(element.id)
    return changed


def invalidate_formula_conversions(manifest: ProcessingManifest) -> None:
    """Drop formula conversions a new inline-math mark can contradict.

    ``mathml`` and ``latex-verbalizer`` mark implicit products with the
    variables the manifest had when they ran. A block added during the plan can
    carry variable evidence they never saw; the canonical build reuses
    ``metadata["mathml"]`` and ``metadata["verbalization"]`` when present, so
    keeping them would ship a conversion made with the old variables. The LaTeX
    stays; a legacy ``latex_normalized`` stays too.
    """
    for element in manifest.elements:
        if element.type != "formula" or not (element.text or "").strip():
            continue
        invalidate_derived_results(element, keys=FORMULA_CONVERSION_KEYS)


__all__ = [
    "DERIVED_CONTENT_KEYS",
    "FORMULA_CONVERSION_KEYS",
    "DerivedSnapshot",
    "content_revision",
    "invalidate_changed_results",
    "invalidate_derived_results",
    "invalidate_formula_conversions",
    "snapshot_derived_results",
]
