"""The failures a payload reports, counted once per object (#975, #1130).

The payload records the pictures left undescribed, the tables left unread and
the formulas left without a classification or a reading by an outage. The
counts are a unique-object cardinality: an element may carry stale failure
metadata from a previous type (a formula later described as a picture), and it
still counts once, in the category of its current type. Failure keys that do
not belong to the current type are obsolete and deliberately ignored, so they
cannot hide the current failure or add a second count.

``capability`` is the fourth category (RC-1, #1130/#1135): a capability that
could not finish leaves a content-free Observation on the manifest, and it is
counted there, per marker rather than per element. It deliberately does not go
into ``pictures`` or ``tables``: a comparison outage is not an image left
undescribed nor a table left unread, and putting it there would raise a warning
about content that is fine. The run that records it is not cached, which is the
point: the next execution must be free to ask again.

Split out of ``payload.py`` so the module stays below the size limit (#995) and
the failure categories have one owner.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from acessilia_core.capability_records import capability_failure_counts
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest

#: Why a picture or table left without a description or a reading may come
#: out differently on a rerun: the model provider or the Toolbox was down, the
#: extraction embedded no image in a pageless picture (a Toolbox that forwards
#: it would get the picture described), or the local model-call runner had no
#: admission capacity (#590), or a table capability failed transiently (#1135).
#: An empty answer is not recorded: the output contract rejects it before any
#: fold, and a manifest from before #681 may still carry ``empty_description``,
#: which a rerun would answer the same; it neither counts nor keeps a run
#: uncached. ``normalization_rejected`` is deliberately absent: a deterministic
#: rejection of the input would answer the same on a rerun (spec §8.2.1).
_RETRYABLE_VISUAL_FAILURES = frozenset(
    {
        "crop_unavailable",
        "image_unavailable",
        "model_failed",
        "admission_rejected",
        "normalization_failed",
    }
)

#: Why a formula's classification or reading may come out differently on a
#: rerun (#544 review): the vision model gave no answer, the shared breaker
#: was open, the crop could not be rendered, ``math.recognize`` was down or
#: failed on that crop, or the local model-call runner had no admission capacity (#590). An answer
#: (``classification_uncertain``) would come back the same and does not count.
#: A manifest from before #896 may still carry ``empty_description``; it is a
#: legacy value, not a retryable outage, and does not count.
_RETRYABLE_FORMULA_FAILURES = frozenset(
    {
        "crop_unavailable",
        "model_failed",
        "answer_truncated",
        "provider_blocked",
        "recognizer_unavailable",
        "recognizer_failed",
        "admission_rejected",
    }
)


def is_unchecked_formula(element: ManifestElement) -> bool:
    """A formula whose region the vision model did not get to check, whatever the reason."""
    classification = element.metadata.get("formula_classification") or {}
    return element.type == "formula" and classification.get("status") == "unclassified"


def unchecked_formulas(manifest: ProcessingManifest) -> dict[str, Any] | None:
    """How many formula regions were not checked and their pages; ``None`` when all were.

    One the vision model read later, as the fallback of ``math.recognize``, was
    seen as mathematics by the same model and does not count.

    ``pipeline.validators.reading_warnings`` tells it to the reader (#1341).
    """
    unchecked = [
        element for element in getattr(manifest, "elements", [])
        if is_unchecked_formula(element)
        and (element.metadata.get("formula_recognition") or {}).get("method") != "vision"
    ]
    if not unchecked:
        return None
    pages = {element.page_number for element in unchecked if element.page_number is not None}
    return {"count": len(unchecked), "pages": sorted(pages)}


def _formula_failure(element: ManifestElement) -> str | None:
    classification = element.metadata.get("formula_classification") or {}
    if (
        classification.get("status") == "unclassified"
        and classification.get("reason") in _RETRYABLE_FORMULA_FAILURES
    ):
        return classification["reason"]
    reason = element.metadata.get("formula_recognition_failure")
    return reason if reason in _RETRYABLE_FORMULA_FAILURES else None


#: The failure category of each element type. A known type owns its category:
#: a key from another category is stale metadata from a previous type. An
#: element type without an entry (a generic placeholder) has no current
#: category, so its first recorded failure wins, in the order pictures, tables,
#: formulas.
_VISUAL_FAILURE_CATEGORY = {
    "picture": "pictures",
    "table": "tables",
    "formula": "formulas",
}


def _visual_failure(element: ManifestElement) -> tuple[str, str] | None:
    """The element's one terminal visual failure, or ``None``.

    An element can carry stale metadata from a previous type (a formula later
    described as a picture). It is one object, so the current type owns the
    category; a failure key left over from another type is obsolete and does
    not count. A type without a visual category has no owner, so the first
    recorded failure wins.
    """
    candidates: list[tuple[str, str]] = []
    if (reason := element.metadata.get("vision_failure_reason")) in _RETRYABLE_VISUAL_FAILURES:
        candidates.append(("pictures", str(reason)))
    if (reason := element.metadata.get("table_read_failure")) in _RETRYABLE_VISUAL_FAILURES:
        candidates.append(("tables", str(reason)))
    if reason := _formula_failure(element):
        candidates.append(("formulas", reason))
    if not candidates:
        return None
    preferred = _VISUAL_FAILURE_CATEGORY.get(element.type)
    if preferred is None:
        return candidates[0]
    for kind, reason in candidates:
        if kind == preferred:
            return kind, reason
    # Only metadata left over from a previous type remains: obsolete, ignored.
    return None


def _visual_failures(manifest: ProcessingManifest) -> dict[str, dict[str, int]] | None:
    """Pictures left undescribed, tables left unread, formulas left without a
    classification or a reading by an outage, and capabilities that could not
    finish, counted by reason.

    Each element counts at most once, in the category of its current type, so
    ``degraded_targets`` is a unique-object cardinality of this payload rather
    than a sum of category occurrences (#975). A failure key from a previous
    type is stale and does not count. The count is per live payload; it is not
    a global count of unique ids across jobs. None when nothing failed.
    """
    elements = getattr(manifest, "elements", [])
    counts: dict[str, Counter[str]] = {
        "pictures": Counter(),
        "tables": Counter(),
        "formulas": Counter(),
    }
    for element in elements:
        failure = _visual_failure(element)
        if failure is not None:
            kind, reason = failure
            counts[kind][reason] += 1
    # RC-1: one marker, one failure, whatever the number of elements it covered.
    counts["capability"] = Counter(capability_failure_counts(manifest))
    failures = {kind: dict(by_reason) for kind, by_reason in counts.items() if by_reason}
    return failures or None


def records_visual_failures(failures: Any) -> bool:
    """Whether ``canonical_metadata.pddl_visual_failures`` records any failure.

    A run that does is not cached, and a cached entry that does is not
    replayed; both sides read the record through this one check.
    """
    return isinstance(failures, dict) and any(
        isinstance(by_reason, dict)
        and any(isinstance(count, int) and count > 0 for count in by_reason.values())
        for by_reason in failures.values()
    )


__all__ = [
    "_visual_failures",
    "is_unchecked_formula",
    "records_visual_failures",
    "unchecked_formulas",
]
