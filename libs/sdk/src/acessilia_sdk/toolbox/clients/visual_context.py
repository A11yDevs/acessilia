"""Public transport for document.visual.context@1; no local visual-text analysis.

The capability publishes three deterministic, pure operations under one contract
discriminated by ``operation``: ``analyze_ownership`` (the semantic role of every
non-picture element and the text around and inside each picture),
``deduplicate_description`` (optional repetition collapse, removal of sentences
that only re-transcribe surrounding text, logo confirmation and the scene-text
residue) and ``check_formula_reading`` (the equation number and the text-layer
agreement of a formula reading, #1305) — #804 F2/F3, C-10, issue #1135. It returns evidence only: adoption,
the manifest mutation and every fallback policy stay in the core
(:mod:`acessilia_core.manifest.toolbox_visual_context`), the same division
``ToolboxFusionCompareClient`` and ``ToolboxStructureRepairClient`` use. This
client only moves the request/response bytes.
"""

from __future__ import annotations

from acessilia_sdk.toolbox.clients.json_document import JsonDocumentCapabilityClient

CAPABILITY = "document.visual.context"

#: The request file name, as ``:execute`` receives it.
UPLOAD_NAME = "visual-context-request.json"


class ToolboxVisualContextClient(JsonDocumentCapabilityClient):
    provider_key = "toolbox_visual_context_provider"
    capability = CAPABILITY
    upload_name = UPLOAD_NAME


__all__ = ["CAPABILITY", "UPLOAD_NAME", "ToolboxVisualContextClient"]
