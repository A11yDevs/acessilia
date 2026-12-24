"""The structured records of #370 phase 0: one JSON line per measured phase.

The slice records per-stage timing and cache behaviour as structured log lines;
queue depth and model calls come from ``GET /api/v1/metrics`` (ADR-0034) and are
not duplicated here. This suite establishes what the service writes — the
``task_id``, ``stage``, ``page_count``, ``bytes``, ``provider``, ``cache_hit``
and ``duration_ms`` a baseline is sliced by — and that a phase which fails says
so instead of disappearing.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from assembly_support import executed_run

from acessilia_core import telemetry
from backend import service
from backend.agents.state_manager import TaskCancelledError
from backend.services import cache
from tests.core_config_support import core_config
from tests.test_pending_fixes import isolated_runtime as runtime_fixture

isolated_runtime = runtime_fixture


class Sink:
    """Stands in for the logger and keeps the messages it was given."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def debug(self, message: str) -> None:
        self.messages.append(message)

    def warning(self, message: str) -> None:
        self.messages.append(message)

    def records(self) -> list[dict[str, Any]]:
        """Only the records; the module's own human messages are ignored."""
        records = []
        for message in self.messages:
            if not message.startswith('{"event"'):
                continue
            records.append(json.loads(message))
        return records


@pytest.fixture
def sink(monkeypatch: pytest.MonkeyPatch) -> Sink:
    """A sink that records what the instrumentation would log."""
    records = Sink()
    monkeypatch.setattr(telemetry, "logger", records)
    monkeypatch.setattr(cache, "logger", records)
    return records


def _only(records: list[dict[str, Any]], event: str) -> list[dict[str, Any]]:
    return [record for record in records if record.get("event") == event]


def test_a_record_is_one_json_object_with_its_fields(sink: Sink) -> None:
    telemetry.record("stage", stage="pipeline", duration_ms=12.34567, task_id="t1")

    assert sink.records() == [
        {"event": "stage", "stage": "pipeline", "duration_ms": 12.346, "task_id": "t1"}
    ]


def test_a_field_that_is_not_known_is_left_out(sink: Sink) -> None:
    telemetry.record("stage", stage="job", page_count=None, cache_hit=False)

    assert sink.records() == [{"event": "stage", "stage": "job", "cache_hit": False}]


def test_a_value_with_no_json_form_is_written_as_text(sink: Sink) -> None:
    telemetry.record("stage", stage="job", task_id=Path("var/upload/abcdef.pdf"))

    assert sink.records() == [
        {"event": "stage", "stage": "job", "task_id": "var/upload/abcdef.pdf"}
    ]


def test_a_document_size_that_cannot_be_read_is_left_out() -> None:
    assert telemetry.file_bytes(Path("/nonexistent/document.pdf")) is None


def test_a_long_field_is_bounded_and_a_non_finite_float_is_dropped(sink: Sink) -> None:
    telemetry.record(
        "stage", outcome="x" * (telemetry.MAX_FIELD_CHARS + 50), duration_ms=float("nan")
    )

    record = sink.records()[0]
    assert len(record["outcome"]) == telemetry.MAX_FIELD_CHARS
    assert "duration_ms" not in record


def test_a_span_records_its_duration_and_does_not_suppress_the_error(sink: Sink) -> None:
    with pytest.raises(ValueError):
        with telemetry.Span("pipeline", task_id="t1", provider="toolbox"):
            raise ValueError("extraction failed")

    record = _only(sink.records(), "stage")[0]
    assert record["stage"] == "pipeline"
    assert record["outcome"] == "error"
    assert record["task_id"] == "t1"
    assert record["provider"] == "toolbox"
    assert isinstance(record["duration_ms"], float)


def test_a_cancelled_span_is_recorded_as_cancelled(sink: Sink) -> None:
    with pytest.raises(asyncio.CancelledError):
        with telemetry.Span("export", format="docx"):
            raise asyncio.CancelledError

    assert _only(sink.records(), "stage")[0]["outcome"] == "cancelled"


def test_a_span_records_once_and_keeps_the_fields_annotated_after_it_started(sink: Sink) -> None:
    span = telemetry.Span("pipeline", task_id="t1")
    time.sleep(0.001)
    first = span.finish(page_count=3)
    second = span.finish()

    stages = _only(sink.records(), "stage")
    assert len(stages) == 1
    assert stages[0]["page_count"] == 3
    assert stages[0]["outcome"] == "ok"
    assert first >= 1.0
    assert second == first


