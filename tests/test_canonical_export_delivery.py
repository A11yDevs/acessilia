"""The worker's delivery with TXT and HTML on the Toolbox (AEP-0002, task 12A-2).

Every export the delivery makes is a Toolbox call. A resumed job admits no new
execution while its document is processed, and then delivers like any other.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import re
import zipfile
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from assembly_support import executed_run
from canonical_export_support import HttpToolbox, uploaded_request, use_real_transport

from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import LOG_HTML_TOO_MANY_IMAGES
from acessilia_sdk.toolbox.capabilities import TOOLBOX_CAPABILITIES
from acessilia_sdk.toolbox.clients import ToolboxCanonicalExportClient
from acessilia_sdk.toolbox.clients.audio import AUDIO_MEDIA_TYPE
from acessilia_sdk.toolbox.clients.docx import DOCX_MEDIA_TYPE
from acessilia_sdk.toolbox.operation import AUTHORITY_ID_HEADER, OPERATION_ID_HEADER
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    automatic_recovery,
    is_automatic_recovery,
)
from backend.agents.state_manager import TaskCancelledError
from backend.api import worker
from backend.config.settings import settings
from backend.services import job_store, operation_journal
from backend.services.identified_recognition import JobIdentifiedRecognitions
from backend.services.operation_registry import operation_registry
from tests.test_pending_fixes import isolated_runtime as runtime_fixture
from tests.test_performance_telemetry import Sink, sink as telemetry_sink

isolated_runtime = runtime_fixture
sink = telemetry_sink

BASE_URL = "http://toolbox.test"
DOCUMENT = {
    "schema_version": "1.0.0",
    "id": "doc-1",
    "title": "Title",
    "language": "en-US",
    "sections": [
        {
            "id": "s",
            "title": "Section",
            "level": 1,
            "blocks": [{"id": "p", "type": "paragraph", "text": "Hello"}],
        }
    ],
}
#: What the other deliveries answer: provider, media type and content.
FILES = {
    "document.export.docx": ("pandoc-docx", DOCX_MEDIA_TYPE, b"PK\x03\x04 docx"),
    "document.export.pdf_ua": ("pdf-ua-render", "application/pdf", b"%PDF-1.7 pdf"),
    "audio.synthesize": ("edge-tts", AUDIO_MEDIA_TYPE, b"ID3 audio"),
}
ALL_FILES = {
    "doc.txt",
    "doc.html",
    "doc.docx",
    "doc.pdf_ua.pdf",
    "doc.pdf_ua.verapdf.json",
    "doc.mp3",
    "doc_acessivel.zip",
}


class DeliveryToolbox(HttpToolbox):
    """Answers every capability the delivery calls and records their ids."""

    def __init__(self, router, base_url: str) -> None:
        super().__init__(router, base_url)
        self.called: list[str] = []
        self.refusals: dict[str, httpx.Response] = {}
        #: The slot name of every call and the operation id it came under.
        self.calls: list[tuple[str, str | None]] = []
        #: What was executed, by operation id; a known one is replayed.
        self.executed: dict[str, tuple[str, httpx.Response]] = {}
        self.executions: list[str] = []
        #: Runs before the answer of a call leaves, by name.
        self.interrupt: dict[str, Callable[[], None]] = {}
        self.cancelled: list[str] = []
        #: The store that answers, read before a call when its verification is on.
        self.authority = "store-a"
        router.get(f"{base_url}/v1/operations/authority").mock(
            side_effect=lambda _request: httpx.Response(
                200, headers=self._store(), json={"authority_id": self.authority}
            )
        )
        router.post(url__regex=re.escape(base_url) + r"/v1/operations/[^/]+:cancel").mock(
            side_effect=self._cancel
        )
        router.post(url__regex=re.escape(base_url) + r"/v1/capabilities/[^/]+:execute").mock(
            side_effect=self._other
        )
        self._stored |= {self._id(content): content for _, _, content in FILES.values()}

    @staticmethod
    def _id(content: bytes) -> str:
        return "sha256:" + hashlib.sha256(content).hexdigest()

    def ids(self, name: str) -> list[str | None]:
        return [operation_id for called, operation_id in self.calls if called == name]

    def _store(self) -> dict[str, str]:
        return {AUTHORITY_ID_HEADER: self.authority}

    def _identified(self, request, name: str, execute: Callable[[], httpx.Response]):
        """Execute once for each operation id, as the Toolbox does while it retains it."""
        operation_id = request.headers.get(OPERATION_ID_HEADER)
        self.calls.append((name, operation_id))
        if operation_id in self.executed:
            return self.executed[operation_id][1]
        self.executions.append(name)
        answer = execute()
        answer.headers.update(self._store())
        if operation_id is not None and answer.status_code == 200:
            self.executed[operation_id] = (name, answer)
        interrupt = self.interrupt.pop(name, None)
        if interrupt is not None:
            interrupt()
        return answer

    def _cancel(self, request):
        operation_id = request.url.path.rsplit("/", 1)[-1].removesuffix(":cancel")
        self.cancelled.append(operation_id)
        return httpx.Response(
            200, json={"operation_id": operation_id, "state": "cancel_requested", "cancel_requested": True}
        )

    def _execute(self, request):
        self.called.append("document.export.canonical")
        format_name = uploaded_request(request)["format"]
        refusal = self.refusals.get(format_name)
        if refusal is not None:
            return refusal
        execute = super()._execute
        return self._identified(request, format_name, lambda: execute(request))

    def _other(self, request):
        capability = request.url.path.rsplit("/", 1)[-1].removesuffix(":execute")
        self.called.append(capability)
        return self._identified(request, capability, lambda: self._file(capability))

    def _file(self, capability: str) -> httpx.Response:
        if capability == "pdf.validate.pdf_ua":
            provider = "verapdf"
            document = {"compliant": True, "profile": "ua1", "summary": {}, "failures": []}
        else:
            provider, media_type, content = FILES[capability]
            document = {
                "artifact_id": self._id(content),
                "media_type": media_type,
                "size_bytes": len(content),
            }
        version = TOOLBOX_CAPABILITIES[capability].contract_version
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "capability": f"{capability}@{version}",
                "provider": provider,
                "document": document,
                "provenance": {"cache_hit": False, "duration_ms": 1},
            },
        )


@pytest.fixture
def toolbox(monkeypatch, respx_mock, isolated_runtime) -> Iterator[DeliveryToolbox]:
    use_real_transport(monkeypatch)
    for name, value in {
        "toolbox_base_url": BASE_URL,
        "toolbox_base_urls": "",
        "toolbox_retries": 0,
        "toolbox_docx_enabled": True,
        "toolbox_pdf_ua_enabled": True,
        "toolbox_pdf_validate_enabled": True,
    }.items():
        monkeypatch.setattr(settings, name, value)
    for name in ("registrar_conversao", "finalizar_conversao"):
        monkeypatch.setattr(worker, name, AsyncMock())
    _forget_in_memory()
    yield DeliveryToolbox(respx_mock, BASE_URL)
    _forget_in_memory()


def _forget_in_memory() -> None:
    """What a new process starts with; the journal stays."""
    for mapping in (operation_registry._by_task, operation_registry._possibly_active):
        mapping.pop("job", None)


async def _run(monkeypatch, tmp_path, *, recovery: bool, process=None, email=None, scope=None):
    from backend import service

    async def finished(*_args, on_executed, **_kwargs):
        on_executed()
        return DOCUMENT

    monkeypatch.setattr(service, "process", process or finished)
    source = tmp_path / "doc.pdf"
    source.write_bytes(b"%PDF")
    if job_store.load_record("job") is None:
        job_store.save_request("job", "token", {}, {"status": "queued"})
    executor = worker.JobExecutor()
    try:
        outcome = await executor.run(
            worker.ApiJob(
                "job", source, "doc.pdf", output_dir=tmp_path / "output", recovery=recovery,
                email=email, commitment_scope=scope,
            )
        )
    finally:
        executor._executor.shutdown(wait=True)
    record = job_store.load_record("job")
    assert record is not None
    return outcome, record["status"], {path.name for path in (tmp_path / "output").glob("*")}


@pytest.mark.asyncio
@pytest.mark.parametrize("recovery", [False, True], ids=["new", "resumed"])
async def test_a_job_delivers_every_format(toolbox, monkeypatch, tmp_path, recovery):
    """A job resumed after its document was finished used to lose DOCX, PDF/UA and audio."""
    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=recovery)

    assert outcome == "done"
    assert not status.get("erros")
    assert files == ALL_FILES
    assert sorted(toolbox.called) == sorted(
        ["document.export.canonical"] * 2 + [*FILES, "pdf.validate.pdf_ua"]
    )
    # What lets a resumed delivery call again: repeating any of them is safe.
    assert all(TOOLBOX_CAPABILITIES[capability].idempotent for capability in toolbox.called)


@pytest.mark.asyncio
async def test_a_resumed_job_admits_no_execution_while_processing(toolbox, monkeypatch, tmp_path):
    from backend import service

    scopes = []

    async def execute(*_args, **_kwargs):
        scopes.append(is_automatic_recovery())
        client = ToolboxCanonicalExportClient(base_url=BASE_URL, retries=0)
        try:
            with pytest.raises(ToolboxRecoveryRequired) as refusal:
                await client.export(
                    DOCUMENT, tmp_path / "x", format_name="txt", revision="r", lang="en-US"
                )
            raise refusal.value
        finally:
            await client.close()

    monkeypatch.setattr(service.agente, "execute", execute)
    outcome, _status, files = await _run(
        monkeypatch, tmp_path, recovery=True, process=service.process
    )

    assert outcome != "done"
    assert scopes == [True]
    assert toolbox.called == [] and files == set()
    assert not is_automatic_recovery()


@pytest.mark.asyncio
async def test_the_receipts_are_in_the_export_records(sink: Sink, toolbox, monkeypatch, tmp_path):
    await _run(monkeypatch, tmp_path, recovery=False)

    records = {
        record["format"]: record for record in sink.records() if record.get("stage") == "export"
    }
    assert [records["txt"]["receipt"], records["html"]["receipt"]] == [
        answer["document"]["receipt"]["artifact_id"] for answer in toolbox.answers
    ]
    assert "receipt" not in records["docx"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", [1, 2], ids=["txt", "html"])
async def test_a_failed_txt_or_html_fails_the_job(toolbox, monkeypatch, tmp_path, failing):
    def fail(answer):
        if len(toolbox.answers) == failing - 1:
            answer["provenance"]["provider_version"] = "9.9.9"

    toolbox.change = fail
    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False)

    assert outcome not in ("done", "cancelled")
    assert "doc_acessivel.zip" not in files
    assert not [name for name in files if name.startswith(".")]


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled", [1, 2], ids=["txt", "html"])
async def test_a_cancel_during_the_call_delivers_no_file(
    sink: Sink, toolbox, monkeypatch, tmp_path, cancelled
):
    def cancel(_answer):
        if len(toolbox.answers) == cancelled - 1:
            worker.state_manager.cancelar("job")

    toolbox.change = cancel
    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False)

    assert outcome == "cancelled"
    format_name = ("txt", "html")[cancelled - 1]
    assert f"doc.{format_name}" not in files
    assert not [name for name in files if name.startswith(".")]
    [record] = [
        record
        for record in sink.records()
        if record.get("stage") == "export" and record["format"] == format_name
    ]
    assert record["outcome"] == "cancelled"
    assert toolbox.called.count("document.export.canonical") == cancelled


@pytest.mark.asyncio
async def test_a_cancel_during_the_delivery_keeps_the_journal(toolbox, monkeypatch, tmp_path):
    def cancel(_answer):
        if len(toolbox.answers) == 1:
            worker.state_manager.cancelar("job")

    toolbox.change = cancel
    outcome, _status, _files = await _run(monkeypatch, tmp_path, recovery=False)

    assert outcome == "cancelled"
    assert {operation_id for _, operation_id in toolbox.calls} == set(_journal())
    assert "finished" in {entry.state for entry in operation_journal.list_task_entries("job")}
    assert operation_registry.active("job") == []


@pytest.mark.asyncio
async def test_a_cancelled_operation_stays_in_the_journal_after_its_worker_ends(toolbox, monkeypatch, tmp_path):
    """From the route to the end of the worker, for a job outside the pilot (#1068)."""
    from backend import service
    from backend.api.app import create_app
    from backend.services import remote_cancellation

    class Client:
        async def cancel(self, operation_id, *, task_id, **_kwargs):
            return remote_cancellation.OperationCancelResult(
                operation_id=operation_id, state="cancelled", cancel_requested=True, authority_id="store",
                task_id=task_id, terminal=True, physical_execution="drained",
            )

        async def close(self):
            return None

    answers = []

    async def execute(*_args, **_kwargs):
        operation_registry.begin("job", "primary", authority="store", verify_authority=True)
        app = httpx.ASGITransport(app=create_app())
        async with httpx.AsyncClient(transport=app, base_url="http://core.test") as client:
            answers.append(await client.post("/api/v1/jobs/job/cancel", headers={"X-Job-Token": "token"}))
        raise TaskCancelledError("cancelled")

    async def no_cache(*_args):
        return None

    monkeypatch.setattr(remote_cancellation, "make_toolbox_client", lambda *_args: Client())
    monkeypatch.setattr(service, "agente", SimpleNamespace(
        execute=execute, planning_profile="obligations@2.4", execute_dry_run=False))
    monkeypatch.setattr(service, "get_cached", no_cache)
    outcome, _status, _files = await _run(monkeypatch, tmp_path, recovery=False, process=service.process)

    assert outcome == "cancelled" and answers[0].status_code == 200, answers[0].text
    (entry,) = operation_journal.list_task_entries("job")
    assert (entry.slot, entry.state) == ("primary", "cancelled")
    assert operation_registry.active("job") == []


@pytest.mark.asyncio
async def test_a_cancel_before_the_delivery_makes_no_call(toolbox, monkeypatch, tmp_path):
    async def process(*_args, **_kwargs):
        worker.state_manager.cancelar("job")
        raise TaskCancelledError("cancelled")

    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False, process=process)

    assert outcome == "cancelled"
    assert toolbox.called == [] and files == set()


