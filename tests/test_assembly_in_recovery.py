"""A job restarted after its plan assembles its document and delivers it (#804, 12B).

Until core 0.3.72 the document was built inside ``automatic_recovery``. A
formula without its MathML or its speech, or any inline span, asked the Toolbox
there; the SDK refused it, and the job suspended although its plan had finished.
The assembly is now a phase of the delivery (ADR-0020), so these jobs finish.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path

import httpx
import pytest

from acessilia_core.execution.models import MethodResult
from acessilia_core.pipeline.enrichment.pictures import media_facts_from_inspection
from acessilia_core.pipeline.validators import reading_warnings
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_core.ports import PHASE_ENRICHED, PHASE_MANIFEST, PHASE_MEDIA, PHASE_PLAN
from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITIES
from acessilia_sdk.toolbox.errors import (
    ToolboxAuthorityMismatch,
    ToolboxContractViolation,
    ToolboxProviderUnavailable,
    ToolboxTimeout,
)
from acessilia_sdk.toolbox.operation import OPERATION_ID_HEADER
from acessilia_sdk.toolbox.recovery import grant_recovery, is_automatic_recovery
from backend.agents.state_manager import state_manager
from backend.config.settings import settings
from backend.services import job_checkpoint, job_store, operation_journal
from backend.services.job_store import load_record
from backend.services.recovery_permission import PilotRecovery
from tests.core_config_support import core_config
from tests.pddl_support import build_element, build_manifest, build_obligation
from tests.test_job_resume import (
    _save_processing_job,
    isolated_worker as isolated_worker,
)

BASE = "http://assembly-recovery.test"
TASK = "assembly-recovery"
#: Without it the formula is delivered as text and nothing is converted (#1068).
ACCEPTED_READING = {"formula_recognition": {"method": "math.recognize", "confidence": 0.9}}
MATHML = '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math>'


@pytest.fixture
def restarted(isolated_worker, tmp_path, monkeypatch, model_calls, canonical_prepare):
    """A job the restart found with its plan saved: ``run`` recovers it, or runs it once more."""
    from backend import service
    from backend.api import worker

    config = core_config(
        toolbox={"base_url": BASE, "base_urls": "", "media_inspect_enabled": False}
    )
    source = tmp_path / "doc.pdf"

    async def nothing(*_args, **_kwargs):
        return None

    def ended(_connection):
        raise RuntimeError("the lineage's window ended")

    async def enroll(_task, scope, *_args, resumed, **_kwargs):
        # The delivery must never ask this permission: its window is over.
        if scope and resumed:
            grant_recovery(PilotRecovery(ended))

    monkeypatch.setattr(settings, "job_resume_on_restart", True)
    monkeypatch.setattr(worker, "core_config_from_settings", lambda _settings: config)
    monkeypatch.setattr(service, "get_model_calls", lambda: model_calls)
    monkeypatch.setattr(service, "get_cached", nothing)
    monkeypatch.setattr(service, "enroll_job", enroll)
    monkeypatch.setattr(service.agente, "execute_dry_run", False)
    # The plan ends without a remote call, so only the delivery calls the Toolbox.
    monkeypatch.setitem(
        service.agente.executor.registry._handlers,
        "norm-fix",
        lambda *_args, **_kwargs: MethodResult(success=True, validated=True),
    )
    recovered = {}

    def save(prose, metadata, more):
        source.write_bytes(b"%PDF-assembly-recovery")
        _save_processing_job(TASK, source)
        obligation = build_obligation("normalize-text", ["p"], ["norm-fix"])
        manifest = build_manifest(
            [
                build_element("p", "paragraph", text=prose),
                build_element("f", "formula", text="x^2", metadata={**ACCEPTED_READING, **metadata},
                              reading_order=2),
                *more,
            ],
            [obligation],
        )
        manifest.extractor.configuration.update(
            media_facts_from_inspection(None).to_configuration()
        )
        _, plan = PlannerAgent().plan(manifest, selected_roots=[obligation.id])
        saved = manifest.model_dump(mode="json")
        for phase, payload in (
            (PHASE_MEDIA, {"inspection": None, "configuration": {}}),
            (PHASE_MANIFEST, {"manifest": saved}),
            (PHASE_ENRICHED, {"manifest": saved}),
            (PHASE_PLAN, {"manifest": saved, "plan": plan.model_dump(mode="json")}),
        ):
            job_checkpoint.save(TASK, phase, payload)

    async def run(prose="A paragraph.", metadata=None, *, more=(), recovery=True, scope=None):
        if not recovered:
            save(prose, metadata or {}, more)
            await worker.recover_pending_jobs()
            item = isolated_worker._queue.popleft()
            assert item.callback_args["job"].recovery
            recovered.update(run=item.callback, args=item.callback_args)
        job = recovered["args"]["job"]
        job.recovery, job.commitment_scope = recovery, scope
        outcome = await recovered["run"](**recovered["args"])
        return outcome, load_record(TASK)["status"], source.exists()

    return run


def _math_answer(request):
    capability = re.search(r"/capabilities/([^/:]+)", str(request.url))[1]
    if not capability.startswith("math."):
        return httpx.Response(503)
    document = {
        "math.convert": {"latex": "x^2", "mathml": MATHML, "direction": "latex-to-mathml"},
        "math.verbalize": {"latex": "x^2", "verbalized": "x ao quadrado", "language": "pt-BR"},
    }[capability]
    return httpx.Response(200, json={
        "status": "succeeded",
        "capability": f"{capability}@{TOOLBOX_CAPABILITIES[capability].contract_version}",
        "provider": "math-text",
        "document": document,
        "provenance": {"cache_hit": False, "duration_ms": 1},
    })


def _called(route) -> list[tuple[str, str | None]]:
    """The capability of each call and the operation it named."""
    return [
        (
            re.search(r"/capabilities/([^/:]+)", str(call.request.url))[1],
            call.request.headers.get(OPERATION_ID_HEADER),
        )
        for call in route.calls
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prose", "metadata", "asked"),
    [
        pytest.param("A paragraph.", {}, {"math.convert", "math.verbalize"}, id="nothing-converted"),
        pytest.param("A paragraph.", {"mathml": MATHML}, {"math.verbalize"}, id="speech-missing"),
        pytest.param("A paragraph.", {"verbalization": "x"}, {"math.convert"}, id="mathml-missing"),
        pytest.param("A paragraph.", {"mathml": MATHML, "verbalization": "x"}, set(), id="converted"),
        # No step of the plan converts a span inside the prose: the delivery always does.
        pytest.param(
            "Let $y$ be real.", {"mathml": MATHML, "verbalization": "x"},
            {"math.convert", "math.verbalize"}, id="inline",
        ),
    ],
)
async def test_a_restart_after_the_plan_delivers_the_document(
    prose, metadata, asked, restarted, respx_mock, canonical_prepare,
):
    # The conversions are admitted, and an outage leaves the formula its LaTeX.
    submissions = respx_mock.post(url__regex=rf"{BASE}/.*").mock(
        return_value=httpx.Response(503)
    )
    journaled, recovering = [], []

    def watch(_answer):
        recovering.append(is_automatic_recovery())
        journaled.append([entry.slot for entry in operation_journal.list_task_entries(TASK)])

    canonical_prepare.change = watch

    outcome, status, _kept = await restarted(prose, metadata)

    assert outcome == "done", status
    # The optional formats are down too, and are warnings of the job.
    converted = [(name, key) for name, key in _called(submissions) if name.startswith("math.")]
    assert {name for name, _ in converted} == asked
    # Nothing was converted, so there was nothing to say in a second call.
    assert recovering == [False]
    # The assembly is an operation of the job, so a job stopped here names it again.
    assert [len(slots) for slots in journaled] == [1]
    # So is each conversion. Nobody knows how these ended, and the journal keeps them.
    journal = {
        (entry.capability, entry.operation_id): entry.state
        for entry in operation_journal.list_task_entries(TASK)
    }
    assert {journal[call] for call in converted} <= {"unresolved"}


@pytest.mark.asyncio
async def test_a_restarted_job_keeps_the_warning_of_a_misread_block(
    restarted, respx_mock, canonical_prepare,
):
    respx_mock.post(url__regex=rf"{BASE}/.*").mock(return_value=httpx.Response(503))
    code = build_element("c", "code", text="import os\nimport sys\nimport json", reading_order=3)

    outcome, status, _kept = await restarted(
        metadata={"mathml": MATHML, "verbalization": "x"}, more=[code]
    )

    assert outcome == "done", status
    document = json.loads(state_manager.obter(TASK)["resultado"])
    warnings = reading_warnings(document)
    # The code block and, with the Toolbox down, the formula region nobody checked (#1341).
    assert len(warnings) == 2
    # The e-mail is written from the same document, so it says the same.
    assert set(warnings) <= set(document["technical_warnings"])


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", [None, "scope-1"], ids=["job", "pilot"])
@pytest.mark.parametrize("call", [1, 2], ids=["first-call", "second-call"])
@pytest.mark.parametrize(
    "error",
    [
        ToolboxProviderUnavailable("down"),
        ToolboxTimeout("lost"),
        ToolboxAuthorityMismatch("another store"),
    ],
    ids=["down", "lost", "another-authority"],
)
async def test_an_assembly_that_cannot_be_settled_suspends_the_resumed_job(
    error, call, scope, restarted, respx_mock, canonical_prepare
):
    """As TXT and HTML do: the job keeps what it is resumed by, and goes on from there."""
    route = respx_mock.post(url__regex=rf"{BASE}/.*").mock(side_effect=_math_answer)

    def fail(_answer):
        if len(canonical_prepare.requests) == call:
            raise error

    canonical_prepare.change = fail
    outcome, status, kept = await restarted(scope=scope)

    assert (outcome, status["recovery_required"]) == ("interrupted", "delivery_unsettled")
    assert kept and job_checkpoint.load(TASK, PHASE_PLAN) is not None
    before = _called(route)
    journal = {entry.operation_id for entry in operation_journal.list_task_entries(TASK)}
    assert len(journal) == {1: 1, 2: 4}[call]
    assert {key for _, key in before} <= journal

    asked = copy.deepcopy(canonical_prepare.requests)
    outcome, status, _kept = await restarted(scope=scope)

    assert outcome == "done", status
    assert canonical_prepare.requests[call:][:call] == asked
    converted = [item for item in _called(route) if item[0].startswith("math.")]
    # The same formulas are the same operations, whichever attempt asks.
    assert len(set(converted)) == 2 and set(before) <= set(converted)
    assert len(converted) == {1: 2, 2: 4}[call]


@pytest.mark.asyncio
@pytest.mark.parametrize("stopped", ["first-assembly", "conversion", "second-assembly"])
async def test_a_pilot_job_that_crashes_in_its_assembly_finishes_under_the_same_operations(
    stopped, restarted, respx_mock, canonical_prepare, tmp_path, monkeypatch
):
    class Crash(BaseException):
        """The process ended here, after the call left."""

    crashing = [True]

    def convert(request):
        if crashing[0] and stopped == "conversion":
            raise Crash
        return _math_answer(request)

    def assemble(_answer):
        if crashing[0] and stopped != "conversion" and len(canonical_prepare.requests) == (
            1 if stopped == "first-assembly" else 2
        ):
            raise Crash

    route = respx_mock.post(url__regex=rf"{BASE}/.*").mock(side_effect=convert)
    canonical_prepare.change = assemble
    # A process that ends clears nothing: undo what the worker's ``finally`` does here.
    with monkeypatch.context() as ended, pytest.raises(Crash):
        ended.setattr(job_checkpoint, "clear", lambda _task_id: None)
        await restarted(scope="scope-1")
    (tmp_path / "doc.pdf").write_bytes(b"%PDF-assembly-recovery")
    left = {entry.operation_id for entry in operation_journal.list_task_entries(TASK)}
    crashing[0] = False

    outcome, status, _kept = await restarted(scope="scope-1")

    assert outcome == "done", status
    entries = operation_journal.list_task_entries(TASK)
    assert left and left <= {entry.operation_id for entry in entries}
    # One identity for each formula conversion, however many times it was asked.
    assert len({item for item in _called(route) if item[0].startswith("math.")}) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("format_name", ["txt", "html", "docx", "pdf_ua"])
async def test_a_job_that_crashed_in_an_export_repeats_the_same_operation(
    format_name, restarted, respx_mock, canonical_prepare, canonical_export, tmp_path, monkeypatch
):
    """Its document is assembled again, and what is sent for each file does not change (#1288)."""

    class Crash(BaseException):
        """The process ended here, after the call left."""

    def crash(answer):
        if answer["document"]["format"] == format_name:
            raise Crash

    def exports():
        return {
            entry.operation_id
            for entry in operation_journal.list_task_entries(TASK)
            if entry.capability.startswith("document.export.")
        }

    respx_mock.post(url__regex=rf"{BASE}/.*").mock(side_effect=_math_answer)
    canonical_export.change = crash
    with monkeypatch.context() as ended, pytest.raises(Crash):
        ended.setattr(job_checkpoint, "clear", lambda _task_id: None)
        await restarted()
    (tmp_path / "doc.pdf").write_bytes(b"%PDF-assembly-recovery")
    left, asked = exports(), list(canonical_export.requests)
    canonical_export.change = lambda _answer: None

    outcome, status, _kept = await restarted()

    assert outcome == "done", status
    assert left and left <= exports()
    # One operation for each file, however many times it was asked.
    assert len(exports()) == 4
    assert canonical_export.requests[len(asked):][:len(asked)] == asked


@pytest.mark.asyncio
@pytest.mark.parametrize("stopped", ["assembly", "export"])
async def test_a_pilot_job_that_crashed_in_its_delivery_never_comes_back_from_a_backup(
    stopped, restarted, isolated_worker, respx_mock, canonical_prepare, canonical_export, tmp_path, monkeypatch
):
    """The delivery sends calls after the plan, and the backup says nothing of the later ones."""
    from backend import database_backup
    from backend.api import worker

    class Crash(BaseException):
        pass

    def crash(_answer):
        raise Crash

    respx_mock.post(url__regex=rf"{BASE}/.*").mock(side_effect=_math_answer)
    if stopped == "assembly":
        canonical_prepare.change = crash
    else:
        canonical_export.change = crash
    with monkeypatch.context() as ended, pytest.raises(Crash):
        ended.setattr(job_checkpoint, "clear", lambda _task_id: None)
        await restarted(scope="scope-1")
    (tmp_path / "doc.pdf").write_bytes(b"%PDF-assembly-recovery")
    with job_store.connection() as connection:
        connection.execute(
            "UPDATE api_jobs SET request=json_set(request, '$.commitment_scope', 'scope-1')"
        )
    assert load_record(TASK)["status"]["status"] == "processing"
    asked = len(canonical_prepare.requests), len(canonical_export.requests), len(respx_mock.calls)
    entries = operation_journal.list_task_entries(TASK)
    assert entries

    backup = tmp_path / "copy.db"
    assert database_backup.back_up(backup) == 1
    for suffix in ("", "-wal", "-shm"):
        Path(f"{settings.db_path}{suffix}").unlink(missing_ok=True)
    shutil.copyfile(backup, settings.db_path)
    operation_journal.reset_migration_cache()
    await worker.recover_pending_jobs()

    assert isolated_worker.qsize() == 0
    status = load_record(TASK)["status"]
    assert (status["status"], status["recovery_required"]) == ("error", "database_restored")
    assert operation_journal.list_task_entries(TASK) == entries
    assert asked == (
        len(canonical_prepare.requests), len(canonical_export.requests), len(respx_mock.calls)
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "recovery"),
    [(ToolboxProviderUnavailable("down"), False), (ToolboxContractViolation("broken"), True)],
    ids=["new-job", "refused-answer"],
)
async def test_any_other_failure_of_the_assembly_fails_the_job(
    error, recovery, restarted, canonical_prepare
):
    def fail(_answer):
        raise error

    canonical_prepare.change = fail
    outcome, status, kept = await restarted(recovery=recovery)

    assert (outcome, status["status"]) == ("error", "error")
    assert "recovery_required" not in status
    assert not kept and job_checkpoint.load(TASK, PHASE_PLAN) is None


