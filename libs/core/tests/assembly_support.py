"""What the Core delivers for a manifest, through the assembly's stand-in.

The Core assembles nothing: these helpers ask ``document.canonical.prepare@1``,
which ``conftest.py`` answers with ``canonical_prepare_support.py``.
"""

from __future__ import annotations

from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any

from core_config_support import toolbox_config
from pddl_support import build_element, build_manifest

from acessilia_core.config import ToolboxConfig
from acessilia_core.manifest.models import ManifestElement, ProcessingManifest
from acessilia_core.pipeline.assembly import DocumentOptions, assemble_manifest
from acessilia_core.pipeline.delivery import Delivery, ExecutedRun, deliver_run
from acessilia_core.pipeline.payload import build_run_payload
from docstruct.export.page_text import pages_text

OPTIONS = DocumentOptions(
    title="Report", language="pt-BR", verbosity="detailed", source_name="report.pdf"
)


class NoConversion:
    """Leaves every formula as LaTeX, for tests about the pages."""

    def to_mathml(self, latex: str) -> str:
        return ""

    verbalize = verbalize_inline = to_mathml


def assembled_pages(manifest: ProcessingManifest) -> list[dict[str, Any]]:
    """The pages of ``manifest``, as delivered and cached."""
    return assemble_manifest(
        manifest, OPTIONS, toolbox=toolbox_config(), converter=NoConversion()
    ).pages


def element_blocks(elements: Iterable[ManifestElement]) -> list[dict[str, Any]]:
    """The blocks of ``elements`` alone on one page, in order."""
    manifest: Any = SimpleNamespace(
        elements=list(elements), pages=[], language="pt-BR"
    )
    return [block for page in assembled_pages(manifest) for block in page["blocks"]]


def element_block(element: ManifestElement) -> dict[str, Any]:
    """The first block of ``element`` alone on its page."""
    return element_blocks([element])[0]


def executed_run(text: str = "Accessible content", **payload: Any) -> ExecutedRun:
    """A finished run whose document is one paragraph, for the service's tests."""
    return ExecutedRun(
        manifest=build_manifest([build_element("p1", "paragraph", text=text)], []),
        payload=payload,
    )


def delivered(run: ExecutedRun, *, toolbox: ToolboxConfig | None = None) -> Delivery:
    """``run`` delivered as the service does."""
    return deliver_run(
        run, OPTIONS, source_path="/tmp/report.pdf", toolbox=toolbox or toolbox_config()
    )


def delivered_payload(**facts: Any) -> dict[str, Any]:
    """The whole payload of a run: what the cache keeps, pages included."""
    payload = build_run_payload(**facts)
    pages = assembled_pages(facts["manifest"])
    return {"pages": pages, "page_count": len(pages), "text": pages_text(pages), **payload}


__all__ = [
    "OPTIONS",
    "NoConversion",
    "assembled_pages",
    "delivered",
    "delivered_payload",
    "element_block",
    "element_blocks",
    "executed_run",
]
