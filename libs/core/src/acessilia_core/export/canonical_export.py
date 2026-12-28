"""The canonical document as a file, rendered by the Toolbox.

TXT and HTML come from ``document.export.canonical@1``, DOCX and PDF/UA from
version 2 of their own capabilities. The Core renders no format and has no local fallback (docs/adr/0003). It
sends the normalized document, which its own gate has accepted, checks what
answered and only then puts the file in place. The Toolbox repeats the
normalization, which changes nothing the second time, and applies the profile's
filter, so the document goes unfiltered.
"""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, cast

from acessilia_core.config import ToolboxConfig
from acessilia_core.export.delivery_operations import delivery_call
from acessilia_core.export.messages import (
    MSG_CANONICAL_EXPORT_VERSION,
    MSG_HTML_IMAGE_DESCRIPTION,
    MSG_HTML_TABLE_OF_CONTENTS,
    MSG_HTML_TABLE_REGION,
)
from acessilia_core.i18n import n, t
from acessilia_core.i18n.delivery_messages import (
    MSG_PDF_UA_FORMULAS_LEFT_AS_TEXT,
    MSG_PDF_UA_FORMULAS_REFUSED,
)
from acessilia_core.i18n.log_messages import (
    LOG_PDF_UA_MATH_BUDGET_CAPPED,
    LOG_PDF_UA_MATH_DEGRADED,
    LOG_PDF_UA_MATH_ISOLATION_EXHAUSTED,
    LOG_PDF_UA_MATH_PARTIALLY_DEGRADED,
)
from acessilia_core.logger import logger
from acessilia_core.toolbox.toolbox_client import make_toolbox_client
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox.clients import ToolboxDocxClient, ToolboxPdfUaClient
from acessilia_sdk.toolbox.clients.canonical_export import (
    CanonicalFormat,
    ToolboxCanonicalExportClient,
    document_digest,
)
from acessilia_sdk.toolbox.clients.pdf_ua import MAX_RECOVERY_ATTEMPTS
from acessilia_sdk.toolbox.errors import ToolboxContractViolation

#: The ``(provider, composition, docstruct)`` versions whose files the Core
#: delivers. A closed set: a new version enters after its output is compared.
SUPPORTED_EXPORT_VERSIONS = (
    ("1.0.0", "canonical-export/1.1.0", "0.6.4"),
    ("1.0.0", "canonical-export/1.1.0", "0.6.5"),
    ("1.0.0", "canonical-export/1.1.0", "0.6.6"),
    ("1.0.0", "canonical-export/1.1.0", "0.6.7"),
    ("1.0.0", "canonical-export/1.1.0", "0.6.8"),
)
#: The same for DOCX and PDF/UA, ``(composition, docstruct)``. Their provider is
#: the renderer of each deployment, whose toolchain the receipt records.
SUPPORTED_RENDER_VERSIONS = (
    ("canonical-export/2.0.0", "0.6.4"),
    ("canonical-export/2.0.0", "0.6.5"),
    ("canonical-export/2.0.0", "0.6.6"),
    ("canonical-export/2.0.0", "0.6.7"),
    ("canonical-export/2.0.0", "0.6.8"),
)
#: The ``id`` in the request: a technical value, not the identity of the delivered
#: document, which keeps its own. Fixed, so equal content is one operation.
_DOCUMENT_ID = "document"
#: The text the HTML page adds to the document, translated at each export.
_HTML_LABELS = {
    "table_of_contents": MSG_HTML_TABLE_OF_CONTENTS,
    "image_description": MSG_HTML_IMAGE_DESCRIPTION,
    "table_region": MSG_HTML_TABLE_REGION,
}


def outbound_document(document: dict[str, Any], format_name: str) -> dict[str, Any]:
    """What ``format_name`` needs of ``document``.

    The top-level ``metadata`` never goes: it holds a copy of every page and the
    run's workflow data, which must not leave the Core. Only HTML displays the
    embedded pictures (``metadata.src``), which can make most of the request, so
    the other formats go without them. So the document sent, and its
    digest, depend on the format.

    The ``id`` sent is fixed. The document's own is drawn at each delivery, so with
    it a resumed job would ask for the same file under another operation (ADR-0020).
    """
    content = {key: value for key, value in document.items() if key != "metadata"}
    content["id"] = _DOCUMENT_ID
    if format_name != "html":
        content["sections"] = _without_pictures(content["sections"])
    return content


