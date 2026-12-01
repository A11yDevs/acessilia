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
from acessilia_sdk.operations.formula import FormulaCrop

BOX = BoundingBox(left=10, top=10, right=90, bottom=40, coord_origin="TOPLEFT")
#: The text layer of the formula, and LaTeX that agrees with it.
TEXT_LAYER = "x y"
AGREEING = r"\frac{x}{y}"
#: LaTeX with no markup a heuristic could see; ``latex_markup`` is the evidence.
PLAIN = "x = 1"
READERS = frozenset({"pdf.render@2", "math.recognize@1", "vision.formula@1", "math.convert@1", "math.verbalize@1"})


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
    return {"latex": latex, "confidence": None, "page": 1, "bbox": None}


def registry(tmp_path, reader=None):
    return formula_action_registry(
        default_core_config(), source=FormulaSource(tmp_path / "source.pdf", tmp_path), vision=reader
    )


def call(handlers, binding, manifest, *ids):
    return handlers[binding](manifest, ids or ("f1",))


@pytest.fixture
def toolbox(monkeypatch):
    """A Toolbox stand-in: ``crops`` and ``candidates`` are what it answers, in call order.

    An answer that is a list in ``candidates`` is a reading; an exception is raised.
    With no ``candidates`` left, math.recognize answers with the formula's own text.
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

    def recognize(image_bytes, *, toolbox, raise_on_unavailable):
        Toolbox.calls.append("recognize")
        assert image_bytes == b"png" and raise_on_unavailable
        answer = Toolbox.candidates.pop(0) if Toolbox.candidates else [candidate(AGREEING)]
        if isinstance(answer, Exception):
            raise answer
        return answer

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
