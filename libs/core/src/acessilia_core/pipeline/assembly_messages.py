"""The sentences the assembly of a document may add to it."""

from __future__ import annotations

#: Canonical English msgid for an institutional header read as one paragraph:
#: the logo, then its header lines; the Toolbox fills {lines}.
MSG_LETTERHEAD_TEXT: str = "Logo. {lines}."
#: Canonical English msgid for the scene text an image carries beyond its own
#: description (#398, #653); the Toolbox fills {fragments}. Only the character
#: recognition saw this text, and it can read letters in a photo that has none.
MSG_SCENE_TEXT_IN_PICTURE: str = (
    "Automatic text recognition, not confirmed, read in the image: {fragments}."
)
#: Canonical English msgid for the alt text of a picture the vision model left
#: undescribed; why it was left so goes to the operator, not the reader.
MSG_UNDESCRIBED_PICTURE_ALT: str = "Image without a text description."

#: Shown to the reader and fixed in Portuguese: localizing them is #410's work.
#: ``TABLE_DETECTED`` is also what ``table_ast_has_structured_content`` takes
#: for a table without content; the two must keep agreeing.
IMAGE_WITHOUT_TEXT = "Imagem"
TABLE_DETECTED = "Tabela detectada"
FORMULA_DETECTED = "Formula detectada."
NO_TEXT_IN_DOCUMENT = (
    "Este documento não possui texto extraível. O conteúdo é predominantemente visual"
    " e pode requerer audiodescrição manual."
)
#: The warning beside that sentence, as Docstruct words it.
WARNING_NO_TEXT_IN_DOCUMENT = (
    "Documento sem texto extraivel; seção mínima gerada para manter exportação acessível."
)

#: Canonical English singular/plural msgids for content delivered as it was
#: read although it looks misread, and for where to check it.
MSG_TABLES_WITH_UNEVEN_ROWS: tuple[str, str] = (
    "{count} table was delivered as read, but its rows and columns do not line up: a cell may be under the wrong column.",
    "{count} tables were delivered as read, but their rows and columns do not line up: a cell may be under the wrong column.",
)
MSG_CODE_WITHOUT_INDENTATION: tuple[str, str] = (
    "{count} code block was delivered without indentation, which may have been lost in reading.",
    "{count} code blocks were delivered without indentation, which may have been lost in reading.",
)
MSG_FORMULA_REGIONS_NOT_CHECKED: tuple[str, str] = (
    "{count} region read as a formula could not be checked: it may be a drawing.",
    "{count} regions read as formulas could not be checked: they may be drawings.",
)
MSG_IMAGE_TABLES_NOT_READ_AGAIN: tuple[str, str] = (
    "{count} table that is only an image could not be read again: powers, indices and signs may be wrong.",
    "{count} tables that are only images could not be read again: powers, indices and signs may be wrong.",
)
MSG_CHECK_ORIGINAL_PAGES: tuple[str, str] = (
    "Check page {pages} of the original.",
    "Check pages {pages} of the original.",
)
