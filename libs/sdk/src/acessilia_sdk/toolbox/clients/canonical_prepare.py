"""Client for ``document.canonical.prepare@1``: accepted elements to a canonical document.

The capability assembles the pages and the document and calls no other
capability: the answer lists the formulas that still lack a conversion, and the
caller sends them in a second request. This client only moves and checks. It
states the digest of the structure it was given and refuses an answer about
another source, or one whose evidence does not match its own content. Which
versions are acceptable, and whether the document is, is the caller's decision.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from acessilia_sdk.toolbox.client import ToolboxCapabilityClient
from acessilia_sdk.toolbox.clients.canonical_export import (
    _canonical_json,
    document_digest,
)
from acessilia_sdk.toolbox.errors import ToolboxContractViolation, ToolboxUploadTooLarge

CAPABILITY = "document.canonical.prepare"
CONTRACT = "canonical-prepare@1"
#: The upload filename is part of the Toolbox cache key, so it is fixed.
UPLOAD_FILENAME = "canonical-prepare-request.json"
#: The largest request version 1 accepts; a larger one is refused before the call.
MAX_REQUEST_BYTES = 16 * 1024 * 1024


class ToolboxCanonicalPrepareClient(ToolboxCapabilityClient):
    """Assembly of a document's pages and canonical form."""

    provider_key = "toolbox_canonical_prepare_provider"
    timeout_key = "toolbox_canonical_prepare_timeout_seconds"
    capability = CAPABILITY

    async def prepare(
        self,
        structure: Mapping[str, Any],
        *,
        document_id: str,
        revision: str,
        document: Mapping[str, Any],
        texts: Mapping[str, str],
        conversions: Sequence[Mapping[str, Any]] = (),
        recorded_conversions: Sequence[Mapping[str, Any]] = (),
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """Assemble ``structure`` and return the response envelope.

        ``structure`` is one of the contract's three representations, sent as
        given. ``document_id`` and ``revision`` are opaque to the Toolbox and
        enter its cache key: the same content should carry the same two.

        An answer that does not match the request, or whose ``result_digest``
        is not the digest of its content, raises
        :class:`ToolboxContractViolation`. A request above
        :data:`MAX_REQUEST_BYTES` raises :class:`ToolboxUploadTooLarge`
        without a call.
        """
        source = {
            "document_id": document_id,
            "revision": revision,
            "digest": document_digest(structure),
        }
        request = {
            "contract": CONTRACT,
            "source": source,
            "structure": structure,
            "document": dict(document),
            "texts": dict(texts),
            "conversions": [dict(item) for item in conversions],
            "recorded_conversions": [dict(item) for item in recorded_conversions],
        }
        payload = _canonical_json(request)
        if len(payload) > MAX_REQUEST_BYTES:
            raise ToolboxUploadTooLarge(
                f"The {CAPABILITY} request has {len(payload)} bytes, "
                f"above the limit of {MAX_REQUEST_BYTES}"
            )
        envelope = await self._execute(
            CAPABILITY,
            upload=(UPLOAD_FILENAME, payload, "application/json"),
            no_cache=use_remote_cache is False,
        )
        for name, value in {
            "capability": f"{CAPABILITY}@1",
            "provider": self.provider,
        }.items():
            if envelope.get(name) != value:
                raise ToolboxContractViolation(
                    f"{CAPABILITY} answered as another {name} than the one called"
                )
        _check_evidence(envelope.get("document"), request)
        return envelope


def _check_evidence(result: Any, request: dict[str, Any]) -> None:
    """Refuse a result about another request, or one its own digest does not cover."""
    if not isinstance(result, dict):
        raise ToolboxContractViolation(f"{CAPABILITY} response has no 'document' field")
    for name in ("contract", "source"):
        if result.get(name) != request[name]:
            raise ToolboxContractViolation(
                f"{CAPABILITY} answered with another {name} than the one requested"
            )
    binding = result.get("binding")
    binding = binding if isinstance(binding, dict) else {}
    expected = {
        "input_digest": {key: value for key, value in request.items() if key != "contract"},
        "result_digest": {key: value for key, value in result.items() if key != "binding"},
    }
    for name, content in expected.items():
        if binding.get(name) != document_digest(content):
            raise ToolboxContractViolation(
                f"{CAPABILITY} returned a {name} that does not match its content"
            )


__all__ = [
    "CAPABILITY",
    "CONTRACT",
    "MAX_REQUEST_BYTES",
    "UPLOAD_FILENAME",
    "ToolboxCanonicalPrepareClient",
]
