"""Structure extraction that re-sends the source when the artifact is gone (#902)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.logger import logger
from acessilia_sdk.toolbox import ToolboxArtifactNotFound
from acessilia_sdk.toolbox.clients import ToolboxStructureClient


async def extract_structure(
    client: ToolboxStructureClient,
    source_path: Path,
    *,
    artifact_id: str | None,
    provider: str,
    toolbox_config: ToolboxConfig,
    artifact_fallbacks: list[str] | None,
) -> dict[str, Any]:
    """Extract through ``client``, re-sending the source if the artifact is gone.

    The artifact wins over the source on the wire, so a stored artifact is
    still the input of the first attempt. If the Toolbox answers
    ``ToolboxArtifactNotFound`` (expired, or stored by another deployment), the
    source is sent without the id and ``provider`` is recorded in
    ``artifact_fallbacks``, like the SDK's dual fusion (#902). The verified
    pilot forbids direct file submission, so there the error propagates. The
    provider is recorded before the second send, so the entry means the
    fallback was attempted, not that it succeeded.
    """
    try:
        return await client.extract_structure(
            file_path=None if artifact_id else source_path,
            artifact_id=artifact_id,
            language="pt-BR",
            use_remote_cache=toolbox_config.use_remote_cache,
        )
    except ToolboxArtifactNotFound:
        if artifact_id is None or toolbox_config.verify_authority:
            raise
    logger.warning(
        "Toolbox: artifact {} not found for {}; sending the source file",
        artifact_id,
        provider,
    )
    if artifact_fallbacks is not None:
        artifact_fallbacks.append(provider)
    return await client.extract_structure(
        file_path=source_path,
        language="pt-BR",
        use_remote_cache=toolbox_config.use_remote_cache,
    )