def _without_pictures(nodes: list[Any]) -> list[Any]:
    """Copies of sections or blocks whose ``metadata`` has no ``src``, at any depth."""
    return [_without_picture(node) if isinstance(node, dict) else node for node in nodes]


def _without_picture(node: dict[str, Any]) -> dict[str, Any]:
    copy = dict(node)
    if isinstance(copy.get("metadata"), dict):
        copy["metadata"] = {key: value for key, value in copy["metadata"].items() if key != "src"}
    for name in ("blocks", "children"):
        if isinstance(copy.get(name), list):
            copy[name] = _without_pictures(copy[name])
    return copy


def _check_versions(envelope: dict[str, Any], *, rendered: bool) -> None:
    """Refuse a file made by versions outside the supported ones.

    A missing version is refused too. TXT and HTML name their provider's version
    only in ``provider_version``; if ``model_versions`` also names it, both must
    agree. ``rendered`` is true for DOCX and PDF/UA.
    """
    provenance = envelope.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    models = provenance.get("model_versions")
    models = models if isinstance(models, dict) else {}
    composition = (models.get("composition"), models.get("docstruct"))
    provider = provenance.get("provider_version")
    if rendered:
        accepted = composition in SUPPORTED_RENDER_VERSIONS
    else:
        accepted = (
            (provider, *composition) in SUPPORTED_EXPORT_VERSIONS
            and models.get("provider", provider) == provider
        )
    if not accepted:
        named = {
            "provider": models.get("provider", provider),
            "composition": composition[0],
            "docstruct": composition[1],
        }
        raise ToolboxContractViolation(
            t(MSG_CANONICAL_EXPORT_VERSION).format(
                versions=", ".join(f"{name}={value}" for name, value in named.items())
            )
        )


class _Export(NamedTuple):
    """One format's client, what only that format sends, and whether a renderer makes it."""

    client: type[ToolboxCanonicalExportClient | ToolboxDocxClient | ToolboxPdfUaClient]
    options: dict[str, Any]
    rendered: bool


def _export_of(
    format_name: str, recovery_attempts: int, object_markers: Mapping[str, str] | None
) -> _Export:
    # Named only when asked for: a Toolbox without the option refuses it, and an
    # export without markers keeps the operation it had.
    markers = {} if object_markers is None else {"object_markers": dict(object_markers)}
    if format_name == "docx":
        return _Export(ToolboxDocxClient, markers, True)
    if format_name == "pdf_ua":
        attempts = min(max(recovery_attempts, 0), MAX_RECOVERY_ATTEMPTS)
        if recovery_attempts > attempts:
            logger.warning(
                t(LOG_PDF_UA_MATH_BUDGET_CAPPED).format(
                    configured=recovery_attempts, limit=MAX_RECOVERY_ATTEMPTS
                )
            )
        return _Export(ToolboxPdfUaClient, {"max_attempts": attempts, **markers}, True)
    labels = (
        {name: t(message) for name, message in _HTML_LABELS.items()}
        if format_name == "html"
        else None
    )
    options = {"format_name": cast(CanonicalFormat, format_name), "labels": labels, **markers}
    return _Export(ToolboxCanonicalExportClient, options, False)


def _report_recovery(recovery: dict[str, Any], on_warning: Callable[[str], None] | None) -> None:
    """Tell the log and the reader about the formulas the PDF/UA shows as text."""
    degraded, total = len(recovery["degraded_formulas"]), recovery["total_formulas"]
    if not degraded:
        return
    counts = {"degraded": degraded, "total": total, "error": recovery["rejection"]}
    if recovery["stopped_by"] != "complete":
        message = LOG_PDF_UA_MATH_ISOLATION_EXHAUSTED
    elif degraded == total:
        message = LOG_PDF_UA_MATH_DEGRADED
    else:
        message = LOG_PDF_UA_MATH_PARTIALLY_DEGRADED
    logger.warning(t(message).format(attempts=recovery["attempts"], **counts))
    if on_warning is not None:
        sentence = (
            MSG_PDF_UA_FORMULAS_REFUSED
            if recovery["stopped_by"] == "complete"
            else MSG_PDF_UA_FORMULAS_LEFT_AS_TEXT
        )
        on_warning(n(*sentence, degraded).format(count=degraded))


