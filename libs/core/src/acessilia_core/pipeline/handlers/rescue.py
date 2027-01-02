"""``rescue-omitted``: put back the primary provider's text a page lost (#236).

``rescue-omitted-block`` is emitted for a page where the block-level fusion
dropped a primary (Docling) block (``dropped-docling-*`` in the page's fusion
stats), and, since core 0.3.24 (#887), for a page routed to the secondary
provider that had blocks only the primary extracted (``unilateral-docling``):
the differ runs with ``min_len=0`` and never drops those, but the route loses
them. The method ports Dr.DocBench's ``rescue_omitted`` (tree_differ_v2.py of
the drbench-2026-snapshot tag): a primary text block that reads as legitimate
text is kept even when the fusion would discard it.

The manifest is not the fusion's output. It is the primary provider's
extraction, except for the pages the deterministic router took from the
secondary provider (``fusion.apply_page_routes``). So, per page:

- a page that kept the primary extraction already carries every block the
  fusion dropped, and the obligation is satisfied as it is;
- a page taken from the secondary provider lost every primary block the
  secondary did not extract. The secondary-extraction artifact keeps the
  primary elements it replaced (``replaced_primary_pages``); each legitimate
  text block that no element of the page pairs with, and whose text the page
  does not already carry, is inserted after the element paired with the
  primary block before it;
- a page the text fusion rewrote (``dual-provider-fusion``) no longer has the
  primary blocks anywhere, so the method fails and the obligation goes to
  human review.

The comparison that decides which primary blocks the page lost is the
Toolbox's ``document.fusion.compare@1`` since #1130 (C-05, ``D-F2-3``):
``operation="rescue_omitted"`` receives the page as the manifest carries it and
the primary blocks the routed extraction replaced, and answers the insertions
with their anchors. The Core keeps every mutation it owns -- the manifest
record validation, the generated ids, ``rescued_by``, reconstruction of
hierarchy links among selected rescued elements on the same page, the splice,
the renumbering and the derived needs -- and applies all the insertions of the
operation at once, after the whole answer was verified. The method
restores the primary provider's own content and applies no preference between
the providers, so unlike ``skeleton-order`` it does not require the calibrated
docling + mineru pair.

The restored blocks arrive after the processing needs were derived, so the
method derives theirs (#594) and adds them as ordinary obligations; the
executor selects what a handler adds and replans for it.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger
from pydantic import ValidationError

from acessilia_core.config import CoreConfig, ToolboxConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import t
from acessilia_core.manifest.builder import (
    _append_processing_needs,
    _derive_processing_needs,
    inspect_document_needs,
)
from acessilia_core.manifest.detectors import normalize_unicode_mode
from acessilia_core.manifest.models import (
    ManifestElement,
    Obligation,
    Observation,
    ProcessingManifest,
)
from acessilia_core.manifest.toolbox_unicode_repair import (
    detect_document_evidence_result,
)
from acessilia_core.pipeline.fusion_compare_answers import RescueInsertion, RescuePage
from acessilia_core.pipeline.fusion_compare_evidence import (
    compare_telemetry,
    failure_result,
    record_compare_decision,
)
from acessilia_core.pipeline.fusion_compare_wire import (
    MAX_ELEMENT_ID_LENGTH,
    PageInput,
    element_payload,
    manifest_page_size,
    page_input,
)
from acessilia_core.pipeline.handlers.common import (
    _missing_obligation,
    _page_elements,
    _page_target_ids,
    _target_elements,
    write_atomic_artifact,
)
from acessilia_core.pipeline.handlers.messages import (
    MSG_RESCUE_FUSED_PAGES,
    MSG_RESCUE_PRIMARY_KEPT,
    MSG_RESCUE_PRIMARY_UNREADABLE,
    MSG_RESCUE_REPLACED_UNKNOWN,
    MSG_RESCUE_RESTORED,
    MSG_RESCUE_ROUTED_COMPLETE,
)
from acessilia_core.pipeline.secondary import (
    _load_secondary_extraction,
    _SecondaryExtraction,
)
from acessilia_core.pipeline.toolbox_fusion_compare import (
    CompareOutcome,
    compare_context,
    compare_operation,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid

#: Element types whose text the method rescues. Tables, formulas and pictures
#: are what the router took the secondary page for; page headers and footers
#: are decoration.
_RESCUABLE_TYPES = frozenset(
    {"title", "heading", "paragraph", "list_item", "caption", "footnote"}
)

_RESCUED_ID_HASH_LENGTH = 16

#: A primary block inside one of these belongs to that structure, which the
#: secondary page carries in its own form.
_STRUCTURE_PARENTS = frozenset({"picture", "table", "group", "form"})

#: Least text a block needs for its presence in the page text to count.
_MIN_CONTAINED_TEXT = 8

#: v2.3 needs that a block has on its own. The others (reading order, verse,
#: line numbers, tail join) describe a whole page: derived over the restored
#: blocks alone they would judge a page made only of them. ``normalize-formula``
#: is observation only since #804, and a restored block is never a formula.
_ELEMENT_V23_KINDS = frozenset({"normalize-text", "repair-legacy-unicode"})

#: Base needs that depend on the document's heading sequence, which a restored
#: heading changes, rather than on one element.
_SEQUENCE_KINDS = frozenset({"repair-heading-hierarchy"})
_SEQUENCE_OBSERVATION_KINDS = frozenset({"heading-hierarchy-gap"})


def _fused_pages(manifest: ProcessingManifest, pages: list[int]) -> list[int]:
    return [
        page
        for page in pages
        if any(
            element.metadata.get("fusion_provider")
            for element in manifest.elements
            if element.page_number == page
        )
    ]


def _classify_rescue_pages(
    manifest: ProcessingManifest,
    pages: list[int],
    secondary: _SecondaryExtraction,
) -> tuple[list[int], list[int], MethodResult | None]:
    # Every page is classified before any is changed: a failed method must
    # leave the manifest as it found it, since the executor does not roll back
    # a failed attempt.
    routed = [page for page in pages if page in secondary.replaced_primary]
    unknown = [
        page
        for page in pages
        if page not in secondary.replaced_primary
        and any(
            element.metadata.get("provider") == secondary.provider
            for element in _page_elements(manifest, page)
        )
    ]
    if unknown:
        return (
            [],
            [],
            MethodResult(
                success=False,
                validated=False,
                message=t(MSG_RESCUE_REPLACED_UNKNOWN).format(
                    pages=_pages(unknown), provider=secondary.provider or "?"
                ),
            ),
        )
    kept = [page for page in pages if page not in routed]
    return routed, kept, None


def _format_rescue_summary(
    *, restored: dict[int, int], complete: list[int], kept: list[int]
) -> str:
    parts = []
    if restored:
        parts.append(
            t(MSG_RESCUE_RESTORED).format(
                count=sum(restored.values()), pages=_pages(restored)
            )
        )
    if complete:
        parts.append(t(MSG_RESCUE_ROUTED_COMPLETE).format(pages=_pages(complete)))
    if kept:
        parts.append(t(MSG_RESCUE_PRIMARY_KEPT).format(pages=_pages(kept)))
    return "; ".join(parts)


@dataclass(frozen=True)
class _RescuePlan:
    """What the method will do, once its preconditions hold."""

    secondary: _SecondaryExtraction
    routed: list[int]
    kept: list[int]


def _rescue_route(
    manifest: ProcessingManifest, obligation_id: str
) -> tuple[MethodResult | None, _RescuePlan | None]:
    """The pages to rescue and the extraction to compare against.

    ``routed`` is the pages the manifest took from the secondary provider -- the
    only ones that can have lost a primary block -- and ``kept`` the others,
    which already carry it. The first item is the method's failure, when a
    precondition rules the method out.
    """
    elements = _target_elements(manifest, obligation_id)
    pages = sorted({e.page_number for e in elements if e.page_number is not None})
    if not pages:
        return _missing_obligation(obligation_id), None
    fused = _fused_pages(manifest, pages)
    if fused:
        return (
            MethodResult(
                success=False,
                validated=False,
                message=t(MSG_RESCUE_FUSED_PAGES).format(pages=_pages(fused)),
            ),
            None,
        )
    secondary, problem = _load_secondary_extraction(manifest)
    if secondary is None:
        return MethodResult(success=False, validated=False, message=problem), None
    routed, kept, failure = _classify_rescue_pages(manifest, pages, secondary)
    if failure is not None:
        return failure, None
    return None, _RescuePlan(secondary, routed, kept)


def _handle_rescue_omitted_method(
    manifest: ProcessingManifest,
    obligation_id: str,
    *,
    config: CoreConfig,
    ports: RunPorts,
) -> MethodResult:
    """Restore missing primary blocks; unreadable evidence fails this critical obligation.

    The executor then records the failed attempt and replans the critical
    ``rescue-omitted-block`` obligation to its admissible terminal ``human-review``.
    """
    failure, plan = _rescue_route(manifest, obligation_id)
    if failure is not None:
        return failure
    assert plan is not None
    secondary, routed, kept = plan.secondary, plan.routed, plan.kept

    donors: dict[int, list[ManifestElement]] = {}
    diagnostics: list[dict[str, Any]] = []
    for page in routed:
        donors[page], page_diagnostics = _primary_elements(
            secondary.raw_replaced_primary.get(page, secondary.replaced_primary[page]), page
        )
        diagnostics.extend(page_diagnostics)
    if diagnostics:
        return _unreadable_primary_result(
            manifest,
            obligation_id,
            diagnostics,
            data_dir=config.paths.data_dir,
        )
    donor_identity_counts, primary_source_identities = _rescue_identity_evidence(
        manifest, secondary, routed
    )
    outcome, comparison_failure = _compare_routed_pages(
        manifest,
        obligation_id,
        secondary,
        routed,
        donors,
        config=config,
        ports=ports,
    )
    if comparison_failure is not None:
        return comparison_failure

    present = {element.id for element in manifest.elements}
    planned = _planned_rescues(
        manifest,
        routed,
        donors,
        {} if outcome is None else _insertions(outcome.pages),
        present,
        donor_identity_counts=donor_identity_counts,
        primary_source_identities=primary_source_identities,
    )
    candidate, restored, complete = _stage_rescues(
        manifest, routed, planned, present, config=config
    )
    artifact = None
    if outcome is not None:
        artifact = compare_telemetry(
            candidate,
            obligation_id,
            outcome,
            detail={
                "insertions": dict(sorted(restored.items())),
                "pages_without_content": sorted(complete),
                "primary_kept_pages": sorted(kept),
            },
            data_dir=config.paths.data_dir,
        )

    result = MethodResult(
        success=True,
        validated=True,
        message=_format_rescue_summary(
            restored=restored, complete=complete, kept=kept
        ),
        artifacts=[] if artifact is None else [artifact],
    )
    if restored:
        _commit_rescues(manifest, candidate)
    if outcome is not None:
        record_compare_decision(
            manifest,
            outcome,
            applied="adopted",
            reason="restored" if restored else "confirmed",
            ports=ports,
        )
    return result


def _stage_rescues(
    manifest: ProcessingManifest,
    routed: Sequence[int],
    planned: Mapping[int, dict[int, list[ManifestElement]]],
    present: set[str],
    *,
    config: CoreConfig,
) -> tuple[ProcessingManifest, dict[int, int], list[int]]:
    """Prepare the post-rescue state before any decision is recorded."""
    if not planned:
        return manifest, {}, list(routed)
    candidate = manifest.model_copy(update={
        "elements": [element.model_copy() for element in manifest.elements],
        "pages": [page.model_copy() for page in manifest.pages],
        "observations": list(manifest.observations),
        # Derivation appends new obligations. Existing ones stay live,
        # including the obligation held by the executor during this call.
        "obligations": list(manifest.obligations),
        "summary": manifest.summary.model_copy(),
    })
    restored, complete = _splice_rescues(candidate, routed, planned)
    if restored:
        _derive_restored_needs(candidate, present, config=config)
    return candidate, restored, complete


def _commit_rescues(manifest: ProcessingManifest, candidate: ProcessingManifest) -> None:
    """Publish the staged insertions after writing evidence."""
    existing = {element.id: element for element in manifest.elements}
    elements = []
    for staged in candidate.elements:
        element = existing.get(staged.id, staged)
        element.reading_order = staged.reading_order
        elements.append(element)
    manifest.elements = elements
    for page, staged_page in zip(manifest.pages, candidate.pages, strict=True):
        page.element_ids = staged_page.element_ids
    manifest.observations[:] = candidate.observations
    manifest.obligations[:] = candidate.obligations
    manifest.summary.element_count = candidate.summary.element_count
    manifest.summary.element_types = candidate.summary.element_types
    manifest.summary.observation_count = candidate.summary.observation_count
    manifest.summary.obligation_count = candidate.summary.obligation_count


def _rescue_identity_evidence(
    manifest: ProcessingManifest,
    secondary: _SecondaryExtraction,
    routed: Sequence[int],
) -> tuple[dict[int, Counter[str]], dict[str, set[tuple[int, str]]]]:
    """Prepare donor counts and primary source identities for routed pages."""
    donor_identity_counts = {
        page: Counter(
            row["id"]
            for row in secondary.replaced_primary[page]
            if isinstance(row.get("id"), str)
        )
        for page in routed
    }
    primary_provider = str(
        (manifest.extractor.configuration or {}).get("toolbox_provider") or ""
    )
    primary_source_identities = _primary_source_identity_index(
        secondary.replaced_primary,
        manifest.elements,
        primary_provider=primary_provider,
    )
    return donor_identity_counts, primary_source_identities


def _compare_routed_pages(
    manifest: ProcessingManifest,
    obligation_id: str,
    secondary: _SecondaryExtraction,
    routed: Sequence[int],
    donors: Mapping[int, list[ManifestElement]],
    *,
    config: CoreConfig,
    ports: RunPorts,
) -> tuple[CompareOutcome | None, MethodResult | None]:
    """Compare routed pages and translate capability failure to method failure."""
    if not routed:
        return None, None
    outcome = compare_operation(
        _rescue_page_inputs(manifest, secondary, routed, donors),
        operation="rescue_omitted",
        context=compare_context(
            manifest,
            primary_provider=secondary.provider,
            secondary_provider=str(
                (manifest.extractor.configuration or {}).get("toolbox_provider") or ""
            ),
        ),
        toolbox=config.toolbox,
        ports=ports,
        target_id=obligation_id,
        target_ids=_page_target_ids(manifest, routed),
    )
    if outcome.failure is not None:
        return None, failure_result(
            manifest,
            obligation_id,
            outcome,
            ports=ports,
            data_dir=config.paths.data_dir,
        )
    return outcome, None


def _rescue_page_inputs(
    manifest: ProcessingManifest,
    secondary: _SecondaryExtraction,
    routed: Sequence[int],
    donors: Mapping[int, list[ManifestElement]],
) -> list[PageInput]:
    """One request page per routed page, after the docling + mineru guard.

    The page as the manifest carries it is the primary side and the primary
    rows the routed extraction replaced are the secondary one: the recovery
    direction is the opposite of the other operations', and sending the
    ordinary secondary extraction here would invert it.
    """
    return [
        page_input(
            page,
            primary=[
                element_payload(element, page_number=page)
                for element in _page_elements(manifest, page)
            ],
            secondary=[
                element_payload(element, page_number=page) for element in donors[page]
            ],
            primary_size=manifest_page_size(manifest, page),
            secondary_size=manifest_page_size(manifest, page),
        )
        for page in routed
    ]


def _splice_rescues(
    manifest: ProcessingManifest,
    routed: Sequence[int],
    planned: Mapping[int, dict[int, list[ManifestElement]]],
) -> tuple[dict[int, int], list[int]]:
    """Splice every page's planned insertions; the pages that needed none."""
    restored: dict[int, int] = {}
    complete: list[int] = []
    for page in routed:
        page_inserts = planned.get(page) or {}
        count = (
            _splice_rescued_elements(
                manifest, _page_elements(manifest, page), page_inserts
            )
            if page_inserts
            else 0
        )
        if count:
            restored[page] = count
        else:
            complete.append(page)
    return restored, complete


