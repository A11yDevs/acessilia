"""Formula enrichment: the LaTeX of formulas the extractor left without it.

``_classify_formula_regions`` asks the vision model whether each formula
crop without LaTeX holds mathematics, a drawing or nothing it can tell, and
reclassifies or escalates it: inside the plan since core 0.3.19, as the
``formula-region-classifier`` method of the document's
``classify-formula-regions`` obligation (#640, M4). ``_enrich_formula_latex`` then reads
the LaTeX of the mathematical ones, inside the plan since core 0.3.15, as the
``formula-recognizer`` method of the document's ``recognize-formulas``
obligation (#640, M3, #846): ``math.recognize@2`` first (through the SDK's
formula steps, ADR-0017), whose ranked candidates carry the agreement the
capability itself computed against the text-layer hint, then the vision model
as the fallback. The crop never falls back to the whole page, and an outage of
``math.recognize`` is paid once per document.

The recognition is versioned (#1131, C-08): ``math.recognize@2`` answers an
explicit outcome instead of a bare list, so the core reads what the provider
stated rather than inferring it. ``legitimate_absence`` is a successful answer
that the region holds no formula: it records ``no_formula_in_region`` and pays
no vision fallback. An answer outside the contract -- an empty LaTeX without
that explicit signal, a ``recognized`` result without a candidate -- is
``ToolboxProviderOutputInvalid`` and propagates (ADR-0040), and cancellation
is terminal (ADR-0035): neither is "no formula", and neither may reach the
vision fallback. The capability also separates the equation number and scores
the text-layer agreement, so this module no longer ranks candidates, compares
LaTeX with a text layer or splits an equation number locally.
Moved verbatim from the PDDL orchestrator once ADR-0017 was accepted (#402,
phase 3, step 6).

The agents it asks (the vision or the data agent) live in the core, in
``acessilia_core.agents`` (ADR-0016, step 2).
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.vision_agent import VisionAgent
from acessilia_core.blocking import run_blocking
from acessilia_core.config import (
    DocumentConfig,
    ModelConfig,
    ToolboxConfig,
    VisionConfig,
)
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_PDDL_FORMULA_RECOGNIZE_EMPTY,
    LOG_PDDL_FORMULA_RECOGNIZE_FAILED,
    LOG_PDDL_FORMULAS_FELL_BACK_TO_VISION,
    LOG_PDDL_FORMULAS_RECOGNIZED,
)
from acessilia_core.i18n.stage_messages import STAGE_RECOGNIZING_FORMULA
from acessilia_core.logger import logger
from acessilia_core.manifest.builder import (
    TYPE_BOUND_V23_KINDS,
    formula_has_latex,
    reconcile_reclassified_element_processing_needs,
    separate_equation_number,
)
from acessilia_core.manifest.derived import record_derived, record_visual_ownership
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.enrichment.common import element_crop_page, saved_crop_path
from acessilia_core.pipeline.enrichment.formula_recording import (
    _first_agreeing_candidate,
    _MathReading,
    _MathRecognizer,
    _record_formula_recognition,
    _TextLayerGate,
)
from acessilia_core.pipeline.formula_crop import FormulaCrop
from acessilia_core.pipeline.page_labels import _pages_label
from acessilia_core.pipeline.toolbox import _source_artifact_id, _toolbox_formula_crop
from acessilia_core.ports import RegionCache
from acessilia_core.toolbox.toolbox_math_tools import toolbox_recognize_formula
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_LEGITIMATE_ABSENCE,
    MathRecognition,
)
from acessilia_sdk.toolbox.clients.pdf import RENDER_MEDIA_TYPES
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderExecutionFailed,
    ToolboxProviderOutputInvalid,
)
from docstruct.text.equations import preserve_equation_number, split_equation_number
from docstruct.text.latex import bare_latex as normalize_latex, latex_text_agreement


def _formula_recognition_crop(
    source_file: Path,
    element: ManifestElement,
    *,
    artifact_id: str | None = None,
    media_type: str | None = None,
    toolbox: ToolboxConfig,
) -> tuple[FormulaCrop | None, int]:
    """Crop to feed the formula recognizer, or ``None`` when there is no usable box.

    A whole page is deliberately not a fallback: the chip models expect a
    formula and would invent one from a page of prose. A saved
    ``region_crop`` is reused when present, so a restored or resumed manifest
    does not pay another render; in the normal flow region inspection runs
    after planning, so a formula reaches this function without one (unless
    its text normalizes to empty). Everything else is
    ``_toolbox_formula_crop`` on the element's provenance box.

    The crop carries the artifact the Toolbox stored, which is what
    ``math.recognize@2`` takes by reference, and the bytes as well, which is
    what the vision fallback reads. A saved crop has no artifact of its own,
    so the recognition uploads those bytes instead.
    """
    page_number = element_crop_page(element, element.page_number)
    provenance = element.provenance[0] if element.provenance else None

    saved = saved_crop_path(element)
    if saved is not None:
        try:
            return FormulaCrop(saved.read_bytes(), page_number), page_number
        except OSError:
            logger.warning("Formula crop unreadable for {}: {}", element.id, saved)

    if page_number < 1:
        return None, 0
    try:
        crop = _toolbox_formula_crop(
            source_file,
            page_number,
            provenance.bbox if provenance is not None else None,
            media_type=media_type,
            artifact_id=artifact_id,
            toolbox=toolbox,
        )
    except (ToolboxOperationCancelled, ToolboxProviderOutputInvalid):
        raise  # terminal (#1080) or a defect (ADR-0040), not a refused box
    except Exception as exc:
        # A DOCX has no page to render, and the Toolbox may refuse the box;
        # both leave the formula without a crop instead of failing the job.
        logger.warning(
            "Formula crop failed for {} ({}): {}", element.id, type(exc).__name__, exc
        )
        return None, page_number
    if crop.image is None:
        # The operation decided there is no crop (no usable box, a sliver, a
        # refused region): the caller sees the same absence it always did.
        return None, page_number
    return crop, page_number


def _reclassify_formula_picture(
    manifest: ProcessingManifest,
    element: ManifestElement,
    output: VisionOutput,
    image: bytes,
    *,
    source: str,
) -> None:
    """Keep the source evidence and reuse a non-mathematical description.

    The crop the model read becomes the picture (``metadata.src``), as for a
    region inspection, so the export shows the drawing it describes.
    ``source`` records which call reclassified it: the candidate inspection
    or the vision fallback of the formula recognition.
    """
    element.metadata["original_type"] = element.type
    element.metadata["original_text"] = element.text
    element.metadata["original_raw_label"] = element.raw_label
    element.type = "picture"
    element.raw_label = "picture"
    element.text = output.description
    element.metadata["vision_description_complete"] = True
    element.metadata["vision_language"] = output.language
    element.metadata["vision_confidence"] = output.confidence
    element.metadata["vision_elements"] = list(output.mentioned_elements)
    element.metadata["vision_warnings"] = list(output.warnings)
    element.metadata["src"] = "data:image/png;base64," + base64.b64encode(image).decode("ascii")
    element.metadata["formula_classification"] = {
        "status": "picture",
        "reason": source,
        "confidence": output.confidence,
        "warnings": list(output.warnings),
    }
    # The ownership belongs to the crop just stored (#982): record it so the
    # step boundary keeps it.
    record_visual_ownership(element)
    reconcile_reclassified_element_processing_needs(manifest, element, previous_type="formula")


def _escalate_unresolved_formula(
    manifest: ProcessingManifest, element: ManifestElement
) -> None:
    """Hand a region the model could not classify to a person, not to the math path.

    Its ``verbalize-formula`` goes to ``human-review``. Any obligation bound to
    the formula type (``TYPE_BOUND_V23_KINDS``; none is planned since
    ``normalize-formula`` became observation-only, #804) is dropped.
    """
    retained = []
    for obligation in manifest.obligations:
        if obligation.target_ids == [element.id]:
            if obligation.kind in TYPE_BOUND_V23_KINDS["formula"]:
                continue
            if obligation.kind == "verbalize-formula":
                obligation.admissible_methods = ["human-review"]
                obligation.method_costs = {"human-review": 100}
        retained.append(obligation)
    manifest.obligations = retained
    manifest.summary.obligation_count = len(manifest.obligations)


async def _classify_formula_regions(
    manifest: ProcessingManifest,
    source_file: Path,
    *,
    mode: str,
    vision: VisionConfig,
    toolbox: ToolboxConfig,
    models: ModelConfig,
    region_cache: RegionCache | None,
    breaker: ProviderBreaker,
    on_progress: Callable[[], Awaitable[None]] | None = None,
    targets: frozenset[str] | None = None,
) -> None:
    """Check extractor formula labels before a mathematical recognizer sees them.

    Inside the plan since core 0.3.19, as the ``formula-region-classifier``
    method of the document's ``classify-formula-regions`` obligation (#640,
    M4); ``targets`` keeps it to the obligation's formulas (``None``: the
    whole document), and a formula already classified is not asked again.

    A drawing is described once and reconciled as a picture; a candidate the
    model explicitly cannot classify (``classification_uncertain``) keeps its
    content and goes to human review; a call that gives no answer (open
    breaker, no crop, model failure, admission rejection) is no evidence
    against mathematics, so the candidate stays ``unclassified`` and takes the
    formula path it took before this check.
    """
    candidates = [
        element for element in formulas_needing_classification(manifest)
        if targets is None or element.id in targets
    ]
    if not candidates:
        return
    slots = asyncio.Semaphore(max(1, vision.concurrency))
    agent = VisionAgent(mode=mode, region_cache=region_cache, toolbox=toolbox, models=models)
    progress_lock = asyncio.Lock()

    async def inspect(element: ManifestElement) -> tuple[VisionOutput | None, bytes | None, str | None, list[str]]:
        """The model's answer about the region, the region, why, and its errors."""
        errors: list[str] = []
        if breaker.open:
            return None, None, "provider_blocked", errors
        crop, page = await run_blocking(
            _formula_recognition_crop, source_file, element,
            artifact_id=_source_artifact_id(manifest),
            media_type=manifest.source.media_type,
            toolbox=toolbox,
        )
        image = crop.image if crop is not None else None
        if not image:
            return None, None, "crop_unavailable", errors
        try:
            output = await agent.describe_region(
                image_bytes=image, classification="formula_candidate",
                page_num=page, total_pages=len(manifest.pages), mode=mode,
                full_budget=True, errors=errors,
            )
        except ModelCallRejected as error:
            if isinstance(error, ModelCallClosed):
                raise  # shutdown aborts the stage
            found = str(error) or "model-call admission rejected"
            return None, None, "admission_rejected", [found]
        breaker.record(isinstance(output, VisionOutput))
        return output, image, "model_failed", errors

    async def classify(element: ManifestElement) -> None:
        async with slots:
            output, image, reason, errors = await inspect(element)
            status = "unclassified"
            if isinstance(output, VisionOutput):
                if output.classification_uncertain:
                    status, reason = "unresolved", "classification_uncertain"
                elif output.kind == "formula":
                    status, reason = "math", None
                elif output.description and image is not None:
                    _reclassify_formula_picture(
                        manifest, element, output, image, source="candidate_inspection"
                    )
                    return
            element.metadata["formula_classification"] = {
                "status": status,
                "reason": reason,
                "confidence": output.confidence if output is not None else None,
                "warnings": list(output.warnings) if output is not None else errors,
            }
            if status == "unresolved":
                _escalate_unresolved_formula(manifest, element)

    async def classify_and_notify(element: ManifestElement) -> None:
        """Classify one formula, then let the caller persist its outcome (#407)."""
        try:
            await classify(element)
        finally:
            if on_progress is not None:
                async with progress_lock:
                    await on_progress()

    async with asyncio.TaskGroup() as group:
        for element in candidates:
            group.create_task(classify_and_notify(element))


