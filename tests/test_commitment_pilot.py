"""The commitment pilot in the service (#1068, ADR-0041): the option, the job's
record, the document cache, the journal's end and the periodic sweep."""

from __future__ import annotations

import json
import sqlite3
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
import respx

from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired
from backend.api.worker import ApiJob, _job_from_record, durable_request
from backend.config.settings import Settings, settings
from backend.services import (
    cleanup_service,
    commitment_pilot,
    job_checkpoint,
    job_store,
    logical_commitment,
    operation_journal as journal,
)
from backend.services.logical_commitment import SqliteLogicalCommitments
from backend.services.run_ports import service_run_ports
from tests.core_config_support import core_config
from tests.identified_toolbox_support import URL, Toolbox

PROFILE = "obligations@2.4"
TASK = "service-task"
LATE = 10**12


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "temp_dir", tmp_path / "temp")
    for module in (journal, logical_commitment):
        module.reset_migration_cache()
    yield
    for module in (journal, logical_commitment):
        module.reset_migration_cache()


@pytest.fixture
def toolbox():
    with respx.mock(assert_all_called=False) as router:
        yield Toolbox(router)


@pytest.fixture
def source(tmp_path) -> Path:
    path = tmp_path / "doc.pdf"
    path.write_bytes(b"%PDF-service")
    return path


def logical_tables() -> list[str]:
    with sqlite3.connect(settings.db_path) as connection:
        found = connection.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'logical_%'")
        return [name for (name,) in found]


# -- the option is read only when the job is created -------------------------


def test_the_option_is_off_by_default(monkeypatch):
    monkeypatch.delenv("LOGICAL_COMMITMENT_PILOT", raising=False)
    assert Settings().logical_commitment_pilot is False
    assert commitment_pilot.new_commitment_scope() is None


def test_the_option_refuses_another_planning_profile(monkeypatch):
    monkeypatch.setenv("LOGICAL_COMMITMENT_PILOT", "true")
    monkeypatch.setenv("PDDL_EXECUTE_DRY_RUN", "false")
    monkeypatch.setenv("PDDL_PLANNING_PROFILE", "causal@1")
    with pytest.raises(ValueError, match="PDDL_PLANNING_PROFILE"):
        Settings()


@pytest.mark.parametrize("dry_run", ["true", None])
def test_the_option_refuses_a_dry_run_even_by_default(monkeypatch, dry_run):
    monkeypatch.setenv("LOGICAL_COMMITMENT_PILOT", "true")
    monkeypatch.setenv("PDDL_PLANNING_PROFILE", PROFILE)
    monkeypatch.delenv("PMV_EXECUTE_DRY_RUN", raising=False)
    if dry_run is None:
        monkeypatch.delenv("PDDL_EXECUTE_DRY_RUN", raising=False)
    else:
        monkeypatch.setenv("PDDL_EXECUTE_DRY_RUN", dry_run)
    with pytest.raises(ValueError, match="PDDL_EXECUTE_DRY_RUN=false"):
        Settings()
    monkeypatch.setenv("PDDL_EXECUTE_DRY_RUN", "false")
    assert Settings().logical_commitment_pilot is True


def test_a_dry_run_without_the_option_still_starts(monkeypatch):
    monkeypatch.delenv("LOGICAL_COMMITMENT_PILOT", raising=False)
    monkeypatch.setenv("PDDL_EXECUTE_DRY_RUN", "true")
    assert Settings().pddl_execute_dry_run is True


def test_each_new_job_gets_an_opaque_scope_of_its_own(monkeypatch):
    monkeypatch.setattr(settings, "logical_commitment_pilot", True)
    first, second = commitment_pilot.new_commitment_scope(), commitment_pilot.new_commitment_scope()
    assert first != second and len(first) == 32


@pytest.mark.parametrize("scope", [None, "0123456789abcdef"])
@pytest.mark.parametrize("option_later", [True, False])
def test_the_record_and_not_the_option_decides_a_resumed_job(monkeypatch, source, scope, option_later):
    record = json.loads(json.dumps(durable_request(ApiJob(TASK, source, "doc.pdf", commitment_scope=scope))))
    assert ("commitment_scope" in record) is (scope is not None)
    monkeypatch.setattr(settings, "logical_commitment_pilot", option_later)
    job = _job_from_record({"request": record})
    assert job.commitment_scope == scope and job.recovery


@pytest.mark.asyncio
@pytest.mark.parametrize("enabled", [True, False])
async def test_a_submitted_job_records_its_mode(monkeypatch, enabled):
    import httpx

    from backend.api.app import create_app
    from backend.api.routes import jobs

    async def enqueue(_item):
        return 1

    monkeypatch.setattr(settings, "logical_commitment_pilot", enabled)
    monkeypatch.setattr(jobs.unified_queue, "enqueue", enqueue)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app()), base_url="http://core.test") as client:
        response = await client.post(
            "/api/v1/jobs", files={"document_file": ("doc.pdf", b"%PDF-1.7\n", "application/pdf")})
    assert response.status_code == 202, response.text
    request = job_store.load_record(response.json()["task_id"])["request"]
    assert bool(request.get("commitment_scope")) is enabled


