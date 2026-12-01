"""Shared stand-ins for the causal pilot's reader tests (#934 PR 3c-2)."""

from __future__ import annotations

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


def cropped(tmp_path, element_id="f1", **kwargs):
    crop = tmp_path / f"{element_id}.png"
    crop.write_bytes(b"png")
    return formula(element_id, region_crop=str(crop), **kwargs)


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
