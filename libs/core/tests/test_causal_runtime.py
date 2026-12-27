"""The causal formula stage in a run: profile, fallback, rollback, payload (#934 PR 3c-3c-2)."""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from assembly_support import delivered, delivered_payload
from canonical_document_support import build_canonical_document
from causal_support import SearchPlanner
from core_config_support import default_core_config
from pddl_support import build_element, build_manifest, build_orchestrator
from test_causal_catalogue import pilot_snapshot
from test_causal_checkpoint_store import MemoryCheckpoints
from test_causal_stage import MATHML, _obligation, _writer
from test_payload_elements_characterization import _element, _manifest, _plan, _report
from visual_context_support import propagated_errors

from acessilia_core.agents.model_calls import current_model_calls
from acessilia_core.execution.causal_actions import (
    CausalActionRegistry,
    CausalCallInterrupted,
)
from acessilia_core.execution.causal_checkpoint_store import (
    CausalCheckpointConflict,
    JobCausalCheckpointStore,
)
from acessilia_core.manifest.models import validate_delivered_manifest
from acessilia_core.pipeline import causal_runtime, causal_stage, preflight
from acessilia_core.pipeline.causal_runtime import (
    discard_causal_checkpoint,
    profile_options,
    profile_stage,
    require_profile,
    run_causal_formulas,
)
from acessilia_core.pipeline.handlers import formula as formula_handlers
from acessilia_core.ports import PHASE_CAUSAL, RunPorts
from acessilia_core.toolbox.toolbox_math_tools import MathCapabilityUnavailable
from acessilia_sdk.toolbox.errors import ToolboxOperationWaitTimeout
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired

LATEX = r"a(b+c) = \frac{1}{2}"


@pytest.fixture
def planner(tmp_path):
    path = tmp_path / "fast-downward.py"
    path.write_text("")
    return path


@pytest.fixture
def stage(monkeypatch):
    """The stage's remote inputs replaced: the catalogue, the planner, the vision model and the handlers."""
    state = SimpleNamespace(snapshot=pilot_snapshot(default_core_config()), failing=False, error=None, made=[])

    class Cache:
        last_error = None

        async def get(self):
            return state.snapshot

    def registry(config, *, source=None, vision=None, ports=None):
        convert = _writer("mathml", MATHML, state.made)
        if state.failing or state.error is not None:
            def convert(manifest, element_ids):
                raise state.error or RuntimeError("a handler defect")
        return CausalActionRegistry({"math.convert@2": convert,
                                     "math.verbalize@2": _writer("verbalization", "a times b", state.made)})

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


def _config(tmp_path, gate="enforce"):
    config = default_core_config()
    return dataclasses.replace(config, paths=dataclasses.replace(config.paths, data_dir=tmp_path),
                               toolbox=dataclasses.replace(config.toolbox, availability_gate=gate))


def _run(manifest, source, tmp_path, planner, checkpoints=None, *, gate="enforce", plan_revision=None):
    ports = RunPorts(region_cache=RunPorts.none().region_cache, checkpoints=checkpoints, operations=None)
    return asyncio.run(run_causal_formulas(manifest, config=_config(tmp_path, gate), ports=ports, source_path=source,
                                           mode="medio", fast_downward=planner, plan_catalog_revision=plan_revision))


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
    validate_delivered_manifest(manifest)  # what the orchestrator checks before delivering (#1065 review)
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
                     "CausalCheckpointStoreError", id="untrusted-checkpoint"),
    ],
)
def test_a_stage_that_cannot_run_falls_back_to_the_2_4_delivery(tmp_path, planner, stage, setup, outcome, reason):
    manifest, source = _job(tmp_path)
    checkpoints = MemoryCheckpoints()
    checkpoints.phases[PHASE_CAUSAL] = {"anything": True}  # what an untrusted checkpoint would hold
    if reason != "CausalCheckpointStoreError":
        checkpoints.phases.clear()
    setup(stage, source, checkpoints)
    before = manifest.model_dump(mode="json")
    metadata = _run(manifest, source, tmp_path, planner, checkpoints)
    assert metadata["outcome"] == outcome and metadata["fallback"] == "obligations@2.4"
    assert metadata["reason"] == reason  # the type only: the document carries it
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
    assert asyncio.run(profile_stage("obligations@2.4", manifest, run, fast_downward=None, dry_run=False)) is None
    assert checkpoints.phases == {"execution": {"kept": True}}


