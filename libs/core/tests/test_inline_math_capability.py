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
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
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


def test_an_operational_failure_is_recorded_as_failed_before_it_raises(recorder) -> None:
    recorder.error = ToolboxProviderUnavailable("down")
    records = _Records()
    manifest = _manifest()

    with pytest.raises(ToolboxProviderUnavailable):
        _run(manifest, ports=_ports(records))

    [record] = records.records
    assert record["applied"] == "failed"
    [marker] = [item for item in manifest.observations if item.kind == CAPABILITY_FAILURE_KIND]
    assert marker.evidence["retryable"] is True


def test_a_cancellation_is_recorded_as_cancelled_and_propagates(recorder) -> None:
    recorder.error = ToolboxOperationCancelled("operation_cancelled")
    records = _Records()

    with pytest.raises(ToolboxOperationCancelled):
        _run(_manifest(), ports=_ports(records))

    [record] = records.records
    assert record["applied"] == "cancelled"