def _too_large(code: str) -> httpx.Response:
    return httpx.Response(413, json={"code": code, "message": "too large", "details": {}})


@pytest.mark.asyncio
@pytest.mark.parametrize("recovery", [False, True], ids=["new", "resumed"])
@pytest.mark.parametrize("code", ["payload_too_large", "upload_too_large"])
async def test_a_document_too_large_for_the_html_is_delivered_without_it(
    sink: Sink, toolbox, monkeypatch, tmp_path, code, recovery
):
    token = AsyncMock(return_value="download")
    email = AsyncMock(return_value=True)
    monkeypatch.setattr(worker, "criar_token", token)
    monkeypatch.setattr(worker, "send_result_email", email)
    toolbox.refusals["html"] = _too_large(code)
    # What an earlier attempt left is not delivered either.
    (tmp_path / "output").mkdir()
    (tmp_path / "output" / "doc.html").write_text("earlier attempt")

    outcome, status, files = await _run(
        monkeypatch, tmp_path, recovery=recovery, email="reader@example.com"
    )

    warning = t(LOG_HTML_TOO_MANY_IMAGES)
    assert (outcome, status["status"]) == ("done", "done")
    assert status["erros"] == [warning]
    assert files == ALL_FILES - {"doc.html"}
    with zipfile.ZipFile(tmp_path / "output" / "doc_acessivel.zip") as package:
        assert {name.rsplit("/", 1)[-1] for name in package.namelist()} == {
            "doc.txt", "doc.docx", "doc.mp3", "doc.pdf_ua.pdf", "doc.pdf_ua.verapdf.json",
        }
    assert set(token.await_args.kwargs["formats"]) == {"txt", "docx", "pdf_ua", "mp3", "zip"}
    assert email.await_args.kwargs["completed_formats"] == token.await_args.kwargs["formats"]
    assert email.await_args.kwargs["warnings"] == [warning]
    [record] = [r for r in sink.records() if r.get("stage") == "export" and r["format"] == "html"]
    assert record["outcome"] == "error"
    # Refused once: no retry and no smaller request.
    assert toolbox.called.count("document.export.canonical") == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("format_name", "answer"),
    [
        ("txt", _too_large("payload_too_large")),
        ("txt", _too_large("upload_too_large")),
        ("html", httpx.Response(413, text="<h1>413 Request Entity Too Large</h1>")),
        ("html", httpx.Response(413, json={"detail": "request body too large"})),
        ("html", httpx.Response(500, json={"code": "internal_error", "message": "x"})),
        ("html", httpx.Response(503, json={"code": "provider_unavailable", "message": "x"})),
    ],
    ids=["txt-payload", "txt-upload", "html-proxy", "html-no-code", "html-500", "html-503"],
)
async def test_any_other_refusal_fails_the_job(toolbox, monkeypatch, tmp_path, format_name, answer):
    toolbox.refusals[format_name] = answer

    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=False)

    assert outcome not in ("done", "cancelled")
    assert t(LOG_HTML_TOO_MANY_IMAGES) not in status["erros"]
    assert "doc_acessivel.zip" not in files


