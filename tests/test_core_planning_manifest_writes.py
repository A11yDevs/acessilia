"""New jobs write the Core's own planning manifest; the others keep theirs (#908, G06).

The option decides once, when a job's manifest is first extracted. These tests
turn it on and off around interrupted jobs, with the real checkpoints and, for
the remote operations, the real executor, journal and durable client of the
logical commitment pilot.
"""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from acessilia_core.config import CoreConfig
from acessilia_core.manifest.contracts import (
    CORE_PLANNING_SCHEMA_ID,
    HISTORICAL_SCHEMA_ID,
    CorePlanningManifest,
    ManifestContractError,
    start_in_contract,
)
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.checkpointing import (
    MANIFEST_PHASES,
    CheckpointContractError,
    RunCheckpoints,
    checkpoint_manifest,
    manifest_payload,
)
from acessilia_core.ports import (
    PHASE_ENRICHED,
    PHASE_EXECUTION,
    PHASE_MANIFEST,
    PHASE_MEDIA,
)
from backend.api.worker import ApiJob, JobExecutor
from backend.services import job_checkpoint, operation_journal as journal
from backend.services.job_store import load_record
from tests.core_config_support import core_config
from tests.formula_commitment_support import FORMULAS, Job, end_first_attempt_at
from tests.identified_toolbox_support import Toolbox, recognition
from tests.pddl_support import build_element, build_manifest
from tests.test_checkpoint_identity import _changed, _counting_orchestrator, _run
from tests.test_formula_commitment import LATEX, applied, isolated, rows  # noqa: F401
from tests.test_job_resume import _save_processing_job, isolated_worker  # noqa: F401
from tests.test_run_ports import MemoryCheckpoints

STAGES = ("media", "extraction", "enrichment", "planning")
IDENTITY = {False: (HISTORICAL_SCHEMA_ID, "1.1.0"), True: (CORE_PLANNING_SCHEMA_ID, "1.0.0")}
UNKNOWN = ("urn:a11y-devs:schema:core-planning-manifest:9.0.0", "9.0.0")
STARTED = pytest.mark.parametrize("started", [False, True], ids=["historical-job", "core-job"])


def _config(writes: bool, **document) -> CoreConfig:
    return core_config(document={"core_planning_manifest": writes, **document})


def _identities(checkpoints) -> dict[str, tuple[str, str]]:
    """The identity in every manifest the job has on disk."""
    return {
        phase: (payload["manifest"]["$schema"], payload["manifest"]["schema_version"])
        for phase in MANIFEST_PHASES
        if (payload := checkpoints.load(phase)) is not None
    }


@pytest.fixture
def pipeline(monkeypatch, tmp_path):
    counts = dict.fromkeys(STAGES, 0)
    orchestrator = _counting_orchestrator(monkeypatch, counts)

    async def run(config, checkpoints) -> dict[str, int]:
        counts.update(dict.fromkeys(STAGES, 0))
        await _run(orchestrator, tmp_path, config, checkpoints)
        return {stage: counts[stage] for stage in STAGES}

    return run


# --- what a new job writes ----------------------------------------------------------------------


def test_the_option_is_on_by_default(monkeypatch):
    from backend.config.core_config import core_config_from_settings
    from backend.config.settings import Settings

    monkeypatch.delenv("CORE_PLANNING_MANIFEST_WRITES", raising=False)
    assert core_config_from_settings(Settings()).document.core_planning_manifest is True
    assert core_config().document.core_planning_manifest is True
    monkeypatch.setenv("CORE_PLANNING_MANIFEST_WRITES", "false")
    assert core_config_from_settings(Settings()).document.core_planning_manifest is False


@pytest.mark.asyncio
@pytest.mark.parametrize("writes", [False, True])
async def test_a_new_job_writes_every_phase_in_one_contract(pipeline, writes):
    checkpoints = MemoryCheckpoints("job-908")
    await pipeline(_config(writes), checkpoints)
    assert _identities(checkpoints) == dict.fromkeys(MANIFEST_PHASES, IDENTITY[writes])


def test_only_a_historical_manifest_can_start_in_the_new_contract():
    extracted = build_manifest([build_element("p", "paragraph", text="Text.")], [])
    started = start_in_contract(extracted, CorePlanningManifest)

    assert type(started) is CorePlanningManifest and type(extracted) is ProcessingManifest
    before, after = manifest_payload(extracted), manifest_payload(started)
    assert {key for key in after if after[key] != before.get(key)} == {"$schema", "schema_version"}
    assert start_in_contract(extracted, ProcessingManifest) is extracted
    assert start_in_contract(started, CorePlanningManifest) is started
    with pytest.raises(ManifestContractError):
        start_in_contract(started, ProcessingManifest)