def _derive_restored_needs(
    manifest: ProcessingManifest, present: set[str], *, config: CoreConfig
) -> None:
    """Renumber the restored blocks into the manifest and derive their needs."""
    pages = {
        element.page_number
        for element in _restored(manifest, present)
        if element.page_number is not None
    }
    _renumber(manifest, pages)
    restored_elements = _restored(manifest, present)
    unicode_repair_evidence = None
    overflow_observations: tuple[Observation, ...] = ()
    if normalize_unicode_mode(config.document.legacy_unicode_repair) != "off":
        detection = detect_document_evidence_result(
            restored_elements,
            language=manifest.language or "pt-BR",
            toolbox=config.toolbox,
        )
        unicode_repair_evidence = detection.evidence
        overflow_observations = detection.observations
    _add_restored_needs(
        manifest,
        restored_elements,
        legacy_unicode_repair=config.document.legacy_unicode_repair,
        unicode_repair_evidence=unicode_repair_evidence,
        extra_observations=overflow_observations,
        toolbox=config.toolbox,
    )


def _restored(
    manifest: ProcessingManifest, present: set[str]
) -> list[ManifestElement]:
    """The elements the splice added, in manifest order."""
    return [element for element in manifest.elements if element.id not in present]


def _insertions(answers: Sequence[RescuePage]) -> dict[int, tuple[RescueInsertion, ...]]:
    """The capability's insertions by page."""
    return {answer.page_number: answer.insertions for answer in answers}