@pytest.mark.asyncio
async def test_the_worker_hands_the_recorded_scope_to_the_run(monkeypatch, source):
    from backend.api.worker import JobExecutor

    seen = {}

    async def fake_process(*_args, **kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop here")

    monkeypatch.setattr("backend.service.process", fake_process)
    await JobExecutor().run(ApiJob(TASK, source, "doc.pdf", commitment_scope="scope-1"))
    assert seen["commitment_scope"] == "scope-1" and seen["resumed"] is False


# -- a job outside the pilot is untouched ------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("resumed", [True, False])
async def test_a_job_outside_the_pilot_makes_no_call_and_no_table(toolbox, monkeypatch, source, resumed):
    monkeypatch.setattr(settings, "logical_commitment_pilot", True)  # turned on later
    assert await commitment_pilot.enroll_job(
        TASK, None, source, core_config().toolbox, planning_profile="causal@1", dry_run=True, resumed=resumed) is None
    ports = service_run_ports(TASK, pilot=None)
    assert ports.logical_commitments is None and ports.identified_recognitions is None
    journal.reserve(TASK, "primary")
    cleanup_service._clean_logical_commitments()
    assert logical_tables() == []


# -- one execution of the service --------------------------------------------


async def process(monkeypatch, source, *, scope, resumed=False, failure=None, profile=PROFILE, dry_run=False):
    """Run ``service.process`` with a stand-in pipeline; what it saw."""
    from backend import service

    seen = SimpleNamespace(cache=[], ports=None)

    async def execute(*_args, ports, **_kwargs):
        seen.ports = ports
        journal.reserve(TASK, "primary")
        if failure is not None:
            raise failure
        return {"text": "Content", "canonical_metadata": {}}

    async def get_cached(*_args):
        seen.cache.append("read")

    async def set_cache(*_args):
        seen.cache.append("write")

    monkeypatch.setattr(service, "agente", SimpleNamespace(
        execute=execute, planning_profile=profile, execute_dry_run=dry_run))
    monkeypatch.setattr(service, "get_cached", get_cached)
    monkeypatch.setattr(service, "set_cache", set_cache)
    monkeypatch.setattr(service, "_salvar_json_canonico", lambda *_args: None)
    monkeypatch.setattr(service, "get_model_calls", lambda: None)
    config = core_config(toolbox={"base_url": URL, "base_urls": "", "retries": 0})
    with nullcontext() if failure is None else pytest.raises(type(failure)):
        await service.process(source, task_id=TASK, config=config, commitment_scope=scope, resumed=resumed)
    return seen


@pytest.mark.asyncio
async def test_a_pilot_job_is_enrolled_and_never_uses_the_document_cache(toolbox, monkeypatch, source):
    seen = await process(monkeypatch, source, scope="scope-1")
    assert seen.cache == [] and seen.ports.logical_commitments.task_id == TASK
    assert seen.ports.identified_recognitions is not None
    assert SqliteLogicalCommitments().lineage(TASK).access_scope == "scope-1"
    # Every operation was decided: the finished pipeline forgets its journal.
    assert journal.list_task_entries(TASK) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("dry_run", [False, True])
async def test_an_ordinary_job_uses_the_cache_and_has_no_lineage(toolbox, monkeypatch, source, dry_run):
    seen = await process(monkeypatch, source, scope=None, dry_run=dry_run)
    assert seen.cache == ["read", "write"] and seen.ports.logical_commitments is None
    assert logical_tables() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RuntimeError("failed"), ToolboxRecoveryRequired("uncertain")])
async def test_a_pilot_job_that_stopped_keeps_its_journal(toolbox, monkeypatch, source, failure):
    await process(monkeypatch, source, scope="scope-1", failure=failure)
    assert [entry.slot for entry in journal.list_task_entries(TASK)] == ["primary"]
    seen = await process(monkeypatch, source, scope="scope-1", resumed=True)
    assert seen.ports.logical_commitments.task_id == TASK


