"""Public transport for document.table.normalize@1; no local table computation.

The capability publishes four deterministic, pure operations under one contract
discriminated by ``operation``: ``assess_garble``, ``backfill_from_text``,
``normalize_structured`` (a canonical table AST from structured cells or a
received AST, with the optional linearizability check) and ``compare_reread`` —
#804 F2/F3, C-10, issue #1135. It returns evidence only: which table to keep,
replace or review stays in the core
(:mod:`acessilia_core.manifest.toolbox_table_normalize`), the same division
``ToolboxFusionCompareClient`` and ``ToolboxStructureRepairClient`` use. This
client only moves the request/response bytes.
"""

from __future__ import annotations

from acessilia_sdk.toolbox.clients.json_document import JsonDocumentCapabilityClient

CAPABILITY = "document.table.normalize"

#: The request file name, as ``:execute`` receives it.
UPLOAD_NAME = "table-normalize-request.json"


class ToolboxTableNormalizeClient(JsonDocumentCapabilityClient):
    provider_key = "toolbox_table_normalize_provider"
    capability = CAPABILITY
    upload_name = UPLOAD_NAME


__all__ = ["CAPABILITY", "UPLOAD_NAME", "ToolboxTableNormalizeClient"]
