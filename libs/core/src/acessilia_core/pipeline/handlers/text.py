"""Deterministic handlers that repair text in place.

Unicode and negation-overlay repair, normalization, line numbers, verse
chunking, tail joins and the heading hierarchy. Normalization delegates to the
remote handler. Since #1119 (C-04, ``D-F2-1`` Option A) the structural repairs
are computed by the Toolbox's ``document.structure.repair@1`` capability
(:mod:`acessilia_core.manifest.toolbox_structure_repair`); these handlers keep
every workflow decision and manifest mutation, and have no local ``docstruct``
fallback. The repetition guard
(``rep-guard``) was retired in Core 0.3.39 (#986): without the reference
texts the fusion's guard uses, it failed the job or cut legitimate repetition.
Moved from the PDDL orchestrator (#402, phase 3,
step 6); ``handlers/registry.py``'s ``METHOD_HANDLERS`` registers them.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from copy import deepcopy
from dataclasses import dataclass

from acessilia_core.config import CoreConfig
from acessilia_core.execution.models import MethodResult
from acessilia_core.i18n import n, t
from acessilia_core.manifest.derived import content_revision, invalidate_derived_results
from acessilia_core.manifest.detectors.layout import BlockInput, wire_page_numbers
from acessilia_core.manifest.models import (
    ManifestElement,
    PageDescriptor,
    ProcessingManifest,
)
from acessilia_core.manifest.toolbox_structure_repair import (
    HeadingInput,
    PageBlocksInput,
    TailJoinPagePlan,
    VerseSplitResult,
    call_operation,
    chunk_verse,
    extract_line_numbers,
    join_tail,
    repair_headings,
)
from acessilia_core.pipeline.elements import _element_bbox
from acessilia_core.pipeline.handlers.common import (
    _missing_obligation,
    _target_elements,
)
from acessilia_core.pipeline.handlers.messages import (
    MSG_BLOCK_COUNT,
    MSG_HEADING_NONE,
    MSG_HEADING_REPAIRED,
    MSG_LINE_NUMBERS_EXTRACTED,
    MSG_LINE_NUMBERS_NONE,
    MSG_TAILJOIN_JOINED,
    MSG_TAILJOIN_MISMATCH,
    MSG_TAILJOIN_NONE,
    MSG_VERSE_NONE,
    MSG_VERSE_SPLIT,
)
from acessilia_core.pipeline.handlers.structure import (
    joined_provenance,
    remap_references,
    replace_elements,
    split_provenance,
    unique_element_id,
)
from acessilia_core.pipeline.handlers.text_normalization import _handle_norm_fix_method
from acessilia_core.pipeline.handlers.unicode_repair import (
    _handle_unicode_repair_method,
)

__all__ = [
    "_handle_chunk_verse_method",
    "_handle_deterministic_heading_repair_method",
    "_handle_extract_line_numbers_method",
    "_handle_norm_fix_method",
    "_handle_tailjoin_method",
    "_handle_unicode_repair_method",
]


#: Element type -> fusion block role, mirroring the
#: ``docstruct.fusion.noise.element_role`` the Toolbox's own block adapter
#: applies (a manifest records page furniture in its element type, not in the
#: metadata, and a ``metadata["role"]`` that is set wins).
_DECOR_ROLES = {"page_header": "header", "page_footer": "footer"}


def _element_role(element: ManifestElement) -> str | None:
    role = element.metadata.get("role")
    if role:
        return str(role)
    return _DECOR_ROLES.get(element.type)


def _block_input(element: ManifestElement, manifest: ProcessingManifest) -> BlockInput:
    """One manifest element as the capability's ``BlockItem`` values.

    ``bbox`` is the element's page box normalized to page fractions by
    :func:`acessilia_core.pipeline.elements._element_bbox`, the convention every
    structural algorithm in ``document.structure.repair@1`` reads.
    """
    return BlockInput(
        id=element.id,
        type=element.type,
        role=_element_role(element),
        text=element.text or "",
        bbox=_element_bbox(element, manifest),
    )


def _handle_extract_line_numbers_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Pull marginal verse line numbers out of the target blocks.

    The detection and the extraction are ``document.structure.repair@1``'s
    ``extract_line_numbers`` operation (#1119, C-04): one bounded call over the
    obligation's targets, applied here. A capability that refuses or is
    unavailable leaves the blocks untouched and reports the method's existing
    no-change result -- never a local computation.

    The numbers leave the element text and stay in ``metadata["line_numbers"]``,
    where the structured payload exposes them; every target keeps its id and
    provenance, so obligations and observations that point at it stay valid.
    """
    elements = _target_elements(manifest, obligation_id)
    if not elements:
        return _missing_obligation(obligation_id)

    blocks = tuple(_block_input(element, manifest) for element in elements)
    results = call_operation(
        lambda: extract_line_numbers(blocks, toolbox=config.toolbox)
    )
    if results is None:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_LINE_NUMBERS_NONE),
        )

    by_id = {element.id: element for element in elements}
    extracted = 0
    changed = 0
    for result in results:
        element = by_id.get(result.id)
        if element is None or not result.changed or not result.line_numbers:
            continue
        before = content_revision(element)
        element.text = result.text
        element.metadata["line_numbers"] = list(result.line_numbers)
        element.metadata["verse_nums"] = True
        invalidate_derived_results(element, before=before)
        extracted += len(result.line_numbers)
        changed += 1

    if not extracted:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_LINE_NUMBERS_NONE),
        )
    return MethodResult(
        success=True,
        validated=True,
        message=n(*MSG_LINE_NUMBERS_EXTRACTED, extracted).format(
            count=extracted,
            blocks=n(*MSG_BLOCK_COUNT, changed).format(count=changed),
        ),
    )


