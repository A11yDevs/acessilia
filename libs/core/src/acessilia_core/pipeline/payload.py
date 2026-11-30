"""The structured payload of a processed document: pages, blocks and metadata.

``build_pddl_structured_payload`` turns the executed manifest into what the
service and the exporters read. Moved verbatim from the PDDL orchestrator
(#402, phase 3, step 6).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from acessilia_core.execution.models import ExecutionReport
from acessilia_core.i18n import locale_for_user, n, t
from acessilia_core.i18n.log_messages import (
    LOG_PDDL_EMPTY_LIST_ITEMS_DROPPED,
    MSG_STRUCTURAL_EXTRACTION_DEGRADED,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.builder import is_unstructured_page_placeholder
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.elements import (
    MSG_UNDESCRIBED_PICTURE_ALT,
    _element_bbox,
    _element_to_block,
    _text_kept_by_picture,
)
from acessilia_core.pipeline.formula_conversions import invalidate_affected_conversions
from acessilia_core.pipeline.obligations import (
    _unsatisfied_obligations,
    _unsatisfied_summary,
)
from acessilia_core.planning.models import NominalPlan, PlanningComparison
from acessilia_sdk.i18n.context import reset_request_locale, set_request_locale
from docstruct.blocks.callouts import (
    callout_titles,
    dedupe_callout_titles as _dedupe_callout_titles,
)
from docstruct.blocks.lists import merge_list_blocks, recover_empty_lettered_list_items
from docstruct.export.page_text import blocks_text, pages_text
from docstruct.fusion.noise import (
    PAGE_NUMBER_MARGIN,
    element_role,
    is_bare_page_number,
    is_decorated_page_number,
    is_page_number_in_margin,
    select_page_numbers,
)
from docstruct.geometry import reading_role
from docstruct.placeholders import has_meaningful_text
from docstruct.regions.letterhead import PlacedItem, letterhead_groups
from docstruct.visual_text import (
    TextOwnership,
    analyze_visual_text_ownership,
    collect_picture_context,
    deduplicate_picture_description,
    is_confirmed_logo_description,
    is_document_artifact,
    scene_text_residue,
)

#: Canonical English msgid for an institutional header read as one paragraph:
#: the logo, then its header lines; {lines} is substituted by callers after lookup.
MSG_LETTERHEAD_TEXT: str = "Logo. {lines}."

#: Canonical English msgid for the scene text an image carries beyond its own
#: description (#398, #653); {fragments} is substituted by callers after lookup.
MSG_SCENE_TEXT_IN_PICTURE: str = "Text visible in the image: {fragments}."


#: Canonical English singular/plural msgids for the document's warning on the
#: pictures and tables a failure left without a description or a reading.
MSG_PICTURES_NOT_DESCRIBED: tuple[str, str] = (
    "{count} image could not be described.",
    "{count} images could not be described.",
)


MSG_TABLES_NOT_READ: tuple[str, str] = (
    "{count} table could not be read.",
    "{count} tables could not be read.",
)


@dataclass(frozen=True)
class _PayloadFacts:
    configuration: dict[str, Any]
    media_inspection_status: Any
    fusion_status: dict[str, Any]
    unsatisfied_obligations: list[dict[str, Any]]
    visual_failures: dict[str, dict[str, int]] | None
    extraction_degraded: bool


def _extract_payload_facts(manifest: ProcessingManifest) -> _PayloadFacts:
    configuration = manifest.extractor.configuration
    return _PayloadFacts(
        configuration=configuration,
        media_inspection_status=configuration.get("media_inspection"),
        fusion_status=configuration.get("fusion") or {},
        unsatisfied_obligations=_unsatisfied_obligations(manifest),
        visual_failures=_visual_failures(manifest),
        extraction_degraded=records_extraction_degradation(
            configuration.get("extraction_degraded")
        ),
    )


def _has_unrepaired_legacy_unicode(manifest: ProcessingManifest) -> bool:
    observations = getattr(manifest, "observations", [])
    obligations = getattr(manifest, "obligations", [])
    return any(
        observation.kind == "repair-legacy-unicode-detected"
        for observation in observations
    ) and not any(
        obligation.kind == "repair-legacy-unicode"
        for obligation in obligations
    )


def _collect_technical_warnings(
    *,
    manifest: ProcessingManifest,
    facts: _PayloadFacts,
    execution_report: ExecutionReport | None,
    comparison: PlanningComparison | None,
) -> list[str]:
    technical_warnings: list[str] = []
    if execution_report is None:
        technical_warnings.append(
            "Executor nao foi executado; somente manifesto e plano foram gerados."
        )
    elif execution_report.status in {"failed", "replan-required"} or facts.unsatisfied_obligations:
        # A replan that leaves an exhausted refinement out can still report
        # `completed`; the open obligation must reach the document anyway. The
        # ids are in `pddl_unsatisfied_obligations`, so the warning stays short.
        technical_warnings.append(_unsatisfied_summary(manifest))

    if comparison is not None:
        technical_warnings.append(
            f"Comparacao de planners: {comparison.comparison.verdict}."
        )

    for kind, msgids in (
        ("pictures", MSG_PICTURES_NOT_DESCRIBED),
        ("tables", MSG_TABLES_NOT_READ),
    ):
        if count := sum((facts.visual_failures or {}).get(kind, {}).values()):
            technical_warnings.append(n(*msgids, count).format(count=count))

    if _has_unrepaired_legacy_unicode(manifest):
        # Only the observation exists: LEGACY_UNICODE_REPAIR=detect. The
        # warning names the switch because the job delivers the text as
        # extracted, NFD and dotless-i included.
        technical_warnings.append(
            "Texto com sinais de Unicode legado (NFD, i sem ponto ou acento espaçador); "
            "reparo desabilitado (LEGACY_UNICODE_REPAIR=detect)."
        )

    if facts.extraction_degraded:
        technical_warnings.append(
            t(MSG_STRUCTURAL_EXTRACTION_DEGRADED).format(
                provider=facts.configuration.get(
                    "toolbox_provider", manifest.extractor.name
                )
            )
        )
    return technical_warnings


def _build_canonical_metadata(
    *,
    manifest: ProcessingManifest,
    plan: NominalPlan,
    facts: _PayloadFacts,
    execution_report: ExecutionReport | None,
    comparison: PlanningComparison | None,
    toolbox_availability: dict[str, Any] | None,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "pipeline_engine": "pddl",
        "pddl_validation_only": True,
        "accessibility_verified": False,
        "pddl_manifest_id": manifest.manifest_id,
        "pddl_manifest_revision": manifest.revision,
        "pddl_plan_id": plan.plan_id,
        "pddl_planner": plan.planner,
        "pddl_expected_total_cost": plan.expected_total_cost,
        "pddl_execution_id": execution_report.execution_id if execution_report else None,
        "pddl_execution_status": execution_report.status if execution_report else None,
        "pddl_comparison_verdict": comparison.comparison.verdict if comparison else None,
        "pddl_unsatisfied_obligations": facts.unsatisfied_obligations,
        # The open obligations a delivered document still has, for the
        # result e-mail: the job page and e-mail show no technical warning.
        "pddl_unsatisfied_summary": (
            _unsatisfied_summary(manifest) if facts.unsatisfied_obligations else None
        ),
        "pddl_toolbox_availability": toolbox_availability,
        "pddl_fusion": facts.fusion_status or None,
    }
    if facts.extraction_degraded:
        metadata["pddl_extraction_degraded"] = True
        metadata["pddl_extraction_failures"] = facts.configuration.get(
            "extraction_failures", {}
        )
    # Pictures and tables left undescribed or unread, by reason; a rerun
    # once the model provider or the Toolbox is back may deliver them.
    metadata["pddl_visual_failures"] = facts.visual_failures
    metadata["pddl_media_inspection"] = (
        {
            "status": facts.media_inspection_status,
            "error": facts.configuration.get("media_inspection_error"),
            # Why a deck was structured slide by slide (or not).
            "document_genre": facts.configuration.get("document_genre"),
            "genre_signals": facts.configuration.get("genre_signals", []),
        }
        if facts.media_inspection_status is not None
        else None
    )
    return metadata


def _is_payload_cacheable(
    *,
    facts: _PayloadFacts,
    execution_report: ExecutionReport | None,
) -> bool:
    # A step degraded by a Toolbox or model failure must not be replayed
    # from the cache once the service is back.
    return (
        facts.media_inspection_status != "failed"
        and facts.fusion_status.get("status") != "degraded"
        and execution_report is not None
        and execution_report.status in {"completed", "dry-run-completed"}
        and not any(
            item["recovery"] != "human-review"
            for item in facts.unsatisfied_obligations
        )
        and not records_visual_failures(facts.visual_failures)
        and not facts.extraction_degraded
    )


def build_pddl_structured_payload(
    *,
    file_path: Path,
    manifest: ProcessingManifest,
    plan: NominalPlan,
    planner_backend: str,
    execution_report: ExecutionReport | None,
    comparison: PlanningComparison | None,
    toolbox_availability: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Project the final formula variables, then build the delivered payload (#871)."""
    invalidate_affected_conversions(manifest)
    pages_payload = _manifest_pages_to_payload(manifest)
    text_output = pages_text(pages_payload)
    facts = _extract_payload_facts(manifest)
    technical_warnings = _collect_technical_warnings(
        manifest=manifest,
        facts=facts,
        execution_report=execution_report,
        comparison=comparison,
    )
    canonical_metadata = _build_canonical_metadata(
        manifest=manifest,
        plan=plan,
        facts=facts,
        execution_report=execution_report,
        comparison=comparison,
        toolbox_availability=toolbox_availability,
    )
    return {
        "text": text_output,
        "pages": pages_payload,
        "page_count": len(pages_payload),
        "mode": f"pddl-{planner_backend}",
        "source_path": str(file_path),
        "canonical_metadata": canonical_metadata,
        "technical_warnings": technical_warnings,
        "cacheable": _is_payload_cacheable(
            facts=facts,
            execution_report=execution_report,
        ),
    }


