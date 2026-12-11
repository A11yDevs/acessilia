"""The stages ``backend/api/worker.py`` records: export, audit, audio, package.

The service-level suite covers the phases ``backend/service.py`` writes. These
four worker stages had no test, which is how RV-01 (a skipped or failed remote
export recorded as ``ok``) and RV-02 (a user's cancel recorded as ``error``)
survived the review of #1154. This suite asserts what the worker records for a
completed job, for a phase that never ran, for a failed optional phase and for a
user's cancel, so the records a baseline slices by say what happened.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest

from backend.agents.state_manager import TaskCancelledError
from backend.api import worker
from backend.config.settings import settings
from backend.services import job_store
from tests.core_config_support import core_config, toolbox_config
from tests.test_pending_fixes import isolated_runtime as runtime_fixture
from tests.test_performance_telemetry import Sink, sink as telemetry_sink

#: The recorded runtime and the log sink, shared with the service-level suite.
isolated_runtime = runtime_fixture
sink = telemetry_sink

#: The five serial exports, in the order the worker runs them.
SERIAL_FORMATS = ["txt", "drbench_md", "html", "docx", "pdf_ua"]


def _stages(sink: Sink, stage: str) -> list[dict[str, Any]]:
    """The ``stage`` records of one phase, in the order they were written."""
    return [record for record in sink.records() if record.get("stage") == stage]


@pytest.fixture
def exporters(monkeypatch: pytest.MonkeyPatch) -> dict[str, Exception]:
    """The five exporters replaced by a stand-in that writes the file it gets.

    A name in the returned mapping makes that export raise instead, which is
    how a failed optional export is reproduced.
    """
    failures: dict[str, Exception] = {}

    def fake_export(text, output_path, filename="", **kwargs):
        failure = failures.get(Path(output_path).name)
        if failure is not None:
            raise failure
        path = Path(output_path)
        path.write_bytes(b"exported")
        return path

    for name in (
        "export_txt",
        "export_drbench_md",
        "export_accessible_document",
        "export_docx",
        "export_pdf_ua",
    ):
        monkeypatch.setattr(worker, name, fake_export)
    return failures


async def _serial_exports(
    tmp_path: Path,
    *,
    docx: bool = True,
    pdf_ua: bool = True,
) -> tuple[dict[str, Path | None], list[str], list[str]]:
    """The worker's five serial exports, run against the stand-in exporters."""
    out_dir = tmp_path / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    executor = worker.JobExecutor()
    try:
        return await executor._run_serial_exports(
            task_id="exports",
            job=worker.ApiJob("exports", tmp_path / "doc.pdf", "doc.pdf", object_markers=False),
            out_dir=out_dir,
            base="doc",
            canonical={"title": "Doc", "text": "Conteudo."},
            export=core_config(
                export={"toolbox_docx_enabled": docx, "toolbox_pdf_ua_enabled": pdf_ua}
            ).export,
            toolbox=toolbox_config(),
        )
    finally:
        executor._executor.shutdown(wait=True)


@pytest.mark.asyncio
async def test_every_serial_export_is_recorded_with_its_own_format(
    sink: Sink, isolated_runtime, exporters, tmp_path: Path
) -> None:
    paths, completed, optional = await _serial_exports(tmp_path)

    exports = _stages(sink, "export")
    assert [record["format"] for record in exports] == SERIAL_FORMATS
    assert [record["outcome"] for record in exports] == ["ok"] * 5
    assert {record["task_id"] for record in exports} == {"exports"}
    assert all(isinstance(record["duration_ms"], float) for record in exports)
    assert paths["docx"] is not None and paths["pdf_ua"] is not None
    # drbench_md is internal output: written, but not a delivered format.
    assert completed == ["txt", "html", "docx", "pdf_ua"]
    assert optional == []


@pytest.mark.asyncio
async def test_a_disabled_remote_export_is_recorded_as_skipped(
    sink: Sink, isolated_runtime, exporters, tmp_path: Path
) -> None:
    paths, completed, optional = await _serial_exports(tmp_path, pdf_ua=False)

    outcomes = {record["format"]: record["outcome"] for record in _stages(sink, "export")}
    assert outcomes["pdf_ua"] == "skipped"
    assert outcomes["docx"] == "ok"
    # Switching a format off is a deployment choice, not a job error.
    assert paths["pdf_ua"] is None
    assert completed == ["txt", "html", "docx"]
    assert optional == []


@pytest.mark.asyncio
async def test_a_failed_optional_remote_export_is_recorded_as_error(
    sink: Sink, isolated_runtime, exporters, tmp_path: Path
) -> None:
    exporters["doc.docx"] = RuntimeError("the Toolbox refused the render")

    paths, completed, optional = await _serial_exports(tmp_path)

    outcomes = {record["format"]: record["outcome"] for record in _stages(sink, "export")}
    assert outcomes["docx"] == "error"
    assert outcomes["pdf_ua"] == "ok"
    assert paths["docx"] is None
    assert "docx" not in completed
    assert len(optional) == 1


@pytest.mark.asyncio
async def test_a_cancelled_remote_export_is_recorded_as_cancelled(
    sink: Sink, isolated_runtime, exporters, tmp_path: Path
) -> None:
    exporters["doc.pdf_ua.pdf"] = TaskCancelledError("cancelado pelo usuario")

    with pytest.raises(TaskCancelledError):
        await _serial_exports(tmp_path)

    outcomes = {record["format"]: record["outcome"] for record in _stages(sink, "export")}
    assert outcomes["pdf_ua"] == "cancelled"
    assert outcomes["docx"] == "ok"