def _split_verse_element(
    element: ManifestElement,
    known_ids: set[str],
    split: VerseSplitResult | None,
    pages: Sequence[PageDescriptor],
) -> list[ManifestElement] | None:
    """``element`` as one manifest element per verse chunk, or ``None``.

    ``split`` is what ``document.structure.repair@1``'s ``chunk_verse``
    operation answered for the block: its chunks and the box of each (#1119,
    C-04; #1305). The id the first chunk keeps, the suffixed ids,
    ``split_from`` and ``verse`` stay here: they are a manifest mutation, not
    a document algorithm.

    The first chunk keeps the source id, so obligations and observations that
    point at the element keep working; the other chunks get suffixed ids and
    carry ``split_from``, ``verse`` and their position in the split.
    """
    if split is None or len(split.chunks) <= 1:
        return None

    chunks = split.chunks
    provenance = split_provenance(element, split.boxes, pages)
    count = len(chunks)
    parts: list[ManifestElement] = []
    for index, chunk in enumerate(chunks):
        metadata = deepcopy(element.metadata)
        metadata.update({"verse": True, "chunk_index": index, "chunk_count": count})
        source_provenance = provenance[index] if index < len(provenance) else []
        if index == 0:
            before = content_revision(element)
            element.text = chunk
            element.metadata = metadata
            element.provenance = source_provenance
            invalidate_derived_results(element, before=before)
            parts.append(element)
            continue
        metadata["split_from"] = element.id
        part = element.model_copy(
            deep=True,
            update={
                "id": unique_element_id(f"{element.id}-verse-{index}", known_ids),
                "text": chunk,
                "provenance": source_provenance,
                "metadata": metadata,
            },
        )
        invalidate_derived_results(part)
        parts.append(part)
    return parts