def export_canonical(
    document: dict[str, Any],
    output_path: Path,
    *,
    format_name: str,
    toolbox: ToolboxConfig,
    recovery_attempts: int = 0,
    check_cancelled: Callable[[], None] | None = None,
    on_receipt: Callable[[str], None] | None = None,
    on_warning: Callable[[str], None] | None = None,
    object_markers: Mapping[str, str] | None = None,
) -> Path:
    """Render the normalized ``document`` on the Toolbox and write it to ``output_path``.

    The file is downloaded to a temporary directory next to ``output_path`` and
    moved into place after every check, so a refused, failed or cancelled export
    leaves nothing and keeps a file that was already there.

    Args:
        document (dict): Normalized canonical document that passed the Core's gate, not filtered by profile.
        output_path (Path): Destination file path.
        format_name (str): "txt", "html", "docx" or "pdf_ua"; the profile is the same.
        toolbox (ToolboxConfig): The run's Toolbox configuration.
        recovery_attempts (int): For "pdf_ua", the renders the Toolbox may spend to show as text only the formulas LaTeX refuses; 0 authorizes none, and a value above the capability's limit counts as the limit, with a warning.
        check_cancelled (Callable[[], None] | None): Checked before the call and before the file is put in place; raising aborts the export.
        on_receipt (Callable[[str], None] | None): Receives the ``artifact_id`` of the receipt, the digest of the export's evidence.
        on_warning (Callable[[str], None] | None): Receives each sentence the reader must know about the delivered file, in the current locale.
        object_markers (Mapping[str, str] | None): Word of the markers around each object ("image", "table", "math"), from ``export.markers.object_marker_words``; None marks nothing.

    Returns:
        Path: The output_path where the file was written.

    Raises:
        acessilia_sdk.toolbox.errors.ToolboxError: When the Toolbox cannot render or deliver the file, or answers something other than what was asked.
    """
    content = outbound_document(document, format_name)
    export = _export_of(format_name, recovery_attempts, object_markers)
    lang = content["language"]
    # The content's own identity, so the Toolbox cache is shared by equal
    # documents and the request itself carries no job, plan or document id.
    revision = document_digest(content)

    async def call(destination: Path) -> dict[str, Any]:
        client = make_toolbox_client(export.client, toolbox)
        try:
            with delivery_call(
                client,
                client.capability,
                revision.encode("ascii"),
                toolbox=toolbox,
                options={"format": format_name, "lang": lang}
                | {name: value for name, value in export.options.items() if name != "format_name"},
            ):
                return await client.export(
                    content,
                    destination,
                    revision=revision,
                    lang=lang,
                    use_remote_cache=toolbox.use_remote_cache,
                    **export.options,
                )
        finally:
            await client.close()

    if check_cancelled is not None:
        check_cancelled()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output_path.parent, prefix=".export-") as staging:
        staged = Path(staging) / "file"
        envelope = run_sync(call(staged))
        _check_versions(envelope, rendered=export.rendered)
        if check_cancelled is not None:
            check_cancelled()
        os.replace(staged, output_path)
    result = envelope["document"]
    if export.rendered:
        _report_recovery(result["recovery"], on_warning)
    receipt_id = result["receipt"]["artifact_id"]
    if on_receipt is not None:
        on_receipt(receipt_id)
    provenance = envelope["provenance"]
    logger.info(
        "Toolbox: {} finished ({}, {} bytes, cache_hit={}, {} ms, receipt {})",
        export.client.capability,
        format_name,
        result["artifact"]["size_bytes"],
        provenance.get("cache_hit", False),
        provenance.get("duration_ms", "?"),
        receipt_id,
    )
    return output_path


__all__ = [
    "SUPPORTED_EXPORT_VERSIONS",
    "SUPPORTED_RENDER_VERSIONS",
    "export_canonical",
    "outbound_document",
]
