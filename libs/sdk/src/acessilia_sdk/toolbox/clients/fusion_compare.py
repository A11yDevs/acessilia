"""Public transport for document.fusion.compare@1; no local comparison.

The capability publishes four deterministic, pure dual-source comparison
operations under one contract discriminated by ``operation``:
``skeleton_order``, ``table_select``, ``rescue_omitted`` and
``judge_prefilter`` (#804 F2/F3, C-05, issue #1130). It returns evidence and a
recommendation only: adoption, splice, ids, renumbering and replanning stay in
the core (:mod:`acessilia_core.pipeline.toolbox_fusion_compare`), the same
division ``ToolboxFusionCandidateClient`` and ``ToolboxStructureRepairClient``
use. This client only moves the request/response bytes.
"""

from __future__ import annotations

from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "document.fusion.compare"

#: The request file name, as ``:execute`` receives it.
UPLOAD_NAME = "fusion-compare-request.json"


class ToolboxFusionCompareClient(ToolboxCapabilityClient):
    provider_key = "toolbox_fusion_compare_provider"

    async def compare(
        self, request: dict[str, Any], *, use_remote_cache: bool = True
    ) -> dict[str, Any]:
        """Send one ``fusion-compare-request@1`` object, return the full envelope.

        The Toolbox response envelope nests the ``fusion-compare-result@1``
        payload under ``document``; the caller unwraps and verifies it (this
        client performs no contract validation of its own).
        """
        return await self.execute_json(
            CAPABILITY, request, name=UPLOAD_NAME, use_remote_cache=use_remote_cache
        )


__all__ = ["CAPABILITY", "UPLOAD_NAME", "ToolboxFusionCompareClient"]
