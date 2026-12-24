"""Client for ``document.export.canonical@1``: a canonical document as TXT or HTML.

The caller sends the document and the profile it authorizes; the Toolbox
normalizes, validates, filters and renders it, and stores the file and its
receipt as artifacts. This client only moves and checks: the request is built
from what the caller gives, the ``artifact/canonical-export-result@1`` answer
must name the same source, format and profile, and the file is downloaded and
verified from the endpoint that served the call. The receipt is not downloaded;
its ``artifact_id`` is the digest of the evidence. Which runtime versions are
acceptable is the caller's decision, from the envelope's ``provenance``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from acessilia_sdk.toolbox.artifacts import (
    ARTIFACT_ID_RE,
    ArtifactRef,
    download_artifact,
)
from acessilia_sdk.toolbox.client import ToolboxCapabilityClient
from acessilia_sdk.toolbox.errors import (
    ToolboxContractViolation,
    ToolboxInvalidInput,
    ToolboxUploadTooLarge,
)

CAPABILITY = "document.export.canonical"
CONTRACT = "canonical-export@1"
REPRESENTATION = "docstruct-canonical-mapping"
RECEIPT_MEDIA_TYPE = "application/json"
#: The upload filename is part of the Toolbox cache key: a fixed name keeps the
#: same document, exported by different jobs, hitting the cache.
UPLOAD_FILENAME = "canonical-export-request.json"
#: The largest request version 1 accepts. A larger one is refused here: past the
#: Toolbox's general upload cap the answer is a 413 without a published code,
#: the same a misconfigured proxy gives.
MAX_REQUEST_BYTES = 96 * 1024 * 1024
CanonicalFormat = Literal["html", "txt"]
#: Media type of each format version 1 serves; the profile equals the format.
MEDIA_TYPES: Mapping[str, str] = MappingProxyType(
    {"html": "text/html", "txt": "text/plain"}
)


def _canonical_json(value: Any) -> bytes:
    """The encoding the contract digests: sorted keys, compact, UTF-8, finite numbers."""
    try:
        return json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        # UnicodeEncodeError (an unpaired surrogate) is a ValueError too.
        raise ToolboxInvalidInput(
            f"The canonical document is not strict JSON: {type(exc).__name__}"
        ) from exc


def document_digest(document: Mapping[str, Any]) -> str:
    """``sha256:`` digest of ``document`` as ``source.digest`` states it."""
    return "sha256:" + hashlib.sha256(_canonical_json(document)).hexdigest()


class ToolboxCanonicalExportClient(ToolboxCapabilityClient):
    """TXT and HTML export of a canonical document."""

    provider_key = "toolbox_canonical_export_provider"
    timeout_key = "toolbox_canonical_export_timeout_seconds"
    capability = CAPABILITY

    async def export(
        self,
        document: Mapping[str, Any],
        output_path: Path,
        *,
        format_name: CanonicalFormat,
        revision: str,
        lang: str,
        labels: Mapping[str, str] | None = None,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """Render ``document`` and write the verified file to ``output_path``.

        ``document`` is sent as given. ``revision`` is the caller's opaque
        identity of that content and ``lang`` the document's own language.
        ``labels`` localizes the text the HTML page adds
        (``table_of_contents``, ``image_description``, ``table_region``); without
        it the page carries English labels, and TXT accepts none.

        Returns the response envelope. Its ``document`` follows
        ``artifact/canonical-export-result@1`` and its ``provenance`` reports
        the versions that produced the file. An answer that does not match the
        request raises :class:`ToolboxContractViolation` and writes nothing.
        A request above :data:`MAX_REQUEST_BYTES` raises
        :class:`ToolboxUploadTooLarge` without a call.
        """
        if format_name not in MEDIA_TYPES:
            raise ToolboxInvalidInput(
                f"{CAPABILITY}@1 serves {', '.join(MEDIA_TYPES)}, not {format_name!r}"
            )
        options: dict[str, Any] = {"lang": lang}
        if labels is not None:
            options["labels"] = dict(labels)
        source = {
            "document_id": document.get("id"),
            "revision": revision,
            "digest": document_digest(document),
        }
        request = {
            "contract": CONTRACT,
            "representation": REPRESENTATION,
            "source": source,
            "document": document,
            "format": format_name,
            "authorization": {
                "profile": format_name,
                "options": options,
                "recovery": "none",
            },
        }
        payload = _canonical_json(request)
        if len(payload) > MAX_REQUEST_BYTES:
            raise ToolboxUploadTooLarge(
                f"The {CAPABILITY} request has {len(payload)} bytes, "
                f"above the limit of {MAX_REQUEST_BYTES}"
            )
        http, result = await self._execute_on(
            CAPABILITY,
            upload=(UPLOAD_FILENAME, payload, "application/json"),
            no_cache=use_remote_cache is False,
        )
        for name, value in {
            "capability": f"{CAPABILITY}@1",
            "provider": self.provider,
        }.items():
            if result.get(name) != value:
                raise ToolboxContractViolation(
                    f"{CAPABILITY} answered as another {name} than the one called"
                )
        artifact = _checked_artifact(result.get("document"), source, format_name)
        await download_artifact(
            http,
            ArtifactRef.parse(artifact["artifact_id"]),
            output_path,
            size_bytes=artifact["size_bytes"],
        )
        return result


def _checked_artifact(
    result: Any, source: dict[str, Any], format_name: str
) -> dict[str, Any]:
    """The file's reference, once the result answers exactly this request."""
    if not isinstance(result, dict):
        raise ToolboxContractViolation(f"{CAPABILITY} response has no 'document' field")
    expected = {
        "contract": CONTRACT,
        "source": source,
        "format": format_name,
        "profile": format_name,
    }
    for name, value in expected.items():
        if result.get(name) != value:
            raise ToolboxContractViolation(
                f"{CAPABILITY} answered with another {name} than the one requested"
            )
    _checked_reference(result.get("receipt"), "receipt", RECEIPT_MEDIA_TYPE, 1)
    return _checked_reference(
        result.get("artifact"), "artifact", MEDIA_TYPES[format_name], 0
    )


def _checked_reference(
    reference: Any, name: str, media_type: str, minimum: int
) -> dict[str, Any]:
    """An ``artifact_id``, ``media_type`` and ``size_bytes`` reference of the result."""
    if not isinstance(reference, dict):
        raise ToolboxContractViolation(f"{CAPABILITY} response has no {name} reference")
    artifact_id = reference.get("artifact_id")
    if (
        not isinstance(artifact_id, str)
        or not artifact_id.startswith("sha256:")
        or ARTIFACT_ID_RE.fullmatch(artifact_id) is None
    ):
        raise ToolboxContractViolation(
            f"{CAPABILITY} response has no {name} artifact_id"
        )
    if reference.get("media_type") != media_type:
        raise ToolboxContractViolation(
            f"{CAPABILITY} returned a {name} of type "
            f"{reference.get('media_type')!r}, expected {media_type}"
        )
    size = reference.get("size_bytes")
    if type(size) is not int or size < minimum:
        raise ToolboxContractViolation(f"{CAPABILITY} returned a {name} without a size")
    return reference


__all__ = [
    "CAPABILITY",
    "CONTRACT",
    "MAX_REQUEST_BYTES",
    "MEDIA_TYPES",
    "UPLOAD_FILENAME",
    "CanonicalFormat",
    "ToolboxCanonicalExportClient",
    "document_digest",
]
