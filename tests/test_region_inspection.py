"""Real page rendering and plan execution with a simulated structured vision response.

Regions are rendered by the Toolbox (``pdf.render@2``); the fake in
``tests/toolbox_render_fake.py`` renders real pixels behind the mocked HTTP.
"""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import fitz
import pytest
from assembly_support import assembled_pages, delivered, delivered_payload
from visual_context_support import propagated_errors

from acessilia_core.agents.model_calls import ModelCallRejected, current_model_calls
from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.manifest.builder import _derive_processing_needs
from acessilia_core.manifest.models import (
    BoundingBox,
    PageDescriptor,
    ProcessingManifest,
    Provenance,
)
from acessilia_core.pipeline import (
    payload as pipeline_payload,
    preflight as pipeline_preflight,
)
from acessilia_core.pipeline.enrichment import (
    common as enrichment_common,
    pictures as picture_stage,
)
from acessilia_core.pipeline.handlers import inspection as inspection_handlers
from acessilia_core.ports import NoRegionCache, RunPorts
from tests.core_config_support import (
    core_config,
    model_config,
    toolbox_config,
    vision_config,
)
from tests.pddl_support import (
    build_element as _element,
    build_manifest as _manifest,
    build_obligation as _obligation,
    build_orchestrator as _orchestrator,
)


@pytest.fixture
def inspection(monkeypatch, tmp_path, fake_toolbox_render):
    from backend.config.settings import settings

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    source = tmp_path / "source.pdf"
    with fitz.open() as pdf:
        page = pdf.new_page(width=200, height=100)
        page.insert_text((15, 40), "Region content")
        pdf.new_page(width=200, height=100)
        pdf.save(source)
    element = _element("unknown", "unknown", text="Unrecognized content needing inspection")
    element.provenance = [Provenance(page_number=1, bbox=BoundingBox(
        left=10, top=20, right=90, bottom=70, coord_origin="TOPLEFT",
    ))]
    manifest = _manifest([element], [_obligation(
        "review-structure", ["unknown"], ["pymupdf-region", "human-review"],
    )])
    manifest.obligations[0].method_costs = {"pymupdf-region": 1, "human-review": 100}
    manifest.source.path = str(source)
    manifest.source.byte_size = source.stat().st_size
    manifest.source.sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest.pages.append(PageDescriptor(page_number=2))
    manifest.summary.page_count = 2
    calls = []
    response = VisionOutput(kind="description", description="A map", language="en", confidence=0.9)

    class Vision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            self.mode = mode
            Vision.region_caches.append(region_cache)
            Vision.toolboxes.append(toolbox)
            Vision.models.append(models)

        async def describe_region(self, **kwargs):
            calls.append(kwargs)
            return Vision.response

    Vision.response = response
    Vision.region_caches = []
    Vision.toolboxes = []
    Vision.models = []
    monkeypatch.setattr(inspection_handlers, "VisionAgent", Vision)
    return manifest, calls, Vision


@pytest.mark.parametrize("kind", ["description", "formula"])
def test_real_region_inspection_updates_output_and_records_evidence(inspection, tmp_path, kind):
    manifest, calls, vision = inspection
    if kind == "formula":
        vision.response = VisionOutput(kind="formula", formula_latex="x^2", language="und", confidence=0.9)
    original = manifest.model_dump()
    orchestrator = _orchestrator()
    assert not orchestrator._unavailable_methods(manifest)
    plan, _ = orchestrator._build_plan(manifest)
    updated, report = orchestrator.executor.execute(plan, manifest, dry_run=False)
    assert report.status == "completed"
    assert manifest.model_dump() == original
    assert len(calls) == 1
    assert calls[0]["page_num"] == 1
    assert calls[0]["total_pages"] == 2
    assert calls[0]["image_bytes"].startswith(b"\x89PNG")
    image = fitz.Pixmap(calls[0]["image_bytes"])
    assert image.width < 200 * 160 / 72
    assert image.height < 100 * 160 / 72
    element = updated.elements[0]
    assert element.id == "unknown"
    assert element.type == ("formula" if kind == "formula" else "picture")
    assert updated.obligations[0].status == "satisfied"
    assert len(updated.artifacts) == 2
    for artifact in updated.artifacts:
        assert artifact.sha256 == hashlib.sha256(Path(artifact.path).read_bytes()).hexdigest()
    evidence = json.loads(Path(updated.artifacts[1].path).read_text())
    assert evidence["source_sha256"] == manifest.source.sha256
    assert evidence["crop_sha256"] == updated.artifacts[0].sha256
    assert evidence["bbox"] == [10, 20, 90, 70]
    assert evidence["result"]["kind"] == kind
    ProcessingManifest.model_validate(updated.model_dump())
    payload = delivered_payload(
        file_path=Path(manifest.source.path), manifest=updated, plan=plan,
        planner_backend="internal", execution_report=report, comparison=None,
    )
    assert ("x^2" if kind == "formula" else "A map") in payload["text"]