def _planned_rescues(
    manifest: ProcessingManifest,
    routed: Sequence[int],
    donors: Mapping[int, list[ManifestElement]],
    answers: Mapping[int, tuple[RescueInsertion, ...]],
    present: set[str],
    *,
    donor_identity_counts: Mapping[int, Mapping[str, int]] | None = None,
    primary_source_identities: Mapping[str, set[tuple[int, str]]] | None = None,
) -> dict[int, dict[int, list[ManifestElement]]]:
    """Each page's insertions by anchor index, with the ids the Core generates.

    Nothing is mutated here: the answer is resolved against the page the Core
    will splice into, and the ids are chosen in page order against a set that
    grows with them, exactly as the per-page splice did, so the result does not
    depend on how the capability batched its pages. An answer that names a page
    or an anchor this manifest no longer has is refused instead of applied.
    """
    existing = set(present)
    provider = str((manifest.extractor.configuration or {}).get("toolbox_provider") or "")
    planned: dict[int, dict[int, list[ManifestElement]]] = {}
    selected: dict[int, list[tuple[ManifestElement, ManifestElement]]] = {}
    for page in routed:
        current = _page_elements(manifest, page)
        index_by_id = {element.id: index for index, element in enumerate(current)}
        inserts: dict[int, list[ManifestElement]] = {}
        for insertion in answers.get(page, ()):
            anchor = (
                -1
                if insertion.after_primary_id is None
                else index_by_id.get(insertion.after_primary_id, -2)
            )
            if anchor == -2:
                raise ToolboxProviderOutputInvalid(
                    "The Toolbox fusion compare capability answered an anchor that is "
                    f"no longer on page {page}"
                )
            donor = donors[page][insertion.secondary_source_index]
            rescued = _build_rescued_element(
                donor, page=page, existing_ids=existing, provider=provider
            )
            inserts.setdefault(anchor, []).append(rescued)
            selected.setdefault(page, []).append((donor, rescued))
        if inserts:
            planned[page] = inserts
    _rebuild_rescued_hierarchy(
        donors, selected, donor_identity_counts, primary_source_identities
    )
    return planned


