"""Client for ``document.export.canonical@1``: a canonical document as TXT or HTML.

The caller sends the document and the profile it authorizes; the Toolbox
normalizes, validates, filters and renders it, and stores the file and its
receipt as artifacts. This client only moves and checks: the request is built
from what the caller gives, the ``artifact/canonical-export-result@1`` answer
must name the same request, source, format and profile, and the file is downloaded and
verified from the endpoint that served the call. The receipt is not downloaded;
its ``artifact_id`` is the digest of the evidence. Which runtime versions are
acceptable is the caller's decision, from the envelope's ``provenance``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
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


@dataclass(frozen=True)
class ExpectedExport:
    """What the answer to one export must name."""

    capability: str
    version: int
    contract: str
    format_name: str
    media_type: str
    #: Leading bytes of every valid file, when the format has them.
    magic: bytes | None = None


class CanonicalDocumentClient(ToolboxCapabilityClient):
    """The exchange every export of a canonical document shares."""

    async def _export_document(
        self,
        document: Mapping[str, Any],
        output_path: Path,
        *,
        expected: ExpectedExport,
        revision: str,
        options: Mapping[str, Any],
        recovery: str | Mapping[str, Any],
        max_request_bytes: int,
        use_remote_cache: bool | None,
        check_result: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Send ``document``, check the answer and download its file.

        ``check_result`` sees the result before the download and may refuse it.
        """
        source = {
            "document_id": document.get("id"),
            "revision": revision,
            "digest": document_digest(document),
        }
        request = {
            "contract": expected.contract,
            "representation": REPRESENTATION,
            "source": source,
            "document": document,
            "format": expected.format_name,
            "authorization": {
                "profile": expected.format_name,
                "options": options,
                "recovery": recovery,
            },
        }
        payload = _canonical_json(request)
        if len(payload) > max_request_bytes:
            raise ToolboxUploadTooLarge(
                f"The {expected.capability} request has {len(payload)} bytes, "
                f"above the limit of {max_request_bytes}"
            )
        http, result = await self._execute_on(
            expected.capability,
            version=expected.version,
            upload=(UPLOAD_FILENAME, payload, "application/json"),
            no_cache=use_remote_cache is False,
        )
        for name, value in {
            "capability": f"{expected.capability}@{expected.version}",
            "provider": self.provider,
        }.items():
            if result.get(name) != value:
                raise ToolboxContractViolation(
                    f"{expected.capability} answered as another {name} than the one called"
                )
        _check_request_identity(result.get("provenance"), payload, expected)
        artifact = _checked_artifact(result.get("document"), source, expected)
        if check_result is not None:
            check_result(result["document"])
        await download_artifact(
            http,
            ArtifactRef.parse(artifact["artifact_id"]),
            output_path,
            magic=expected.magic,
            size_bytes=artifact["size_bytes"],
        )
        return result


class ToolboxCanonicalExportClient(CanonicalDocumentClient):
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
        object_markers: Mapping[str, str] | None = None,
        use_remote_cache: bool | None = None,
    ) -> dict[str, Any]:
        """Render ``document`` and write the verified file to ``output_path``.

        ``document`` is sent as given. ``revision`` is the caller's opaque
        identity of that content and ``lang`` the document's own language.
        ``labels`` localizes the text the HTML page adds
        (``table_of_contents``, ``image_description``, ``table_region``); without
        it the page carries English labels, and TXT accepts none.
        ``object_markers`` gives the word (``image``, ``table``, ``math``) of the
        markers that enclose each object; without it nothing is marked. A Toolbox
        that does not know the option refuses the request.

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
        if object_markers is not None:
            options["object_markers"] = dict(object_markers)
        return await self._export_document(
            document,
            output_path,
            expected=ExpectedExport(
                CAPABILITY, 1, CONTRACT, format_name, MEDIA_TYPES[format_name]
            ),
            revision=revision,
            options=options,
            recovery="none",
            max_request_bytes=MAX_REQUEST_BYTES,
            use_remote_cache=use_remote_cache,
        )


def _check_request_identity(provenance: Any, payload: bytes, expected: ExpectedExport) -> None:
    """Refuse the answer to another request about the same document.

    ``source`` names only the document, so it does not tell apart two requests
    that differ in an option, such as the object markers. The Toolbox names the
    whole request it executed, also when the answer comes from its cache or from
    a recovered operation.
    """
    named = provenance.get("input_fingerprints") if isinstance(provenance, dict) else None
    if named != ["sha256:" + hashlib.sha256(payload).hexdigest()]:
        raise ToolboxContractViolation(
            f"{expected.capability} did not answer the request that was sent"
        )


def _checked_artifact(
    result: Any, source: dict[str, Any], expected: ExpectedExport
) -> dict[str, Any]:
    """The file's reference, once the result answers exactly this request."""
    if not isinstance(result, dict):
        raise ToolboxContractViolation(f"{expected.capability} response has no 'document' field")
    named = {
        "contract": expected.contract,
        "source": source,
        "format": expected.format_name,
        "profile": expected.format_name,
    }
    for name, value in named.items():
        if result.get(name) != value:
            raise ToolboxContractViolation(
                f"{expected.capability} answered with another {name} than the one requested"
            )
    _checked_reference(expected.capability, result.get("receipt"), "receipt", RECEIPT_MEDIA_TYPE, 1)
    return _checked_reference(
        expected.capability, result.get("artifact"), "artifact", expected.media_type, 0
    )


def _checked_reference(
    capability: str, reference: Any, name: str, media_type: str, minimum: int
) -> dict[str, Any]:
    """An ``artifact_id``, ``media_type`` and ``size_bytes`` reference of the result."""
    if not isinstance(reference, dict):
        raise ToolboxContractViolation(f"{capability} response has no {name} reference")
    artifact_id = reference.get("artifact_id")
    if (
        not isinstance(artifact_id, str)
        or not artifact_id.startswith("sha256:")
        or ARTIFACT_ID_RE.fullmatch(artifact_id) is None
    ):
        raise ToolboxContractViolation(
            f"{capability} response has no {name} artifact_id"
        )
    if reference.get("media_type") != media_type:
        raise ToolboxContractViolation(
            f"{capability} returned a {name} of type "
            f"{reference.get('media_type')!r}, expected {media_type}"
        )
    size = reference.get("size_bytes")
    if type(size) is not int or size < minimum:
        raise ToolboxContractViolation(f"{capability} returned a {name} without a size")
    return reference


__all__ = [
    "CAPABILITY",
    "CONTRACT",
    "MAX_REQUEST_BYTES",
    "MEDIA_TYPES",
    "UPLOAD_FILENAME",
    "CanonicalDocumentClient",
    "CanonicalFormat",
    "ExpectedExport",
    "ToolboxCanonicalExportClient",
    "document_digest",
]
