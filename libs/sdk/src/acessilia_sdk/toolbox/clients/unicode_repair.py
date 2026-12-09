"""Public transport for document.text.repair_unicode@1; no local Unicode repair.

The capability detects or repairs legacy TeX-extraction Unicode artifacts and
reattaches a detached negation-overlay slash, purely from element boxes
(#804 F2/F3, C-03, issue #1118). This client only moves the request/response
bytes: parsing, eligibility and every adoption decision stay in the core
(:mod:`acessilia_core.manifest.toolbox_unicode_repair`), the same
division ``ToolboxFusionCandidateClient`` uses.
"""

from __future__ import annotations

import json
from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "document.text.repair_unicode"


class ToolboxUnicodeRepairClient(ToolboxCapabilityClient):
    provider_key = "toolbox_unicode_repair_provider"

    async def repair(
        self, request: dict[str, Any], *, use_remote_cache: bool = True
    ) -> dict[str, Any]:
        """Send one ``unicode-repair-request@1`` object, return the full envelope.

        The Toolbox response envelope nests the ``unicode-repair@1`` payload
        under ``document``; the caller unwraps and reads it (this client
        performs no contract validation of its own).
        """
        return await self._execute(
            CAPABILITY,
            upload=(
                "unicode-repair-request.json",
                json.dumps(request, ensure_ascii=False).encode("utf-8"),
                "application/json",
            ),
            no_cache=not use_remote_cache,
        )


__all__ = ["ToolboxUnicodeRepairClient"]