#: Why a picture or table left without a description or a reading may come
#: out differently on a rerun: the model provider or the Toolbox was down, the
#: extraction embedded no image in a pageless picture (a Toolbox that forwards
#: it would get the picture described), or the local model-call runner had no
#: admission capacity (#590). An empty answer is not recorded: the output
#: contract rejects it before any fold, and a manifest from before #681 may
#: still carry ``empty_description``, which a rerun would answer the same; it
#: neither counts nor keeps a run uncached.
_RETRYABLE_VISUAL_FAILURES = frozenset(
    {"crop_unavailable", "image_unavailable", "model_failed", "admission_rejected"}
)

#: Why a formula's classification or reading may come out differently on a
#: rerun (#544 review): the vision model gave no answer, the shared breaker
#: was open, the crop could not be rendered, ``math.recognize`` was down, or
#: the local model-call runner had no admission capacity (#590). An answer
#: (``empty_description``, ``classification_uncertain``) would come back the
#: same and does not count.
_RETRYABLE_FORMULA_FAILURES = frozenset(
    {
        "crop_unavailable",
        "model_failed",
        "provider_blocked",
        "recognizer_unavailable",
        "admission_rejected",
    }
)


def _formula_failure(element: ManifestElement) -> str | None:
    classification = element.metadata.get("formula_classification") or {}
    if (
        classification.get("status") == "unclassified"
        and classification.get("reason") in _RETRYABLE_FORMULA_FAILURES
    ):
        return classification["reason"]
    reason = element.metadata.get("formula_recognition_failure")
    return reason if reason in _RETRYABLE_FORMULA_FAILURES else None


