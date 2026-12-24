from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from tests.core_config_support import core_config


def test_document_cache_key_changes_with_each_processing_option(monkeypatch):
    from backend import service

    monkeypatch.setattr(service.settings, "ai_client", "fake")
    monkeypatch.setattr(service.settings, "pipeline_engine", "pddl")

    config = core_config(models={"ai_client": "fake"})
    base = service._cache_version(config, "normal", None, False)

    assert base.startswith("fake-pddl-v16_")
    assert service._cache_version(config, "detailed", None, False) != base
    assert service._cache_version(config, "normal", "Describe charts", False) != base
    assert service._cache_version(config, "normal", None, True) != base
    assert service._cache_version(config, "normal", None, False) == base


def test_cached_payload_rebuilds_current_submission_metadata(monkeypatch, tmp_path):
    from backend import service

    first = tmp_path / "first.png"
    second = tmp_path / "second.png"
    first.write_bytes(b"same image")
    second.write_bytes(b"same image")
    cache: dict[tuple[bytes, str], object] = {}

    async def get_from_memory(path: Path, extra: str):
        return cache.get((path.read_bytes(), extra))

    async def set_in_memory(path: Path, payload, extra: str):
        cache[(path.read_bytes(), extra)] = payload

    class Agent:
        calls = 0

        async def execute(self, file_path, *_args, **_kwargs):
            self.calls += 1
            return {
                "text": "Accessible content",
                "pages": [
                    {
                        "page_number": 1,
                        "text": "Accessible content",
                        "blocks": [],
                    }
                ],
                "page_count": 1,
                "mode": "normal",
                "source_path": str(file_path),
                "canonical_metadata": {"preserved": True},
                "technical_warnings": ["warning"],
            }

    agent = Agent()
    monkeypatch.setattr(service, "agente", agent)
    monkeypatch.setattr(service, "get_cached", get_from_memory)
    monkeypatch.setattr(service, "set_cache", set_in_memory)
    monkeypatch.setattr(service, "registrar_conversao", _async_noop)
    monkeypatch.setattr(service, "_salvar_json_canonico", lambda *_args: None)
    monkeypatch.setattr(service.state_manager, "criar_tarefa", lambda *_args, **_kwargs: "task")
    monkeypatch.setattr(service.state_manager, "atualizar", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        service.state_manager, "verificar_cancelamento", lambda *_args: None
    )

    async def process_both():
        from acessilia_core.ports import RunOutcome

        first_outcome, second_outcome = RunOutcome(), RunOutcome()
        first_result = await service.process(
            first, task_id="first-task", config=core_config(), outcome=first_outcome
        )
        second_result = await service.process(
            second, task_id="second-task", config=core_config(), outcome=second_outcome
        )
        return first_result, second_result, first_outcome, second_outcome

    first_result, second_result, first_outcome, second_outcome = asyncio.run(process_both())

    assert first_outcome.result_origin == "produced"
    assert second_outcome.result_origin == "cache"
    assert second_outcome.reused_phases == []
    assert agent.calls == 1
    assert first_result["source"]["name"] == "first.png"
    assert second_result["source"]["name"] == "second.png"
    # Neither the produced document nor the one served from the cache tells
    # where the service kept the file.
    for result in (first_result, second_result):
        assert result["source"]["type"] == "png"
        assert "path" not in result["source"]
        assert str(tmp_path) not in json.dumps(result)
    assert second_result["metadata"]["preserved"] is True
    assert second_result["technical_warnings"] == ["warning"]
    assert first_result["id"] != second_result["id"]


def test_a_resumed_run_records_the_resumed_origin_and_phases(monkeypatch, tmp_path):
    from acessilia_core.ports import RunOutcome
    from backend import service

    document = tmp_path / "resumed.png"
    document.write_bytes(b"resumed image")

    class Agent:
        async def execute(self, file_path, *_args, **kwargs):
            kwargs["ports"].outcome.mark_reused("manifest")
            return {
                "text": "Accessible content",
                "pages": [
                    {
                        "page_number": 1,
                        "text": "Accessible content",
                        "blocks": [],
                    }
                ],
                "page_count": 1,
                "mode": "normal",
                "source_path": str(file_path),
            }

    async def no_cache(*_args, **_kwargs):
        return None

    async def noop(*_args, **_kwargs):
        return None

    monkeypatch.setattr(service, "agente", Agent())
    monkeypatch.setattr(service, "get_cached", no_cache)
    monkeypatch.setattr(service, "set_cache", noop)
    monkeypatch.setattr(service, "registrar_conversao", noop)
    monkeypatch.setattr(service, "_salvar_json_canonico", lambda *_args: None)
    monkeypatch.setattr(service.state_manager, "criar_tarefa", lambda *_args, **_kwargs: "task")
    monkeypatch.setattr(service.state_manager, "atualizar", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        service.state_manager, "verificar_cancelamento", lambda *_args: None
    )
    outcome = RunOutcome()

    asyncio.run(
        service.process(
            document,
            task_id="resumed-task",
            resumed=True,
            config=core_config(),
            outcome=outcome,
        )
    )

    assert outcome.result_origin == "resumed"
    assert outcome.reused_phases == ["manifest"]


