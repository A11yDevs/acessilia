"""Public transport for ``document.math.mark_inline@1`` (#1132, C-09).

The capability marks the inline math of a typeset PDF's prose and table cells
from the text layer's fonts: the detection and the splice the Core used to run
in process, now behind the ``docstruct-math`` provider. It returns evidence
only -- per-element results bound to the fingerprints the caller computed,
plus the overlay regions a written run was found in -- and the adoption
policy, the manifest mutation and every failure policy stay in the Core
(:mod:`acessilia_core.manifest.toolbox_inline_math`), the same division
``ToolboxVisualContextClient`` and ``ToolboxTableNormalizeClient`` use. This
client only moves the request/response bytes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient

CAPABILITY = "document.math.mark_inline"
#: The request contract the capability publishes.
CONTRACT = "inline-math@1"


class ToolboxInlineMathClient(ToolboxCapabilityClient):
    """The inline math marking capability, on its own provider key."""

    provider_key = "toolbox_inline_math_provider"

    async def mark_inline_math(
        self,
        parameters: dict[str, Any],
        *,
        file_path: Path | None = None,
        artifact_id: str | None = None,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """Mark the inline math of a PDF (``document.math.mark_inline@1``).

        The PDF is the execute envelope's input, by ``artifact_id`` when it is
        already stored or as ``file_path`` otherwise; ``parameters`` is the
        closed operation object (``inline-math@1``: ``pages``, ``policy``,
        ``elements`` and ``overlay_candidates``, each element carrying its
        caller-computed ``input_fingerprint``). Returns the Toolbox envelope:
        the caller unwraps and verifies ``document`` (this client performs no
        contract validation of its own).
        """
        return await self._execute(
            CAPABILITY,
            file_path=file_path,
            artifact_id=artifact_id,
            parameters=parameters,
            no_cache=use_remote_cache is False,
        )


__all__ = ["CAPABILITY", "CONTRACT", "ToolboxInlineMathClient"]
