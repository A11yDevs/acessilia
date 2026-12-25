"""MP3 audio description of a document through ``audio.synthesize@1``.

The Toolbox synthesizes and stores the audio; the core downloads the verified
MP3 artifact. There is no in-process TTS and no local fallback: when the
capability is unavailable, the export fails explicitly (docs/adr/0003,
docs/adr/0006, acessilia-toolbox#73).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable, Coroutine

from acessilia_core.config import ToolboxConfig
from acessilia_core.export.delivery_operations import delivery_call
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import (
    LOG_AUDIO_EXPORT_ERROR,
    LOG_AUDIO_EXPORT_PROGRESS,
    LOG_AUDIO_EXPORT_START,
    LOG_AUDIO_EXPORTED,
)
from acessilia_core.logger import logger
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.toolbox.clients import ToolboxAudioClient


async def export_mp3(
    text: str,
    output_path: Path,
    voice: str,
    progress_callback: Callable[[int], Coroutine] | None = None,
    *,
    toolbox: ToolboxConfig,
) -> Path:
    """Speak ``text`` into ``output_path`` through the Toolbox.

    Args:
        text (str): Full plain-text content to convert into spoken audio.
        output_path (Path): Destination file path for the MP3 result.
        voice (str): TTS voice name, the run's ``ExportConfig.tts_voice``;
            empty for the default voice of the provider.
        progress_callback (Callable[[int], Coroutine] | None): Optional async
            callback receiving the completion percentage (default None).
        toolbox (ToolboxConfig): The run's Toolbox configuration, which names
            the provider, the export timeout and the remote cache policy.

    Returns:
        Path: The output file path once the MP3 is downloaded and verified.
    """
    logger.debug(t(LOG_AUDIO_EXPORT_START).format(voice=voice, path=output_path))
    client = make_toolbox_client(ToolboxAudioClient, toolbox)
    try:
        with delivery_call(
            client,
            ToolboxAudioClient.capability,
            text.encode("utf-8"),
            toolbox=toolbox,
            options={"voice": voice} if voice else {},
        ):
            result = await client.synthesize(
                text, output_path, voice=voice or None, use_remote_cache=toolbox.use_remote_cache
            )
    except (Exception, asyncio.CancelledError) as e:
        logger.error(t(LOG_AUDIO_EXPORT_ERROR).format(error=e))
        raise
    finally:
        await client.close()

    document = result.get("document")
    chunks = document.get("chunk_count") if isinstance(document, dict) else None
    logger.info(
        t(LOG_AUDIO_EXPORT_PROGRESS).format(
            completed=chunks or 1, total=chunks or 1, percent=100
        )
    )
    if progress_callback:
        await progress_callback(100)
    logger.info(t(LOG_AUDIO_EXPORTED).format(path=output_path))
    return output_path
