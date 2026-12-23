"""Public transport for document.structure.arrange@1; no local arrangement.

One call arranges an extracted structure: it routes pages between two
providers, gives usable ids, separates equation numbers, refines the reading
order, structures a presentation slide by slide and reports the facts of the
final document (#804 F1a, G02/G03). What the document needs stays in the core
(:mod:`acessilia_core.manifest.toolbox_structure_arrange`), which also verifies
the answer. This client only moves the request/response bytes.
"""

from __future__ import annotations

from acessilia_sdk.toolbox.clients.json_document import JsonDocumentCapabilityClient

CAPABILITY = "document.structure.arrange"

#: The request file name, as ``:execute`` receives it.
UPLOAD_NAME = "structure-arrange-request.json"


class ToolboxStructureArrangeClient(JsonDocumentCapabilityClient):
    provider_key = "toolbox_structure_arrange_provider"
    capability = CAPABILITY
    upload_name = UPLOAD_NAME


__all__ = ["CAPABILITY", "UPLOAD_NAME", "ToolboxStructureArrangeClient"]