@pytest.mark.parametrize("logo_answer", [True, False])
def test_a_successful_region_inspection_replaces_the_failed_description_metadata(
    inspection, tmp_path, logo_answer
):
    manifest, _, _ = inspection
    element = manifest.elements[0]
    element.metadata["vision_failure_reason"] = "model_failed"
    element.metadata["vision_failure_detail"] = "timeout"
    output = VisionOutput(
        kind="description",
        description="A map",
        language="en",
        confidence=0.9,
        mentioned_elements=["logo"],
        warnings=["blurred"],
        institutional_logo=logo_answer,
    )
    item = inspection_handlers._InspectedRegion(
        element=element,
        image=b"png",
        page_number=1,
        rectangle=[10.0, 20.0, 90.0, 70.0],
        output=output,
        text="A map",
    )

    replacement, _ = inspection_handlers._persist_region_inspection(
        manifest, "o-1", item, data_dir=tmp_path
    )

    assert replacement.metadata["vision_description_complete"] is True
    assert replacement.metadata["vision_warnings"] == ["blurred"]
    # #680: the manifest must not share the model output's list object.
    assert replacement.metadata["vision_warnings"] is not output.warnings
    # #688: the region writer records the model's mentioned elements too.
    assert replacement.metadata["vision_elements"] == ["logo"]
    assert replacement.metadata["vision_elements"] is not output.mentioned_elements
    # #692: the region writer records the model's explicit logo answer.
    assert replacement.metadata["vision_institutional_logo"] is logo_answer
    assert "vision_failure_reason" not in replacement.metadata
    assert "vision_failure_detail" not in replacement.metadata


def test_a_region_inspection_without_a_logo_answer_clears_the_stale_value(
    inspection, tmp_path
):
    """#692: ``institutional_logo=None`` removes a previous answer."""
    manifest, _, _ = inspection
    element = manifest.elements[0]
    element.metadata["vision_institutional_logo"] = True
    output = VisionOutput(
        kind="description",
        description="A map",
        language="en",
        confidence=0.9,
    )
    item = inspection_handlers._InspectedRegion(
        element=element,
        image=b"png",
        page_number=1,
        rectangle=[10.0, 20.0, 90.0, 70.0],
        output=output,
        text="A map",
    )

    replacement, _ = inspection_handlers._persist_region_inspection(
        manifest, "o-1", item, data_dir=tmp_path
    )

    assert replacement.type == "picture"
    assert "vision_institutional_logo" not in replacement.metadata


def test_the_region_handler_records_the_logo_answer(inspection):
    """#692: the live handler carries the logo answer into the manifest and payload."""
    manifest, _, vision = inspection
    vision.response = VisionOutput(
        kind="description",
        description="A map",
        language="en",
        confidence=0.9,
        institutional_logo=True,
    )

    result = inspection_handlers._handle_pymupdf_region_method(
        manifest, "o-1", config=core_config(), ports=RunPorts.none()
    )

    assert result.success and result.validated, result.message
    updated = next(item for item in manifest.elements if item.id == "unknown")
    assert updated.metadata["vision_institutional_logo"] is True
    pages = assembled_pages(manifest)
    page = next(item for item in pages if item["page_number"] == 1)
    block = next(item for item in page["blocks"] if item["id"] == "unknown")
    assert block["type"] == "image"
    assert block["metadata"]["vision_institutional_logo"] is True


