"""Client for ``document.export.pdf_ua@2``: a canonical document rendered as PDF/UA.

The Toolbox builds the Pandoc AST and renders it with Pandoc and TeX Live pinned
in its own image; see :mod:`acessilia_sdk.toolbox.clients.canonical_render`.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.clients.canonical_render import (
    MAX_RECOVERY_ATTEMPTS,
    CanonicalRenderClient,
)

CAPABILITY = "document.export.pdf_ua"
PDF_MEDIA_TYPE = "application/pdf"


class ToolboxPdfUaClient(CanonicalRenderClient):
    """PDF/UA export."""

    provider_key = "toolbox_pdf_ua_provider"
    timeout_key = "toolbox_pdf_ua_timeout_seconds"
    capability = CAPABILITY
    format_name = "pdf_ua"
    media_type = PDF_MEDIA_TYPE
    magic = b"%PDF-"

    async def export(
        self,
        document: Mapping[str, Any],
        output_path: Path,
        *,
        revision: str,
        lang: str,
        max_attempts: int = 0,
        object_markers: Mapping[str, str] | None = None,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """Render ``document`` and write the verified file to ``output_path``.

        As :meth:`ToolboxDocxClient.export`. ``max_attempts``, up to
        :data:`MAX_RECOVERY_ATTEMPTS`, authorizes the Toolbox to render again
        with the formulas LaTeX refuses as text; without it, one refused formula
        fails the export. The result's ``recovery`` says which formulas went as
        text. All the renders of a request share 600 s on the Toolbox, so the
        client has to wait longer than that.
        """
        return await self._render(
            document,
            output_path,
            revision=revision,
            lang=lang,
            max_attempts=max_attempts,
            object_markers=object_markers,
            use_remote_cache=use_remote_cache,
        )


__all__ = ["CAPABILITY", "MAX_RECOVERY_ATTEMPTS", "PDF_MEDIA_TYPE", "ToolboxPdfUaClient"]