#: The classification statuses that decide a region; ``unclassified`` does not.
_DECIDED = frozenset({"math", "unresolved"})


def formulas_needing_classification(manifest: ProcessingManifest) -> list[ManifestElement]:
    """The formulas the region classification asks the vision model about.

    In a source that can be rendered, the extractor's formulas without LaTeX
    markup that no classification has decided yet. The obligation's
    selection and the step's execution share it.

    - **Read by the vision model already.** An element the descriptions
      turned into a formula (a picture, or a placeholder visual of a mostly
      visual document) carries ``vision_description_complete`` and its
      ``original_type``. It is not asked again: the descriptions ran after
      the classification until 0.3.13, so it never was, and a second answer
      could read it as a drawing and drop the formula the descriptions
      gave (#862 review).
    - **Decided or tried.** ``math`` and ``unresolved`` are decisions, and a
      drawing is a picture now. A classification that got no answer
      (``unclassified``: no crop, an open breaker, a model failure or an
      admission rejection) is tried again when the step runs again, as the
      other composite steps retry an object that failed; within one run the
      obligation that tried it is closed, so it is not asked twice.
    """
    if manifest.source.media_type not in RENDER_MEDIA_TYPES:
        return []
    return [
        element for element in manifest.elements
        if element.type == "formula"
        and not formula_has_latex(element)
        and (element.metadata.get("formula_classification") or {}).get("status") not in _DECIDED
        and not element.metadata.get("vision_description_complete")
        and not element.metadata.get("original_type")
    ]




