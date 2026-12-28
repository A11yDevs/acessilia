"""From a finished run, or a cached one, to the document the service delivers.

This is a phase of its own, after the plan and before the exports. Its input
is complete and checkpointed, and every call it makes is idempotent, so a job
that stops here starts it again (ADR-0020). It reopens no obligation and
changes nothing the plan accepted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from acessilia_core.config import ToolboxConfig
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.assembly import (
    AssembledDocument,
    DocumentOptions,
    assemble_manifest,
    assemble_pages,
    assemble_text,
)
from acessilia_core.pipeline.assembly_messages import WARNING_NO_TEXT_IN_DOCUMENT
from acessilia_core.pipeline.assembly_wire import project_pages
from acessilia_core.pipeline.canonical_builder import ToolboxMathEnricher
from acessilia_core.pipeline.payload import with_assembled_pages
from acessilia_core.pipeline.validators import reading_warnings


class EmptyDocumentError(RuntimeError):
    """The assembled pages carry no text at all."""


@dataclass(frozen=True)
class ExecutedRun:
    """A finished plan: the final manifest and what the run says of itself."""

    manifest: ProcessingManifest
    #: ``pipeline.payload.build_run_payload``.
    payload: dict[str, Any]


@dataclass(frozen=True)
class Delivery:
    """The canonical document and the payload the processing cache keeps."""

    document: dict[str, Any]
    payload: dict[str, Any]


def deliver_run(
    run: ExecutedRun,
    options: DocumentOptions,
    *,
    source_path: str,
    toolbox: ToolboxConfig,
    check_cancelled: Callable[[], None] | None = None,
) -> Delivery:
    """Assemble the document of ``run``.

    Raises:
        EmptyDocumentError: When the pages have no text to deliver.
        acessilia_core.pipeline.assembly_wire.AssemblyRequestError: When an element cannot be sent as it is.
        acessilia_sdk.toolbox.errors.ToolboxError: When the Toolbox cannot assemble the document or its answer is refused.
    """
    converter = ToolboxMathEnricher(toolbox)
    assembled = assemble_manifest(
        run.manifest,
        options,
        toolbox=toolbox,
        converter=converter,
        check_cancelled=check_cancelled,
    )
    payload = with_assembled_pages(run.payload, assembled.pages)
    if not payload["text"].strip():
        raise EmptyDocumentError
    return Delivery(_document(assembled, payload, source_path, converter), payload)


def cached_pages_fault(payload: Mapping[str, Any]) -> str | None:
    """Why :func:`deliver_cached` could not send the pages of ``payload``; ``None`` when it can.

    Asked before the entry is used: a document processed again replaces it,
    while a delivery that failed on it would fail until the entry expires.
    """
    try:
        project_pages(payload["pages"], payload["text"])
    except (AttributeError, LookupError, TypeError, ValueError) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def deliver_cached(
    payload: dict[str, Any],
    options: DocumentOptions,
    *,
    source_path: str,
    toolbox: ToolboxConfig,
    check_cancelled: Callable[[], None] | None = None,
) -> Delivery:
    """The document of a payload an earlier run left in the cache."""
    converter = ToolboxMathEnricher(toolbox)
    assembled = assemble_pages(
        payload["pages"],
        payload["text"],
        options,
        toolbox=toolbox,
        converter=converter,
        check_cancelled=check_cancelled,
    )
    return Delivery(_document(assembled, payload, source_path, converter), payload)


def deliver_text(
    text: str,
    options: DocumentOptions,
    *,
    toolbox: ToolboxConfig,
    check_cancelled: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """The canonical document of plain text or Markdown, which no run extracted.

    Raises:
        ValueError: When ``text`` is blank.
        acessilia_sdk.toolbox.errors.ToolboxError: When the Toolbox cannot assemble the document or its answer is refused.
    """
    converter = ToolboxMathEnricher(toolbox)
    assembled = assemble_text(
        text, options, toolbox=toolbox, converter=converter, check_cancelled=check_cancelled
    )
    return _document(assembled, {"page_count": 0}, options.source_name, converter)


def _document(
    assembled: AssembledDocument,
    payload: Mapping[str, Any],
    source_path: str,
    converter: ToolboxMathEnricher,
) -> dict[str, Any]:
    """The assembled document with what the Core knows of the run.

    It carries the source's name and type, never where the file was.
    """
    recorded = payload.get("canonical_metadata")
    metadata = recorded if isinstance(recorded, dict) else {}
    warnings = payload.get("technical_warnings")
    return {
        **assembled.document,
        "id": f"doc-{uuid4().hex[:12]}",
        "source": {
            **assembled.document["source"],
            "type": Path(source_path).suffix.lstrip(".").lower(),
        },
        "metadata": {
            **metadata,
            "page_count": payload.get("page_count"),
            "mode": payload.get("mode"),
            "pages": assembled.pages,
        },
        "technical_warnings": [
            *(str(item) for item in (warnings if isinstance(warnings, list) else ())),
            *([WARNING_NO_TEXT_IN_DOCUMENT] if assembled.minimal_section else ()),
            *converter.warnings(),
            *reading_warnings({**assembled.document, "metadata": metadata}),
        ],
        "audit": {
            "generated_by": "canonical_builder",
            "input_length": len(payload),
            "block_count": assembled.block_count,
        },
    }


__all__ = [
    "Delivery",
    "EmptyDocumentError",
    "ExecutedRun",
    "cached_pages_fault",
    "deliver_cached",
    "deliver_run",
    "deliver_text",
]