def test_a_causal_phase_that_cannot_be_trusted_is_kept_for_an_operator():
    checkpoints = MemoryCheckpoints()
    checkpoints.phases[PHASE_CAUSAL] = {"not": "an envelope"}
    discard_causal_checkpoint(checkpoints)
    assert checkpoints.phases[PHASE_CAUSAL] == {"not": "an envelope"}
    discard_causal_checkpoint(None)  # outside a job, nothing to roll back


# --- the payload ------------------------------------------------------------------------------------


def _payload(causal_formulas):
    return delivered_payload(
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
              "reason": "CausalCatalogueUnavailable"}
    payload = _payload(record)
    assert payload["canonical_metadata"]["pddl_causal_formulas"] == record
    assert any("CausalCatalogueUnavailable" in warning for warning in payload["technical_warnings"])
    assert payload["cacheable"] is False


def test_a_set_aside_result_never_reaches_the_payload():
    """The canonical build reads ``mathml`` and ``verbalization`` only: what the strict mode set aside stays out."""
    formula = _element("f1", "formula", LATEX)
    formula.metadata["formula_unvalidated"] = {"mathml": "<math><mi>unvalidated</mi></math>",
                                               "verbalization": "an unvalidated reading"}
    payload = delivered_payload(
        file_path=Path("/tmp/doc.pdf"), manifest=_manifest([formula]), plan=_plan(), planner_backend="heuristic",
        execution_report=_report("completed"), comparison=None,
    )
    delivered = json.dumps(payload["pages"], ensure_ascii=False) + payload["text"]
    assert "unvalidated" not in delivered


# --- #1063 reviews -------------------------------------------------------------------------------


def _inputs(tmp_path, source, checkpoints):
    return SimpleNamespace(config=_config(tmp_path), ports=SimpleNamespace(checkpoints=checkpoints),
                           source_path=source, effective_mode="medio")


@pytest.mark.parametrize("profile", ["causal@1", "obligations@2.4"])
def test_a_dry_run_runs_no_stage_and_writes_nothing(tmp_path, planner, stage, profile):
    manifest, source = _job(tmp_path)
    checkpoints = MemoryCheckpoints()
    checkpoints.phases[PHASE_CAUSAL] = {"left": "by a causal run"}
    before = manifest.model_dump(mode="json")
    record = asyncio.run(profile_stage(profile, manifest, _inputs(tmp_path, source, checkpoints),
                                       fast_downward=planner, dry_run=True))
    assert record == (None if profile == "obligations@2.4" else {
        "profile": "causal@1", "outcome": "skipped", "reason": "dry run: the 2.4 execution only validated its plan"})
    assert stage.made == [] and checkpoints.saved == [] and PHASE_CAUSAL in checkpoints.phases
    assert _unchanged(manifest, before)


def test_the_gate_off_is_respected_before_any_catalogue_query(tmp_path, planner, stage, monkeypatch):
    def never(toolbox):
        pytest.fail("the catalogue is read with the gate off")

    monkeypatch.setattr(causal_runtime.toolbox_gate, "catalog_cache", never)
    manifest, source = _job(tmp_path)
    before = manifest.model_dump(mode="json")
    record = _run(manifest, source, tmp_path, planner, gate="off")
    assert record["outcome"] == "unavailable" and record["reason"] == "CausalCatalogueUnavailable"
    assert stage.made == [] and _unchanged(manifest, before)


def test_the_stage_records_its_catalogue_beside_the_2_4_plans(tmp_path, planner, stage):
    manifest, source = _job(tmp_path)
    record = _run(manifest, source, tmp_path, planner, plan_revision="rev-0")
    assert record["catalogue"]["revision"] == "rev-1" and record["catalogue"]["plan_revision"] == "rev-0"