def _visual_failures(manifest: ProcessingManifest) -> dict[str, dict[str, int]] | None:
    """Pictures left undescribed, tables left unread and formulas left without
    a classification or a reading by an outage, counted by reason.

    A picture counts whatever its type: the vision stage also describes the
    placeholders of a mostly visual document, and an element becomes a
    ``picture`` only once the model answers. None when nothing failed.
    """
    elements = getattr(manifest, "elements", [])
    counts = {
        "pictures": Counter(
            reason for element in elements
            if (reason := element.metadata.get("vision_failure_reason")) in _RETRYABLE_VISUAL_FAILURES
        ),
        "tables": Counter(
            reason for element in elements
            if (reason := element.metadata.get("table_read_failure")) in _RETRYABLE_VISUAL_FAILURES
        ),
        "formulas": Counter(
            reason for element in elements if (reason := _formula_failure(element))
        ),
    }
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


def records_extraction_degradation(flag: Any) -> bool:
    """Whether the structural extraction came from one provider of a dual run.

    ``flag`` is the extractor's ``extraction_degraded`` or, on a cached entry,
    ``canonical_metadata.pddl_extraction_degraded``. A run that records it is
    not cached, and a cached entry that does is not replayed.
    """
    return flag is True


def _is_left_out_of_payload(element: ManifestElement) -> bool:
    """A page accepted as blank, or a placeholder not yet inspected, adds nothing.

    Nor does a detached negation slash: it was given back to its relation, or
    could not be, and alone it says nothing to a reader.

    An inspected page with content is a ``picture``, no longer a placeholder.
    A placeholder still present means the inspection did not run (dry-run), so
    the page contributes no block rather than its raw label.
    """
    return (
        bool(element.metadata.get("blank_page"))
        or bool(element.metadata.get("negation_overlay"))
        or is_unstructured_page_placeholder(element)
    )


