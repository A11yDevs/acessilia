"""The core writes the inline math of PDF prose as $…$ (#265, #1132).

Since C-09 the detection and the splice are the Toolbox's
``document.math.mark_inline@1``: these tests drive the Core's decisions -- the
targets, the policy, the stale marks and the atomic adoption -- against the
docstruct stand-in of the capability (``inline_math_support``).
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from assembly_support import delivered
from core_config_support import document_config, toolbox_config
from inline_math_support import InlineMathRecorder
from pddl_support import build_element, build_manifest, build_orchestrator

from acessilia_core.manifest.models import BoundingBox, PageDescriptor, Provenance
from acessilia_core.pipeline import orchestrator as pddl
from acessilia_core.pipeline.enrichment import inline_math as inline_math_stage
from acessilia_core.pipeline.handlers import (
    formula_recognition as formula_method,
    formula_regions as regions_method,
    pictures as picture_method,
)
from acessilia_core.ports import RunPorts

HEIGHT = 792.0


def _span(text, font, x, size=11.96, baseline=225.96):
    width = max(len(text), 1) * size * 0.5
    return {
        "text": text, "font": font, "size": size, "flags": 4,
        "bbox": [x, baseline - size * 0.75, x + width, baseline + size * 0.25],
        "origin": [x, baseline],
    }


def _page(*lines):
    return {"page_number": 1, "width": 612.0, "height": HEIGHT, "rotation": 0,
            "lines": [{"bbox": [0, 0, 0, 0], "spans": list(line)} for line in lines]}


PARAGRAPH_LINE = [
    _span("inicial", "CMR12", 60), _span("´e", "CMR12", 110), _span("s", "CMMI12", 130),
    _span("0", "CMR8", 137, size=7.97, baseline=227.76), _span("∈", "CMSY10", 145),
    _span("R", "MSBM10", 155), _span(",", "CMR12", 163), _span("h", "CMMI12", 175),
    _span("̸", "CMSY10", 183), _span("= 0", "CMR12", 183),
]
#: A display formula below the paragraph: its spans must not reach the paragraph.
DISPLAY_LINE = [_span("x", "CMMI12", 200, baseline=300.0), _span("= 1", "CMR12", 210, baseline=300.0)]


def _element(element_id, element_type, text, top, bottom, left=50.0, right=560.0, reading_order=1):
    element = build_element(element_id, element_type, text=text, reading_order=reading_order)
    # Docling boxes come with a bottom-left origin.
    element.provenance = [Provenance(page_number=1, bbox=BoundingBox(
        left=left, top=HEIGHT - top, right=right, bottom=HEIGHT - bottom, coord_origin="BOTTOMLEFT"))]
    return element


def _manifest():
    paragraph = _element("p1", "paragraph", "inicial ´ e s 0 ∈ R , h = 0", 210, 232)
    slash = _element("slash", "paragraph", "̸", 214, 228, left=181, right=186, reading_order=2)
    formula = _element("f1", "formula", "x = 1", 290, 305, reading_order=3)
    manifest = build_manifest([paragraph, slash, formula], [])
    manifest.pages = [PageDescriptor(page_number=1, height=HEIGHT, width=612.0,
                                     element_ids=["p1", "slash", "f1"])]
    return manifest


#: The run's Toolbox config: the caller passes it, not one built from the settings.
RUN_TOOLBOX = toolbox_config(use_remote_cache=False)


@pytest.fixture
def recorder(monkeypatch):
    """The capability stand-in, reading the paragraph's page."""
    return InlineMathRecorder(spans={1: _page(PARAGRAPH_LINE, DISPLAY_LINE)}).install(monkeypatch)


def _run(manifest, detection="fonts", ports=None):
    document = document_config(inline_math_detection=detection)
    return asyncio.run(
        inline_math_stage._mark_inline_math(
            manifest,
            Path("/tmp/amostra.pdf"),
            document,
            toolbox=RUN_TOOLBOX,
            ports=ports or RunPorts.none(),
        )
    )


