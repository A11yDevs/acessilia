"""A pending normalization operation suspends the run, never fails its method."""

from dataclasses import replace

import httpx
import pytest

from acessilia_core.pipeline.handlers.text_normalization import _handle_norm_fix_method
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import ToolboxOperationWaitTimeout
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry
from tests.core_config_support import core_config
from tests.pddl_support import build_element, build_manifest, build_obligation
from tests.test_job_resume import (
    _save_processing_job,
    isolated_worker as isolated_worker,
)

BASE = "http://normalization-pending.test"
TASK = "normalization-pending"
ENDPOINT = BASE + "/v1/capabilities/document.text.normalize:execute"


def normalization_manifest():
    goal = build_obligation("normalize-text", ["p"], ["norm-fix", "human-review"])
    goal.method_costs = {"norm-fix": 1, "human-review": 50}
    return build_manifest([build_element("p", "paragraph", text="\ufb01")], [goal])


@pytest.fixture
def config():
    return core_config(toolbox={
        "base_url": BASE, "base_urls": BASE + ",http://backup.test",
        "verify_authority": False, "retries": 3, "retry_backoff_seconds": 0,
        "media_inspect_enabled": False,
    })


@pytest.fixture
def pending(respx_mock):
    submitted = []

    def answer(request):
        [entry] = journal.list_task_entries(TASK)
        assert entry.state == "submitted"
        assert entry.last_attempt_id == request.headers["X-Acessilia-Attempt-Id"]
        submitted.append(entry)
        return httpx.Response(504, json={
            "code": "operation_wait_timeout", "message": "The original operation is still running",
            "details": {"state": "running", "terminal": False},
        })

    route = respx_mock.post(ENDPOINT).mock(side_effect=answer)
    return route, submitted


def assert_pending_journal(pending):
    route, submitted = pending
    assert route.call_count == len(submitted) == 1  # initial request only, despite retries=3
    [entry] = journal.list_task_entries(TASK)
    assert entry.state == "unresolved"
    assert (entry.operation_id, entry.authority, entry.request_fingerprint, entry.last_attempt_id) == (
        submitted[0].operation_id, BASE, submitted[0].request_fingerprint, submitted[0].last_attempt_id,
    )
    assert entry.attempt_count == 1 and entry.verify_authority is False
    # Suspension retains the original durable correlation.
    assert journal.lookup(TASK, entry.slot).entry == entry


def test_real_handler_turns_only_the_nonterminal_wait_into_suspension(tmp_path, monkeypatch, config, pending):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    manifest = normalization_manifest()
    registry = OperationRegistry()
    ports = replace(RunPorts.none(), operations=JobOperations(TASK, registry))
    with pytest.raises(ToolboxRecoveryRequired) as raised:
        _handle_norm_fix_method(manifest, "o-1", config=config, ports=ports)
    assert raised.value.reason == "operation_wait_timeout" and raised.value.http_status == 504
    assert isinstance(raised.value.__cause__, ToolboxOperationWaitTimeout)
    assert raised.value.__cause__.code == "operation_wait_timeout"
    assert manifest.obligations[0].status == "candidate" and manifest.obligations[0].attempts == []
    assert manifest.elements[0].text == "\ufb01" and "norm_fixed" not in manifest.elements[0].metadata
    assert registry.possibly_active(TASK)  # suspension never asserts provider termination
    assert_pending_journal(pending)


@pytest.mark.parametrize("code", ["provider_timeout", "unknown_timeout", None])
def test_other_504_answers_keep_the_existing_method_failure(tmp_path, monkeypatch, respx_mock, config, code):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    route = respx_mock.post(ENDPOINT).respond(504, json={"code": code} if code else {})
    config = replace(config, toolbox=replace(config.toolbox, retries=0))
    result = _handle_norm_fix_method(normalization_manifest(), "o-1", config=config, ports=RunPorts.none())
    assert not result.success and not result.validated and route.call_count == 1


@pytest.mark.asyncio
async def test_real_planned_handler_suspends_worker_without_attempt_or_replan(
    isolated_worker, tmp_path, monkeypatch, respx_mock, model_calls, config, pending,
):
    from acessilia_core.pipeline.enrichment.pictures import media_facts_from_inspection
    from acessilia_core.ports import (
        PHASE_ENRICHED,
        PHASE_EXECUTION,
        PHASE_MANIFEST,
        PHASE_MEDIA,
        PHASE_PLAN,
    )
    from backend import service
    from backend.api import worker
    from backend.services import job_checkpoint
    from backend.services.job_store import load_attempts, load_record
    from backend.services.operation_registry import operation_registry

    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-normalization-pending")
    _save_processing_job(TASK, source)
    manifest = normalization_manifest()
    manifest.extractor.configuration.update(media_facts_from_inspection(None).to_configuration())
    _, plan = PlannerAgent().plan(manifest, selected_roots=["o-1"])
    assert [step.method for step in plan.steps if step.action == "execute-obligation"] == ["norm-fix"]
    for phase, payload in (
        (PHASE_MEDIA, {"inspection": None, "configuration": {}}),
        (PHASE_MANIFEST, {"manifest": manifest.model_dump(mode="json")}),
        (PHASE_ENRICHED, {"manifest": manifest.model_dump(mode="json")}),
        (PHASE_PLAN, {"manifest": manifest.model_dump(mode="json"), "plan": plan.model_dump(mode="json")}),
    ):
        job_checkpoint.save(TASK, phase, payload)
    saved_plan = job_checkpoint.load(TASK, PHASE_PLAN)
    monkeypatch.setattr(worker, "core_config_from_settings", lambda _settings: config)
    monkeypatch.setattr(service, "get_model_calls", lambda: model_calls)

    async def no_cache(*_args, **_kwargs):
        return None

    def forbidden(*_args, **_kwargs):
        pytest.fail("A pending operation must not trigger a new plan or alternative")

    monkeypatch.setattr(service, "get_cached", no_cache)
    monkeypatch.setattr(service.agente, "execute_dry_run", False)
    monkeypatch.setattr(service.agente.planner, "plan", forbidden)
    monkeypatch.setattr(service.agente.planner, "compare", forbidden)
    monkeypatch.setattr(service.agente, "_replan_until_done", forbidden)
    monkeypatch.setitem(service.agente.executor.registry._handlers, "human-review", forbidden)
    try:
        # Normal execution (not F9 automatic recovery) actually reaches the pending HTTP answer.
        assert await worker.JobExecutor().run(worker.ApiJob(TASK, source, "doc.pdf")) == "interrupted"
        assert load_record(TASK)["status"]["recovery_required"] == "operation_wait_timeout"
        [attempt] = load_attempts(TASK)
        assert attempt["state"] == "interrupted" and attempt["error_type"] == "ToolboxRecoveryRequired"
        checkpoint = job_checkpoint.load(TASK, PHASE_EXECUTION)
        assert checkpoint["replan_required"] is False
        [goal] = checkpoint["manifest"]["obligations"]
        assert goal["status"] == "candidate" and goal["attempts"] == []
        assert all(result["status"] != "failed" for result in checkpoint["results"])
        assert job_checkpoint.load(TASK, PHASE_PLAN) == saved_plan
        assert operation_registry.possibly_active(TASK)
        assert source.exists() and job_checkpoint.resumable(TASK)
        operation_registry.release_task(TASK)  # startup must rely on the durable suspension
        await worker.recover_pending_jobs()
        assert isolated_worker.qsize() == 0
        assert_pending_journal(pending)
    finally:
        operation_registry.release_task(TASK)
