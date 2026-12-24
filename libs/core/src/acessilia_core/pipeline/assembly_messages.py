"""The sentences the assembly of a document may add to it."""

from __future__ import annotations

#: Canonical English msgid for an institutional header read as one paragraph:
#: the logo, then its header lines; the Toolbox fills {lines}.
MSG_LETTERHEAD_TEXT: str = "Logo. {lines}."
#: Canonical English msgid for the scene text an image carries beyond its own
#: description (#398, #653); the Toolbox fills {fragments}.
MSG_SCENE_TEXT_IN_PICTURE: str = "Text visible in the image: {fragments}."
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
