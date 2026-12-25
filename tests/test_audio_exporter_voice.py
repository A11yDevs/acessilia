"""Voice selection and Toolbox delegation for the MP3 export."""
from __future__ import annotations

import dataclasses
import inspect
from pathlib import Path

import pytest

from acessilia_core.export.exporters import audio_exporter
from backend.config import settings as settings_module
from tests.core_config_support import toolbox_config

MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00"
TEXT = "Hello."


class _FakeAudioClient:
    calls: list[dict] = []
    closed = False

    def __init__(self) -> None:
        self.calls = []
        self.closed = False

    async def synthesize(self, text: str, output_path: Path, **kwargs) -> dict:
        self.calls.append({"text": text, **kwargs})
        output_path.write_bytes(MP3)
        return {"document": {"artifact_id": "sha256:" + "0" * 64}}

    async def close(self) -> None:
        self.closed = True


@pytest.fixture
def fake_client(monkeypatch):
    client = _FakeAudioClient()
    monkeypatch.setattr(
        audio_exporter, "make_toolbox_client", lambda cls, toolbox, **kw: client
    )
    return client


def test_no_voice_is_named_by_default(monkeypatch):
    """A voice exists in one provider only: the Toolbox uses the provider's default."""
    monkeypatch.delenv("TTS_VOICE", raising=False)
    field = settings_module.Settings.__dataclass_fields__["tts_voice"]
    assert field.default is dataclasses.MISSING
    assert field.default_factory() == ""


@pytest.mark.asyncio
async def test_export_delegates_to_the_toolbox_with_the_given_voice(fake_client, tmp_path):
    """The voice is the run's ``ExportConfig.tts_voice``, passed by the caller."""
    progress: list[int] = []

    async def report(value: int) -> None:
        progress.append(value)

    output = await audio_exporter.export_mp3(
        TEXT,
        tmp_path / "out.mp3",
        "pt-BR-AntonioNeural",
        progress_callback=report,
        toolbox=toolbox_config(),
    )

    assert output == tmp_path / "out.mp3"
    assert output.read_bytes() == MP3
    (call,) = fake_client.calls
    assert call["voice"] == "pt-BR-AntonioNeural"
    # The language (pt-BR) is the client's default, checked with the real
    # client in tests/test_audio_export.py.
    assert call["text"] == TEXT
    assert fake_client.closed
    assert progress == [100]


@pytest.mark.asyncio
async def test_an_empty_voice_leaves_the_choice_to_the_provider(
    fake_client, tmp_path, monkeypatch
):
    recorded = []
    real = audio_exporter.delivery_call

    def record(*args, **kwargs):
        recorded.append(kwargs["options"])
        return real(*args, **kwargs)

    monkeypatch.setattr(audio_exporter, "delivery_call", record)
    await audio_exporter.export_mp3(TEXT, tmp_path / "out.mp3", "", toolbox=toolbox_config())

    (call,) = fake_client.calls
    assert call["voice"] is None
    # The operation records what is sent, and no voice is.
    assert recorded == [{}]


def test_the_voice_is_required():
    """No default: the caller passes the run's voice (``ExportConfig.tts_voice``)."""
    voice = inspect.signature(audio_exporter.export_mp3).parameters["voice"]

    assert voice.default is inspect.Parameter.empty


def test_the_toolbox_configuration_is_required():
    """There is no local executor and no fallback: the run's Toolbox is mandatory."""
    toolbox = inspect.signature(audio_exporter.export_mp3).parameters["toolbox"]

    assert toolbox.kind is inspect.Parameter.KEYWORD_ONLY
    assert toolbox.default is inspect.Parameter.empty
