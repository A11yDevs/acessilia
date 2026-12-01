"""The causal pilot's formula readers: math.recognize and the vision model on a saved crop (#934 PR 3c-2).

The closed loop runs each reader as its own action (``execution.causal_actions``):
the planner, not this module, decides that the vision model reads a crop
math.recognize refused, through the facts and the costs. Each reading is
folded into the formula with the legacy step's records
(``pipeline.enrichment.formulas``: the text-layer gate,
``formula_recognition``, the picture reclassification), so the exports read
it as they read the step's.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.agents.vision_agent import VisionAgent
from acessilia_core.config import ToolboxConfig
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.enrichment.common import FORMULA_READING_REFUSED
from acessilia_core.pipeline.enrichment.formulas import (
    _first_agreeing_candidate,
    _formula_by_vision,
    _reclassify_formula_picture,
    _record_formula_recognition,
    _TextLayerGate,
)
from acessilia_core.toolbox.toolbox_math_tools import toolbox_recognize_formula
from docstruct.text.latex import bare_latex as normalize_latex

CropReading = Literal["recognized", "refused", "reclassified", "unanswered"]


def recognize_formula_crop(
    element: ManifestElement,
    image_bytes: bytes,
    page_number: int,
    *,
    toolbox: ToolboxConfig,
    agreement_min: float,
) -> CropReading:
    """``math.recognize`` on a formula's saved crop, folded into ``element``.

    ``recognized``: the first ranked candidate the text layer accepts became
    the formula's LaTeX (``_record_formula_recognition``). ``refused``: no
    candidate, or none the text layer accepts; the refusals are recorded under
    ``formula_reading_refused``, the crop is kept for another reader, and the
    formula's text is untouched. Raises ``MathCapabilityUnavailable`` when the
    capability could not serve.
    """
    original_text = element.text or ""
    gate = _TextLayerGate(normalize_latex(original_text), agreement_min)
    candidates = toolbox_recognize_formula(image_bytes, toolbox=toolbox, raise_on_unavailable=True)
    latex, confidence, rank = _first_agreeing_candidate(candidates, gate, "math.recognize")
    if not latex:
        refused = element.metadata.setdefault(FORMULA_READING_REFUSED, {})
        refused["math.recognize"] = dict(gate.rejected)
        return "refused"
    _record_formula_recognition(
        element, latex=latex, method="math.recognize", confidence=confidence, rank=rank,
        original_text=original_text, gate=gate, page_number=page_number,
    )
    return "recognized"


def fold_vision_formula_reading(
    manifest: ProcessingManifest,
    element: ManifestElement,
    image_bytes: bytes,
    page_number: int,
    output: VisionOutput,
    *,
    agreement_min: float,
) -> CropReading:
    """The vision model's answer about a formula crop, folded into ``element``.

    As the legacy fallback does: a sure description of something else turns
    the formula into a picture (``reclassified``); LaTeX the text layer accepts
    becomes the formula's (``recognized``). Anything else is a refusal for
    good (``refused``): the formula keeps its text layer and records it as a
    ``text-layer`` recognition, with every refused reading, so it leaves the
    pilot's goals for human review.
    """
    if output.kind == "description" and output.description.strip() and not output.classification_uncertain:
        _reclassify_formula_picture(manifest, element, output, image_bytes, source="recognition_fallback")
        return "reclassified"
    original_text = element.text or ""
    gate = _TextLayerGate(normalize_latex(original_text), agreement_min)
    latex = gate.accept("vision", normalize_latex(output.formula_latex or "")) if output.kind == "formula" else ""
    if latex:
        _record_formula_recognition(
            element, latex=latex, method="vision", confidence=output.confidence, rank=1,
            original_text=original_text, gate=gate, page_number=page_number,
        )
        return "recognized"
    rejected: dict[str, float | None] = {}
    for refusals in (element.metadata.get(FORMULA_READING_REFUSED) or {}).values():
        rejected.update(refusals)
    rejected.update(gate.rejected)
    element.metadata["formula_recognition"] = {"method": "text-layer", "rejected": rejected}
    return "refused"


class VisionReaderUnavailable(RuntimeError):
    """The vision model cannot serve a formula reading now (its breaker is open)."""


def vision_formula_reader(
    vision: VisionAgent, breaker: ProviderBreaker, *, total_pages: int, mode: str
) -> Callable[[bytes, int], VisionOutput | None]:
    """The vision model as a synchronous formula reader for the causal pilot.

    ``None`` when the model gave no answer; ``VisionReaderUnavailable`` when
    the shared breaker is open. Admission and shutdown errors of the model
    runner propagate (``ModelCallRejected``, ``ModelCallClosed``). Runs the
    model call through ``run_sync``: an async caller runs the loop in a worker
    thread (``run_blocking``).
    """
    from acessilia_sdk.runtime import run_sync

    def read(image_bytes: bytes, page_number: int) -> VisionOutput | None:
        if breaker.open:
            raise VisionReaderUnavailable("the vision provider's breaker is open")
        return run_sync(_formula_by_vision(vision, breaker, image_bytes, page_number, total_pages, mode))

    return read
