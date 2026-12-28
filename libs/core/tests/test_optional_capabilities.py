"""A method's optional, degradable Toolbox capabilities (#848).

``picture-description``, ``formula-recognizer`` and ``table-enrichment`` call
the Toolbox, but each call that fails degrades one element, not the method.
They declare those calls in ``METHOD_OPTIONAL_CAPABILITIES``: the gate
reports a missing one as ``degraded_methods`` and never rules the method out.
When the gate has the manifest, the report is per document: a call the
document will not make is not reported (#859).
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest
from assembly_support import delivered
from core_config_support import core_config, toolbox_config
from pddl_support import build_element, build_manifest, build_obligation

from acessilia_core.manifest.models import BoundingBox, PageDescriptor, Provenance
from acessilia_core.pipeline.handlers.registry import METHOD_HANDLERS
from acessilia_core.planning import optional_report, toolbox_gate
from acessilia_sdk.toolbox import TOOLBOX_CAPABILITIES, snapshot_from_payloads
from acessilia_sdk.toolbox.clients.math import RECOGNIZE_V2_VERSION
from acessilia_sdk.toolbox.clients.pdf import RENDER_V3_VERSION

CONTRACT_SNAPSHOT = Path(__file__).parent / "fixtures" / "toolbox-contract.json"
OPTIONAL = (
    "picture-description", "formula-recognizer", "table-enrichment", "formula-region-classifier",
    "inline-math-marker",
)
#: The ones whose optional calls include ``pdf.render``: the inline math only
#: calls the marking capability (``document.math.mark_inline``).
RENDERING = tuple(method for method in OPTIONAL if method != "inline-math-marker")
#: The methods the #859 acceptance names for a source that cannot be rendered.
RENDERING_METHODS = ("picture-description", "formula-recognizer", "table-enrichment")
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _snapshot(*, without: tuple[str, ...] = ()):
    """The captured staging catalogue, less the capabilities in ``without``."""
    payload = json.loads(CONTRACT_SNAPSHOT.read_text(encoding="utf-8"))
    capabilities = [item for item in payload["capabilities"] if item["id"] not in without]
    providers = [
        {**item, "capabilities": [c for c in item["capabilities"] if c not in without]}
        for item in payload["providers"]
    ]
    return snapshot_from_payloads(capabilities, providers, fetched_at=0.0)


def _snapshot_versions(versions: dict[str, tuple[int, ...]]):
    """The captured staging catalogue with only ``versions`` of each id it names.

    Every other capability keeps all its published versions."""
    payload = json.loads(CONTRACT_SNAPSHOT.read_text(encoding="utf-8"))
    capabilities = [
        item
        for item in payload["capabilities"]
        if item["version"] in versions.get(item["id"], (item["version"],))
    ]
    return snapshot_from_payloads(capabilities, payload["providers"], fetched_at=0.0)


def _config(gate: str, *, detection: str = "fonts"):
    return replace(
        core_config(document={"inline_math_detection": detection}),
        toolbox=toolbox_config(availability_gate=gate),
    )


def _boxed(element):
    """The element with a page and a box, as a PDF extraction leaves it."""
    element.provenance = [
        Provenance(
            page_number=1,
            bbox=BoundingBox(left=0.0, top=0.0, right=10.0, bottom=10.0),
        )
    ]
    return element


def _manifest(media_type: str, elements, obligations):
    """A manifest of ``elements`` whose source is ``media_type``."""
    for index, obligation in enumerate(obligations, start=1):
        obligation.id = f"o-{index}"
    manifest = build_manifest(elements, obligations)
    manifest.source.media_type = media_type
    return manifest


def _three_steps(media_type: str):
    """A picture, a formula and a table, with the steps that work on them."""
    elements = [
        _boxed(build_element("p-1", "picture", text="A chart")),
        _boxed(build_element("f-1", "formula", text="x = 1")),
        _boxed(build_element("t-1", "table", text="a b")),
    ]
    obligations = [
        build_obligation("describe-images", ["p-1"], ["picture-description", "human-review"]),
        build_obligation("recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]),
        build_obligation("enrich-tables", ["t-1"], ["table-enrichment", "human-review"]),
    ]
    return _manifest(media_type, elements, obligations)


def _cache(monkeypatch, *, without=()):
    """Make ``decide`` read the staging catalogue without ``without``."""

    class Cache:
        last_error = None

        async def get(self):
            return _snapshot(without=without)

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())


def test_an_optional_method_may_also_declare_a_required_capability() -> None:
    """#1135: ``picture-description`` and ``table-enrichment`` need one of the two
    docstruct capabilities and keep their other calls optional, so the two maps
    may overlap.

    The required call rules the method out when the catalogue lacks it; the
    optional ones only mark it degraded. Both are reported apart.
    """
    assert set(OPTIONAL) <= set(toolbox_gate.METHOD_OPTIONAL_CAPABILITIES)
    assert set(toolbox_gate.METHOD_OPTIONAL_CAPABILITIES) & set(
        toolbox_gate.METHOD_TOOLBOX_REQUIREMENTS
    ) == {"picture-description", "table-enrichment"}
    for method, calls in toolbox_gate.METHOD_OPTIONAL_CAPABILITIES.items():
        assert method in METHOD_HANDLERS, method
        assert all(item.capability_id in TOOLBOX_CAPABILITIES for item in calls(None, core_config())), method


def test_the_staging_catalogue_degrades_nothing() -> None:
    decision = toolbox_gate.evaluate(OPTIONAL, _snapshot(), mode="enforce", config=_config("enforce"))

    assert decision.degraded == {}
    assert set(decision.optional) == set(OPTIONAL)
    assert decision.optional["formula-recognizer"][0][0] == toolbox_gate.capability_ref(
        "math.recognize", RECOGNIZE_V2_VERSION
    )


def test_the_formula_gate_checks_the_versions_the_handler_calls() -> None:
    """RV-01 (#1131): the formula path calls ``math.recognize@2`` on the
    provider its version binds, and ``pdf.render@3`` for the crop. The gate
    used to check each id's default version, so a Toolbox publishing only the
    older revisions was reported fully available and every crop then failed as
    ``crop_unavailable``, while one publishing only the newer revisions was
    reported degraded although it could serve."""
    older = _snapshot_versions({"math.recognize": (1,), "pdf.render": (1, 2)})
    decision = toolbox_gate.evaluate(
        ("formula-recognizer",), older, mode="enforce", config=_config("enforce")
    )

    assert [ref for ref, _ in decision.optional["formula-recognizer"]] == [
        toolbox_gate.capability_ref("math.recognize", RECOGNIZE_V2_VERSION),
        toolbox_gate.capability_ref("pdf.render", RENDER_V3_VERSION),
    ]
    reasons = " ".join(decision.degraded["formula-recognizer"])
    assert "math.recognize" in reasons and "v2" in reasons
    assert "pdf.render" in reasons and "v3" in reasons

    newer = _snapshot_versions({"math.recognize": (2,), "pdf.render": (3,)})
    decision = toolbox_gate.evaluate(
        ("formula-recognizer",), newer, mode="enforce", config=_config("enforce")
    )

    assert decision.degraded == {}


def test_a_missing_optional_capability_degrades_without_ruling_out() -> None:
    """Without ``pdf.render`` the methods that render run degraded; none is
    blocked, none gets a requirement, so the planner keeps them."""
    decision = toolbox_gate.evaluate(
        OPTIONAL, _snapshot(without=("pdf.render",)), mode="enforce", config=_config("enforce")
    )

    assert set(decision.degraded) == set(RENDERING)
    assert all("pdf.render" in " ".join(reasons) for reasons in decision.degraded.values())
    assert decision.blocked == {}
    # Only the capabilities #1135 made requirements are ones; the crop stays optional.
    assert set(decision.catalogue_facts().requirements) & set(OPTIONAL) == {
        "picture-description",
        "table-enrichment",
    }
    metadata = decision.to_metadata()
    assert set(metadata["degraded_methods"]) == set(RENDERING)
    assert metadata["applied"] is False


def test_without_the_text_layer_the_inline_math_and_the_tables_degrade() -> None:
    """``document.math.mark_inline`` is optional for the inline math (M4b) and
    for the tables' cell marks."""
    decision = toolbox_gate.evaluate(
        OPTIONAL, _snapshot(without=("document.math.mark_inline",)), mode="enforce",
        config=_config("enforce"),
    )

    assert set(decision.degraded) == {"inline-math-marker", "table-enrichment"}
    assert decision.blocked == {}


def test_only_the_method_that_calls_it_is_degraded() -> None:
    decision = toolbox_gate.evaluate(
        OPTIONAL, _snapshot(without=("math.recognize",)), mode="enforce", config=_config("enforce")
    )

    assert list(decision.degraded) == ["formula-recognizer"]


def test_without_a_catalogue_nothing_is_reported_degraded() -> None:
    """Without a snapshot nothing is known; ``catalog_error`` says why."""
    decision = toolbox_gate.evaluate(
        OPTIONAL, None, mode="enforce", config=_config("enforce"), catalog_error="down"
    )

    assert decision.degraded == {}
    assert decision.catalog_error == "down"


def test_the_degraded_methods_survive_the_checkpoint() -> None:
    decision = toolbox_gate.evaluate(
        OPTIONAL, _snapshot(without=("pdf.render",)), mode="enforce", config=_config("enforce")
    )

    restored = toolbox_gate.AvailabilityDecision.from_metadata(
        json.loads(json.dumps(decision.to_metadata())), _config("enforce").toolbox
    )

    assert restored.degraded == decision.degraded
    assert restored.optional == decision.optional
    assert restored.document_filtered == decision.document_filtered


def test_a_checkpoint_from_before_the_optional_calls_restores_none() -> None:
    restored = toolbox_gate.AvailabilityDecision.from_metadata(
        {"mode": "enforce", "requirements": {}}, _config("enforce").toolbox
    )

    assert (restored.optional, restored.degraded) == ({}, {})


@pytest.mark.asyncio
async def test_a_document_with_only_optional_calls_reads_the_catalogue(monkeypatch) -> None:
    """A document whose only Toolbox calls are optional still has its
    catalogue read, so its degradation is reported."""
    reads: list[int] = []

    class Cache:
        last_error = None

        async def get(self):
            reads.append(1)
            return _snapshot(without=("pdf.render",))

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())
    describe = build_obligation("describe-images", ["p-1"], ["picture-description", "human-review"])
    manifest = build_manifest([build_element("p-1", "picture")], [describe])

    decision = await toolbox_gate.decide(manifest, _config("enforce"))

    assert reads == [1]
    assert list(decision.degraded) == ["picture-description"]