@pytest.mark.parametrize("kind", ["description", "formula"])
def test_the_region_handler_replaces_a_failed_description(inspection, kind):
    """#680: the live path clears the failure keys for description and formula."""
    manifest, _, vision = inspection
    element = manifest.elements[0]
    element.metadata["vision_failure_reason"] = "model_failed"
    element.metadata["vision_failure_detail"] = "timeout"
    vision.response = (
        VisionOutput(
            kind="formula", formula_latex="x^2", language="und", confidence=0.9
        )
        if kind == "formula"
        else VisionOutput(
            kind="description", description="A map", language="en", confidence=0.9
        )
    )

    result = inspection_handlers._handle_pymupdf_region_method(
        manifest, "o-1", config=core_config(), ports=RunPorts.none()
    )

    assert result.success and result.validated, result.message
    updated = next(item for item in manifest.elements if item.id == "unknown")
    assert updated.type == ("formula" if kind == "formula" else "picture")
    assert updated.metadata["vision_description_complete"] is True
    assert "vision_failure_reason" not in updated.metadata
    assert "vision_failure_detail" not in updated.metadata


def test_an_inspected_formula_leaves_its_number_apart(inspection):
    manifest, _, vision = inspection
    vision.response = VisionOutput(kind="formula", formula_latex=r"x=y\tag{4}", language="und", confidence=0.9)

    inspection_handlers._handle_pymupdf_region_method(
        manifest, "o-1", config=core_config(), ports=RunPorts.none()
    )

    updated = next(item for item in manifest.elements if item.id == "unknown")
    assert (updated.text, updated.metadata["equation_number"]) == ("x=y", "4")
    assert updated.metadata["latex_markup"] is True


@pytest.mark.parametrize("error", propagated_errors())
def test_an_error_of_the_formula_check_escapes_the_region_method(inspection, visual_context, error):
    """RV-01 (#1320): a failed method would let the executor replan into another one."""
    manifest, _, vision = inspection
    vision.response = VisionOutput(kind="formula", formula_latex="x=y", language="und", confidence=0.9)
    visual_context.fail_with = error
    before = manifest.elements[0].model_dump()
    with pytest.raises(type(error)):
        inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert manifest.elements[0].model_dump() == before


@pytest.mark.asyncio
async def test_a_failed_picture_description_gives_way_to_a_region_inspection(
    inspection, monkeypatch
):
    """#689: the O failure, the plan and the G inspection on one manifest.

    Picture enrichment sends a mostly visual document's placeholder to
    ``vision-description``; a ``model_failed`` leaves it ``unknown`` with the
    failure keys. The obligations come from ``_derive_processing_needs``, as at
    extraction: ``unknown`` is what produces ``review-structure`` with
    ``pymupdf-region``. The plan picks that method for the target, the
    inspection describes it, and the final assertions fail if the inspection
    writer stops clearing the keys. The failure comes from the real stage,
    never seeded.
    """
    manifest, _, _ = inspection
    element = manifest.elements[0]
    # A placeholder, not readable text: the picture stage takes it.
    element.text = None
    observations, obligations = _derive_processing_needs(manifest.elements)
    manifest.observations = observations
    manifest.obligations = obligations
    manifest.summary.observation_count = len(observations)
    manifest.summary.obligation_count = len(obligations)
    [obligation] = obligations
    assert (obligation.kind, obligation.target_ids) == ("review-structure", [element.id])
    assert "pymupdf-region" in obligation.admissible_methods
    assert picture_stage.description_candidates(manifest) == [element]

    class FailingVision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, *, errors=None, **_kwargs):
            if errors is not None:
                errors.append("TimeoutError: provider gave up")
            return None

    monkeypatch.setattr(picture_stage, "VisionAgent", FailingVision)

    await picture_stage._enrich_picture_descriptions(
        manifest,
        Path(manifest.source.path),
        mode="medio",
        vision=vision_config(),
        toolbox=toolbox_config(),
        models=model_config(),
        region_cache=None,
    )

    assert element.type == "unknown"
    assert element.metadata["vision_failure_reason"] == "model_failed"
    assert element.metadata["vision_failure_detail"] == "TimeoutError: provider gave up"
    failures = pipeline_payload._visual_failures(manifest)
    assert failures == {"pictures": {"model_failed": 1}}
    assert pipeline_payload.records_visual_failures(failures)

    orchestrator = _orchestrator()
    plan, _ = orchestrator._build_plan(manifest)
    [step] = [
        step
        for step in plan.steps
        if step.action == "execute-obligation"
        and step.obligation_id == obligation.id
    ]
    assert step.method == "pymupdf-region"

    updated, report = orchestrator.executor.execute(plan, manifest, dry_run=False)

    assert report.status == "completed"
    assert next(
        item for item in updated.obligations if item.id == obligation.id
    ).status == "satisfied"
    [described] = [item for item in updated.elements if item.id == element.id]
    assert described.type == "picture"
    assert described.text == "A map"
    assert described.metadata["vision_description_complete"] is True
    assert "vision_failure_reason" not in described.metadata
    assert "vision_failure_detail" not in described.metadata
    assert pipeline_payload._visual_failures(updated) is None
    payload = delivered_payload(
        file_path=Path(manifest.source.path),
        manifest=updated,
        plan=plan,
        planner_backend="internal",
        execution_report=report,
        comparison=None,
    )
    assert payload["canonical_metadata"]["pddl_visual_failures"] is None
    assert not pipeline_payload.records_visual_failures(
        payload["canonical_metadata"]["pddl_visual_failures"]
    )


