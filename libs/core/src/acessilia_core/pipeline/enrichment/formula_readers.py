"""The causal pilot's formula readers: math.recognize and the vision model on a saved crop (#934 PR 3c-2).

The closed loop runs each reader as its own action (``execution.causal_actions``):
the planner, not this module, decides that the vision model reads a crop
math.recognize refused, through the facts and the costs. Each reading is
folded into the formula with the legacy step's records
(``pipeline.enrichment.formulas``: the text-layer gate,
``formula_recognition``, the picture reclassification), so the exports read
it as they read the step's. The legacy step's pieces are reused, not copied;
they are private there, a transitional coupling to promote to a public
reading contract if it grows.

A reading the gate accepts is LaTeX by evidence, whatever its markup: its
``formula_recognition`` record carries the content revision the reading
left, so ``x = 1`` read and accepted is LaTeX for the conversions until the
content is edited (``formula_evidence.accepted_reading_is_current``). A
reading is a new content: the results of the old one are dropped even when
the text did not change, as the action's effect states.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from typing import Any, Literal

from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.salvage import RegionOwner
from acessilia_core.agents.vision_agent import VisionAgent
from acessilia_core.config import ToolboxConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import LOG_PDDL_FORMULA_RECOGNIZE_FAILED
from acessilia_core.logger import logger
from acessilia_core.manifest.derived import (
    FORMULA_READING_FAILED,
    content_revision,
    invalidate_derived_results,
    record_derived,
)
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.enrichment.common import FORMULA_READING_REFUSED
from acessilia_core.pipeline.enrichment.formula_check import (
    FormulaReading,
    check_formula_reading,
)
from acessilia_core.pipeline.enrichment.formula_evidence import (
    FormulaEvidence,
    record_failure,
    refusal_record,
)
from acessilia_core.pipeline.enrichment.formula_recording import (
    _first_agreeing_candidate,
    _record_formula_recognition,
    log_refused_readings,
)
from acessilia_core.pipeline.enrichment.formula_vision import _formula_by_vision
from acessilia_core.pipeline.enrichment.formula_words import spoken_latex
from acessilia_core.pipeline.enrichment.formulas import (
    _reclassify_formula_picture,
    _recognize_provider,
    _TextLayerGate,
    normalize_latex,
)
from acessilia_core.ports import RunPorts
from acessilia_core.toolbox.toolbox_math_tools import toolbox_recognize_formula
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import ToolboxProviderExecutionFailed
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_LEGITIMATE_ABSENCE,
    MathRecognition,
)

#: How a reader's answer was folded into its formula. ``provider-failed``: the
#: provider failed on this crop, recorded so that it is not asked about it
#: again; no reading was made. ``unanswered``: the
#: reader gave no usable answer (a model failure, an uncertain answer), and
#: nothing was recorded, so it may be asked again.
CropReading = Literal["recognized", "refused", "reclassified", "provider-failed", "unanswered"]


class ReaderUnavailable(RuntimeError):
    """A reader or the renderer cannot serve now (an outage, an open breaker)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def reading_refusals(element: ManifestElement, source_sha256: str) -> dict[str, dict[str, Any]]:
    """The refused readings still about the formula (reader -> its refused readings, ``formula_evidence``)."""
    return {
        reader: dict(record["rejected"]) if isinstance(record.get("rejected"), dict) else {}
        for reader, record in FormulaEvidence.of(element, source_sha256).refusals.items()
    }


def record_refusal(element: ManifestElement, reader: str, rejected: dict[str, Any], source_sha256: str) -> None:
    """Record that ``reader`` gave no reading of ``element`` as it is now, so it is not asked again.

    Refusals no longer about the formula (another source, older content,
    another crop) are dropped. A refusal with nothing to be about (a reader
    with no current crop) is not recorded: the step is then not a decline.
    A reader whose provider failed on this crop stays the reason the formula
    has no reading: another run may read it.
    """
    record = refusal_record(element, reader, rejected, source_sha256)
    evidence = FormulaEvidence.of(element, source_sha256)
    current = evidence.refusals
    element.metadata[FORMULA_READING_REFUSED] = current if record is None else {**current, reader: record}
    if not evidence.failures:
        element.metadata.pop("formula_recognition_failure", None)


