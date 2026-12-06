"""F9: the real restart worker must retrieve or suspend, never readmit work."""

from copy import deepcopy

import pytest

from acessilia_core.hashing import file_sha256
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


@pytest.mark.asyncio
@pytest.mark.parametrize("pending_state", ["processing", "queued"])
@pytest.mark.parametrize("scenario", [
    "retained", "payload_expired", "marker_expired", "journal_expired",
    "authority_changed", "query_unavailable", "nonterminal", "invalid_result", "legacy",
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
    _seed_operation(source, verified=scenario != "legacy")
    if scenario == "journal_expired":
        assert journal.expire(max_age_seconds=0, now=10**12) == 1
    config = core_config(
        toolbox={"base_url": BASE, "base_urls": "", "api_key": "key", "verify_authority": scenario != "legacy",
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
        # The retained-result control stops before planning/model/export work.
        raise ToolboxRecoveryRequired("test_after_manifest")

    monkeypatch.setattr(PddlAccessibilityOrchestrator, "_load_or_extract_manifest", stop_after_manifest)
    respx_mock.post(BASE + "/v1/artifacts").respond(201, json={"artifact_id": ARTIFACT})
    respx_mock.get(BASE + "/v1/operations/authority").respond(200, json={"authority_id": AUTHORITY})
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
    assert bool(reached_manifest) == (scenario == "retained")
    assert read.call_count == (0 if scenario in {"journal_expired", "legacy"} else 1)
    if read.called:
        assert read.calls.last.response.status_code == status
        assert read.calls.last.request.headers["X-Acessilia-Expected-Authority-Id"] == AUTHORITY
        assert read.calls.last.request.headers["X-Acessilia-Task-Id"] == TASK
        assert read.calls.last.request.headers["X-Acessilia-Attempt-Id"]
    record = load_record(TASK)
    assert record["status"]["status"] == "error"
    assert record["status"]["recovery_required"]
    assert source.exists() and job_checkpoint.resumable(TASK)
    entry = journal.lookup(TASK, "primary")
    assert entry.is_proven_absent if scenario == "journal_expired" else entry.entry.operation_id == OP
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
