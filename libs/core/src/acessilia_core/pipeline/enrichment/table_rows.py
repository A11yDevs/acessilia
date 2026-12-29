"""Whether a new reading of a table has fewer rows with text than the table (#1364).

It counts rows, it does not compare them: a row lost while another is split in two, or
a cell read wrong in a row that is there, does not change the count. The words are
compared by ``table.normalize`` (``compare_reread``), and that comparison stays there.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from typing import Any

from acessilia_core.agents.output_schemas import DataOutput


def _words(cells: list[str]) -> Counter[str]:
    """The words of ``cells``, without case, punctuation or superscript forms."""
    folded = unicodedata.normalize("NFKC", " ".join(cells)).casefold()
    words = ("".join(char for char in word if char.isalnum()) for word in folded.split())
    return Counter(word for word in words if word)


def _take_whole_rows(place: Counter[str], rows: list[Counter[str]]) -> int:
    """How many of ``rows`` are whole inside ``place``; they are removed from ``rows``.

    Each word of ``place`` serves one row, so a row lost cannot hide behind an equal one.
    """
    left = Counter(place)
    taken = [index for index, row in enumerate(rows) if row and row <= left and not left.subtract(row)]
    for index in reversed(taken):
        del rows[index]
    return len(taken)


def missing_rows(table_ast: dict[str, Any], reading: DataOutput) -> tuple[int, int] | None:
    """``(rows of the reading, rows of the table)`` when the reading has fewer.

    Only rows with text count, those of the header and the footer included. A row of the
    table that the reading has somewhere else is not missing: the recognition delivers a
    title or a note as a row, and the model as the caption or a note; and two lines of a
    header may come back as one. Those rows must be there word for word, so a misread
    one makes the reading refused, never accepted.
    """
    table = [
        cells
        for section in ("header", "body", "footer")
        for row in table_ast.get(section) or ()
        if any((cells := [str(cell.get("text") or "").strip() for cell in row.get("cells") or ()]))
    ]
    read = [row for row in reading.table_rows() if any(cell.strip() for cell in row)]
    if len(read) >= len(table):
        return None
    pending = [_words(cells) for cells in table]
    found = sum(max(1, _take_whole_rows(_words(row), pending)) for row in read)
    aside = [reading.caption or "", *reading.notes]
    found += sum(_take_whole_rows(_words([text]), pending) for text in aside)
    return None if found >= len(table) else (found, len(table))