def formulas_to_classify(manifest: ProcessingManifest) -> list[str]:
    """The ids of ``formulas_needing_classification``, for the obligation."""
    return [element.id for element in formulas_needing_classification(manifest)]


def _separate_equation_numbers(
    manifest: ProcessingManifest, targets: frozenset[str] | None = None
) -> int:
    """Move trailing equation labels into ``metadata.equation_number`` in place.

    Only ``targets`` when given. Returns how many labels moved."""
    moved = 0
    for element in manifest.elements:
        if targets is not None and element.id not in targets:
            continue
        before = element.text
        separate_equation_number(element)
        if element.text != before:
            moved += 1
            # The number now lives in metadata: record it for the revision this
            # step leaves, so the step boundary does not drop it as unrecorded
            # (#982).
            record_derived(element, "equation_number")
    return moved


def _has_separable_number(element: ManifestElement) -> bool:
    """Whether ``separate_equation_number`` would move a label of ``element``."""
    probe = element.model_copy(update={"metadata": dict(element.metadata)})
    separate_equation_number(probe)
    return probe.text != element.text


def formulas_needing_number_separation(manifest: ProcessingManifest) -> list[ManifestElement]:
    """The formulas with an equation label still to separate."""
    return [
        element for element in manifest.elements
        if element.type == "formula" and _has_separable_number(element)
    ]


