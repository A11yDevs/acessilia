"""The causal pilot's readers: rendering, math.recognize and the vision reader as actions (#934 PR 3c-2)."""

from __future__ import annotations

from pathlib import Path

import pytest
from causal_support import SearchPlanner
from core_config_support import default_core_config
from pddl_support import build_element, build_manifest

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.execution import causal_actions
from acessilia_core.execution.causal_actions import (
    ActionOutcome,
    CausalActionRegistry,
    FormulaSource,
    formula_action_registry,
)
from acessilia_core.execution.causal_loop import run_causal_loop
from acessilia_core.manifest.models import BoundingBox, Provenance
from acessilia_core.pipeline.enrichment import formula_readers
from acessilia_core.pipeline.enrichment.formula_readers import VisionReaderUnavailable
from acessilia_core.pipeline.formula_conversions import (
    document_variables,
    record_conversion,
)
from acessilia_core.planning.causal_formulas import observe_formulas
from acessilia_sdk.operations.formula import FormulaCrop
from acessilia_sdk.toolbox.errors import ToolboxInvalidInput, ToolboxTimeout

BOX = BoundingBox(left=10, top=10, right=90, bottom=40, coord_origin="TOPLEFT")
#: The text layer of the formula, and LaTeX that agrees with it.
TEXT_LAYER = "x y"
AGREEING = r"\frac{x}{y}"
READERS = frozenset({"pdf.render@2", "math.recognize@1", "vision.formula@1", "math.convert@1", "math.verbalize@1"})


def _formula(element_id="f1", *, text=TEXT_LAYER, reading_order=1, **metadata):
    element = build_element(element_id, "formula", text=text, metadata=metadata, reading_order=reading_order)
    element.page_number = 1
    element.provenance = [Provenance(page_number=1, bbox=BOX)]
    return element


def _vision(kind="formula", latex=AGREEING, description=""):
    return VisionOutput(kind=kind, formula_latex=latex, description=description, language="pt", confidence=0.8)


@pytest.fixture
def toolbox(monkeypatch):
    """A Toolbox stand-in: ``crops`` and ``candidates`` are what it answers, in call order."""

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
        answer = Toolbox.candidates.pop(0) if Toolbox.candidates else []
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(causal_actions, "_toolbox_formula_crop", crop)
    monkeypatch.setattr(formula_readers, "toolbox_recognize_formula", recognize)
    Toolbox.crops, Toolbox.candidates, Toolbox.calls = [], [], []
    return Toolbox


def _candidate(latex):
    return {"latex": latex, "confidence": None, "page": 1, "bbox": None}


def _registry(tmp_path, vision=None):
    return formula_action_registry(
        default_core_config(), source=FormulaSource(tmp_path / "source.pdf", tmp_path), vision=vision
    )


def _call(registry, binding, manifest, *ids):
    return registry[binding](manifest, ids or ("f1",))


def _cropped(tmp_path, element_id="f1", **metadata):
    crop = tmp_path / f"{element_id}.png"
    crop.write_bytes(b"png")
    return _formula(element_id, region_crop=str(crop), **metadata)


# --- the registry --------------------------------------------------------------------


def test_render_and_vision_are_registered_only_with_what_they_need(tmp_path):
    assert "pdf.render@2" not in formula_action_registry(default_core_config())
    assert "vision.formula@1" not in formula_action_registry(default_core_config())
    assert _registry(tmp_path, vision=lambda image, page: None).refs() == READERS


# --- pdf.render@2 ---------------------------------------------------------------------


def test_rendering_saves_the_crop_the_readers_read(tmp_path, toolbox):
    manifest = build_manifest([_formula()], [])
    assert observe_formulas(manifest, ["f1"])["f1"] == {"has-region", "awaits-math-reading"}
    assert _call(_registry(tmp_path), "pdf.render@2", manifest).status == "succeeded"
    saved = manifest.elements[0].metadata["region_crop"]
    assert saved.startswith(str(tmp_path / "artifacts" / "regions"))
    assert Path(saved).read_bytes() == b"png"
    assert observe_formulas(manifest, ["f1"])["f1"] == {"has-crop", "awaits-math-reading"}


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        pytest.param(FormulaCrop(None, 1, reason="a sliver"), "failed", id="no-crop"),
        pytest.param(ToolboxInvalidInput("box"), "failed", id="box-refused"),
        pytest.param(ToolboxTimeout("down"), "unavailable", id="outage"),
    ],
)
def test_a_crop_the_toolbox_cannot_make(tmp_path, toolbox, answer, status):
    toolbox.crops = [answer]
    manifest = build_manifest([_formula()], [])
    assert _call(_registry(tmp_path), "pdf.render@2", manifest).status == status
    assert "region_crop" not in manifest.elements[0].metadata