def _handle_chunk_verse_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Split verse/record blocks into chunks the evaluator can re-group.

    ``document.structure.repair@1``'s ``chunk_verse`` operation detects the
    verse lines and splits the blocks (#1119, C-04); this handler applies the
    split to the manifest, which is the part the capability never does.

    The chunks replace the target in the manifest instead of only being counted:
    the first keeps the source id and the others become new elements, so the
    payload and the reading order show the split.
    """
    elements = _target_elements(manifest, obligation_id)
    if not elements:
        return _missing_obligation(obligation_id)

    blocks = tuple(_block_input(element, manifest) for element in elements)
    splits = call_operation(lambda: chunk_verse(blocks, toolbox=config.toolbox))
    if splits is None:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_VERSE_NONE),
        )
    by_id = {split.id: split for split in splits}

    known_ids = {element.id for element in manifest.elements}
    replacements: dict[str, list[ManifestElement]] = {}
    expansion: dict[str, list[str]] = {}
    split_blocks = 0
    chunks = 0
    for element in elements:
        parts = _split_verse_element(element, known_ids, by_id.get(element.id), manifest.pages)
        if parts is None:
            continue
        replacements[element.id] = parts
        expansion[element.id] = [part.id for part in parts]
        split_blocks += 1
        chunks += len(parts)

    if not split_blocks:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_VERSE_NONE),
        )
    replace_elements(manifest, replacements)
    remap_references(manifest, expansion)
    return MethodResult(
        success=True,
        validated=True,
        message=n(*MSG_VERSE_SPLIT, chunks).format(
            count=chunks,
            blocks=n(*MSG_BLOCK_COUNT, split_blocks).format(count=split_blocks),
        ),
    )


#: Element types the tail join leaves out, matching what the builder sends it.
_TAILJOIN_EXCLUDED_TYPES = frozenset({"formula", "table", "picture"})


@dataclass(frozen=True)
class _TailJoinPlan:
    survivor: ManifestElement
    joined_text: str
    removed: list[ManifestElement]
    before_count: int
    after_count: int


def _page_tailjoin_input(
    manifest: ProcessingManifest,
    page_number: int | None,
    *,
    wire_page_number: int,
) -> tuple[PageBlocksInput | None, dict[str, ManifestElement]]:
    """One page's ``join_tail`` request group and the elements it names.

    The join runs over the whole page, not only over the obligation targets: the
    primitive needs the block before the tail to recognize it, so the request
    carries every one of the page's text blocks, and ``target_ids`` declares
    exactly that whole group as the scope the plan may touch (RV-03).

    Why the whole page and not the obligation targets: the capability's refusal
    for a plan outside ``target_ids`` reports neither the survivor nor the
    removed ids, and the method's user-facing message names both, so narrowing
    the scope here would replace an existing message with a generic failure.
    The obligation-target rule is therefore applied by the caller that owns
    adoption, in :func:`_plan_page_tailjoin`, with the same result and the same
    message as before #1119. Residual risk: the capability's atomic validation
    is exercised at the consumer seam (``test_structure_repair_consumer``), not
    on this production request, so the two guards cannot fail independently.
    """
    page_elements = sorted(
        (
            element
            for element in manifest.elements
            if element.page_number == page_number
            and element.text
            and element.type not in _TAILJOIN_EXCLUDED_TYPES
        ),
        key=lambda element: element.reading_order,
    )
    by_id = {element.id: element for element in page_elements}
    if len(page_elements) < 2:
        return None, by_id
    return (
        PageBlocksInput(
            page_number=wire_page_number,
            target_ids=tuple(element.id for element in page_elements),
            blocks=tuple(_block_input(element, manifest) for element in page_elements),
        ),
        by_id,
    )


def _plan_page_tailjoin(
    plan: TailJoinPagePlan,
    by_id: dict[str, ManifestElement],
    *,
    target_ids: set[str],
) -> tuple[_TailJoinPlan | None, MethodResult | None]:
    """Apply the obligation-target rule to one page's capability plan.

    A plan naming an element the page no longer has is stale and is dropped; a
    plan whose survivor or removed ids fall outside the obligation's targets is
    the mismatch this method has always reported, with the same message and no
    partial change.
    """
    if not plan.changed or plan.survivor_id is None or plan.joined_text is None:
        return None, None
    survivor = by_id.get(plan.survivor_id)
    removed = [
        by_id[element_id] for element_id in plan.removed_ids if element_id in by_id
    ]
    if survivor is None or len(removed) != len(plan.removed_ids):
        return None, None
    removed_ids = {element.id for element in removed}
    if survivor.id not in target_ids or not removed_ids <= target_ids:
        return None, MethodResult(
            success=False,
            validated=False,
            message=t(MSG_TAILJOIN_MISMATCH).format(
                survivor=survivor.id, removed=sorted(removed_ids)
            ),
        )
    return (
        _TailJoinPlan(
            survivor=survivor,
            joined_text=plan.joined_text,
            removed=removed,
            before_count=plan.before_count,
            after_count=plan.after_count,
        ),
        None,
    )


def _apply_tailjoin_plans(
    manifest: ProcessingManifest, plans: list[_TailJoinPlan]
) -> None:
    replacements: dict[str, list[ManifestElement]] = {}
    dropped: dict[str, list[str]] = {}
    for plan in plans:
        tail = [plan.survivor, *plan.removed]
        provenance = joined_provenance(tail, plan.joined_text)
        before = content_revision(plan.survivor)
        plan.survivor.text = plan.joined_text
        plan.survivor.provenance = provenance
        invalidate_derived_results(plan.survivor, before=before)
        plan.survivor.metadata["tailjoined"] = True
        plan.survivor.metadata["tailjoin_sources"] = sorted(
            element.id for element in plan.removed
        )
        for element in plan.removed:
            replacements[element.id] = []
            dropped[element.id] = [plan.survivor.id]
    replace_elements(manifest, replacements)
    remap_references(manifest, dropped)


def _handle_tailjoin_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Join the trailing short blocks (header/footer/page number).

    ``document.structure.repair@1``'s ``join_tail`` operation plans the join per
    page, with its own tail mode, maximum short-block length and tail size, and
    the page-number position it derives from the blocks (#1119, C-04). This
    handler applies the plan.

    The join runs over the whole page, not only over the obligation targets: the
    primitive needs the block before the tail to recognize it. The joined text
    lands on the first tail element, the others leave the manifest and the
    payload, and every reference to a dropped id moves to the survivor.
    """
    elements = _target_elements(manifest, obligation_id)
    if not elements:
        return _missing_obligation(obligation_id)

    target_ids = {element.id for element in elements}
    page_numbers = list(dict.fromkeys(element.page_number for element in elements))
    wire_numbers = wire_page_numbers(page_numbers)

    inputs: list[PageBlocksInput] = []
    page_elements: dict[int, dict[str, ManifestElement]] = {}
    for page_number in page_numbers:
        request_page, by_id = _page_tailjoin_input(
            manifest, page_number, wire_page_number=wire_numbers[page_number]
        )
        page_elements[wire_numbers[page_number]] = by_id
        if request_page is not None:
            inputs.append(request_page)
    if not inputs:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_TAILJOIN_NONE),
        )

    capability_plans = call_operation(lambda: join_tail(inputs, toolbox=config.toolbox))
    if capability_plans is None:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_TAILJOIN_NONE),
        )

    plans: list[_TailJoinPlan] = []
    for capability_plan in capability_plans:
        page_plan, failure = _plan_page_tailjoin(
            capability_plan,
            page_elements.get(capability_plan.page_number, {}),
            target_ids=target_ids,
        )
        if failure is not None:
            return failure
        if page_plan is not None:
            plans.append(page_plan)

    if not plans:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_TAILJOIN_NONE),
        )
    # Every page is validated before anything changes, so a mismatch on a later
    # page never leaves an earlier one half-joined.
    _apply_tailjoin_plans(manifest, plans)
    before_count = sum(plan.before_count for plan in plans)
    after_count = sum(plan.after_count for plan in plans)
    return MethodResult(
        success=True,
        validated=True,
        message=n(*MSG_TAILJOIN_JOINED, after_count).format(
            before=before_count, after=after_count, pages=len(plans)
        ),
    )


