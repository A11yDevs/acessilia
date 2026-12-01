"""The causal formula stage in a run: profile, fallback, rollback, payload (#934 PR 3c-3c-2)."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from causal_support import SearchPlanner
from core_config_support import default_core_config
from pddl_support import build_element, build_manifest
from test_causal_catalogue import pilot_snapshot
from test_causal_checkpoint_store import MemoryCheckpoints
from test_causal_stage import MATHML, _obligation, _writer
from test_payload_elements_characterization import _element, _manifest, _plan, _report

from acessilia_core.execution.causal_actions import CausalActionRegistry
from acessilia_core.execution.causal_checkpoint_store import (
    CausalCheckpointConflict,
    JobCausalCheckpointStore,
)
from acessilia_core.pipeline import causal_runtime, causal_stage
from acessilia_core.pipeline.causal_runtime import (
    discard_causal_checkpoint,
    profile_options,
    profile_stage,
    require_profile,
    run_causal_formulas,
)
from acessilia_core.pipeline.payload import build_pddl_structured_payload
from acessilia_core.ports import PHASE_CAUSAL, RunPorts

LATEX = r"a(b+c) = \frac{1}{2}"


@pytest.fixture
def planner(tmp_path):
    path = tmp_path / "fast-downward.py"
    path.write_text("")
    return path


@pytest.fixture
def stage(monkeypatch):
    """The stage's remote inputs replaced: the catalogue, the planner, the vision model and the handlers."""
    state = SimpleNamespace(snapshot=pilot_snapshot(default_core_config()), failing=False, made=[])

    class Cache:
        async def get(self):
            return state.snapshot

    def registry(config, *, source=None, vision=None):
        convert = _writer("mathml", MATHML, state.made)
        if state.failing:
            def convert(manifest, element_ids):
                raise RuntimeError("a handler defect")
        return CausalActionRegistry({"math.convert@1": convert,
                                     "math.verbalize@1": _writer("verbalization", "a times b", state.made)})

    monkeypatch.setattr(causal_runtime.toolbox_gate, "catalog_cache", lambda toolbox: Cache())
    monkeypatch.setattr(causal_runtime, "CausalPlanningEngine", lambda fast_downward: SearchPlanner())
    monkeypatch.setattr(causal_runtime, "VisionAgent", lambda **kwargs: object())
    monkeypatch.setattr(causal_stage, "formula_action_registry", registry)
    return state


def _job(tmp_path):
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF- the document")
    formula = build_element("f1", "formula", text=LATEX, metadata={}, reading_order=1)
    manifest = build_manifest([formula], [_obligation("f1")])
    manifest.source.sha256 = hashlib.sha256(source.read_bytes()).hexdigest()
    return manifest, source


def _run(manifest, source, tmp_path, planner, checkpoints=None):
    config = default_core_config()
    config = dataclasses.replace(config, paths=dataclasses.replace(config.paths, data_dir=tmp_path))
    ports = RunPorts(region_cache=RunPorts.none().region_cache, checkpoints=checkpoints, operations=None)
    return asyncio.run(run_causal_formulas(manifest, config=config, ports=ports, source_path=source, mode="medio",
                                           fast_downward=planner))


# --- the profile --------------------------------------------------------------------------------


def test_the_profile_is_checked_when_the_orchestrator_is_built(planner, tmp_path):
    assert require_profile("obligations@2.4", fast_downward=None) == "obligations@2.4"
    assert require_profile("causal@1", fast_downward=planner) == "causal@1"
    with pytest.raises(ValueError, match="unknown planning profile"):
        require_profile("causal@9", fast_downward=planner)
    with pytest.raises(ValueError, match="needs Fast Downward"):
        require_profile("causal@1", fast_downward=None)
    with pytest.raises(ValueError, match="needs Fast Downward"):
        require_profile("causal@1", fast_downward=tmp_path / "missing.py")


def test_only_the_causal_profile_enters_the_checkpoint_options():
    assert profile_options("obligations@2.4") == {}
    assert profile_options("causal@1") == {"planning_profile": "causal@1"}


def test_the_orchestrator_checkpoint_options_keep_the_2_4_identity(planner):
    from acessilia_core.pipeline.orchestrator import PddlAccessibilityOrchestrator

    default = PddlAccessibilityOrchestrator(fast_downward=planner)._checkpoint_options()
    causal = PddlAccessibilityOrchestrator(fast_downward=planner, planning_profile="causal@1")._checkpoint_options()
    assert "planning_profile" not in default["planning"]
    assert causal["planning"] == {**default["planning"], "planning_profile": "causal@1"}
    assert causal["execution"]["planning_profile"] == "causal@1"


# --- the stage in a run ---------------------------------------------------------------------------


def test_the_stage_runs_on_a_copy_and_its_end_is_adopted(tmp_path, planner, stage):
    manifest, source = _job(tmp_path)
    checkpoints = MemoryCheckpoints()
    metadata = _run(manifest, source, tmp_path, planner, checkpoints)
    assert metadata["outcome"] == "completed" and metadata["formulas"] == {"f1": "delivered"}
    assert manifest.obligations[0].status == "satisfied" and manifest.elements[0].metadata["mathml"] == MATHML
    assert PHASE_CAUSAL in checkpoints.phases  # the job's store


def test_outside_a_job_the_stage_runs_without_a_store(tmp_path, planner, stage):
    manifest, source = _job(tmp_path)
    assert _run(manifest, source, tmp_path, planner, checkpoints=None)["outcome"] == "completed"