CANONICAL = "document.export.canonical"
CALLS = ["txt", "html", *FILES, "pdf.validate.pdf_ua"]


class Crash(BaseException):
    """The process dies: nothing after it writes to the journal."""


def _crash(monkeypatch) -> Callable[[], None]:
    def crash() -> None:
        monkeypatch.setattr(operation_journal, "set_state", lambda *_args: True)
        raise Crash

    return crash


async def _crashed_run(monkeypatch, tmp_path) -> None:
    """The attempt before: it dies, and a new process starts with an empty registry."""
    set_state = operation_journal.set_state
    with pytest.raises(Crash):
        await _run(monkeypatch, tmp_path, recovery=False)
    monkeypatch.setattr(operation_journal, "set_state", set_state)
    _forget_in_memory()


def _lose() -> None:
    raise httpx.ReadError("connection lost")


def _journal() -> dict[str, str]:
    return {entry.operation_id: entry.state for entry in operation_journal.list_task_entries("job")}


@pytest.mark.asyncio
async def test_every_delivery_call_is_an_operation_the_job_forgets_when_done(
    toolbox, monkeypatch, tmp_path
):
    await _run(monkeypatch, tmp_path, recovery=False)

    assert sorted(name for name, _ in toolbox.calls) == sorted(CALLS)
    identities = {operation_id for _, operation_id in toolbox.calls}
    assert None not in identities and len(identities) == len(CALLS)
    assert _journal() == {}
    assert operation_registry.active("job") == operation_registry.possibly_active("job") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", [None, "txt"], ids=["done", "error"])
