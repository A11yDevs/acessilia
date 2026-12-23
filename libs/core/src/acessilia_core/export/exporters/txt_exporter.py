"""Plain-text (TXT) export wrapper around the shared export entry point; the Toolbox renders it."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.export.messages import MSG_DEFAULT_ACCESSIBLE_TITLE
from acessilia_core.export.pandoc_exporter import export_accessible_document
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import LOG_TXT_EXPORTED
from acessilia_core.logger import logger


def export_txt(
    text: str | dict[str, Any],
    output_path: Path,
    title: str | None = None,
    *,
    toolbox: ToolboxConfig,
    check_cancelled: Callable[[], None] | None = None,
    on_receipt: Callable[[str], None] | None = None,
) -> Path:
    """Export a canonical document (or raw markdown/text) to plain text.

    Args:
        text (str | dict): Raw markdown/text or a canonical document mapping to export.
        output_path (Path): Destination file path for the rendered .txt output.
        title (str | None): Document title override; when None the localized default title is used.
        toolbox (ToolboxConfig): The run's Toolbox configuration, which renders it.
        check_cancelled (Callable[[], None] | None): Cancellation probe checked before the call and before the file is put in place.
        on_receipt (Callable[[str], None] | None): Receives the artifact id of the export's receipt.

    Returns:
        Path: The output_path where the .txt file was written.
    """
    result = export_accessible_document(
        text,
        output_path,
        format_name="txt",
        title=title or t(MSG_DEFAULT_ACCESSIBLE_TITLE),
        profile_name="txt",
        toolbox=toolbox,
        check_cancelled=check_cancelled,
        on_receipt=on_receipt,
    )
    logger.debug(t(LOG_TXT_EXPORTED).format(output_path=output_path))
    return result