# --- a job that already started keeps its contract ----------------------------------------------


@pytest.mark.asyncio
@STARTED
async def test_changing_the_option_redoes_nothing_and_changes_no_record(pipeline, started):
    checkpoints = MemoryCheckpoints("job-908")
    await pipeline(_config(started), checkpoints)
    before = copy.deepcopy(checkpoints.phases)

    assert await pipeline(_config(not started), checkpoints) == dict.fromkeys(STAGES, 0)
    assert checkpoints.phases == before


@pytest.mark.asyncio
@STARTED
async def test_a_job_extracted_again_after_the_change_keeps_its_contract(pipeline, started):
    """Another setting changed too, so no checkpoint is reused: its contract still is."""
    checkpoints = MemoryCheckpoints("job-908")
    first = _config(started)
    await pipeline(first, checkpoints)

    second = _changed(_config(not started), "fusion", mode="off" if first.fusion.mode != "off" else "observe")
    counts = await pipeline(second, checkpoints)

    assert counts["extraction"] == counts["planning"] == 1
    assert _identities(checkpoints) == dict.fromkeys(MANIFEST_PHASES, IDENTITY[started])


class ProcessEnded(BaseException):
    """The process ends: nothing after this line of it runs."""


class DyingCheckpoints(MemoryCheckpoints):
    """The process ends right before or right after one phase is saved."""

    def __init__(self, phase: str, when: str) -> None:
        super().__init__("job-908")
        self.death: tuple[str, str] | None = (phase, when)

    def save(self, phase, payload):
        if self.death == (phase, "before"):
            raise ProcessEnded
        super().save(phase, json.loads(json.dumps(payload)))
        if self.death == (phase, "after"):
            raise ProcessEnded


@pytest.mark.asyncio
@STARTED
@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("phase", [PHASE_MEDIA, *MANIFEST_PHASES])
async def test_a_job_that_ends_between_two_phases_resumes_in_one_contract(pipeline, started, phase, when):
    checkpoints = DyingCheckpoints(phase, when)
    with pytest.raises(ProcessEnded):
        await pipeline(_config(started), checkpoints)
    kept = _identities(checkpoints)
    assert set(kept.values()) <= {IDENTITY[started]}
    checkpoints.death = None

    await pipeline(_config(not started), checkpoints)

    # Before its first manifest a job has no contract to keep: the option decides.
    contract = started if kept else not started
    assert _identities(checkpoints) == dict.fromkeys(MANIFEST_PHASES, IDENTITY[contract])


@pytest.mark.asyncio
@pytest.mark.parametrize("fusion", ["same", "changed"])
@pytest.mark.parametrize("phase", MANIFEST_PHASES)
@pytest.mark.parametrize(
    ("identity", "message"),
    [
        (UNKNOWN, "unknown planning manifest contract"),
        (IDENTITY[False], "the job uses"),
    ],
    ids=["unknown", "mixed"],
)
async def test_an_unknown_or_mixed_contract_is_never_replaced(pipeline, fusion, phase, identity, message):
    """Not even when every phase would be redone: a newer version may own the job."""
    checkpoints = MemoryCheckpoints("job-908")
    first = _config(True)
    await pipeline(first, checkpoints)
    schema, version = identity
    checkpoints.phases[phase]["manifest"].update({"$schema": schema, "schema_version": version})
    before = copy.deepcopy(checkpoints.phases)
    other = "off" if first.fusion.mode != "off" else "observe"

    with pytest.raises(CheckpointContractError, match=message):
        await pipeline(first if fusion == "same" else _changed(first, "fusion", mode=other), checkpoints)
    assert checkpoints.phases == before


@pytest.mark.asyncio
@pytest.mark.parametrize("identity", [UNKNOWN, IDENTITY[False]], ids=["unknown", "mixed"])
@pytest.mark.parametrize("where", ["another-plan", "step-progress"])
async def test_an_execution_the_job_would_drop_still_stops_it(pipeline, where, identity):
    """The manifest, enrichment and plan are all reused, so nothing is extracted again."""
    checkpoints = MemoryCheckpoints("job-908")
    await pipeline(_config(True), checkpoints)
    execution = checkpoints.phases[PHASE_EXECUTION]
    relabelled = {**execution["manifest"], "$schema": identity[0], "schema_version": identity[1]}
    if where == "another-plan":
        execution.update(plan_id="another-plan", manifest=relabelled)
    else:
        execution["step_progress"] = {"obligation_id": "not-the-next-step", "manifest": relabelled}
    before, saved = copy.deepcopy(checkpoints.phases), len(checkpoints.saved)

    with pytest.raises(CheckpointContractError):
        await pipeline(_config(True), checkpoints)
    assert checkpoints.phases == before and len(checkpoints.saved) == saved


