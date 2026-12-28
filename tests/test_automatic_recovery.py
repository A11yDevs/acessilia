"""F9: the real restart worker must retrieve or suspend, never readmit work."""

from copy import deepcopy
from types import SimpleNamespace

import pytest

from acessilia_core.hashing import file_sha256
from acessilia_core.i18n import t
from acessilia_core.i18n.stage_messages import STAGE_JOB_SUSPENDED
from acessilia_core.manifest.toolbox_docstruct_capabilities import request_digest
from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_core.pipeline.checkpointing import RunCheckpoints
from acessilia_core.pipeline.orchestrator import PddlAccessibilityOrchestrator
from acessilia_core.ports import PHASE_MEDIA, operation_fingerprint
from acessilia_sdk.toolbox.clients import ToolboxStructureClient
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
)
from backend.config.settings import settings
from backend.services import job_checkpoint, operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry
from tests.core_config_support import core_config
from tests.test_job_resume import (
    _save_processing_job,
    isolated_worker as isolated_worker,
)
from tests.test_toolbox_manifest_extractor import SAMPLE_TOOLBOX_RESPONSE

BASE = "http://recovery.test"
AUTHORITY = "original-store"
TASK = "f9-recovery"
OP = "original-operation"
ARTIFACT = "immutable-input"
EXECUTE = BASE + "/v1/capabilities/document.structure.extract:execute"
RESULT = BASE + f"/v1/operations/{OP}/result"
ARRANGE_OP = "original-arrangement"
ARRANGE = BASE + "/v1/capabilities/document.structure.arrange:execute"
ARRANGE_RESULT = BASE + f"/v1/operations/{ARRANGE_OP}/result"
UNICODE_DETECT = BASE + "/v1/capabilities/document.text.repair_unicode:execute"


def _seed_operation(source, *, verified=True):
    reservation = journal.reserve(
        TASK, "primary", authority=AUTHORITY, candidate_operation_id=OP,
        capability="document.structure.extract", verify_authority=verified,
        request_fingerprint=operation_fingerprint(
            "document.structure.extract", source_sha256=file_sha256(source),
            artifact_id=ARTIFACT, provider="docling", language="pt-BR", use_remote_cache=False,
        ),
    )
    journal.mark_submitted(TASK, "primary", reservation.entry.operation_id, authority=AUTHORITY)
    journal.set_state(TASK, OP, "finished")


def _result_payload():
    return {
        **deepcopy(SAMPLE_TOOLBOX_RESPONSE), "contract_version": "operations.v1-candidate",
        "authority_id": AUTHORITY, "operation_id": OP, "capability_version": 1,
        "capability": "document.structure.extract@1",
    }


def _arrange_request(source):
    from structure_arrange_support import arrange_request

    extraction = SimpleNamespace(document=SAMPLE_TOOLBOX_RESPONSE, secondary=None)
    return arrange_request(source, extraction, refine_reading_order=True, slides=None)


