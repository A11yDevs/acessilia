"""Content revisions and invalidation of derived element metadata (#840).

An element's derived results describe the content they were computed from.
When a handler replaces that content, the results that depend on it must go:
a table's adopted cells cannot keep the inline-math mark of the cells they
replaced, and a formula's new LaTeX cannot keep the MathML or speech of the
old one. The inverse is as important: an element whose content did not change
keeps its results, so a handler that rewrote nothing does not force another
Toolbox or model call.

The revision is local and cheap: a hash of the element's text and table AST,
not a new persisted field or a remote identity. It covers those two content
dependencies only; geometry, page, language and the document's mathematical
context are not in it. Handlers that need to know whether they changed content
call :func:`invalidate_derived_results` with the revision captured before the
rewrite. The executor also applies it at each step boundary, so a handler that
forgets the notification cannot leave a stale result behind.

A handler that produces a derived result during the executor's step records it
with :func:`record_derived`; the transient write log ties the key to the
revision it was produced for, without persisting a new manifest field. The
safety net keeps a result only when its recorded revision is the final one:
a value written before a later content change in the same handler is stale,
and a value whose write was not recorded is dropped conservatively when the
content changed. Elements outside the snapshot are still checked for keys the
handler recorded; their unrecorded keys remain outside this guarantee, so a
handler that copies or derives one must invalidate explicitly (verse
splitting does).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from acessilia_core.manifest.models import ManifestElement, ProcessingManifest

#: The provenance of a formula conversion (#871): the variables it used and
#: the digest of what it produced, per result key.
FORMULA_CONVERSION_CONTEXT = "formula_conversion"
#: Where the causal formula stage keeps the conversions the strict evidence
#: mode did not accept (``pipeline.causal_stage``, #934): kept in the manifest,
#: never exported as the formula's representation nor in its block metadata.
FORMULA_UNVALIDATED = "formula_unvalidated"
#: How the causal formula stage delivered a formula (profile, status, the
#: loop's outcome and its message): provenance kept in the manifest, never
#: exported, and never an obligation attempt, whose methods are the 2.4
#: catalogue's (#1065 review).
FORMULA_CAUSAL_DELIVERY = "formula_causal_delivery"

#: Metadata computed from an element's content. A handler that changes the
#: text or table AST drops these when the revision differs.
#: ``latex_normalized`` is no longer produced since #804; it stays in the set
#: so a legacy checkpoint cannot keep it after its content changes. The
#: formula conversions' provenance describes the content they were computed
#: from, so it goes with them.
DERIVED_CONTENT_KEYS = frozenset(
    {
        "inline_math_detection",
        "mathml",
        "verbalization",
        "latex_normalized",
        FORMULA_CONVERSION_CONTEXT,
        # What the causal stage set aside, or recorded, was about the old content too.
        FORMULA_UNVALIDATED,
        FORMULA_CAUSAL_DELIVERY,
    }
)

#: Formula conversions whose result depends on the document's variables. A
#: new inline-math mark can change the implicit products even when the formula
#: text is the same, so these are invalidated separately from content.
FORMULA_CONVERSION_KEYS = frozenset({"mathml", "verbalization"})

#: Element types whose inline math the ``mark-inline-math`` step can renew.
INLINE_MATH_CONTENT_TYPES = frozenset(
    {"paragraph", "list_item", "caption", "footnote", "table"}
)

#: Per step: ``(element id, derived key) -> content revision it was written for``.
#: A ContextVar keeps the log transient and local to the executor's thread.
_DERIVED_WRITES: ContextVar[dict[tuple[str, str], str] | None] = ContextVar(
    "derived_writes", default=None
)


@contextmanager
def derived_write_log() -> Iterator[dict[tuple[str, str], str]]:
    """Collect the derived keys handlers produce during one execution step."""
    log: dict[tuple[str, str], str] = {}
    token = _DERIVED_WRITES.set(log)
    try:
        yield log
    finally:
        _DERIVED_WRITES.reset(token)


def record_derived(element: ManifestElement, key: str) -> None:
    """Tie a derived key to the content revision it was produced for.

    Handlers call this after writing a derived value. Outside the executor's
    :func:`derived_write_log` it is a no-op, so direct handler calls and tests
    keep working; the explicit invalidation still handles their content
    changes.
    """
    log = _DERIVED_WRITES.get()
    if log is not None:
        log[(element.id, key)] = content_revision(element)


def _drop_derived_key(element: ManifestElement, key: str) -> bool:
    """Remove one derived key; an inline-math mark that goes stale is re-queued.

    ``inline_math_pending`` includes the typographic prose candidates when the
    manifest policy is ``fonts``, the unmarked prose that already carries
    evidence, and stale tables; any element whose mark is dropped must set
    ``inline_math_stale`` so the reconciliation can renew it and the step can
    re-mark it. Exhausted obligations still cover the element, so this cannot
    reopen a failed attempt forever.
    """
    if key not in element.metadata:
        return False
    del element.metadata[key]
    if (
        key == "inline_math_detection"
        and element.type in INLINE_MATH_CONTENT_TYPES
    ):
        element.metadata["inline_math_stale"] = True
    return True


def content_revision(element: ManifestElement) -> str:
    """A stable hash of the content derived results are computed from.

    Text is what prose, formulas and code carry. A table's content lives in
    ``metadata["table_ast"]`` (caption, cells and spans), so it joins the hash;
    metadata that describes the source rather than the content is left out.
    Geometry, page, language and document context are not covered: this is a
    content revision, not a universal validity proof.

    It does not reuse :func:`acessilia_core.hashing.json_sha256`: that helper
    is the stable manifest/plan identity and must not change, while this
    transient hash accepts provider AST values through ``default=str``.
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
    requested = tuple(DERIVED_CONTENT_KEYS if keys is None else keys)
    for key in requested:
        _drop_derived_key(element, key)
    return True