def test_prose_gets_its_inline_math_and_formulas_are_left_alone(recorder):
    manifest = _manifest()

    counts = _run(manifest)

    paragraph, _, formula = manifest.elements
    assert paragraph.text == r"inicial ´ e $s_0\in\mathbb{R}$, $h\neq0$"
    assert paragraph.metadata["inline_math_detection"] == {"marked": 2, "unmatched": 0}
    assert formula.text == "x = 1"
    assert counts == {"elements": 1, "marked": 2, "unmatched": 0}
    assert recorder.requests[0]["pages"] == [1]
    assert manifest.extractor.configuration["inline_math_detection"] == "fonts"


def test_the_composed_slash_is_claimed_so_the_reattachment_skips_it(recorder):
    manifest = _manifest()

    _run(manifest)

    slash = manifest.elements[1]
    assert slash.metadata["negation_overlay"] == {"outcome": "inline-math", "host": "p1"}


def test_the_request_carries_top_left_placements_and_the_closed_parameters(recorder):
    manifest = _manifest()

    _run(manifest)

    request = recorder.requests[0]
    assert set(request) == {"contract", "pages", "policy", "elements", "overlay_candidates"}
    assert request["contract"] == "inline-math@1"
    assert request["policy"] == "fonts"
    element = next(item for item in request["elements"] if item["id"] == "p1")
    assert element["placements"][0]["bbox"] == [50.0, 210.0, 560.0, 232.0]
    [overlay] = request["overlay_candidates"]
    assert overlay["id"] == "slash"
    assert overlay["bbox"] == [181.0, 214.0, 186.0, 228.0]


def test_an_absent_capability_degrades_the_step_without_marking(monkeypatch, recorder):
    # An optional call (METHOD_OPTIONAL_CAPABILITIES): its absence records the
    # detection unavailable, never a local fallback and never a failure.
    from acessilia_sdk.toolbox.errors import ToolboxCapabilityNotFound

    recorder.error = ToolboxCapabilityNotFound("capability_not_found")
    manifest = _manifest()

    counts = _run(manifest)

    assert counts == {"elements": 0, "marked": 0, "unmatched": 0}
    assert manifest.elements[0].text == "inicial ´ e s 0 ∈ R , h = 0"
    assert manifest.extractor.configuration["inline_math_detection"] == "unavailable"


def test_an_unavailable_provider_escapes_instead_of_unavailable(monkeypatch, recorder):
    # #1162: an outage is not the optional capability's absence: it propagates
    # so the executor's policy decides (deferral, failure or recovery), and the
    # detection is not recorded unavailable.
    from acessilia_sdk.toolbox.errors import ToolboxProviderUnavailable

    recorder.error = ToolboxProviderUnavailable("document.math.mark_inline is down")
    manifest = _manifest()

    with pytest.raises(ToolboxProviderUnavailable):
        _run(manifest)

    assert manifest.elements[0].text == "inicial ´ e s 0 ∈ R , h = 0"
    assert "inline_math_detection" not in manifest.extractor.configuration


def test_spans_unavailable_degrades_without_mutating(monkeypatch, recorder):
    # A successful read with nothing readable: the documented degradation.
    recorder.spans = {1: {**_page(), "lines": []}}
    manifest = _manifest()

    counts = _run(manifest)

    assert counts == {"elements": 0, "marked": 0, "unmatched": 0}
    assert manifest.elements[0].text == "inicial ´ e s 0 ∈ R , h = 0"
    assert manifest.extractor.configuration["inline_math_detection"] == "unavailable"


def test_a_provider_output_invalid_answer_escapes_instead_of_unavailable(recorder):
    # A contract violation on the capability's own answer (ADR-0040) must not
    # be read as a mundane detection skip: it propagates for the obligation to
    # fail outright, instead of recording "unavailable".
    from acessilia_sdk.toolbox.errors import ToolboxProviderOutputInvalid

    recorder.error = ToolboxProviderOutputInvalid("bad schema")
    manifest = _manifest()

    with pytest.raises(ToolboxProviderOutputInvalid):
        _run(manifest)
    assert manifest.extractor.configuration.get("inline_math_detection") != "unavailable"


