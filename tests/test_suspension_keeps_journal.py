"""A job that suspends keeps its operation journal (#1254).

The rows of a job whose operations all finished used to be forgotten when the
pipeline raised, so a suspension on the first run left nothing to recover from.
These tests run ``service._execute_pipeline`` with the real SQLite journal and a
real fusion call; only the agent around the fusion is replaced.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from assembly_support import executed_run
from fusion_candidate_support import (
    case,
    extraction_envelope,
    refuse_writes,
    result_for,
)

from acessilia_core.manifest.toolbox_extractor import ToolboxManifestExtractor
from acessilia_core.manifest.toolbox_fusion_candidate_exchange import (
    FusionCandidateInvocation,
)
from acessilia_core.manifest.toolbox_fusion_candidate_provider import _build_request
from acessilia_core.manifest.toolbox_fusion_candidate_records import (
    FusionEvidenceNotStored,
)
from acessilia_core.ports import RunOutcome
from acessilia_sdk.toolbox import PROVIDER_DEFAULTS
from acessilia_sdk.toolbox.recovery import automatic_recovery
from backend import service
from backend.agents.state_manager import TaskCancelledError, state_manager
from backend.services import operation_journal as journal
from tests.core_config_support import core_config

BASE = "http://suspension.test"
AUTHORITY = "original-store"
HEADERS = {"X-Acessilia-Authority-Id": AUTHORITY}
SLOT = "fusion_candidate"
ITEM = case("dual-two-page-auto-pick")
PRIMARY, SECONDARY = (extraction_envelope(ITEM, side) for side in ("primary", "secondary"))


def _answer() -> dict:
    request = _build_request(FusionCandidateInvocation(
        primary_res=PRIMARY, secondary_res=SECONDARY,
        primary_provider="docling", secondary_provider="mineru",
    ))
    return {"status": "succeeded", "document": result_for(ITEM, request=request)}


@pytest.fixture
def run(tmp_path, monkeypatch, respx_mock, model_calls):
    """Run the pipeline of ``task_id``; its agent only fuses, then calls ``after``."""
    config = core_config(
        fusion={"mode": "dual", "secondary_provider": "mineru", "apply_page_routes": False},
        toolbox={"base_url": BASE, "base_urls": "", "verify_authority": True, "retries": 0},
        paths={"data_dir": tmp_path},
    )
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF-suspension")
    respx_mock.get(f"{BASE}/v1/operations/authority").respond(
        200, headers=HEADERS, json={"authority_id": AUTHORITY}
    )
    monkeypatch.setattr(service, "get_model_calls", lambda: model_calls)

    async def _run(task_id: str, after=lambda: None):
        async def execute(path: Path, *_args, ports, **_kwargs):
            fused = ToolboxManifestExtractor()._fuse_dual_extractions(
                PRIMARY, SECONDARY, source_path=path,
                primary_provider="docling", secondary_provider="mineru",
                fusion_config=config.fusion, toolbox_config=config.toolbox,
                data_dir=tmp_path, operations=ports.operations,
            )
            after()
            return executed_run(fused=fused)

        monkeypatch.setattr(service.agente, "execute", execute)
        return await service._execute_pipeline(
            source, None, "normal", None, False, config, task_id, RunOutcome()
        )

    return _run


@pytest.fixture
def submitted(respx_mock):
    return respx_mock.post(f"{BASE}/v1/capabilities/document.fusion.candidate:execute").respond(
        200, headers=HEADERS, json=_answer()
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("refused", ["candidate-", "inputs-"])
async def test_a_first_run_that_suspends_is_recovered_from_its_journal(
    run, submitted, respx_mock, monkeypatch, refused
):
    task = f"suspended-{refused}"
    with monkeypatch.context() as patch:
        refuse_writes(patch, refused)
        with pytest.raises(FusionEvidenceNotStored):
            await run(task)

    row = journal.lookup(task, SLOT).entry
    assert row is not None and row.state == "finished"
    assert not journal.has_unresolved_operations(task)
    read = respx_mock.get(f"{BASE}/v1/operations/{row.operation_id}/result").respond(
        200, headers=HEADERS, json={
            **_answer(), "operation_id": row.operation_id, "authority_id": AUTHORITY,
            "contract_version": "operations.v1-candidate", "capability_version": 1,
            "capability": "document.fusion.candidate@1", "task_id": task,
            "provider": PROVIDER_DEFAULTS["toolbox_fusion_candidate_provider"],
        },
    )

    with automatic_recovery():
        fused = await run(task)

    assert (submitted.call_count, read.call_count) == (1, 1)
    assert Path(fused.payload["fused"]["fusion_reuse"]["path"]).is_file()
    assert journal.lookup(task, SLOT).entry.operation_id == row.operation_id


@pytest.mark.asyncio
async def test_an_ordinary_failure_still_forgets_the_finished_operations(run, submitted):
    def fail():
        raise RuntimeError("the pipeline failed after the fusion")

    with pytest.raises(RuntimeError, match="after the fusion"):
        await run("failed-job", after=fail)

    assert submitted.call_count == 1
    assert journal.lookup("failed-job", SLOT).entry is None


@pytest.mark.asyncio
async def test_a_cancellation_that_wins_over_the_suspension_keeps_the_journal_too(
    run, submitted, monkeypatch
):
    def suspend():
        monkeypatch.setattr(state_manager, "foi_cancelada", lambda _task: True)

        def cancelled(_task):
            raise TaskCancelledError("cancelled")

        monkeypatch.setattr(state_manager, "verificar_cancelamento", cancelled)
        raise FusionEvidenceNotStored

    with pytest.raises(TaskCancelledError):
        await run("cancelled-job", after=suspend)

    assert submitted.call_count == 1
    entry = journal.lookup("cancelled-job", SLOT).entry
    assert entry is not None and entry.state == "finished"
