"""Export of a canonical document to the target format.

Renders the normalized canonical document after the existing audit, strict schema
validation and export-profile check. The Toolbox renders every format from the
canonical document (docs/adr/0003). Every user-visible error string is resolved through the
active locale strings files via :func:`acessilia_core.i18n.t`, with the canonical English msgid
constants below acting as the single source of truth consumed by scripts/gen_locale_catalogs
for catalog generation.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from jsonschema import ValidationError, validate

from acessilia_core.config import ExportConfig, ToolboxConfig
from acessilia_core.config_helpers import _require_config
from acessilia_core.export.canonical_export import export_canonical
from acessilia_core.export.catalog import DOCX, HTML, PDF_UA, TXT
from acessilia_core.export.messages import (
    MSG_AUDIT_FAILED,
    MSG_CANONICAL_SCHEMA_FAILED,
    MSG_DEFAULT_ACCESSIBLE_TITLE,
    MSG_DOCX_DISABLED,
    MSG_PDF_UA_DISABLED,
    MSG_UNSUPPORTED_EXPORT_FORMAT,
)
from acessilia_core.i18n import t
from acessilia_core.pipeline.canonical_builder import (
    build_canonical_document,
    sanitize_canonical_document,
)
from acessilia_core.pipeline.validators import (
    audit_canonical_document,
    validate_export_profile,
)
from docstruct.export.filters import strip_internal_audit_blocks
from docstruct.validation import validate_against_schema


def _validate_export_schema(document: dict[str, Any]) -> None:
    """Validate normalized, audited input before selection or renderer side effects.

    The packaged schema remains owned by docstruct; Core injects its engine.
    Diagnostics expose the JSON Pointer and keyword, not the document value or
    jsonschema's verbose exception (which embeds the document).
    """
    try:
        validate_against_schema(document, validate)
    except ValidationError as exc:
        pointer = "/" + "/".join(
            str(part).replace("~", "~0").replace("/", "~1") for part in exc.absolute_path
        )
        raise ValueError(t(MSG_CANONICAL_SCHEMA_FAILED).format(
            path=pointer, rule=exc.validator,
        )) from None


def export_accessible_document(
    source_text_or_document: str | dict[str, Any],
    output_path: Path,
    *,
    format_name: str,
    title: str | None = None,
    profile_name: str | None = None,
    export: ExportConfig | None = None,
    toolbox: ToolboxConfig | None = None,
    check_cancelled: Callable[[], None] | None = None,
    on_receipt: Callable[[str], None] | None = None,
) -> Path:
    """Exports a canonical document (or raw markdown/text) to the named format.

    Args:
        source_text_or_document (str | dict): Raw markdown/text or an already-built canonical document mapping to export.
        output_path (Path): Destination file path for the rendered output.
        format_name (str): Target format key: "html", "docx", "pdf_ua" or "txt".
        title (str | None): Document title override; when None the localized default title from MSG_DEFAULT_ACCESSIBLE_TITLE is used.
        profile_name (str | None): Export verbosity profile applied to block filtering and validation; format_name when None, the only one accepted.
        export (ExportConfig | None): The run's export configuration; required for "docx" and "pdf_ua", whose Toolbox rendering it enables.
        toolbox (ToolboxConfig | None): The run's Toolbox configuration; required, because the Toolbox renders every format and enriches the formulas of a text input.
        check_cancelled (Callable[[], None] | None): Cancellation probe; raising aborts the export.
        on_receipt (Callable[[str], None] | None): Receives the artifact id of the export's receipt.

    Returns:
        Path: The output_path where the formatted document was written.

    Raises:
        ValueError: When the deterministic audit reports BLOCKER findings, when the normalized document fails its JSON Schema, when the export profile forbids any block, or when format_name is not a recognized export format; the messages are localized.
        RuntimeError: When format_name is "pdf_ua" or "docx" and the run's ExportConfig disables it.
        TypeError: When no ToolboxConfig is given, or format_name is "pdf_ua" or "docx" and no ExportConfig is given.
        acessilia_sdk.toolbox.errors.ToolboxError: When the Toolbox cannot render or deliver the file.
    """
    document = _ensure_document(
        source_text_or_document, title=title or t(MSG_DEFAULT_ACCESSIBLE_TITLE), toolbox=toolbox
    )

    # Deterministic structural audit before any rendering takes place.
    audit_report = audit_canonical_document(document)
    if audit_report["BLOCKER"]:
        raise ValueError(
            t(MSG_AUDIT_FAILED).format(findings="; ".join(audit_report["BLOCKER"]))
        )

    _validate_export_schema(document)

    profile = profile_name or format_name
    filtered = strip_internal_audit_blocks(document, profile)
    profile_errors = validate_export_profile(profile, filtered)
    if profile_errors:
        raise ValueError("; ".join(profile_errors))

    recovery_attempts = 0
    if format_name in (DOCX.spec.id, PDF_UA.spec.id):
        config = _export_config(export, format_name)
        enabled, disabled_msgid = (
            (config.toolbox_docx_enabled, MSG_DOCX_DISABLED)
            if format_name == DOCX.spec.id
            else (config.toolbox_pdf_ua_enabled, MSG_PDF_UA_DISABLED)
        )
        if not enabled:
            raise RuntimeError(t(disabled_msgid))
        if format_name == PDF_UA.spec.id:
            recovery_attempts = config.toolbox_pdf_ua_math_bisect_budget
    elif format_name not in (HTML.spec.id, TXT.spec.id):
        raise ValueError(t(MSG_UNSUPPORTED_EXPORT_FORMAT).format(format_name=format_name))
    if profile != format_name:
        raise ValueError(t(MSG_UNSUPPORTED_EXPORT_FORMAT).format(format_name=f"{format_name}/{profile}"))
    # The Toolbox applies the same filter; ``filtered`` above is the Core's check.
    return export_canonical(
        document, output_path, format_name=format_name,
        toolbox=_toolbox_config(toolbox, format_name), recovery_attempts=recovery_attempts,
        check_cancelled=check_cancelled, on_receipt=on_receipt,
    )


def _export_config(export: ExportConfig | None, format_name: str) -> ExportConfig:
    """The run's ``ExportConfig``, which a Toolbox-rendered format cannot do without."""
    return _require_config(
        export,
        f"exporting {format_name} needs the run's ExportConfig",
        TypeError,
    )


def _toolbox_config(toolbox: ToolboxConfig | None, format_name: str) -> ToolboxConfig:
    """The run's ``ToolboxConfig``, which a Toolbox-rendered format cannot do without."""
    return _require_config(
        toolbox,
        f"exporting {format_name} needs the run's ToolboxConfig",
        TypeError,
    )


def _ensure_document(
    source_text_or_document: str | dict[str, Any],
    *,
    title: str,
    toolbox: ToolboxConfig | None,
) -> dict[str, Any]:
    """Normalizes the export input into a sanitized canonical document mapping.

    Args:
        source_text_or_document (str | dict): Raw markdown/text or a canonical document mapping passed by the caller.
        title (str): Document title applied when the input is plain text.

    Returns:
        dict: Sanitized canonical document mapping ready for auditing and rendering.
    """
    if isinstance(source_text_or_document, dict):
        return sanitize_canonical_document(source_text_or_document)
    return build_canonical_document(source_text_or_document, title=title, toolbox=toolbox)