# --- math.recognize@1 -----------------------------------------------------------------


def test_math_recognize_reads_the_crop_as_the_legacy_step_records_it(tmp_path, toolbox):
    toolbox.candidates = [[_candidate(r"\alpha"), _candidate(AGREEING)]]
    manifest = build_manifest([_cropped(tmp_path)], [])
    assert _call(_registry(tmp_path), "math.recognize@1", manifest).status == "succeeded"
    element = manifest.elements[0]
    assert element.text == AGREEING and element.metadata["formula_text_layer"] == TEXT_LAYER
    assert element.metadata["formula_recognition"]["method"] == "math.recognize"
    assert element.metadata["formula_recognition"]["rank"] == 2
    assert observe_formulas(manifest, ["f1"])["f1"] == {"has-latex"}


@pytest.mark.parametrize(
    "answer", [pytest.param([], id="no-candidate"), pytest.param([_candidate(r"\alpha")], id="text-layer-refuses")]
)
def test_a_refusal_of_math_recognize_leaves_the_crop_to_another_reader(tmp_path, toolbox, answer):
    toolbox.candidates = [answer]
    manifest = build_manifest([_cropped(tmp_path)], [])
    assert _call(_registry(tmp_path), "math.recognize@1", manifest).status == "failed"
    element = manifest.elements[0]
    assert element.text == TEXT_LAYER and "formula_recognition" not in element.metadata
    assert "math.recognize" in element.metadata["formula_reading_refused"]
    assert observe_formulas(manifest, ["f1"])["f1"] == {"has-crop"}


def test_an_outage_of_math_recognize_is_unavailable(tmp_path, toolbox):
    from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable

    toolbox.candidates = [MathCapabilityUnavailable("math.recognize", ToolboxTimeout("down"))]
    manifest = build_manifest([_cropped(tmp_path)], [])
    outcome = _call(_registry(tmp_path), "math.recognize@1", manifest)
    assert outcome == ActionOutcome("unavailable", "LaTeX: ToolboxTimeout")
    assert "formula_reading_refused" not in manifest.elements[0].metadata


def test_an_unreadable_crop_is_forgotten_so_the_region_is_cropped_again(tmp_path, toolbox):
    manifest = build_manifest([_formula(region_crop=str(tmp_path / "gone.png"))], [])
    assert _call(_registry(tmp_path), "math.recognize@1", manifest).status == "failed"
    assert toolbox.calls == []
    assert observe_formulas(manifest, ["f1"])["f1"] == {"has-region", "awaits-math-reading"}


# --- vision.formula@1 -----------------------------------------------------------------


def test_the_vision_reader_reads_the_crop(tmp_path):
    seen = []
    manifest = build_manifest([_cropped(tmp_path)], [])
    registry = _registry(tmp_path, vision=lambda image, page: seen.append((image, page)) or _vision())
    assert _call(registry, "vision.formula@1", manifest).status == "succeeded"
    assert seen == [(b"png", 1)]
    assert manifest.elements[0].metadata["formula_recognition"]["method"] == "vision"
    assert observe_formulas(manifest, ["f1"])["f1"] == {"has-latex"}


def test_a_refusal_of_the_vision_reader_is_final_and_keeps_every_refusal(tmp_path):
    refused = {"math.recognize": {"math.recognize": 0.1}}
    manifest = build_manifest([_cropped(tmp_path, formula_reading_refused=refused)], [])
    registry = _registry(tmp_path, vision=lambda image, page: _vision(latex=r"\alpha"))
    assert _call(registry, "vision.formula@1", manifest).status == "failed"
    element = manifest.elements[0]
    assert element.text == TEXT_LAYER
    assert element.metadata["formula_recognition"] == {
        "method": "text-layer", "rejected": {"math.recognize": 0.1, "vision": 0.0},
    }
    assert observe_formulas(manifest, ["f1"])["f1"] == frozenset()


