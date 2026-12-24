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

Visual ownership (#982) has a second dependency: a description, a
classification or a header judgement describes the element's source image, so
it follows :func:`visual_revision` (a hash of that image's identity) instead of
the text revision. A text-only change keeps it, an image change drops it, and
an unchanged image never pays another Toolbox or model call. The snapshot
carries both revisions, and a handler that writes visual ownership records it
with :func:`record_visual_ownership` so the step boundary keeps the fresh
answer.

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
#: Where the causal pilot records, per reader, the crop its provider failed on
#: (``pipeline.enrichment.formula_evidence``): kept in the manifest so that the
#: call is not repeated, never exported. No reading was made, so it is no refusal.
FORMULA_READING_FAILED = "formula_reading_failed"

#: Metadata a visual reading owns (#982): it describes the element's source
#: image, not only its text. The image's identity is ``metadata["src"]`` (the
#: embedded picture, or the formula's crop) or the saved ``region_crop``; the
#: keys below are the answers derived from it -- a description, its language,
#: confidence, elements and warnings, the logo classification, the reason a
#: reading failed, and the blank-page verdict.
VISUAL_OWNERSHIP_KEYS = frozenset(
    {
        "vision_description_complete",
        "vision_language",
        "vision_confidence",
        "vision_elements",
        "vision_warnings",
        "vision_institutional_logo",
        "vision_failure_reason",
        "vision_failure_detail",
        "blank_page",
    }
)

#: The #982 keys a formula reading writes: its recognition record, the text
#: layer it replaced, and the equation number it separated. A reading
#: invalidates the old results before writing them, and invalidating them
#: renews inline math only on the element that hosts a mark (DQ-6), never
#: document-wide.
FORMULA_READING_KEYS = frozenset(
    {"formula_recognition", "formula_text_layer", "equation_number"}
)

#: Metadata computed from an element's content. A handler that changes the
#: text or table AST drops these when the revision differs.
#: ``latex_normalized`` is no longer produced since #804; it stays in the set
#: so a legacy checkpoint cannot keep it after its content changes. The
#: formula conversions' provenance describes the content they were computed
#: from, so it goes with them. The #982 keys join it: a formula's recognition
#: record and the text layer it replaced, the equation number it separated,
#: and the visual ownership, which follows the image revision instead.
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
        # #982: the reading, the text layer it replaced, and the equation number.
        "formula_recognition",
        "formula_text_layer",
        "equation_number",
    }
) | VISUAL_OWNERSHIP_KEYS

#: Formula conversions whose result depends on the document's variables. A
#: new inline-math mark can change the implicit products even when the formula
#: text is the same, so these are invalidated separately from content.
FORMULA_CONVERSION_KEYS = frozenset({"mathml", "verbalization"})

#: Element types whose inline math the ``mark-inline-math`` step can renew.
INLINE_MATH_CONTENT_TYPES = frozenset(
    {"paragraph", "list_item", "caption", "footnote", "table"}
)

@dataclass(frozen=True)
class DerivedSnapshot:
    """What one element's derived results were computed from, before a step.

    ``revision`` is the content revision of the text-derived results;
    ``visual`` is the image identity the visual ownership describes.
    """

    revision: str
    visual: str


#: Per step: ``(element id, derived key) -> snapshot it was written for``.
#: A ContextVar keeps the log transient and local to the executor's thread.
_DERIVED_WRITES: ContextVar[dict[tuple[str, str], DerivedSnapshot] | None] = (
    ContextVar("derived_writes", default=None)
)


@contextmanager
def derived_write_log() -> Iterator[dict[tuple[str, str], DerivedSnapshot]]:
    """Collect the derived keys handlers produce during one execution step."""
    log: dict[tuple[str, str], DerivedSnapshot] = {}
    token = _DERIVED_WRITES.set(log)
    try:
        yield log
    finally:
        _DERIVED_WRITES.reset(token)


def record_derived(element: ManifestElement, key: str) -> None:
    """Tie a derived key to the revisions it was produced for.

    Handlers call this after writing a derived value. Outside the executor's
    :func:`derived_write_log` it is a no-op, so direct handler calls and tests
    keep working; the explicit invalidation still handles their content
    changes.
    """
    log = _DERIVED_WRITES.get()
    if log is not None:
        log[(element.id, key)] = DerivedSnapshot(
            content_revision(element), visual_revision(element)
        )


def record_visual_ownership(element: ManifestElement) -> None:
    """Tie the visual ownership an element carries to the image it describes.

    A handler that writes visual ownership calls this once its source image
    identity is final, so the step boundary keeps the fresh answer instead of
    dropping it as unrecorded. It records only the keys present, and the
    handler still pops the answers of an older image that no longer apply.
    """
    for key in VISUAL_OWNERSHIP_KEYS:
        if key in element.metadata:
            record_derived(element, key)


