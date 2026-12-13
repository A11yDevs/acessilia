"""The picture-description failure, recovered through the planned methods (#897).

#893 pins the vision failure -> planning -> inspection transition by calling
the description stage directly. Since 0.3.14 the description is the planned
``picture-description`` method, whose targets come from the ``describe-images``
obligation. A vision failure recorded on an element is not a method failure:
the method completes, and the ``pymupdf-region`` step runs later in the same
plan, not through a replan. This test drives that live path with a failing
vision: the dependency ``review-structure`` -> ``describe-images`` for a shared
element, the targets the method describes, and the inspection that recovers
the element within the same plan.
"""


from __future__ import annotations

import hashlib

from core_config_support import core_config
from pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    build_orchestrator,
)

from acessilia_core.agents.output_schemas import VisionOutput
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.document_obligations import reconcile_document_steps
from acessilia_core.pipeline.enrichment import pictures as picture_stage
from acessilia_core.pipeline.handlers import inspection
from acessilia_core.pipeline.handlers.registry import bind_run, build_method_registry
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts

CONFIG = core_config(vision={"retry_pass_delay_seconds": 0})
DESCRIBE_IMAGES = "obligation-describe-images"
REVIEW = "o-review"
PLACEHOLDER = "unknown"


def _manifest(source) -> ProcessingManifest:
    """A one-page document whose only element is an unknown placeholder, the
    target of both ``describe-images`` and ``review-structure``."""
    source.write_bytes(b"%PDF-1.4 placeholder")
    review = build_obligation("review-structure", [PLACEHOLDER], ["pymupdf-region", "human-review"])
    review.id = REVIEW
    review.method_costs = {"pymupdf-region": 30, "human-review": 100}
    manifest = build_manifest([build_element(PLACEHOLDER, "unknown", text="")], [review])
    manifest.source.path = str(source)
    manifest.source.sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    return manifest


def _ordered_methods(plan) -> list[tuple[str, str]]:
    return [(step.obligation_id, step.method) for step in plan.steps if step.method]


def _failing_vision(monkeypatch) -> list[str]:
    """The description stage's vision model answers nothing (``model_failed``)."""
    calls: list[str] = []

    class Vision:
        def __init__(self, mode, *, region_cache, toolbox, models):
            pass

        async def describe_region(self, *, image_bytes, **_kwargs):
            calls.append(image_bytes.decode())
            return None

    monkeypatch.setattr(picture_stage, "VisionAgent", Vision)
    monkeypatch.setattr(
        picture_stage, "_extract_picture_bytes",
        lambda source, element, fallback, *rest, **_kwargs: (element.id.encode(), fallback or 1),
    )
    return calls


def _inspection_reads(monkeypatch, text: str) -> list[str]:
    """The region inspection renders the region and the vision model reads it."""
    calls: list[str] = []
    monkeypatch.setattr(
        inspection, "_render_inspection_region",
        lambda source, element, **_kwargs: (element.id.encode(), 1, [0.0, 0.0, 10.0, 10.0]),
    )

    def read(image, number, total_pages, mode, **_kwargs):
        calls.append(image.decode())
        return VisionOutput(kind="description", description=text, language="en", confidence=0.9)

    monkeypatch.setattr(inspection, "_inspect_region", read)
    return calls


def test_a_failed_picture_description_is_recovered_by_the_region_inspection(monkeypatch, tmp_path) -> None:
    manifest = _manifest(tmp_path / "doc.pdf")
    description_calls = _failing_vision(monkeypatch)
    inspection_calls = _inspection_reads(monkeypatch, "A scanned page with a table.")
    config = CONFIG
    executor = build_orchestrator().executor
    executor.registry = bind_run(build_method_registry(), config, RunPorts.none())

    # 1. The reconciliation links the placeholder's review to the descriptions.
    reconcile_document_steps(manifest)
    describe = next(item for item in manifest.obligations if item.id == DESCRIBE_IMAGES)
    review = next(item for item in manifest.obligations if item.id == REVIEW)
    assert describe.target_ids == [PLACEHOLDER]
    assert review.dependencies == [DESCRIBE_IMAGES]

    # 2. The first plan describes the shared element before it inspects it.
    _, plan = PlannerAgent().plan(manifest)
    order = _ordered_methods(plan)
    assert order.index((DESCRIBE_IMAGES, "picture-description")) < order.index((REVIEW, "pymupdf-region"))

    # 3. Run: the vision fails for the element (model_failed, retried once), the
    #    method still counts as run, and the next step inspects the region.
    recovered, report = executor.execute(plan, manifest)

    steps = {step.obligation_id: step for step in report.steps if step.method}
    assert description_calls == [PLACEHOLDER, PLACEHOLDER]
    assert inspection_calls == [PLACEHOLDER]
    assert report.status == "completed"
    assert (steps[DESCRIBE_IMAGES].method, steps[DESCRIBE_IMAGES].status) == ("picture-description", "succeeded")
    assert "model_failed: 1" in steps[DESCRIBE_IMAGES].message
    assert (steps[REVIEW].method, steps[REVIEW].status) == ("pymupdf-region", "succeeded")
    assert steps[DESCRIBE_IMAGES].index < steps[REVIEW].index

    # 4. The element ends described, without the failure keys.
    element = next(item for item in recovered.elements if item.id == PLACEHOLDER)
    assert element.type == "picture"
    assert element.text == "A scanned page with a table."
    assert "vision_failure_reason" not in element.metadata
    assert "vision_failure_detail" not in element.metadata
