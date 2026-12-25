"""DOCX export wrapper around the shared export entry point; the Toolbox renders it."""

from acessilia_core.export.exporters.rendered import rendered_exporter
from acessilia_core.i18n.log_messages import LOG_DOCX_EXPORTED

export_docx = rendered_exporter("docx", LOG_DOCX_EXPORTED)