def test_a_loop_that_does_not_complete_is_not_adopted(tmp_path, planner, stage, monkeypatch):
    from test_causal_stage import NoPlan

    monkeypatch.setattr(causal_runtime, "CausalPlanningEngine", lambda fast_downward: NoPlan())
    manifest, source = _job(tmp_path)
    before = manifest.model_dump(mode="json")
    record = _run(manifest, source, tmp_path, planner)
    assert record["outcome"] == "incomplete" and record["fallback"] == "obligations@2.4"
    assert record["reason"] == "the loop ended resource-limit" and "message" not in record["stage"]
    assert record["stage"]["formulas"] == {"f1": "pending"}
    assert _unchanged(manifest, before)


def test_a_checkpoint_of_an_older_manifest_restarts_the_stage(tmp_path, planner, stage):
    manifest, source = _job(tmp_path)
    checkpoints = MemoryCheckpoints()
    assert _run(manifest, source, tmp_path, planner, checkpoints)["outcome"] == "completed"
    manifest.revision += 1  # the 2.4 run moved on
    record = _run(manifest, source, tmp_path, planner, checkpoints)
    assert record["outcome"] == "completed" and record["resume"] == "restarted"


@pytest.mark.parametrize(
    "error",
    [pytest.param(RuntimeError("a defect in the stage"), id="unexpected-runtime-error"),
     pytest.param(CausalCallInterrupted("the model runner closed"), id="runner-shutdown")],
)
def test_anything_but_an_expected_failure_propagates(tmp_path, planner, stage, monkeypatch, error):
    def failing(*args, **kwargs):
        raise error

    monkeypatch.setattr(causal_runtime, "run_causal_formula_stage", failing)
    manifest, source = _job(tmp_path)
    with pytest.raises(type(error)):
        _run(manifest, source, tmp_path, planner)


@pytest.mark.parametrize("error", propagated_errors())
def test_a_toolbox_error_stops_the_job_undecided_and_a_resume_goes_on(tmp_path, planner, stage, error):
    """RV-01 (#1320): no fallback and no terminal outcome; the pending call is reconciled."""
    checkpoints = MemoryCheckpoints()
    manifest, source = _job(tmp_path)
    before = manifest.model_dump(mode="json")
    stage.error = error
    expected = ToolboxRecoveryRequired if isinstance(error, ToolboxOperationWaitTimeout) else type(error)
    with pytest.raises(expected):
        _run(manifest, source, tmp_path, planner, checkpoints)
    assert manifest.model_dump(mode="json") == before
    kept = JobCausalCheckpointStore(checkpoints).load()
    assert kept["outcome"] is None and [call["binding"] for call in kept["pending"]] == ["math.convert@2"]

    stage.error = None
    record = _run(manifest, source, tmp_path, planner, checkpoints)
    assert (record["outcome"], record["resume"]) == ("completed", "resumed")


def _logged_warnings(monkeypatch):
    lines = []
    monkeypatch.setattr(causal_runtime.logger, "warning", lambda text, *args: lines.append(text.format(*args)))
    return lines


def test_what_a_fallback_was_raised_with_is_logged_and_never_delivered(tmp_path, planner, stage, monkeypatch):
    def failing(*args, **kwargs):
        raise OSError("cannot write /srv/acessilia/data/f1.png for http://toolbox.internal:8000")

    monkeypatch.setattr(causal_runtime, "run_causal_formula_stage", failing)
    logged = _logged_warnings(monkeypatch)
    manifest, source = _job(tmp_path)
    payload = _payload(_run(manifest, source, tmp_path, planner))
    document = build_canonical_document(
        payload, title="Doc", source_name="doc.pdf", source_path="/tmp/doc.pdf",
        metadata=payload["canonical_metadata"], technical_warnings=payload["technical_warnings"],
        toolbox=default_core_config().toolbox,
    )
    delivered = json.dumps(document, ensure_ascii=False)
    assert "/srv/" not in delivered and "toolbox.internal" not in delivered
    assert document["metadata"]["pddl_causal_formulas"]["reason"] == "OSError"
    assert any("(OSError)" in warning for warning in document["technical_warnings"])
    assert any("/srv/acessilia/data/f1.png" in line for line in logged)