def _seed_arrangement(source, respx_mock, monkeypatch):
    """The arrangement (#804) the original run also finished, retained."""
    from structure_arrange_support import (
        fake_structure_arrange,
        operation_slot,
        use_real_client,
    )

    use_real_client(monkeypatch)
    request = _arrange_request(source)
    slot = operation_slot(request)
    reservation = journal.reserve(
        TASK, slot, authority=AUTHORITY, candidate_operation_id=ARRANGE_OP,
        capability="document.structure.arrange", verify_authority=True,
        request_fingerprint=operation_fingerprint(
            "document.structure.arrange", input_digest=request_digest(request),
            use_remote_cache=False,
        ),
    )
    journal.mark_submitted(
        TASK, slot, reservation.entry.operation_id, authority=AUTHORITY
    )
    journal.set_state(TASK, ARRANGE_OP, "finished")
    return respx_mock.get(ARRANGE_RESULT).respond(
        200, headers={"X-Acessilia-Authority-Id": AUTHORITY},
        json={
            "status": "succeeded", "document": fake_structure_arrange(request),
            "contract_version": "operations.v1-candidate", "authority_id": AUTHORITY,
            "operation_id": ARRANGE_OP, "capability": "document.structure.arrange@1",
            "capability_version": 1, "provider": "docstruct-arrange",
        },
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("pending_state", ["processing", "queued"])
@pytest.mark.parametrize("scenario", [
    "retained", "arrangement_unattempted", "payload_expired", "marker_expired", "journal_expired",
    "authority_changed", "query_unavailable", "nonterminal", "invalid_result", "legacy", "unattempted",
])
async def test_recovered_worker_never_readmits_an_operation(
    scenario, pending_state, isolated_worker, tmp_path, monkeypatch, respx_mock, model_calls,
):
    from backend import service
    from backend.api import worker
    from backend.api.routes.jobs import job_executor
    from backend.services.job_store import load_record, save_status

    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-investigation")
    _save_processing_job(TASK, source)
    if pending_state == "queued":
        save_status(TASK, {**load_record(TASK)["status"], "status": "queued"})
    if scenario != "unattempted":
        _seed_operation(source, verified=scenario != "legacy")
    if scenario == "retained":
        _seed_arrangement(source, respx_mock, monkeypatch)
    arrangement = respx_mock.post(ARRANGE)
    if scenario == "journal_expired":
        assert journal.expire(max_age_seconds=0, now=10**12) == 1
    config = core_config(
        toolbox={"base_url": BASE, "base_urls": "", "api_key": "key", "verify_authority": scenario != "legacy",
                 "use_artifact_store": True, "use_remote_cache": False, "media_inspect_enabled": False,
                 "providers": {"toolbox_provider": "docling"}},
        fusion={"mode": "single"},
    )
    if scenario != "unattempted" or pending_state != "queued":
        await RunCheckpoints(job_checkpoint.FileJobCheckpoints(TASK), config).save(
            PHASE_MEDIA, lambda: {"inspection": None, "configuration": {}},
        )
    monkeypatch.setattr(settings, "job_resume_on_restart", True)
    monkeypatch.setattr(worker, "core_config_from_settings", lambda _settings: config)
    monkeypatch.setattr(service, "get_model_calls", lambda: model_calls)

    async def no_cache(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "get_cached", no_cache)
    original = PddlAccessibilityOrchestrator._load_or_extract_manifest
    reached_manifest = []

    async def stop_after_manifest(self, *args, **kwargs):
        manifest = await original(self, *args, **kwargs)
        reached_manifest.append(manifest)
        # The retained-result control stops before planning/model/export work.
        raise ToolboxRecoveryRequired("test_after_manifest")

    monkeypatch.setattr(PddlAccessibilityOrchestrator, "_load_or_extract_manifest", stop_after_manifest)
    respx_mock.post(BASE + "/v1/artifacts").respond(201, json={"artifact_id": ARTIFACT})
    respx_mock.get(BASE + "/v1/operations/authority").respond(200, json={"authority_id": AUTHORITY})
    # Rebuilding the manifest asks for the layout detections (#1119), a new
    # Toolbox submission: automatic recovery admits none, so this route must
    # never be called -- not even for "retained", where the manifest is now
    # rebuilt from the retained result (#1142); the layout detection then
    # degrades the same way an absent Toolbox would.
    repair = respx_mock.post(
        BASE + "/v1/capabilities/document.structure.repair:execute"
    ).respond(201, json={})
    # This route represents admission/provider execution: it must stay untouched.
    execution = respx_mock.post(EXECUTE).respond(
        200, headers={"X-Acessilia-Authority-Id": AUTHORITY}, json=SAMPLE_TOOLBOX_RESPONSE,
    )
    status = {"payload_expired": 410, "marker_expired": 404, "query_unavailable": 503,
              "nonterminal": 409}.get(scenario, 200)
    payload = _result_payload()
    if scenario == "invalid_result":
        payload["operation_id"] = "another-operation"
    read = respx_mock.get(RESULT).respond(
        status, json=payload,
        headers={"X-Acessilia-Authority-Id": "replacement" if scenario == "authority_changed" else AUTHORITY},
    )

    await worker.recover_pending_jobs()
    assert isolated_worker.qsize() == 1
    item = isolated_worker._queue.popleft()
    assert item.callback == job_executor.run and item.callback_args["job"].recovery
    assert await item.callback(**item.callback_args) == "interrupted"

    assert execution.call_count == 0  # provider_delta = 0, including after marker expiry
    # A recovering run admits no new submission, so the layout detection
    # (#1119) never reaches the wire either way.
    assert repair.call_count == 0
    # Nor is the arrangement admitted: without its own retained result the run
    # suspends, since nothing arranges a document locally (#804).
    assert arrangement.call_count == 0
    if scenario == "retained":
        # A retained, validated, correlated result rebuilds the manifest
        # without re-admitting the operation (#1142): the layout detection is
        # simply skipped, like an absent Toolbox, rather than suspending the
        # whole reconstruction.
        assert len(reached_manifest) == 1
        assert reached_manifest[0].elements
    else:
        # Without a retained validated result, resume still fails closed:
        # the manifest is never reached, let alone rebuilt.
        assert reached_manifest == []
    assert read.call_count == (0 if scenario in {"journal_expired", "legacy", "unattempted"} else 1)
    if read.called:
        assert read.calls.last.response.status_code == status
        assert read.calls.last.request.headers["X-Acessilia-Expected-Authority-Id"] == AUTHORITY
        assert read.calls.last.request.headers["X-Acessilia-Task-Id"] == TASK
        assert read.calls.last.request.headers["X-Acessilia-Attempt-Id"]
    record = load_record(TASK)
    assert record["status"]["status"] == "error"
    assert record["status"]["recovery_required"]
    assert t(STAGE_JOB_SUSPENDED) in record["status"]["erros"][0]
    assert source.exists() and job_checkpoint.resumable(TASK)
    entry = journal.lookup(TASK, "primary")
    assert entry.is_proven_absent if scenario in {"journal_expired", "unattempted"} else entry.entry.operation_id == OP
    await worker.recover_pending_jobs()
    assert isolated_worker.qsize() == 0  # suspension survives repeated automatic recovery
    assert not is_automatic_recovery()

    if scenario == "journal_expired":
        # A separate, explicitly submitted new job can create its own identity.
        client = ToolboxStructureClient(base_url=BASE, provider="docling", retries=0)
        try:
            await ToolboxManifestExtractor()._extract_primary(
                client, source, artifact_id=ARTIFACT, toolbox_config=config.toolbox,
                operations=JobOperations("explicit-new-job", OperationRegistry()),
                dual_enabled=False, extraction_failures={}, primary_provider="docling",
            )
        finally:
            await client.close()
        assert execution.call_count == 1
        assert journal.lookup(TASK, "primary").is_proven_absent
        assert journal.lookup("explicit-new-job", "primary").entry.operation_id != OP


@pytest.mark.asyncio
async def test_retained_recovery_also_skips_the_unicode_detect_guard_sensitively(
    isolated_worker, tmp_path, monkeypatch, respx_mock, model_calls,
):
    """RV-02 (#1142 correction): with ``legacy_unicode_repair=detect`` enabled and a Toolbox
    configured, a rebuilt manifest from a retained extraction must still never reach the
    legacy-Unicode detect probe.

    The ``retained`` scenario above always keeps ``legacy_unicode_repair`` at
    its default ``"off"``, so removing ``detect_evidence_if_enabled_result``'s
    ``may_submit`` guard would not make that test fail (RV-02).
    Here the mode is ``"detect"``, so without the guard this call would reach
    ``UNICODE_DETECT`` -- and, because automatic recovery admits no new
    submission, the SDK would then raise ``ToolboxRecoveryRequired`` out of
    manifest reconstruction before it is ever returned, so ``reached_manifest``
    would stay empty either way.
    """
    from backend import service
    from backend.api import worker
    from backend.api.routes.jobs import job_executor

    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-investigation")
    _save_processing_job(TASK, source)
    _seed_operation(source)
    arrangement = _seed_arrangement(source, respx_mock, monkeypatch)
    config = core_config(
        document={"legacy_unicode_repair": "detect"},
        toolbox={"base_url": BASE, "base_urls": "", "api_key": "key", "verify_authority": True,
                 "use_artifact_store": True, "use_remote_cache": False, "media_inspect_enabled": False,
                 "providers": {"toolbox_provider": "docling"}},
        fusion={"mode": "single"},
    )
    await RunCheckpoints(job_checkpoint.FileJobCheckpoints(TASK), config).save(
        PHASE_MEDIA, lambda: {"inspection": None, "configuration": {}},
    )
    monkeypatch.setattr(settings, "job_resume_on_restart", True)
    monkeypatch.setattr(worker, "core_config_from_settings", lambda _settings: config)
    monkeypatch.setattr(service, "get_model_calls", lambda: model_calls)

    async def no_cache(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "get_cached", no_cache)
    original = PddlAccessibilityOrchestrator._load_or_extract_manifest
    reached_manifest = []

    async def stop_after_manifest(self, *args, **kwargs):
        manifest = await original(self, *args, **kwargs)
        reached_manifest.append(manifest)
        raise ToolboxRecoveryRequired("test_after_manifest")

    monkeypatch.setattr(PddlAccessibilityOrchestrator, "_load_or_extract_manifest", stop_after_manifest)
    respx_mock.post(BASE + "/v1/artifacts").respond(201, json={"artifact_id": ARTIFACT})
    respx_mock.get(BASE + "/v1/operations/authority").respond(200, json={"authority_id": AUTHORITY})
    repair = respx_mock.post(
        BASE + "/v1/capabilities/document.structure.repair:execute"
    ).respond(201, json={})
    unicode_detect = respx_mock.post(UNICODE_DETECT).respond(
        200, json={"status": "succeeded", "capability": "document.text.repair_unicode@1"},
    )
    execution = respx_mock.post(EXECUTE).respond(
        200, headers={"X-Acessilia-Authority-Id": AUTHORITY}, json=SAMPLE_TOOLBOX_RESPONSE,
    )
    respx_mock.get(RESULT).respond(
        200, json=_result_payload(), headers={"X-Acessilia-Authority-Id": AUTHORITY},
    )

    await worker.recover_pending_jobs()
    assert isolated_worker.qsize() == 1
    item = isolated_worker._queue.popleft()
    assert item.callback == job_executor.run and item.callback_args["job"].recovery
    assert await item.callback(**item.callback_args) == "interrupted"

    assert execution.call_count == 0
    assert repair.call_count == 0
    assert unicode_detect.call_count == 0
    assert arrangement.call_count == 1
    assert len(reached_manifest) == 1
    assert reached_manifest[0].elements
    marker_kinds = [observation.kind for observation in reached_manifest[0].observations]
    assert "legacy-unicode-recovery-skipped" in marker_kinds


@pytest.mark.asyncio
async def test_recovery_scope_reaches_worker_executor_threads(tmp_path):
    from acessilia_sdk.toolbox.recovery import automatic_recovery
    from backend.api.worker import ApiJob, JobExecutor

    executor = JobExecutor()
    try:
        with automatic_recovery():
            assert await executor._run_in_executor(is_automatic_recovery)
        assert not is_automatic_recovery()
        assert not ApiJob("new", tmp_path / "doc.pdf", "doc.pdf").recovery
    finally:
        executor._executor.shutdown(wait=True)


def test_missing_recovery_correlation_never_allocates_an_operation_identity(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from acessilia_sdk.toolbox.recovery import automatic_recovery
    from backend.services import operation_registry

    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")

    def forbidden():
        pytest.fail("Recovery allocated a new operation identity")

    monkeypatch.setattr(operation_registry, "uuid", SimpleNamespace(uuid4=forbidden))
    monkeypatch.setattr(journal, "uuid", SimpleNamespace(uuid4=forbidden))
    with automatic_recovery(), pytest.raises(ToolboxRecoveryRequired):
        OperationRegistry().begin(TASK, "primary", verify_authority=True)
    assert journal.lookup(TASK, "primary").is_proven_absent


@pytest.mark.asyncio
@pytest.mark.parametrize("pending_state", ["processing", "queued"])
@pytest.mark.parametrize("scenario", ["marker_expired", "payload_expired", "outage", "legacy", "unattempted"])
async def test_planned_operation_suspends_without_consuming_the_method(
    scenario, pending_state, isolated_worker, tmp_path, monkeypatch, respx_mock, model_calls,
):
    import httpx

    from acessilia_core.pipeline.enrichment.pictures import media_facts_from_inspection
    from acessilia_core.pipeline.handlers.text_normalization import (
        _handle_norm_fix_method,
    )
    from acessilia_core.planning.planner_agent import PlannerAgent
    from acessilia_core.ports import (
        PHASE_ENRICHED,
        PHASE_EXECUTION,
        PHASE_MANIFEST,
        PHASE_PLAN,
    )
    from backend import service
    from backend.api import worker
    from backend.services.job_store import load_attempts, load_record, save_status
    from backend.services.operation_registry import operation_registry
    from backend.services.run_ports import service_run_ports
    from tests.pddl_support import build_element, build_manifest, build_obligation

    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-planned-recovery")
    _save_processing_job(TASK, source)
    save_status(TASK, {**load_record(TASK)["status"], "status": pending_state})
    config = core_config(toolbox={
        "base_url": BASE, "base_urls": "", "verify_authority": scenario != "legacy",
        "media_inspect_enabled": False,
    })
    obligation = build_obligation("normalize-text", ["p"], ["norm-fix", "human-review"])
    obligation.method_costs = {"norm-fix": 1, "human-review": 50}
    manifest = build_manifest([build_element("p", "paragraph", text="A paragraph to normalize.")], [obligation])
    manifest.extractor.configuration.update(media_facts_from_inspection(None).to_configuration())
    _, plan = PlannerAgent().plan(manifest, selected_roots=[obligation.id])
    assert [step.method for step in plan.steps if step.action == "execute-obligation"] == ["norm-fix"]
    execution = respx_mock.post(BASE + "/v1/capabilities/document.text.normalize:execute").mock(
        side_effect=httpx.ReadTimeout("Original provider outcome is unknown"),
    )
    respx_mock.get(BASE + "/v1/operations/authority").respond(200, json={"authority_id": AUTHORITY})
    if scenario != "unattempted":
        # A real handler/SDK submission left uncertainty before the Core checkpoint.
        result = _handle_norm_fix_method(
            deepcopy(manifest), obligation.id, config=config, ports=service_run_ports(TASK),
        )
        assert not result.success
        [original] = journal.list_task_entries(TASK)
        assert original.state == "unresolved"
        assert operation_registry.possibly_active(TASK)
    else:
        original = None
    submission_count = execution.call_count
    physical_before = operation_registry.snapshot()
    durable_before = journal.observability_snapshot()
    status = {"marker_expired": 404, "payload_expired": 410, "outage": 503}.get(scenario, 404)
    read = respx_mock.get(BASE + f"/v1/operations/{original.operation_id if original else 'absent'}/result").respond(
        status, headers={"X-Acessilia-Authority-Id": AUTHORITY},
    )
    for phase, payload in (
        (PHASE_MEDIA, {"inspection": None, "configuration": {}}),
        (PHASE_MANIFEST, {"manifest": manifest.model_dump(mode="json")}),
        (PHASE_ENRICHED, {"manifest": manifest.model_dump(mode="json")}),
        (PHASE_PLAN, {"manifest": manifest.model_dump(mode="json"), "plan": plan.model_dump(mode="json")}),
    ):
        job_checkpoint.save(TASK, phase, payload)
    saved_plan = job_checkpoint.load(TASK, PHASE_PLAN)
    monkeypatch.setattr(settings, "job_resume_on_restart", True)
    monkeypatch.setattr(worker, "core_config_from_settings", lambda _settings: config)
    monkeypatch.setattr(service, "get_model_calls", lambda: model_calls)

    async def no_cache(*_args, **_kwargs):
        return None

    def forbidden(*_args, **_kwargs):
        pytest.fail("Recovery uncertainty must not trigger replanning or another method")

    monkeypatch.setattr(service, "get_cached", no_cache)
    monkeypatch.setattr(service.agente, "execute_dry_run", False)
    monkeypatch.setattr(service.agente.planner, "plan", forbidden)
    monkeypatch.setattr(service.agente.planner, "compare", forbidden)
    monkeypatch.setattr(service.agente, "_replan_until_done", forbidden)
    monkeypatch.setitem(service.agente.executor.registry._handlers, "human-review", forbidden)
    await worker.recover_pending_jobs()
    assert isolated_worker.qsize() == 1
    item = isolated_worker._queue.popleft()
    assert item.callback_args["job"].recovery
    try:
        assert await item.callback(**item.callback_args) == "interrupted"
        record = load_record(TASK)
        assert record["status"]["status"] == "error"
        assert record["status"]["recovery_required"] == (
            "journal_correlation_unavailable" if original is None else
            "unverified_correlation" if scenario == "legacy" else "result_unavailable"
        )
        [attempt] = load_attempts(TASK)
        assert attempt["state"] == "interrupted"
        assert attempt["error_type"] == "ToolboxRecoveryRequired"
        checkpoint = job_checkpoint.load(TASK, PHASE_EXECUTION)
        assert checkpoint["replan_required"] is False
        assert all(result["status"] != "failed" for result in checkpoint["results"])
        assert all(item["attempts"] == [] for item in checkpoint["manifest"]["obligations"])
        assert job_checkpoint.load(TASK, PHASE_PLAN) == saved_plan
        assert execution.call_count == submission_count  # no new admission/provider request
        assert read.call_count == (0 if scenario in {"legacy", "unattempted"} else 1)
        entries = journal.list_task_entries(TASK)
        if original is None:
            assert entries == []
        else:
            [entry] = entries
            assert (entry.operation_id, entry.authority, entry.request_fingerprint, entry.state) == (
                original.operation_id, original.authority, original.request_fingerprint, "unresolved",
            )
            # Result reads consume neither a journal submission nor a method attempt.
            assert entry.attempt_count == original.attempt_count
            assert entry.last_attempt_id == original.last_attempt_id
        assert operation_registry.snapshot() == physical_before
        durable_after = journal.observability_snapshot()
        for key in ("rows_by_state", "possibly_active_total", "unresolved_total"):
            assert durable_after[key] == durable_before[key]
        assert source.exists() and job_checkpoint.resumable(TASK)
        await worker.recover_pending_jobs()
        assert isolated_worker.qsize() == 0
        assert len(load_attempts(TASK)) == 1
    finally:
        operation_registry.clear(TASK)