def test_a_cancelled_answer_escapes_instead_of_unavailable(recorder):
    # ADR-0035/#1082: cancellation is a terminal outcome, not a real outage.
    from acessilia_sdk.toolbox.errors import ToolboxOperationCancelled

    recorder.error = ToolboxOperationCancelled("operation_cancelled")
    manifest = _manifest()

    with pytest.raises(ToolboxOperationCancelled):
        _run(manifest)
    assert manifest.extractor.configuration.get("inline_math_detection") != "unavailable"


def test_off_does_not_call_the_toolbox(recorder):
    manifest = _manifest()

    _run(manifest, detection="off")

    assert recorder.requests == []
    assert manifest.elements[0].text == "inicial ´ e s 0 ∈ R , h = 0"


def test_other_media_are_skipped(recorder):
    manifest = _manifest()
    manifest.source.media_type = "image/png"

    _run(manifest)

    assert recorder.requests == []


# Characterization of the span geometry (#402), written on develop before it
# moved to docstruct.text.inline_math.


def _top_left(manifest):
    for element in manifest.elements:
        box = element.provenance[0].bbox
        element.provenance[0].bbox = BoundingBox(
            left=box.left, top=HEIGHT - box.top, right=box.right, bottom=HEIGHT - box.bottom,
            coord_origin="TOPLEFT")
    return manifest


def test_a_top_left_box_reads_the_same_spans(recorder):
    manifest = _top_left(_manifest())

    _run(manifest)

    paragraph, slash, _ = manifest.elements
    assert paragraph.text == r"inicial ´ e $s_0\in\mathbb{R}$, $h\neq0$"
    assert slash.metadata["negation_overlay"] == {"outcome": "inline-math", "host": "p1"}


def test_a_rotated_page_is_left_out(recorder):
    recorder.spans = {1: {**_page(PARAGRAPH_LINE, DISPLAY_LINE), "rotation": 90}}
    manifest = _manifest()

    assert _run(manifest) == {"elements": 0, "marked": 0, "unmatched": 0}
    assert "inline_math_detection" not in manifest.elements[0].metadata


def test_a_bottom_left_box_is_flipped_with_the_manifest_height(recorder):
    manifest = _manifest()

    assert _run(manifest)["marked"] == 2

    manifest = _manifest()
    manifest.pages[0].height = None

    assert _run(manifest)["marked"] == 0


def test_a_box_of_unknown_origin_is_left_out(recorder):
    manifest = _manifest()
    for element in manifest.elements:
        element.provenance[0].bbox.coord_origin = "UNKNOWN"

    assert _run(manifest)["marked"] == 0


# The second pass, after the plan inserted the blocks `rescue-omitted` restores (#599).

SOURCE = Path("/tmp/amostra.pdf")
FLAT = "inicial ´ e s 0 ∈ R , h = 0"


def _first_pass(manifest, ports, detection="fonts"):
    """The prose step before planning."""
    asyncio.run(
        inline_math_stage._mark_inline_math(
            manifest,
            SOURCE,
            document_config(inline_math_detection=detection),
            toolbox=RUN_TOOLBOX,
            ports=ports,
        )
    )


def _after_execution(manifest, ports, detection="fonts"):
    """The inline math step a replan runs for the blocks the plan added
    (#640, M4b; the pass after execution of #599 until 0.3.19)."""
    asyncio.run(
        inline_math_stage._enrich_inline_math(
            manifest,
            SOURCE,
            document_config(inline_math_detection=detection),
            toolbox=RUN_TOOLBOX,
            ports=ports,
        )
    )


def test_the_second_pass_marks_only_the_block_the_plan_added(recorder):
    ports = RunPorts.none()
    manifest = _manifest()
    _first_pass(manifest, ports)
    marked_before, _, _ = manifest.elements
    text_before = marked_before.text
    assert marked_before.metadata["inline_math_detection"] == {"marked": 2, "unmatched": 0}

    restored = _element("p2", "paragraph", FLAT, 210, 232, reading_order=4)
    manifest.elements.append(restored)

    _after_execution(manifest, ports)

    assert marked_before.text == text_before
    assert marked_before.metadata["inline_math_detection"] == {"marked": 2, "unmatched": 0}
    assert restored.text == r"inicial ´ e $s_0\in\mathbb{R}$, $h\neq0$"
    assert restored.metadata["inline_math_detection"] == {"marked": 2, "unmatched": 0}
    assert len(recorder.requests) == 2
    # The slash is prose-like too (a paragraph with a box), as it always was.
    assert [element["id"] for element in recorder.requests[1]["elements"]] == ["slash", "p2"]


