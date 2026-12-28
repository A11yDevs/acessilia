"""Extractor formula labels are checked before mathematical recognition."""
from pathlib import Path

import pytest
from assembly_support import element_block
from core_config_support import (
    document_config,
    model_config,
    toolbox_config,
    vision_config,
)
from pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    install_formula_recognizer,
)

from acessilia_core.agents.model_calls import ModelCallRejected
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.agents.provider_breaker import ProviderBreaker
from acessilia_core.pipeline.enrichment import (
    formulas as formula_stage,
    pictures as picture_stage,
)
from acessilia_core.pipeline.handlers import review as review_handlers


def manifest_for(text=None):
    element = build_element("element-1", "formula", text=text)
    obligation = build_obligation(
        "verbalize-formula", [element.id], ["mathml", "latex-verbalizer", "human-review"],
    )
    return build_manifest([element], [obligation])


def install_vision(monkeypatch, output):
    calls = []

    class Vision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, **kwargs):
            calls.append(kwargs)
            return output

    monkeypatch.setattr(formula_stage, "VisionAgent", Vision)
    monkeypatch.setattr(picture_stage, "VisionAgent", Vision)
    monkeypatch.setattr(formula_stage, "_formula_recognition_crop", lambda *a, **k: (_crop(), 1))
    return calls


def _crop(image: bytes = b"crop", artifact_id: str = "sha256:" + "a" * 64):
    """The crop the stage reads: bytes for the vision model and an artifact."""
    from acessilia_core.pipeline.formula_crop import FormulaCrop

    return FormulaCrop(image, 1, (0.0, 0.0, 100.0, 40.0), artifact_id=artifact_id)