def _unchanged(manifest, before):
    return manifest.model_dump(mode="json") == before


@pytest.mark.parametrize(
    ("setup", "outcome", "reason"),
    [
        pytest.param(lambda state, source, checkpoints: setattr(state, "snapshot", None), "unavailable",
                     "CausalCatalogueUnavailable", id="no-catalogue"),
        pytest.param(lambda state, source, checkpoints: source.write_bytes(b"another document"), "error",
                     "FormulaSourceMismatch", id="another-source"),
        pytest.param(lambda state, source, checkpoints: setattr(state, "failing", True), "error",
                     "CausalStageFailed", id="handler-defect"),
        pytest.param(lambda state, source, checkpoints: setattr(checkpoints, "broken", True), "error",
                     "RuntimeError", id="untrusted-checkpoint"),
    ],
)
def test_a_stage_that_cannot_run_falls_back_to_the_2_4_delivery(tmp_path, planner, stage, setup, outcome, reason):
    manifest, source = _job(tmp_path)
    checkpoints = MemoryCheckpoints()
    checkpoints.phases[PHASE_CAUSAL] = {"anything": True}  # what an untrusted checkpoint would hold
    if reason != "RuntimeError":
        checkpoints.phases.clear()
    setup(stage, source, checkpoints)
    before = manifest.model_dump(mode="json")
    metadata = _run(manifest, source, tmp_path, planner, checkpoints)
    assert metadata["outcome"] == outcome and metadata["fallback"] == "obligations@2.4"
    assert metadata["reason"].startswith(reason)
    assert _unchanged(manifest, before)  # the 2.4 manifest, untouched


def test_another_run_of_the_job_fails_it_instead_of_falling_back(tmp_path, planner, stage, monkeypatch):
    manifest, source = _job(tmp_path)
    checkpoints = MemoryCheckpoints()

    def conflicting(self, payload):
        raise CausalCheckpointConflict("another run of this job saved it")

    monkeypatch.setattr(JobCausalCheckpointStore, "save", conflicting)
    with pytest.raises(CausalCheckpointConflict):
        _run(manifest, source, tmp_path, planner, checkpoints)


def test_a_2_4_run_rolls_a_causal_phase_back(tmp_path, planner, stage):
    manifest, source = _job(tmp_path)
    checkpoints = MemoryCheckpoints()
    checkpoints.phases["execution"] = {"kept": True}
    _run(manifest, source, tmp_path, planner, checkpoints)
    assert PHASE_CAUSAL in checkpoints.phases
    run = SimpleNamespace(config=default_core_config(), ports=SimpleNamespace(checkpoints=checkpoints),
                          source_path=source, effective_mode="medio")
    assert asyncio.run(profile_stage("obligations@2.4", manifest, run, fast_downward=None)) is None
    assert checkpoints.phases == {"execution": {"kept": True}}


def test_a_causal_phase_that_cannot_be_trusted_is_kept_for_an_operator():
    checkpoints = MemoryCheckpoints()
    checkpoints.phases[PHASE_CAUSAL] = {"not": "an envelope"}
    discard_causal_checkpoint(checkpoints)
    assert checkpoints.phases[PHASE_CAUSAL] == {"not": "an envelope"}
    discard_causal_checkpoint(None)  # outside a job, nothing to roll back


# --- the payload ------------------------------------------------------------------------------------


def _payload(causal_formulas):
    return build_pddl_structured_payload(
        file_path=Path("/tmp/doc.pdf"), manifest=_manifest([_element("e1", "paragraph", "Hello")]), plan=_plan(),
        planner_backend="heuristic", execution_report=_report("completed"), comparison=None,
        causal_formulas=causal_formulas,
    )


def test_a_2_4_payload_has_no_causal_record():
    payload = _payload(None)
    assert "pddl_causal_formulas" not in payload["canonical_metadata"] and payload["cacheable"] is True


def test_the_payload_records_the_stage():
    record = {"profile": "causal@1", "outcome": "completed", "formulas": {}}
    payload = _payload(record)
    assert payload["canonical_metadata"]["pddl_causal_formulas"] == record
    assert payload["technical_warnings"] == [] and payload["cacheable"] is True


def test_a_fallback_is_a_warning_and_is_not_cached():
    record = {"profile": "causal@1", "outcome": "unavailable", "fallback": "obligations@2.4",
              "reason": "CausalCatalogueUnavailable: no snapshot"}
    payload = _payload(record)
    assert payload["canonical_metadata"]["pddl_causal_formulas"] == record
    assert any("CausalCatalogueUnavailable" in warning for warning in payload["technical_warnings"])
    assert payload["cacheable"] is False


def test_a_set_aside_result_never_reaches_the_payload():
    """The canonical build reads ``mathml`` and ``verbalization`` only: what the strict mode set aside stays out."""
    formula = _element("f1", "formula", LATEX)
    formula.metadata["formula_unvalidated"] = {"mathml": "<math><mi>unvalidated</mi></math>",
                                               "verbalization": "an unvalidated reading"}
    payload = build_pddl_structured_payload(
        file_path=Path("/tmp/doc.pdf"), manifest=_manifest([formula]), plan=_plan(), planner_backend="heuristic",
        execution_report=_report("completed"), comparison=None,
    )
    delivered = json.dumps(payload["pages"], ensure_ascii=False) + payload["text"]
    assert "unvalidated" not in delivered