# The review of #856.


def test_a_generator_of_methods_is_checked_like_a_list() -> None:
    """Item 1: ``evaluate`` read its argument twice; a generator lost the
    required checks on the second pass."""
    snapshot = _snapshot(without=("pdf.render",))

    from_list = toolbox_gate.evaluate(["pymupdf-region"], snapshot, mode="enforce", config=_config("enforce"))
    from_generator = toolbox_gate.evaluate(
        (method for method in ["pymupdf-region"]), snapshot, mode="enforce", config=_config("enforce")
    )

    assert from_generator.blocked == from_list.blocked != {}


def test_an_empty_provider_is_the_one_the_client_calls() -> None:
    """Item 2: an empty provider setting is the registry default, as the
    client resolves it, for required and optional calls alike; it no longer
    blocks a method the client runs."""
    config = replace(
        core_config(),
        toolbox=toolbox_config(providers={"toolbox_pdf_provider": ""}, availability_gate="enforce"),
    )

    decision = toolbox_gate.evaluate(
        ["pymupdf-region", "picture-description"], _snapshot(), mode="enforce", config=config
    )

    assert decision.blocked == {}
    assert decision.requirements["pymupdf-region"] == [("pdf.render@2", "pymupdf-pdf")]
    assert decision.optional["picture-description"] == [("pdf.render@2", "pymupdf-pdf")]