def _primary_source_identity_index(
    replaced_primary: Mapping[int, Sequence[dict[str, Any]]],
    retained_elements: Sequence[ManifestElement] = (),
    *,
    primary_provider: str = "",
) -> dict[str, set[tuple[int, str]]]:
    """Index primary source refs from replaced donors and retained pages.

    The extraction artifact identifies every replaced page and stores its
    original primary rows. Page routing replaces only those pages, so a page
    outside that set remains from the primary extraction. Elements there may
    omit ``metadata.provider``; an explicit non-primary provider or fusion
    marker prevents them from supplying primary identity evidence.
    """
    identities: dict[str, set[tuple[int, str]]] = {}
    for page, rows in replaced_primary.items():
        for row in rows:
            source_ref = row.get("source_ref")
            donor_id = row.get("id")
            if isinstance(source_ref, str) and isinstance(donor_id, str):
                identities.setdefault(source_ref, set()).add((page, donor_id))
    if primary_provider:
        for element in retained_elements:
            element_page = element.page_number
            provider = element.metadata.get("provider")
            if (
                element_page is None
                or element_page in replaced_primary
                or (provider is not None and provider != primary_provider)
                or element.metadata.get("fusion_provider")
                or element.source_ref is None
            ):
                continue
            identities.setdefault(element.source_ref, set()).add(
                (element_page, element.id)
            )
    return identities