def test_a_cache_reconstruction_failure_leaves_the_origin_unknown(
    monkeypatch, tmp_path
):
    from acessilia_core.ports import RunOutcome
    from backend import service

    document = tmp_path / "cache-failure.png"
    document.write_bytes(b"cached image")

    async def cached(*_args, **_kwargs):
        return {"canonical_metadata": {}}

    async def noop(*_args, **_kwargs):
        return None

    def broken(*_args, **_kwargs):
        raise RuntimeError("canonical build failed")

    monkeypatch.setattr(service, "get_cached", cached)
    monkeypatch.setattr(service, "registrar_conversao", noop)
    monkeypatch.setattr(service, "finalizar_conversao", noop)
    monkeypatch.setattr(service, "build_canonical_document", broken)
    monkeypatch.setattr(service.state_manager, "criar_tarefa", lambda *_args, **_kwargs: "task")
    monkeypatch.setattr(service.state_manager, "atualizar", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(service.state_manager, "verificar_cancelamento", lambda *_args: None)
    monkeypatch.setattr(service.state_manager, "errar", lambda *_args, **_kwargs: "error")
    outcome = RunOutcome()

    with pytest.raises(RuntimeError):
        asyncio.run(
            service.process(
                document,
                task_id="cache-failure",
                config=core_config(),
                outcome=outcome,
            )
        )

    assert outcome.result_origin == "unknown"
    assert outcome.reused_phases == []


def test_cache_key_sha256_full_hash_and_file_size(tmp_path):
    from backend.services.cache import _cache_key

    file_a = tmp_path / "a.txt"
    file_b = tmp_path / "b.txt"
    file_c = tmp_path / "c.txt"

    file_a.write_bytes(b"content one")
    file_b.write_bytes(b"content two")
    file_c.write_bytes(b"content one plus more data")

    key_a = _cache_key(file_a, "opt")
    key_b = _cache_key(file_b, "opt")
    key_c = _cache_key(file_c, "opt")

    assert key_a != key_b
    assert key_a != key_c
    assert len(key_a.split("_")[0]) == 64
    assert len(key_b.split("_")[0]) == 64


async def _async_noop(*_args, **_kwargs):
    return None


@pytest.mark.parametrize(
    "name",
    [
        "pdf_split_dpi", "pddl_max_replans", "pddl_max_discovery_replans",
        "slide_fold_figure_labels", "table_visual_review",
    ],
)
def test_output_affecting_settings_invalidate_processing_cache(monkeypatch, name):
    from acessilia_core.cache_keys import options_cache_key
    from backend.config.settings import settings
    from backend.services.cache import processing_cache_configuration
    before = options_cache_key("document", configuration=processing_cache_configuration(core_config()))
    value = getattr(settings, name)
    monkeypatch.setattr(settings, name, not value if isinstance(value, bool) else value + 1)
    assert options_cache_key("document", configuration=processing_cache_configuration(core_config())) != before


def test_the_default_discovery_bound_leaves_the_cache_key_alone(monkeypatch):
    """At its default the bound stays out of the key, so the documents cached
    before the setting existed are still found (#832)."""
    from acessilia_core.pipeline.orchestrator import DEFAULT_MAX_DISCOVERY_REPLANS
    from backend.config.settings import settings
    from backend.services.cache import processing_cache_configuration

    monkeypatch.setattr(settings, "pddl_max_discovery_replans", DEFAULT_MAX_DISCOVERY_REPLANS)
    assert "pddl_max_discovery_replans" not in processing_cache_configuration(core_config())


def test_toolbox_endpoints_invalidate_processing_cache(monkeypatch):
    from acessilia_core.cache_keys import options_cache_key
    from backend.config.settings import settings
    from backend.services.cache import processing_cache_configuration
    before = options_cache_key("document", configuration=processing_cache_configuration(core_config()))
    monkeypatch.setattr(settings, "toolbox_base_urls", "http://a.test,http://b.test")
    assert options_cache_key("document", configuration=processing_cache_configuration(core_config())) != before


def test_inline_math_detection_invalidates_processing_cache(monkeypatch):
    """Turning the detection off must not serve a result that has its $…$ (#265)."""
    from acessilia_core.cache_keys import options_cache_key
    from backend.config.settings import settings
    from backend.services.cache import processing_cache_configuration

    monkeypatch.setattr(settings, "inline_math_detection", "fonts")
    before = options_cache_key("document", configuration=processing_cache_configuration(core_config()))
    monkeypatch.setattr(settings, "inline_math_detection", "off")
    assert options_cache_key("document", configuration=processing_cache_configuration(core_config())) != before