@pytest.mark.asyncio
async def test_off_reads_no_catalogue_for_optional_calls(monkeypatch) -> None:
    reads: list[int] = []

    class Cache:
        last_error = None

        async def get(self):
            reads.append(1)

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())
    describe = build_obligation("describe-images", ["p-1"], ["picture-description", "human-review"])

    decision = await toolbox_gate.decide(build_manifest([build_element("p-1", "picture")], [describe]), _config("off"))

    assert reads == [] and decision.degraded == {}


@pytest.mark.asyncio
async def test_a_replan_report_adds_the_calls_of_its_new_elements(monkeypatch) -> None:
    """#996: a picture read as a formula adds ``math.recognize`` on the replan."""
    _cache(monkeypatch, without=("math.recognize",))
    config = _config("enforce")
    picture = _boxed(build_element("p-1", "picture", text="A chart"))
    initial_obligations = [
        build_obligation(
            "describe-images", ["p-1"], ["picture-description", "human-review"]
        )
    ]
    initial = _manifest("application/pdf", [picture], initial_obligations)
    decision = await toolbox_gate.decide(initial, config)

    assert decision.degraded == {}

    formula = _boxed(build_element("f-1", "formula", text="x = 1"))
    updated = _manifest(
        "application/pdf",
        [picture, formula],
        [
            *initial_obligations,
            build_obligation(
                "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
            ),
        ],
    )

    refreshed = optional_report.refresh_optional_report(decision, updated, config)

    assert refreshed is not None
    assert "formula-recognizer" in refreshed.degraded
    assert any(
        "math.recognize" in reason
        for reason in refreshed.degraded["formula-recognizer"]
    )
    assert "picture-description" in refreshed.optional
    assert refreshed.catalog_revision == decision.catalog_revision