def formulas_needing_recognition(manifest: ProcessingManifest) -> list[ManifestElement]:
    """The formulas to recognize: in a source that can be rendered, the ones
    without LaTeX (``_formulas_needing_latex``) that no recognition has
    recorded yet. The obligation's selection and the step's execution share
    it (#851 review), so a formula selected only to separate its label is
    never recognized again, nor its recognition record overwritten."""
    if manifest.source.media_type not in RENDER_MEDIA_TYPES:
        return []
    return [
        element for element in _formulas_needing_latex(manifest)
        if "formula_recognition" not in element.metadata
    ]


def formulas_to_recognize(manifest: ProcessingManifest) -> list[str]:
    """The formulas the formula LaTeX step still has work on, in document order:
    a label to separate (``formulas_needing_number_separation``) or a reading
    to make (``formulas_needing_recognition``).

    A formula the vision model found while the plan ran (a picture it read
    as a formula) is one of them when it has either, so it gets what the step
    before planning gave it until 0.3.14 (#846): its label separated and, when
    the model's text has no LaTeX markup, a reading. One whose model LaTeX
    has markup is not read again: a second, independent reading of LaTeX the
    model already gave is not what the step did, and is #852.
    """
    work = {
        element.id
        for element in (*formulas_needing_number_separation(manifest), *formulas_needing_recognition(manifest))
    }
    return [element.id for element in manifest.elements if element.id in work]


def _formulas_needing_latex(manifest: ProcessingManifest) -> list[ManifestElement]:
    """Return formulas without LaTeX markup that are not already marked unresolved."""
    return [
        element
        for element in manifest.elements
        if element.type == "formula"
        and not formula_has_latex(element)
        and element.metadata.get("formula_classification", {}).get("status")
        != "unresolved"
    ]


@dataclass(frozen=True)
class _VisionReading:
    latex: str
    confidence: Any
    reclassified: bool


