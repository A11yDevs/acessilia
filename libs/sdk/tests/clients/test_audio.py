"""ToolboxAudioClient: execution, artifact download and hash check."""
from __future__ import annotations

import hashlib

import httpx
import pytest

from acessilia_sdk.toolbox import ToolboxContractViolation, ToolboxProviderUnavailable
from acessilia_sdk.toolbox.clients.audio import ToolboxAudioClient

BASE_URL = "http://localhost:8002"
EXECUTE_URL = f"{BASE_URL}/v1/capabilities/audio.synthesize:execute"
MP3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 4
MP3_ID = "sha256:" + hashlib.sha256(MP3).hexdigest()


def envelope(artifact_id: str = MP3_ID, **document_overrides) -> dict:
    document = {
        "artifact_id": artifact_id,
        "media_type": "audio/mpeg",
        "size_bytes": len(MP3),
        "voice": "pt-BR-FranciscaNeural",
        "language": "pt-BR",
        "chunk_count": 1,
        "toolchain": {"provider": "edge-tts", "edge_tts": "7.3.1"},
        **document_overrides,
    }
    return {
        "status": "succeeded",
        "capability": "audio.synthesize@1",
        "provider": "edge-tts",
        "document": document,
        "artifacts": [{"artifact_id": artifact_id, "media_type": "audio/mpeg", "size": len(MP3)}],
        "provenance": {"cache_hit": True, "duration_ms": 12},
    }


@pytest.fixture
def client() -> ToolboxAudioClient:
    return ToolboxAudioClient(base_url=BASE_URL, provider="edge-tts", timeout_seconds=30)


@pytest.mark.asyncio
async def test_synthesize_sends_the_text_and_downloads_the_stored_mp3(respx_mock, client, tmp_path):
    execute = respx_mock.post(EXECUTE_URL).mock(return_value=httpx.Response(200, json=envelope()))
    download = respx_mock.get(f"{BASE_URL}/v1/artifacts/{MP3_ID}").mock(
        return_value=httpx.Response(200, content=MP3)
    )
    output = tmp_path / "doc.mp3"

    result = await client.synthesize("Hello, world.", output, voice="pt-BR-AntonioNeural")

    assert output.read_bytes() == MP3
    assert result["document"]["artifact_id"] == MP3_ID
    assert result["provenance"]["cache_hit"] is True
    assert execute.called and download.called
    body = execute.calls.last.request.content
    assert b"text/plain" in body
    assert b'filename="document.txt"' in body
    assert "Hello, world.".encode() in body
    assert b'{"voice": "pt-BR-AntonioNeural", "language": "pt-BR"}' in body
    assert b"edge-tts" in body
    assert not list(tmp_path.glob(".*.part"))


@pytest.mark.asyncio
async def test_synthesize_without_a_voice_names_none(respx_mock, client, tmp_path):
    """The provider's default voice applies."""
    execute = respx_mock.post(EXECUTE_URL).mock(return_value=httpx.Response(200, json=envelope()))
    respx_mock.get(f"{BASE_URL}/v1/artifacts/{MP3_ID}").mock(
        return_value=httpx.Response(200, content=MP3)
    )

    await client.synthesize("Hello.", tmp_path / "doc.mp3")

    assert b'{"language": "pt-BR"}' in execute.calls.last.request.content


@pytest.mark.asyncio
async def test_synthesize_forwards_the_language_and_remote_cache_setting(
    respx_mock, client, tmp_path
):
    execute = respx_mock.post(EXECUTE_URL).mock(return_value=httpx.Response(200, json=envelope()))
    respx_mock.get(f"{BASE_URL}/v1/artifacts/{MP3_ID}").mock(
        return_value=httpx.Response(200, content=MP3)
    )

    await client.synthesize(
        "Hello.", tmp_path / "doc.mp3", voice="en-US-AriaNeural", language="en-US",
        use_remote_cache=False,
    )

    body = execute.calls.last.request.content
    assert b'"language": "en-US"' in body
    assert b'name="no_cache"' in body


@pytest.mark.asyncio
async def test_synthesize_rejects_a_download_whose_hash_does_not_match(
    respx_mock, client, tmp_path
):
    respx_mock.post(EXECUTE_URL).mock(return_value=httpx.Response(200, json=envelope()))
    respx_mock.get(f"{BASE_URL}/v1/artifacts/{MP3_ID}").mock(
        return_value=httpx.Response(200, content=MP3[:-3])
    )
    output = tmp_path / "doc.mp3"

    with pytest.raises(ToolboxContractViolation, match="does not match"):
        await client.synthesize("Hello.", output, voice="pt-BR-FranciscaNeural")
    assert not output.exists()


@pytest.mark.asyncio
async def test_synthesize_requires_the_audio_artifact_id(respx_mock, client, tmp_path):
    respx_mock.post(EXECUTE_URL).mock(
        return_value=httpx.Response(200, json=envelope(artifact_id=""))
    )
    with pytest.raises(ToolboxContractViolation, match="artifact_id"):
        await client.synthesize("Hello.", tmp_path / "doc.mp3", voice="pt-BR-FranciscaNeural")


@pytest.mark.asyncio
async def test_synthesize_rejects_a_non_mp3_result(respx_mock, client, tmp_path):
    respx_mock.post(EXECUTE_URL).mock(
        return_value=httpx.Response(200, json=envelope(media_type="audio/wav"))
    )
    with pytest.raises(ToolboxContractViolation, match="expected MP3"):
        await client.synthesize("Hello.", tmp_path / "doc.mp3", voice="pt-BR-FranciscaNeural")


@pytest.mark.asyncio
async def test_unavailable_synthesizer_maps_to_provider_unavailable(
    respx_mock, client, tmp_path
):
    respx_mock.post(EXECUTE_URL).mock(
        return_value=httpx.Response(503, json={"detail": "edge-tts is not reachable"})
    )
    with pytest.raises(ToolboxProviderUnavailable):
        await client.synthesize("Hello.", tmp_path / "doc.mp3", voice="pt-BR-FranciscaNeural")


@pytest.mark.asyncio
async def test_synthesize_rejects_a_malformed_artifact_id_before_downloading(
    respx_mock, client, tmp_path
):
    respx_mock.post(EXECUTE_URL).mock(
        return_value=httpx.Response(200, json=envelope(artifact_id="../../admin"))
    )
    with pytest.raises(ToolboxContractViolation, match="Malformed Toolbox artifact_id"):
        await client.synthesize("Hello.", tmp_path / "doc.mp3", voice="pt-BR-FranciscaNeural")
    assert len(respx_mock.calls) == 1, "nothing is fetched for a malformed id"
