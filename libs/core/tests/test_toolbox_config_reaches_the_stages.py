"""Each stage and handler hands the run's ``ToolboxConfig`` down (ADR-0016, step 3).

``test_toolbox_config_reaches_the_factory.py`` checks that each helper builds
its client from the config it is given. These check the step above: that the
orchestrator, the stages, the handlers, the vision agent and the canonical
enricher give the helpers the run's config, and not one built from the
settings. The run's config is a distinct object, so only identity passes.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from core_config_support import (
    core_config,
    document_config,
    model_config,
    toolbox_config,
    vision_config,
)
from judge_support import judged
from pddl_support import build_element, build_manifest

from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.pipeline.enrichment import (
    formulas as formula_stage,
    pictures as picture_stage,
    tables as table_stage,
)
from acessilia_core.pipeline.handlers import (
    formula_recognition as formula_method,
    formula_regions as regions_method,
)
from acessilia_core.ports import RunPorts

#: The run's Toolbox config: its own object, unlike one built from the settings.
RUN = toolbox_config(retries=7)
VISION = vision_config(region_cache_enabled=False, retry_pass_delay_seconds=0)


def _vision(monkeypatch, *stages, seen):
    class Vision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            seen.append(("agent", toolbox))

        async def describe_region(self, **_kwargs):
            return None

    for stage in stages:
        monkeypatch.setattr(stage, "VisionAgent", Vision)


def _crop(image: bytes = b"png", artifact_id: str = "sha256:" + "a" * 64):
    """The crop the stage reads: bytes for the vision fallback and an artifact."""
    from acessilia_core.pipeline.formula_crop import FormulaCrop

    return FormulaCrop(image, 1, (0.0, 0.0, 100.0, 40.0), artifact_id=artifact_id)


def _no_reading():
    """What the seam answers for an image the Toolbox refused."""
    return None


@pytest.mark.asyncio
async def test_the_picture_stage_gives_its_agent_and_crops_the_run_config(monkeypatch) -> None:
    seen: list = []
    _vision(monkeypatch, picture_stage, seen=seen)

    def crop(*_args, toolbox):
        seen.append(("crop", toolbox))
        return _crop(), 1

    monkeypatch.setattr(picture_stage, "_extract_picture_bytes", crop)
    manifest = build_manifest([build_element("pic-1", "picture")], [])

    await picture_stage._enrich_picture_descriptions(
        manifest, Path("doc.pdf"), mode="medio", vision=VISION, toolbox=RUN,
        models=model_config(), region_cache=None
    )

    assert {kind for kind, _ in seen} == {"agent", "crop"}
    assert all(toolbox is RUN for _, toolbox in seen)


@pytest.mark.asyncio
async def test_the_table_stage_gives_its_crops_the_run_config(monkeypatch) -> None:
    seen: list = []

    class Data:
        def __init__(self, **_kwargs):
            pass

        async def process_region(self, **_kwargs):
            return None

    def crop(*_args, toolbox):
        seen.append(toolbox)
        return b"png", 1

    monkeypatch.setattr(table_stage, "DataAgent", Data)
    monkeypatch.setattr(table_stage, "_extract_picture_bytes", crop)
    manifest = build_manifest([build_element("t-1", "table", text="")], [])

    await table_stage._enrich_table_structures(
        manifest, Path("doc.pdf"), vision=VISION, toolbox=RUN,
        models=model_config(),
    )

    assert seen and all(toolbox is RUN for toolbox in seen)


@pytest.mark.asyncio
async def test_the_formula_classification_gives_its_agent_and_crops_the_run_config(
    monkeypatch,
) -> None:
    seen: list = []
    _vision(monkeypatch, formula_stage, seen=seen)

    def crop(*_args, toolbox, **_kwargs):
        seen.append(("crop", toolbox))
        return _crop(), 1

    monkeypatch.setattr(formula_stage, "_formula_recognition_crop", crop)
    manifest = build_manifest([build_element("f-1", "formula", text="x")], [])

    await formula_stage._classify_formula_regions(
        manifest, Path("doc.pdf"), mode="medio", vision=VISION, toolbox=RUN,
        breaker=ProviderBreaker(3),
        models=model_config(), region_cache=None
    )

    assert {kind for kind, _ in seen} == {"agent", "crop"}
    assert all(toolbox is RUN for _, toolbox in seen)


@pytest.mark.asyncio
async def test_the_formula_recognition_gives_its_agent_crops_and_recognizer_the_run_config(
    monkeypatch,
) -> None:
    seen: list = []
    _vision(monkeypatch, formula_stage, seen=seen)

    def crop(*_args, toolbox, **_kwargs):
        seen.append(("crop", toolbox))
        return _crop(), 1

    def recognize(image, *, toolbox, **_kwargs):
        seen.append(("recognize", toolbox))
        return _no_reading()

    monkeypatch.setattr(formula_stage, "_formula_recognition_crop", crop)
    monkeypatch.setattr(formula_stage, "toolbox_recognize_formula", recognize)
    manifest = build_manifest([build_element("f-1", "formula")], [])

    await formula_stage._enrich_formula_latex(
        manifest, Path("doc.pdf"), mode="medio", document=document_config(),
        vision=VISION, toolbox=RUN,
        models=model_config(), region_cache=None
    )

    assert {kind for kind, _ in seen} == {"agent", "crop", "recognize"}
    assert all(toolbox is RUN for _, toolbox in seen)


def test_a_formula_crop_renders_with_the_run_config(monkeypatch) -> None:
    from acessilia_core.manifest.models import BoundingBox, Provenance
    from docstruct.geometry.boxes import PageBox  # noqa: F401 - the type the box has

    seen: list = []

    def formula_crop(*_args, toolbox, **_kwargs):
        seen.append(toolbox)
        return SimpleNamespace(image=b"png")

    monkeypatch.setattr(formula_stage, "_toolbox_formula_crop", formula_crop)
    element = build_element("f-1", "formula")
    element.provenance = [Provenance(page_number=1, bbox=BoundingBox(
        left=10, top=20, right=90, bottom=70, coord_origin="TOPLEFT",
    ))]

    formula_stage._formula_recognition_crop(Path("doc.pdf"), element, toolbox=RUN)

    assert seen == [RUN]
    assert seen[0] is RUN


@pytest.mark.asyncio
async def test_the_orchestrator_gives_every_toolbox_stage_the_run_config(
    monkeypatch, tmp_path
) -> None:
    from pddl_support import build_orchestrator

    from acessilia_core.pipeline import preflight

    seen: dict[str, object] = {}

    def record(name):
        async def step(*_args, **kwargs):
            seen[name] = kwargs.get("toolbox")
        return step

    async def no_inspection(*_args, **_kwargs):
        return None

    async def no_marks(*_args, **_kwargs):
        return {"elements": 0, "marked": 0, "unmatched": 0}

    monkeypatch.setattr(regions_method, "_classify_formula_regions", record("_classify_formula_regions"))
    monkeypatch.setattr(formula_method, "_enrich_formula_latex", record("_enrich_formula_latex"))
    # The picture and table steps run inside the plan, as
    # ``picture-description`` (#640, M1) and ``table-enrichment`` (M2).
    from acessilia_core.pipeline.handlers import (
        pictures as picture_method,
        tables as table_method,
    )

    monkeypatch.setattr(picture_method, "_enrich_picture_descriptions", record("_enrich_picture_descriptions"))
    monkeypatch.setattr(table_method, "_enrich_table_structures", record("_enrich_table_structures"))
    monkeypatch.setattr(table_method, "_mark_table_inline_math", no_marks)
    monkeypatch.setattr(preflight, "inspect_source_media", no_inspection)
    manifest = build_manifest(
        [build_element("h", "heading", text="Title"), build_element("t", "table", text="a b"),
         build_element("p", "picture", text=""), build_element("f", "formula", text="x plus y")], []
    )
    orchestrator = build_orchestrator(max_replans=1)
    run_config = replace(core_config(), toolbox=RUN)
    orchestrator.information_structural = SimpleNamespace(process=lambda *a, **k: manifest)

    await orchestrator.execute(tmp_path / "doc.pdf", tmp_path, config=run_config, model_calls=current_model_calls(), ports=RunPorts.none())

    for name in ("_classify_formula_regions", "_enrich_picture_descriptions",
                 "_enrich_formula_latex", "_enrich_table_structures"):
        assert seen[name] is RUN, name


def test_the_judge_renders_and_asks_with_the_run_config(monkeypatch) -> None:
    from acessilia_core.pipeline import judge

    seen: list = []

    def render(*_args, toolbox):
        seen.append(("render", toolbox))
        return b"png"

    def ask(_image, _a, _b, *, toolbox):
        seen.append(("judge", toolbox))
        return judged({"pB": 0.1})

    monkeypatch.setattr(judge, "_render_page_png", render)
    monkeypatch.setattr(judge, "_judge_page", ask)
    manifest = build_manifest([build_element("p-1", "paragraph", text="x")], [])

    judge._judge_one_page(manifest, 1, "a", "b", "a", "b", toolbox=RUN)

    assert [kind for kind, _ in seen] == ["render", "judge"]
    assert all(toolbox is RUN for _, toolbox in seen)


def test_the_judge_handler_gives_the_judge_the_run_config(monkeypatch) -> None:
    from acessilia_core.pipeline.handlers import judge as judge_handlers

    seen: list = []

    def judge_one_page(*_args, toolbox):
        seen.append(toolbox)
        return {"content": "a", "choice": "a", "pB": 0.1}, None

    monkeypatch.setattr(judge_handlers, "_target_elements", lambda *_a: [
        SimpleNamespace(page_number=1)
    ])
    monkeypatch.setattr(
        judge_handlers,
        "_secondary_or_failure",
        lambda _m: (SimpleNamespace(provider="mineru", pages={1: []}, sizes={}), None),
    )
    monkeypatch.setattr(
        judge_handlers, "_judge_candidates", lambda *_a: ("a", "b", [{"id": "b"}])
    )
    monkeypatch.setattr(judge_handlers, "_candidate_texts", lambda *_a: ("x", "y"))
    monkeypatch.setattr(judge_handlers, "_judge_one_page", judge_one_page)
    monkeypatch.setattr(judge_handlers, "_judgement_result", lambda *_a, **_k: "result")
    monkeypatch.setattr(judge_handlers, "_page_elements", lambda *_a: [])

    comparison = SimpleNamespace(
        failure=None,
        pages=(
            SimpleNamespace(page_number=1, should_judge=True, reason="divergent"),
        ),
    )
    monkeypatch.setattr(
        judge_handlers, "compare_operation", lambda *_a, **_k: comparison
    )
    monkeypatch.setattr(judge_handlers, "decide", lambda *_a, **_k: None)

    config = replace(core_config(), toolbox=RUN)
    assert judge_handlers._handle_vlm_pairwise_judge_method(
        build_manifest([], []), "o-1", config=config, ports=RunPorts.none()
    ) == "result"
    assert seen == [RUN] and seen[0] is RUN


@pytest.mark.parametrize(
    ("handler", "helper"),
    [
        ("_handle_mathml_method", "toolbox_convert_latex"),
        ("_handle_latex_verbalizer_method", "toolbox_verbalize_latex"),
    ],
)
def test_the_math_handlers_call_the_toolbox_with_the_run_config(
    monkeypatch, handler, helper
) -> None:
    from acessilia_core.pipeline.handlers import formula as formula_handlers

    seen: list = []

    def call(_latex, *, toolbox):
        seen.append(toolbox)
        return "x"

    monkeypatch.setattr(formula_handlers, helper, call)
    monkeypatch.setattr(
        formula_handlers, "_formula_elements_for_obligation",
        lambda *_a: [build_element("f-1", "formula", text="$x$")],
    )

    getattr(formula_handlers, handler)(
        build_manifest([], []), "o-1", config=replace(core_config(), toolbox=RUN)
    )

    assert seen == [RUN] and seen[0] is RUN


def test_the_canonical_enricher_calls_the_toolbox_with_the_run_config(monkeypatch) -> None:
    from acessilia_core.pipeline import canonical_builder

    seen: list = []

    def convert(_latex, toolbox):
        seen.append(toolbox)
        return "<math/>"

    monkeypatch.setattr(canonical_builder, "latex_to_mathml", convert)

    canonical_builder._ToolboxMathEnricher(RUN).to_mathml("x")

    assert seen == [RUN] and seen[0] is RUN


def test_the_canonical_builder_refuses_to_enrich_without_a_toolbox_config() -> None:
    from acessilia_core.pipeline.canonical_builder import build_canonical_document

    with pytest.raises(TypeError, match="ToolboxConfig"):
        build_canonical_document("# Title\n\n$x$\n", title="Title")