#: Types a page number can arrive as. A number inside a table, list, heading
#: or formula is content, wherever it sits on the page.
_PAGE_NUMBER_TYPES = frozenset({"paragraph", "page_header", "page_footer", "unknown"})


def _is_marked_furniture(element: ManifestElement) -> bool:
    """Whether the extractor marked ``element`` as page header/footer.

    Read from the type, the raw label (an element typed ``paragraph`` may keep
    ``page_footer`` there) or Docling's ``content_layer``.
    """
    return (
        element_role(element) in {"header", "footer", "page_number"}
        or reading_role(str(element.type), str(element.raw_label)) != "body"
        or element.metadata.get("content_layer") == "furniture"
    )


def _page_number_ids(manifest: ProcessingManifest) -> set[str]:
    """Elements that are page numbers rather than body text.

    A screen reader would announce them in the middle of the text. A number
    the extractor marked as furniture is one. Otherwise only its position in
    the top or bottom margin tells it apart from a number of the body, and a
    page has one page number: the margin decides only on a page without a
    marked one and with a single candidate, so chart axis labels or a footnote
    marker next to the page number stay. The rules are docstruct's
    (``docstruct.fusion.noise``); this reads the manifest's elements for them.
    """
    candidates: list[tuple[str, int, bool]] = []
    for element in manifest.elements:
        if element.type not in _PAGE_NUMBER_TYPES:
            continue
        page = element.page_number or 1
        if _is_marked_furniture(element):
            if is_decorated_page_number(element.text or ""):
                candidates.append((element.id, page, True))
        elif is_bare_page_number(element.text) and is_page_number_in_margin(
            # The text is checked first: finding the box searches the pages.
            element.text, _element_bbox(element, manifest)
        ):
            candidates.append((element.id, page, False))
    return select_page_numbers(candidates)