async def test_a_pilot_job_keeps_its_journal_after_the_delivery(toolbox, monkeypatch, tmp_path, failing):
    """Within its window, a row that does not exist is a call that was never sent (#1068)."""
    if failing:
        toolbox.refusals[failing] = _too_large("payload_too_large")
    operation_journal.reserve("job", "primary")
    outcome, _status, _files = await _run(monkeypatch, tmp_path, recovery=False, scope="scope-1")

    assert outcome == ("error" if failing else "done")
    assert {operation_id for _, operation_id in toolbox.calls} < set(_journal())
    assert operation_journal.lookup("job", "primary").is_found
    assert operation_registry.active("job") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("cache", [True, False], ids=["cache", "no-cache"])
@pytest.mark.parametrize("name", ["txt", "html"])
@pytest.mark.parametrize("point", ["before-post", "after-post", "after-download"])
async def test_a_resumed_delivery_repeats_the_operation_it_had(
    toolbox, monkeypatch, tmp_path, name, point, cache
):
    monkeypatch.setattr(settings, "toolbox_use_remote_cache", cache)
    crash = _crash(monkeypatch)
    before = {"txt": 0, "html": 1}[name]
    if point == "before-post":
        execute, calls = ToolboxCanonicalExportClient._execute_on, []

        async def die(self, *args, **kwargs):
            calls.append(kwargs)
            if len(calls) == before + 1:
                crash()
            return await execute(self, *args, **kwargs)

        monkeypatch.setattr(ToolboxCanonicalExportClient, "_execute_on", die)
    elif point == "after-post":
        toolbox.interrupt[name] = crash
    else:
        finish, ended = operation_journal.set_state, []

        def die_before_the_state(*args):
            ended.append(args)
            if len(ended) == before + 1:
                crash()
            return finish(*args)

        monkeypatch.setattr(operation_journal, "set_state", die_before_the_state)
    await _crashed_run(monkeypatch, tmp_path)
    journal = _journal()
    assert len(journal) == before + 1

    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=True)

    assert (outcome, files) == ("done", ALL_FILES)
    # Same document and options: the same operation, executed only once.
    assert {toolbox.ids("txt")[-1], toolbox.ids("html")[-1]} >= set(journal)
    assert len(set(toolbox.ids(name))) == 1
    assert sorted(toolbox.executions) == sorted(CALLS)
    assert _journal() == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("verify", [False, True], ids=["address", "live-authority"])