def _resealed_identity_digest(inner):
    from acessilia_core.execution.causal_checkpoint import content_digest

    inner["identity_sha256"] = "0" * 64
    inner["content_sha256"] = content_digest(inner)


@pytest.mark.parametrize(
    ("corrupt", "reason"),
    [
        pytest.param(_resealed_identity_digest, "identity does not match its digest", id="identity-digest"),
        # What the checkpoint states is not read before its integrity (#1063 review).
        pytest.param(lambda inner: inner["identity"].update(profile="obligations@2.4"),
                     "content does not match its digest", id="profile-changed"),
        pytest.param(lambda inner: inner["identity"].pop("profile"), "content does not match its digest",
                     id="profile-missing"),
    ],
)
def test_a_corrupted_checkpoint_in_a_valid_envelope_falls_back_and_is_kept(tmp_path, planner, stage, monkeypatch,
                                                                          corrupt, reason):
    manifest, source = _job(tmp_path)
    checkpoints = MemoryCheckpoints()
    assert _run(manifest, source, tmp_path, planner, checkpoints)["outcome"] == "completed"
    envelope = checkpoints.phases[PHASE_CAUSAL]
    corrupt(envelope["checkpoint"])  # the envelope stays valid; the checkpoint inside does not
    kept = json.dumps(envelope, sort_keys=True)
    made, saved = len(stage.made), len(checkpoints.saved)
    before = manifest.model_dump(mode="json")
    logged = _logged_warnings(monkeypatch)
    record = _run(manifest, source, tmp_path, planner, checkpoints)
    assert record["outcome"] == "error" and record["fallback"] == "obligations@2.4"
    assert record["reason"] == "CausalCheckpointRejected" and any(reason in line for line in logged)
    assert json.dumps(checkpoints.phases[PHASE_CAUSAL], sort_keys=True) == kept  # kept for diagnosis
    assert len(stage.made) == made and len(checkpoints.saved) == saved and _unchanged(manifest, before)


# --- the whole run ------------------------------------------------------------------------------


def test_a_formula_only_the_stage_converts_is_delivered_without_a_false_warning(tmp_path, planner, stage, monkeypatch):
    # The 2.4 run fails on the formula and ends; the stage then delivers it (#1284 review).
    async def nothing(*_args, **_kwargs):
        return None

    def refuse(*_args, **_kwargs):
        raise MathCapabilityUnavailable("math.convert", "down")

    manifest, source = _job(tmp_path)
    monkeypatch.setattr(preflight, "inspect_source_media", nothing)
    monkeypatch.setattr(formula_handlers, "toolbox_convert_latex", refuse)
    monkeypatch.setattr(formula_handlers, "toolbox_verbalize_latex", refuse)
    orchestrator = build_orchestrator(max_replans=1)
    orchestrator.information_structural = SimpleNamespace(process=lambda *_a, **_k: manifest.model_copy(deep=True))
    orchestrator.planning_profile, orchestrator.fast_downward = "causal@1", planner

    run = asyncio.run(orchestrator.execute(
        source, tmp_path, config=_config(tmp_path), model_calls=current_model_calls(),
        ports=RunPorts(region_cache=RunPorts.none().region_cache, checkpoints=None, operations=None),
    ))

    payload = delivered(run).payload
    metadata = payload["canonical_metadata"]
    assert metadata["pddl_execution_status"] == "replan-required"  # what the 2.4 run did stays on record
    assert metadata["pddl_unsatisfied_obligations"] == []
    assert not [line for line in payload["technical_warnings"] if "not satisfied" in line]
    assert payload["pages"][0]["blocks"][0]["metadata"]["mathml"] == MATHML
