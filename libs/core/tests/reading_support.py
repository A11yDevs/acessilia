"""Shared stand-ins for the causal pilot's reader tests (#934 PR 3c-2)."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest
from core_config_support import default_core_config
from pddl_support import build_element

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.execution import causal_actions
from acessilia_core.execution.causal_actions import (
    FormulaSource,
    formula_action_registry,
)
from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.pipeline.enrichment import formula_readers
from acessilia_core.pipeline.enrichment.common import FORMULA_READING_REFUSED
from acessilia_core.pipeline.enrichment.formula_evidence import (
    CROP_REF,
    crop_reference,
    crop_scope,
    refusal_record,
)
from acessilia_core.pipeline.formula_crop import FormulaCrop

BOX = BoundingBox(left=10, top=10, right=90, bottom=40, coord_origin="TOPLEFT")
#: The text layer of the formula, and LaTeX that agrees with it.
TEXT_LAYER = "x y"
AGREEING = r"\frac{x}{y}"
#: LaTeX with no markup a heuristic could see; ``latex_markup`` is the evidence.
PLAIN = "x = 1"
READERS = frozenset({"pdf.render@3", "math.recognize@2", "vision.formula@1", "math.convert@2", "math.verbalize@2"})


def formula(element_id="f1", *, text=TEXT_LAYER, reading_order=1, **metadata):
    element = build_element(element_id, "formula", text=text, metadata=metadata, reading_order=reading_order)
    element.page_number = 1
    element.provenance = [Provenance(page_number=1, bbox=BOX)]
    return element


#: The source digest ``build_manifest`` gives every manifest.
SOURCE = "a" * 64


def crop_path(element, content=b"png"):
    """Where ``pdf.render`` saves a crop of ``element``: a content-addressed artifact path."""
    return f"artifacts/regions/{crop_scope(SOURCE, element.id)}/{hashlib.sha256(content).hexdigest()}.png"


def with_crop(element, tmp_path, *, content=b"png", write=True):
    """Give ``element`` a crop under ``tmp_path`` (the run's data directory), as ``pdf.render`` records it."""
    relative = crop_path(element, content)
    crop = tmp_path / relative
    if write:
        crop.parent.mkdir(parents=True, exist_ok=True)
        crop.write_bytes(content)
    element.metadata["region_crop"] = str(crop)
    element.metadata[CROP_REF] = crop_reference(
        element, artifact_id=f"artifact-formula-crop-{element.id}", path=relative,
        sha256=hashlib.sha256(content).hexdigest(), source_sha256=SOURCE,
    )
    return element


def refuse(element, reader, rejected=None):
    """Record a refusal by ``reader`` of ``element`` as it is now."""
    refused = element.metadata.setdefault(FORMULA_READING_REFUSED, {})
    refused[reader] = refusal_record(element, reader, rejected or {}, SOURCE)
    return element


def cropped(tmp_path, element_id="f1", *, refused=None, **kwargs):
    element = with_crop(formula(element_id, **kwargs), tmp_path)
    for reader, rejected in (refused or {}).items():
        refuse(element, reader, rejected)
    return element


def vision(kind="formula", latex=AGREEING, description="", uncertain=False):
    return VisionOutput(
        kind=kind, formula_latex=latex, description=description, language="pt", confidence=0.8,
        classification_uncertain=uncertain,
    )


def candidate(latex):
    """What the pilot's stand-in says the provider read, as its provider would."""
    return {"latex": latex, "confidence": None}


def recognition(readings, text_layer_hint=None, *, outcome=None):
    """The published ``math-recognition@2`` document ``readings`` become.

    The Toolbox ranks, strips delimiters, separates the equation number and
    scores each candidate against the hint it was sent; the stand-in does the
    same here, with the same shared ``docstruct`` helpers.
    """
    from acessilia_sdk.toolbox.clients.math import (
        MathRecognition,
        RecognitionCandidate,
        RecognitionProvenance,
    )
    from docstruct.text.equations import split_equation_number
    from docstruct.text.latex import bare_latex, latex_text_agreement

    candidates = []
    number: dict[str, str] = {"label": "", "stripped_latex": ""}
    for entry in readings:
        reading = str(entry.get("latex") or "")
        if not reading.strip():
            continue
        expression, label = split_equation_number(bare_latex(reading))
        candidates.append(
            RecognitionCandidate(
                latex=expression,
                confidence=entry.get("confidence"),
                text_layer_agreement=(
                    None
                    if text_layer_hint is None
                    else latex_text_agreement(expression, text_layer_hint)
                ),
            )
        )
        if label and not number["label"]:
            number = {"label": label, "stripped_latex": expression}
    resolved = outcome or "recognized"
    if resolved == "legitimate_absence":
        candidates, number = [], {"label": "", "stripped_latex": ""}
    return MathRecognition(
        outcome=resolved,
        candidates=tuple(candidates),
        equation_number=number,
        provenance=RecognitionProvenance(
            capability="math.recognize",
            capability_version=2,
            provider="rapid-latex-ocr",
            provider_version="1.0.4",
            docstruct_version="0.6.2",
            cache_hit=False,
            recognition_mode="remote_ocr",
        ),
    )


def registry(tmp_path, reader=None):
    return formula_action_registry(
        default_core_config(), source=FormulaSource(tmp_path / "source.pdf", tmp_path), vision=reader
    )


def call(handlers, binding, manifest, *ids):
    return handlers[binding](manifest, ids or ("f1",))


@pytest.fixture
def toolbox(monkeypatch):
    """A Toolbox stand-in: ``crops`` and ``candidates`` are what it answers, in call order.

    An answer that is a list in ``candidates`` is the provider's readings, which
    become the published recognition document; an exception is raised. With no
    ``candidates`` left, math.recognize answers with the formula's own text.
    """

    class Toolbox:
        crops: list = []
        candidates: list = []
        calls: list = []

    def crop(source, page_number, box, **kwargs):
        Toolbox.calls.append("crop")
        answer = Toolbox.crops.pop(0) if Toolbox.crops else FormulaCrop(b"png", page_number)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def recognize(
        image_bytes, *, artifact_id=None, text_layer_hint=None, toolbox, raise_on_unavailable
    ):
        Toolbox.calls.append("recognize")
        assert image_bytes == b"png" and raise_on_unavailable
        answer = Toolbox.candidates.pop(0) if Toolbox.candidates else [candidate(AGREEING)]
        if isinstance(answer, Exception):
            raise answer
        # ``None`` stands for an image the Toolbox refused: no document to read.
        return None if answer is None else recognition(answer, text_layer_hint)

    monkeypatch.setattr(causal_actions, "_toolbox_formula_crop", crop)
    monkeypatch.setattr(formula_readers, "toolbox_recognize_formula", recognize)
    Toolbox.crops, Toolbox.candidates, Toolbox.calls = [], [], []
    return Toolbox


def crops_never_written(tmp_path):
    """A ``write_atomic_artifact`` that records a crop artifact but writes no file: a crop lost every time."""
    content = b"png"

    def write(*args, scope, **kwargs):
        relative = f"artifacts/regions/{scope}/{hashlib.sha256(content).hexdigest()}.png"
        return SimpleNamespace(id="artifact-formula-crop-lost", path=str(tmp_path / relative),
                               sha256=hashlib.sha256(content).hexdigest())

    return write