def test_a_region_inspection_admission_rejection_fails_the_method_with_its_reason(
    inspection, monkeypatch
):
    """The typed rejection must reach the failed method, not become a generic None."""
    from dataclasses import replace

    manifest, _, vision = inspection
    second = _element("u-2", "unknown", text="Another unrecognized region")
    second.provenance = [Provenance(page_number=2, bbox=BoundingBox(
        left=10, top=20, right=90, bottom=70, coord_origin="TOPLEFT",
    ))]
    manifest.elements.append(second)
    manifest.obligations[0].target_ids.append(second.id)

    async def reject(self, **_kwargs):
        raise ModelCallRejected("model-call execution capacity is full")

    monkeypatch.setattr(vision, "describe_region", reject)

    class Sink:
        def __init__(self) -> None:
            self.calls: list[tuple[str, str, int]] = []

        def record_deferred_step(self, *, method: str, kind: str, targets: int) -> None:
            self.calls.append((method, kind, targets))

    sink = Sink()
    result = inspection_handlers._handle_pymupdf_region_method(
        manifest,
        "o-1",
        config=core_config(),
        ports=replace(RunPorts.none(), admission=sink),
    )

    assert result.success is False and result.validated is False
    assert result.failure_kind == "admission_rejected"
    assert result.message is not None
    assert "ModelCallRejected" in result.message
    assert "capacity is full" in result.message
    assert manifest.elements[0].type == "unknown"
    assert sink.calls == [("pymupdf-region", "inspection", 2)]


@pytest.mark.parametrize("enabled", [True, False])
def test_the_region_cache_follows_the_run_config(inspection, enabled):
    manifest, _, vision = inspection

    cache = NoRegionCache()

    result = inspection_handlers._handle_pymupdf_region_method(
        manifest, "o-1", config=core_config(vision={"region_cache_enabled": enabled}),
        ports=RunPorts(region_cache=cache, checkpoints=None, operations=None),
    )

    assert result.success, result.message
    assert vision.region_caches == [cache if enabled else None]


def test_the_region_is_rendered_and_inspected_with_the_run_toolbox(inspection, monkeypatch):
    from dataclasses import replace

    manifest, _, vision = inspection
    run = replace(core_config(), toolbox=toolbox_config(retries=7), models=model_config())
    rendered = []
    render = inspection_handlers._render_inspection_region

    def recording_render(*args, toolbox, **kwargs):
        rendered.append(toolbox)
        return render(*args, toolbox=toolbox, **kwargs)

    monkeypatch.setattr(inspection_handlers, "_render_inspection_region", recording_render)

    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=run, ports=RunPorts.none())

    assert result.success, result.message
    assert rendered == [run.toolbox] and rendered[0] is run.toolbox
    assert vision.toolboxes == [run.toolbox] and vision.toolboxes[0] is run.toolbox
    assert vision.models == [run.models] and vision.models[0] is run.models


def test_the_region_evidence_is_written_under_the_run_data_dir(inspection, tmp_path):
    """ADR-0016 step 3 (paths): the run's ``data_dir``, not the settings'."""
    from dataclasses import replace

    manifest, _, _ = inspection
    run_dir = tmp_path / "run-data"
    run = replace(core_config(), paths=replace(core_config().paths, data_dir=run_dir))

    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=run, ports=RunPorts.none())

    assert result.success, result.message
    assert result.artifacts and all(run_dir in Path(a.path).parents for a in result.artifacts)