@pytest.mark.asyncio
@pytest.mark.parametrize(("profile", "dry_run", "reason"), [
    ("causal@1", False, "commitment_planning_profile"), (PROFILE, True, "commitment_dry_run"),
])
async def test_a_job_resumed_under_another_configuration_never_reaches_the_pipeline(
    toolbox, monkeypatch, source, profile, dry_run, reason
):
    """The option is off by then, so only the job itself can ask for its configuration."""
    from backend import service
    from backend.api.worker import JobExecutor

    monkeypatch.setattr(settings, "logical_commitment_pilot", True)
    job = ApiJob(TASK, source, "doc.pdf", commitment_scope=commitment_pilot.new_commitment_scope())
    record = json.loads(json.dumps(durable_request(job)))
    await process(monkeypatch, source, scope=job.commitment_scope, failure=ToolboxRecoveryRequired("uncertain"))
    kept = SqliteLogicalCommitments().lineage(TASK)

    async def never(*_args, **_kwargs):
        pytest.fail("a pilot job reached a pipeline it cannot run")

    monkeypatch.setattr(settings, "logical_commitment_pilot", False)
    monkeypatch.setattr(settings, "pddl_planning_profile", profile)
    monkeypatch.setattr(service, "agente", SimpleNamespace(
        execute=never, planning_profile=profile, execute_dry_run=dry_run))
    suspended = []

    async def suspend(_self, _task_id, _attempt_id, _outcome, error):
        suspended.append(error.reason)

    monkeypatch.setattr(JobExecutor, "_suspend_recovery", suspend)
    assert await JobExecutor().run(_job_from_record({"request": record})) == "interrupted"
    assert suspended == [reason] and toolbox.submissions == []
    assert [entry.slot for entry in journal.list_task_entries(TASK)] == ["primary"]

    seen = await process(monkeypatch, source, scope=job.commitment_scope, resumed=True)
    assert seen.ports.logical_commitments.task_id == TASK
    assert SqliteLogicalCommitments().lineage(TASK).lineage_id == kept.lineage_id


@pytest.mark.asyncio
async def test_an_ordinary_job_runs_under_any_profile(toolbox, monkeypatch, source):
    seen = await process(monkeypatch, source, scope=None, profile="causal@1")
    assert seen.ports is not None and logical_tables() == []


@pytest.mark.asyncio
async def test_an_unsupported_toolbox_never_reaches_the_pipeline(toolbox, monkeypatch, source):
    from backend.services.identified_recognition import IdentifiedRecognitionUnsupported

    toolbox.asynchronous = False
    with pytest.raises(IdentifiedRecognitionUnsupported):
        await process(monkeypatch, source, scope="scope-1")
    assert toolbox.submissions == []


@pytest.mark.asyncio
async def test_a_toolbox_without_the_selected_provider_never_reaches_the_pipeline(toolbox, monkeypatch, source):
    """It serves ``math.recognize@2``, and the default provider only at version 1."""
    from backend.services.identified_recognition import IdentifiedRecognitionUnsupported

    toolbox.bound = ["rapid-latex-ocr"]
    with pytest.raises(IdentifiedRecognitionUnsupported, match="math.recognize@2 with provider pp-formulanet"):
        await process(monkeypatch, source, scope="scope-1")
    assert toolbox.attempts == [] and not settings.db_path.exists()


# -- the periodic sweep ------------------------------------------------------


@pytest.fixture
def enrolled(toolbox, source):
    import asyncio

    config = core_config(toolbox={"base_url": URL, "base_urls": "", "retries": 0})
    asyncio.run(commitment_pilot.enroll_job(TASK, "scope-1", source, config.toolbox, planning_profile=PROFILE, dry_run=False, resumed=False))
    return config


def expire(monkeypatch) -> None:
    monkeypatch.setattr(
        commitment_pilot, "SqliteLogicalCommitments", lambda: SqliteLogicalCommitments(clock=lambda: LATE))


def pointers() -> list[str]:
    with sqlite3.connect(settings.db_path) as connection:
        return [task_id for (task_id,) in connection.execute("SELECT task_id FROM logical_job")]


def test_inside_the_window_the_sweep_removes_nothing(enrolled):
    cleanup_service._clean_logical_commitments()
    assert pointers() == [TASK] and not SqliteLogicalCommitments().lineage(TASK).retired


@pytest.mark.parametrize("left", ["record", "checkpoint", "unknown", "nothing"])
def test_a_pointer_goes_only_when_the_job_is_proven_gone(enrolled, monkeypatch, source, left):
    if left == "record":
        job_store.save_request(TASK, "token", durable_request(ApiJob(TASK, source, "doc.pdf")), {"status": "done"})
    elif left == "checkpoint":
        job_checkpoint.save(TASK, "manifest", {"manifest": {}})
    elif left == "unknown":
        def unreadable(_task_id):
            raise sqlite3.OperationalError("disk I/O error")
        monkeypatch.setattr(job_store, "load_record", unreadable)
    expire(monkeypatch)
    cleanup_service._clean_logical_commitments()
    assert pointers() == ([] if left == "nothing" else [TASK])


def test_a_failed_sweep_is_logged_and_stops_no_other(enrolled, monkeypatch):
    def broken(_self):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(SqliteLogicalCommitments, "collect_expired", broken)
    cleanup_service._clean_logical_commitments()
    assert pointers() == [TASK]
