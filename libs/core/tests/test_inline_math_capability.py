"""The ``document.math.mark_inline@1`` seam (#1132, C-09).

The capability computes the inline math marks of prose and table cells; the
Core projects the request, verifies the answer and adopts it atomically. These
tests fix the projection (what the Toolbox receives), the verification (what
the Core refuses), the adoption (stale items) and the record/marker policy.
The behaviour that must not change with the migration is covered by
``test_inline_math_marking.py`` and ``test_table_inline_math_marking.py``,
which now run through this seam.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from core_config_support import document_config, toolbox_config
from inline_math_support import InlineMathRecorder
from pddl_support import build_element, build_manifest

from acessilia_core.capability_records import CAPABILITY_FAILURE_KIND
from acessilia_core.manifest import toolbox_inline_math
from acessilia_core.manifest.models import BoundingBox, PageDescriptor, Provenance
from acessilia_core.manifest.toolbox_inline_math import (
    CAPABILITY,
    element_payload,
    overlay_payload,
    page_heights,
)
from acessilia_core.pipeline.enrichment import inline_math as stage
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import (
    ToolboxArtifactNotFound,
    ToolboxAuthenticationError,
    ToolboxCapabilityError,
    ToolboxCapabilityNotFound,
    ToolboxError,
    ToolboxIncompatibleEndpoint,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
    ToolboxProviderNotBound,
    ToolboxProviderNotFound,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
    ToolboxUnavailable,
)

TOOLBOX = toolbox_config(use_remote_cache=False)
HEIGHT = 792.0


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
    element_type: str = "paragraph",
    *,
    text: str | None = "h = 0",
    metadata: dict | None = None,
    left: float = 50.0,
    top: float = 210.0,
    right: float = 560.0,
    bottom: float = 232.0,
) -> Any:
    element = build_element(element_id, element_type, text=text, metadata=metadata)
    # Docling boxes come with a bottom-left origin.
    element.provenance = [
        Provenance(
            page_number=1,
            bbox=BoundingBox(
                left=left,
                top=HEIGHT - top,
                right=right,
                bottom=HEIGHT - bottom,
                coord_origin="BOTTOMLEFT",
            ),
        )
    ]
    return element


def _manifest(*elements: Any) -> Any:
    elements = elements or (_element("p1"),)
    manifest = build_manifest(list(elements), [])
    manifest.pages = [
        PageDescriptor(
            page_number=1,
            height=HEIGHT,
            width=612.0,
            element_ids=[element.id for element in elements],
        )
    ]
    return manifest


def _line(*spans: tuple[str, str, float]) -> list[dict[str, Any]]:
    line = []
    for text, font, x in spans:
        size = 11.96
        width = max(len(text), 1) * size * 0.5
        line.append(
            {
                "text": text,
                "font": font,
                "size": size,
                "flags": 4,
                "bbox": [x, 216.0, x + width, 228.0],
                "origin": [x, 226.0],
            }
        )
    return line


def _page(*lines: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "page_number": 1,
        "width": 612.0,
        "height": HEIGHT,
        "rotation": 0,
        "lines": [{"bbox": [0, 0, 0, 0], "spans": line} for line in lines],
    }


MATH = _page(_line(("h", "CMMI12", 60), (" = 0", "CMR12", 67)))
PLAIN = _page(_line(("plain words", "CMR12", 60)))


# ── The projection ──────────────────────────────────────────────────────────


def test_the_projection_is_top_left_and_fingerprinted() -> None:
    manifest = _manifest()
    element = manifest.elements[0]

    payload = element_payload(element, page_heights(manifest))

    assert payload is not None
    assert payload["id"] == "p1"
    assert payload["type"] == "paragraph"
    # A bottom-left manifest box is flipped with its page height.
    assert payload["placements"] == [{"page_number": 1, "bbox": [50.0, 210.0, 560.0, 232.0]}]
    assert payload["input_fingerprint"].startswith("sha256:")
    assert len(payload["input_fingerprint"]) == len("sha256:") + 64
    assert "table_ast" not in payload


def test_a_table_carries_its_ast_and_a_prose_element_does_not() -> None:
    table = _element(
        "t1", "table", text="", metadata={"table_ast": {"body": [{"cells": [{"text": "a"}]}]}}
    )
    manifest = _manifest(table)

    payload = element_payload(table, page_heights(manifest))

    assert payload is not None
    assert payload["type"] == "table"
    assert payload["table_ast"] == {"body": [{"cells": [{"text": "a"}]}]}


def test_an_element_without_a_placeable_box_is_left_out() -> None:
    element = build_element("p1", "paragraph", text="h = 0")

    assert element_payload(element, {}) is None


def test_the_overlay_projection_echoes_its_own_fingerprint() -> None:
    slash = _element("slash", text="̸", left=181.0, top=214.0, right=186.0, bottom=228.0)
    manifest = _manifest(slash)

    payload = overlay_payload(slash, page_heights(manifest))

    assert payload is not None
    assert payload["page_number"] == 1
    assert payload["bbox"] == [181.0, 214.0, 186.0, 228.0]
    assert payload["input_fingerprint"].startswith("sha256:")


@pytest.mark.asyncio
async def test_the_pdf_goes_by_artifact_id_when_it_is_stored(monkeypatch) -> None:
    recorder = InlineMathRecorder(spans={1: MATH}).install(monkeypatch)
    manifest = _manifest()
    manifest.extractor.configuration["artifact_id"] = "sha256:" + manifest.source.sha256
    request = toolbox_inline_math.parameters(
        pages=[1], policy="fonts", elements=[], overlays=[]
    )

    await toolbox_inline_math.mark_inline_math(
        manifest,
        request,
        source_path=None,
        artifact_id="sha256:" + manifest.source.sha256,
        toolbox=TOOLBOX,
        ports=_ports(),
    )

    assert recorder.artifact_ids == ["sha256:" + manifest.source.sha256]
    assert recorder.file_paths == [None]


@pytest.mark.asyncio
async def test_the_pdf_goes_as_a_file_without_a_stored_artifact(monkeypatch) -> None:
    recorder = InlineMathRecorder(spans={1: MATH}).install(monkeypatch)
    manifest = _manifest()
    path = "/tmp/amostra.pdf"

    await toolbox_inline_math.mark_inline_math(
        manifest,
        toolbox_inline_math.parameters(pages=[1], policy="fonts", elements=[], overlays=[]),
        source_path=path,
        artifact_id=None,
        toolbox=TOOLBOX,
        ports=_ports(),
    )

    assert recorder.artifact_ids == [None]
    assert str(recorder.file_paths[0]) == path


# ── The verification ───────────────────────────────────────────────────────


def _run(manifest, *, ports=None, detection="fonts"):
    import asyncio

    return asyncio.run(
        stage._mark_inline_math(
            manifest,
            "/tmp/amostra.pdf",
            document_config(inline_math_detection=detection),
            toolbox=TOOLBOX,
            ports=ports or RunPorts.none(),
        )
    )


@pytest.fixture
def recorder(monkeypatch):
    return InlineMathRecorder(spans={1: MATH}).install(monkeypatch)


def test_a_binding_without_a_published_version_is_refused(recorder) -> None:
    def drop_pymupdf(document: dict) -> dict:
        del document["binding"]["versions"]["pymupdf"]
        return document

    recorder.mutate_answer = drop_pymupdf

    with pytest.raises(ToolboxProviderOutputInvalid, match="binding versions"):
        _run(_manifest())


def test_a_binding_of_another_span_source_is_refused(recorder) -> None:
    def other_source(document: dict) -> dict:
        document["binding"]["versions"]["span_source_digest"] = "sha256:" + "b" * 64
        return document

    recorder.mutate_answer = other_source

    with pytest.raises(ToolboxProviderOutputInvalid, match="span_source_digest"):
        _run(_manifest())


def test_a_result_with_another_fingerprint_is_refused(recorder) -> None:
    def other_fingerprint(document: dict) -> dict:
        document["results"][0]["input_fingerprint"] = "sha256:" + "b" * 64
        return document

    recorder.mutate_answer = other_fingerprint

    with pytest.raises(ToolboxProviderOutputInvalid, match="fingerprint"):
        _run(_manifest())


def test_inconsistent_stats_are_refused(recorder) -> None:
    def wrong_stats(document: dict) -> dict:
        document["stats"]["marked"] += 1
        return document

    recorder.mutate_answer = wrong_stats

    with pytest.raises(ToolboxProviderOutputInvalid, match="stats.marked"):
        _run(_manifest())


def test_a_claim_for_an_unsent_overlay_is_refused(recorder) -> None:
    def claim_unknown(document: dict) -> dict:
        document["claimed_overlays"].append(
            {
                "overlay_id": "not-sent",
                "host_id": "p1",
                "outcome": "inline-math",
                "input_fingerprint": "sha256:" + "b" * 64,
            }
        )
        return document

    recorder.mutate_answer = claim_unknown

    with pytest.raises(ToolboxProviderOutputInvalid, match="overlay"):
        _run(_manifest())


# ── The adoption ──────────────────────────────────────────────────────────


def test_a_stale_element_is_skipped_while_its_fresh_sibling_applies(recorder) -> None:
    first, second = _element("p1"), _element("p2", left=60.0, right=570.0)
    manifest = _manifest(first, second)
    recorder.on_call = lambda: setattr(second, "text", "changed during the call")

    counts = _run(manifest)

    assert first.text == "$h=0$"
    assert second.text == "changed during the call"
    assert "inline_math_detection" in first.metadata
    assert "inline_math_detection" not in second.metadata
    assert counts == {"elements": 1, "marked": 1, "unmatched": 0}


def test_a_stale_overlay_claim_is_skipped(monkeypatch) -> None:
    slash = _element("slash", text="̸", left=181.0, top=214.0, right=186.0, bottom=228.0)
    manifest = _manifest(_element("p1"), slash)
    recorder = InlineMathRecorder(spans={1: MATH}).install(monkeypatch)
    recorder.on_call = lambda: setattr(slash, "text", "changed during the call")

    _run(manifest)

    assert "negation_overlay" not in slash.metadata


# ── The record and the marker ─────────────────────────────────────────────


def test_a_change_is_recorded_as_adopted(recorder) -> None:
    records = _Records()

    _run(_manifest(), ports=_ports(records))

    [record] = records.records
    assert record["capability"] == CAPABILITY
    assert record["applied"] == "adopted"
    assert record["target_ids"] == ["p1"]
    assert record["versions"]["span_source_digest"] == "sha256:" + "a" * 64
    assert record["response_fingerprint"].startswith("sha256:")
    assert record["input_digest"].startswith("sha256:")


def test_no_change_is_recorded_as_not_applied(monkeypatch) -> None:
    InlineMathRecorder(spans={1: PLAIN}).install(monkeypatch)
    records = _Records()

    _run(_manifest(), ports=_ports(records))

    [record] = records.records
    assert record["applied"] == "not_applied"


def test_spans_unavailable_is_recorded_as_degraded_without_a_marker(monkeypatch) -> None:
    InlineMathRecorder(spans={}).install(monkeypatch)
    records = _Records()
    manifest = _manifest()

    counts = _run(manifest, ports=_ports(records))

    assert counts == {"elements": 0, "marked": 0, "unmatched": 0}
    [record] = records.records
    assert record["applied"] == "degraded"
    assert record["reason"] == "spans_unavailable"
    assert manifest.observations == []
    assert manifest.extractor.configuration["inline_math_detection"] == "unavailable"


@pytest.mark.parametrize(
    "error",
    [
        ToolboxCapabilityNotFound("capability_not_found"),
        ToolboxProviderNotFound("provider_not_found"),
        ToolboxProviderNotBound("provider_not_bound"),
        ToolboxIncompatibleEndpoint("incompatible_endpoint"),
    ],
)
def test_the_capability_absent_degrades_to_unavailable(recorder, error) -> None:
    """B2 (option a): the capability is an optional call, so its catalogue or
    binding absence degrades the detection instead of failing the method."""
    recorder.error = error
    records = _Records()
    manifest = _manifest()

    counts = _run(manifest, ports=_ports(records))

    assert counts == {"elements": 0, "marked": 0, "unmatched": 0}
    assert manifest.elements[0].text == "h = 0"
    assert manifest.extractor.configuration["inline_math_detection"] == "unavailable"
    [record] = records.records
    assert record["applied"] == "degraded"
    assert record["reason"] == type(error).__name__
    [marker] = [item for item in manifest.observations if item.kind == CAPABILITY_FAILURE_KIND]
    assert marker.evidence["retryable"] is True


@pytest.mark.parametrize("nested", [False, True], ids=["flat", "nested"])
def test_an_aggregate_of_only_absences_degrades_to_unavailable(recorder, nested) -> None:
    """A failover whose every endpoint only lacked the capability is still an
    absence, not an outage."""
    error = ToolboxUnavailable(
        [
            ("http://a", ToolboxCapabilityNotFound("capability_not_found")),
            ("http://b", ToolboxProviderNotBound("provider_not_bound")),
        ]
    )
    if nested:
        error = ToolboxUnavailable(
            [
                ("http://c", error),
                (
                    "http://d",
                    ToolboxUnavailable(
                        [
                            ("http://e", ToolboxProviderNotFound("provider_not_found")),
                            (
                                "http://f",
                                ToolboxUnavailable(
                                    [("http://g", ToolboxIncompatibleEndpoint("incompatible_endpoint"))]
                                ),
                            ),
                        ]
                    ),
                ),
            ]
        )
    assert stage._capability_absent(error) is True
    recorder.error = error
    records = _Records()
    manifest = _manifest()

    counts = _run(manifest, ports=_ports(records))

    assert counts == {"elements": 0, "marked": 0, "unmatched": 0}
    assert manifest.extractor.configuration["inline_math_detection"] == "unavailable"
    [record] = records.records
    assert record["applied"] == "degraded"
    assert record["reason"] == "ToolboxUnavailable"


@pytest.mark.parametrize(
    "error",
    [
        pytest.param(ToolboxArtifactNotFound("artifact_not_found"), id="artifact-not-found"),
        pytest.param(ToolboxProviderUnavailable("down"), id="provider-unavailable"),
        pytest.param(ToolboxTimeout("timed out"), id="timeout"),
        pytest.param(ToolboxError("HTTP 500"), id="generic-toolbox-error"),
        pytest.param(ToolboxAuthenticationError("unauthorized"), id="authentication"),
        pytest.param(ToolboxCapabilityError("capability_error"), id="capability-superclass"),
        pytest.param(ToolboxUnavailable([]), id="empty-aggregate"),
        pytest.param(
            ToolboxUnavailable([("http://a", ToolboxUnavailable([]))]),
            id="nested-empty-aggregate",
        ),
        pytest.param(
            ToolboxUnavailable(
                [("http://a", ToolboxUnavailable([("http://b", ToolboxUnavailable([]))]))]
            ),
            id="deeply-nested-empty-aggregate",
        ),
        pytest.param(
            ToolboxUnavailable(
                [
                    ("http://a", ToolboxCapabilityNotFound("capability_not_found")),
                    ("http://b", ToolboxUnavailable([])),
                ]
            ),
            id="nested-empty-with-absence-sibling",
        ),
        pytest.param(
            ToolboxUnavailable(
                [
                    ("http://a", ToolboxCapabilityNotFound("capability_not_found")),
                    ("http://b", ToolboxUnavailable([("http://c", ToolboxUnavailable([]))])),
                ]
            ),
            id="deeply-nested-empty-with-absence-sibling",
        ),
        pytest.param(
            ToolboxUnavailable(
                [
                    ("http://a", ToolboxCapabilityNotFound("capability_not_found")),
                    (
                        "http://b",
                        ToolboxUnavailable(
                            [
                                ("http://c", ToolboxProviderNotFound("provider_not_found")),
                                ("http://d", ToolboxUnavailable([])),
                            ]
                        ),
                    ),
                ]
            ),
            id="deeply-nested-mixed-empty-with-absence-siblings",
        ),
        pytest.param(
            ToolboxUnavailable(
                [
                    ("http://a", ToolboxCapabilityNotFound("capability_not_found")),
                    (
                        "http://b",
                        ToolboxUnavailable(
                            [
                                ("http://c", ToolboxProviderNotBound("provider_not_bound")),
                                ("http://d", ToolboxProviderUnavailable("down")),
                            ]
                        ),
                    ),
                ]
            ),
            id="nested-operational-with-absence",
        ),
        pytest.param(
            ToolboxUnavailable(
                [
                    ("http://a", ToolboxCapabilityNotFound("capability_not_found")),
                    ("http://b", ToolboxProviderUnavailable("down")),
                ]
            ),
            id="mixed-aggregate",
        ),
    ],
)
def test_an_operational_failure_is_not_an_absence(recorder, error) -> None:
    """#1162: a missing artifact, an unavailable provider or a timeout is not the
    optional capability's absence. It escapes unchanged with a failed decision
    that keeps its typed reason, and the detection is not recorded unavailable."""
    assert stage._capability_absent(error) is False
    recorder.error = error
    records = _Records()
    manifest = _manifest()

    with pytest.raises(type(error)) as raised:
        _run(manifest, ports=_ports(records))

    assert raised.value is error
    assert manifest.elements[0].text == "h = 0"
    assert "inline_math_detection" not in manifest.extractor.configuration
    [record] = records.records
    assert record["applied"] == "failed"
    assert record["reason"] == type(error).__name__


def _caused(error: Exception, cause: BaseException) -> Exception:
    error.__cause__ = cause
    return error


def test_an_uncertain_outcome_propagates_without_settling_a_decision(recorder) -> None:
    """A read timeout after the request may have left is an uncertain outcome:
    the executor suspends for recovery by the operation identity, so the Core
    must not write a decision claiming a known outcome first (#1162)."""
    error = _caused(ToolboxTimeout("read timed out"), httpx.ReadTimeout("read"))
    recorder.error = error
    records = _Records()
    manifest = _manifest()

    with pytest.raises(ToolboxTimeout) as raised:
        _run(manifest, ports=_ports(records))

    assert raised.value is error
    assert records.records == []
    assert "inline_math_detection" not in manifest.extractor.configuration
    assert [item for item in manifest.observations if item.kind == CAPABILITY_FAILURE_KIND] == []


def test_a_pre_admission_outage_is_recorded_failed_for_the_deferral(recorder) -> None:
    """A connect failure is provably before admission: the decision is recorded
    failed with its typed reason and the executor defers the step under the
    failure budget (PL-04), so the method is not marked tried."""
    error = _caused(ToolboxProviderUnavailable("refused"), httpx.ConnectError("refused"))
    recorder.error = error
    records = _Records()
    manifest = _manifest()

    with pytest.raises(ToolboxProviderUnavailable):
        _run(manifest, ports=_ports(records))

    [record] = records.records
    assert record["applied"] == "failed"
    assert record["reason"] == "ToolboxProviderUnavailable"


def test_a_refusal_of_the_cores_own_request_fails_closed(recorder) -> None:
    recorder.error = ToolboxInvalidInput("invalid_input")
    records = _Records()
    manifest = _manifest()

    with pytest.raises(ToolboxInvalidInput):
        _run(manifest, ports=_ports(records))

    [record] = records.records
    assert record["applied"] == "failed"
    assert "inline_math_detection" not in manifest.extractor.configuration


def test_a_non_toolbox_error_is_a_defect_and_fails_closed(recorder) -> None:
    recorder.error = RuntimeError("bug")

    with pytest.raises(RuntimeError, match="bug"):
        _run(_manifest(), ports=_ports())


def test_a_cancellation_is_recorded_as_cancelled_and_propagates(recorder) -> None:
    recorder.error = ToolboxOperationCancelled("operation_cancelled")
    records = _Records()

    with pytest.raises(ToolboxOperationCancelled):
        _run(_manifest(), ports=_ports(records))

    [record] = records.records
    assert record["applied"] == "cancelled"


# ── The request bounds (B1) ─────────────────────────────────────────────────


def _payload(element_id: str, *pages: int) -> dict[str, Any]:
    return {
        "id": element_id,
        "type": "paragraph",
        "input_fingerprint": "sha256:" + "0" * 64,
        "text": "x",
        "placements": [{"page_number": page, "bbox": [0, 0, 1, 1]} for page in pages],
    }


def _overlay(overlay_id: str, page: int) -> dict[str, Any]:
    return {
        "id": overlay_id,
        "page_number": page,
        "bbox": [0, 0, 1, 1],
        "text": "̸",
        "input_fingerprint": "sha256:" + "0" * 64,
    }


def _within_bounds(request: dict[str, Any]) -> bool:
    return (
        len(request["pages"]) <= toolbox_inline_math.MAX_PAGES
        and len(request["elements"]) <= toolbox_inline_math.MAX_ELEMENTS
        and len(request["overlay_candidates"]) <= toolbox_inline_math.MAX_OVERLAYS
    )


def test_more_pages_than_one_request_takes_are_split() -> None:
    elements = [_payload(f"p{page}", page) for page in range(1, 451)]

    requests = toolbox_inline_math.bounded_requests(
        policy="fonts", elements=elements, overlays=[]
    )

    assert [len(request["pages"]) for request in requests] == [200, 200, 50]
    assert all(_within_bounds(request) for request in requests)
    assert [e["id"] for r in requests for e in r["elements"]] == [e["id"] for e in elements]


def test_more_elements_than_one_request_takes_are_split() -> None:
    elements = [_payload(f"p{index}", 1 + index // 100) for index in range(4500)]

    requests = toolbox_inline_math.bounded_requests(
        policy="fonts", elements=elements, overlays=[]
    )

    assert [len(request["elements"]) for request in requests] == [2000, 2000, 500]
    assert all(_within_bounds(request) for request in requests)
    assert [e["id"] for r in requests for e in r["elements"]] == [e["id"] for e in elements]


def test_each_request_carries_only_the_overlays_on_its_pages() -> None:
    elements = [_payload(f"p{page}", page) for page in range(1, 4)]
    # 1500 overlays on each page: two pages already exceed one request's bound.
    overlays = [_overlay(f"o{page}-{index}", page) for page in (1, 2, 3) for index in range(1500)]

    requests = toolbox_inline_math.bounded_requests(
        policy="fonts", elements=elements, overlays=overlays
    )

    assert [request["pages"] for request in requests] == [[1], [2], [3]]
    assert all(_within_bounds(request) for request in requests)
    for request in requests:
        [page] = request["pages"]
        assert {o["page_number"] for o in request["overlay_candidates"]} == {page}
        assert len(request["overlay_candidates"]) == 1500


def test_an_element_spanning_pages_keeps_them_in_one_request() -> None:
    elements = [_payload("a", *range(1, 200)), _payload("b", 199, 200, 201)]

    requests = toolbox_inline_math.bounded_requests(
        policy="fonts", elements=elements, overlays=[]
    )

    assert [[e["id"] for e in r["elements"]] for r in requests] == [["a"], ["b"]]
    assert requests[1]["pages"] == [199, 200, 201]


def test_a_document_past_the_bounds_is_marked_request_by_request(recorder, monkeypatch) -> None:
    """B1 regression: past a bound the stage sends several requests, each
    within it, and applies every answer and its own overlays."""
    monkeypatch.setattr(toolbox_inline_math, "MAX_ELEMENTS", 1)
    slash = _element("slash", text="̸", left=181.0, top=214.0, right=186.0, bottom=228.0)
    first, second = _element("p1"), _element("p2", left=60.0, right=570.0)
    records = _Records()
    manifest = _manifest(first, second, slash)

    counts = _run(manifest, ports=_ports(records))

    # The detached slash is prose too, so it is its own third request.
    assert [[e["id"] for e in r["elements"]] for r in recorder.requests] == [
        ["p1"], ["p2"], ["slash"]
    ]
    assert all(
        [o["id"] for o in request["overlay_candidates"]] == ["slash"]
        for request in recorder.requests
    )
    assert first.text == "$h=0$" and second.text == "$h=0$"
    assert counts == {"elements": 2, "marked": 2, "unmatched": 0}
    assert [record["applied"] for record in records.records][:2] == ["adopted", "adopted"]
    assert manifest.extractor.configuration["inline_math_detection"] == "fonts"


def test_a_capability_lost_mid_document_keeps_the_earlier_marks(recorder, monkeypatch) -> None:
    """An absence on the second request stops the remaining ones; the first
    request's marks stay and the detection is recorded unavailable."""
    monkeypatch.setattr(toolbox_inline_math, "MAX_ELEMENTS", 1)
    first, second = _element("p1"), _element("p2", left=60.0, right=570.0)
    manifest = _manifest(first, second)

    def lose_it() -> None:
        if len(recorder.requests) == 2:
            recorder.error = ToolboxCapabilityNotFound("capability_not_found")

    recorder.on_call = lose_it

    counts = _run(manifest)

    assert first.text == "$h=0$" and second.text == "h = 0"
    assert counts == {"elements": 1, "marked": 1, "unmatched": 0}
    assert manifest.extractor.configuration["inline_math_detection"] == "unavailable"


def test_an_outage_mid_document_keeps_the_earlier_marks_and_propagates(
    recorder, monkeypatch
) -> None:
    """#1162: an outage on the second request is no absence, so no later request
    is sent and the error escapes; the first request's adopted marks stay (the
    Core does not roll a document back)."""
    monkeypatch.setattr(toolbox_inline_math, "MAX_ELEMENTS", 1)
    first, second = _element("p1"), _element("p2", left=60.0, right=570.0)
    manifest = _manifest(first, second)

    def lose_it() -> None:
        if len(recorder.requests) == 2:
            recorder.error = ToolboxProviderUnavailable("down")

    recorder.on_call = lose_it

    with pytest.raises(ToolboxProviderUnavailable):
        _run(manifest)

    assert len(recorder.requests) == 2
    assert first.text == "$h=0$" and second.text == "h = 0"
    assert "inline_math_detection" not in manifest.extractor.configuration
