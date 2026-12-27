"""The Core's planning manifest has its own contract, picked by boundary and identity (#908, G06).

The Core and the Toolbox publish different schemas under
``processing-manifest:1.1.0`` (the ADR-0031 exception). These tests cover the
Core's own ``core-planning-manifest:1.0.0``: who accepts it, who refuses it,
that nothing probes one contract after the other, and that historical records
keep their bytes and their plan binding.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from structure_arrange_support import build_processing_manifest

from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.execution.binding import validate_binding
from acessilia_core.execution.executor import ExecutionResume
from acessilia_core.execution.models import ExecutionStepResult, MethodResult
from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.contracts import (
    CORE_PLANNING_SCHEMA_ID,
    HISTORICAL_SCHEMA_ID,
    CorePlanningManifest,
    ManifestContractError,
    ManifestOrigin,
    manifest_from_toolbox,
    read_planning_manifest,
)
from acessilia_core.manifest.document_adapter import (
    to_structured_document,
    with_structured_document,
)
from acessilia_core.manifest.models import (
    ProcessingManifest,
    validate_delivered_manifest,
)
from acessilia_core.manifest.schema import validate_manifest
from acessilia_core.manifest.toolbox_extractor import ToolboxExtraction
from acessilia_core.pipeline.checkpointing import checkpoint_manifest, manifest_payload
from acessilia_core.planning.models import NominalPlan
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import (
    PHASE_ENRICHED,
    PHASE_EXECUTION,
    PHASE_MANIFEST,
    PHASE_PLAN,
    NoRegionCache,
    RunPorts,
)
from acessilia_sdk.toolbox.errors import ToolboxContractViolation
from acessilia_sdk.toolbox.results.layout import read_manifest
from tests.core_config_support import core_config
from tests.pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    build_orchestrator,
)
from tests.test_checkpoint_identity import _counting_orchestrator, _run
from tests.test_run_ports import MemoryCheckpoints

ROOT = Path(__file__).resolve().parents[1]
CORE_SCHEMAS = ROOT / "schemas"
TOOLBOX_SCHEMAS = ROOT / "tests" / "fixtures" / "toolbox-schemas"
CORE_FIXTURES = ROOT / "libs" / "core" / "tests" / "fixtures"
CHECKPOINT = ManifestOrigin.CORE_CHECKPOINT
FILE = ManifestOrigin.FILE


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


HISTORICAL_SCHEMA = _json(CORE_SCHEMAS / "processing_manifest.schema.json")
CORE_SCHEMA = _json(CORE_SCHEMAS / "core_planning_manifest.schema.json")
TOOLBOX_SCHEMA = _json(TOOLBOX_SCHEMAS / "structured-document@1.json")


def _accepts(schema: dict[str, Any], payload: dict[str, Any]) -> bool:
    return Draft202012Validator(schema).is_valid(payload)


def _manifest() -> ProcessingManifest:
    obligations = [
        build_obligation("repair-heading-hierarchy", ["a"], ["human-review"]).model_copy(
            update={"id": name, "selected": True}
        )
        for name in ("o-run", "o-later")
    ]
    return build_manifest([build_element("a", "heading", text="Title")], obligations)


def _historical(**changes: Any) -> dict[str, Any]:
    return {**manifest_payload(_manifest()), **changes}


def _core(**changes: Any) -> dict[str, Any]:
    return _historical(**{"$schema": CORE_PLANNING_SCHEMA_ID, "schema_version": "1.0.0", **changes})


def _without(payload: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in payload.items() if key not in keys}


# --- selection ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "origin", "contract"),
    [
        pytest.param(_core(), CHECKPOINT, CorePlanningManifest, id="core-checkpoint"),
        pytest.param(_core(), FILE, CorePlanningManifest, id="core-file"),
        pytest.param(_historical(), CHECKPOINT, ProcessingManifest, id="historical-checkpoint"),
        pytest.param(_historical(), FILE, ProcessingManifest, id="historical-file"),
        pytest.param(_without(_historical(), "$schema"), CHECKPOINT, ProcessingManifest, id="absent-identity"),
        pytest.param(
            _without(_historical(), "$schema", "schema_version"), CHECKPOINT, ProcessingManifest,
            id="absent-identity-and-version",
        ),
        pytest.param(_historical(**{"$schema": "anything"}), CHECKPOINT, ProcessingManifest, id="arbitrary-identity"),
    ],
)
def test_the_contract_follows_the_boundary_and_the_declared_identity(payload, origin, contract):
    manifest = read_planning_manifest(payload, origin=origin)

    assert type(manifest) is contract
    expected = {"$schema": HISTORICAL_SCHEMA_ID, "schema_version": "1.1.0", **payload}
    assert manifest_payload(manifest) == expected


@pytest.mark.parametrize("origin", [CHECKPOINT, FILE])
@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(_core(schema_version="1.1.0"), id="core-identity-historical-version"),
        pytest.param(_core(schema_version="2.0.0"), id="core-identity-unknown-version"),
        pytest.param(_without(_core(), "schema_version"), id="core-identity-no-version"),
        pytest.param(
            _core(**{"$schema": "urn:a11y-devs:schema:core-planning-manifest:2.0.0"}), id="later-core-contract"
        ),
        pytest.param(
            _historical(**{"$schema": "urn:a11y-devs:schema:core-planning-manifest:1.1.0"}),
            id="later-core-contract-historical-version",
        ),
        pytest.param(_historical(schema_version="1.0.0"), id="historical-identity-core-version"),
        pytest.param(_historical(schema_version="1.2.0"), id="historical-identity-unknown-version"),
        pytest.param(_historical(schema_version=None), id="null-version"),
        pytest.param(_without(_core(), "$schema"), id="core-version-no-identity"),
        pytest.param([], id="not-an-object"),
    ],
)
def test_an_unknown_or_contradictory_identity_is_refused_before_validation(monkeypatch, payload, origin):
    def validated(*_args, **_kwargs):
        raise AssertionError("a validator ran on a payload with no known contract")

    monkeypatch.setattr(ProcessingManifest, "model_validate", validated)

    with pytest.raises(ManifestContractError):
        read_planning_manifest(payload, origin=origin)


@pytest.mark.parametrize(
    "payload", [_without(_historical(), "$schema"), _historical(**{"$schema": "anything"})], ids=["absent", "arbitrary"]
)
def test_only_a_core_checkpoint_may_omit_or_garble_the_historical_identity(payload):
    assert read_planning_manifest(payload, origin=CHECKPOINT)
    with pytest.raises(ManifestContractError):
        read_planning_manifest(payload, origin=FILE)


def test_an_invalid_core_manifest_is_not_retried_under_the_historical_contract():
    payload = _core(revision=0)
    with pytest.raises(ValidationError) as error:
        read_planning_manifest(payload, origin=CHECKPOINT)
    assert error.value.title == "CorePlanningManifest"


# --- boundaries with the Toolbox ----------------------------------------------------------------


def _build(tmp_path: Path, document: dict[str, Any]) -> ProcessingManifest:
    now = datetime(2026, 12, 23, tzinfo=timezone.utc)
    source = tmp_path / "sample.pdf"
    source.write_bytes(b"%PDF-test")
    return build_processing_manifest(source, ToolboxExtraction(
        document={"document": document}, started_at=now, completed_at=now, duration_ms=0,
        version="toolbox-test", configuration={},
    ))


def _toolbox_document() -> dict[str, Any]:
    return _json(ROOT / "tests" / "fixtures" / "toolbox-v2-contract.json")["document"]


def test_a_shape_both_schemas_accept_is_refused_from_the_wrong_origin():
    document = _toolbox_document()
    assert _accepts(HISTORICAL_SCHEMA, document) and _accepts(TOOLBOX_SCHEMA, document)

    with pytest.raises(ManifestContractError, match="Toolbox result"):
        read_planning_manifest(document, origin=ManifestOrigin.TOOLBOX_RESULT)


def test_a_toolbox_result_enters_only_through_the_builder(tmp_path):
    document = _toolbox_document()

    # What enters is the historical contract; only a job turns it into the Core's (#908).
    assert type(_build(tmp_path, document)) is ProcessingManifest
    assert manifest_payload(_build(tmp_path, document))["$schema"] == HISTORICAL_SCHEMA_ID
    # ``$schema`` is optional in the Toolbox's contract.
    assert _build(tmp_path, _without(document, "$schema")).schema_ref == HISTORICAL_SCHEMA_ID


@pytest.mark.parametrize("identity", [CORE_PLANNING_SCHEMA_ID, "urn:a11y-devs:schema:layout-analysis:1", "", None])
def test_the_builder_refuses_a_document_of_another_contract(tmp_path, identity):
    document = {**_toolbox_document(), "$schema": identity}

    with pytest.raises(ManifestContractError, match="not a Toolbox structured document"):
        _build(tmp_path, document)
    with pytest.raises(ManifestContractError):
        manifest_from_toolbox(_core())


@pytest.mark.parametrize("reason", ["outside-plan", "failure-budget-exhausted", None])
def test_deferred_reason_belongs_to_the_core_contract_only(reason):
    def with_reason(payload):
        payload = copy.deepcopy(payload)
        payload["obligations"][1]["deferred_reason"] = reason
        return payload

    core = with_reason(_core())
    assert _accepts(CORE_SCHEMA, core)
    assert validate_manifest(core) == []
    assert read_planning_manifest(core, origin=CHECKPOINT).obligations[1].deferred_reason == reason

    # The same record in the Toolbox's own identity: only the field is at fault.
    operational = _historical()
    assert _accepts(TOOLBOX_SCHEMA, operational)
    read_manifest(operational)
    assert not _accepts(TOOLBOX_SCHEMA, with_reason(operational))
    with pytest.raises(ToolboxContractViolation, match=r"obligations\[1\]: unknown properties"):
        read_manifest(with_reason(operational))
    with pytest.raises(ToolboxContractViolation, match="schema_version"):
        read_manifest(_core())


# --- the reader that predates the contract ------------------------------------------------------


def test_a_reader_that_only_knows_1_1_0_refuses_the_new_record():
    """``ProcessingManifest`` is, unchanged, the model released Cores read with."""
    with pytest.raises(ValidationError) as error:
        ProcessingManifest.model_validate(_core())
    assert [item["loc"] for item in error.value.errors()] == [("schema_version",)]
    assert not _accepts(HISTORICAL_SCHEMA, _core())


def test_a_new_record_never_omits_what_makes_an_old_reader_refuse_it():
    # Without ``schema_version`` the old reader would accept the record as 1.1.0.
    payload = _without(_core(), "schema_version")
    assert ProcessingManifest.model_validate(payload).schema_version == "1.1.0"

    assert not _accepts(CORE_SCHEMA, payload)
    with pytest.raises(ValidationError):
        CorePlanningManifest.model_validate(payload)
    manifest = CorePlanningManifest.model_validate(_core())
    assert manifest.model_dump(mode="json", by_alias=True, exclude_defaults=True)["schema_version"] == "1.0.0"


def test_the_new_contract_keeps_the_shape_of_the_historical_one():
    def shape(schema):
        schema = copy.deepcopy(schema)
        for key in ("$id", "title", "description"):
            schema.pop(key)
        for key in ("$schema", "schema_version"):
            schema["properties"].pop(key)
        schema["required"] = [key for key in schema["required"] if key not in ("$schema", "schema_version")]
        return schema

    assert shape(CORE_SCHEMA) == shape(HISTORICAL_SCHEMA)
    assert CORE_SCHEMA["$id"] == CORE_SCHEMA["properties"]["$schema"]["const"] == CORE_PLANNING_SCHEMA_ID
    assert CORE_SCHEMA["properties"]["schema_version"]["const"] == "1.0.0"
    assert {"$schema", "schema_version"} <= set(CORE_SCHEMA["required"])


# --- historical records -------------------------------------------------------------------------


def test_the_real_0_3_26_record_keeps_its_hash_and_its_plan_binding():
    fixture = _json(CORE_FIXTURES / "job-goals-core-0.3.26.json")
    plan = NominalPlan.model_validate(fixture["plan"])

    manifest = read_planning_manifest(fixture["planning_manifest"], origin=CHECKPOINT)

    assert type(manifest) is ProcessingManifest
    digest = json_sha256(manifest_payload(manifest))
    assert digest == "cc9387f6fab0948665a8935b632c70a53a75f10685b742c42921404c27f79f22"
    assert digest == plan.manifest_sha256 == json_sha256(fixture["planning_manifest"])
    saved = checkpoint_manifest(fixture["execution"]["manifest"], manifest)
    validate_binding(PlannerAgent().domain, plan, manifest, resumed=saved)


def test_the_core640_record_keeps_its_plan_binding():
    fixture = _json(CORE_FIXTURES / "core640" / "v1" / "planning.json")

    manifest = read_planning_manifest(fixture["manifest"], origin=CHECKPOINT)

    assert type(manifest) is ProcessingManifest
    assert manifest_payload(manifest) == fixture["manifest"]
    validate_binding(PlannerAgent().domain, NominalPlan.model_validate(fixture["plan"]), manifest)


def test_changing_only_the_identity_breaks_the_plan_binding():
    historical = ProcessingManifest.model_validate(_historical())
    _, plan = PlannerAgent().plan(historical, selected_roots=["o-run"])
    relabelled = read_planning_manifest(_core(), origin=CHECKPOINT)

    validate_binding(PlannerAgent().domain, plan, historical)
    with pytest.raises(ValueError):
        validate_binding(PlannerAgent().domain, plan, relabelled)


# --- a job keeps its contract -------------------------------------------------------------------


@pytest.mark.parametrize("payload", [_historical(), _core()], ids=["historical", "core"])
def test_a_job_plans_runs_and_resumes_in_the_contract_it_started_with(payload):
    executor = build_orchestrator().executor
    executor.registry.register("human-review", lambda *_: MethodResult(success=True, validated=True))
    planning = read_planning_manifest(payload, origin=CHECKPOINT)
    _, plan = PlannerAgent().plan(planning, selected_roots=["o-run", "o-later"])
    snapshots: list[dict[str, Any]] = []

    finished, report = executor.execute(plan, planning, on_step=lambda item: snapshots.append(copy.deepcopy(item)))
    assert report.status == "completed"
    middle = snapshots[len(snapshots) // 2]
    resumed, report = executor.execute(plan, planning, resume=ExecutionResume(
        manifest=read_planning_manifest(middle["manifest"], origin=CHECKPOINT),
        results=[ExecutionStepResult.model_validate(item) for item in middle["results"]],
    ))

    assert report.status == "completed"
    assert {item["manifest"]["$schema"] for item in snapshots} == {payload["$schema"]}
    for manifest in (finished, resumed):
        validate_delivered_manifest(manifest)
        rebuilt = with_structured_document(manifest, to_structured_document(manifest))
        assert type(rebuilt) is type(manifest) is type(planning)
        assert manifest_payload(rebuilt)["$schema"] == payload["$schema"]


@pytest.mark.parametrize(("planned", "saved"), [(_historical(), _core()), (_core(), _historical())])
def test_the_executor_refuses_to_resume_a_manifest_of_another_contract(planned, saved):
    """A direct caller is checked too, before any handler runs."""
    calls: list[str] = []
    executor = build_orchestrator().executor
    executor.registry.register("human-review", lambda _manifest, obligation_id: calls.append(obligation_id))
    planning = read_planning_manifest(planned, origin=CHECKPOINT)
    _, plan = PlannerAgent().plan(planning, selected_roots=["o-run"])

    with pytest.raises(ManifestContractError, match="the job uses"):
        executor.execute(plan, planning, resume=ExecutionResume(
            manifest=read_planning_manifest(saved, origin=CHECKPOINT), results=[],
        ))
    assert calls == []


def _relabel(checkpoints: MemoryCheckpoints, phase: str, **identity: str) -> None:
    payload = copy.deepcopy(checkpoints.phases[phase])
    payload["manifest"].update(identity)
    checkpoints.phases[phase] = payload


async def _stopped_job(monkeypatch, tmp_path):
    counts = dict.fromkeys(("media", "extraction", "enrichment", "planning"), 0)
    orchestrator = _counting_orchestrator(monkeypatch, counts)
    checkpoints = MemoryCheckpoints("job-908")
    # A job that started before the Core's own contract: the option was off then.
    started_with = core_config(document={"core_planning_manifest": False})
    await _run(orchestrator, tmp_path, started_with, checkpoints)
    for phase in (PHASE_MANIFEST, PHASE_ENRICHED, PHASE_PLAN, PHASE_EXECUTION):
        assert checkpoints.phases[phase]["manifest"]["$schema"] == HISTORICAL_SCHEMA_ID
    counts.update(dict.fromkeys(("media", "extraction", "enrichment", "planning"), 0))
    return orchestrator, checkpoints, counts


@pytest.mark.asyncio
async def test_the_pipeline_continues_a_job_saved_in_the_new_contract(monkeypatch, tmp_path):
    orchestrator, checkpoints, counts = await _stopped_job(monkeypatch, tmp_path)
    _relabel(checkpoints, PHASE_MANIFEST, **{"$schema": CORE_PLANNING_SCHEMA_ID, "schema_version": "1.0.0"})
    for phase in (PHASE_ENRICHED, PHASE_PLAN, PHASE_EXECUTION):
        checkpoints.remove(phase)

    await _run(orchestrator, tmp_path, core_config(), checkpoints)

    assert (counts["extraction"], counts["enrichment"], counts["planning"]) == (0, 1, 1)
    for phase in (PHASE_ENRICHED, PHASE_PLAN, PHASE_EXECUTION):
        assert checkpoints.phases[phase]["manifest"]["$schema"] == CORE_PLANNING_SCHEMA_ID
        assert checkpoints.phases[phase]["manifest"]["schema_version"] == "1.0.0"


@pytest.mark.asyncio
@pytest.mark.parametrize("phase", [PHASE_MANIFEST, PHASE_ENRICHED, PHASE_PLAN])
async def test_the_pipeline_refuses_an_unknown_contract_and_keeps_the_record(monkeypatch, tmp_path, phase):
    orchestrator, checkpoints, counts = await _stopped_job(monkeypatch, tmp_path)
    _relabel(checkpoints, phase, **{"$schema": "urn:a11y-devs:schema:core-planning-manifest:9.0.0"})
    before = copy.deepcopy(checkpoints.phases)

    with pytest.raises(ManifestContractError, match="unknown planning manifest contract"):
        await _run(orchestrator, tmp_path, core_config(), checkpoints)

    assert not any(counts[stage] for stage in ("media", "extraction", "enrichment", "planning"))
    assert checkpoints.phases == before


CORE_IDENTITY = {"$schema": CORE_PLANNING_SCHEMA_ID, "schema_version": "1.0.0"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "core_phases",
    [
        pytest.param((PHASE_MANIFEST,), id="extraction-core-enrichment-historical"),
        pytest.param((PHASE_ENRICHED, PHASE_PLAN), id="extraction-historical-enrichment-core"),
        pytest.param((PHASE_MANIFEST, PHASE_ENRICHED), id="enrichment-core-plan-historical"),
        pytest.param((PHASE_PLAN,), id="enrichment-historical-plan-core"),
    ],
)
async def test_two_valid_phases_in_different_contracts_are_not_one_job(monkeypatch, tmp_path, core_phases):
    orchestrator, checkpoints, counts = await _stopped_job(monkeypatch, tmp_path)
    for phase in core_phases:
        _relabel(checkpoints, phase, **CORE_IDENTITY)
    for phase in (PHASE_MANIFEST, PHASE_ENRICHED, PHASE_PLAN):
        assert read_planning_manifest(checkpoints.phases[phase]["manifest"], origin=CHECKPOINT)
    before = copy.deepcopy(checkpoints.phases)

    with pytest.raises(ManifestContractError, match="the job uses"):
        await _run(orchestrator, tmp_path, core_config(), checkpoints)

    assert not any(counts[stage] for stage in ("media", "extraction", "enrichment", "planning"))
    assert checkpoints.phases == before


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", [{}, CORE_IDENTITY], ids=["historical", "core"])
async def test_phases_in_one_contract_resume_without_redoing_work(monkeypatch, tmp_path, identity):
    orchestrator, checkpoints, counts = await _stopped_job(monkeypatch, tmp_path)
    for phase in (PHASE_MANIFEST, PHASE_ENRICHED, PHASE_PLAN, PHASE_EXECUTION):
        _relabel(checkpoints, phase, **identity)

    await _run(orchestrator, tmp_path, core_config(), checkpoints)

    assert not any(counts[stage] for stage in ("media", "extraction", "enrichment", "planning"))


@pytest.mark.asyncio
async def test_the_pipeline_refuses_an_execution_saved_in_another_contract(monkeypatch, tmp_path):
    orchestrator, checkpoints, _counts = await _stopped_job(monkeypatch, tmp_path)
    # The real plan run, not the stub the other phases stop at.
    monkeypatch.setattr(orchestrator, "_run_plan", type(orchestrator)._run_plan.__get__(orchestrator))
    _relabel(checkpoints, PHASE_EXECUTION, **CORE_IDENTITY)
    before = copy.deepcopy(checkpoints.phases[PHASE_EXECUTION])

    with pytest.raises(ManifestContractError, match="the job uses"):
        await orchestrator.execute(
            tmp_path / "doc.pdf", tmp_path, config=core_config(), model_calls=current_model_calls(),
            ports=RunPorts(region_cache=NoRegionCache(), checkpoints=checkpoints, operations=None),
        )

    assert checkpoints.phases[PHASE_EXECUTION] == before


# --- one definition per ``$id`` in a resolver ---------------------------------------------------


def _resources(node: Any, where: str) -> Iterator[tuple[str, str, Any]]:
    """Every schema resource in ``node``: the root and any embedded ``$id``."""
    if isinstance(node, dict):
        if isinstance(node.get("$id"), str):
            yield node["$id"], where, node
        for key, value in node.items():
            yield from _resources(value, f"{where}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _resources(value, f"{where}/{index}")


def _conflicts(schemas: Iterable[tuple[str, Any]]) -> set[str]:
    """The ``$id`` that a resolver holding ``schemas`` would find twice."""
    seen: dict[str, str] = {}
    repeated = set()
    for name, schema in schemas:
        for identity, where, _node in _resources(schema, name):
            if identity in seen:
                repeated.add(identity)
            seen[identity] = where
    return repeated


def _published(directory: Path) -> dict[str, Any]:
    return {path.name: _json(path) for path in sorted(directory.glob("*.json"))}


def test_no_resolver_holds_two_schemas_under_one_id():
    core, toolbox = _published(CORE_SCHEMAS), _published(TOOLBOX_SCHEMAS)
    assert "layout-analysis@1.json" in toolbox and "core_planning_manifest.schema.json" in core

    assert _conflicts(core.items()) == set()
    assert _conflicts(toolbox.items()) == set()
    # The one known collision is the historical exception: those two are never
    # loaded together. The new contract coexists with everything the Toolbox publishes.
    assert _conflicts([*core.items(), *toolbox.items()]) == {HISTORICAL_SCHEMA_ID}
    core.pop("processing_manifest.schema.json")
    assert _conflicts([*core.items(), *toolbox.items()]) == set()


def test_a_manifest_embedded_in_layout_analysis_cannot_take_a_known_id():
    toolbox = _published(TOOLBOX_SCHEMAS)
    layout = toolbox["layout-analysis@1.json"]
    # Embedded without its own ``$id``, so its ``$ref`` resolve inside the layout.
    embedded = layout["$defs"]["ProcessingManifest"]
    assert "$id" not in embedded and [item[0] for item in _resources(layout, "")] == [layout["$id"]]
    # It is the Toolbox's definition, not the Core's.
    assert "deferred_reason" not in layout["$defs"]["Obligation"]["properties"]

    for identity in (HISTORICAL_SCHEMA_ID, CORE_PLANNING_SCHEMA_ID):
        embedded["$id"] = identity
        schemas = [*toolbox.items(), ("core_planning_manifest.schema.json", CORE_SCHEMA)]
        assert _conflicts(schemas) == {identity}