@pytest.mark.asyncio
async def test_an_execution_of_another_plan_in_the_same_contract_is_still_dropped(pipeline):
    checkpoints = MemoryCheckpoints("job-908")
    await pipeline(_config(True), checkpoints)
    plan_id = checkpoints.phases[PHASE_EXECUTION]["plan_id"]
    checkpoints.phases[PHASE_EXECUTION]["plan_id"] = "another-plan"

    assert await pipeline(_config(True), checkpoints) == dict.fromkeys(STAGES, 0)
    assert checkpoints.phases[PHASE_EXECUTION]["plan_id"] == plan_id


# --- the same decisions and the same remote operation -------------------------------------------


@STARTED
@pytest.mark.parametrize("boundary", ["before-submission", "after-submission", "after-commit", "after-checkpoint"])
def test_an_interrupted_job_ends_in_its_contract_with_one_decision_and_one_operation(started, boundary):
    toolbox = Toolbox()
    toolbox.document = recognition(LATEX, agreement=0.95)
    option = {"document": {"core_planning_manifest": started}}
    with toolbox.serve() as url:
        plan = Job(url, FORMULAS[:1], **option).plan
        end_first_attempt_at(url, boundary)
        decided, submitted = rows("logical_decision"), list(toolbox.submissions)

        resumed = Job(url, document={"core_planning_manifest": not started})
        manifest, report = resumed.resume()

    assert report.status == "completed" and applied(manifest) == [FORMULAS[0]]
    assert resumed.plan == plan
    assert (manifest.schema_ref, manifest.schema_version) == IDENTITY[started]
    assert _identities(resumed.checkpoints._checkpoints)[PHASE_EXECUTION] == IDENTITY[started]
    # What the first attempt decided and submitted is what the job ends with.
    decisions = rows("logical_decision")
    assert len(decisions) == len(rows("logical_effect")) == len(toolbox.submissions) == 1
    assert decisions[: len(decided)] == decided and toolbox.submissions[: len(submitted)] == submitted
    assert json.loads(decisions[0]["decision_json"])["operation_id"] == toolbox.submissions[0]


# --- a job that cannot go on is suspended, not failed -------------------------------------------


def _mixed(task_id: str) -> None:
    """Two valid phases under different contracts, as no version writes them."""
    historical = build_manifest([build_element("p", "paragraph", text="Text.")], [])
    core = start_in_contract(historical, CorePlanningManifest)
    job_checkpoint.save(task_id, PHASE_MANIFEST, {"manifest": manifest_payload(historical)})
    job_checkpoint.save(task_id, PHASE_ENRICHED, {"manifest": manifest_payload(core)})


@pytest.mark.asyncio
async def test_a_job_with_two_contracts_is_suspended_and_loses_nothing(
    isolated_worker, monkeypatch, tmp_path  # noqa: F811
):
    from backend import service

    task, path = "job-908", tmp_path / "doc.pdf"
    path.write_bytes(b"%PDF")
    _save_processing_job(task, path)
    _mixed(task)
    journal.reserve(task, "primary")
    kept = {phase: job_checkpoint.load(task, phase) for phase in (PHASE_MANIFEST, PHASE_ENRICHED)}

    async def execute(*_args, ports, config, **_kwargs):
        checkpoints = RunCheckpoints(ports.checkpoints, config)
        first = checkpoint_manifest(checkpoints.load(PHASE_MANIFEST)["manifest"], None)
        checkpoint_manifest(checkpoints.load(PHASE_ENRICHED)["manifest"], first)

    async def no_cache(*_args):
        return None

    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute, planning_profile="obligations@2.4", execute_dry_run=False))
    monkeypatch.setattr(service, "get_cached", no_cache)
    monkeypatch.setattr(service, "get_model_calls", lambda: None)

    assert await JobExecutor().run(ApiJob(task, path, "doc.pdf")) == "interrupted"

    assert load_record(task)["status"]["recovery_required"] == "planning_manifest_contract"
    assert path.exists() and job_checkpoint.resumable(task)
    assert {phase: job_checkpoint.load(task, phase) for phase in kept} == kept
    assert [entry.slot for entry in journal.list_task_entries(task)] == ["primary"]