def _accept(
    element: ManifestElement,
    gate: _TextLayerGate,
    reading: tuple[str, str, Any, int],
    page: int,
    source_sha256: str,
    recognition: MathRecognition | None = None,
    equation_number: str | None = None,
) -> None:
    """Fold an accepted reading (latex, method, confidence, rank): the legacy record, the LaTeX evidence,
    and a new content.

    ``recognition`` is the ``math.recognize@2`` answer the reading came from, so
    the record keeps the equation number and the provenance the capability
    reported. ``equation_number`` is the one separated from the vision model's.
    """
    latex, method, confidence, rank = reading
    original_text = element.text or ""
    source_number = element.metadata.get("equation_number")
    for refusals in reading_refusals(element, source_sha256).values():
        gate.rejected = {**refusals, **gate.rejected}
    # A reading is a new content: the results of the old one are dropped even
    # when the text did not change. It happens before the reading is recorded,
    # so the invalidation cannot take the #982 keys the reading writes.
    invalidate_derived_results(element)
    _record_formula_recognition(
        element, latex=latex, method=method, confidence=confidence, rank=rank,
        original_text=original_text, gate=gate, page_number=page,
        recognition=recognition, equation_number=equation_number,
    )
    if source_number is not None:
        # preserve_equation_number's rule: the source's label wins.
        element.metadata["equation_number"] = source_number
        record_derived(element, "equation_number")
    element.metadata["formula_recognition"]["revision"] = content_revision(element)
    element.metadata.pop("formula_recognition_failure", None)
    element.metadata.pop("formula_recognition_pending", None)
    # A reading may leave the same text, and so the same revision.
    element.metadata.pop(FORMULA_READING_FAILED, None)


def recognize_formula_crop(
    element: ManifestElement,
    image_bytes: bytes,
    page_number: int,
    *,
    toolbox: ToolboxConfig,
    agreement_min: float,
    source_sha256: str,
) -> CropReading:
    """``math.recognize@2`` on a formula's saved crop, folded into ``element``.

    ``recognized``: the first ranked candidate the text layer accepts became
    the formula's LaTeX, with the equation number and provenance the
    capability reported. ``refused``: no candidate, or none the text layer
    accepts; the refusals are recorded under ``formula_reading_refused``, the
    crop is kept for another reader, and the formula's text is untouched. The
    provider's explicit ``legitimate_absence`` is a refusal too -- there is no
    reading, and none is inferred -- while a cancellation or an answer outside
    the provider's contract propagates from the seam (ADR-0035, ADR-0040).
    ``provider-failed``: the provider was reached and failed on this crop,
    recorded under ``formula_reading_failed`` (``formula_evidence``), which is
    neither a refusal nor an absence. Raises ``MathCapabilityUnavailable`` when
    the capability could not serve.
    """
    gate = _TextLayerGate(normalize_latex(element.text or ""), agreement_min)
    try:
        recognition = toolbox_recognize_formula(
            image_bytes,
            text_layer_hint=gate.text_layer or None,
            toolbox=toolbox,
            raise_on_unavailable=True,
        )
    except ToolboxProviderExecutionFailed as exc:
        logger.warning(
            t(LOG_PDDL_FORMULA_RECOGNIZE_FAILED).format(element_id=element.id, page=page_number, error=exc)
        )
        record_failure(element, "math.recognize", _recognize_provider(toolbox), source_sha256)
        element.metadata["formula_recognition_failure"] = "recognizer_failed"
        return "provider-failed"
    if recognition is None or recognition.outcome == RECOGNIZE_LEGITIMATE_ABSENCE:
        candidates: tuple[Any, ...] = ()
    else:
        candidates = recognition.candidates
    latex, confidence, rank = _first_agreeing_candidate(candidates, gate, "math.recognize")
    if not latex:
        log_refused_readings(element, gate, page_number)
        record_refusal(element, "math.recognize", gate.rejected, source_sha256)
        return "refused"
    _accept(
        element,
        gate,
        (latex, "math.recognize", confidence, rank),
        page_number,
        source_sha256,
        recognition=recognition,
    )
    return "recognized"