@pytest.mark.asyncio
async def test_a_resumed_plan_is_amended_before_execution(monkeypatch) -> None:
    """#996: the restored planning state already carries the new degradation."""
    from types import SimpleNamespace

    from pddl_support import build_orchestrator

    from acessilia_core.pipeline.checkpointing import PHASE_PLAN, manifest_payload
    from acessilia_core.planning.planner_agent import PlannerAgent

    _cache(monkeypatch, without=("math.recognize",))
    config = _config("enforce")
    picture = _boxed(build_element("p-1", "picture", text="A chart"))
    picture_obligation = build_obligation(
        "describe-images", ["p-1"], ["picture-description", "human-review"]
    )
    initial = _manifest("application/pdf", [picture], [picture_obligation])
    decision = await toolbox_gate.decide(initial, config)
    assert "formula-recognizer" not in decision.degraded

    formula = _boxed(build_element("f-1", "formula", text="x = 1"))
    formula_obligation = build_obligation(
        "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
    )
    formula_obligation.selected = True
    updated = _manifest(
        "application/pdf", [picture, formula], [picture_obligation, formula_obligation]
    )
    _, plan = PlannerAgent().plan(updated, catalogue=decision.catalogue_facts())
    state = {
        "plan": plan.model_dump(mode="json", by_alias=True),
        "manifest": manifest_payload(updated),
        "availability": decision.to_metadata(),
    }
    ctx = SimpleNamespace(
        checkpoints=SimpleNamespace(
            load=lambda phase: state if phase == PHASE_PLAN else None,
            accept=lambda phase: None,
        ),
        config=config,
    )

    planning = await build_orchestrator()._load_or_build_plan(ctx, updated)

    assert "formula-recognizer" in planning.availability.degraded
    assert any(
        "math.recognize" in reason
        for reason in planning.availability.degraded["formula-recognizer"]
    )


@pytest.mark.asyncio
async def test_a_replan_delivers_the_new_optional_call(monkeypatch) -> None:
    """#996: the report returned by the replan loop names the new formula method."""
    import asyncio
    from types import SimpleNamespace

    from pddl_support import build_orchestrator

    from acessilia_core.pipeline.checkpointing import RunCheckpoints
    from acessilia_core.ports import RunPorts

    _cache(monkeypatch, without=("math.recognize",))
    config = _config("enforce")
    picture = _boxed(build_element("p-1", "picture", text="A chart"))
    initial_obligation = build_obligation(
        "describe-images", ["p-1"], ["picture-description", "human-review"]
    )
    initial_obligation.selected = True
    initial = _manifest("application/pdf", [picture], [initial_obligation])
    decision = await toolbox_gate.decide(initial, config)

    formula = _boxed(build_element("f-1", "formula", text="x = 1"))
    formula_obligation = build_obligation(
        "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
    )
    formula_obligation.selected = True
    updated = _manifest(
        "application/pdf", [picture, formula], [initial_obligation, formula_obligation]
    )
    failed = SimpleNamespace(
        replan_required=True,
        status="replan-required",
        steps=[SimpleNamespace(status="failed")],
    )
    completed = SimpleNamespace(replan_required=False, status="completed", steps=[])
    calls = []

    async def run_plan(*_args, **_kwargs):
        calls.append(1)
        return updated, completed

    async def no_save(*_args, **_kwargs):
        return None

    orchestrator = build_orchestrator(max_replans=1)
    orchestrator.max_discovery_replans = 0
    monkeypatch.setattr(orchestrator, "_run_plan", run_plan)
    monkeypatch.setattr(orchestrator, "_build_plan", lambda *args, **kwargs: ("plan", None))
    monkeypatch.setattr(RunCheckpoints, "save_plan", no_save)

    result = await orchestrator._replan_until_done(
        initial,
        failed,
        "first-plan",
        None,
        [],
        None,
        asyncio.get_running_loop(),
        checkpoints=RunCheckpoints(None, config),
        planning_manifest=initial,
        availability=decision,
        config=config,
        replans=0,
        executor=orchestrator._run_executor(config, RunPorts.none()),
    )

    availability = result[4]
    degraded = availability.to_metadata()["degraded_methods"]
    assert len(calls) == 1
    assert "formula-recognizer" in degraded
    assert any("math.recognize" in reason for reason in degraded["formula-recognizer"])