@pytest.mark.asyncio
async def test_a_cache_lookup_records_the_layer_the_outcome_and_its_time(
    sink: Sink, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    document = tmp_path / "source.pdf"
    document.write_bytes(b"%PDF-1.4 content")

    assert await cache.get_cached(document, "variant") is None
    await cache.set_cache(document, {"payload": "answer"}, "variant")
    assert await cache.get_cached(document, "variant") == {"payload": "answer"}

    lookups = [record for record in _only(sink.records(), "cache") if record["phase"] == "lookup"]
    stores = [record for record in _only(sink.records(), "cache") if record["phase"] == "store"]
    assert [record["outcome"] for record in lookups] == ["miss", "hit"]
    assert [record["cache_hit"] for record in lookups] == [False, True]
    assert {record["layer"] for record in lookups} == {cache.LAYER_PROCESSING}
    assert all(isinstance(record["lookup_ms"], float) for record in lookups)
    assert stores[0]["outcome"] == "stored"
    assert stores[0]["bytes"] > 0
    assert stores[0]["layer"] == cache.LAYER_PROCESSING


@pytest.mark.asyncio
async def test_a_region_lookup_is_recorded_in_its_own_layer(
    sink: Sink, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    region = cache.ContentCache()

    assert await region.get(b"image bytes", "variant", ttl_seconds=60) is None
    await region.put(b"image bytes", "variant", {"answer": "described"})

    layers = {record["layer"] for record in _only(sink.records(), "cache")}
    assert layers == {cache.LAYER_REGION}


@pytest.mark.asyncio
async def test_an_expired_entry_is_recorded_as_expired(
    sink: Sink, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path)
    document = tmp_path / "source.pdf"
    document.write_bytes(b"%PDF-1.4 content")
    await cache.set_cache(document, {"payload": "answer"}, "variant")

    assert await cache.get_cached(document, "variant", ttl=-1) is None

    lookups = [record for record in _only(sink.records(), "cache") if record["phase"] == "lookup"]
    assert lookups[-1]["outcome"] == "expired"
    assert lookups[-1]["cache_hit"] is False


@pytest.mark.asyncio
async def test_a_processed_document_records_every_phase_of_the_job(
    sink: Sink, isolated_runtime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def cached(*args, **kwargs):
        return None

    async def execute(*args, **kwargs):
        return executed_run("Conteudo simples.")

    async def ignore(*args, **kwargs):
        return None

    monkeypatch.setattr(service, "get_cached", cached)
    monkeypatch.setattr(service, "set_cache", ignore)
    monkeypatch.setattr(service, "drop_cache", ignore)
    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute))
    monkeypatch.setattr(service, "_salvar_json_canonico", lambda *a, **k: None)
    monkeypatch.setattr(service, "registrar_conversao", ignore)
    monkeypatch.setattr(service, "finalizar_conversao", ignore)
    source = tmp_path / "document.pdf"
    source.write_bytes(b"%PDF-1.4 content")

    await service.process(
        source, task_id="phases", display_filename="document.pdf", config=core_config()
    )

    stages = {record["stage"]: record for record in _only(sink.records(), "stage")}
    assert set(stages) == {"job", "cache_lookup", "pipeline", "canonical", "cache_store"}
    assert stages["pipeline"]["page_count"] == 1
    assert stages["pipeline"]["bytes"] == source.stat().st_size
    assert stages["pipeline"]["provider"] == core_config().models.ai_client
    assert stages["cache_lookup"]["cache_hit"] is False
    assert stages["job"]["cache_hit"] is False
    assert stages["job"]["page_count"] == 1
    assert all(isinstance(record["duration_ms"], float) for record in stages.values())
    assert {record["task_id"] for record in stages.values()} == {"phases"}


@pytest.mark.asyncio
async def test_a_failed_pipeline_is_recorded_as_an_error_stage(
    sink: Sink, isolated_runtime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def cached(*args, **kwargs):
        return None

    async def execute(*args, **kwargs):
        raise RuntimeError("extraction failed")

    async def ignore(*args, **kwargs):
        return None

    monkeypatch.setattr(service, "get_cached", cached)
    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute))
    monkeypatch.setattr(service, "registrar_conversao", ignore)
    monkeypatch.setattr(service, "finalizar_conversao", ignore)
    source = tmp_path / "document.pdf"
    source.write_bytes(b"%PDF-1.4 content")

    with pytest.raises(RuntimeError):
        await service.process(
            source, task_id="failure", display_filename="document.pdf", config=core_config()
        )

    stages = {record["stage"]: record for record in _only(sink.records(), "stage")}
    assert stages["pipeline"]["outcome"] == "error"
    assert "page_count" not in stages["pipeline"]
    assert stages["job"]["outcome"] == "error"


def _pipeline_under(monkeypatch: pytest.MonkeyPatch, execute) -> None:
    """The service's phases with the extraction replaced by ``execute``."""
    async def cached(*args, **kwargs):
        return None

    async def ignore(*args, **kwargs):
        return None

    monkeypatch.setattr(service, "get_cached", cached)
    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute))
    monkeypatch.setattr(service, "registrar_conversao", ignore)
    monkeypatch.setattr(service, "finalizar_conversao", ignore)


@pytest.mark.asyncio
async def test_a_cancelled_extraction_is_recorded_as_cancelled(
    sink: Sink, isolated_runtime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A user's cancel is not a failure of the phase it interrupts (RV-02)."""

    async def execute(*args, **kwargs):
        raise TaskCancelledError("cancelado pelo usuario")

    _pipeline_under(monkeypatch, execute)
    source = tmp_path / "document.pdf"
    source.write_bytes(b"%PDF-1.4 content")

    with pytest.raises(TaskCancelledError):
        await service.process(
            source, task_id="cancelled", display_filename="document.pdf", config=core_config()
        )

    stages = {record["stage"]: record for record in _only(sink.records(), "stage")}
    assert stages["pipeline"]["outcome"] == "cancelled"
    assert stages["job"]["outcome"] == "cancelled"


@pytest.mark.asyncio
async def test_a_cancel_that_ends_the_extraction_is_recorded_as_cancelled(
    sink: Sink, isolated_runtime, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The cancel arrives mid-extraction: the timeout it produces is not the outcome."""

    async def execute(*args, **kwargs):
        service.state_manager.cancelar("cancelled-inside")
        raise TimeoutError("the extraction thread timed out")

    _pipeline_under(monkeypatch, execute)
    source = tmp_path / "document.pdf"
    source.write_bytes(b"%PDF-1.4 content")

    with pytest.raises(TaskCancelledError):
        await service.process(
            source,
            task_id="cancelled-inside",
            display_filename="document.pdf",
            config=core_config(),
        )

    stages = {record["stage"]: record for record in _only(sink.records(), "stage")}
    assert stages["pipeline"]["outcome"] == "cancelled"
    assert stages["job"]["outcome"] == "cancelled"