async def test_processing_a_resumed_job_keeps_the_delivery_it_had(
    toolbox, monkeypatch, tmp_path, verify
):
    """The pipeline settles its own operations and must not forget the delivery's."""
    from acessilia_core.ports import RunOutcome
    from backend import service
    from backend.config.core_config import core_config_from_settings

    async def pipeline(path, *_args, on_executed, **_kwargs):
        await service._execute_pipeline(
            path, None, "normal", None, False, core_config_from_settings(), "job", RunOutcome()
        )
        on_executed()
        return DOCUMENT

    monkeypatch.setattr(service.agente, "execute", AsyncMock(return_value=executed_run()))
    monkeypatch.setattr(settings, "toolbox_verify_authority", verify)
    toolbox.interrupt["html"] = _crash(monkeypatch)
    await _crashed_run(monkeypatch, tmp_path)
    journal = set(_journal())

    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=True, process=pipeline)

    assert (outcome, files) == ("done", ALL_FILES)
    assert {toolbox.ids("txt")[-1], toolbox.ids("html")[-1]} == journal
    assert sorted(toolbox.executions) == sorted(CALLS)


@pytest.mark.asyncio
async def test_a_job_of_the_version_that_wrote_the_benchmark_markdown_finishes(
    toolbox, monkeypatch, tmp_path
):
    """Core 0.3.72 stopped between that file and the HTML: its record, journal and file stay."""
    toolbox.interrupt["html"] = _crash(monkeypatch)
    await _crashed_run(monkeypatch, tmp_path)
    leftover = tmp_path / "output" / "doc.drbench.md"
    leftover.write_text("# Title", encoding="utf-8")
    record = job_store.load_record("job")
    assert record is not None
    stage = "Exporting the benchmark markdown (Dr.DocBench)..."
    old = {**record["status"], "etapa": stage, "progresso": 0.86, "paths": {"drbench_md": str(leftover)}}
    job_store.save_status("job", old)
    shown = []
    update = worker.state_manager.atualizar

    def watch(task_id, **fields):
        shown.append(fields.get("progresso"))
        return update(task_id, **fields)

    monkeypatch.setattr(worker.state_manager, "atualizar", watch)

    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=True)

    assert (outcome, files) == ("done", ALL_FILES | {"doc.drbench.md"})
    assert not status.get("erros")
    assert leftover.read_text(encoding="utf-8") == "# Title"
    with zipfile.ZipFile(tmp_path / "output" / "doc_acessivel.zip") as archive:
        assert not [name for name in archive.namelist() if "drbench" in name]
    exports = [value for value in shown if value is not None and value >= 0.85]
    assert exports == sorted(exports)
    assert exports[:2] == [0.85, 0.90]
    assert sorted(toolbox.executions) == sorted(CALLS)
    assert _journal() == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("retained", [True, False], ids=["retained", "forgotten"])
