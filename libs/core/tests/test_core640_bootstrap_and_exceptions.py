"""PL-05 (#640): bootstrap and accepted exceptions keep their boundaries.

Bootstrap is initial knowledge acquisition outside the plan; ADR-0036
invalidates selectively; ``human-review`` runs only inside a valid plan and
never satisfies the obligation it reviews; ADR-0026 gates every export.
"""

from __future__ import annotations

import asyncio
import json
import re
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from assembly_support import assembled_pages
from core_config_support import core_config, toolbox_config
from pddl_support import READ, build_element, build_manifest, build_orchestrator

from acessilia_core.export import pandoc_exporter
from acessilia_core.export.messages import MSG_CANONICAL_SCHEMA_FAILED
from acessilia_core.i18n import t
from acessilia_core.manifest.contracts import CorePlanningManifest
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.checkpointing import RunCheckpoints
from acessilia_core.pipeline.formula_conversions import record_conversion
from acessilia_core.pipeline.orchestrator import _RunContext
from acessilia_core.planning.models import NominalPlan
from acessilia_core.ports import PHASE_MANIFEST, PHASE_PLAN, RunPorts

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/core640/v1/planning.json").read_text(encoding="utf-8")
)


class _RecordingCheckpoints:
    """A job's checkpoint port that records which phases the run wrote."""

    options: dict = {}

    def __init__(self) -> None:
        self.saved: list[str] = []

    def load(self, phase):
        return None

    def save(self, phase, payload):
        self.saved.append(phase)

    def discard(self, *_args, **_kwargs):
        return None


class _Extractor:
    def __init__(self, manifest: ProcessingManifest) -> None:
        self.manifest = manifest
        self.calls = 0

    def process(self, *_args, **_kwargs):
        self.calls += 1
        return self.manifest


class _PlannerMustNotRun:
    """Fails the test if bootstrap asks for a plan."""

    def __getattr__(self, name):
        raise AssertionError(f"bootstrap touched the planner: {name}")


# 1. Bootstrap stays outside the plan -----------------------------------------


def test_bootstrap_extraction_neither_generates_nor_requires_a_plan(tmp_path):
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.7")
    manifest = build_manifest([build_element("p1", "paragraph", text="Texto.")], [])
    orchestrator = build_orchestrator()
    orchestrator.information_structural = _Extractor(manifest)
    orchestrator._planner = _PlannerMustNotRun()
    port = _RecordingCheckpoints()
    config = core_config()
    ctx = _RunContext(
        file_path=source, source_path=source, effective_mode="medio", status_callback=None,
        config=config, ports=RunPorts.none(),
        checkpoints=RunCheckpoints(port, config),
    )

    extracted = asyncio.run(
        orchestrator._load_or_extract_manifest(ctx, presentation=False, media_configuration={})
    )

    # The extraction itself, under the contract a new job starts with (#908).
    assert type(extracted) is CorePlanningManifest
    assert extracted.elements == manifest.elements
    assert orchestrator.information_structural.calls == 1
    assert port.saved == [PHASE_MANIFEST]
    assert PHASE_PLAN not in port.saved
    assert extracted.obligations == []


def test_bootstrap_enrichment_does_not_generate_or_require_a_plan(tmp_path, monkeypatch):
    from acessilia_core.pipeline import orchestrator as orchestrator_module
    from acessilia_core.ports import PHASE_ENRICHED

    prepared = []

    async def prepare(manifest, inspection, **_kwargs):
        prepared.append(manifest)

    monkeypatch.setattr(orchestrator_module, "_prepare_pictures", prepare)
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-1.7")
    manifest = build_manifest([build_element("p1", "paragraph", text="Texto.")], [])
    orchestrator = build_orchestrator()
    orchestrator._planner = _PlannerMustNotRun()
    port = _RecordingCheckpoints()
    config = core_config()
    ctx = _RunContext(
        file_path=source, source_path=source, effective_mode="medio", status_callback=None,
        config=config, ports=RunPorts.none(),
        checkpoints=RunCheckpoints(port, config),
    )

    asyncio.run(orchestrator._load_or_enrich_manifest(ctx, manifest, None, {}))

    assert prepared == [manifest]
    assert PHASE_ENRICHED in port.saved
    assert PHASE_PLAN not in port.saved


def test_document_structure_extract_is_not_a_plan_method():
    registry = build_orchestrator().executor.registry
    assert registry.names(), "the real registry must not be empty"
    assert registry.get("document.structure.extract") is None
    assert not any("structure.extract" in name for name in registry.names())
    plan = NominalPlan.model_validate(deepcopy(FIXTURE["plan"]))
    assert not any("extract" in (getattr(step, "method", None) or "") for step in plan.steps)


# 2. ADR-0036: selective invalidation ----------------------------------------


def _converted(formula, variables=frozenset()):
    formula.metadata["mathml"] = "<math/>"
    formula.metadata["verbalization"] = "fala"
    record_conversion(formula, "mathml", "<math/>", variables)
    record_conversion(formula, "verbalization", "fala", variables)


