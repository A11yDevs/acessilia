"""Plain-text (TXT) export wrapper around the shared export entry point; the Toolbox renders it."""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from acessilia_core.config import ToolboxConfig
from acessilia_core.export.pandoc_exporter import export_accessible_document
from acessilia_core.i18n import t
from acessilia_core.i18n.log_messages import LOG_TXT_EXPORTED
from acessilia_core.logger import logger


def export_txt(
    document: dict[str, Any],
    output_path: Path,
    title: str | None = None,
    *,
    toolbox: ToolboxConfig,
    check_cancelled: Callable[[], None] | None = None,
    on_receipt: Callable[[str], None] | None = None,
    object_markers: Mapping[str, str] | None = None,
) -> Path:
    """Export a canonical document to plain text.

    Args:
        document (dict): The canonical document to export.
        output_path (Path): Destination file path for the rendered .txt output.
        title (str | None): Not used: the document has its own title.
        toolbox (ToolboxConfig): The run's Toolbox configuration, which renders it.
        check_cancelled (Callable[[], None] | None): Cancellation probe checked before the call and before the file is put in place.
        on_receipt (Callable[[str], None] | None): Receives the artifact id of the export's receipt.
        object_markers (Mapping[str, str] | None): Word of the markers around each object ("image", "table", "math"), from ``export.markers.object_marker_words``; None marks nothing.

    Returns:
        Path: The output_path where the .txt file was written.
    """
    result = export_accessible_document(
        document,
        output_path,
        format_name="txt",
        title=title,
        toolbox=toolbox,
        check_cancelled=check_cancelled,
        on_receipt=on_receipt,
        object_markers=object_markers,
    )
    logger.debug(t(LOG_TXT_EXPORTED).format(output_path=output_path))
    return result