@pytest.mark.asyncio
async def test_refresh_uses_the_frozen_evidence_without_deciding_again(
    monkeypatch,
) -> None:
    """#996: the refresh must not read the current catalogue or network."""
    _cache(monkeypatch, without=("math.recognize",))
    config = _config("enforce")
    picture = _boxed(build_element("p-1", "picture", text="A chart"))
    initial = _manifest(
        "application/pdf",
        [picture],
        [
            build_obligation(
                "describe-images", ["p-1"], ["picture-description", "human-review"]
            )
        ],
    )
    decision = await toolbox_gate.decide(initial, config)

    def fail(*_args, **_kwargs):
        raise AssertionError("the refresh consulted the catalogue again")

    monkeypatch.setattr(toolbox_gate, "decide", fail)
    formula = _boxed(build_element("f-1", "formula", text="x = 1"))
    updated = _manifest(
        "application/pdf",
        [picture, formula],
        [
            build_obligation(
                "describe-images", ["p-1"], ["picture-description", "human-review"]
            ),
            build_obligation(
                "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
            ),
        ],
    )

    refreshed = optional_report.refresh_optional_report(decision, updated, config)

    assert refreshed is not None
    assert "formula-recognizer" in refreshed.degraded


def test_the_optional_evidence_survives_the_checkpoint() -> None:
    config = _config("enforce")
    snapshot = _snapshot(without=("math.recognize",))
    decision = toolbox_gate.evaluate(
        ["picture-description"], snapshot, mode="enforce", config=config
    )
    restored = toolbox_gate.AvailabilityDecision.from_metadata(
        json.loads(json.dumps(decision.to_metadata())), config.toolbox
    )

    assert restored.optional_evidence == decision.optional_evidence
    assert restored.optional_evidence is not None
    assert any(
        "math.recognize" in reason
        for reasons in restored.optional_evidence.values()
        for reason in reasons
    )


def test_a_missing_evidence_marks_the_report_partial(monkeypatch) -> None:
    """A plan with no Toolbox method cannot invent the snapshot it never read (#996)."""
    _cache(monkeypatch, without=("math.recognize",))
    config = _config("enforce")
    picture = _boxed(build_element("p-1", "picture", text="A chart"))
    initial = _manifest(
        "application/pdf",
        [picture],
        [build_obligation("describe-image", ["p-1"], ["vision-description", "human-review"])],
    )
    decision = asyncio.run(toolbox_gate.decide(initial, config))
    assert decision.optional_evidence is None

    formula = _boxed(build_element("f-1", "formula", text="x = 1"))
    updated = _manifest(
        "application/pdf",
        [picture, formula],
        [
            build_obligation("tailjoin", ["p-1"], ["tailjoin", "human-review"]),
            build_obligation(
                "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
            ),
        ],
    )

    refreshed = optional_report.refresh_optional_report(decision, updated, config)

    assert refreshed is not None
    assert refreshed.degraded == {}
    assert refreshed.report_partial_reason is not None
    assert "math.recognize" in refreshed.report_partial_reason
    assert "formula-recognizer" in refreshed.optional


def test_refresh_is_idempotent_and_keeps_the_planning_facts(monkeypatch) -> None:
    _cache(monkeypatch, without=("math.recognize",))
    config = _config("enforce")
    picture = _boxed(build_element("p-1", "picture", text="A chart"))
    initial = _manifest(
        "application/pdf",
        [picture],
        [
            build_obligation(
                "describe-images", ["p-1"], ["picture-description", "human-review"]
            )
        ],
    )
    decision = asyncio.run(toolbox_gate.decide(initial, config))
    formula = _boxed(build_element("f-1", "formula", text="x = 1"))
    updated = _manifest(
        "application/pdf",
        [picture, formula],
        [
            build_obligation(
                "describe-images", ["p-1"], ["picture-description", "human-review"]
            ),
            build_obligation(
                "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
            ),
        ],
    )

    first = optional_report.refresh_optional_report(decision, updated, config)
    second = optional_report.refresh_optional_report(first, updated, config)

    assert first is not None and second is not None
    assert second.optional == first.optional
    assert second.degraded == first.degraded
    assert second.report_partial_reason == first.report_partial_reason
    assert second.catalogue_facts() == decision.catalogue_facts()
    assert (
        second.blocked,
        second.requirements,
        second.offered,
        second.catalog_revision,
    ) == (
        decision.blocked,
        decision.requirements,
        decision.offered,
        decision.catalog_revision,
    )


@pytest.mark.asyncio
async def test_a_manifest_less_report_is_amended_without_a_filter_flag(
    monkeypatch,
) -> None:
    """A pre-#859 checkpoint keeps its per-method wording but learns the new call (#996)."""
    _cache(monkeypatch, without=("math.recognize",))
    config = _config("enforce")
    decision = toolbox_gate.evaluate(
        ["picture-description"],
        _snapshot(without=("math.recognize",)),
        mode="enforce",
        config=config,
    )
    picture = _boxed(build_element("p-1", "picture", text="A chart"))
    formula = _boxed(build_element("f-1", "formula", text="x = 1"))
    updated = _manifest(
        "application/pdf",
        [picture, formula],
        [
            build_obligation(
                "describe-images", ["p-1"], ["picture-description", "human-review"]
            ),
            build_obligation(
                "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
            ),
        ],
    )

    refreshed = optional_report.refresh_optional_report(decision, updated, config)

    assert refreshed is not None
    assert refreshed.document_filtered is False
    assert "formula-recognizer" in refreshed.degraded


