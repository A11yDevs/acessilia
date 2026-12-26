"""Client for ``document.export.docx@2``: a canonical document rendered as DOCX.

The Toolbox builds the Pandoc AST and renders it with its pinned Pandoc,
sandboxed; see :mod:`acessilia_sdk.toolbox.clients.canonical_render`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.clients.canonical_render import CanonicalRenderClient

CAPABILITY = "document.export.docx"
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class ToolboxDocxClient(CanonicalRenderClient):
    """DOCX export."""

    provider_key = "toolbox_docx_provider"
    timeout_key = "toolbox_docx_timeout_seconds"
    capability = CAPABILITY
    format_name = "docx"
    media_type = DOCX_MEDIA_TYPE
    # A DOCX file is a ZIP archive.
    magic = b"PK\x03\x04"

    async def export(
        self,
        document: Mapping[str, Any],
        output_path: Path,
        *,
        revision: str,
        lang: str,
        object_markers: Mapping[str, str] | None = None,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """Render ``document`` and write the verified file to ``output_path``.

        ``document`` is sent as given, so leave its pictures (``metadata.src``)
        out: the format shows only their description. ``revision`` is the
        caller's opaque identity of that content and ``lang`` the document's own
        language. Returns the response envelope; its ``document`` follows
        ``artifact/canonical-export-result@2``. An answer that does not match the
        request raises :class:`ToolboxContractViolation` and writes nothing.
        """
        return await self._render(
            document,
            output_path,
            revision=revision,
            lang=lang,
            max_attempts=0,
            object_markers=object_markers,
            use_remote_cache=use_remote_cache,
        )


__all__ = ["CAPABILITY", "DOCX_MEDIA_TYPE", "ToolboxDocxClient"]
