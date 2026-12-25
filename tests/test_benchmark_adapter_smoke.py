"""Smoke the pinned external benchmark adapter against this Core checkout."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("engine", ["structure", "pipeline"])
@pytest.mark.external_adapter
def test_external_adapter_uses_current_core_interfaces(tmp_path, engine):
    adapter_path = os.environ.get("ACESSILIA_BENCHMARK_ADAPTER")
    if not adapter_path:
        pytest.skip("set ACESSILIA_BENCHMARK_ADAPTER to run the external adapter smoke test")
    adapter = Path(adapter_path)
    assert adapter.is_file(), f"external benchmark adapter not found: {adapter}"

    core_root = Path(__file__).resolve().parents[1]
    image = tmp_path / "page.png"
    image.write_bytes(b"offline benchmark adapter fixture")
    request = tmp_path / "request.json"
    request.write_text(
        json.dumps({"id": "smoke-page", "images": [str(image)]}), encoding="utf-8"
    )
    output = tmp_path / "prediction.md"

    harness = r"""
import importlib.util
import json
import os
import sys
from pathlib import Path

engine = os.environ["SMOKE_ENGINE"]
if engine == "pipeline":
    os.environ["PIPELINE_ENGINE"] = "pddl"
    os.environ["PDDL_EXECUTE_DRY_RUN"] = "false"

core = Path(os.environ["SMOKE_CORE_ROOT"]).resolve()
sys.path[:0] = [
    str(core),
    str(core / "libs/core/src"),
    str(core / "libs/docstruct/src"),
    str(core / "libs/sdk/src"),
]

calls = []

if engine == "structure":
    import httpx
    import acessilia_sdk.toolbox.client as sdk_client

    os.environ["TOOLBOX_BASE_URL"] = "http://toolbox.smoke"
    os.environ["TOOLBOX_USE_REMOTE_CACHE"] = "false"
    real_async_client = sdk_client.httpx.AsyncClient

    def handle_toolbox_request(request):
        assert request.method == "POST"
        assert request.url.path == (
            "/v1/capabilities/document.structure.extract:execute"
        )
        body = request.read()
        assert b'name="provider"\r\n\r\ndocling\r\n' in body
        assert b'name="no_cache"\r\n\r\ntrue\r\n' in body
        calls.append(("http", request.url.path))
        return httpx.Response(
            200,
            json={
                "status": "succeeded",
                "document": {
                    "elements": [{"type": "paragraph", "text": "Adapter smoke page"}]
                },
                "provenance": {
                    "capability": "document.structure.extract",
                    "capability_version": 1,
                    "provider": "docling",
                    "provider_version": "1.0",
                    "parameters_hash": "sha256:" + "a" * 64,
                    "model_versions": {"layout": "model-v1"},
                    "cache_hit": False,
                    "duration_ms": 1,
                },
            },
        )

    def offline_async_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handle_toolbox_request)
        return real_async_client(*args, **kwargs)

    sdk_client.httpx.AsyncClient = offline_async_client
else:
    import inspect
    import backend.service as core_service
    import pytest
    from acessilia_core.config import CoreConfig

    # The Toolbox assembles the document; the Core suite's stand-in answers.
    sys.path.append(str(core / "libs/core/tests"))
    from assembly_support import executed_run
    from canonical_prepare_support import CanonicalPrepareRecorder

    CanonicalPrepareRecorder().install(pytest.MonkeyPatch())

    assert inspect.signature(core_service.process).parameters["config"].default is None

    class SmokeStateManager:
        def criar_tarefa(self, *_args, **_kwargs):
            return "adapter-smoke-task"

        def obter(self, _task_id):
            return None

        def verificar_cancelamento(self, _task_id):
            return None

        def atualizar(self, _task_id, **_kwargs):
            return None

        def finalizar(self, _task_id, _result):
            return None

    async def no_cached_result(*_args, **_kwargs):
        return None

    async def no_op(*_args, **_kwargs):
        return None

    async def smoke_pipeline(
        file_path, status_callback, mode, custom_prompt, thinking_mode, config,
        task_id, run_outcome, attempt_id=None, commitment_scope=None, resumed=False,
    ):
        assert Path(file_path).is_file()
        assert attempt_id is None
        assert commitment_scope is None and resumed is False
        assert mode == "normal"
        assert isinstance(config, CoreConfig)
        assert task_id == "adapter-smoke-task"
        calls.append(("pipeline", mode))
        return executed_run("Adapter smoke page")

    core_service.state_manager = SmokeStateManager()
    core_service.registrar_conversao = no_op
    core_service.get_cached = no_cached_result
    core_service._execute_pipeline = smoke_pipeline
    core_service._store_processed_result = no_op
    core_service._salvar_json_canonico = lambda *_args, **_kwargs: None
    core_service.finalizar_conversao = no_op

adapter_path = Path(os.environ["ACESSILIA_BENCHMARK_ADAPTER"]).resolve()
spec = importlib.util.spec_from_file_location("external_acessilia_adapter", adapter_path)
adapter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(adapter)

request = Path(os.environ["SMOKE_REQUEST"])
output = Path(os.environ["SMOKE_OUTPUT"])
sys.argv = [
    str(adapter_path), "--repo", str(core), "--request", str(request),
    "--output", str(output), "--engine", engine,
]
if engine == "structure":
    sys.argv += ["--provider", "docling"]
adapter.main()

assert "Adapter smoke page" in output.read_text(encoding="utf-8")
metadata = json.loads(output.with_suffix(".metadata.json").read_text(encoding="utf-8"))
assert metadata["engine"] == engine
if engine == "structure":
    assert metadata["structure_execution"]["provenance"]["provider"] == "docling"
    assert calls == [("http", "/v1/capabilities/document.structure.extract:execute")]
else:
    assert calls == [("pipeline", "normal")]
"""
    env = {
        **os.environ,
        "ACESSILIA_BENCHMARK_ADAPTER": str(adapter.resolve()),
        "SMOKE_CORE_ROOT": str(core_root),
        "SMOKE_REQUEST": str(request),
        "SMOKE_OUTPUT": str(output),
        "SMOKE_ENGINE": engine,
    }
    result = subprocess.run(
        [sys.executable, "-I", "-c", harness],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr or result.stdout
