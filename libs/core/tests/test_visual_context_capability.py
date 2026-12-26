"""The ``document.visual.context@1`` seam (#1135, C-10).

The capability computes the ownership, the picture context and the deduplicated
description; the Core projects the request, verifies the answer and adopts it
atomically. These tests fix the projection (what the Toolbox receives), the
verification (what the Core refuses), the degradation and the record/marker
policy -- the behaviour that must not change with the migration is
``test_visual_text_ownership.py``, which now runs through this seam.
"""

from __future__ import annotations

from typing import Any

import pytest
from core_config_support import toolbox_config
from pddl_support import build_element, build_manifest

from acessilia_core.capability_records import CAPABILITY_FAILURE_KIND
from acessilia_core.manifest import visual_context_wire
from acessilia_core.manifest.models import (
    BoundingBox,
    ManifestElement,
    MediaFacts,
    Provenance,
)
from acessilia_core.manifest.toolbox_visual_context import (
    CAPABILITY,
    analyze_ownership,
    deduplicate_description,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import (
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
)

TOOLBOX = toolbox_config()
FACTS = MediaFacts()


class _Records:
    """The run's ``CapabilityRecords`` port, kept in memory."""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def record(self, decision: dict[str, Any]) -> None:
        self.records.append(dict(decision))


def _ports(records: _Records | None = None) -> RunPorts:
    ports = RunPorts.none()
    object.__setattr__(ports, "capability_records", records or _Records())
    return ports


def _element(
    element_id: str,
    element_type: str,
    *,
    text: str | None = None,
    metadata: dict | None = None,
    page: int = 1,
    box: tuple[float, float, float, float] | None = None,
) -> ManifestElement:
    element = build_element(element_id, element_type, text=text, metadata=metadata)
    element.page_number = page
    if box is not None:
        left, top, right, bottom = box
        element.provenance = [
            Provenance(
                page_number=page,
                bbox=BoundingBox(left=left, top=top, right=right, bottom=bottom),
            )
        ]
    return element


def _manifest(elements: list[ManifestElement]):
    manifest = build_manifest(elements, [])
    for page in manifest.pages:
        page.width = 600.0
        page.height = 800.0
    return manifest


# ── The projection ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_request_carries_the_closed_schema_and_the_manifest_order(visual_context):
    caption = _element("cap-1", "caption", text="Figura 1")
    picture = _element(
        "pic-1",
        "picture",
        metadata={"injected_picture": True, "artifact_nature": "photo", "slide_role": "body"},
        box=(10.0, 20.0, 110.0, 220.0),
    )
    prose = _element("par-1", "paragraph", text="Texto.", metadata={"content_layer": "furniture"})
    for order, element in enumerate((caption, picture, prose), start=1):
        element.reading_order = order
    manifest = _manifest([caption, picture, prose])

    outcome = await analyze_ownership(
        manifest, FACTS, toolbox=TOOLBOX, ports=_ports()
    )

    assert outcome.ok
    [request] = visual_context.operations("analyze_ownership")
    assert request["contract"] == "visual-context@1"
    assert request["operation"] == "analyze_ownership"
    assert request["media_facts"] == {
        "document_artifact": False,
        "scene_artifact": False,
        "artifact_nature": None,
    }
    assert [page["page_number"] for page in request["pages"]] == [1]
    assert request["pages"][0]["width"] == 600.0
    assert [item["id"] for item in request["elements"]] == ["cap-1", "pic-1", "par-1"]
    sent_picture = request["elements"][1]
    assert sent_picture["metadata_flags"] == {
        "injected_picture": True,
        "has_slide_role": True,
        "enumerated": False,
        "furniture": False,
        "artifact_nature": "photo",
        "inspection_artifact_nature": None,
    }
    assert sent_picture["bbox"] == {
        "page_number": 1,
        "left": 10.0,
        "top": 20.0,
        "right": 110.0,
        "bottom": 220.0,
        "coord_origin": "UNKNOWN",
    }
    assert request["elements"][2]["metadata_flags"]["furniture"] is True
    # The answer is the capability's, keyed by id, and adopted as one decision.
    assert set(outcome.answer.ownership) == {"cap-1", "par-1"}
    assert set(outcome.answer.contexts) == {"pic-1"}


@pytest.mark.asyncio
async def test_the_request_is_split_only_at_a_page_boundary(visual_context, monkeypatch):
    monkeypatch.setattr(visual_context_wire, "MAX_ELEMENTS", 2)
    first = [_element(f"p1-{index}", "paragraph", text="a", page=1) for index in range(2)]
    second = [_element(f"p2-{index}", "paragraph", text="b", page=2) for index in range(2)]
    manifest = _manifest([*first, *second])

    outcome = await analyze_ownership(
        manifest, FACTS, toolbox=TOOLBOX, ports=_ports()
    )

    assert outcome.ok
    requests = visual_context.operations("analyze_ownership")
    assert [
        [item["id"] for item in request["elements"]] for request in requests
    ] == [["p1-0", "p1-1"], ["p2-0", "p2-1"]]
    # Each request carries only the pages its elements reference (RV-01).
    assert [
        [page["page_number"] for page in request["pages"]] for request in requests
    ] == [[1], [2]]


@pytest.mark.asyncio
async def test_a_box_on_another_page_keeps_that_page_in_its_request(visual_context):
    """RV-01: the pages array is the batch's references, not the whole document,
    so a box keeps the geometry of its own page even when it differs."""
    element = _element("par-1", "paragraph", text="a", page=1, box=(0.0, 0.0, 10.0, 10.0))
    element.provenance[0].page_number = 2
    manifest = _manifest([element])

    outcome = await analyze_ownership(
        manifest, FACTS, toolbox=TOOLBOX, ports=_ports()
    )

    assert outcome.ok
    [request] = visual_context.operations("analyze_ownership")
    assert [page["page_number"] for page in request["pages"]] == [1, 2]


@pytest.mark.asyncio
async def test_a_manifest_over_the_page_bound_is_split_into_bounded_requests(
    visual_context, monkeypatch
):
    """RV-01: a document with more pages than the published bound is served,
    because each request carries only the pages its batch references.

    Before the fix every request carried the whole manifest, so the pages array
    was over the bound for every request and the operation was refused."""
    monkeypatch.setattr(visual_context_wire, "MAX_PAGES", 2)
    manifest = _manifest(
        [
            _element(f"p{page}-0", "paragraph", text="a", page=page)
            for page in range(1, 5)
        ]
    )

    outcome = await analyze_ownership(
        manifest, FACTS, toolbox=TOOLBOX, ports=_ports()
    )

    assert outcome.ok
    requests = visual_context.operations("analyze_ownership")
    assert [
        [page["page_number"] for page in request["pages"]] for request in requests
    ] == [[1, 2], [3, 4]]


@pytest.mark.asyncio
async def test_a_page_that_alone_does_not_fit_degrades_without_a_call(
    visual_context, monkeypatch
):
    monkeypatch.setattr(visual_context_wire, "MAX_ELEMENTS", 1)
    elements = [_element(f"p1-{index}", "paragraph", text="a", page=1) for index in range(2)]
    manifest = _manifest(elements)
    records = _Records()

    outcome = await analyze_ownership(
        manifest, FACTS, toolbox=TOOLBOX, ports=_ports(records)
    )

    assert not outcome.ok
    assert visual_context.requests == []
    assert outcome.failure.error_type == "VisualContextRequestTooLarge"
    assert outcome.failure.retryable is False
    outcome.settle(manifest, applied="degraded", ports=_ports(records))
    assert records.records[-1]["applied"] == "degraded"
    assert records.records[-1]["target_ids"] == ["p1-0", "p1-1"]


# ── The answer verification ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_answer_that_omits_an_element_is_refused(visual_context):
    manifest = _manifest(
        [
            _element("par-1", "paragraph", text="Um."),
            _element("par-2", "paragraph", text="Dois."),
        ]
    )

    def drop(document: dict) -> None:
        document["ownership"].pop()

    visual_context.mutate = drop
    with pytest.raises(ToolboxProviderOutputInvalid):
        await analyze_ownership(manifest, FACTS, toolbox=TOOLBOX, ports=_ports())


@pytest.mark.asyncio
async def test_an_answer_that_repeats_an_element_is_refused(visual_context):
    manifest = _manifest([_element("par-1", "paragraph", text="Um.")])

    def duplicate(document: dict) -> None:
        document["ownership"].append(dict(document["ownership"][0]))

    visual_context.mutate = duplicate
    with pytest.raises(ToolboxProviderOutputInvalid):
        await analyze_ownership(manifest, FACTS, toolbox=TOOLBOX, ports=_ports())


@pytest.mark.asyncio
async def test_an_answer_that_makes_a_picture_owned_text_is_refused(visual_context):
    manifest = _manifest(
        [
            _element("par-1", "paragraph", text="Um."),
            _element("pic-1", "picture", box=(0.0, 0.0, 10.0, 10.0)),
        ]
    )

    def as_ownership(document: dict) -> None:
        document["ownership"].append(
            {
                "element_id": "pic-1",
                "role": "scene_text",
                "owner_picture_id": "pic-1",
                "confidence": 1.0,
                "reason": "standalone_scene_ocr",
            }
        )

    visual_context.mutate = as_ownership
    with pytest.raises(ToolboxProviderOutputInvalid):
        await analyze_ownership(manifest, FACTS, toolbox=TOOLBOX, ports=_ports())


@pytest.mark.asyncio
async def test_batches_that_report_different_versions_are_refused(
    visual_context, monkeypatch
):
    monkeypatch.setattr(visual_context_wire, "MAX_PAGES", 1)
    manifest = _manifest(
        [
            _element("p1", "paragraph", text="a", page=1),
            _element("p2", "paragraph", text="b", page=2),
        ]
    )

    seen = {"calls": 0}

    def rewrite(document: dict) -> None:
        seen["calls"] += 1
        if seen["calls"] > 1:
            document["binding"]["versions"]["docstruct"] = "9.9.9"

    visual_context.mutate = rewrite
    with pytest.raises(ToolboxProviderOutputInvalid):
        await analyze_ownership(manifest, FACTS, toolbox=TOOLBOX, ports=_ports())


@pytest.mark.asyncio
async def test_a_deduplication_never_asks_for_the_repetition_collapse(visual_context):
    manifest = _manifest([_element("pic-1", "picture", text=None)])

    outcome = await deduplicate_description(
        manifest,
        element_id="pic-1",
        description="A chart. It shows sales.",
        surrounding_text=("It shows sales.",),
        mentioned_elements=("sales",),
        classified_as_logo=None,
        toolbox=TOOLBOX,
        ports=_ports(),
    )

    assert outcome.ok
    [request] = visual_context.operations("deduplicate_description")
    assert request["collapse_repetition"] is False
    assert request["described"] is True
    assert request["classified_as_logo"] is None


@pytest.mark.asyncio
async def test_an_answer_that_reports_the_collapse_fails_closed(visual_context):
    manifest = _manifest([_element("pic-1", "picture")])

    def collapse(document: dict) -> None:
        document["repetition_collapsed"] = True

    visual_context.mutate = collapse
    with pytest.raises(ToolboxProviderOutputInvalid):
        await deduplicate_description(
            manifest,
            element_id="pic-1",
            description="A chart.",
            surrounding_text=("texto",),
            mentioned_elements=(),
            classified_as_logo=None,
            toolbox=TOOLBOX,
            ports=_ports(),
        )


# ── Degradation, records and the marker ──────────────────────────────────────


@pytest.mark.asyncio
async def test_a_transient_failure_degrades_and_keeps_the_run_uncacheable(visual_context):
    manifest = _manifest([_element("par-1", "paragraph", text="Um.")])
    records = _Records()
    visual_context.fail_with = ToolboxProviderUnavailable("down")

    outcome = await analyze_ownership(
        manifest, FACTS, toolbox=TOOLBOX, ports=_ports(records)
    )

    assert not outcome.ok
    outcome.settle(manifest, applied="failed", ports=_ports(records))
    [record] = records.records
    assert record["capability"] == CAPABILITY
    assert record["applied"] == "failed"
    assert record["target_ids"] == ["par-1"]
    [marker] = [item for item in manifest.observations if item.kind == CAPABILITY_FAILURE_KIND]
    assert marker.evidence["retryable"] is True
    assert marker.evidence["reason"] == "ToolboxProviderUnavailable"


@pytest.mark.asyncio
async def test_a_deterministic_rejection_is_not_worth_a_new_execution(visual_context):
    manifest = _manifest([_element("par-1", "paragraph", text="Um.")])
    visual_context.fail_with = ToolboxInvalidInput("invalid_input")

    outcome = await analyze_ownership(manifest, FACTS, toolbox=TOOLBOX, ports=_ports())

    assert not outcome.ok
    outcome.settle(manifest, applied="degraded", ports=_ports())
    [marker] = [item for item in manifest.observations if item.kind == CAPABILITY_FAILURE_KIND]
    assert marker.evidence["retryable"] is False


@pytest.mark.asyncio
async def test_a_cancellation_propagates_and_is_recorded_as_cancelled(visual_context):
    manifest = _manifest([_element("par-1", "paragraph", text="Um.")])
    records = _Records()
    visual_context.fail_with = ToolboxOperationCancelled("cancelled")

    with pytest.raises(ToolboxOperationCancelled):
        await analyze_ownership(manifest, FACTS, toolbox=TOOLBOX, ports=_ports(records))

    [record] = records.records
    assert record["applied"] == "cancelled"
    assert record["target_ids"] == ["par-1"]


@pytest.mark.asyncio
async def test_a_successful_annotation_clears_the_marker_an_earlier_failure_left(
    visual_context,
):
    manifest = _manifest([_element("par-1", "paragraph", text="Um.")])
    ports = _ports()
    visual_context.fail_with = ToolboxProviderUnavailable("down")
    failed = await analyze_ownership(manifest, FACTS, toolbox=TOOLBOX, ports=ports)
    failed.settle(manifest, applied="degraded", ports=ports)
    assert any(item.kind == CAPABILITY_FAILURE_KIND for item in manifest.observations)

    visual_context.fail_with = None
    succeeded = await analyze_ownership(manifest, FACTS, toolbox=TOOLBOX, ports=ports)
    succeeded.settle(manifest, applied="adopted", ports=ports)

    assert not any(item.kind == CAPABILITY_FAILURE_KIND for item in manifest.observations)
