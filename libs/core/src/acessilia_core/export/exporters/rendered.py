"""The DOCX and PDF/UA exporters, which differ only in the format they ask for."""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from acessilia_core.config import ExportConfig, ToolboxConfig
from acessilia_core.export.pandoc_exporter import export_accessible_document
from acessilia_core.i18n import t
from acessilia_core.logger import logger


class RenderedExporter(Protocol):
    """Exports a canonical document to one format."""

    def __call__(
        self,
        document: dict[str, Any],
        output_path: Path,
        title: str | None = None,
        *,
        export: ExportConfig,
        toolbox: ToolboxConfig,
        check_cancelled: Callable[[], None] | None = None,
        on_receipt: Callable[[str], None] | None = None,
        on_warning: Callable[[str], None] | None = None,
        object_markers: Mapping[str, str] | None = None,
    ) -> Path:
        """Write the file to ``output_path`` and return that path."""


def rendered_exporter(format_name: str, exported_message: str) -> RenderedExporter:
    """The exporter of ``format_name``, which logs ``exported_message`` when it ends."""

    def export_rendered(
        document: dict[str, Any],
        output_path: Path,
        title: str | None = None,
        *,
        export: ExportConfig,
        toolbox: ToolboxConfig,
        check_cancelled: Callable[[], None] | None = None,
        on_receipt: Callable[[str], None] | None = None,
        on_warning: Callable[[str], None] | None = None,
        object_markers: Mapping[str, str] | None = None,
    ) -> Path:
        """Export a canonical document through the Toolbox.

        Args:
            document (dict): The canonical document to export.
            output_path (Path): Destination file path for the rendered output.
            title (str | None): Not used: the document has its own title.
            export (ExportConfig): The run's export configuration, which enables the Toolbox rendering.
            toolbox (ToolboxConfig): The run's Toolbox configuration, which renders it.
            check_cancelled (Callable[[], None] | None): Optional cancellation probe; raising aborts the export.
            on_receipt (Callable[[str], None] | None): Receives the artifact id of the export's receipt.
            on_warning (Callable[[str], None] | None): Receives each sentence the reader must know about the delivered file, in the current locale.
            object_markers (Mapping[str, str] | None): Word of the markers around each object ("image", "table", "math"), from ``export.markers.object_marker_words``; None marks nothing.

        Returns:
            Path: The output_path where the file was written.
        """
        result = export_accessible_document(
            document,
            output_path,
            format_name=format_name,
            title=title,
            profile_name=format_name,
            export=export,
            toolbox=toolbox,
            check_cancelled=check_cancelled,
            on_receipt=on_receipt,
            on_warning=on_warning,
            object_markers=object_markers,
        )
        logger.debug(t(exported_message).format(output_path=output_path))
        return result

    return export_rendered
