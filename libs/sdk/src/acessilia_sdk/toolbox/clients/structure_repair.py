"""Public transport for document.structure.repair@1; no local structural repair.

The capability publishes six deterministic, pure structural detection/repair
operations under one contract discriminated by ``operation``: heading-hierarchy
repair, marginal line-number extraction, verse/record chunking, tail join,
XY-cut reading order and heading-gap detection (#804 F2, C-04, issue #1119).
This client only moves the request/response bytes: eligibility, batching and
every adoption decision stay in the core
(:mod:`acessilia_core.manifest.toolbox_structure_repair`), the same division
``ToolboxUnicodeRepairClient`` and ``ToolboxFusionCandidateClient`` use.
"""

from __future__ import annotations

import json
from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "document.structure.repair"

#: The request file name and its bytes, as ``:execute`` receives them.
UPLOAD_NAME = "structure-repair-request.json"


def _json_upload(request: dict[str, Any]) -> tuple[str, bytes, str]:
    """The multipart upload triple for one request."""
    return (
        UPLOAD_NAME,
        json.dumps(request, ensure_ascii=False).encode("utf-8"),
        "application/json",
    )


class ToolboxStructureRepairClient(ToolboxCapabilityClient):
    provider_key = "toolbox_structure_repair_provider"

    async def repair_structure(
        self, request: dict[str, Any], *, use_remote_cache: bool = True
    ) -> dict[str, Any]:
        """Send one ``structure-repair-request@1`` object, return the full envelope.

        The Toolbox response envelope nests the ``structure-repair@1`` payload
        under ``document``; the caller unwraps and reads it (this client
        performs no contract validation of its own).
        """
        return await self._execute(
            CAPABILITY,
            upload=_json_upload(request),
            no_cache=not use_remote_cache,
        )


__all__ = ["CAPABILITY", "UPLOAD_NAME", "ToolboxStructureRepairClient"]