@pytest.mark.parametrize("crop", [True, "missing.png", {"path": "missing.png"}])
def test_provider_crop_metadata_never_bypasses_inspection(inspection, crop):
    manifest, calls, _ = inspection
    manifest.elements[0].metadata["region_crop"] = crop
    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert result.success
    assert len(calls) == 1
    assert Path(manifest.elements[0].metadata["region_crop"]).is_file()


@pytest.mark.parametrize("failure", ["missing-source", "changed-source", "target-type", "page", "page-index", "ambiguous-page", "outside", "zero", "nan", "origin"])
def test_invalid_source_or_region_fails_without_model_call(inspection, failure):
    manifest, calls, _ = inspection
    element = manifest.elements[0]
    if failure == "missing-source":
        manifest.source.path += ".missing"
    elif failure == "changed-source":
        manifest.source.sha256 = "a" * 64
    elif failure == "target-type":
        element.type = "table"
    elif failure == "page":
        element.provenance[0].page_number = 10
        element.page_number = 10
    elif failure == "page-index":
        manifest.pages[0].element_ids = []
        manifest.pages[1].element_ids = [element.id]
    elif failure == "ambiguous-page":
        element.page_number = None
        element.provenance = []
    else:
        bbox = element.provenance[0].bbox
        if failure == "outside":
            bbox.left, bbox.right = 300, 400
        elif failure == "zero":
            bbox.right = bbox.left
        elif failure == "nan":
            bbox.top = float("nan")
        elif failure == "origin":
            bbox.coord_origin = "UNKNOWN"
    before = manifest.model_dump_json()
    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert not result.success
    assert not result.validated
    assert not calls
    assert manifest.model_dump_json() == before


@pytest.mark.parametrize("response", [None, "unstructured text", VisionOutput.model_construct(
    kind="description", description="   ", language="en", confidence=0.5,
)])
def test_failed_or_invalid_model_result_does_not_certify_inspection(inspection, response):
    manifest, calls, vision = inspection
    vision.response = response
    before = manifest.model_dump()
    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert not result.success
    assert not result.artifacts
    assert calls
    assert manifest.model_dump() == before


def test_bottom_left_coordinates_render_same_region(inspection):
    manifest, _, _ = inspection
    source = Path(manifest.source.path)
    element = manifest.elements[0]
    top_left, _, _ = inspection_handlers._render_inspection_region(source, element, toolbox=toolbox_config())
    bbox = element.provenance[0].bbox
    bbox.top, bbox.bottom, bbox.coord_origin = 80, 30, "BOTTOMLEFT"
    bottom_left, _, rectangle = inspection_handlers._render_inspection_region(source, element, toolbox=toolbox_config())
    assert top_left == bottom_left
    assert rectangle == [10, 20, 90, 70]


def test_page_without_bbox_can_be_inspected_as_full_page(inspection):
    manifest, calls, _ = inspection
    manifest.elements[0].provenance = []
    assert inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none()).success
    image = fitz.Pixmap(calls[0]["image_bytes"])
    assert image.width >= 200 * 160 / 72


def test_all_targets_must_validate_before_mutating_manifest(inspection):
    manifest, calls, _ = inspection
    second = manifest.elements[0].model_copy(deep=True)
    second.id = "invalid-second"
    second.provenance[0].page_number = 10
    second.page_number = 10
    manifest.elements.append(second)
    manifest.obligations[0].target_ids.append(second.id)
    original = manifest.model_dump()
    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert not result.success
    assert not result.artifacts
    assert len(calls) == 1
    assert manifest.model_dump() == original


def test_artifact_failure_cannot_certify_or_mutate_inspection(inspection, monkeypatch):
    manifest, calls, _ = inspection
    original = manifest.model_dump()

    def fail(*args, **kwargs):
        raise OSError("Simulated disk failure")

    monkeypatch.setattr(inspection_handlers, "_save_region_artifact", fail)
    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert not result.success
    assert "OSError: Simulated disk failure" in result.message
    assert not result.artifacts
    assert calls
    assert manifest.model_dump() == original


