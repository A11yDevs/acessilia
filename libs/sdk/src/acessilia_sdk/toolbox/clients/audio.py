"""Client for ``audio.synthesize``: text spoken by the Toolbox as an MP3 file.

The Toolbox synthesizes the audio with the provider of the deployment and stores
it as a content-addressed artifact; the response carries the ``audio-export@1``
metadata, never the bytes. The MP3 is downloaded and verified from the endpoint
that served the call, like the other by-reference exports.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.artifacts import ArtifactRef, download_artifact
from acessilia_sdk.toolbox.client import ToolboxCapabilityClient
from acessilia_sdk.toolbox.errors import ToolboxContractViolation

CAPABILITY = "audio.synthesize"
AUDIO_MEDIA_TYPE = "audio/mpeg"
#: The upload filename is part of the Toolbox cache key: the same text, spoken
#: by different jobs, reuses the stored audio with a fixed name.
UPLOAD_FILENAME = "document.txt"
#: Language the audio description is spoken in.
AUDIO_LANGUAGE = "pt-BR"


class ToolboxAudioClient(ToolboxCapabilityClient):
    """Spoken audio of a document through ``audio.synthesize@1``."""

    provider_key = "toolbox_audio_provider"
    timeout_key = "toolbox_audio_timeout_seconds"
    capability = CAPABILITY
    media_type = AUDIO_MEDIA_TYPE

    async def synthesize(
        self,
        text: str,
        output_path: Path,
        *,
        voice: str | None = None,
        language: str = AUDIO_LANGUAGE,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """Synthesize ``text`` and write the verified MP3 to ``output_path``.

        ``voice`` is a voice of the chosen provider; without one, the Toolbox
        uses that provider's default. ``language`` is its BCP 47 tag. Returns
        the response envelope; its ``document`` carries the artifact id, media
        type, size and toolchain, and its ``provenance`` reports the cache hit
        and duration.
        """
        capability = self.capability
        parameters = {"voice": voice} if voice else {}
        http, result = await self._execute_on(
            capability,
            upload=(UPLOAD_FILENAME, text.encode("utf-8"), "text/plain"),
            parameters={**parameters, "language": language},
            no_cache=use_remote_cache is False,
        )
        document = result.get("document")
        if not isinstance(document, dict):
            raise ToolboxContractViolation(f"{capability} response has no 'document' field")
        artifact_id = document.get("artifact_id")
        if not isinstance(artifact_id, str) or not artifact_id:
            raise ToolboxContractViolation(
                f"{capability} response has no audio artifact_id"
            )
        if document.get("media_type") != self.media_type:
            raise ToolboxContractViolation(
                f"{capability} returned {document.get('media_type')!r}, expected MP3"
            )
        await download_artifact(http, ArtifactRef.parse(artifact_id), output_path)
        return result


__all__ = [
    "AUDIO_LANGUAGE",
    "AUDIO_MEDIA_TYPE",
    "CAPABILITY",
    "UPLOAD_FILENAME",
    "ToolboxAudioClient",
]