def _rebuild_rescued_hierarchy(
    donors: Mapping[int, list[ManifestElement]],
    selected: Mapping[int, Sequence[tuple[ManifestElement, ManifestElement]]],
    donor_identity_counts: Mapping[int, Mapping[str, int]] | None = None,
    primary_source_identities: Mapping[str, set[tuple[int, str]]] | None = None,
) -> None:
    """Restore parent links among donors selected in each rescue page batch.

    Edges are considered in donor reading order. A candidate edge is accepted
    only when its parent is selected on the same page and following already
    accepted edges from that parent cannot reach the child.
    """
    for page, selected_pairs in selected.items():
        donor_counts = (
            donor_identity_counts.get(page, {})
            if donor_identity_counts is not None
            else Counter(donor.id for donor in donors.get(page, []))
        )
        selected_by_id = {
            donor.id: rescued
            for donor, rescued in selected_pairs
            if donor_counts[donor.id] == 1
        }
        accepted_parent: dict[str, str] = {}
        for donor, child in sorted(
            selected_pairs,
            key=lambda item: (item[0].reading_order, item[0].id),
        ):
            donor_id = donor.id
            parent_id = donor.parent_id
            parent = _selected_rescued_parent(
                donor,
                child,
                page,
                donor_counts,
                selected_by_id,
                primary_source_identities,
            )
            if parent is None or parent_id is None:
                continue
            if _rescued_parent_creates_cycle(donor_id, parent_id, accepted_parent):
                continue
            _set_rescued_parent_link(child, parent, donor.parent_ref)
            accepted_parent[donor_id] = parent_id


