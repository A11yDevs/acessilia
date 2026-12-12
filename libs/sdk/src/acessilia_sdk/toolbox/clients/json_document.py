"""The call shape shared by the clients of one JSON-document capability.

``document.visual.context@1`` and ``document.table.normalize@1`` (and, since
#1130, ``document.fusion.compare@1``) take one closed JSON request object and
answer one JSON result under ``document``. A client of that family only names
its capability and its request file: the call itself, the cache policy and the
envelope are the same for all of them, so they have one implementation here
instead of a copy per client.
"""

from __future__ import annotations

from typing import Any, ClassVar

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient


class JsonDocumentCapabilityClient(ToolboxCapabilityClient):
    """A client whose capability takes one JSON request object."""

    #: The capability id, as the Toolbox publishes it (no contract version).
    capability: ClassVar[str]
    #: The request file name, as ``:execute`` receives it.
    upload_name: ClassVar[str]

    async def execute_document(
        self, request: dict[str, Any], *, use_remote_cache: bool = True
    ) -> dict[str, Any]:
        """Send one request object, return the full envelope.

        The Toolbox response envelope nests the result under ``document``; the
        caller unwraps and verifies it (this client performs no contract
        validation of its own).
        """
        return await self.execute_json(
            self.capability,
            request,
            name=self.upload_name,
            use_remote_cache=use_remote_cache,
        )


__all__ = ["JsonDocumentCapabilityClient"]