def _is_page_header_line(
    element: ManifestElement, bbox: tuple[float, ...]
) -> bool:
    """A non-empty line the extractor marked as page header.

    Read from the type and raw label, like the page number filter. Docling's
    ``content_layer`` does not tell header from footer, so a ``furniture``
    line counts only in the top margin.
    """
    if not (element.text or "").strip():
        return False
    if (
        element_role(element) == "header"
        or reading_role(str(element.type), str(element.raw_label)) == "header"
    ):
        return True
    return (
        element.metadata.get("content_layer") == "furniture"
        and (bbox[1] + bbox[3]) / 2 < PAGE_NUMBER_MARGIN
    )


def _letterhead_groups(
    manifest: ProcessingManifest, page_numbers: set[str]
) -> dict[str, list[ManifestElement]]:
    """Logos and the page header lines beside them, keyed by the first in reading order.

    The grouping is docstruct's ``letterhead_groups``; this reads the manifest
    for it: which elements reach the payload, which are header lines
    (:func:`_is_page_header_line`), and their boxes. A page header without a
    picture is left as is.
    """
    pictures: list[PlacedItem] = []
    lines: list[PlacedItem] = []
    elements: dict[str, ManifestElement] = {}
    for element in manifest.elements:
        if _is_left_out_of_payload(element) or element.id in page_numbers:
            continue
        bbox = _element_bbox(element, manifest)
        if bbox is None:
            continue
        item = PlacedItem(element.id, element.page_number or 1, element.reading_order, bbox)
        if element.type == "picture":
            classification = element.metadata.get("vision_institutional_logo")
            if not is_confirmed_logo_description(
                element.text,
                element.metadata.get("vision_elements") or (),
                described=bool(element.metadata.get("vision_description_complete")),
                classified_as_logo=(
                    classification if isinstance(classification, bool) else None
                ),
            ):
                continue
            pictures.append(item)
        elif _is_page_header_line(element, bbox):
            lines.append(item)
        else:
            continue
        elements[element.id] = element
    return {
        key: [elements[member] for member in members]
        for key, members in letterhead_groups(pictures, lines).items()
    }


def _letterhead_block(
    members: list[ManifestElement], language: str | None
) -> dict[str, Any]:
    """One paragraph for a logo and its header lines, in place of the first of them.

    The paragraph replaces the picture too: the outputs never showed the
    logo's pixels (Pandoc writes an image block as a paragraph of its alt
    text), only the description this paragraph stands for. The text is in
    the document's language, not the interface's. ``role`` and
    ``letterhead_members`` record the merge for audit; no renderer reads
    them, so the PDF/UA tag stays ``P``.
    """
    block = _element_to_block(members[0])
    lines = [
        (member.text or "").strip().rstrip(".,;")
        for member in members
        if member.type != "picture"
    ]
    token = set_request_locale(locale_for_user(language))
    try:
        template = t(MSG_LETTERHEAD_TEXT)
    finally:
        reset_request_locale(token)
    block["type"] = "paragraph"
    block["text"] = template.format(lines=", ".join(lines))
    block.pop("alt_text", None)
    block["metadata"]["role"] = "header"
    block["metadata"]["letterhead_members"] = [member.id for member in members]
    return block


def _elements_for_page_descriptor(
    page_number: int,
    element_ids: list[str],
    manifest: ProcessingManifest,
    elements_by_id: dict[str, ManifestElement],
) -> list[ManifestElement]:
    block_elements = [
        elements_by_id[element_id]
        for element_id in element_ids
        if element_id in elements_by_id
    ]
    if block_elements:
        return block_elements
    # Some extractors can fill in pages without element_ids; in that
    # case we fall back to page_number so no content is lost.
    return [
        element
        for element in manifest.elements
        if (element.page_number or 1) == page_number
    ]


def _explicit_pages(
    manifest: ProcessingManifest,
    *,
    excluded_ids: set[str],
) -> list[tuple[int, list[ManifestElement]]]:
    """Resolve pages declared in ``manifest.pages``, preserving empty pages."""
    elements_by_id = {element.id: element for element in manifest.elements}
    pages: list[tuple[int, list[ManifestElement]]] = []
    for page in sorted(manifest.pages, key=lambda item: item.page_number):
        raw_elements = _elements_for_page_descriptor(
            page.page_number, page.element_ids, manifest, elements_by_id
        )
        kept = [
            item
            for item in raw_elements
            if not _is_left_out_of_payload(item) and item.id not in excluded_ids
        ]
        pages.append((page.page_number, kept))
    return pages


