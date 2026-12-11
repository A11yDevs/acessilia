"""Public transport for document.visual.context@1; no local visual-text analysis.

The capability publishes two deterministic, pure operations under one contract
discriminated by ``operation``: ``analyze_ownership`` (the semantic role of every
non-picture element and the text around and inside each picture) and
``deduplicate_description`` (optional repetition collapse, removal of sentences
that only re-transcribe surrounding text, logo confirmation and the scene-text
residue) — #804 F2/F3, C-10, issue #1135. It returns evidence only: adoption,
the manifest mutation and every fallback policy stay in the core
(:mod:`acessilia_core.manifest.toolbox_visual_context`), the same division
``ToolboxFusionCompareClient`` and ``ToolboxStructureRepairClient`` use. This
client only moves the request/response bytes.
"""

from __future__ import annotations

from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "document.visual.context"

#: The request file name, as ``:execute`` receives it.
UPLOAD_NAME = "visual-context-request.json"


class ToolboxVisualContextClient(ToolboxCapabilityClient):
    provider_key = "toolbox_visual_context_provider"

    async def analyze(
        self, request: dict[str, Any], *, use_remote_cache: bool = True
    ) -> dict[str, Any]:
        """Send one ``visual-context-request@1`` object, return the full envelope.

        The Toolbox response envelope nests the ``visual-context-result@1``
        payload under ``document``; the caller unwraps and verifies it (this
        client performs no contract validation of its own).
        """
        return await self.execute_json(
            CAPABILITY, request, name=UPLOAD_NAME, use_remote_cache=use_remote_cache
        )


__all__ = ["CAPABILITY", "UPLOAD_NAME", "ToolboxVisualContextClient"]