@dataclass(frozen=True)
class DerivedSnapshot:
    """The content revision of one element before a step."""

    revision: str


def snapshot_derived_results(
    manifest: ProcessingManifest,
) -> dict[str, DerivedSnapshot]:
    """Capture the revision of every element that carries derived metadata.

    Only those elements are hashed: an unchanged element therefore costs one
    comparison, not another Toolbox or model call.
    """
    snapshot: dict[str, DerivedSnapshot] = {}
    for element in manifest.elements:
        if any(key in element.metadata for key in DERIVED_CONTENT_KEYS):
            snapshot[element.id] = DerivedSnapshot(content_revision(element))
    return snapshot


def invalidate_changed_results(
    manifest: ProcessingManifest,
    before: Mapping[str, DerivedSnapshot],
) -> set[str]:
    """Drop the derived state a step left behind on elements whose content changed.

    The executor's safety net for a handler that rewrites content without
    calling :func:`invalidate_derived_results`. Each key is checked against
    the revision it was recorded for, even when the element had no derived key
    before the step or the content returns to its initial revision:

    - a key recorded for the final revision is kept;
    - a key recorded for another revision is stale and dropped;
    - an unrecorded key on an element in the snapshot is dropped when the
      revision changed, and kept when it did not;
    - an unrecorded key on an element outside the snapshot is outside this
      guarantee and stays (the handler's explicit invalidation covers it).

    Identity or value equality alone is not evidence of validity. Returns the
    ids whose derived state changed.
    """
    writes = _DERIVED_WRITES.get() or {}
    relevant = set(before) | {element_id for element_id, _key in writes}
    changed: set[str] = set()
    for element in manifest.elements:
        if element.id not in relevant:
            continue
        previous = before.get(element.id)
        revision = content_revision(element)
        for key in DERIVED_CONTENT_KEYS:
            if key not in element.metadata:
                continue
            written = writes.get((element.id, key))
            if written is not None:
                if written != revision and _drop_derived_key(element, key):
                    changed.add(element.id)
                continue
            if (
                previous is not None
                and revision != previous.revision
                and _drop_derived_key(element, key)
            ):
                changed.add(element.id)
    return changed


def run_with_derived_writes(
    manifest: ProcessingManifest,
    before: Mapping[str, DerivedSnapshot],
    call: Callable[[], Any],
) -> Any:
    """Run one handler inside the write log and invalidate its stale results."""
    with derived_write_log():
        try:
            return call()
        finally:
            invalidate_changed_results(manifest, before)


__all__ = [
    "DERIVED_CONTENT_KEYS",
    "FORMULA_CONVERSION_CONTEXT",
    "FORMULA_CONVERSION_KEYS",
    "INLINE_MATH_CONTENT_TYPES",
    "DerivedSnapshot",
    "content_revision",
    "derived_write_log",
    "invalidate_changed_results",
    "invalidate_derived_results",
    "record_derived",
    "run_with_derived_writes",
    "snapshot_derived_results",
]
