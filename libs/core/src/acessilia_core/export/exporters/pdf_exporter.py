"""PDF/UA export wrapper around the shared export entry point; the Toolbox renders it."""

from acessilia_core.export.exporters.rendered import rendered_exporter
from acessilia_core.i18n.log_messages import LOG_PDF_UA_EXPORTED

export_pdf_ua = rendered_exporter("pdf_ua", LOG_PDF_UA_EXPORTED)