@pytest.mark.parametrize("name", ["html", "document.export.docx"])
async def test_a_pilot_job_recovers_from_a_crash_while_exporting(
    toolbox, monkeypatch, tmp_path, name, retained
):
    """The delivery has one rule, in the pilot too: the same operation is asked again.

    Reading only, without sending again, holds for the processing. Applied here it
    would suspend a pilot job whose result the Toolbox no longer keeps (ADR-0020).
    """
    from acessilia_core.ports import RunOutcome
    from backend import service
    from backend.config.core_config import core_config_from_settings
    from backend.services import recovery_permission

    permissions = []

    async def execute(*_args, **_kwargs):
        permissions.append(recovery_permission.pilot_recovery())
        return executed_run()

    async def pipeline(path, *_args, commitment_scope, resumed, recovery, on_executed, **_kwargs):
        with automatic_recovery(recovery):
            await service._execute_pipeline(
                path, None, "normal", None, False, core_config_from_settings(), "job", RunOutcome(),
                commitment_scope=commitment_scope, resumed=resumed,
            )
        on_executed()
        return DOCUMENT

    monkeypatch.setattr(service, "agente", SimpleNamespace(
        execute=execute, planning_profile="obligations@2.4", execute_dry_run=False))
    monkeypatch.setattr(settings, "toolbox_verify_authority", True)
    monkeypatch.setattr(JobIdentifiedRecognitions, "confirm_supported", AsyncMock())
    toolbox.interrupt[name] = _crash(monkeypatch)
    set_state = operation_journal.set_state
    with pytest.raises(Crash):
        await _run(monkeypatch, tmp_path, recovery=False, process=pipeline, scope="scope-1")
    monkeypatch.setattr(operation_journal, "set_state", set_state)
    _forget_in_memory()
    before = set(_journal())
    if not retained:
        toolbox.executed.clear()

    outcome, _status, files = await _run(
        monkeypatch, tmp_path, recovery=True, process=pipeline, scope="scope-1"
    )

    assert (outcome, files) == ("done", ALL_FILES)
    assert permissions[0] is None and permissions[1] is not None
    # One identity for each call, in both runs, and no row is forgotten.
    assert len(set(toolbox.ids(name))) == 1
    assert toolbox.executions.count(name) == (1 if retained else 2)
    assert before <= set(_journal())
    assert {operation_id for _, operation_id in toolbox.calls} == set(_journal())


