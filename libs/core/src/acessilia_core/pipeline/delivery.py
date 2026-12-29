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
from acessilia_core.manifest.toolbox_structure_arrange import deck_file_title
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


#: The payload key with the uploaded name a deck took as its title.
_FILE_TITLE = "deck_file_title"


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


def _titled_by_upload(
    manifest: ProcessingManifest, source_path: str, title: str
) -> ProcessingManifest | None:
    """``manifest`` with ``title`` for a deck titled by its stored file; ``None`` for any other.

    A deck whose first slide has no title takes the name of the file, which for
    an upload is a random identifier (#333).
    """
    stored = deck_file_title(Path(source_path))
    found = False
    elements = []
    for element in manifest.elements:
        if element.metadata.get("slide_role") == "deck_title" and element.text == stored:
            element = element.model_copy(update={"text": title})
            found = True
        elements.append(element)
    return manifest.model_copy(update={"elements": elements}) if found else None


def titled_by_another_file(payload: Mapping[str, Any], title: str) -> bool:
    """Whether the pages of ``payload`` carry the name of another upload as the deck's title.

    The cache is found by the content of the file, whatever its name.
    """
    return payload.get(_FILE_TITLE, title) != title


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
    renamed = _titled_by_upload(run.manifest, source_path, options.title)
    assembled = assemble_manifest(
        renamed or run.manifest,
        options,
        toolbox=toolbox,
        converter=converter,
        check_cancelled=check_cancelled,
    )
    payload = with_assembled_pages(run.payload, assembled.pages)
    if renamed is not None:
        payload[_FILE_TITLE] = options.title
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
    "titled_by_another_file",
]