@pytest.mark.asyncio
async def test_drawing_is_reclassified_and_description_is_not_requested_twice(monkeypatch):
    manifest = manifest_for("extractor placeholder")
    calls = install_vision(monkeypatch, VisionOutput(
        kind="description", description="A ring with labelled oxygen atoms.", language="en", confidence=0.9,
    ))
    breaker = ProviderBreaker(3)
    await formula_stage._classify_formula_regions(manifest, Path("source.pdf"), mode="medio", breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    def unexpected(*args, **kwargs):
        pytest.fail("A drawing must never reach mathematical recognition")

    install_formula_recognizer(monkeypatch, unexpected)
    await formula_stage._enrich_formula_latex(manifest, Path("source.pdf"), mode="medio", document=document_config(), breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    await picture_stage._enrich_picture_descriptions(manifest, Path("source.pdf"), mode="medio", breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    element = manifest.elements[0]
    assert element.type == "picture"
    assert element.text == "A ring with labelled oxygen atoms."
    assert element.metadata["original_type"] == "formula"
    assert element.metadata["original_text"] == "extractor placeholder"
    assert element.metadata["vision_description_complete"] is True
    assert [o.kind for o in manifest.obligations] == ["describe-image"]
    assert len(calls) == 1
    assert element_block(element)["alt_text"] == element.text


@pytest.mark.asyncio
async def test_mathematical_formula_still_uses_math_recognize(monkeypatch):
    manifest = manifest_for()
    calls = install_vision(monkeypatch, VisionOutput(kind="formula", formula_latex="x=1", language="und", confidence=0.9))
    recognized = []

    def recognize(image, **kwargs):
        recognized.append(image)
        return [{"latex": r"x=\frac{a}{b}", "confidence": 0.9}]

    install_formula_recognizer(monkeypatch, recognize)
    breaker = ProviderBreaker(3)
    await formula_stage._classify_formula_regions(manifest, Path("source.pdf"), mode="medio", breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    await formula_stage._enrich_formula_latex(manifest, Path("source.pdf"), mode="medio", document=document_config(), breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    assert manifest.elements[0].type == "formula"
    assert manifest.elements[0].text == r"x=\frac{a}{b}"
    assert recognized == [b"crop"]
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_unresolved_classification_keeps_source_and_requires_review(monkeypatch):
    manifest = manifest_for("original text")
    install_vision(monkeypatch, VisionOutput(
        kind="description", description="Unclear region.", language="und",
        confidence=0.9, classification_uncertain=True,
    ))

    def unexpected(*args, **kwargs):
        pytest.fail("An unresolved region must not reach mathematical recognition")

    install_formula_recognizer(monkeypatch, unexpected)
    breaker = ProviderBreaker(3)
    await formula_stage._classify_formula_regions(manifest, Path("source.pdf"), mode="medio", breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    await formula_stage._enrich_formula_latex(manifest, Path("source.pdf"), mode="medio", document=document_config(), breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    assert manifest.elements[0].text == "original text"
    classification = manifest.elements[0].metadata["formula_classification"]
    assert (classification["status"], classification["reason"]) == (
        "unresolved", "classification_uncertain"
    )
    assert manifest.obligations[0].admissible_methods == ["human-review"]
    result = review_handlers._handle_human_review_method(manifest, manifest.obligations[0].id)
    assert result.success is False
    assert result.validated is False


@pytest.mark.asyncio
async def test_existing_latex_does_not_pay_for_classification(monkeypatch):
    manifest = manifest_for(r"\frac{a}{b}")
    calls = install_vision(monkeypatch, None)
    await formula_stage._classify_formula_regions(
        manifest, Path("source.pdf"), mode="medio", breaker=ProviderBreaker(3),
        vision=vision_config(),
        toolbox=toolbox_config(),
        models=model_config(), region_cache=None
    )
    assert calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["open_breaker", "missing_crop", "model_failed"])
async def test_a_classification_without_an_answer_keeps_the_formula_path(monkeypatch, failure):
    """An outage is no evidence against mathematics: the candidate is recorded
    as unclassified and takes the recognition path it took before the check,
    instead of sending every formula of the document to human review."""
    manifest = manifest_for("original text")
    calls = install_vision(monkeypatch, None)
    breaker = ProviderBreaker(1)
    if failure == "open_breaker":
        breaker.record(False)
    elif failure == "missing_crop":
        monkeypatch.setattr(formula_stage, "_formula_recognition_crop", lambda *a, **k: (None, 1))
    await formula_stage._classify_formula_regions(manifest, Path("source.pdf"), mode="medio", breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    # An open breaker lets the second pass try once; a failed call gets one more.
    assert len(calls) == {"open_breaker": 1, "missing_crop": 0, "model_failed": 2}[failure]
    element = manifest.elements[0]
    assert element.type == "formula" and element.text == "original text"
    expected_reason = {
        "open_breaker": "model_failed",
        "missing_crop": "crop_unavailable",
        "model_failed": "model_failed",
    }[failure]
    assert element.metadata["formula_classification"]["status"] == "unclassified"
    assert element.metadata["formula_classification"]["reason"] == expected_reason
    assert manifest.obligations[0].admissible_methods == [
        "mathml", "latex-verbalizer", "human-review"
    ]

    recognized = []

    def recognize(image, **kwargs):
        recognized.append(image)
        return [{"latex": r"x=\frac{a}{b}", "confidence": 0.9}]

    monkeypatch.setattr(formula_stage, "_formula_recognition_crop", lambda *a, **k: (_crop(), 1))
    install_formula_recognizer(monkeypatch, recognize)
    await formula_stage._enrich_formula_latex(
        manifest, Path("source.pdf"), mode="medio", document=document_config(), breaker=ProviderBreaker(3),
        vision=vision_config(),
        toolbox=toolbox_config(),
        models=model_config(), region_cache=None
    )
    assert recognized == [b"crop"]


@pytest.mark.asyncio
async def test_a_reclassified_drawing_leaves_no_formula_obligation_behind(monkeypatch):
    from acessilia_core.manifest.builder import inspect_document_needs
    from acessilia_core.manifest.models import Observation

    manifest = manifest_for("Na+ + Cl-")
    observations, obligations = inspect_document_needs(manifest.elements)
    manifest.observations.extend(observations)
    manifest.obligations.extend(obligations)
    assert {o.kind for o in manifest.obligations} == {"verbalize-formula"}
    assert not [o for o in manifest.observations if o.kind.startswith("normalize-formula")]
    # Seed a legacy pre-#1111 observation to verify reclassification cleanup on historical manifests.
    manifest.observations.append(
        Observation(
            id="observation-normalize-formula-1",
            kind="normalize-formula-detected",
            severity="info",
            message="Legacy formula normalization observation.",
            target_ids=[manifest.elements[0].id],
        )
    )
    manifest.summary.observation_count = len(manifest.observations)
    install_vision(monkeypatch, VisionOutput(
        kind="description", description="A drawn sodium chloride lattice.",
        language="en", confidence=0.8,
    ))

    await formula_stage._classify_formula_regions(
        manifest, Path("source.pdf"), mode="medio", breaker=ProviderBreaker(3),
        vision=vision_config(),
        toolbox=toolbox_config(),
        models=model_config(), region_cache=None
    )

    assert [o.kind for o in manifest.obligations] == ["describe-image"]
    assert not [o for o in manifest.observations if o.kind.startswith("normalize-formula")]
    element = manifest.elements[0]
    # The crop the model described is the picture the export shows.
    assert element.metadata["src"] == "data:image/png;base64,Y3JvcA=="
    assert 'src="data:image/png;base64,Y3JvcA=="' in _html_of(element)
    assert element.metadata["formula_classification"] == {
        "status": "picture",
        "reason": "candidate_inspection",
        "confidence": 0.8,
        "warnings": [],
    }


@pytest.mark.asyncio
async def test_an_unresolved_region_drops_its_normalization(monkeypatch):
    from acessilia_core.manifest.builder import inspect_document_needs

    manifest = manifest_for("OH-")
    _, obligations = inspect_document_needs(manifest.elements)
    manifest.obligations.extend(obligations)
    install_vision(monkeypatch, VisionOutput(
        kind="description", description="Unclear.", language="und",
        confidence=0.4, classification_uncertain=True,
    ))

    await formula_stage._classify_formula_regions(
        manifest, Path("source.pdf"), mode="medio", breaker=ProviderBreaker(3),
        vision=vision_config(),
        toolbox=toolbox_config(),
        models=model_config(), region_cache=None
    )

    assert [(o.kind, o.admissible_methods) for o in manifest.obligations] == [
        ("verbalize-formula", ["human-review"])
    ]


@pytest.mark.asyncio
async def test_the_recognition_fallback_records_its_own_reclassification(monkeypatch):
    manifest = manifest_for()
    install_vision(monkeypatch, VisionOutput(
        kind="formula", formula_latex="x", language="und", confidence=0.9,
    ))
    breaker = ProviderBreaker(3)
    await formula_stage._classify_formula_regions(manifest, Path("source.pdf"), mode="medio", breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)
    assert manifest.elements[0].metadata["formula_classification"]["status"] == "math"

    install_formula_recognizer(monkeypatch, lambda *a, **k: [])
    install_vision(monkeypatch, VisionOutput(
        kind="description", description="A benzene ring.", language="en", confidence=0.7,
    ))
    await formula_stage._enrich_formula_latex(manifest, Path("source.pdf"), mode="medio", document=document_config(), breaker=breaker, vision=vision_config(), toolbox=toolbox_config(), models=model_config(), region_cache=None)

    element = manifest.elements[0]
    assert element.type == "picture"
    assert element.metadata["formula_classification"]["status"] == "picture"
    assert element.metadata["formula_classification"]["reason"] == "recognition_fallback"
    assert element.metadata["src"].startswith("data:image/png;base64,")


def _html_of(element):
    from docstruct.export.html import document_to_html

    block = element_block(element)
    return document_to_html({"sections": [{"blocks": [block]}]})


@pytest.mark.asyncio
async def test_a_local_admission_rejection_is_not_counted_against_the_provider(monkeypatch):
    """Local capacity pressure is not evidence that the provider is down (#590)."""
    calls = []

    class RejectingVision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, **kwargs):
            calls.append(kwargs)
            raise ModelCallRejected("model-call execution capacity is full")

    monkeypatch.setattr(formula_stage, "VisionAgent", RejectingVision)
    monkeypatch.setattr(formula_stage, "_formula_recognition_crop", lambda *a, **k: (_crop(), 1))
    breaker = ProviderBreaker(1)
    candidates = build_manifest(
        [
            build_element("element-1", "formula", text="a"),
            build_element("element-2", "formula", text="b"),
        ],
        [],
    )

    await formula_stage._classify_formula_regions(
        candidates, Path("source.pdf"), mode="medio", breaker=breaker,
        vision=vision_config(), toolbox=toolbox_config(), models=model_config(),
        region_cache=None,
    )

    # Both candidates were asked, in each pass; had the rejection opened the
    # breaker, the second one would have been skipped.
    assert len(calls) == 4
    assert [
        element.metadata["formula_classification"]["reason"]
        for element in candidates.elements
    ] == ["admission_rejected", "admission_rejected"]
    assert not breaker.open


def test_a_missing_candidate_prompt_falls_back_to_the_system_prompt(monkeypatch):
    from acessilia_core.agents import vision_agent

    monkeypatch.setattr(vision_agent, "load_region_prompt", lambda key: "")
    agent = vision_agent.VisionAgent(mode="medio", region_cache=None, toolbox=toolbox_config(), models=model_config())
    captured = {}

    async def fake_run(prompt, *args, **kwargs):
        captured["prompt"] = prompt
        return VisionOutput(kind="description", description="x", language="und", confidence=0.5)

    monkeypatch.setattr(vision_agent, "_run_with_retry", fake_run)
    import asyncio

    asyncio.run(agent.describe_region(b"img", "formula_candidate", page_num=1))
    assert captured["prompt"].startswith(agent.system_prompt)


@pytest.mark.parametrize("classification, key", [
    ("embedded_image", "regiao_imagem"),
    ("table", "regiao_tabela"),
    ("formula", "regiao_formula"),
    ("text_scanned", "regiao_texto_escaneado"),
    ("unknown", "regiao_texto_escaneado"),
    ("text_clean", "regiao_texto_escaneado"),
    ("code_block", "regiao_texto_escaneado"),
    ("list_block", "regiao_texto_escaneado"),
    ("callout_box", "regiao_texto_escaneado"),
    ("ignore", "regiao_texto_escaneado"),
    ("a class that does not exist", "regiao_texto_escaneado"),
    ("formula_candidate", "formula_candidate"),
])
def test_each_region_class_has_its_prompt(classification, key) -> None:
    from acessilia_core.agents import vision_agent

    prompt = vision_agent._build_region_prompt(
        "system", classification, effective_mode="medio", page_num=1, total_pages=1, custom_prompt=None,
    )
    expected = vision_agent.load_region_prompt(key)
    assert expected and prompt.startswith(expected)


@pytest.mark.parametrize("classification, is_pdf", [("full_page_fallback", True), ("full_page_image", False)])
def test_a_whole_page_has_the_page_prompt(classification, is_pdf) -> None:
    from acessilia_core.agents import vision_agent

    prompt = vision_agent._build_region_prompt(
        "system", classification, effective_mode="medio", page_num=2, total_pages=3, custom_prompt=None,
    )
    page_prompt = vision_agent.build_page_prompt(
        vision_agent.load_system_prompt("medio"), 3, 2, is_pdf=is_pdf
    )
    assert page_prompt and prompt.startswith(page_prompt)