@pytest.mark.asyncio
async def test_a_toolbox_that_forgot_the_operation_executes_it_again(toolbox, monkeypatch, tmp_path):
    toolbox.interrupt["txt"] = _crash(monkeypatch)
    await _crashed_run(monkeypatch, tmp_path)
    toolbox.executed.clear()

    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=True)

    assert (outcome, files) == ("done", ALL_FILES)
    assert len(set(toolbox.ids("txt"))) == 1
    assert toolbox.executions.count("txt") == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["txt", "html"])
async def test_a_lost_answer_is_never_asked_again_under_another_identity(
    toolbox, monkeypatch, tmp_path, name
):
    """A new job fails, as it always did; a resumed one suspends and can go on."""
    toolbox.interrupt[name] = _lose
    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False)

    assert outcome == "error"
    assert "doc_acessivel.zip" not in files
    [operation_id] = toolbox.ids(name)
    assert _journal()[operation_id] == "unresolved"

    # Here the job is resumed from that journal, and the answer is lost once more.
    replayed = toolbox.executed.pop(operation_id)
    toolbox.interrupt[name] = _lose
    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=True)

    assert (outcome, status["recovery_required"]) == ("interrupted", "delivery_unsettled")
    assert "doc_acessivel.zip" not in files
    assert _journal()[operation_id] == "unresolved"

    toolbox.executed[operation_id] = replayed
    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=True)

    assert (outcome, files) == ("done", ALL_FILES)
    assert set(toolbox.ids(name)) == {operation_id}
    assert _journal() == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["down", "another-address", "another-store"])