def _selected_rescued_parent(
    donor: ManifestElement,
    child: ManifestElement,
    page: int,
    donor_counts: Mapping[str, int],
    selected_by_id: Mapping[str, ManifestElement],
    primary_source_identities: Mapping[str, set[tuple[int, str]]] | None,
) -> ManifestElement | None:
    """Resolve a selected, unique, same-page parent when its reference agrees."""
    if donor_counts[donor.id] != 1:
        return None
    parent_id = donor.parent_id
    if parent_id is None or donor_counts.get(parent_id, 0) != 1:
        return None
    parent = selected_by_id.get(parent_id)
    if parent is None or parent.id == child.id:
        return None
    if _parent_ref_conflicts(
        donor.parent_ref,
        (page, parent_id),
        primary_source_identities,
    ):
        return None
    return parent


def _parent_ref_conflicts(
    parent_ref: str | None,
    candidate_identity: tuple[int, str],
    primary_source_identities: Mapping[str, set[tuple[int, str]]] | None,
) -> bool:
    """Whether an explicit parent reference identifies another primary row."""
    if parent_ref is None or primary_source_identities is None:
        return False
    return any(
        identity != candidate_identity
        for identity in primary_source_identities.get(parent_ref, set())
    )


def _set_rescued_parent_link(
    child: ManifestElement,
    parent: ManifestElement,
    parent_ref: str | None,
) -> None:
    """Apply a parent edge and retain any legacy reference as metadata."""
    child.parent_id = parent.id
    child.parent_ref = parent_ref
    if (
        child.parent_ref is not None
        and parent.source_ref is not None
        and child.parent_ref != parent.source_ref
    ):
        child.metadata.setdefault("original_parent_ref", child.parent_ref)
        child.parent_ref = parent.source_ref


