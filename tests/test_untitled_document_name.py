"""A document without a heading is titled by the uploaded name, never the upload's UUID (#333)."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from assembly_support import delivered, executed_run

from tests.core_config_support import core_config, toolbox_config
from tests.test_pending_fixes import isolated_runtime as runtime_fixture

isolated_runtime = runtime_fixture

#: The API stores uploads as ``<uuid4 hex><suffix>``.
STORED = "862b52bffbef42d096e8dc1f8e0142c9.pdf"
UPLOADED = "51-pages.pdf"


TEXT = "Conteudo simples, sem titulo."


def _untitled_payload() -> dict:
    """A cached result whose blocks have no heading, so no title can be inferred."""
    return delivered(executed_run(TEXT)).payload


def _patch_pipeline(monkeypatch, *, cached=None):
    from backend import service

    async def get_cached(*args):
        return cached

    async def execute(*args, **kwargs):
        return executed_run(TEXT)

    async def ignore(*args, **kwargs):
        return None

    monkeypatch.setattr(service, "get_cached", get_cached)
    monkeypatch.setattr(service, "set_cache", ignore)
    monkeypatch.setattr(service, "drop_cache", ignore)
    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute))
    monkeypatch.setattr(service, "_salvar_json_canonico", lambda *a, **k: None)


@pytest.mark.asyncio
@pytest.mark.parametrize("from_cache", [False, True], ids=["processed", "cache-hit"])
async def test_untitled_document_takes_the_uploaded_name(
    isolated_runtime, monkeypatch, tmp_path, from_cache
):
    from backend import service

    source = tmp_path / STORED
    source.write_bytes(b"%PDF")
    _patch_pipeline(monkeypatch, cached=_untitled_payload() if from_cache else None)

    document = await service.process(
        source, task_id=f"untitled-{from_cache}", display_filename=UPLOADED,
        config=core_config(),
    )

    assert document["title"] == "51-pages"
    assert document["source"]["name"] == UPLOADED
    from acessilia_core.export.pandoc_exporter import export_accessible_document

    html = export_accessible_document(
        document, tmp_path / "result.html", format_name="html", toolbox=toolbox_config()
    ).read_text(encoding="utf-8")
    assert "<title>51-pages</title>" in html
    assert '<main aria-label="51-pages"' in html
    assert STORED.removesuffix(".pdf") not in str(document["title"])


@pytest.mark.asyncio
@pytest.mark.parametrize("filename", [
    '../../etc/relat\xf3rio.pdf', '..\\..\\etc\\relat\xf3rio.pdf', 'C:\\fakepath\\relat\xf3rio.pdf',
    '..\\etc/relat\xf3rio.pdf',
])
async def test_a_client_path_in_the_uploaded_name_is_reduced_to_the_name(
    isolated_runtime, monkeypatch, tmp_path, filename
):
    from backend import service

    source = tmp_path / STORED
    source.write_bytes(b"%PDF")
    _patch_pipeline(monkeypatch)

    document = await service.process(
        source, task_id="untitled-path", display_filename=filename,
        config=core_config(),
    )

    assert document["title"] == "relat\u00f3rio"
    assert document["source"]["name"] == "relat\u00f3rio.pdf"


def _deck_run(title: str = STORED.removesuffix(".pdf")):
    """A one-slide deck; the Toolbox titles it by the stored file when its slide has no title."""
    from acessilia_core.pipeline.delivery import ExecutedRun
    from tests.pddl_support import build_element, build_manifest

    deck = build_element(
        "element-slide-deck-title", "title", text=title, metadata={"slide_role": "deck_title"}
    )
    slide = build_element(
        "slide-1", "heading", text="Slide 1 of 1", metadata={"slide_role": "slide_heading"}
    )
    return ExecutedRun(build_manifest([deck, slide], []), {})


@pytest.mark.asyncio
async def test_a_deck_without_a_title_takes_the_uploaded_name(
    isolated_runtime, monkeypatch, tmp_path
):
    """On staging, the page of 006.pdf with the chart was titled "3c89a45f...", on every export."""
    from backend import service

    source = tmp_path / STORED
    source.write_bytes(b"%PDF")
    _patch_pipeline(monkeypatch)
    stored = {}

    async def set_cache(_path, payload, _variant):
        stored.update(payload)

    async def execute(*args, **kwargs):
        return _deck_run()

    monkeypatch.setattr(service, "set_cache", set_cache)
    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute))

    async def process(task_id, name, cached=None):
        async def get_cached(*args):
            return cached

        monkeypatch.setattr(service, "get_cached", get_cached)
        return await service.process(
            source, task_id=task_id, display_filename=name, config=core_config()
        )

    document = await process("deck", UPLOADED)

    assert document["title"] == "51-pages"
    assert STORED.removesuffix(".pdf") not in str(document) + str(stored)

    # The cache is found by the content: another name for it is another title.
    kept = dict(stored)
    monkeypatch.setattr(service, "agente", None)
    assert (await process("deck-same-name", UPLOADED, kept))["title"] == "51-pages"
    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute))
    assert (await process("deck-other-name", "chart.pdf", kept))["title"] == "chart"


@pytest.mark.asyncio
async def test_the_title_of_the_first_slide_is_kept(isolated_runtime, monkeypatch, tmp_path):
    from backend import service

    source = tmp_path / STORED
    source.write_bytes(b"%PDF")
    _patch_pipeline(monkeypatch)

    async def execute(*args, **kwargs):
        return _deck_run("Metals")

    monkeypatch.setattr(service, "agente", SimpleNamespace(execute=execute))

    document = await service.process(
        source, task_id="titled-deck", display_filename=UPLOADED, config=core_config()
    )

    assert document["title"] == "Metals"


@pytest.mark.asyncio
async def test_without_an_uploaded_name_the_file_name_is_still_the_fallback(
    isolated_runtime, monkeypatch, tmp_path
):
    """Callers that process a file of their own (CLI, tests) keep the old fallback."""
    from backend import service

    source = tmp_path / "relatorio-local.pdf"
    source.write_bytes(b"%PDF")
    _patch_pipeline(monkeypatch)

    document = await service.process(source, task_id="untitled-local", config=core_config())

    assert document["title"] == "relatorio-local"


@pytest.mark.asyncio
async def test_the_worker_passes_the_uploaded_name_to_the_pipeline(
    isolated_runtime, tmp_path, monkeypatch
):
    from backend.api.worker import ApiJob, JobExecutor
    from backend.config.settings import settings

    task_id = "untitled-worker"
    _, manager = isolated_runtime
    stored = tmp_path / STORED
    stored.write_bytes(b"%PDF")
    seen: dict = {}

    async def fake_process(*args, **kwargs):
        seen.update(kwargs)
        if manager.obter(task_id) is None:
            manager.criar_tarefa(stored, task_id=task_id)
        return delivered(executed_run(TEXT)).document

    monkeypatch.setattr("backend.service.process", fake_process)

    monkeypatch.setattr(settings, "toolbox_docx_enabled", False)
    monkeypatch.setattr(settings, "toolbox_pdf_ua_enabled", False)
    executor = JobExecutor()
    try:
        outcome = await executor.run(
            ApiJob(
                task_id=task_id,
                file_path=stored,
                filename=UPLOADED,
                output_dir=tmp_path / "output" / task_id,
            )
        )
        assert outcome == "done"
        assert seen["display_filename"] == UPLOADED
        assert manager.obter(task_id)["status"] == "done"
    finally:
        executor._executor.shutdown(wait=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('filename', [
    '../../etc/relat\xf3rio.pdf', '..\\..\\etc\\relat\xf3rio.pdf', 'C:\\fakepath\\relat\xf3rio.pdf',
])
async def test_api_keeps_only_the_uploaded_basename(isolated_runtime, filename):
    import httpx

    from backend.api.app import create_app
    from backend.services.job_store import load_record

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(create_app()), base_url='http://test'
    ) as client:
        response = await client.post('/api/v1/jobs', files={
            'document_file': (filename, b'%PDF', 'application/pdf'),
        })
    assert response.status_code == 202
    record = load_record(response.json()['task_id'])
    assert record['request']['filename'] == 'relat\xf3rio.pdf'
    stored_name = Path(record['request']['file_path']).name
    assert stored_name != record['request']['filename']
    assert stored_name.endswith('.pdf')


@pytest.mark.asyncio
@pytest.mark.parametrize("from_cache", [False, True], ids=["processed", "cache-hit"])
async def test_the_canonical_build_takes_the_job_toolbox_config(
    isolated_runtime, monkeypatch, tmp_path, from_cache
):
    """ADR-0016 step 3: the formulas are enriched on the job's Toolbox, on both paths."""
    from backend import service

    source = tmp_path / STORED
    source.write_bytes(b"%PDF")
    _patch_pipeline(monkeypatch, cached=_untitled_payload() if from_cache else None)
    name = "deliver_cached" if from_cache else "deliver_run"
    deliver = getattr(service, name)
    toolboxes = []

    def recording(*args, toolbox, **kwargs):
        toolboxes.append(toolbox)
        return deliver(*args, toolbox=toolbox, **kwargs)

    monkeypatch.setattr(service, name, recording)
    job_config = core_config(toolbox={"retries": 7})

    await service.process(
        source, task_id=f"toolbox-{from_cache}", display_filename=UPLOADED, config=job_config,
    )

    assert toolboxes == [job_config.toolbox] and toolboxes[0] is job_config.toolbox


@pytest.mark.asyncio
async def test_the_processing_cache_is_keyed_by_the_job_config(isolated_runtime, monkeypatch, tmp_path):
    """#544: the key a job reads and writes describes its config, not the settings."""
    from backend import service

    source = tmp_path / STORED
    source.write_bytes(b"%PDF")
    _patch_pipeline(monkeypatch)
    keys = []

    async def get_cached(_path, extra):
        keys.append(extra)
        return None

    monkeypatch.setattr(service, "get_cached", get_cached)
    job_config = core_config(fusion={"secondary_provider": "only-in-the-job-config"})

    await service.process(source, task_id="cache-key", config=job_config)

    assert keys == [service._cache_version(job_config, "normal", None, False)]
    assert keys[0] != service._cache_version(core_config(), "normal", None, False)
