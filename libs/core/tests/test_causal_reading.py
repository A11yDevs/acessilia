"""The causal pilot's readers as handlers: rendering, math.recognize and the vision reader (#934 PR 3c-2)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from assembly_support import element_block
from core_config_support import default_core_config
from pddl_support import build_manifest
from reading_support import (
    AGREEING,
    PLAIN,
    READERS,
    SOURCE,
    TEXT_LAYER,
    call,
    candidate,
    crop_path,
    cropped,
    formula,
    registry,
    vision,
    with_crop,
)
from visual_context_support import unavailable

from acessilia_core.agents.model_calls import ModelCallClosed, ModelCallRejected
from acessilia_core.agents.salvage import RegionOwner
from acessilia_core.execution.causal_actions import (
    ActionOutcome,
    CausalCallInterrupted,
    formula_action_registry,
)
from acessilia_core.manifest.derived import content_revision
from acessilia_core.pipeline.enrichment import formula_readers
from acessilia_core.pipeline.enrichment.formula_evidence import forget_failures
from acessilia_core.pipeline.enrichment.formula_readers import (
    ReaderUnavailable,
    vision_formula_reader,
)
from acessilia_core.pipeline.formula_crop import FormulaCrop
from acessilia_core.planning.causal_formulas import (
    core_capability_refs,
    observe_formulas,
    pilot_formulas,
)
from acessilia_core.planning.toolbox_gate import capability_ref
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.toolbox.errors import (
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderExecutionFailed,
    ToolboxProviderOutputInvalid,
    ToolboxTimeout,
    ToolboxUnsupportedMediaType,
)


def _facts(manifest, element_id="f1"):
    return observe_formulas(manifest, [element_id])[element_id]


# --- the registry --------------------------------------------------------------------


def test_render_and_vision_are_registered_only_with_what_they_need(tmp_path):
    assert "pdf.render@3" not in formula_action_registry(default_core_config())
    assert "vision.formula@1" not in formula_action_registry(default_core_config())
    assert registry(tmp_path, reader=lambda image, page: None).refs() == READERS


def test_the_vision_reader_ref_comes_from_its_fragment_not_from_the_sdk():
    # capability_ref knows only the SDK's capabilities: a bare name would offer nothing.
    assert capability_ref("vision.formula") == "vision.formula"
    assert core_capability_refs() == {"vision.formula@1"}


# --- pdf.render@2 ---------------------------------------------------------------------


def test_rendering_saves_the_crop_the_readers_read(tmp_path, toolbox):
    manifest = build_manifest([formula()], [])
    assert _facts(manifest) == {"has-region", "awaits-math-reading"}
    assert call(registry(tmp_path), "pdf.render@3", manifest).status == "succeeded"
    saved = manifest.elements[0].metadata["region_crop"]
    assert saved.startswith(str(tmp_path / "artifacts" / "regions"))
    assert Path(saved).read_bytes() == b"png"
    assert _facts(manifest) == {"has-crop", "awaits-math-reading"}


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(FormulaCrop(None, 1, reason="a sliver"), id="no-crop"),
        pytest.param(ToolboxInvalidInput("box"), id="box-refused"),
        pytest.param(ToolboxUnsupportedMediaType("tiff"), id="media-refused"),
        pytest.param(ValueError("not renderable"), id="source-refused"),
    ],
)
def test_a_box_the_renderer_refuses_is_declined_and_leaves_the_goals(tmp_path, toolbox, answer):
    toolbox.crops = [answer]
    manifest = build_manifest([formula()], [])
    assert call(registry(tmp_path), "pdf.render@3", manifest).status == "declined"
    element = manifest.elements[0]
    assert "region_crop" not in element.metadata and "pdf.render" in element.metadata["formula_reading_refused"]
    assert _facts(manifest) == frozenset() and pilot_formulas(manifest) == []


def test_a_missing_source_fails_the_crop_instead_of_ending_the_job(tmp_path, toolbox):
    toolbox.crops = [FileNotFoundError("source.pdf")]
    manifest = build_manifest([formula()], [])
    assert call(registry(tmp_path), "pdf.render@3", manifest).status == "failed"
    assert _facts(manifest) == {"has-region", "awaits-math-reading"}


def test_a_toolbox_outage_is_unavailable_with_its_detail(tmp_path, toolbox):
    toolbox.crops = [ToolboxTimeout("the render took too long")]
    outcome = call(registry(tmp_path), "pdf.render@3", build_manifest([formula()], []))
    assert outcome.status == "unavailable" and "the render took too long" in outcome.message


def test_a_provider_output_invalid_crop_is_not_unavailable_but_escapes(tmp_path, toolbox):
    # ADR-0040: a contract violation on the render's own output is a defect,
    # not an outage; wrapping it as "unavailable" would withdraw pdf.render
    # from the causal catalogue for the rest of the job.
    toolbox.crops = [ToolboxProviderOutputInvalid("bad schema")]
    with pytest.raises(ToolboxProviderOutputInvalid):
        call(registry(tmp_path), "pdf.render@3", build_manifest([formula()], []))


def test_a_cancelled_crop_is_not_unavailable_but_escapes(tmp_path, toolbox):
    # ADR-0035/#1082: cancellation is a terminal outcome, not provider
    # unavailability; wrapping it as ReaderUnavailable would withdraw
    # pdf.render from the causal catalogue instead of letting it propagate.
    toolbox.crops = [ToolboxOperationCancelled("operation_cancelled")]
    with pytest.raises(ToolboxOperationCancelled):
        call(registry(tmp_path), "pdf.render@3", build_manifest([formula()], []))
    # No fallback: math.recognize (and, transitively, any vision call) never ran.
    assert toolbox.calls == ["crop"]


# --- math.recognize@1 -----------------------------------------------------------------


def test_math_recognize_reads_the_crop_as_the_legacy_step_records_it(tmp_path, toolbox):
    toolbox.candidates = [[candidate(r"\alpha"), candidate(AGREEING)]]
    manifest = build_manifest([cropped(tmp_path, formula_recognition_failure="model_failed")], [])
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "succeeded"
    element = manifest.elements[0]
    assert element.text == AGREEING and element.metadata["formula_text_layer"] == TEXT_LAYER
    assert element.metadata["formula_recognition"]["method"] == "math.recognize"
    assert element.metadata["formula_recognition"]["rank"] == 2
    assert "formula_recognition_failure" not in element.metadata
    assert _facts(manifest) == {"has-latex"}


@pytest.mark.parametrize("text", [PLAIN, "2^8", "a b = c"])
def test_an_accepted_reading_without_markup_is_latex(tmp_path, toolbox, text):
    toolbox.candidates = [[candidate(text)]]
    manifest = build_manifest([cropped(tmp_path, text=text)], [])
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "succeeded"
    recognition = manifest.elements[0].metadata["formula_recognition"]
    assert recognition["revision"] == content_revision(manifest.elements[0])
    assert "latex_markup" not in manifest.elements[0].metadata
    assert _facts(manifest) == {"has-latex"} and pilot_formulas(manifest) == manifest.elements


def test_a_reading_is_a_new_content_even_when_its_text_is_the_same(tmp_path, toolbox):
    # The extractor's MathML belongs to the text layer, not to the reading:
    # the action's effect drops it, and so does the handler.
    toolbox.candidates = [[candidate(PLAIN)]]
    manifest = build_manifest([cropped(tmp_path, text=PLAIN, mathml="<math>old</math>")], [])
    assert "has-mathml" in _facts(manifest)
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "succeeded"
    assert manifest.elements[0].text == PLAIN and "mathml" not in manifest.elements[0].metadata
    assert _facts(manifest) == {"has-latex"}


@pytest.mark.parametrize(
    "answer", [pytest.param([], id="no-candidate"), pytest.param([candidate(r"\alpha")], id="text-layer-refuses")]
)
def test_a_refusal_of_math_recognize_is_declined_and_leaves_the_crop_to_another_reader(tmp_path, toolbox, answer):
    toolbox.candidates = [answer]
    manifest = build_manifest([cropped(tmp_path)], [])
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "declined"
    element = manifest.elements[0]
    assert element.text == TEXT_LAYER and "formula_recognition" not in element.metadata
    assert "math.recognize" in element.metadata["formula_reading_refused"]
    assert _facts(manifest) == {"has-crop"}


def _failed_reading(tmp_path, toolbox, **kwargs):
    toolbox.candidates = [ToolboxProviderExecutionFailed("no_formula_recognized")]
    manifest = build_manifest([cropped(tmp_path, **kwargs)], [])
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "declined"
    return manifest


def test_a_provider_that_failed_on_the_crop_is_neither_a_refusal_nor_an_outage(tmp_path, toolbox):
    manifest = _failed_reading(tmp_path, toolbox)
    element = manifest.elements[0]
    assert element.text == TEXT_LAYER and "formula_recognition" not in element.metadata
    assert "formula_reading_refused" not in element.metadata
    record = element.metadata["formula_reading_failed"]["math.recognize"]
    assert record["provider"] == "pp-formulanet"
    assert element.metadata["formula_recognition_failure"] == "recognizer_failed"
    assert _facts(manifest) == {"has-crop"}
    # The record stays in the run: the canonical document never carries it.
    assert "formula_reading_failed" not in element_block(element)["metadata"]


@pytest.mark.parametrize("change", [
    lambda manifest, record: record.update(source_sha256="b" * 64),
    lambda manifest, record: record.update(crop_sha256="b" * 64),
    lambda manifest, record: record.update(provider=None),
    lambda manifest, record: setattr(manifest.elements[0], "text", "another content"),
    lambda manifest, record: forget_failures(manifest, "math.recognize", "rapid-latex-ocr"),
], ids=["source", "crop", "no-provider", "content", "provider"])
def test_a_failure_counts_only_for_what_it_was_about(tmp_path, toolbox, change):
    manifest = _failed_reading(tmp_path, toolbox)
    forget_failures(manifest, "math.recognize", "pp-formulanet")
    assert "awaits-math-reading" not in _facts(manifest)
    change(manifest, manifest.elements[0].metadata["formula_reading_failed"]["math.recognize"])
    assert "awaits-math-reading" in _facts(manifest)


def test_a_manifest_without_a_failure_is_not_changed_by_forgetting_them(tmp_path):
    manifest = build_manifest([cropped(tmp_path)], [])
    before = manifest.model_dump_json()
    forget_failures(manifest, "math.recognize", "rapid-latex-ocr")
    assert manifest.model_dump_json() == before


@pytest.mark.parametrize("output, status", [
    (vision(latex=PLAIN), "succeeded"),
    (vision(kind="description", description="a bar chart"), "declined"),
], ids=["same-text", "drawing"])
def test_a_formula_another_reader_answered_does_not_keep_the_failure(tmp_path, toolbox, output, status):
    manifest = _failed_reading(tmp_path, toolbox, text=PLAIN)
    handlers = registry(tmp_path, reader=lambda image, page: output)
    assert call(handlers, "vision.formula@1", manifest).status == status
    assert "formula_reading_failed" not in manifest.elements[0].metadata


def test_a_malformed_refusal_record_is_read_as_none(tmp_path, toolbox):
    toolbox.candidates = [[]]
    manifest = build_manifest([cropped(tmp_path, formula_reading_refused="junk")], [])
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "declined"
    assert manifest.elements[0].metadata["formula_reading_refused"]["math.recognize"]["rejected"] == {}
    assert set(manifest.elements[0].metadata["formula_reading_refused"]) == {"math.recognize"}


def test_an_outage_of_math_recognize_is_unavailable(tmp_path, toolbox):
    toolbox.candidates = [MathCapabilityUnavailable("math.recognize", ToolboxTimeout("down"))]
    manifest = build_manifest([cropped(tmp_path)], [])
    assert call(registry(tmp_path), "math.recognize@2", manifest) == ActionOutcome(
        "unavailable", "LaTeX: ToolboxTimeout"
    )
    assert "formula_reading_refused" not in manifest.elements[0].metadata


@pytest.mark.parametrize(
    "spoil",
    [
        pytest.param(lambda path: path.unlink(), id="missing"),
        pytest.param(lambda path: path.write_bytes(b"another image"), id="digest-mismatch"),
    ],
)
def test_a_crop_that_is_not_the_recorded_one_is_declined_and_forgotten(tmp_path, toolbox, spoil):
    manifest = build_manifest([cropped(tmp_path)], [])
    spoil(tmp_path / crop_path(manifest.elements[0]))
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "declined"
    assert toolbox.calls == []
    assert {"region_crop", "region_crop_ref"}.isdisjoint(manifest.elements[0].metadata)
    assert _facts(manifest) == {"has-region", "awaits-math-reading"}


def test_a_crop_outside_the_data_directory_is_not_read(tmp_path, toolbox):
    data_dir = tmp_path / "run"
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"png")
    element = with_crop(formula(), data_dir, write=False)
    # A symbolic link inside the data directory that leads out of it.
    link = data_dir / crop_path(element)
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)
    manifest = build_manifest([element], [])
    assert call(registry(data_dir), "math.recognize@2", manifest).status == "declined"
    assert toolbox.calls == [] and "region_crop_ref" not in manifest.elements[0].metadata


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(RuntimeError("Symlink loop"), id="link-loop"),
        pytest.param(ValueError("embedded null byte"), id="malformed-path"),
        pytest.param(PermissionError("denied"), id="os-error"),
    ],
)
def test_a_crop_path_that_cannot_be_resolved_is_declined_not_an_error(tmp_path, toolbox, monkeypatch, failure):
    manifest = build_manifest([cropped(tmp_path)], [])
    real = Path.resolve

    def resolve(self, *args, **kwargs):
        if self.name.endswith(".png"):
            raise failure
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve)
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "declined"
    assert "region_crop_ref" not in manifest.elements[0].metadata


def test_a_symlink_loop_is_declined_not_an_error(tmp_path, toolbox):
    element = with_crop(formula(), tmp_path, write=False)
    link = tmp_path / crop_path(element)
    link.parent.mkdir(parents=True)
    link.symlink_to(link)
    manifest = build_manifest([element], [])
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "declined"


def test_rendering_records_a_confined_content_addressed_reference(tmp_path, toolbox):
    manifest = build_manifest([formula()], [])
    assert call(registry(tmp_path), "pdf.render@3", manifest).status == "succeeded"
    element = manifest.elements[0]
    ref = element.metadata["region_crop_ref"]
    digest = hashlib.sha256(b"png").hexdigest()
    assert ref["path"].startswith("artifacts/regions/") and ref["path"].endswith(f"/{digest}.png")
    assert not Path(ref["path"]).is_absolute() and (tmp_path / ref["path"]).read_bytes() == b"png"
    assert ref["sha256"] == digest and ref["artifact_id"].startswith("artifact-formula-crop-")
    assert ref["source_sha256"] == SOURCE and ref["revision"] == content_revision(element)
    assert ref["region"] == {"page": 1, "bbox": element.provenance[0].bbox.model_dump(mode="json")}


def test_a_legacy_crop_path_alone_is_declined_so_the_region_is_cropped_again(tmp_path, toolbox):
    # The file exists: the reader still does not read it, since no reference is about the formula.
    legacy = tmp_path / "legacy.png"
    legacy.write_bytes(b"png")
    manifest = build_manifest([formula(region_crop=str(legacy))], [])
    assert call(registry(tmp_path), "math.recognize@2", manifest).status == "declined"
    assert toolbox.calls == [] and "region_crop" not in manifest.elements[0].metadata
    assert _facts(manifest) == {"has-region", "awaits-math-reading"}


# --- vision.formula@1 -----------------------------------------------------------------


def test_the_vision_reader_reads_the_crop(tmp_path):
    seen = []
    manifest = build_manifest([cropped(tmp_path)], [])
    handlers = registry(tmp_path, reader=lambda image, page: seen.append((image, page)) or vision())
    assert call(handlers, "vision.formula@1", manifest).status == "succeeded"
    assert seen == [(b"png", 1)]
    assert manifest.elements[0].metadata["formula_recognition"]["method"] == "vision"
    assert _facts(manifest) == {"has-latex"}


def test_a_vision_reading_without_markup_is_latex(tmp_path):
    manifest = build_manifest([cropped(tmp_path, text="x + y")], [])
    handlers = registry(tmp_path, reader=lambda image, page: vision(latex="x + y"))
    assert call(handlers, "vision.formula@1", manifest).status == "succeeded"
    assert _facts(manifest) == {"has-latex"}


def test_a_vision_reading_the_toolbox_could_not_compare_is_no_answer(tmp_path, visual_context):
    visual_context.fail_with = unavailable()
    manifest = build_manifest([cropped(tmp_path)], [])
    before = manifest.elements[0].model_copy(deep=True)
    outcome = call(registry(tmp_path, reader=lambda image, page: vision()), "vision.formula@1", manifest)
    assert outcome.status not in ("succeeded", "declined")
    assert manifest.elements[0].text == before.text
    assert "formula_recognition" not in manifest.elements[0].metadata


def test_a_vision_reading_after_a_math_refusal_keeps_every_refused_reading(tmp_path):
    refused = {"math.recognize": {"math.recognize": 0.1}}
    manifest = build_manifest([cropped(tmp_path, refused=refused)], [])
    assert call(registry(tmp_path, reader=lambda image, page: vision()), "vision.formula@1", manifest).status == (
        "succeeded"
    )
    assert manifest.elements[0].metadata["formula_recognition"]["rejected"] == {"math.recognize": 0.1}


def test_a_refusal_of_the_vision_reader_is_final_and_keeps_every_refusal(tmp_path):
    refused = {"math.recognize": {"math.recognize": 0.1}}
    manifest = build_manifest([cropped(tmp_path, refused=refused)], [])
    handlers = registry(tmp_path, reader=lambda image, page: vision(latex=r"\alpha"))
    assert call(handlers, "vision.formula@1", manifest).status == "declined"
    element = manifest.elements[0]
    assert element.text == TEXT_LAYER
    assert element.metadata["formula_recognition"] == {
        "method": "text-layer", "rejected": {"math.recognize": 0.1, "vision": 0.0},
    }
    assert _facts(manifest) == frozenset() and pilot_formulas(manifest) == []


def test_a_drawing_the_vision_reader_describes_becomes_a_picture(tmp_path):
    manifest = build_manifest([cropped(tmp_path)], [])
    handlers = registry(tmp_path, reader=lambda image, page: vision(kind="description", description="a bar chart"))
    assert call(handlers, "vision.formula@1", manifest).status == "declined"
    assert manifest.elements[0].type == "picture"


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(None, id="no-answer"),
        pytest.param(vision(kind="description", description="a chart?", uncertain=True), id="uncertain"),
    ],
)
def test_no_usable_vision_answer_fails_and_records_nothing(tmp_path, answer):
    manifest = build_manifest([cropped(tmp_path)], [])
    assert call(registry(tmp_path, reader=lambda image, page: answer), "vision.formula@1", manifest).status == (
        "failed"
    )
    assert set(manifest.elements[0].metadata) == {"region_crop", "region_crop_ref"}


def test_the_vision_reader_down_is_unavailable(tmp_path):
    def down(image, page):
        raise ReaderUnavailable("breaker open")

    assert call(registry(tmp_path, reader=down), "vision.formula@1", build_manifest([cropped(tmp_path)], [])) == (
        ActionOutcome("unavailable", "LaTeX by vision: breaker open")
    )


def test_a_closed_model_runner_interrupts_the_job(tmp_path):
    def closed(image, page):
        raise ModelCallClosed("shutting down")

    with pytest.raises(CausalCallInterrupted):
        call(registry(tmp_path, reader=closed), "vision.formula@1", build_manifest([cropped(tmp_path)], []))


# --- the vision model's adapter -----------------------------------------------------------


@pytest.fixture
def model(monkeypatch):
    """The vision model call behind the adapter: ``answers`` in call order."""
    answers: list = []

    async def describe(vision_agent, breaker, image_bytes, page_number, total_pages, mode, *, owner):
        assert owner.target_id.startswith("crop:") and not owner.is_element
        answer = answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(formula_readers, "_formula_by_vision", describe)
    return answers


def _reader(open_breaker=False):
    return vision_formula_reader(
        object(), SimpleNamespace(open=open_breaker), total_pages=1, mode="fast",
        owner=lambda region: RegionOwner(build_manifest([], []), region, is_element=False),
    )


def test_the_adapter_returns_the_model_answer(model):
    model.append(vision())
    assert _reader()(b"png", 1) == vision()


def test_the_adapter_reads_admission_pressure_as_no_answer(model):
    model.append(ModelCallRejected("capacity full"))
    assert _reader()(b"png", 1) is None


def test_the_adapter_lets_a_shutdown_through(model):
    model.append(ModelCallClosed("closed"))
    with pytest.raises(ModelCallClosed):
        _reader()(b"png", 1)


def test_the_adapter_is_unavailable_while_the_breaker_is_open(model):
    with pytest.raises(ReaderUnavailable, match="breaker"):
        _reader(open_breaker=True)(b"png", 1)
    assert model == []