async def test_a_resumed_job_only_repeats_at_the_recorded_authority(
    toolbox, monkeypatch, tmp_path, respx_mock, change
):
    monkeypatch.setattr(settings, "toolbox_verify_authority", change == "another-store")
    toolbox.interrupt["txt"] = _crash(monkeypatch)
    await _crashed_run(monkeypatch, tmp_path)
    journal = set(_journal())
    other = DeliveryToolbox(respx_mock, "http://other.test")
    if change == "down":
        monkeypatch.setattr(settings, "toolbox_base_urls", f"{BASE_URL},http://other.test")
        respx_mock.post(f"{BASE_URL}/v1/capabilities/{CANONICAL}:execute").mock(
            side_effect=httpx.ConnectError("refused")
        )
    elif change == "another-address":
        monkeypatch.setattr(settings, "toolbox_base_url", "http://other.test")
    else:
        toolbox.authority = "store-b"
    calls = len(toolbox.calls)

    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=True)

    assert (outcome, status["recovery_required"]) == ("interrupted", "delivery_unsettled")
    assert len(toolbox.calls) == calls and other.calls == []
    assert "doc_acessivel.zip" not in files
    assert set(_journal()) == journal


@pytest.mark.asyncio
async def test_an_optional_format_that_cannot_be_settled_is_a_warning(toolbox, monkeypatch, tmp_path):
    toolbox.interrupt["document.export.docx"] = _lose
    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=True)

    assert (outcome, files) == ("done", ALL_FILES - {"doc.docx"})
    assert len(status["erros"]) == 1
    assert toolbox.executions.count("document.export.docx") == 1
    # The job ended, and the uncertain operation stays for the cancellation and the sweep.
    assert _journal()[toolbox.ids("document.export.docx")[0]] == "unresolved"


@pytest.mark.asyncio
async def test_an_unreadable_journal_suspends_the_resumed_job(toolbox, monkeypatch, tmp_path):
    def unreadable(*_args, **_kwargs):
        raise operation_journal.OperationJournalUnavailableError("locked")

    monkeypatch.setattr(operation_journal, "reserve", unreadable)
    outcome, status, files = await _run(monkeypatch, tmp_path, recovery=True)

    assert (outcome, status["recovery_required"]) == ("interrupted", "delivery_unsettled")
    assert toolbox.calls == [] and files == set()


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["txt", "html"])
async def test_a_cancel_reaches_the_export_in_progress(toolbox, monkeypatch, tmp_path, name):
    """The cancel names the running operation; no file is published and no other call made."""
    from backend.services.remote_cancellation import cancel_task_operations

    answers = []

    def cancel() -> None:
        assert worker.cancel_job_status("job")
        with concurrent.futures.ThreadPoolExecutor(1) as other_thread:
            answers.append(other_thread.submit(asyncio.run, cancel_task_operations("job")).result())

    toolbox.interrupt[name] = cancel
    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False)

    assert answers == ["requested"]
    assert outcome == "cancelled"
    assert toolbox.cancelled == toolbox.ids(name)
    assert f"doc.{name}" not in files and "doc_acessivel.zip" not in files
    assert [called for called, _ in toolbox.calls] == ["txt", "html"][: ["txt", "html"].index(name) + 1]


@pytest.mark.asyncio
async def test_a_cancel_after_the_result_was_published_changes_nothing(toolbox, monkeypatch, tmp_path):
    """ADR-0035: a cancel that loses the race leaves the published result."""
    outcome, _status, files = await _run(monkeypatch, tmp_path, recovery=False)

    assert not worker.cancel_job_status("job")
    assert (outcome, files) == ("done", ALL_FILES)
    assert worker.get_job_status("job")["status"] == "done"
