"""What a recognition leaves on a formula: the text-layer gate and the record (#1131).

The pieces of the formula LaTeX step that read a recognition -- math.recognize@2's
published document or the vision model's answer -- and fold it into the manifest:
the once-per-document probe of the capability, the ranked-candidate choice that
pays for vision only after every candidate had its turn, and the record
(``metadata["formula_recognition"]``) with the equation number and the
provenance the capability reported.

Split out of :mod:`acessilia_core.pipeline.enrichment.formulas` when the
``@2`` migration made that module pass its size ceiling (decision D4). The
causal pilot's readers (``pipeline.enrichment.formula_readers``) fold their
readings through the same functions, so the step and the pilot cannot record
a reading differently.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from acessilia_core.blocking import run_blocking
from acessilia_core.config import ToolboxConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_PDDL_FORMULA_RECOGNIZE_UNAVAILABLE,
    LOG_PDDL_FORMULA_TEXT_LAYER_DISAGREES,
)
from acessilia_core.logger import logger
from acessilia_core.manifest.builder import formula_has_latex
from acessilia_core.manifest.derived import (
    content_revision,
    invalidate_derived_results,
    record_derived,
)
from acessilia_core.manifest.models import ManifestElement
from acessilia_core.pipeline.enrichment.formula_check import FormulaReading
from acessilia_core.pipeline.enrichment.formula_words import missing_words
from acessilia_core.pipeline.formula_crop import FormulaCrop
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.toolbox.clients.math import MathRecognition, RecognitionCandidate

#: The equation identifiers ``math.recognize@2`` may report, as
#: ``docstruct.text.equations`` defines a printable one: ``1``, ``2.1``,
#: ``A.3``, ``7b``. Metadata reaches ``\\tag{...}`` and the DOCX export, so a
#: label outside this shape is not stored: the capability's own contract says
#: the label is the number without its tag or parentheses, and anything else
#: is a provider defect, not an identifier to render.
_PRINTABLE_EQUATION_NUMBER = re.compile(r"(?:[A-Za-z]\.)?[0-9]+(?:\.[0-9]+)*[A-Za-z]?")


def _printable(number: str | None) -> str | None:
    """``number`` when it has the shape of an equation identifier."""
    return number if number and _PRINTABLE_EQUATION_NUMBER.fullmatch(number) else None


def separate_read_number(element: ManifestElement, reading: FormulaReading | None) -> None:
    """Move the equation number of LaTeX the vision model just gave ``element``.

    ``reading`` is the check of that LaTeX; without it, or without a number, the
    text stays as it is. A label written as LaTeX (``x=y\\tag{1}``) proves the
    model gave LaTeX: ``metadata.latex_markup`` keeps that once it is gone.
    """
    number = _printable(reading.equation_number) if reading is not None else None
    if reading is None or number is None:
        return
    was_latex = formula_has_latex(element)
    element.text = reading.latex
    if was_latex and not formula_has_latex(element):
        element.metadata["latex_markup"] = True
    element.metadata.setdefault("equation_number", number)
    record_derived(element, "equation_number")


class _TextLayerGate:
    """Whether a recognition agrees with a formula's text layer, and what was refused.

    ``math.recognize@2`` scores each candidate against the ``text_layer_hint``
    the request sent, with the shared ``docstruct`` comparison, so the core no
    longer computes ``latex_text_agreement`` for it: this gate applies the
    run's threshold (``DocumentConfig.formula_text_agreement_min``) to the
    score the capability reported.

    The vision fallback's reading is scored by ``document.visual.context@1``
    (``enrichment.formula_check``) with the same shared comparison, so both
    readings are judged by one rule (#1305).

    ``None`` is not a score: it means the capability observed nothing to
    compare -- no visible symbol on either side, or no hint sent. With
    text-layer text present and no score the reading has no evidence that it
    read the same formula, so it is refused exactly as a disagreeing one.

    A reading that agrees enough is still refused when it lost a word of the
    text layer (``missing_words``, #1274): the score counts single symbols, so
    "massa molar" read as ``\\max\\max`` hardly lowers it.

    ``rejected`` maps each refused method (``math.recognize#2``) to its
    agreement, ``None`` for no evidence; ``lost_words`` maps those refused only
    for their words to the words; ``agreement`` is the score of the accepted
    reading.
    """

    def __init__(self, text_layer: str, agreement_min: float) -> None:
        self.text_layer = text_layer
        self.agreement_min = agreement_min
        self.rejected: dict[str, float | None] = {}
        self.lost_words: dict[str, tuple[str, ...]] = {}
        self.agreement: float | None = None

    def refusals(self) -> dict[str, Any]:
        """What the formula's record says of the refused readings; empty without one."""
        refusals: dict[str, Any] = {}
        if self.rejected:
            refusals["rejected"] = self.rejected
        if self.lost_words:
            refusals["lost_words"] = {method: list(words) for method, words in self.lost_words.items()}
        return refusals

    def accept(self, method: str, latex: str, score: float | None) -> str:
        """``latex`` when ``score`` meets the threshold and no word is lost, else ``""``.

        ``score`` is the reading's agreement with the text layer:
        ``math.recognize@2``'s own ``text_layer_agreement`` for its candidates,
        and ``check_formula_reading``'s for the fallback's reading.
        """
        if not latex or not self.text_layer:
            return latex
        if score is None or score < self.agreement_min:
            self.rejected[method] = None if score is None else round(score, 3)
            return ""
        if lost := missing_words(latex, self.text_layer):
            self.rejected[method] = round(score, 3)
            self.lost_words[method] = lost
            return ""
        self.agreement = round(score, 3)
        return latex


def log_refused_readings(element: ManifestElement, gate: _TextLayerGate, page_number: int) -> None:
    """Log what ``gate`` refused for ``element``, with the agreement and the words lost."""
    if gate.rejected:
        logger.info(t(LOG_PDDL_FORMULA_TEXT_LAYER_DISAGREES).format(
            element_id=element.id, page=page_number, rejected=gate.rejected,
            lost_words=gate.lost_words,
        ))


def _first_agreeing_candidate(
    candidates: tuple[RecognitionCandidate, ...], gate: _TextLayerGate, method: str
) -> tuple[str, Any, int]:
    """``(latex, confidence, rank)`` of the first ranked candidate the gate accepts.

    Every candidate gets its turn at the gate before vision is paid: a
    lower-ranked one that agrees with the text layer is still a recognition of
    this crop. Refusals are recorded per rank (``math.recognize``,
    ``math.recognize#2``...). ``("", None, 1)`` when none is accepted.
    """
    for rank, candidate in enumerate(candidates, start=1):
        latex = gate.accept(
            method if rank == 1 else f"{method}#{rank}",
            candidate.latex,
            candidate.text_layer_agreement,
        )
        if latex:
            return latex, candidate.confidence, rank
    return "", None, 1


def _record_formula_recognition(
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
    equation_number: str | None = None,
) -> bool:
    """Fold a formula's recognition into it, or record why there is none; True when filled.

    :class:`_FormulaEnrichment` documents ``metadata["formula_recognition"]``.

    ``recognition`` is ``math.recognize@2``'s own answer, when the reading came
    from it: the equation number it separated and the provenance that produced
    it come from there, so the core neither splits an equation number nor
    derives a provider identity of its own. ``equation_number`` is the one
    separated from the vision model's reading. The source label still wins over
    the recognized one (``preserve_equation_number``'s rule): a number the
    extractor already delivered is not overwritten by OCR output.

    The record and the equation number are themselves content-derived (#982):
    the results of the old reading are invalidated before the new ones are
    written, so the invalidation cannot take them, and both are recorded for
    the final revision the step boundary checks.
    """
    before = content_revision(element)
    source_number = element.metadata.get("equation_number")
    log_refused_readings(element, gate, page_number)
    if not latex:
        if gate.rejected:
            element.metadata["formula_recognition"] = {"method": "text-layer", **gate.refusals()}
        return False
    record: dict[str, Any] = {"method": method, "confidence": confidence}
    if method == "math.recognize" and rank > 1:
        record["rank"] = rank
    record.update(gate.refusals())
    if recognition is None:
        element.text = latex
        recognized_number = _printable(equation_number)
    else:
        recognized_number = _record_recognition_provenance(
            element, record, recognition, latex=latex, rank=rank,
            source_number=source_number,
        )
    invalidate_derived_results(element, before=before)
    if gate.text_layer:
        # The replaced text exactly as the extractor delivered it.
        element.metadata["formula_text_layer"] = original_text
        record["text_agreement"] = gate.agreement
    if source_number is not None:
        element.metadata["equation_number"] = source_number
    elif recognized_number is not None:
        element.metadata["equation_number"] = recognized_number
    element.metadata["formula_recognition"] = record
    record_derived(element, "formula_recognition")
    if "equation_number" in element.metadata:
        record_derived(element, "equation_number")
    return True


def _record_recognition_provenance(
    element: ManifestElement,
    record: dict[str, Any],
    recognition: MathRecognition,
    *,
    latex: str,
    rank: int,
    source_number: str | None,
) -> str | None:
    """Keep the ``math.recognize@2`` evidence the reading came with, and its label.

    The equation number the provider separated is applied under the rule the
    local splitting used: the formula's text is the reading without the number,
    and ``metadata.equation_number`` records it only when the source did not
    already carry one (``source_number``, captured before the old reading's
    results were invalidated). A number that is not a safe printable identifier
    is not stored (``docstruct``'s own check), so metadata cannot inject TeX or
    HTML. The label is returned rather than written here: the caller writes it
    after the invalidation (#982).

    It describes one candidate, and the provider reports it once per document:
    it is applied only when it describes the reading the gate accepted -- the
    top-ranked candidate, or a lower-ranked one whose LaTeX is exactly the
    stripped reading. The gate accepts a lower rank when the top candidate
    disagrees with the text layer (``_first_agreeing_candidate``), and that
    reading must not be replaced by another candidate's text or label.

    ``provenance`` keeps what produced the reading -- ``cache_hit``, the
    provider and its version, ``recognition_mode`` and the shared algorithm
    version -- so a run can be audited and a stored reading invalidated when
    the provider changes. ``recognition_mode`` is the capability's own
    (``remote_ocr`` or ``cache_only``); the core's modes stay execution
    evidence and are not fabricated here.
    """
    number = recognition.equation_number
    stripped = number.get("stripped_latex") or ""
    label = number.get("label") or ""
    describes_reading = rank == 1 or stripped == latex
    element.text = (stripped or latex) if describes_reading else latex
    provenance = recognition.provenance
    record["provenance"] = {
        "capability": provenance.capability,
        "capability_version": provenance.capability_version,
        "provider": provenance.provider,
        "provider_version": provenance.provider_version,
        "docstruct_version": provenance.docstruct_version,
        "cache_hit": provenance.cache_hit,
        "recognition_mode": provenance.recognition_mode,
    }
    if (
        describes_reading
        and label
        and source_number is None
        and _PRINTABLE_EQUATION_NUMBER.fullmatch(label)
    ):
        return label
    return None


@dataclass(frozen=True)
class _MathReading:
    latex: str
    confidence: Any
    rank: int
    #: The capability's answer, kept for its equation number and provenance.
    recognition: MathRecognition | None = None
    #: The provider stated that the region holds no formula
    #: (``legitimate_absence``): a successful answer, and no fallback.
    absent: bool = False


class _MathRecognizer:
    """``math.recognize`` for one batch, whose outage is paid once.

    The first call is serialized and every other crop waits for its answer,
    so a batch that starts with the capability down pays the outage once
    instead of once per crop; after it succeeds, the remaining calls only read
    the flag and run concurrently. The first ``MathCapabilityUnavailable``
    turns ``available`` off for the rest of the batch. A provider that failed on
    one crop (``ToolboxProviderExecutionFailed``) is no outage: the error
    reaches that crop's caller and the other crops are still asked.

    A batch is one call of the step: one ``recognize-formulas`` obligation
    (#640, M3). A second obligation, for formulas found while the plan ran,
    probes again, deliberately: the replan comes after other steps, and the
    capability may have come back (#851 review).
    """

    def __init__(
        self,
        toolbox: ToolboxConfig,
        recognize: Callable[..., MathRecognition | None],
    ) -> None:
        self.toolbox = toolbox
        #: The Core's seam (``toolbox_math_tools.toolbox_recognize_formula``),
        #: passed in so the step keeps one patchable stand-in for the Toolbox.
        self.recognize_formula = recognize
        self.available = True
        self._probe = asyncio.Lock()
        self._ready = asyncio.Event()

    async def _call(
        self, crop: FormulaCrop, text_layer_hint: str | None
    ) -> MathRecognition | None:
        """One recognition call; an outage turns the flag off and means no answer.

        The crop travels by its artifact reference, so the rendered region is
        not downloaded and uploaded again; a saved crop, which has no artifact,
        is uploaded instead. ``text_layer_hint`` is what the capability scores
        every candidate against.
        """
        try:
            return await run_blocking(
                self.recognize_formula,
                crop.image,
                artifact_id=crop.artifact_id,
                text_layer_hint=text_layer_hint,
                toolbox=self.toolbox,
                raise_on_unavailable=True,
            )
        except MathCapabilityUnavailable as exc:
            self.available = False
            # The full message names the provider and its HTTP status; the
            # class alone ("ToolboxError") hides a failing sidecar.
            logger.warning(t(LOG_PDDL_FORMULA_RECOGNIZE_UNAVAILABLE).format(error=exc))
            return None

    async def recognize(
        self, crop: FormulaCrop, text_layer_hint: str | None
    ) -> MathRecognition | None:
        """One region's published recognition, unless the document found the outage."""
        if not self._ready.is_set():
            async with self._probe:
                if not self._ready.is_set():
                    try:
                        return await self._call(crop, text_layer_hint)
                    finally:
                        self._ready.set()
        if not self.available:
            return None
        return await self._call(crop, text_layer_hint)
