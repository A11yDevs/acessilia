"""The structural extraction and arrangement of one document, with its job-level failure."""

from __future__ import annotations

from pathlib import Path

from acessilia_core.agents.informational_structural import InformationalStructuralAgent
from acessilia_core.blocking import run_blocking
from acessilia_core.config import CoreConfig
from acessilia_core.i18n import t
from acessilia_core.i18n.stage_messages import STAGE_STRUCTURAL_EXTRACTION_FAILED
from acessilia_core.logger import logger
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.ports import RemoteOperations
from acessilia_sdk.toolbox import ToolboxError


class StructuralExtractionError(RuntimeError):
    """The Toolbox could not extract the document structure (job-level failure)."""


async def extract_structure(
    agent: InformationalStructuralAgent,
    source_path: Path,
    *,
    presentation: bool,
    config: CoreConfig,
    operations: RemoteOperations | None,
) -> ProcessingManifest:
    """The document's manifest from the extraction and its arrangement.

    A Toolbox failure becomes a ``StructuralExtractionError`` whose message
    names only the capability and the kind of failure.
    """
    try:
        return await run_blocking(
            agent.process, source_path, language="pt-BR",
            presentation=presentation, document=config.document, fusion=config.fusion,
            toolbox=config.toolbox, paths=config.paths, operations=operations,
        )
    except ToolboxError as exc:
        # The SDK already retried and failed over; there is no local
        # extractor to fall back on (docs/adr/0003), so the job fails here.
        # The message reaches the end user, so it names the capability and
        # the kind of failure only; the full cause, which carries internal
        # Toolbox endpoints, goes to the log and stays chained.
        logger.error("Structural extraction failed on the Toolbox: {}", exc)
        raise StructuralExtractionError(
            t(STAGE_STRUCTURAL_EXTRACTION_FAILED).format(
                capability=exc.capability or "document.structure.extract", error=type(exc).__name__
            )
        ) from exc


__all__ = ["StructuralExtractionError", "extract_structure"]
