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

from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "document.table.normalize"

#: The request file name, as ``:execute`` receives it.
UPLOAD_NAME = "table-normalize-request.json"


class ToolboxTableNormalizeClient(ToolboxCapabilityClient):
    provider_key = "toolbox_table_normalize_provider"

    async def normalize(
        self, request: dict[str, Any], *, use_remote_cache: bool = True
    ) -> dict[str, Any]:
        """Send one ``table-normalize-request@1`` object, return the full envelope.

        The Toolbox response envelope nests the ``table-normalize-result@1``
        payload under ``document``; the caller unwraps and verifies it (this
        client performs no contract validation of its own).
        """
        return await self.execute_json(
            CAPABILITY, request, name=UPLOAD_NAME, use_remote_cache=use_remote_cache
        )


__all__ = ["CAPABILITY", "UPLOAD_NAME", "ToolboxTableNormalizeClient"]