@pytest.mark.asyncio
async def test_a_docx_reports_no_render_degradation(monkeypatch) -> None:
    """#859: a DOCX picture carries its bytes and a DOCX formula is not
    rendered, so none of the three methods is reported when ``pdf.render`` is
    missing."""

    class Cache:
        last_error = None

        async def get(self):
            return _snapshot(without=("pdf.render",))

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())

    decision = await toolbox_gate.decide(_three_steps(DOCX), _config("enforce"))

    assert decision.degraded == {}
    assert all(decision.optional[method] == [] for method in RENDERING_METHODS)


@pytest.mark.asyncio
async def test_a_pdf_still_reports_the_render_degradation(monkeypatch) -> None:
    """#859: the same document as a PDF has pages to crop, so the three
    methods are reported as ones that will run degraded."""

    class Cache:
        last_error = None

        async def get(self):
            return _snapshot(without=("pdf.render",))

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())

    decision = await toolbox_gate.decide(_three_steps("application/pdf"), _config("enforce"))

    assert decision.document_filtered is True
    assert decision.to_metadata()["document_filtered"] is True
    assert set(decision.degraded) == set(RENDERING_METHODS)
    assert all("pdf.render" in " ".join(reasons) for reasons in decision.degraded.values())
    assert decision.blocked == {}


@pytest.mark.asyncio
async def test_the_text_layer_report_follows_the_detection_and_the_media(monkeypatch) -> None:
    """#859: the span reader is called only in a PDF with the detection on, so
    only then do the inline math and the tables degrade without it."""

    class Cache:
        last_error = None

        async def get(self):
            return _snapshot(without=("document.math.mark_inline",))

    monkeypatch.setattr(toolbox_gate, "catalog_cache", lambda _toolbox: Cache())
    prose = _boxed(build_element("prose", "paragraph", text="A sentence with s(t) = t³."))
    table = _boxed(
        build_element(
            "t-1",
            "table",
            metadata={
                "table_ast": {
                    "header": [{"cells": [{"text": "a"}]}],
                    "body": [{"cells": [{"text": "b"}]}],
                }
            },
        )
    )
    obligations = [
        build_obligation("mark-inline-math", ["prose"], ["inline-math-marker", "human-review"]),
        build_obligation("enrich-tables", ["t-1"], ["table-enrichment", "human-review"]),
    ]
    elements = [prose, table]

    pdf = await toolbox_gate.decide(
        _manifest("application/pdf", elements, obligations), _config("enforce")
    )
    off = await toolbox_gate.decide(
        _manifest("application/pdf", elements, obligations), _config("enforce", detection="off")
    )
    docx = await toolbox_gate.decide(_manifest(DOCX, elements, obligations), _config("enforce"))

    assert set(pdf.degraded) == {"inline-math-marker", "table-enrichment"}
    assert off.degraded == {}
    assert docx.degraded == {}


@pytest.mark.asyncio
async def test_the_tables_report_the_text_layer_only_when_they_will_read_it(monkeypatch) -> None:
    """#1364: the text layer tells which structured tables of a PDF are only an image."""
    _cache(monkeypatch, without=("document.text.spans",))
    table_ast = {
        "header": [{"cells": [{"text": "a"}]}],
        "body": [{"cells": [{"text": "b"}]}],
    }
    structured = _boxed(build_element("t-1", "table", metadata={"table_ast": table_ast}))
    structured.provenance[0].bbox.coord_origin = "TOPLEFT"
    unread = _boxed(build_element("t-1", "table", text="a b"))
    obligation = build_obligation("enrich-tables", ["t-1"], ["table-enrichment", "human-review"])

    async def degraded(table, media_type="application/pdf", review=True):
        config = _config("enforce")
        config = replace(config, vision=replace(config.vision, table_visual_review=review))
        manifest = _manifest(media_type, [table], [obligation])
        manifest.pages = [
            PageDescriptor(page_number=1, width=600.0, height=800.0, element_ids=["t-1"])
        ]
        decision = await toolbox_gate.decide(manifest, config)
        return " ".join(decision.degraded.get("table-enrichment", []))

    assert "document.text.spans" in await degraded(structured)
    assert "document.text.spans" not in await degraded(structured, review=False)
    assert "document.text.spans" not in await degraded(structured, media_type=DOCX)
    assert "document.text.spans" not in await degraded(unread)