def _grouped_pages(
    manifest: ProcessingManifest,
    *,
    excluded_ids: set[str],
) -> list[tuple[int, list[ManifestElement]]]:
    """Group elements by ``page_number`` when no descriptors exist, skipping empty pages."""
    grouped: dict[int, list[ManifestElement]] = {}
    for element in manifest.elements:
        if _is_left_out_of_payload(element) or element.id in excluded_ids:
            continue
        grouped.setdefault(element.page_number or 1, []).append(element)
    return [(page_number, grouped[page_number]) for page_number in sorted(grouped)]


def _picture_has_usable_description(element: ManifestElement) -> bool:
    if element.type != "picture" or element.metadata.get("vision_failure_reason"):
        return False
    if element.metadata.get("vision_description_complete"):
        return bool((element.text or "").strip())
    return has_meaningful_text(element)


def _resolve_manifest_ownership(
    manifest: ProcessingManifest,
) -> dict[str, TextOwnership]:
    """Compute visual-text ownership; a legacy injected picture keeps the raw inspection."""
    boxes = {
        element.id: box
        for element in manifest.elements
        if (box := _element_bbox(element, manifest)) is not None
    }
    standalone = any(
        el.type == "picture"
        and bool(el.metadata.get("injected_picture"))
        and not is_document_artifact(el.metadata.get("media_inspection"))
        and not is_document_artifact(el.metadata)
        for el in manifest.elements
    )
    ownership = analyze_visual_text_ownership(
        manifest.elements, page_boxes=boxes, standalone_image=standalone
    )
    for element in manifest.elements:
        recorded = element.metadata.get("visual_text_ownership")
        if isinstance(recorded, dict) and isinstance(recorded.get("role"), str):
            ownership[element.id] = TextOwnership(
                element_id=element.id,
                role=recorded["role"],
                owner_id=recorded.get("owner_id"),
                confidence=float(recorded.get("confidence", 1.0)),
                reason=str(recorded.get("reason", "")),
            )
    return ownership


def _scene_text_by_owner(
    manifest: ProcessingManifest,
    ownership: dict[str, TextOwnership],
    letterhead_ids: set[str],
) -> dict[str, list[ManifestElement]]:
    """Scene-OCR elements, in reading order, grouped by the picture that owns them (#398, #653).

    Text inside an image belongs to the image: every element returned here is
    left out of the page flow, whether or not the picture was described. What
    the description does not convey is carried by the picture itself
    (:func:`_scene_text_residues`), never as a document-level block. A picture
    merged into a letterhead is not rendered as an image, so it cannot carry
    text: the text it would own stays in the flow.
    """
    picture_ids = {
        element.id
        for element in manifest.elements
        if element.type == "picture" and element.id not in letterhead_ids
    }
    grouped: dict[str, list[ManifestElement]] = {}
    for element in sorted(manifest.elements, key=lambda item: item.reading_order):
        if element.type == "picture":
            continue
        decision = ownership.get(element.id)
        if (
            decision is None
            or decision.role != "scene_text"
            or decision.owner_id not in picture_ids
        ):
            continue
        grouped.setdefault(decision.owner_id, []).append(element)
    return grouped


def _scene_text_residues(
    manifest: ProcessingManifest,
    scene_text: dict[str, list[ManifestElement]],
) -> dict[str, tuple[str, ...]]:
    """Per owner picture, the scene text its description does not already carry (#398)."""
    by_id = {element.id: element for element in manifest.elements}
    residues: dict[str, tuple[str, ...]] = {}
    for owner_id, members in scene_text.items():
        owner = by_id[owner_id]
        residue = scene_text_residue(
            (member.text for member in members),
            owner.text,
            owner.metadata.get("vision_elements") or (),
            described=_picture_has_usable_description(owner),
        )
        if residue:
            residues[owner_id] = residue
    return residues