def fold_vision_formula_reading(
    manifest: ProcessingManifest,
    element: ManifestElement,
    image_bytes: bytes,
    page_number: int,
    output: VisionOutput,
    *,
    toolbox: ToolboxConfig,
    agreement_min: float,
    ports: RunPorts | None = None,
) -> CropReading:
    """The vision model's answer about a formula crop, folded into ``element``.

    As the legacy fallback does: a sure description of something else turns
    the formula into a picture (``reclassified``); LaTeX the text layer accepts
    becomes the formula's (``recognized``); an uncertain answer is no answer
    (``unanswered``, nothing recorded). LaTeX the text layer refuses is a
    refusal for good (``refused``): the formula keeps its text layer, recorded
    as a ``text-layer`` recognition with every refused reading, and leaves the
    pilot's goals for human review. When the Toolbox could not compare the
    reading with the text layer, it is no answer either.
    """
    if output.kind == "description" and output.description.strip() and not output.classification_uncertain:
        _reclassify_formula_picture(manifest, element, output, image_bytes, source="recognition_fallback")
        element.metadata.pop(FORMULA_READING_FAILED, None)
        return "reclassified"
    if output.kind != "formula":
        return "unanswered"
    gate = _TextLayerGate(normalize_latex(element.text or ""), agreement_min)
    reading = spoken_latex(normalize_latex(output.formula_latex or ""))
    # No marker on the manifest: an action of the pilot writes only its effects.
    owner = RegionOwner(manifest, element.id, ports, is_element=False)
    checked = run_sync(check_formula_reading(reading, gate.text_layer or None, owner=owner, toolbox=toolbox))
    if checked is None:
        if gate.text_layer:
            return "unanswered"
        checked = FormulaReading(reading, None, None)
    latex = gate.accept("vision", checked.latex, checked.agreement)
    if latex:
        _accept(
            element, gate, (latex, "vision", output.confidence, 1), page_number, manifest.source.sha256,
            equation_number=checked.equation_number,
        )
        return "recognized"
    rejected: dict[str, Any] = {}
    for refusals in reading_refusals(element, manifest.source.sha256).values():
        rejected.update(refusals)
    rejected.update(gate.rejected)
    log_refused_readings(element, gate, page_number)
    record_refusal(element, "vision.formula", gate.rejected, manifest.source.sha256)
    element.metadata["formula_recognition"] = {
        "method": "text-layer", **gate.refusals(), "rejected": rejected,
    }
    element.metadata.pop("formula_recognition_pending", None)
    return "refused"


def vision_formula_reader(
    vision: VisionAgent, breaker: ProviderBreaker, *, total_pages: int, mode: str,
    owner: Callable[[str], RegionOwner],
) -> Callable[[bytes, int], VisionOutput | None]:
    """The vision model as a synchronous formula reader for the causal pilot.

    ``None`` when the model gave no answer, or when the local model runner
    refused the call for admission pressure (``ModelCallRejected``, retryable
    and no evidence against the provider, as in the legacy step, #590).
    ``ReaderUnavailable`` when the shared breaker is open. A shutdown of the
    runner (``ModelCallClosed``) propagates: the job is interrupted, not
    failed. Runs the model call through ``run_sync``: an async caller runs the
    loop in a worker thread (``run_blocking``). ``owner`` names whose region a
    crop is: the reader knows only the crop, so its digest is the region's name.
    """
    def read(image_bytes: bytes, page_number: int) -> VisionOutput | None:
        if breaker.open:
            raise ReaderUnavailable("the vision provider's breaker is open")
        try:
            region = f"crop:{hashlib.sha256(image_bytes).hexdigest()}"
            return run_sync(_formula_by_vision(
                vision, breaker, image_bytes, page_number, total_pages, mode, owner=owner(region)
            ))
        except ModelCallClosed:
            raise  # a subclass of ModelCallRejected: lifecycle, not capacity
        except ModelCallRejected:
            return None

    return read