@pytest.mark.asyncio
async def test_a_pdf_table_read_in_the_step_still_reports_the_marking(monkeypatch) -> None:
    """#859 review: the step reads a table before it marks its cells, so a
    table with no AST yet still makes the marking call."""
    _cache(monkeypatch, without=("document.math.mark_inline",))
    table = _boxed(build_element("t-1", "table", text="a b"))
    obligation = build_obligation("enrich-tables", ["t-1"], ["table-enrichment", "human-review"])

    decision = await toolbox_gate.decide(
        _manifest("application/pdf", [table], [obligation]), _config("enforce")
    )

    assert list(decision.degraded) == ["table-enrichment"]
    assert "document.math.mark_inline" in " ".join(decision.degraded["table-enrichment"])


@pytest.mark.asyncio
async def test_a_table_backfilled_from_text_still_reports_a_possible_render(monkeypatch) -> None:
    """#859 with #1135's D3: the gate cannot ask the Toolbox whether the text
    will backfill, so it over-approximates and reports the crop as a possible
    call. The guarantee that such a table never calls ``pdf.render`` is the
    stage's order (the backfill is asked before the crop), tested there."""
    _cache(monkeypatch, without=("pdf.render",))
    table = _boxed(build_element("t-1", "table", text="| a | b |\n| c | d |"))
    obligation = build_obligation("enrich-tables", ["t-1"], ["table-enrichment", "human-review"])

    decision = await toolbox_gate.decide(
        _manifest("application/pdf", [table], [obligation]), _config("enforce")
    )

    assert set(decision.degraded) == {"table-enrichment"}
    assert {pair[0] for pair in decision.optional["table-enrichment"]} == {
        toolbox_gate.capability_ref("pdf.render"),
        toolbox_gate.capability_ref("document.math.mark_inline"),
    }


@pytest.mark.asyncio
async def test_the_formula_region_report_follows_the_document(monkeypatch, tmp_path) -> None:
    """#859: a region is cropped only for a renderable source and when it has
    no readable saved crop."""
    _cache(monkeypatch, without=("pdf.render",))
    formula = _boxed(build_element("f-1", "formula", text="x = 1"))
    obligation = build_obligation(
        "classify-formula-regions", ["f-1"], ["formula-region-classifier", "human-review"]
    )

    pdf = await toolbox_gate.decide(
        _manifest("application/pdf", [formula], [obligation]), _config("enforce")
    )
    docx = await toolbox_gate.decide(_manifest(DOCX, [formula], [obligation]), _config("enforce"))

    assert list(pdf.degraded) == ["formula-region-classifier"]
    assert docx.degraded == {}

    crop = tmp_path / "crop.png"
    crop.write_bytes(b"png")
    saved_formula = _boxed(
        build_element("f-2", "formula", text="x = 1", metadata={"region_crop": str(crop)})
    )
    saved = await toolbox_gate.decide(
        _manifest(
            "application/pdf",
            [saved_formula],
            [
                build_obligation(
                    "classify-formula-regions",
                    ["f-2"],
                    ["formula-region-classifier", "human-review"],
                )
            ],
        ),
        _config("enforce"),
    )

    assert saved.degraded == {}


@pytest.mark.asyncio
async def test_a_formula_without_a_page_makes_no_call(monkeypatch) -> None:
    """#859 review: the formula crop has no single-page fallback, so a
    pageless formula is left as ``no_page`` before ``math.recognize``."""
    _cache(monkeypatch, without=("math.recognize", "pdf.render"))
    formula = build_element("f-1", "formula", text="x = 1")
    formula.page_number = None
    obligation = build_obligation(
        "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
    )

    decision = await toolbox_gate.decide(
        _manifest("application/pdf", [formula], [obligation]), _config("enforce")
    )

    assert decision.degraded == {}


@pytest.mark.asyncio
async def test_an_unreadable_saved_crop_is_reported(monkeypatch) -> None:
    """#859 review: an unreadable ``region_crop`` falls through to a render."""
    _cache(monkeypatch, without=("pdf.render",))
    formula = _boxed(
        build_element(
            "f-1",
            "formula",
            text="x = 1",
            metadata={"region_crop": "/no/such/crop.png"},
        )
    )
    obligation = build_obligation(
        "recognize-formulas", ["f-1"], ["formula-recognizer", "human-review"]
    )

    decision = await toolbox_gate.decide(
        _manifest("application/pdf", [formula], [obligation]), _config("enforce")
    )

    assert list(decision.degraded) == ["formula-recognizer"]
    assert "pdf.render" in " ".join(decision.degraded["formula-recognizer"])


