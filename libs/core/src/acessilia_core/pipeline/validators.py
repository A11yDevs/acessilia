"""Structural validation for canonical documents, export profiles and output text.

Core migrated to docstruct.validation (pure, returns structured findings);
this bridge resolves findings through the backend i18n catalog, keeping the
localized-string contract for existing consumers. The docstruct msgids remain
here only as deprecated compatibility re-exports: import them from
``docstruct.validation`` instead.
"""
from __future__ import annotations

from typing import Any

import docstruct.validation as _docstruct_validation
from acessilia_core._deprecations import _deprecated_attribute
from acessilia_core.i18n import n, t
from acessilia_core.pipeline.assembly_messages import (
    MSG_CHECK_ORIGINAL_PAGES,
    MSG_CODE_WITHOUT_INDENTATION,
    MSG_TABLES_WITH_UNEVEN_ROWS,
)
from acessilia_sdk.i18n.translation import resolve_findings

_DEPRECATED_MSGIDS = (
    "MSG_BLOCK_NOT_ALLOWED_IN_PROFILE",
    "MSG_CANONICAL_DOC_NOT_OBJECT",
    "MSG_DOCUMENT_NO_SECTIONS",
    "MSG_DUPLICATE_ID",
    "MSG_FIELD_MISSING",
    "MSG_HEADING_LEVELS_SKIPPED",
    "MSG_IMAGE_MISSING_ALT",
    "MSG_INCONSISTENT_CODE_INDENT",
    "MSG_INTERNAL_LINK_BROKEN",
    "MSG_MARKDOWN_IN_BLOCK",
    "MSG_MARKDOWN_IN_OUTPUT",
    "MSG_MISSING_FIRST_H1",
    "MSG_MULTIPLE_H1",
    "MSG_NO_ID_PLACEHOLDER",
    "MSG_PROMPT_LEAK_IN_BLOCK",
    "MSG_PROMPT_LEAK_IN_OUTPUT",
    "MSG_SECTIONS_NOT_LIST",
    "MSG_TABLE_AST_CELL_INVALID",
    "MSG_TABLE_AST_CELL_NO_TEXT",
    "MSG_TABLE_AST_INVALID",
    "MSG_TABLE_AST_NO_BODY",
    "MSG_TABLE_AST_ROW_INVALID",
    "MSG_TABLE_AST_ROW_NO_CELLS",
    "MSG_TABLE_AST_SECTION_INVALID",
    "MSG_TABLE_AST_WIDTH_INCONSISTENT",
    "MSG_TABLE_CELL_EMPTY",
    "MSG_TABLE_CELL_NOT_TEXT",
    "MSG_TABLE_COLUMNS_INCONSISTENT",
    "MSG_TABLE_EMPTY",
    "MSG_TABLE_LEGACY_FALLBACK",
    "MSG_TABLE_MISSING_HEADER",
    "MSG_TABLE_ROW_INVALID",
    "MSG_TABLE_ROWS_INVALID",
    "MSG_TECHNICAL_METADATA_IN_TXT",
    "MSG_UNKNOWN_EXPORT_PROFILE",
)
_DEPRECATED: dict[str, Any] = {
    name: getattr(_docstruct_validation, name)
    for name in (*_DEPRECATED_MSGIDS, "Finding")
}

__all__ = [
    "validate_canonical_document",
    "validate_export_profile",
    "validate_output_text",
    "audit_canonical_document",
    "reading_warnings",
    *_DEPRECATED_MSGIDS,
]


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__) | set(_DEPRECATED))


def __getattr__(name: str) -> Any:
    return _deprecated_attribute(__name__, name, "docstruct.validation", _DEPRECATED)


def _resolve(findings: list) -> list[str]:
    return resolve_findings(findings, t)


def validate_canonical_document(document: dict[str, Any]) -> list[str]:
    """Validate a canonical document structure; returns localized error messages."""
    return _resolve(_docstruct_validation.validate_canonical_document(document))


def validate_export_profile(
    profile_name: str,
    document: dict[str, Any],
) -> list[str]:
    """Check block verbosity against the named export profile; localized messages."""
    return _resolve(
        _docstruct_validation.validate_export_profile(profile_name, document)
    )


def validate_output_text(text: str, profile_name: str) -> list[str]:
    """Scan the final exported text for forbidden artifacts; localized messages."""
    return _resolve(_docstruct_validation.validate_output_text(text, profile_name))


def audit_canonical_document(document: dict[str, Any]) -> dict[str, list[str]]:
    """Detailed structural audit (BLOCKER/WARNING); localized messages."""
    report = _docstruct_validation.audit_canonical_document(document)
    return {
        severity: _resolve(findings)
        for severity, findings in report.items()
    }


#: Audit findings on content that is delivered as it was read, and what the
#: document says of each. The other warnings of the audit are not about reading.
_READING_WARNINGS = (
    (_DEPRECATED["MSG_TABLE_AST_WIDTH_INCONSISTENT"], MSG_TABLES_WITH_UNEVEN_ROWS),
    (_DEPRECATED["MSG_INCONSISTENT_CODE_INDENT"], MSG_CODE_WITHOUT_INDENTATION),
)


def reading_warnings(document: dict[str, Any]) -> list[str]:
    """What the document tells its reader to check against the original, with the pages.

    The export gate lets these findings through, so this is the only place the
    reader learns of them.
    """
    findings = _docstruct_validation.audit_canonical_document(document)["WARNING"]
    warnings = []
    for msgid, sentence in _READING_WARNINGS:
        # A table has one finding for each uneven row; it counts once.
        found = {kwargs["block_id"] for finding, kwargs in findings if finding == msgid}
        if not found:
            continue
        warning = n(*sentence, len(found)).format(count=len(found))
        if pages := _pages_of(document.get("sections", []), found):
            warning += " " + n(*MSG_CHECK_ORIGINAL_PAGES, len(pages)).format(
                pages=", ".join(map(str, sorted(pages)))
            )
        warnings.append(warning)
    return warnings


def _pages_of(sections: list[dict[str, Any]], block_ids: set[Any]) -> set[int]:
    pages = set()
    for section in sections:
        for block in section.get("blocks", []):
            page = (block.get("source_location") or {}).get("page_number")
            if block.get("id") in block_ids and isinstance(page, int):
                pages.add(page)
        pages |= _pages_of(section.get("children", []), block_ids)
    return pages
