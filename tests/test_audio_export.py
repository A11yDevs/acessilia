"""MP3 export through the Toolbox (audio.synthesize@1) from the core.

The client itself is tested in ``libs/sdk/tests/clients/test_audio.py``. These
tests cover how the core builds it from the run's ``ToolboxConfig`` and the
exporter, which synthesizes audio only on the Toolbox, with no local fallback
(docs/adr/0003, docs/adr/0006).
"""
from __future__ import annotations

import ast
import hashlib
from pathlib import Path

import httpx
import pytest

from acessilia_core.export.exporters import audio_exporter
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.toolbox import ToolboxProviderUnavailable
from acessilia_sdk.toolbox.clients import ToolboxAudioClient
from acessilia_sdk.toolbox.errors import ToolboxCapabilityError, ToolboxTimeout
from backend.config.settings import settings
from tests.core_config_support import toolbox_config

BASE_URL = "http://localhost:8002"
EXECUTE_URL = f"{BASE_URL}/v1/capabilities/audio.synthesize:execute"
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 4
MP3_ID = "sha256:" + hashlib.sha256(MP3).hexdigest()
TEXT = "Hello, world."


def envelope(artifact_id: str = MP3_ID) -> dict:
    return {
        "status": "succeeded",
        "capability": "audio.synthesize@1",
        "provider": "edge-tts",
        "document": {
            "artifact_id": artifact_id,
            "media_type": "audio/mpeg",
            "size_bytes": len(MP3),
            "voice": "pt-BR-FranciscaNeural",
            "language": "pt-BR",
            "chunk_count": 1,
            "toolchain": {"provider": "edge-tts"},
        },
        "artifacts": [{"artifact_id": artifact_id, "media_type": "audio/mpeg", "size": len(MP3)}],
        "provenance": {"cache_hit": False, "duration_ms": 12},
    }


def test_client_uses_the_audio_timeout_not_the_shared_one(monkeypatch):
    monkeypatch.setattr(settings, "toolbox_timeout_seconds", 3600)
    monkeypatch.setattr(settings, "toolbox_audio_timeout_seconds", 300)
    assert make_toolbox_client(ToolboxAudioClient, toolbox_config()).timeout_seconds == 300
    assert make_toolbox_client(
        ToolboxAudioClient, toolbox_config(), timeout_seconds=30
    ).timeout_seconds == 30


@pytest.mark.respx(base_url=BASE_URL)
@pytest.mark.asyncio
async def test_export_synthesizes_on_the_toolbox_and_downloads_the_mp3(
    respx_mock, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "toolbox_base_url", BASE_URL)
    monkeypatch.setattr(settings, "toolbox_base_urls", "")
    execute = respx_mock.post(EXECUTE_URL).mock(
        return_value=httpx.Response(200, json=envelope())
    )
    respx_mock.get(f"{BASE_URL}/v1/artifacts/{MP3_ID}").mock(
        return_value=httpx.Response(200, content=MP3)
    )
    progress: list[int] = []

    async def report(value: int) -> None:
        progress.append(value)

    output = tmp_path / "doc.mp3"
    result = await audio_exporter.export_mp3(
        TEXT, output, "pt-BR-AntonioNeural",
        progress_callback=report, toolbox=toolbox_config(),
    )

    assert result == output
    assert output.read_bytes() == MP3
    assert progress == [100]
    body = execute.calls.last.request.content
    assert TEXT.encode() in body
    assert b"text/plain" in body
    assert b'{"voice": "pt-BR-AntonioNeural", "language": "pt-BR"}' in body
    assert b"piper-tts" in body
    assert b"edge-tts" not in body


@pytest.mark.respx(base_url=BASE_URL)
@pytest.mark.parametrize("use_remote_cache", [True, False])
@pytest.mark.asyncio
async def test_export_forwards_the_remote_cache_setting(
    respx_mock, monkeypatch, tmp_path, use_remote_cache
):
    monkeypatch.setattr(settings, "toolbox_base_url", BASE_URL)
    monkeypatch.setattr(settings, "toolbox_base_urls", "")
    execute = respx_mock.post(EXECUTE_URL).mock(
        return_value=httpx.Response(200, json=envelope())
    )
    respx_mock.get(f"{BASE_URL}/v1/artifacts/{MP3_ID}").mock(
        return_value=httpx.Response(200, content=MP3)
    )

    await audio_exporter.export_mp3(
        TEXT, tmp_path / "doc.mp3", "pt-BR-AntonioNeural",
        toolbox=toolbox_config(use_remote_cache=use_remote_cache),
    )

    body = execute.calls.last.request.content
    assert (b'name="no_cache"' in body) is (not use_remote_cache)


@pytest.mark.parametrize(
    "error",
    [
        ToolboxProviderUnavailable("edge-tts offline"),
        ToolboxCapabilityError("audio.synthesize failed"),
        ToolboxTimeout("timed out"),
        RuntimeError("event loop is closed"),
    ],
)
@pytest.mark.asyncio
async def test_a_toolbox_failure_propagates_without_a_local_fallback(
    monkeypatch, tmp_path, error
):
    class Client:
        async def synthesize(self, text, path, **kwargs):
            raise error

        async def close(self):
            pass

    monkeypatch.setattr(audio_exporter, "make_toolbox_client", lambda *a, **k: Client())

    with pytest.raises(type(error), match=str(error)):
        await audio_exporter.export_mp3(
            TEXT, tmp_path / "doc.mp3", "pt-BR-FranciscaNeural",
            toolbox=toolbox_config(),
        )


def test_the_core_has_no_local_tts_executor():
    """The in-process edge-tts executor is gone (docs/adr/0003)."""
    tree = ast.parse(Path(audio_exporter.__file__).read_text(encoding="utf-8"))
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    assert not imported & {"edge_tts", "subprocess"}
    assert not hasattr(audio_exporter, "edge_tts")
