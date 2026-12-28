"""Structural validation for canonical documents, export profiles and output text.

Core migrated to docstruct.validation (pure, returns structured findings);
this bridge resolves findings through the core's i18n catalog. The msgids are
in ``docstruct.validation``.
"""
from __future__ import annotations

from collections.abc import Collection
from typing import Any

import docstruct.validation as _docstruct_validation
from acessilia_core.i18n import n, t
from acessilia_core.pipeline.assembly_messages import (
    MSG_CHECK_ORIGINAL_PAGES,
    MSG_CODE_WITHOUT_INDENTATION,
    MSG_FORMULA_REGIONS_NOT_CHECKED,
    MSG_IMAGE_TABLES_NOT_READ_AGAIN,
    MSG_TABLES_WITH_UNEVEN_ROWS,
)
from acessilia_sdk.i18n.translation import resolve_findings

__all__ = [
    "validate_canonical_document",
    "validate_export_profile",
    "validate_output_text",
    "audit_canonical_document",
    "reading_warnings",
]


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
    (_docstruct_validation.MSG_TABLE_AST_WIDTH_INCONSISTENT, MSG_TABLES_WITH_UNEVEN_ROWS),
    (_docstruct_validation.MSG_INCONSISTENT_CODE_INDENT, MSG_CODE_WITHOUT_INDENTATION),
)


#: What the run records in the document's metadata, and how the reader is told.
_RUN_WARNINGS = (
    ("pddl_unchecked_formulas", MSG_FORMULA_REGIONS_NOT_CHECKED),
    ("pddl_unread_image_tables", MSG_IMAGE_TABLES_NOT_READ_AGAIN),
)


def reading_warnings(document: dict[str, Any]) -> list[str]:
    """What the document tells its reader to check against the original, with the pages.

    The export gate lets these findings through, so this is the only place the
    reader learns of them. The formula regions nobody checked and the tables that
    keep a text recognized from an image are not in the blocks: the run records
    them in the document's metadata (#1341, #1364).
    """
    findings = _docstruct_validation.audit_canonical_document(document)["WARNING"]
    warnings = []
    for msgid, sentence in _READING_WARNINGS:
        # A table has one finding for each uneven row; it counts once.
        found = {kwargs["block_id"] for finding, kwargs in findings if finding == msgid}
        if not found:
            continue
        warnings.append(_to_check(sentence, len(found), _pages_of(document.get("sections", []), found)))
    metadata = document.get("metadata") or {}
    for key, sentence in _RUN_WARNINGS:
        if found := metadata.get(key):
            warnings.append(_to_check(sentence, found["count"], found["pages"]))
    return warnings


def _to_check(sentence: tuple[str, str], count: int, pages: Collection[int]) -> str:
    """One warning, with the pages where the reader checks it when they are known."""
    warning = n(*sentence, count).format(count=count)
    if pages:
        warning += " " + n(*MSG_CHECK_ORIGINAL_PAGES, len(pages)).format(
            pages=", ".join(map(str, sorted(pages)))
        )
    return warning


def _pages_of(sections: list[dict[str, Any]], block_ids: set[Any]) -> set[int]:
    pages = set()
    for section in sections:
        for block in section.get("blocks", []):
            page = (block.get("source_location") or {}).get("page_number")
            if block.get("id") in block_ids and isinstance(page, int):
                pages.add(page)
        pages |= _pages_of(section.get("children", []), block_ids)
    return pages