def _attach_scene_text(
    page_elements: list[ManifestElement],
    residues: dict[str, tuple[str, ...]],
    language: str | None,
) -> list[ManifestElement]:
    """Append each picture's remaining scene text to its own alt text, once (#398, #653).

    An undescribed picture keeps its fallback alt text and gains the text read
    off it, so a failed vision call neither loses the inscriptions nor turns
    them into paragraphs. The wording is in the document's language.
    """
    if not any(element.id in residues for element in page_elements):
        return page_elements
    token = set_request_locale(locale_for_user(language))
    try:
        template = t(MSG_SCENE_TEXT_IN_PICTURE)
        undescribed = t(MSG_UNDESCRIBED_PICTURE_ALT)
    finally:
        reset_request_locale(token)
    updated: list[ManifestElement] = []
    for element in page_elements:
        residue = residues.get(element.id) if element.type == "picture" else None
        if residue:
            base = (element.text or "").strip() or undescribed
            if not base.endswith((".", "!", "?", "\u2026")):
                base = f"{base}."
            scene_line = template.format(fragments="; ".join(residue))
            element = element.model_copy(update={"text": f"{base} {scene_line}"})
        updated.append(element)
    return updated


def _deduplicate_page_pictures(
    page_elements: list[ManifestElement],
    letterhead_ids: set[str],
    ownership: dict[str, TextOwnership],
) -> list[ManifestElement]:
    """Deduplicate picture descriptions against adjacent independent page text (#263, #653)."""
    if not any(el.type == "picture" for el in page_elements):
        return page_elements
    updated: list[ManifestElement] = []
    for element in page_elements:
        if (
            element.type == "picture"
            and element.id not in letterhead_ids
            and (element.text or "").strip()
        ):
            recorded_context = element.metadata.get("surrounding_text")
            if isinstance(recorded_context, list) and recorded_context:
                surrounding: tuple[str, ...] = tuple(str(x) for x in recorded_context)
            else:
                surrounding = collect_picture_context(
                    element.id, page_elements, ownership
                ).surrounding_text
            if surrounding:
                deduped = deduplicate_picture_description(
                    element.text or "", surrounding
                )
                if deduped != element.text:
                    element = element.model_copy(update={"text": deduped})
        updated.append(element)
    return updated


