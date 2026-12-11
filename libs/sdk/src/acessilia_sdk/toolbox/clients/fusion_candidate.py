"""Public transport for document.fusion.candidate@1; no local candidate composition.

The capability composes a mono- or dual-source fusion candidate from
already-extracted structure; it never adopts the candidate itself (#804 F1b).
This client only moves the request/response bytes: parsing, verification and
every adoption decision stay in the core
(:mod:`acessilia_core.manifest.toolbox_fusion_candidate`).
"""

from __future__ import annotations

import json
from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "document.fusion.candidate"


class ToolboxFusionCandidateClient(ToolboxCapabilityClient):
    provider_key = "toolbox_fusion_candidate_provider"

    async def candidate(
        self, request: dict[str, Any], *, use_remote_cache: bool = True
    ) -> dict[str, Any]:
        """Send one ``fusion-candidate-request@1`` object, return the full envelope.

        The caller reads ``envelope["document"]`` and verifies it (this client
        performs no contract validation of its own, the same division the other
        ``document.*`` clients use).
        """
        return await self._execute(
            CAPABILITY,
            upload=(
                "fusion-candidate-request.json",
                json.dumps(request, ensure_ascii=False).encode("utf-8"),
                "application/json",
            ),
            no_cache=not use_remote_cache,
        )


__all__ = ["ToolboxFusionCandidateClient"]
