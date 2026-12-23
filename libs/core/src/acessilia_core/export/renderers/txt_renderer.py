"""Plain-text rendering.

Core migrated to docstruct.export.txt; this module keeps the file-write
contract for existing consumers.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from acessilia_core.i18n import (
    locale_for_user,
    reset_request_locale,
    set_request_locale,
)
from acessilia_core.pipeline.table_ast import linearize_table_for_text
from docstruct.export.txt import _render_block, _render_section, document_to_txt_lines  # noqa: F401


def render_txt(
    document: dict[str, Any], output_path: Path, profile_name: str = "txt"
) -> Path:
    """Renders the canonical document into a plain-text file (see lib for the pure transform)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    token = set_request_locale(locale_for_user(document.get("language")))
    try:
        lines = document_to_txt_lines(
            document,
            profile=profile_name,
            table_linearizer=linearize_table_for_text,
        )
    finally:
        reset_request_locale(token)
    output_path.write_text("\n".join(lines).strip(), encoding="utf-8")
    return output_path