def _handle_deterministic_heading_repair_method(
    manifest: ProcessingManifest, obligation_id: str, *, config: CoreConfig
) -> MethodResult:
    """Repair the full sequence, since fixing one heading can expose a later gap.

    ``document.structure.repair@1``'s ``repair_headings`` operation computes the
    repaired sequential levels and the title demotions after the first heading
    (#1119, C-04); this handler writes them onto the manifest, keeping the
    original type and level as metadata. A capability that refuses or is
    unavailable reports the method's existing no-change result.
    """
    obligation = next((o for o in manifest.obligations if o.id == obligation_id), None)
    if obligation is None:
        return _missing_obligation(obligation_id)

    targets = _target_elements(manifest, obligation_id)
    if not targets or any(
        element.type not in {"title", "heading"} for element in targets
    ):
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_HEADING_NONE),
        )
    headings = [
        element
        for element in sorted(manifest.elements, key=lambda item: item.reading_order)
        if element.type in {"title", "heading"}
    ]
    updates = call_operation(
        lambda: repair_headings(
            [
                HeadingInput(
                    id=element.id,
                    type=element.type,
                    hierarchy_level=element.hierarchy_level,
                )
                for element in headings
            ],
            toolbox=config.toolbox,
        )
    )
    if updates is None:
        return MethodResult(
            success=False,
            validated=False,
            message=t(MSG_HEADING_NONE),
        )
    by_id = {update.id: update for update in updates}

    repaired = 0
    for element in headings:
        update = by_id.get(element.id)
        if update is None:
            continue
        if update.demote_title_to_heading and element.type == "title":
            element.metadata["original_type"] = "title"
            element.type = "heading"
        if update.new_level != element.hierarchy_level:
            element.metadata["original_heading_level"] = element.hierarchy_level
            element.hierarchy_level = update.new_level
            element.metadata["heading_repaired"] = True
            repaired += 1
    manifest.summary.element_types = dict(
        Counter(element.type for element in manifest.elements)
    )
    return MethodResult(
        success=True,
        validated=True,
        message=n(*MSG_HEADING_REPAIRED, repaired).format(count=repaired),
    )
