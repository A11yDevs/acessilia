"""The picture enrichment stage: describe each picture with the vision model.

Runs inside the plan, as the ``picture-description`` method of the
document's ``describe-images`` obligation (#640, M1). It chooses the pictures
to describe, asks the vision model with bounded concurrency, folds each
description into the manifest or records why a picture was left
undescribed, and retries the failures a second try may fix.

What derives from the media inspection stays before planning, with the
bootstrap (``_prepare_pictures``): the injected full-page picture and the
first text-ownership annotation, so the plan's obligations include the
injected picture's.

Moved from the PDDL orchestrator (#402, phase 3, step 6): the code verbatim,
with the docstring of ``_inject_full_page_picture`` translated from Portuguese.

The agents it asks (the vision or the data agent) live in the core, in
``acessilia_core.agents`` (ADR-0016, step 2).
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from pathlib import Path
from typing import Any, Literal

from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.vision_agent import VisionAgent
from acessilia_core.blocking import run_blocking
from acessilia_core.config import ModelConfig, ToolboxConfig, VisionConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_PDDL_IMAGES_ENRICHED,
    LOG_VISION_ELEMENT_DESCRIPTION,
)
from acessilia_core.i18n.stage_messages import STAGE_DESCRIBING_IMAGE
from acessilia_core.logger import logger
from acessilia_core.manifest.builder import (
    _derive_processing_needs,
    is_unstructured_page_placeholder,
    reconcile_reclassified_element_processing_needs,
)
from acessilia_core.manifest.models import (
    ManifestElement,
    MediaFacts,
    ProcessingManifest,
)
from acessilia_core.manifest.toolbox_docstruct_capabilities import PROPAGATING_ERRORS
from acessilia_core.manifest.toolbox_visual_context import (
    OwnershipAnswer,
    PictureContext,
    analyze_ownership,
    deduplicate_description,
)
from acessilia_core.pipeline.enrichment.common import (
    _extract_picture_bytes,
    _retry_failed,
    element_crop_page,
    fallback_page_number,
    should_retry_vision_failure,
)
from acessilia_core.pipeline.enrichment.formula_recording import separate_read_number
from acessilia_core.pipeline.page_labels import _pages_label
from acessilia_core.pipeline.toolbox import _source_artifact_id
from acessilia_core.ports import RegionCache, RunPorts
from acessilia_core.toolbox.formula_reading import FormulaReading, check_formula_reading
from acessilia_sdk.toolbox.clients.pdf import RENDER_MEDIA_TYPES
from docstruct.placeholders import is_mostly_visual, is_placeholder_visual
from docstruct.visual_text import is_document_artifact, is_scene_artifact


def media_facts_from_inspection(
    inspection: Mapping[str, Any] | None,
) -> MediaFacts:
    """The two facts the picture method needs, derived from ``media.inspect``.

    The bootstrap records them in the manifest (#847); the planned method
    reads them back with ``MediaFacts.from_configuration``, so the raw
    inspection never enters the manifest or the run's services.
    """
    document = is_document_artifact(inspection)
    nature = (
        inspection.get("artifact_nature")
        if document and isinstance(inspection, Mapping)
        else None
    )
    return MediaFacts(
        document_artifact=document,
        scene_artifact=is_scene_artifact(inspection),
        artifact_nature=str(nature) if nature is not None else None,
    )

#: Why a picture was left undescribed, recorded in metadata["vision_failure_reason"]
#: for the operator: the crop could not be rendered, the source has no page to
#: render and the extraction embedded no image in the picture (a DOCX or HTML
#: picture, so the model was never asked), the vision call failed (its error
#: goes to metadata["vision_failure_detail"]), or the local model-call runner
#: had no admission capacity (#590). An answer with no text is not a reason:
#: the output contract rejects it before any fold (#681).
VisionFailureReason = Literal[
    "crop_unavailable",
    "image_unavailable",
    "model_failed",
    "admission_rejected",
]


class VisualContextUnavailable(Exception):
    """The text ownership could not be annotated, so the method must refuse.

    Raised where the step cannot continue without the annotation (spec §8.2, D2
    and D4): before the descriptions, so the model is not paid for pictures that
    would be left without ownership, and after them, when the descriptions are
    already folded and are kept. The failure itself is already recorded -- the
    durable decision and the retryable marker -- so this exception carries the
    unit whose annotation is missing, not a cause to re-record.
    """

#: The fields a completed fold writes with the answer it accepted. A manifest
#: can lose only the completion flag (an older version, a hand edit); the
#: fields and the text still say the picture was answered (#681).
_ACCEPTED_ANSWER_KEYS = ("vision_language", "vision_confidence")


def _has_accepted_vision_answer(element: ManifestElement) -> bool:
    """Whether ``element`` already holds the answer a fold accepted.

    The completion flag is the normal mark, but it is the one a failure
    removes; the text and the answer's ``vision_*`` fields are what show a
    picture was answered before this attempt. A legacy ``empty_description``
    element has no text (the old branch cleared it), and an alt text the
    extractor gave has no vision fields, so neither is taken for an answer.
    """
    return bool(
        (element.text or "").strip()
        and all(key in element.metadata for key in _ACCEPTED_ANSWER_KEYS)
    )


def _record_vision_failure(
    element: ManifestElement, reason: VisionFailureReason, detail: str | None = None
) -> None:
    """Mark ``element`` as undescribed and say why, so a later pass describes it again.

    A picture that already holds a fold's answer keeps it and stays described:
    the failed attempt added nothing, and the element must not be reported as
    described and failed at once (#681). The text and the ``vision_*`` fields
    stay, and the answer is certified again, because no completion flag a
    restore lost can unmake it. A picture the extractor gave text to has no
    such answer; it keeps the text and records the reason, so the operator sees
    the model added nothing.
    """
    if _has_accepted_vision_answer(element):
        element.metadata["vision_description_complete"] = True
        element.metadata.pop("vision_failure_reason", None)
        element.metadata.pop("vision_failure_detail", None)
        return
    element.metadata.pop("vision_description_complete", None)
    element.metadata["vision_failure_reason"] = reason
    if detail:
        element.metadata["vision_failure_detail"] = detail
    else:
        element.metadata.pop("vision_failure_detail", None)


class _PictureEnrichment:
    """The state ``_enrich_picture_descriptions`` shares across one document's pictures.

    Descriptions are independent, so they run concurrently, bounded by
    ``VisionConfig.concurrency`` to stay inside what the model provider accepts (a
    rate-limited hosted API, or a local Ollama that queues beyond its own
    parallelism). The progress callback is serialized separately: two
    admitted tasks would otherwise interleave the state writes behind it
    (the API's status persistence, the Telegram progress message), and even
    serialized the emission order may vary with completion, so nothing here
    promises FIFO delivery.
    """

    def __init__(
        self,
        *,
        manifest: ProcessingManifest,
        source_file: Path,
        mode: str,
        toolbox: ToolboxConfig,
        agent: VisionAgent,
        breaker: ProviderBreaker,
        slots: asyncio.Semaphore,
        total: int,
        status_callback: Callable[[str], Coroutine[Any, Any, None]] | None,
        on_progress: Callable[[], Awaitable[None]] | None,
        ports: RunPorts | None = None,
    ) -> None:
        self.manifest = manifest
        self.source_file = source_file
        self.mode = mode
        self.toolbox = toolbox
        self.agent = agent
        self.breaker = breaker
        self.slots = slots
        self.total = total
        self.total_pages = len(manifest.pages)
        self.status_callback = status_callback
        self.on_progress = on_progress
        self.ports = ports
        self.progress_lock = asyncio.Lock()

    async def describe_one(self, position: int, element: ManifestElement) -> bool:
        """Describe one picture, then let the caller persist its outcome.

        The fold happens synchronously inside ``_describe``; the progress
        callback is serialized on ``progress_lock`` so concurrent descriptions
        never write the checkpoint at the same time (#407).
        """
        try:
            return await self._describe(position, element)
        finally:
            if self.on_progress is not None:
                async with self.progress_lock:
                    await self.on_progress()

    async def _report_progress(self, position: int, page_number: int | None) -> None:
        if not self.status_callback:
            return
        async with self.progress_lock:
            await self.status_callback(
                t(STAGE_DESCRIBING_IMAGE).format(
                    current=position,
                    total=self.total,
                    pages=_pages_label([page_number], self.total_pages),
                )
            )

    async def _describe(self, position: int, element: ManifestElement) -> bool:
        """Describe one picture and fold the answer into it; True when enriched."""
        fallback_page = fallback_page_number(self.manifest, element)

        async with self.slots:
            await self._report_progress(position, fallback_page)
            if self.breaker.open:
                _record_vision_failure(element, "model_failed", self.breaker.skip_detail())
                return False
            image_bytes, page_number = await run_blocking(
                _extract_picture_bytes,
                self.source_file,
                element,
                fallback_page,
                _source_artifact_id(self.manifest),
                self.manifest.source.media_type,
                toolbox=self.toolbox,
            )
            if not image_bytes:
                _record_vision_failure(
                    element,
                    "crop_unavailable" if page_number >= 1 else "image_unavailable",
                )
                return False

            errors: list[str] = []
            surrounding = element.metadata.get("surrounding_text")
            extra_kwargs = (
                {"surrounding_text": surrounding} if surrounding else {}
            )
            try:
                vision_output = await self.agent.describe_region(
                    image_bytes=image_bytes,
                    # A whole presentation slide gets the page prompt and budget.
                    classification=(
                        "full_page_image" if element.metadata.get("slide_visual") else "embedded_image"
                    ),
                    page_num=page_number,
                    total_pages=self.total_pages,
                    mode=self.mode,
                    errors=errors,
                    **extra_kwargs,
                )
            except ModelCallClosed:
                raise  # shutdown aborts the stage instead of degrading the object
            except ModelCallRejected as error:
                # The runner was busy, not the provider: record a distinct,
                # retryable reason and leave the breaker untouched (#590).
                _record_vision_failure(element, "admission_rejected", str(error) or None)
                return False
            self.breaker.record(isinstance(vision_output, VisionOutput))

        if not isinstance(vision_output, VisionOutput):
            _record_vision_failure(element, "model_failed", errors[-1] if errors else None)
            return False
        resolved = await self._deduplicated(element, vision_output)
        reading = (
            await check_formula_reading(vision_output.formula_latex or "", None, toolbox=self.toolbox)
            if vision_output.kind == "formula"
            else None
        )
        _fold_picture_description(
            self.manifest, element, vision_output, page_number, description=resolved, reading=reading
        )
        return True

    async def _deduplicated(
        self, element: ManifestElement, vision_output: VisionOutput
    ) -> str | None:
        """The description to fold: the capability's text, or the model's own.

        Called between the model's answer and the fold (spec §5.2), only for a
        description with surrounding text -- the same condition the in-process
        deduplication had. ``None`` means "fold the model's text as it came":
        a formula, no surrounding text, or a refused/unavailable capability,
        which keeps the raw description and records the marker (D4). The fold
        itself stays synchronous; only this call awaits.
        """
        if vision_output.kind == "formula":
            return None
        surrounding = element.metadata.get("surrounding_text") or ()
        if not surrounding:
            return None
        outcome = await deduplicate_description(
            self.manifest,
            element_id=element.id,
            description=vision_output.description,
            scene_text=element.metadata.get("scene_text") or (),
            surrounding_text=surrounding,
            mentioned_elements=vision_output.mentioned_elements,
            classified_as_logo=vision_output.institutional_logo,
            toolbox=self.toolbox,
            ports=self.ports,
        )
        if outcome.answer is None:
            outcome.settle(self.manifest, applied="degraded", ports=self.ports)
            return None
        outcome.settle(self.manifest, applied="adopted", ports=self.ports)
        return outcome.answer.text


async def _describe_all(
    enrichment: "_PictureEnrichment", pictures: list[ManifestElement]
) -> int:
    """Describe every picture concurrently; returns how many were described.

    The rows of the stage are described in parallel inside ``TaskGroup``, which
    cancels the siblings when one fails and re-raises an ``ExceptionGroup``.
    The executor's own policy tests the exception type, so an authority
    refusal, a cancellation, a wait timeout, a recovery or an invalid answer is
    unwrapped before it leaves the group, never handled as a common picture
    failure with a replan (spec §8.1, CA8).
    """
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(enrichment.describe_one(position, element))
                for position, element in enumerate(pictures, start=1)
            ]
    except ExceptionGroup as failed:
        _raise_propagating(failed)
        raise
    return sum(task.result() for task in tasks)


async def _enrich_picture_descriptions(
    manifest: ProcessingManifest,
    source_file: Path,
    *,
    mode: str,
    vision: VisionConfig,
    toolbox: ToolboxConfig,
    models: ModelConfig,
    region_cache: RegionCache | None,
    media_inspection: dict[str, Any] | None = None,
    media_facts: MediaFacts | None = None,
    status_callback: Callable[[str], Coroutine[Any, Any, None]] | None = None,
    breaker: ProviderBreaker | None = None,
    on_progress: Callable[[], Awaitable[None]] | None = None,
    targets: frozenset[str] | None = None,
    inject: bool = True,
    ports: RunPorts | None = None,
) -> int:
    """Describe the pictures not described yet; returns how many were described.

    ``targets`` keeps the step to an obligation's elements (``None``: the
    whole document). The text ownership is annotated before and after the
    descriptions from ``media_facts``; the bootstrap passes the raw inspection
    instead and the facts are derived from it. The planned method passes the
    facts the manifest records (#847), so it never reads the inspection. The
    annotation runs twice because the descriptions may retype elements.
    ``inject`` adds the full-page picture of a standalone image first, as the
    step did before planning; the planned method passes ``False``, because that
    structural part of the bootstrap already ran (``_prepare_pictures``) and an
    element the plan needs is found through the reconciliation, not injected
    again (#845 review).
    """
    facts = media_facts if media_facts is not None else media_facts_from_inspection(media_inspection)
    if inject:
        _inject_full_page_picture(manifest, media_inspection)
    # Before any model call: an ownership the capability could not compute
    # refuses the method instead of paying for descriptions the payload would
    # have to recompute (D2, spec §8.2).
    if not await _annotate_visual_text_ownership(
        manifest, facts, toolbox=toolbox, ports=ports, on_failure="failed"
    ):
        raise VisualContextUnavailable("analyze_ownership before the descriptions")

    pictures = _pictures_to_describe(manifest, targets=targets)
    if not pictures:
        return 0

    breaker = breaker or ProviderBreaker(vision.breaker_threshold)
    enrichment = _PictureEnrichment(
        manifest=manifest,
        source_file=source_file,
        mode=mode,
        toolbox=toolbox,
        agent=VisionAgent(mode=mode, region_cache=region_cache, toolbox=toolbox, models=models),
        breaker=breaker,
        slots=asyncio.Semaphore(max(1, vision.concurrency)),
        total=len(pictures),
        status_callback=status_callback,
        on_progress=on_progress,
        ports=ports,
    )

    # The fold above touches only its own element and runs without awaits, so
    # concurrent folds cannot interleave. The TaskGroup cancels the sibling
    # descriptions when one of them fails and re-raises as an ExceptionGroup,
    # matching the sequential stage this replaced — the first failure aborted
    # the stage — without leaving tasks mutating the manifest after it failed.
    enriched = await _describe_all(enrichment, pictures)
    enriched += await _retry_failed(
        [
            (position, element)
            for position, element in enumerate(pictures, start=1)
            if should_retry_vision_failure(element.metadata.get("vision_failure_reason"))
        ],
        enrichment.describe_one,
        kind="pictures",
        breaker=breaker,
        delay_seconds=vision.retry_pass_delay_seconds,
    )
    # After the folds, which may retype elements: a second ownership pass. The
    # descriptions stay as folded; the method refuses (D4).
    if not await _annotate_visual_text_ownership(
        manifest, facts, toolbox=toolbox, ports=ports, on_failure="failed"
    ):
        raise VisualContextUnavailable("analyze_ownership after the descriptions")

    if enriched:
        logger.info(t(LOG_PDDL_IMAGES_ENRICHED).format(count=enriched))
    return enriched


async def _prepare_pictures(
    manifest: ProcessingManifest,
    media_inspection: dict[str, Any] | None,
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
) -> None:
    """What derives from the media inspection, before planning: the injected
    full-page picture and the text ownership. Idempotent.

    The ownership is the Toolbox capability now (#1135), so this runs before the
    gate and the plan with a call that must not block the loop. A failed
    annotation does not abort the bootstrap: the manifest records the marker and
    the run continues (D2).
    """
    _inject_full_page_picture(manifest, media_inspection)
    await _annotate_visual_text_ownership(
        manifest,
        media_facts_from_inspection(media_inspection),
        toolbox=toolbox,
        ports=ports,
        on_failure="degraded",
    )


#: Types another step reads, which the descriptions never take: a formula
#: (the formula steps) and a table (``enrich-tables``). A one-page mostly
#: visual document whose first element is one of them is not described, so a
#: table or a formula is never retyped as a picture, and the two document
#: steps never share an element (#845 review).
_NOT_DESCRIBABLE = frozenset({"formula", "table"})


def is_describable(element: ManifestElement) -> bool:
    """Whether the picture descriptions may take ``element``. The candidates
    and the obligation's ``applies`` share it, so they never disagree."""
    return element.type not in _NOT_DESCRIBABLE


def description_candidates(manifest: ProcessingManifest) -> list[ManifestElement]:
    """The elements the picture descriptions work on, described or not.

    The pictures; without any, in a mostly visual document, the elements that
    stand in for visual content (``is_placeholder_visual``); and without
    those either, in a one-page mostly visual document, its first element
    that is not an unstructured-page placeholder (a page inspection reads
    that one). Never a formula (``is_describable``).
    """
    elements = manifest.elements
    pictures = [element for element in elements if element.type == "picture"]
    if pictures or not is_mostly_visual(elements):
        return pictures
    placeholders = [
        element for element in elements
        if is_placeholder_visual(element) and is_describable(element)
    ]
    if placeholders or len(manifest.pages) != 1:
        return placeholders
    return [
        element for element in elements
        if not is_unstructured_page_placeholder(element) and is_describable(element)
    ][:1]


def pictures_need_crop(manifest: ProcessingManifest) -> bool:
    """Whether the description step will render a page for a picture.

    The optional ``pdf.render`` call depends on the document (#859): a source
    the capability cannot open (a DOCX or HTML) has no page, and a picture
    without one carries the bytes the extraction embedded in it. Already
    described pictures are left out, as the step leaves them out."""
    if manifest.source.media_type not in RENDER_MEDIA_TYPES:
        return False
    return any(
        element_crop_page(element, fallback_page_number(manifest, element)) >= 1
        for element in description_candidates(manifest)
        if not element.metadata.get("vision_description_complete")
    )


def _pictures_to_describe(
    manifest: ProcessingManifest, *, targets: frozenset[str] | None = None
) -> list[ManifestElement]:
    """The elements the vision step describes, none already described.

    With ``targets``, the plan's obligation decided them: its targets still
    describable, whatever the candidates are now (a placeholder visual stays
    one of them after a picture appears in the document), so the method never
    succeeds without trying the work it was planned for. Without, the
    document's candidates (``description_candidates``), chosen before the
    described ones are left out, so a document whose pictures are all
    described does not move on to its placeholder visuals.
    """
    if targets is not None:
        chosen = [element for element in manifest.elements if element.id in targets]
    else:
        chosen = description_candidates(manifest)
    return [
        element
        for element in chosen
        if is_describable(element) and not element.metadata.get("vision_description_complete")
    ]


def _fold_picture_description(
    manifest: ProcessingManifest,
    element: ManifestElement,
    vision_output: VisionOutput,
    page_number: int,
    *,
    description: str | None = None,
    reading: FormulaReading | None = None,
) -> None:
    """Fold the vision model's answer into ``element``.

    A formula answer makes the element a formula; a description makes it a
    picture. ``VisionOutput`` validation guarantees the field ``kind`` asks for
    is non-empty, so every answer that reaches this fold certifies the
    element; an empty answer fails validation before it gets here (#681).

    ``description`` is the text already resolved for the fold: the capability's
    deduplicated description when it answered, ``None`` when the model's own
    text is the one to keep. ``reading`` is the check of the model's LaTeX,
    whose equation number goes to the metadata (#1305). The fold never awaits,
    so concurrent folds cannot interleave (#1135, CA7).
    """
    logger.debug(
        t(LOG_VISION_ELEMENT_DESCRIPTION).format(
            element_id=element.id,
            page_num=page_number,
            chars=len(vision_output.description),
            description=vision_output.description,
        )
    )
    element.metadata["vision_language"] = vision_output.language
    element.metadata["vision_confidence"] = vision_output.confidence
    element.metadata["vision_elements"] = list(vision_output.mentioned_elements)
    if vision_output.institutional_logo is None:
        element.metadata.pop("vision_institutional_logo", None)
    else:
        element.metadata["vision_institutional_logo"] = vision_output.institutional_logo
    # Always overwrite the previous answer's warnings (#667): a later fold,
    # such as a re-description of a restored manifest, must clear the list
    # instead of keeping warnings the current description does not report.
    element.metadata["vision_warnings"] = list(vision_output.warnings)

    if vision_output.kind == "formula":
        element.text = vision_output.formula_latex or ""
        _retype_element(manifest, element, "formula")
        separate_read_number(element, reading)
    else:
        element.text = (
            vision_output.description if description is None else description
        )
        _retype_element(manifest, element, "picture")
    if element.page_number is None and page_number >= 1:
        element.page_number = page_number
    # The model's own text stands however short ("Logo" is a description).
    element.metadata["vision_description_complete"] = True
    element.metadata.pop("vision_failure_reason", None)
    element.metadata.pop("vision_failure_detail", None)


def _retype_element(
    manifest: ProcessingManifest, element: ManifestElement, new_type: Literal["formula", "picture"]
) -> None:
    """Make ``element`` a ``new_type``, keeping its ``original_type``, and update its needs.

    Nothing changes when it already is one.
    """
    if element.type == new_type:
        return
    previous_type = element.type
    element.metadata["original_type"] = element.type
    element.type = new_type
    element.raw_label = new_type
    reconcile_reclassified_element_processing_needs(
        manifest,
        element,
        previous_type=previous_type,
    )


async def _annotate_visual_text_ownership(
    manifest: ProcessingManifest,
    media_facts: MediaFacts | None = None,
    *,
    toolbox: ToolboxConfig,
    ports: RunPorts | None = None,
    on_failure: str,
) -> bool:
    """Assign semantic visual-text ownership and picture surrounding context (#653).

    Only a standalone image (a photo, not a photographed or scanned document
    page, per ``artifact_nature``) makes its page-level OCR lines scene text.
    On a document page every picture records that nature, so no picture, and
    no later recomputation in the payload, takes the page's text as its own.
    The facts come from the manifest when the planned method runs (#847).

    Since #1135 the decisions are the Toolbox's
    (``document.visual.context@1``): this function sends the projection and
    applies nothing unless the whole operation was validated, then records the
    adoption; a failed annotation records the marker with ``on_failure`` -- the
    bootstrap continues degraded (D2), the method refuses (D4). Returns whether
    the manifest was annotated. The stamping of ``artifact_nature`` and the
    rule that clears a slide's or an injected picture's surrounding text stay
    here: the capability returns the raw context and decides neither.
    """
    facts = media_facts if media_facts is not None else MediaFacts()
    if facts.document_artifact and facts.artifact_nature:
        nature = facts.artifact_nature
        for element in manifest.elements:
            if element.type == "picture":
                element.metadata.setdefault("artifact_nature", nature)
    outcome = await analyze_ownership(manifest, facts, toolbox=toolbox, ports=ports)
    if outcome.answer is None:
        outcome.settle(manifest, applied=on_failure, ports=ports)
        return False
    _apply_ownership(manifest, outcome.answer)
    outcome.settle(manifest, applied="adopted", ports=ports)
    return True


def _apply_ownership(manifest: ProcessingManifest, answer: OwnershipAnswer) -> None:
    """Write the verified decisions into the manifest, atomically.

    Called only with a complete answer: the stage annotates twice (before and
    after the descriptions are folded, which may retype elements), so each pass
    replaces what the previous one recorded, and a stale decision never
    overrides the payload's fresh one.
    """
    for element in manifest.elements:
        decision = answer.ownership.get(element.id)
        if decision is not None and decision.role != "document_text":
            element.metadata["visual_text_ownership"] = {
                "role": decision.role,
                "confidence": decision.confidence,
                "reason": decision.reason,
                **(
                    {"owner_id": decision.owner_picture_id}
                    if decision.owner_picture_id is not None
                    else {}
                ),
            }
        else:
            element.metadata.pop("visual_text_ownership", None)
    for element in manifest.elements:
        context = answer.contexts.get(element.id)
        if element.type != "picture" or context is None:
            continue
        _record_picture_context(element, context)


def _record_picture_context(
    picture: ManifestElement, context: PictureContext
) -> None:
    """Record (or clear) the scene text a picture owns and the page text around it."""
    _set_or_clear(picture.metadata, "scene_text", context.scene_text)
    keeps_context = not picture.metadata.get("slide_visual") and not picture.metadata.get(
        "injected_picture"
    )
    _set_or_clear(
        picture.metadata,
        "surrounding_text",
        context.surrounding_text if keeps_context else (),
    )


def _raise_propagating(failed: BaseException) -> None:
    """Re-raise the first error of ``failed`` that must reach the executor.

    ``asyncio.TaskGroup`` wraps every failure in an ``ExceptionGroup``; the
    executor's own policy tests the exception type, so a cancellation, an
    authority refusal, a wait timeout, a pending recovery or an invalid answer
    is unwrapped here instead of being handled as an ordinary picture failure
    (spec §8.1). The group's other failures keep their own handling.
    """
    pending: list[BaseException] = [failed]
    while pending:
        current = pending.pop(0)
        if isinstance(current, PROPAGATING_ERRORS):
            raise current
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)


def _set_or_clear(metadata: dict[str, Any], key: str, values: tuple[str, ...]) -> None:
    if values:
        metadata[key] = list(values)
    else:
        metadata.pop(key, None)


def _inject_full_page_picture(
    manifest: ProcessingManifest,
    media_inspection: dict[str, Any] | None,
) -> None:
    """Inject a synthetic full-page `picture` element.

    When the input is a standalone raster image (``media_inspect`` classifies it
    as an image and flags ``requires_visual_inspection=true``) and the
    structural extractor produced no visual block (picture/formula), the
    stage would have nothing to describe. This fallback creates a
    `picture` element covering the whole page so the VisionAgent describes the
    image.

    The signal is used only as an enrichment heuristic: it does not change the
    PDDL problem (the ``media_inspected``/``media_profile_classified``
    predicates belong to the Toolbox domain).
    """
    if not isinstance(media_inspection, dict):
        return
    if not media_inspection.get("is_image"):
        return
    if not media_inspection.get("requires_visual_inspection"):
        return

    has_visual_element = any(
        element.type in {"picture", "formula"} for element in manifest.elements
    )
    if has_visual_element or any(
        is_unstructured_page_placeholder(element) for element in manifest.elements
    ):
        # An empty page is already planned for visual inspection.
        return

    max_reading_order = max(
        (element.reading_order for element in manifest.elements), default=0
    )
    page_number = (
        manifest.pages[0].page_number if manifest.pages else 1
    )
    metadata: dict[str, Any] = {"injected_picture": True}
    if nature := media_inspection.get("artifact_nature"):
        # The derived nature, not the raw inspection, is what the payload and
        # the ownership annotation read later (#847).
        metadata["artifact_nature"] = nature

    element = ManifestElement(
        id=f"element-injected-picture-{len(manifest.elements) + 1:06d}",
        type="picture",
        raw_label="picture",
        reading_order=max_reading_order + 1,
        hierarchy_level=1,
        text=None,
        page_number=page_number,
        metadata=metadata,
    )
    manifest.elements.append(element)

    if manifest.pages:
        manifest.pages[0].element_ids.append(element.id)

    observations, obligations = _derive_processing_needs([element])
    manifest.observations.extend(observations)
    manifest.obligations.extend(obligations)

    manifest.summary.element_count = len(manifest.elements)
    manifest.summary.observation_count = len(manifest.observations)
    manifest.summary.obligation_count = len(manifest.obligations)
    manifest.summary.element_types = dict(
        sorted(Counter(item.type for item in manifest.elements).items())
    )