def _rescued_parent_creates_cycle(
    child_id: str, parent_id: str, accepted_parent: Mapping[str, str]
) -> bool:
    """Whether adding this parent edge reaches the child through accepted edges."""
    cursor: str | None = parent_id
    visited: set[str] = set()
    while cursor is not None and cursor not in visited:
        if cursor == child_id:
            return True
        visited.add(cursor)
        cursor = accepted_parent.get(cursor)
    return False


def _add_restored_needs(
    manifest: ProcessingManifest,
    restored: list[ManifestElement],
    *,
    legacy_unicode_repair: str,
    unicode_repair_evidence: dict[str, Any] | None = None,
    extra_observations: Sequence[Observation] = (),
    toolbox: ToolboxConfig | None = None,
) -> None:
    """Add the processing needs of the restored blocks to the manifest.

    The base needs are derived over the whole document, because a restored
    heading can open a gap in the heading sequence; of those, only the ones
    targeting a restored block or depending on the heading sequence are kept,
    so an obligation an enrichment stage removed on purpose does not come
    back. The v2.3 needs are derived over the restored blocks alone, and only
    the kinds a block has on its own are kept (``_ELEMENT_V23_KINDS``).
    ``_append_processing_needs`` skips any obligation whose id or kind and
    targets the manifest already has, so a live obligation and its attempts
    are never replaced.
    """
    ids = {element.id for element in restored}

    def targets_restored(item: Observation | Obligation) -> bool:
        return bool(set(item.target_ids) & ids)

    base_observations, base_obligations = _derive_processing_needs(
        manifest.elements, toolbox=toolbox
    )
    observations = [
        item for item in base_observations
        if targets_restored(item) or item.kind in _SEQUENCE_OBSERVATION_KINDS
    ]
    obligations = [
        item for item in base_obligations
        if targets_restored(item) or item.kind in _SEQUENCE_KINDS
    ]
    v23_observations, v23_obligations = inspect_document_needs(
        restored,
        page_sizes={
            page.page_number: (page.width, page.height) for page in manifest.pages
        },
        legacy_unicode_repair=legacy_unicode_repair,
        unicode_repair_evidence=unicode_repair_evidence,
    )
    observations += [
        item for item in v23_observations
        if item.kind.removesuffix("-detected") in _ELEMENT_V23_KINDS
    ]
    observations.extend(extra_observations)
    obligations += [item for item in v23_obligations if item.kind in _ELEMENT_V23_KINDS]
    _append_processing_needs(manifest, observations, obligations)


def _pages(pages: Any) -> str:
    return ", ".join(map(str, sorted(pages)))




def _unreadable_primary_result(
    manifest: ProcessingManifest,
    obligation_id: str,
    diagnostics: list[dict[str, Any]],
    *,
    data_dir: Path,
) -> MethodResult:
    """Build the localized failure and safe artifact for unreadable donor rows."""
    count = len(diagnostics)
    detail = {
        "count": count,
        "pages": sorted({item["page"] for item in diagnostics}),
        "invalid_rows": diagnostics,
    }
    content = json.dumps(
        {"detail": detail}, ensure_ascii=False, sort_keys=True
    ).encode("utf-8")
    scope = hashlib.sha256(
        json.dumps(
            [manifest.manifest_id, obligation_id, "rescue-omitted-unreadable"]
        ).encode()
    ).hexdigest()
    artifact = None
    try:
        artifact = write_atomic_artifact(
            content,
            category="rescue-omitted",
            scope=scope,
            kind="rescue-omitted-diagnostic",
            suffix="json",
            media_type="application/json",
            data_dir=data_dir,
            id_prefix="rescue-omitted-diagnostic",
        )
    except OSError:
        # The unreadable donor row remains the method's primary failure. A
        # diagnostic artifact is useful, but must not mask that result.
        logger.warning("Could not write rescue-omitted diagnostic artifact")
    return MethodResult(
        success=False,
        validated=False,
        message=t(MSG_RESCUE_PRIMARY_UNREADABLE).format(count=count),
        artifacts=[] if artifact is None else [artifact],
    )


