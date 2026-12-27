"""Object markers in the delivered formats (OBJECT_MARKERS_ENABLED).

The Toolbox encloses each picture, table and formula of an export in ``[word]``
and ``[/word]`` paragraphs; this module decides, per job, whether to ask for it
and gives the words in the active locale.
"""
from __future__ import annotations

from acessilia_core.config import ExportConfig
from acessilia_core.i18n import t

#: Canonical English msgid for the marker word of a described picture.
MSG_OBJECT_MARKER_IMAGE: str = "image"
#: Canonical English msgid for the marker word of a table.
MSG_OBJECT_MARKER_TABLE: str = "table"
#: Canonical English msgid for the marker word of a formula.
MSG_OBJECT_MARKER_FORMULA: str = "formula"


def object_markers_enabled(enabled: bool | None, export: ExportConfig) -> bool:
    """Whether markers apply: the job's choice, or the run's default when None.

    One resolver for the delivery and the effective-configuration record
    (#380), so the recorded value cannot disagree with the delivered one.
    """
    return export.object_markers_enabled if enabled is None else enabled


def object_marker_words(enabled: bool | None, export: ExportConfig) -> dict[str, str] | None:
    """The marker word of each canonical block type, or None when nothing is marked.

    ``enabled`` is the job's own choice; None falls back to the run's
    ``ExportConfig.object_markers_enabled``.
    """
    if not object_markers_enabled(enabled, export):
        return None
    return {
        "image": t(MSG_OBJECT_MARKER_IMAGE),
        "table": t(MSG_OBJECT_MARKER_TABLE),
        "math": t(MSG_OBJECT_MARKER_FORMULA),
    }
