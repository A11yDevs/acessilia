"""What a delivered job tells the person about its files, the same on every channel.

The job status keeps these sentences in ``erros``, in the server's locale; the
web page and the result e-mail show them as they are, and the Telegram bot
recognizes them (:data:`DELIVERY_NOTICES`) to say them in the reader's locale.
None has a placeholder: the cause names internal addresses, so it goes only to
the log.
"""

from acessilia_core.i18n.log_messages import LOG_HTML_TOO_MANY_IMAGES

#: Shown when the package has no DOCX because the export failed.
NOTICE_DOCX_MISSING: str = "The DOCX could not be generated: the package does not include it."
#: Shown when the package has no PDF because the PDF/UA export failed.
NOTICE_PDF_UA_MISSING: str = (
    "The PDF/UA could not be generated, the package's only PDF: the package continues without a PDF."
)
#: Shown when the package has no MP3 because the audio export failed.
NOTICE_MP3_MISSING: str = "The MP3 audio could not be generated: the package does not include it."
#: Shown when the PDF/UA is in the package but the accessibility audit gave no answer.
NOTICE_PDF_UA_NOT_AUDITED: str = (
    "The PDF/UA was delivered without the accessibility audit, which could not be completed."
)

#: Every notice a delivered job may record, in the order the channels list them.
DELIVERY_NOTICES: tuple[str, ...] = (
    LOG_HTML_TOO_MANY_IMAGES,
    NOTICE_DOCX_MISSING,
    NOTICE_PDF_UA_MISSING,
    NOTICE_MP3_MISSING,
    NOTICE_PDF_UA_NOT_AUDITED,
)

#: Canonical English singular/plural msgids for the formulas the PDF/UA shows
#: as LaTeX source: refused one by one, or left as text when the search for
#: the refused ones ended early.
MSG_PDF_UA_FORMULAS_REFUSED: tuple[str, str] = (
    "{count} formula appears as LaTeX source in the PDF/UA, because the PDF renderer refused it.",
    "{count} formulas appear as LaTeX source in the PDF/UA, because the PDF renderer refused them.",
)
MSG_PDF_UA_FORMULAS_LEFT_AS_TEXT: tuple[str, str] = (
    "{count} formula appears as LaTeX source in the PDF/UA: the search for the formulas the PDF renderer "
    "refuses ended early, so it may be a valid one.",
    "{count} formulas appear as LaTeX source in the PDF/UA: the search for the formulas the PDF renderer "
    "refuses ended early, so some of them may be valid.",
)