def test_a_new_variable_invalidates_only_the_dependent_formula_not_satisfied_obligations():
    from acessilia_core.manifest.models import Obligation

    done = Obligation(
        id="o-done", kind="review-paragraph", target_ids=["p1"],
        admissible_methods=["human-review"], method_costs={"human-review": 1},
        rationale="x", status="satisfied",
    )
    manifest = build_manifest(
        [
            build_element("dependent", "formula", text="h(12+h)", reading_order=1, metadata=dict(READ)),
            build_element("independent", "formula", text="x = 1", reading_order=2, metadata=dict(READ)),
            build_element("p1", "paragraph", text="seja $h \\neq 0$", reading_order=3),
        ],
        [done],
    )
    dependent, independent, _ = manifest.elements
    _converted(dependent)
    _converted(independent)

    assembled_pages(manifest)

    assert "mathml" not in dependent.metadata and "verbalization" not in dependent.metadata
    assert independent.metadata["mathml"] == "<math/>"
    assert independent.metadata["verbalization"] == "fala"
    assert [item.status for item in manifest.obligations] == ["satisfied"]


def test_invalidation_without_a_changed_input_drops_nothing():
    manifest = build_manifest(
        [build_element("f", "formula", text="h(12+h)"), build_element("p", "paragraph", text="sem variaveis", reading_order=2)],
        [],
    )
    _converted(manifest.elements[0])
    assembled_pages(manifest)
    assert manifest.elements[0].metadata["mathml"] == "<math/>"


# 3. human-review needs a valid plan and never satisfies ---------------------


def _fixture_inputs():
    return (
        ProcessingManifest.model_validate(deepcopy(FIXTURE["manifest"])),
        NominalPlan.model_validate(deepcopy(FIXTURE["plan"])),
    )


def test_human_review_under_a_valid_plan_does_not_satisfy_the_obligation():
    manifest, plan = _fixture_inputs()
    updated, report = build_orchestrator().executor.execute(plan, manifest)

    reviewed = {step.obligation_id: step for step in report.steps if step.obligation_id}
    assert set(reviewed) == {"o-first", "o-dependent", "o-independent"}
    assert all(step.status == "failed" for step in reviewed.values())
    assert all(item.status != "satisfied" for item in updated.obligations)
    assert report.status != "completed"


def test_human_review_is_unreachable_without_a_valid_plan():
    manifest, plan = _fixture_inputs()
    payload = plan.model_dump(mode="json", by_alias=True)
    payload["domain"]["domain_sha256"] = "0" * 64
    invalid = NominalPlan.model_validate(payload)
    executor = build_orchestrator().executor
    calls = []
    executor.registry.register("human-review", lambda *_: calls.append("ran"))

    with pytest.raises(ValueError, match=re.escape("domain.pddl was changed after planning")):
        executor.execute(invalid, manifest)

    assert calls == []


def test_a_plan_without_a_review_step_never_calls_human_review():
    manifest, plan = _fixture_inputs()
    payload = plan.model_dump(mode="json", by_alias=True)
    steps = [s for s in payload["steps"] if s.get("method") != "human-review"]
    for index, step in enumerate(steps):
        step["index"] = index
    payload["steps"] = steps
    payload["selected_obligations"] = []
    payload["expected_total_cost"] = sum(s["expected_cost"] for s in steps)
    reviewless = NominalPlan.model_validate(payload)
    assert [s.action for s in reviewless.steps] == ["start-job", "complete-job"]
    calls = []
    executor = build_orchestrator().executor
    executor.registry.register("human-review", lambda *_: calls.append("ran"))

    executor.execute(reviewless, manifest)

    assert calls == []


# 4. ADR-0026 export gate on the bootstrap path ------------------------------


def _bootstrap_document():
    from assembly_support import delivered_payload
    from canonical_document_support import build_canonical_document

    manifest = build_manifest([build_element("p1", "paragraph", text="Texto inicial.")], [])
    payload = delivered_payload(
        file_path=Path("/tmp/doc.pdf"), manifest=manifest,
        plan=SimpleNamespace(plan_id="p", planner="internal", expected_total_cost=0),
        planner_backend="internal",
        execution_report=SimpleNamespace(status="completed", execution_id="e"),
        comparison=None,
    )

    class _Enricher:
        normalize = staticmethod(lambda latex: latex)
        to_mathml = staticmethod(lambda latex: "<math/>")
        verbalize = staticmethod(lambda latex: "fala")

    return build_canonical_document(payload, title="Bootstrap", math_enricher=_Enricher())


def test_a_bootstrap_only_document_exports_through_the_gate(tmp_path):
    output = tmp_path / "result.txt"
    assert pandoc_exporter.export_accessible_document(
        _bootstrap_document(), output, format_name="txt", toolbox=toolbox_config()
    ) == output
    assert "Texto inicial." in output.read_text(encoding="utf-8")


def test_a_schema_invalid_bootstrap_document_is_rejected_before_any_serializer(tmp_path, monkeypatch):
    document = _bootstrap_document()
    document["sections"][0]["blocks"][0]["type"] = "not-a-canonical-type"
    reached = []
    monkeypatch.setattr(pandoc_exporter, "export_canonical", lambda *a, **k: reached.append("txt"))
    output = tmp_path / "out" / "result.txt"
    expected = t(MSG_CANONICAL_SCHEMA_FAILED).format(path="/sections/0/blocks/0/type", rule="enum")

    with pytest.raises(ValueError, match=re.escape(expected)):
        pandoc_exporter.export_accessible_document(document, output, format_name="txt")

    assert reached == []
    assert not output.parent.exists()