def _primary_elements(
    rows: list[Any], page: int
) -> tuple[list[ManifestElement], list[dict[str, Any]]]:
    """The replaced primary rows as manifest elements, in reading order.

    Keep source indexes even when rows cannot be parsed; callers must reject the
    entire batch before asking the Toolbox or changing the manifest.
    """
    parsed = []
    diagnostics = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            diagnostics.append({"page": page, "index": index, "id": None,
                                "reason": "row is not an object"})
            continue
        try:
            row_page = row.get("page_number", page)
            if row_page is None:
                row_page = page
            element = ManifestElement.model_validate(
                {**row, "page_number": row_page}
            )
        except ValidationError as exc:
            diagnostics.append({
                "page": page, "index": index, "id": _diagnostic_element_id(row.get("id")),
                "reason": ", ".join(sorted({item.get("type", "invalid") for item in exc.errors()})),
            })
            continue
        parsed.append(element)
    parsed.sort(key=lambda element: element.reading_order)
    return parsed, diagnostics


def _diagnostic_element_id(value: Any) -> str | None:
    """Accept only bounded IDs composed of the manifest's ordinary ID characters."""
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        return None
    if not all(character.isalnum() or character in "-_.:" for character in value):
        return None
    return value


def _build_rescued_element(
    element: ManifestElement,
    *,
    page: int,
    existing_ids: set[str],
    provider: str,
) -> ManifestElement:
    rescued = element.model_copy(deep=True)
    prefix = f"element-rescued-p{page}-"
    id_base = f"{prefix}{element.id}"
    if len(id_base) > MAX_ELEMENT_ID_LENGTH:
        digest = hashlib.sha256(element.id.encode("utf-8")).hexdigest()[:_RESCUED_ID_HASH_LENGTH]
        readable_length = MAX_ELEMENT_ID_LENGTH - len(prefix) - len(digest) - 1
        id_base = f"{prefix}{element.id[:readable_length]}-{digest}"
    rescued.id = _unique_bounded_rescued_id(id_base, existing_ids)
    rescued.parent_id = None
    rescued.parent_ref = None
    rescued.metadata = {
        **rescued.metadata,
        "provider": provider or rescued.metadata.get("provider"),
        "rescued_by": "rescue-omitted",
    }
    return rescued


def _unique_bounded_rescued_id(base: str, known: set[str]) -> str:
    """Choose a unique generated ID without exceeding the comparison limit."""
    candidate = base
    suffix = 2
    while candidate in known:
        suffix_text = f"-{suffix}"
        candidate = f"{base[:MAX_ELEMENT_ID_LENGTH - len(suffix_text)]}{suffix_text}"
        suffix += 1
    known.add(candidate)
    return candidate


def _splice_rescued_elements(
    manifest: ProcessingManifest,
    current: list[ManifestElement],
    inserts: dict[int, list[ManifestElement]],
) -> int:
    before = {current[0].id: inserts.pop(-1)} if -1 in inserts else {}
    after = {current[index].id: rescued for index, rescued in inserts.items()}
    ordered: list[ManifestElement] = []
    for element in sorted(manifest.elements, key=lambda item: item.reading_order):
        ordered.extend(before.get(element.id, []))
        ordered.append(element)
        ordered.extend(after.get(element.id, []))
    added = len(ordered) - len(manifest.elements)
    manifest.elements = ordered
    return added


def _renumber(manifest: ProcessingManifest, pages: set[int]) -> None:
    """Number the reading order 1..n again and refresh the touched pages."""
    for order, element in enumerate(manifest.elements, start=1):
        element.reading_order = order
    for page in manifest.pages:
        if page.page_number in pages:
            page.element_ids = [
                element.id
                for element in manifest.elements
                if element.page_number == page.page_number
            ]
    manifest.summary.element_count = len(manifest.elements)
    types: dict[str, int] = {}
    for element in manifest.elements:
        types[element.type] = types.get(element.type, 0) + 1
    manifest.summary.element_types = types