def _build_page_payload(
    page_number: int,
    page_elements: list[ManifestElement],
    letterhead_blocks: dict[str, dict[str, Any]],
    ownership: dict[str, TextOwnership] | None = None,
    scene_text_residues: dict[str, tuple[str, ...]] | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    ordered = sorted(page_elements, key=lambda item: item.reading_order)
    resolved_ownership = (
        ownership
        if ownership is not None
        else analyze_visual_text_ownership(ordered)
    )
    deduped = _deduplicate_page_pictures(
        ordered, set(letterhead_blocks), resolved_ownership
    )
    with_scene_text = _attach_scene_text(
        deduped, scene_text_residues or {}, language
    )
    blocks = _elements_to_blocks(with_scene_text, letterhead_blocks)
    _dedupe_callout_titles(blocks)
    return {
        "page_number": page_number,
        "text": _render_text_from_blocks(blocks),
        "blocks": blocks,
    }


def _manifest_pages_to_payload(manifest: ProcessingManifest) -> list[dict[str, Any]]:
    page_numbers = _page_number_ids(manifest)
    letterheads = _letterhead_groups(manifest, page_numbers)
    #: Letterhead members other than the first, which carries the whole group.
    merged = {
        member.id
        for members in letterheads.values()
        for member in members[1:]
    }
    letterhead_blocks = {
        key: _letterhead_block(members, manifest.language)
        for key, members in letterheads.items()
    }
    ownership = _resolve_manifest_ownership(manifest)
    letterhead_ids = {
        member.id for members in letterheads.values() for member in members
    }
    scene_text = _scene_text_by_owner(manifest, ownership, letterhead_ids)
    residues = _scene_text_residues(manifest, scene_text)
    scene_text_ids = {
        member.id for members in scene_text.values() for member in members
    }
    excluded_ids = page_numbers | merged | scene_text_ids
    page_groups = (
        _explicit_pages(manifest, excluded_ids=excluded_ids)
        if manifest.pages
        else _grouped_pages(manifest, excluded_ids=excluded_ids)
    )
    return [
        _build_page_payload(
            page_number,
            page_elements,
            letterhead_blocks,
            ownership,
            residues,
            manifest.language,
        )
        for page_number, page_elements in page_groups
    ]


def _elements_to_blocks(
    elements: list[ManifestElement], replacements: dict[str, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Blocks of ``elements`` in order, with the text an undescribed picture held.

    An element in ``replacements`` (the first member of a letterhead) gives
    way to its block, which already stands for the picture's text.
    """
    titles = callout_titles(elements)
    recovered_items, consumed_text, preambles = _recover_empty_lettered_list_items(elements)
    blocks: list[dict[str, Any]] = []
    dropped_empty_items: list[ManifestElement] = []
    for element in elements:
        if element.id in replacements:
            blocks.append(replacements[element.id])
            continue
        if preamble := preambles.get(element.id):
            blocks.append(_element_to_block(preamble, titles))
        text = consumed_text.get(element.id)
        if text is not None:
            if not text:
                continue
            element = element.model_copy(update={"text": text})
        recovered = recovered_items.get(element.id)
        if recovered is not None:
            item_text, marker = recovered
            metadata = {**element.metadata, "enumerated": True, "marker": marker}
            element = element.model_copy(
                update={"text": item_text, "metadata": metadata}
            )
        block = _element_to_block(element, titles)
        if block.get("type") != "list" or any(
            isinstance(item, str) and item.strip()
            for item in block.get("items", [])
        ):
            blocks.append(block)
        else:
            dropped_empty_items.append(element)
        blocks.extend(_element_to_block(kept) for kept in _text_kept_by_picture(element))
    if dropped_empty_items:
        # The extractor found list items it could not read; the document
        # goes without them, which the operator should be able to see.
        logger.warning(
            t(LOG_PDDL_EMPTY_LIST_ITEMS_DROPPED).format(
                count=len(dropped_empty_items),
                page=dropped_empty_items[0].page_number,
                element_ids=", ".join(item.id for item in dropped_empty_items),
            )
        )
    return merge_list_blocks(blocks)


def _recover_empty_lettered_list_items(
    elements: list[ManifestElement],
) -> tuple[dict[str, tuple[str, str]], dict[str, str], dict[str, ManifestElement]]:
    """Recover a fully extracted lettered list from a sibling text element.

    The rule is docstruct's :func:`~docstruct.blocks.lists.recover_empty_lettered_list_items`.
    This adapter keeps the payload's shapes: item id -> (text, marker), source
    paragraph id -> remaining prefix, and first item id -> the preamble as a
    copy of its source element, emitted before that item.
    """
    recovery = recover_empty_lettered_list_items(elements)
    by_id = {element.id: element for element in elements}
    preambles = {
        item_id: by_id[source_id].model_copy(update={"text": text})
        for item_id, (source_id, text) in recovery.preambles.items()
    }
    return dict(recovery.items), dict(recovery.consumed), preambles


#: What the payload's text says for an image without alt text. It is shown to
#: the reader and fixed in Portuguese: localizing it is #410's work.
_IMAGE_WITHOUT_TEXT = "Imagem"


def _render_text_from_blocks(blocks: list[dict[str, Any]]) -> str:
    """One page's plain text: docstruct's ``blocks_text`` with the core's words."""
    return blocks_text(blocks, image_text=_IMAGE_WITHOUT_TEXT)