def test_a_drawing_the_vision_reader_describes_becomes_a_picture(tmp_path):
    manifest = build_manifest([_cropped(tmp_path)], [])
    registry = _registry(tmp_path, vision=lambda image, page: _vision(kind="description", description="a bar chart"))
    assert _call(registry, "vision.formula@1", manifest).status == "failed"
    assert manifest.elements[0].type == "picture"


def test_the_vision_reader_without_an_answer_or_down(tmp_path):
    manifest = build_manifest([_cropped(tmp_path)], [])
    assert _call(_registry(tmp_path, vision=lambda image, page: None), "vision.formula@1", manifest).status == "failed"
    assert set(manifest.elements[0].metadata) == {"region_crop"}

    def down(image, page):
        raise VisionReaderUnavailable("breaker open")

    assert _call(_registry(tmp_path, vision=down), "vision.formula@1", manifest) == ActionOutcome(
        "unavailable", "LaTeX by vision: breaker open"
    )


# --- the closed loop ------------------------------------------------------------------


def _converters(registry):
    def writer(key, value):
        def handler(manifest, element_ids):
            variables = document_variables(manifest)
            for element in manifest.elements:
                if element.id in element_ids:
                    element.metadata[key] = value
                    record_conversion(element, key, value, variables)
            return ActionOutcome("succeeded")

        return handler

    return CausalActionRegistry({
        **registry,
        "math.convert@1": writer("mathml", "<math><mi>x</mi></math>"),
        "math.verbalize@1": writer("verbalization", "x sobre y"),
    })


def _loop(manifest, registry, offered=READERS):
    return run_causal_loop(manifest, SearchPlanner(), registry, offered=offered, allow_degraded_delivery=False)


def test_the_loop_renders_and_recognizes_before_it_converts(tmp_path, toolbox):
    toolbox.candidates = [[_candidate(AGREEING)]]
    manifest = build_manifest([_formula()], [])
    report = _loop(manifest, _converters(_registry(tmp_path, vision=lambda image, page: pytest.fail("not asked"))))
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert [step.action for step in report.history[0].steps] == [
        "crop-formula-region", "recognize-formula", "convert-formula-to-mathml", "verbalize-formula", "deliver-formula"
    ]


def test_the_planner_turns_to_vision_once_math_recognize_refused_the_formula(tmp_path, toolbox):
    toolbox.candidates = [[_candidate(r"\alpha")]]
    manifest = build_manifest([_formula()], [])
    report = _loop(manifest, _converters(_registry(tmp_path, vision=lambda image, page: _vision())))
    assert report.outcome == "completed" and report.formulas == {"f1": "delivered"}
    assert report.calls == {
        "pdf.render@2": 1, "math.recognize@1": 1, "vision.formula@1": 1, "math.convert@1": 1, "math.verbalize@1": 1,
    }
    # One crop for both readers; the refusal spent math.recognize's budget once.
    assert toolbox.calls == ["crop", "recognize"] and report.replans == 1
    assert manifest.elements[0].metadata["formula_recognition"]["method"] == "vision"


def test_without_math_recognize_the_vision_reader_is_planned_directly(tmp_path, toolbox):
    manifest = build_manifest([_formula()], [])
    report = _loop(manifest, _converters(_registry(tmp_path, vision=lambda image, page: _vision())),
                   offered=READERS - {"math.recognize@1"})
    assert report.outcome == "completed" and report.replans == 0
    assert "math.recognize@1" not in report.calls and toolbox.calls == ["crop"]


def test_a_formula_no_reader_could_read_goes_to_review_and_the_others_are_delivered(tmp_path, toolbox):
    toolbox.candidates = [[_candidate(r"\alpha")]]
    manifest = build_manifest([_formula(), _formula("f2", text=AGREEING, reading_order=2)], [])
    report = _loop(manifest, _converters(_registry(tmp_path, vision=lambda image, page: _vision(latex=r"\alpha"))))
    assert report.outcome == "completed"
    assert report.formulas == {"f1": "needs-review", "f2": "delivered"}
    assert report.needs_review == ("f1",)
