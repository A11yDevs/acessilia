"""The DOCX and PDF/UA exporters, which differ only in the format they ask for."""

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from acessilia_core.config import ExportConfig, ToolboxConfig
from acessilia_core.export.messages import MSG_DEFAULT_ACCESSIBLE_TITLE
from acessilia_core.export.pandoc_exporter import export_accessible_document
from acessilia_core.i18n import t
from acessilia_core.logger import logger


class RenderedExporter(Protocol):
    """Exports a canonical document, or raw markdown/text, to one format."""

    def __call__(
        self,
        text: str | dict[str, Any],
        output_path: Path,
        title: str | None = None,
        *,
        export: ExportConfig,
        toolbox: ToolboxConfig,
        check_cancelled: Callable[[], None] | None = None,
        on_receipt: Callable[[str], None] | None = None,
    ) -> Path:
        """Write the file to ``output_path`` and return that path."""


def rendered_exporter(format_name: str, exported_message: str) -> RenderedExporter:
    """The exporter of ``format_name``, which logs ``exported_message`` when it ends."""

    def export_rendered(
        text: str | dict[str, Any],
        output_path: Path,
        title: str | None = None,
        *,
        export: ExportConfig,
        toolbox: ToolboxConfig,
        check_cancelled: Callable[[], None] | None = None,
        on_receipt: Callable[[str], None] | None = None,
    ) -> Path:
        """Export a canonical document (or raw markdown/text) through the Toolbox.

        Args:
            text (str | dict): Raw markdown/text or a canonical document mapping to export.
            output_path (Path): Destination file path for the rendered output.
            title (str | None): Document title override; when empty the localized default title is used.
            export (ExportConfig): The run's export configuration, which enables the Toolbox rendering.
            toolbox (ToolboxConfig): The run's Toolbox configuration, which renders it.
            check_cancelled (Callable[[], None] | None): Optional cancellation probe; raising aborts the export.
            on_receipt (Callable[[str], None] | None): Receives the artifact id of the export's receipt.

        Returns:
            Path: The output_path where the file was written.
        """
        result = export_accessible_document(
            text,
            output_path,
            format_name=format_name,
            title=title or t(MSG_DEFAULT_ACCESSIBLE_TITLE),
            profile_name=format_name,
            export=export,
            toolbox=toolbox,
            check_cancelled=check_cancelled,
            on_receipt=on_receipt,
        )
        logger.debug(t(exported_message).format(output_path=output_path))
        return result

    return export_rendered