def _renew_overlapping_inline_math(element: ManifestElement) -> None:
    """Renew the inline math of the element a #982 change overlaps (DQ-6).

    Only a host that carries a mark of its own overlaps: the changed formula
    reading belongs to that element, and its mark was computed from the same
    content. A formula element, or a host with no mark, has nothing to renew --
    its inline math (if any) is not a result of this content change, and the
    document-wide renewal the rule forbids would pay for every other host.
    """
    if (
        element.type in INLINE_MATH_CONTENT_TYPES
        and "inline_math_detection" in element.metadata
    ):
        del element.metadata["inline_math_detection"]
        element.metadata["inline_math_stale"] = True


def _drop_derived_key(element: ManifestElement, key: str) -> bool:
    """Remove one derived key; an inline-math mark that goes stale is re-queued.

    ``inline_math_pending`` includes the typographic prose candidates when the
    manifest policy is ``fonts``, the unmarked prose that already carries
    evidence, and stale tables; any element whose mark is dropped must set
    ``inline_math_stale`` so the reconciliation can renew it and the step can
    re-mark it. Exhausted obligations still cover the element, so this cannot
    reopen a failed attempt forever. A #982 formula key renews the mark only
    where it overlaps (DQ-6).
    """
    if key not in element.metadata:
        return False
    del element.metadata[key]
    if (
        key == "inline_math_detection"
        and element.type in INLINE_MATH_CONTENT_TYPES
    ):
        element.metadata["inline_math_stale"] = True
    elif key in FORMULA_READING_KEYS:
        _renew_overlapping_inline_math(element)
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


def visual_revision(element: ManifestElement) -> str:
    """A stable hash of the source image the visual ownership describes.

    ``src`` holds the image bytes a visual reading consumed (an embedded
    picture, or a formula's crop); ``region_crop`` is the saved artifact of a
    crop when one was persisted. Text and table AST are deliberately absent: a
    description of the same image stays valid when the surrounding text is
    rewritten (#982), and an unchanged image never pays another reading.
    """
    payload: dict[str, Any] = {
        "src": element.metadata.get("src"),
        "region_crop": element.metadata.get("region_crop"),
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
    every content-derived key. Visual ownership is left alone by the default:
    it follows the image revision, which this call does not see, and the step
    boundary invalidates it. An explicit ``keys`` naming one of its keys is
    honoured. Returns whether the content changed.
    """
    changed = before is None or content_revision(element) != before
    if not changed:
        return False
    requested = tuple(DERIVED_CONTENT_KEYS if keys is None else keys)
    for key in requested:
        if keys is None and key in VISUAL_OWNERSHIP_KEYS:
            continue
        _drop_derived_key(element, key)
    return True


def snapshot_derived_results(
    manifest: ProcessingManifest,
) -> dict[str, DerivedSnapshot]:
    """Capture the revisions of every element that carries derived metadata.

    Only those elements are hashed: an unchanged element therefore costs one
    comparison, not another Toolbox or model call.
    """
    snapshot: dict[str, DerivedSnapshot] = {}
    for element in manifest.elements:
        if any(key in element.metadata for key in DERIVED_CONTENT_KEYS):
            snapshot[element.id] = DerivedSnapshot(
                content_revision(element), visual_revision(element)
            )
    return snapshot


def invalidate_changed_results(
    manifest: ProcessingManifest,
    before: Mapping[str, DerivedSnapshot],
) -> set[str]:
    """Drop the derived state a step left behind on elements whose source changed.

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

    Visual ownership is checked against the image revision, not the content
    one: the same image keeps its description across a text rewrite (#982).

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
        visual = visual_revision(element)
        for key in DERIVED_CONTENT_KEYS:
            if key not in element.metadata:
                continue
            written = writes.get((element.id, key))
            if written is not None:
                stale = (
                    written.visual != visual
                    if key in VISUAL_OWNERSHIP_KEYS
                    else written.revision != revision
                )
            elif previous is not None:
                stale = (
                    previous.visual != visual
                    if key in VISUAL_OWNERSHIP_KEYS
                    else revision != previous.revision
                )
            else:
                continue
            if stale and _drop_derived_key(element, key):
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
    "FORMULA_READING_FAILED",
    "FORMULA_CONVERSION_KEYS",
    "INLINE_MATH_CONTENT_TYPES",
    "FORMULA_READING_KEYS",
    "VISUAL_OWNERSHIP_KEYS",
    "DerivedSnapshot",
    "content_revision",
    "derived_write_log",
    "invalidate_changed_results",
    "invalidate_derived_results",
    "record_derived",
    "record_visual_ownership",
    "run_with_derived_writes",
    "snapshot_derived_results",
    "visual_revision",
]