def test_a_render_over_the_pixel_limit_fails_the_method(inspection, fake_toolbox_render):
    manifest, calls, _ = inspection
    source = Path(manifest.source.path).with_name("large.pdf")
    with fitz.open() as document:
        document.new_page(width=10000, height=10000)
        document.save(source)
    manifest.source.path = str(source)
    manifest.source.sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest.elements[0].provenance = []
    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert not result.success
    # The core has no pixel guard of its own: the Toolbox refuses (HTTP 400)
    # and the refusal reaches the method as a capability error.
    assert len(fake_toolbox_render.requests) == 1
    assert "ToolboxCapabilityError" in result.message
    assert not calls


@pytest.mark.parametrize(
    "error",
    [
        pytest.param("ToolboxOperationCancelled", id="cancelled"),
        pytest.param("ToolboxProviderOutputInvalid", id="invalid-output"),
    ],
)
def test_a_cancelled_or_invalid_render_escapes_the_region_method(inspection, monkeypatch, error):
    # RV-08: unlike any other render failure above (fails the method, which
    # the executor could replan into human-review), a cancellation (#1080,
    # terminal) or a contract violation on the render (ADR-0040) must
    # propagate instead of becoming an ordinary failed MethodResult.
    from acessilia_sdk.toolbox import errors as toolbox_errors

    manifest, calls, _ = inspection
    exc = getattr(toolbox_errors, error)("synthetic")

    def raising(*_args, **_kwargs):
        raise exc

    monkeypatch.setattr(inspection_handlers, "_toolbox_render", raising)
    with pytest.raises(type(exc)):
        inspection_handlers._handle_pymupdf_region_method(
            manifest, "o-1", config=core_config(), ports=RunPorts.none()
        )
    assert not calls


def test_an_element_without_a_page_is_inspected_only_in_a_one_page_document(inspection):
    manifest, calls, _ = inspection
    manifest.elements[0].provenance = []
    manifest.elements[0].page_number = None
    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert not result.success
    assert "Region page is missing or out of range" in result.message
    assert not calls


def test_a_page_beyond_the_document_is_refused_by_the_toolbox(inspection, fake_toolbox_render):
    manifest, calls, _ = inspection
    manifest.elements[0].provenance[0].page_number = 3
    manifest.elements[0].page_number = 3
    result = inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none())
    assert not result.success
    assert "out of range" in result.message
    assert fake_toolbox_render.requests[0]["parameters"]["page_number"] == 3
    assert not calls


@pytest.mark.parametrize("same_document", [True, False])
def test_the_stored_source_is_referenced_only_when_it_is_this_document(
    inspection, fake_toolbox_render, same_document
):
    manifest, _, _ = inspection
    source = Path(manifest.source.path)
    digest = manifest.source.sha256 if same_document else "0" * 64
    stored = f"sha256:{digest}"
    fake_toolbox_render.sources[stored] = (source.read_bytes(), "application/pdf")
    manifest.extractor.configuration["artifact_id"] = stored

    assert inspection_handlers._handle_pymupdf_region_method(manifest, "o-1", config=core_config(), ports=RunPorts.none()).success

    [request] = fake_toolbox_render.requests
    assert request["artifact_id"] == (stored if same_document else None)


@pytest.mark.asyncio
async def test_complete_orchestration_uses_region_method_and_requested_mode(inspection, monkeypatch, tmp_path):
    manifest, calls, _ = inspection
    paragraph = _element("paragraph", "paragraph", text="Ordinary readable document content", reading_order=2)
    manifest.elements.append(paragraph)
    manifest.summary.element_count = 2
    manifest.summary.element_types = {"unknown": 1, "paragraph": 1}
    manifest.pages[0].element_ids.append(paragraph.id)
    orchestrator = _orchestrator()
    orchestrator.information_structural = SimpleNamespace(process=lambda *args, **kwargs: manifest)

    async def no_media(*args, **kwargs):
        return None

    monkeypatch.setattr(pipeline_preflight, "inspect_source_media", no_media)
    result = await orchestrator.execute(
        Path(manifest.source.path), tmp_path, mode="baixo",
        config=core_config(), model_calls=current_model_calls(), ports=RunPorts.none()
    )
    assert result.payload["canonical_metadata"]["pddl_execution_status"] == "completed"
    assert "A map" in delivered(result).payload["text"]
    assert len(calls) == 1
    assert calls[0]["mode"] == "baixo"