def _recognize_provider(toolbox: ToolboxConfig) -> str:
    """The ``math.recognize@2`` provider, resolved like ``ToolboxCapabilityClient``:
    an empty setting means the registry default, which is the provider the
    request actually asked. The version-2 key is its own setting, so choosing
    the ``@2`` provider cannot move the ``@1`` default (#1131, C-08)."""
    from acessilia_sdk.toolbox.capabilities import provider_default

    key = "toolbox_math_recognize_v2_provider"
    return toolbox.providers[key] or provider_default(key)


async def _enrich_formula_latex(
    manifest: ProcessingManifest,
    source_file: Path,
    *,
    mode: str,
    document: DocumentConfig,
    vision: VisionConfig,
    toolbox: ToolboxConfig,
    models: ModelConfig,
    region_cache: RegionCache | None,
    status_callback: Callable[[str], Coroutine[Any, Any, None]] | None = None,
    breaker: ProviderBreaker | None = None,
    on_progress: Callable[[], Awaitable[None]] | None = None,
    targets: frozenset[str] | None = None,
) -> int:
    """Give LaTeX to formulas the extractor delivered without it; returns how
    many were recognized.

    Runs ``_separate_equation_numbers`` first, then delegates recognition of
    renderable candidates to :class:`_FormulaEnrichment` (which documents the
    ``metadata["formula_recognition"]`` contract and the text-layer gating,
    outage, breaker, and concurrency semantics). ``targets`` keeps both to an
    obligation's formulas (``None``: the whole document).
    """
    _separate_equation_numbers(manifest, targets)
    # The same selection as the obligation's, after the labels are separated
    # (a label written as LaTeX marks the formula as LaTeX). Without a page to
    # render there is no crop to recognize: DOCX/PPTX formulas stay as the
    # extractor delivered them instead of paying one failed render per formula.
    formulas = [
        element for element in formulas_needing_recognition(manifest)
        if targets is None or element.id in targets
    ]
    if not formulas:
        return 0
    # The step announces itself (the ``formula-recognizer`` method, once per
    # obligation); each formula then reports its own progress.
    enrichment = _FormulaEnrichment(
        manifest=manifest,
        source_file=source_file,
        mode=mode,
        status_callback=status_callback,
        vision=VisionAgent(
            mode=mode, region_cache=region_cache, toolbox=toolbox, models=models
        ),
        breaker=breaker or ProviderBreaker(vision.breaker_threshold),
        slots=asyncio.Semaphore(max(1, vision.concurrency)),
        total=len(formulas),
        recognize_provider=_recognize_provider(toolbox),
        toolbox=toolbox,
        agreement_min=document.formula_text_agreement_min,
        on_progress=on_progress,
    )
    return await enrichment.run_batch(formulas)