def test_a_failed_capability_is_not_retried_behind_the_step(recorder):
    from acessilia_sdk.toolbox.errors import ToolboxProviderUnavailable

    recorder.error = ToolboxProviderUnavailable("down")
    manifest = _manifest()

    with pytest.raises(ToolboxProviderUnavailable):
        _after_execution(manifest, RunPorts.none())

    assert len(recorder.requests) == 1, "one call per step, never a local retry"
    assert manifest.elements[0].text == FLAT


def test_off_does_not_call_the_toolbox_in_the_second_pass(recorder):
    manifest = _manifest()

    _after_execution(manifest, RunPorts.none(), detection="off")

    assert recorder.requests == []
    assert manifest.elements[0].text == FLAT


def test_the_pipeline_marks_a_block_the_plan_restored(monkeypatch, tmp_path, recorder):
    """Through ``execute``: the block rescue-omitted inserts gets its `$…$`
    (#599), now on the replan, from the inline math step (#640, M4b)."""
    from types import SimpleNamespace

    from core_config_support import core_config

    from acessilia_core.agents.model_calls import current_model_calls
    from docstruct.canonical import build_canonical_document

    async def no_media(*_args, **_kwargs):
        return None, {}

    async def no_stage(*_args, **_kwargs):
        return None

    monkeypatch.setattr(pddl, "_inspect_media", no_media)
    monkeypatch.setattr(regions_method, "_classify_formula_regions", no_stage)
    monkeypatch.setattr(formula_method, "_enrich_formula_latex", no_stage)
    monkeypatch.setattr(picture_method, "_enrich_picture_descriptions", no_stage)

    planning = _manifest()
    orchestrator = build_orchestrator()
    orchestrator.information_structural = SimpleNamespace(process=lambda *_a, **_k: planning)

    real_run_plan = orchestrator._run_plan

    async def run_plan(plan, planning_manifest, *args, **kwargs):
        """The first plan runs and, like rescue-omitted, adds a block; the
        replan (the inline math step for that block) runs for real."""
        manifest, report = await real_run_plan(plan, planning_manifest, *args, **kwargs)
        if not any(element.id == "p2" for element in manifest.elements):
            manifest.elements.append(
                _element(
                    "p2", "paragraph", "inicial ´ e s 0 ∈ R , h = 0", 210, 232, reading_order=4
                )
            )
            manifest.pages[0].element_ids.append("p2")
            manifest.summary.element_count = len(manifest.elements)
        return manifest, report

    monkeypatch.setattr(orchestrator, "_run_plan", run_plan)

    payload = delivered(asyncio.run(
        orchestrator.execute(
            tmp_path / "amostra.pdf",
            tmp_path,
            config=core_config(),
            model_calls=current_model_calls(),
            ports=RunPorts.none(),
        )
    )).payload

    restored = next(
        block for page in payload["pages"] for block in page["blocks"] if block["id"] == "p2"
    )
    assert restored["text"] == r"inicial ´ e $s_0\in\mathbb{R}$, $h\neq0$"
    assert [request["pages"] for request in recorder.requests] == [[1], [1]]

    class _Enricher:
        def normalize(self, latex):
            return latex

        def to_mathml(self, latex):
            return f"<math>{latex}</math>"

        def verbalize(self, latex):
            return f"Formula: {latex}"

        def verbalize_inline(self, latex):
            return f"fala {latex}"

    document = build_canonical_document(payload, title="t", math_enricher=_Enricher())
    block = next(
        block for section in document["sections"] for block in section["blocks"]
        if block["id"] == "p2"
    )
    entries = block["metadata"]["inline_math"]
    assert [entry["source"] for entry in entries] == [
        r"s_0\in\mathbb{R}",
        r"h\neq0",
    ]
    assert all(entry.get("mathml") and entry.get("speech") for entry in entries)