async def _run_job(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """One job through the worker, with the pipeline and the mail replaced."""
    from backend import service

    async def process(*_args, **_kwargs):
        return {"title": "Doc", "text": "Conteudo."}

    monkeypatch.setattr(service, "process", process)
    for name in (
        "registrar_conversao",
        "finalizar_conversao",
        "send_confirmation_email",
        "send_result_email",
        "send_failure_email",
    ):
        monkeypatch.setattr(worker, name, AsyncMock())
    source = tmp_path / "upload" / "doc.pdf"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b"%PDF-1.4 content")
    job_store.save_request("job", "token", {}, {"status": "queued"})
    executor = worker.JobExecutor()
    try:
        return await executor.run(
            worker.ApiJob(
                "job", source, "doc.pdf", output_dir=tmp_path / "output", object_markers=False
            )
        )
    finally:
        executor._executor.shutdown(wait=True)


@pytest.mark.asyncio
async def test_a_completed_job_records_the_export_audit_audio_and_package_stages(
    sink: Sink, isolated_runtime, exporters, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def mp3(text, path, voice, **kwargs):
        Path(path).write_bytes(b"audio")
        return Path(path)

    async def audit(_pdf_path, **_kwargs):
        return {"compliant": True, "profile": "ua1", "failures": []}

    monkeypatch.setattr(worker, "export_mp3", mp3)
    monkeypatch.setattr(worker, "audit_pdf_ua", audit)
    monkeypatch.setattr(settings, "toolbox_docx_enabled", True)
    monkeypatch.setattr(settings, "toolbox_pdf_ua_enabled", True)

    assert await _run_job(tmp_path, monkeypatch) == "done"

    assert [record["format"] for record in _stages(sink, "export")] == SERIAL_FORMATS
    for stage in ("audit", "audio", "package"):
        [record] = _stages(sink, stage)
        assert record["outcome"] == "ok"
        assert record["task_id"] == "job"
        assert isinstance(record["duration_ms"], float)


@pytest.mark.asyncio
async def test_a_phase_that_did_not_run_is_recorded_as_skipped(
    sink: Sink, isolated_runtime, exporters, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No PDF/UA to audit and no TXT to read: the two phases still report."""

    def html_exporter(text, output_path, filename="", **kwargs):
        # The audio step runs after the serial exports and needs the TXT.
        (tmp_path / "output" / "doc.txt").unlink()
        path = Path(output_path)
        path.write_bytes(b"exported")
        return path

    async def audit(*_args, **_kwargs):
        pytest.fail("audited a job that produced no PDF/UA")

    monkeypatch.setattr(worker, "export_accessible_document", html_exporter)
    monkeypatch.setattr(worker, "audit_pdf_ua", audit)
    monkeypatch.setattr(settings, "toolbox_docx_enabled", True)
    monkeypatch.setattr(settings, "toolbox_pdf_ua_enabled", False)

    assert await _run_job(tmp_path, monkeypatch) == "done"

    outcomes = {record["format"]: record["outcome"] for record in _stages(sink, "export")}
    assert outcomes["pdf_ua"] == "skipped"
    [skipped_audit] = _stages(sink, "audit")
    assert skipped_audit["outcome"] == "skipped"
    [skipped_audio] = _stages(sink, "audio")
    assert skipped_audio["outcome"] == "skipped"
    [package] = _stages(sink, "package")
    assert package["outcome"] == "ok"


@pytest.mark.asyncio
async def test_a_failed_audio_export_is_recorded_as_error(
    sink: Sink, isolated_runtime, exporters, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def mp3(*_args, **_kwargs):
        raise RuntimeError("the speech engine refused the text")

    monkeypatch.setattr(worker, "export_mp3", mp3)
    monkeypatch.setattr(settings, "toolbox_docx_enabled", True)
    monkeypatch.setattr(settings, "toolbox_pdf_ua_enabled", False)

    assert await _run_job(tmp_path, monkeypatch) == "done"

    [audio] = _stages(sink, "audio")
    assert audio["outcome"] == "error"


@pytest.mark.asyncio
async def test_a_cancelled_audio_export_is_recorded_as_cancelled(
    sink: Sink, isolated_runtime, exporters, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A user's cancel ends the phase; it is not a failure of it (RV-02)."""

    async def mp3(*_args, **_kwargs):
        worker.state_manager.cancelar("job")
        await asyncio.Event().wait()

    monkeypatch.setattr(worker, "export_mp3", mp3)
    monkeypatch.setattr(settings, "toolbox_docx_enabled", True)
    monkeypatch.setattr(settings, "toolbox_pdf_ua_enabled", False)

    assert await _run_job(tmp_path, monkeypatch) == "cancelled"

    [audio] = _stages(sink, "audio")
    assert audio["outcome"] == "cancelled"
    assert audio["task_id"] == "job"


@pytest.mark.asyncio
async def test_a_cancelled_audit_is_recorded_as_cancelled(
    sink: Sink, isolated_runtime, exporters, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def audit(*_args, **_kwargs):
        raise TaskCancelledError("cancelado pelo usuario")

    monkeypatch.setattr(worker, "audit_pdf_ua", audit)
    monkeypatch.setattr(settings, "toolbox_docx_enabled", True)
    monkeypatch.setattr(settings, "toolbox_pdf_ua_enabled", True)

    assert await _run_job(tmp_path, monkeypatch) == "cancelled"

    [cancelled_audit] = _stages(sink, "audit")
    assert cancelled_audit["outcome"] == "cancelled"
    # The package never runs for a cancelled job, so it records nothing.
    assert _stages(sink, "package") == []