class _FormulaEnrichment:
    """The state ``_enrich_formula_latex`` shares across one document's formulas.

    Covers formulas with no text and, in born-digital PDFs, formulas whose text
    is the PDF text layer (``s(t) = s0 + v0t + 1 2 at2``): ``has_latex_markup``
    tells them apart. ``math.recognize`` (PP-FormulaNet) runs first; the vision
    model is the fallback, so a Toolbox outage degrades gracefully instead of
    leaving formulas without content. Recognition runs before the formula's
    ``verbalize-formula``, which depends on its
    ``recognize-formulas`` obligation (#640, M3), so ``mathml`` and
    ``latex-verbalizer`` work on real LaTeX.

    When a formula has text-layer text, a recognition must agree with it
    (``latex_text_agreement`` >= ``FORMULA_TEXT_AGREEMENT_MIN``): PP-FormulaNet
    reports no confidence, and the text layer is the only independent reading of
    the same formula. A recognition below threshold is tried against the next
    ranked candidate; when none agrees the formula keeps its text-layer version
    and leaves ``formula_text_layer`` and ``rejected`` on record. During a
    ``math.recognize`` outage, text-layer formulas also go to vision. A provider
    answering without LaTeX (e.g. a page-level ``docling-math`` provider on a
    chip) is not an outage: each fallback logs at DEBUG and one INFO summary
    counts them per document.

    The vision fallback shares the job's provider breaker with the picture and
    table stages: once open, each formula degrades to its text-layer text at
    once. Crops run concurrently bounded by ``VisionConfig.concurrency``, while
    the first ``math.recognize`` probe is serialized so an outage is paid once
    per document. Two formulas on the same page still pay two renders (ADR-0003).

    Each recognized formula records ``metadata["formula_recognition"]``:
    ``method`` (``math.recognize``, ``vision``, or ``text-layer`` when nothing
    agreed), ``confidence``, ``text_agreement`` when there was text-layer text,
    ``rank`` when a lower-ranked ``math.recognize`` candidate was used, and
    ``rejected`` (refused readings keyed by ``method`` or ``method#rank``,
    valued by their agreement score or ``None`` for no evidence).
    """

    def __init__(
        self,
        *,
        manifest: ProcessingManifest,
        source_file: Path,
        mode: str,
        status_callback: Callable[[str], Coroutine[Any, Any, None]] | None,
        vision: VisionAgent,
        breaker: ProviderBreaker,
        slots: asyncio.Semaphore,
        total: int,
        recognize_provider: str,
        toolbox: ToolboxConfig,
        agreement_min: float,
        on_progress: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.manifest = manifest
        self.source_file = source_file
        self.mode = mode
        self.status_callback = status_callback
        self.vision = vision
        self.breaker = breaker
        self.slots = slots
        self.total = total
        self.recognize_provider = recognize_provider
        self.toolbox = toolbox
        self.agreement_min = agreement_min
        self.on_progress = on_progress
        self.total_pages = len(manifest.pages)
        self.artifact_id = _source_artifact_id(manifest)
        self.progress_lock = asyncio.Lock()
        self.recognizer = _MathRecognizer(toolbox, toolbox_recognize_formula)
        #: Crops ``math.recognize`` answered without LaTeX, outside an outage.
        self.empty_answers = 0

    async def run_batch(self, formulas: list[ManifestElement]) -> int:
        # The fold touches only its own element and runs without awaits, so
        # concurrent folds cannot interleave. The TaskGroup cancels the sibling
        # crops when one of them fails and re-raises as an ExceptionGroup, like the
        # picture descriptions; no task keeps mutating the manifest after it failed.
        async with asyncio.TaskGroup() as group:
            tasks = [
                group.create_task(self.enrich_and_notify(position, element))
                for position, element in enumerate(formulas, start=1)
            ]
        recognized = sum(task.result() for task in tasks)
        if recognized:
            logger.info(t(LOG_PDDL_FORMULAS_RECOGNIZED).format(count=recognized))
        if self.empty_answers:
            logger.info(
                t(LOG_PDDL_FORMULAS_FELL_BACK_TO_VISION).format(
                    count=self.empty_answers,
                    total=len(formulas),
                    provider=self.recognize_provider,
                )
            )
        return recognized

    async def enrich_and_notify(self, position: int, element: ManifestElement) -> bool:
        """Recognize one formula, then let the caller persist its outcome (#407)."""
        try:
            return await self.enrich_one(position, element)
        finally:
            if self.on_progress is not None:
                async with self.progress_lock:
                    await self.on_progress()

    async def _report_progress(self, position: int, element: ManifestElement) -> None:
        if not self.status_callback:
            return
        async with self.progress_lock:
            await self.status_callback(
                t(STAGE_RECOGNIZING_FORMULA).format(
                    current=position,
                    total=self.total,
                    pages=_pages_label([element.page_number], self.total_pages),
                )
            )

    async def _recognize_by_math(
        self,
        element: ManifestElement,
        crop: FormulaCrop,
        page_number: int,
        gate: _TextLayerGate,
    ) -> _MathReading:
        """``math.recognize@2``'s answer, read as the capability published it.

        ``legitimate_absence`` is the provider stating that the region holds no
        formula: a successful answer with no candidate and no fallback. Any
        other ``recognized`` answer keeps at least one ranked candidate, and
        the first whose agreement with the text layer the caller accepts is
        the reading.

        A provider that failed on this crop made no reading: the reason is
        ``recognizer_failed``, the crop goes to the vision model and the other
        formulas are still asked. It is neither an outage nor an answer
        without LaTeX.
        """
        try:
            recognition = await self.recognizer.recognize(crop, gate.text_layer or None)
        except ToolboxProviderExecutionFailed as exc:
            element.metadata["formula_recognition_failure"] = "recognizer_failed"
            logger.warning(
                t(LOG_PDDL_FORMULA_RECOGNIZE_FAILED).format(
                    element_id=element.id, page=page_number, error=exc
                )
            )
            return _MathReading(latex="", confidence=None, rank=1)
        if recognition is None:
            if not self.recognizer.available:
                # No reading from math.recognize because it was down, not
                # because it answered without LaTeX.
                element.metadata["formula_recognition_failure"] = (
                    "recognizer_unavailable"
                )
            else:
                # An outage already warned once and skips this. No await
                # separates ``recognize`` from this check, so the flag and
                # counter cannot race. The Toolbox refused the image.
                self.empty_answers += 1
                logger.debug(
                    t(LOG_PDDL_FORMULA_RECOGNIZE_EMPTY).format(
                        element_id=element.id,
                        page=page_number,
                        provider=self.recognize_provider,
                    )
                )
            return _MathReading(latex="", confidence=None, rank=1)
        if recognition.outcome == RECOGNIZE_LEGITIMATE_ABSENCE:
            return _MathReading(
                latex="", confidence=None, rank=1, recognition=recognition, absent=True
            )
        latex, confidence, rank = _first_agreeing_candidate(
            recognition.candidates, gate, "math.recognize"
        )
        return _MathReading(
            latex=latex, confidence=confidence, rank=rank, recognition=recognition
        )

    async def _fallback_to_vision(
        self,
        element: ManifestElement,
        image_bytes: bytes,
        page_number: int,
        gate: _TextLayerGate,
    ) -> _VisionReading:
        blocked = self.breaker.open
        try:
            output = await _formula_by_vision(
                self.vision, self.breaker, image_bytes, page_number, self.total_pages, self.mode
            )
        except ModelCallClosed:
            raise  # shutdown aborts the stage
        except ModelCallRejected:
            # Local admission pressure: not evidence against the provider, and
            # retryable on a later pass (#590).
            element.metadata["formula_recognition_failure"] = "admission_rejected"
            return _VisionReading(latex="", confidence=None, reclassified=False)
        if output is None:
            element.metadata["formula_recognition_failure"] = (
                "provider_blocked" if blocked else "model_failed"
            )
            return _VisionReading(latex="", confidence=None, reclassified=False)
        if (
            output.kind == "description"
            and not output.classification_uncertain
        ):
            # A validated description has non-whitespace text (#896); no strip
            # is needed to tell it from a formula answer.
            # A non-mathematical description corrects the label.
            _reclassify_formula_picture(
                self.manifest, element, output, image_bytes, source="recognition_fallback"
            )
            return _VisionReading(latex="", confidence=None, reclassified=True)
        if output.kind == "formula":
            reading = normalize_latex(output.formula_latex or "")
            latex = gate.accept(
                "vision", reading, _local_agreement(reading, gate.text_layer)
            )
            return _VisionReading(
                latex=latex, confidence=output.confidence, reclassified=False
            )
        return _VisionReading(latex="", confidence=None, reclassified=False)

    async def enrich_one(self, position: int, element: ManifestElement) -> bool:
        """Recognize one formula and fold the answer into it; True when filled.

        A formula whose reading a provider outage changed records why in
        ``metadata["formula_recognition_failure"]``: ``recognizer_unavailable``
        (``math.recognize`` was down), ``recognizer_failed`` (its provider
        failed on this crop) or, when the vision fallback got no
        answer, ``provider_blocked`` (an open breaker), ``model_failed``, or
        ``admission_rejected`` (the local model-call runner was full). A run
        that records one is not cached (#544 review), as for pictures.

        ``no_formula_in_region`` is not that kind of record: it is the
        provider's explicit ``legitimate_absence``, so the formula keeps its
        text, the step is a success for it, and the vision model is not paid to
        guess again. ``ToolboxOperationCancelled`` and
        ``ToolboxProviderOutputInvalid`` propagate from the recognition without
        any fallback (ADR-0035, ADR-0040).
        """
        element.metadata.pop("formula_recognition_failure", None)
        async with self.slots:
            await self._report_progress(position, element)
            crop, page_number = await run_blocking(
                _formula_recognition_crop,
                self.source_file,
                element,
                artifact_id=self.artifact_id,
                media_type=self.manifest.source.media_type,
                toolbox=self.toolbox,
            )
            image_bytes = crop.image if crop is not None else None
            if not image_bytes:
                # Said, as for a picture (#851 review): a box the Toolbox
                # could not render is retryable; a formula without a page has
                # nothing to render.
                element.metadata["formula_recognition_failure"] = (
                    "crop_unavailable" if page_number >= 1 else "no_page"
                )
                return False

            original_text = element.text or ""
            gate = _TextLayerGate(normalize_latex(original_text), self.agreement_min)
            method = "math.recognize"
            reading = await self._recognize_by_math(element, crop, page_number, gate)
            if reading.absent:
                element.metadata["formula_recognition_failure"] = "no_formula_in_region"
                return False
            latex, confidence, accepted_rank = (
                reading.latex,
                reading.confidence,
                reading.rank,
            )
            # Only a reading the capability produced carries its equation
            # number and provenance; the fallback's reading is this process's.
            recognition = reading.recognition if method == "math.recognize" else None
            if not latex:
                method = "vision"
                recognition = None
                vision_reading = await self._fallback_to_vision(
                    element, image_bytes, page_number, gate
                )
                if vision_reading.reclassified:
                    return False
                latex, confidence = vision_reading.latex, vision_reading.confidence

        return _record_reading(
            element,
            latex=latex,
            method=method,
            confidence=confidence,
            rank=accepted_rank,
            original_text=original_text,
            gate=gate,
            page_number=page_number,
            recognition=recognition,
        )


def _local_agreement(latex: str, text_layer: str) -> float | None:
    """How well ``latex`` matches ``text_layer``: the shared comparison, run here.

    Only the fallback's reading needs it: ``math.recognize@2`` scores its own
    candidates and reports the score. ``None`` means there was nothing to
    compare (no text layer, or no visible symbol on either side), which the
    gate refuses when it has text-layer text to account for.

    The equation number is separated first, as the gate did while it ran this
    comparison for every reading: a fallback reading that carries a tag is
    still a reading of the text layer's expression, and comparing the whole
    string would lower its score below the threshold (#1131 review).
    """
    if not latex or not text_layer:
        return None
    expression, _ = split_equation_number(latex)
    return latex_text_agreement(expression, text_layer)


def _record_reading(
    element: ManifestElement,
    *,
    latex: str,
    method: str,
    confidence: Any,
    rank: int,
    original_text: str,
    gate: _TextLayerGate,
    page_number: int,
    recognition: MathRecognition | None = None,
) -> bool:
    """Record a reading, separating the fallback's own equation label first.

    The vision model is in this process, so the label in its LaTeX is separated
    here, with the shared comparison this module already pins (``docstruct``);
    ``math.recognize@2`` separates its own and reports it with the reading.
    """
    if recognition is None:
        latex = preserve_equation_number(latex, element.metadata)
    return _record_formula_recognition(
        element,
        latex=latex,
        method=method,
        confidence=confidence,
        rank=rank,
        original_text=original_text,
        gate=gate,
        page_number=page_number,
        recognition=recognition,
    )


async def _formula_by_vision(
    vision: VisionAgent,
    breaker: ProviderBreaker,
    image_bytes: bytes,
    page_number: int,
    total_pages: int,
    mode: str,
) -> VisionOutput | None:
    """The vision model's reading of a formula crop, or ``None`` without one.

    The pictures and tables share the breaker, and they run around this
    stage: once the provider is declared down, the formula keeps its
    text-layer version (the behavior before the fallback) instead of paying
    two more 600 s deadlines. Only the vision fallback is gated;
    ``math.recognize`` is probed once per document through its own flag.
    """
    if breaker.open:
        return None
    output = await vision.describe_region(
        image_bytes=image_bytes,
        classification="formula",
        page_num=page_number,
        total_pages=total_pages,
        mode=mode,
        full_budget=True,
    )
    breaker.record(output is not None)
    return output