def _pixels(png: bytes) -> tuple[int, int, bytes]:
    """Size and samples; the PNG metadata (e.g. resolution) may differ."""
    pixmap = fitz.Pixmap(png)
    return pixmap.width, pixmap.height, pixmap.samples


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("origin", ["TOPLEFT", "BOTTOMLEFT"])
def test_rotated_picture_provenance_renders_only_source_region(
    tmp_path, rotation, origin, fake_toolbox_render
):
    source = tmp_path / "rotated.pdf"
    image = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 8, 8), False)
    image.clear_with(0)
    with fitz.open() as pdf:
        page = pdf.new_page(width=200, height=100)
        page.insert_image(fitz.Rect(120, 20, 190, 80), stream=image.tobytes("png"), keep_proportion=False)
        page.insert_text((120, 95), "TARGET", fontsize=10)
        page.set_rotation(rotation)
        pdf.save(source)
    with fitz.open(source) as pdf:
        page = pdf[0]
        # Provenance is declared in the displayed (rotated) coordinate space.
        expected = page.get_image_rects(page.get_images()[0][0])[0] * page.rotation_matrix
        expected_png = page.get_pixmap(clip=expected, dpi=160).tobytes("png")
        height = page.rect.height
    element = _element("picture", "unknown")
    element.provenance = [Provenance(page_number=1, bbox=BoundingBox(
        left=expected.x0, right=expected.x1,
        top=expected.y0 if origin == "TOPLEFT" else height-expected.y0,
        bottom=expected.y1 if origin == "TOPLEFT" else height-expected.y1,
        coord_origin=origin,
    ))]
    rendered, number, rectangle = inspection_handlers._render_inspection_region(source, element, toolbox=toolbox_config())
    assert number == 1
    assert rectangle == pytest.approx(list(expected))
    assert _pixels(rendered) == _pixels(expected_png)
    enriched, number = enrichment_common._extract_picture_bytes(source, element, 1, toolbox=toolbox_config())
    assert _pixels(enriched) == _pixels(expected_png)
    assert max(fitz.Pixmap(rendered).samples) == 0  # black picture, no white page margin


def _one_page_pdf(path: Path) -> Path:
    with fitz.open() as pdf:
        pdf.new_page(width=200, height=100)
        pdf.save(path)
    return path


def _picture(left, top, right, bottom):
    element = _element("picture", "picture")
    element.provenance = [Provenance(page_number=1, bbox=BoundingBox(
        left=left, top=top, right=right, bottom=bottom, coord_origin="TOPLEFT",
    ))]
    return element


@pytest.mark.parametrize(
    "box",
    [
        (300, 200, 400, 300),  # outside the page: refused by the Toolbox
        (10, 10, 12, 60),  # a sliver
    ],
)
def test_a_picture_box_that_is_not_a_picture_falls_back_to_the_page(
    tmp_path, fake_toolbox_render, box
):
    source = _one_page_pdf(tmp_path / "doc.pdf")

    image, number = enrichment_common._extract_picture_bytes(source, _picture(*box), 1, toolbox=toolbox_config())

    assert number == 1
    assert fitz.Pixmap(image).width >= 200 * 160 / 72  # the whole page
    first, page = fake_toolbox_render.parameters
    assert "clip" in first and "clip" not in page


def test_a_non_finite_picture_box_renders_the_page_once(tmp_path, fake_toolbox_render):
    source = _one_page_pdf(tmp_path / "doc.pdf")

    image, _ = enrichment_common._extract_picture_bytes(source, _picture(10, float("nan"), 90, 60), 1, toolbox=toolbox_config())

    assert image is not None
    [parameters] = fake_toolbox_render.parameters
    assert "clip" not in parameters


def test_an_unavailable_toolbox_is_not_retried_as_a_page(tmp_path, monkeypatch):
    from acessilia_sdk.toolbox import ToolboxProviderUnavailable

    attempts = []

    def unavailable(*args, **kwargs):
        attempts.append(kwargs.get("clip"))
        raise ToolboxProviderUnavailable("down")

    monkeypatch.setattr(enrichment_common, "_toolbox_render", unavailable)
    source = _one_page_pdf(tmp_path / "doc.pdf")

    assert enrichment_common._extract_picture_bytes(source, _picture(10, 10, 90, 60), 1, toolbox=toolbox_config()) == (None, 1)
    assert attempts == [(10.0, 10.0, 90.0, 60.0)]