@pytest.mark.asyncio
async def test_a_cache_entry_that_cannot_be_sent_is_a_miss(
    restarted, respx_mock, canonical_prepare, monkeypatch
):
    """The document is processed and its entry superseded, instead of failing until it expires."""
    from backend import service

    block = {"id": "b", "type": "paragraph", "text": "Old."}
    entry = {
        "text": "Old.",
        "canonical_metadata": {},
        "pages": [{"page_number": 1, "text": "Old.", "blocks": [
            # Two blocks of one element that disagree on what the core keeps of it.
            {**block, "metadata": {"manifest_element_id": "e", "provider": provider}}
            for provider in ("docling", "mineru")
        ]}],
    }
    superseded = []

    async def cached(*_args):
        return entry

    async def supersede(*_args, **_kwargs):
        superseded.append(True)

    monkeypatch.setattr(service, "get_cached", cached)
    # A degraded run drops the entry instead of replacing it.
    monkeypatch.setattr(service, "set_cache", supersede)
    monkeypatch.setattr(service, "drop_cache", supersede)
    respx_mock.post(url__regex=rf"{BASE}/.*").mock(return_value=httpx.Response(503))

    outcome, status, _kept = await restarted()

    assert outcome == "done", status
    assert "Old." not in json.dumps(canonical_prepare.requests)
    assert "A paragraph." in json.dumps(canonical_prepare.requests)
    assert superseded == [True]
