"""Pure text and legacy-Unicode detectors for manifest needs."""

from __future__ import annotations

from typing import Any

from acessilia_core.manifest.detectors.types import NeedCandidate
from acessilia_core.manifest.models import ManifestElement
from docstruct.tables.ast import raw_rows_from_table_ast as _rows_from_table_ast

TEXT_NORMALIZATION_ELEMENT_TYPES = frozenset(
    {"paragraph", "heading", "title", "list_item", "caption"}
)


def is_prose_target(element: ManifestElement) -> bool:
    """The shared eligibility rule for page assessment and active-cohort pruning."""
    return element.type in TEXT_NORMALIZATION_ELEMENT_TYPES and bool(element.text)

#: Element types whose text the Unicode repair may rewrite. Tables carry their
#: content in the cell AST and are read through ``unicode_repair_text``.
UNICODE_REPAIR_ELEMENT_TYPES = frozenset(
    {
        "paragraph",
        "heading",
        "title",
        "list_item",
        "caption",
        "footnote",
        "page_header",
        "page_footer",
        "table",
    }
)


def unicode_repair_text(element: ManifestElement) -> str:
    """Text the Unicode detection/repair sees for ``element``.

    Page headers/footers are ordinary prose. A table has no ``element.text``:
    its content lives in the cell AST (plus an optional caption).
    """
    if element.type == "table":
        table_ast = element.metadata.get("table_ast")
        if not isinstance(table_ast, dict):
            return ""
        parts = [
            value
            for row in _rows_from_table_ast(table_ast)
            for value in row
            if value
        ]
        caption = table_ast.get("caption")
        if isinstance(caption, str) and caption.strip():
            parts.append(caption)
        return " ".join(parts)
    return element.text or ""


def detect_text_and_formula_normalizations(
    elements: list[ManifestElement],
) -> list[NeedCandidate]:
    """Plan one prose assessment per page, without predicting remote results.

    Each supplied nonempty prose target belongs to exactly one page cohort.
    Later discoveries form new cohorts over the supplied new elements only;
    they do not reopen an earlier cohort. Formula normalization emission was
    retired (#804, #1111); formula conversions strip delimiters themselves.
    """
    pages: dict[int | None, list[ManifestElement]] = {}
    for element in elements:
        if is_prose_target(element):
            pages.setdefault(element.page_number, []).append(element)
    for targets in pages.values():
        targets.sort(key=lambda element: (element.reading_order, element.id))
    candidates: list[NeedCandidate] = []
    for element in elements:
        if not element.text:
            continue
        if element.type in TEXT_NORMALIZATION_ELEMENT_TYPES:
            # Emit once, at the page's first prose occurrence; targets are canonical.
            targets = pages.pop(element.page_number, [])
            if targets:
                candidates.append(
                    NeedCandidate(
                        "normalize-text",
                        targets,
                        {
                            "scope": "page",
                            "page_number": element.page_number,
                            "elements": len(targets),
                        },
                    )
                )
    return candidates


def normalize_unicode_mode(mode: str) -> str:
    normalized = str(mode or "off").strip().lower()
    return normalized if normalized in {"off", "detect", "repair"} else "off"


def legacy_unicode_eligible_targets(elements: list[ManifestElement]) -> list[ManifestElement]:
    """Every element the ``repair-legacy-unicode`` need may target.

    Element-type eligibility (``UNICODE_REPAIR_ELEMENT_TYPES``) and a
    non-empty ``unicode_repair_text``, with no per-element signal check: the
    published ``document.text.repair_unicode@1`` capability's ``mode="detect"``
    aggregates only batch-level ``document_evidence`` (no per-element flags),
    so the batch itself is the eligible, non-empty set (#1118, Coordinator
    decision). A caller (``manifest/toolbox_unicode_repair.py``) sends this
    same set, or a superset of it, to the capability.
    """
    return [
        element
        for element in elements
        if element.type in UNICODE_REPAIR_ELEMENT_TYPES and unicode_repair_text(element)
    ]


#: ``document_evidence`` keys that gate emitting the obligation (``mode="repair"``):
#: the capability's own repairable-rule counters. Replacement characters stay
#: report-only, same as before the migration.
_REPAIRABLE_EVIDENCE_KEYS = ("combining_runs", "dotless", "spacing_diacritics")

#: ``document_evidence`` keys copied onto the ``repair-legacy-unicode-detected``
#: observation, in this fixed order (``allow_standalone_applied`` stays
#: internal to the capability call; ``elements`` is preserved as an alias of
#: ``elements_with_signal`` so the public observation evidence shape stays
#: backward-compatible for #1118).
_OBSERVATION_EVIDENCE_KEYS = (
    "elements_with_signal",
    "combining_runs",
    "combining_marks",
    "dotless",
    "spacing_diacritics",
    "spacing_word_internal",
    "replacement_characters",
)


def detect_legacy_unicode_needs(
    elements: list[ManifestElement],
    *,
    legacy_unicode_repair: str = "off",
    unicode_repair_evidence: dict[str, Any] | None = None,
) -> list[NeedCandidate]:
    """Emit a document-level legacy-Unicode need when configured and signalled.

    ``unicode_repair_evidence`` is the ``document_evidence`` object of one
    ``document.text.repair_unicode@1`` ``mode="detect"`` call the caller
    already made over (at least) ``elements``
    (:func:`acessilia_core.manifest.toolbox_unicode_repair.detect_document_evidence`);
    this detector stays pure and synchronous, with no Toolbox access of its
    own. ``None`` (capability unavailable, disabled, or a refusal) is treated
    like "no signal": no need is emitted, never a local docstruct fallback.
    """
    mode = normalize_unicode_mode(legacy_unicode_repair)
    if mode == "off":
        return []

    targets = legacy_unicode_eligible_targets(elements)
    if not targets or not unicode_repair_evidence:
        return []

    evidence = unicode_repair_evidence
    raw_excluded = evidence.get("pages_excluded")
    pages_excluded = list(raw_excluded) if isinstance(raw_excluded, list) and raw_excluded else []
    if pages_excluded:
        excluded_set = set(pages_excluded)
        targets = [
            element
            for element in targets
            if (
                element.provenance[0].page_number
                if element.provenance
                else element.page_number
            )
            not in excluded_set
        ]
        if not targets:
            return []

    if mode == "detect":
        gate = int(evidence.get("elements_with_signal", 0) or 0) > 0
    else:
        gate = any(int(evidence.get(key, 0) or 0) > 0 for key in _REPAIRABLE_EVIDENCE_KEYS)
    if not gate:
        return []

    observation_evidence: dict[str, Any] = {
        "elements": int(evidence.get("elements_with_signal", 0) or 0),
        **{key: int(evidence.get(key, 0) or 0) for key in _OBSERVATION_EVIDENCE_KEYS},
    }
    if pages_excluded:
        observation_evidence["pages_excluded"] = pages_excluded
    return [
        NeedCandidate(
            "repair-legacy-unicode",
            targets,
            observation_evidence,
            emit_obligation=mode == "repair",
        )
    ]