@pytest.mark.asyncio
async def test_a_picture_on_the_single_page_uses_the_fallback(monkeypatch) -> None:
    """#859 review: a picture without provenance uses the document's single
    page, as ``_extract_picture_bytes`` does."""
    _cache(monkeypatch, without=("pdf.render",))
    picture = build_element("p-1", "picture", text="A chart")
    picture.page_number = None
    obligation = build_obligation(
        "describe-images", ["p-1"], ["picture-description", "human-review"]
    )

    decision = await toolbox_gate.decide(
        _manifest("application/pdf", [picture], [obligation]), _config("enforce")
    )

    assert list(decision.degraded) == ["picture-description"]


@pytest.mark.asyncio
async def test_an_already_described_picture_needs_no_render(monkeypatch) -> None:
    """#859 review: the step leaves a described picture out."""
    _cache(monkeypatch, without=("pdf.render",))
    picture = _boxed(
        build_element(
            "p-1",
            "picture",
            text="A chart",
            metadata={"vision_description_complete": True},
        )
    )
    obligation = build_obligation(
        "describe-images", ["p-1"], ["picture-description", "human-review"]
    )

    decision = await toolbox_gate.decide(
        _manifest("application/pdf", [picture], [obligation]), _config("enforce")
    )

    assert decision.degraded == {}


@pytest.mark.asyncio
async def test_inline_math_needs_a_candidate_to_call_the_capability(monkeypatch) -> None:
    """#859 review: a prose element without a box is not a candidate for the
    detection, so it makes no call."""
    _cache(monkeypatch, without=("document.math.mark_inline",))
    prose = build_element("prose", "paragraph", text="A sentence with s(t) = t³.")
    obligation = build_obligation(
        "mark-inline-math", ["prose"], ["inline-math-marker", "human-review"]
    )

    decision = await toolbox_gate.decide(
        _manifest("application/pdf", [prose], [obligation]), _config("enforce")
    )

    assert decision.degraded == {}


def test_a_manifest_less_decision_keeps_the_may_wording(monkeypatch) -> None:
    """#859: without a manifest the report is per method, so the log cannot
    promise that the document will make the call."""
    warnings: list[str] = []
    monkeypatch.setattr(
        toolbox_gate.logger, "warning",
        lambda message, *args: warnings.append(message.format(*args)),
    )
    decision = toolbox_gate.evaluate(
        OPTIONAL, _snapshot(without=("pdf.render",)), mode="enforce", config=_config("enforce")
    )

    toolbox_gate.log_decision(decision)

    assert decision.document_filtered is False
    assert any("may run degraded" in message for message in warnings)


def test_a_degraded_method_reaches_the_output_and_the_log(monkeypatch, tmp_path) -> None:
    """Item 5: the warning and ``degraded_methods`` in the delivered
    ``pddl_toolbox_availability``, through a real run."""
    import asyncio
    from types import SimpleNamespace

    from pddl_support import build_orchestrator

    from acessilia_core.agents.model_calls import current_model_calls
    from acessilia_core.pipeline import orchestrator as pddl, preflight
    from acessilia_core.pipeline.handlers import (
        formula_regions as regions_method,
        pictures as picture_method,
    )
    from acessilia_core.ports import RunPorts

    async def nothing(*_args, **_kwargs):
        return None

    async def decide(manifest, config):
        return toolbox_gate.evaluate(
            toolbox_gate.requested_methods(manifest), _snapshot(without=("pdf.render",)),
            mode="enforce", config=config, manifest=manifest,
        )

    warnings: list[str] = []
    monkeypatch.setattr(pddl.logger, "warning", lambda message, *args: warnings.append(message.format(*args)))
    monkeypatch.setattr(toolbox_gate, "decide", decide)
    monkeypatch.setattr(preflight, "inspect_source_media", nothing)
    monkeypatch.setattr(regions_method, "_classify_formula_regions", nothing)
    monkeypatch.setattr(picture_method, "_enrich_picture_descriptions", nothing)
    prose = build_element(
        "prose", "paragraph",
        text="A paragraph with enough words to make the document read as text, not as a picture.",
    )
    manifest = build_manifest([prose, build_element("p-1", "picture", text="A chart")], [])
    orchestrator = build_orchestrator(max_replans=1)
    orchestrator.information_structural = SimpleNamespace(process=lambda *a, **k: manifest)

    payload = delivered(asyncio.run(orchestrator.execute(
        tmp_path / "doc.pdf", tmp_path, config=_config("enforce"),
        model_calls=current_model_calls(), ports=RunPorts.none(),
    ))).payload

    availability = payload["canonical_metadata"]["pddl_toolbox_availability"]
    assert list(availability["degraded_methods"]) == ["picture-description"]
    assert any("will run degraded" in message and "picture-description" in message for message in warnings)
