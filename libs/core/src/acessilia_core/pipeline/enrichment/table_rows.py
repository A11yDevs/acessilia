"""The rows of a new reading of a table, checked against the table (#1364).

:func:`missing_rows` says whether the reading has fewer rows with text,
:func:`only_header` whether it stopped at the header, and
:func:`short_rows` and :func:`with_empty_cells` find and fill a row that came back
without its empty cells. The first counts rows, it does not compare them: a row lost while another is split in two, or
a cell read wrong in a row that is there, does not change the count. The words are
compared by ``table.normalize`` (``compare_reread``), and that comparison stays there.
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from typing import Any

from acessilia_core.agents.output_schemas import DataCell, DataOutput, DataRow


def _word(text: str) -> str:
    """``text`` without spaces, case, punctuation or superscript forms."""
    return "".join(char for char in unicodedata.normalize("NFKC", text).casefold() if char.isalnum())


def _words(cells: list[str]) -> Counter[str]:
    return Counter(filter(None, map(_word, " ".join(cells).split())))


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


def only_header(table_ast: dict[str, Any], reading: DataOutput) -> bool:
    """Whether the reading stopped at the header of a table that has more.

    Every cell with text is marked as a header, and there are fewer than half of the
    cells with text of the table. The mark alone does not say it: a model may mark
    every cell of a whole table.
    """
    read = [cell for row in reading.rows for cell in row.cells if cell.text.strip()]
    if not read or not all(cell.header or cell.scope != "none" for cell in read):
        return False
    filled = sum(
        bool(str(cell.get("text") or "").strip())
        for section in ("header", "body", "footer")
        for row in table_ast.get(section) or ()
        for cell in row.get("cells") or ()
    )
    return 2 * len(read) < filled


def short_rows(reading: DataOutput) -> int:
    """How many rows have some cells missing, so that the columns of the others are unknown.

    A row of one cell is a title or a section, not a short row. In a reading with cells
    merged down the rows a row may be short and right, and none is counted.
    """
    if any(cell.rowspan != 1 for row in reading.rows for cell in row.cells):
        return 0
    width = max(sum(cell.colspan for cell in row.cells) for row in reading.rows)
    return sum(1 < len(row.cells) and sum(cell.colspan for cell in row.cells) < width for row in reading.rows)


def _places(table_ast: dict[str, Any], width: int) -> dict[tuple[str, ...], set[tuple[int, ...]]]:
    """The columns the texts of each row without merged cells are in, by those texts."""
    places: dict[tuple[str, ...], set[tuple[int, ...]]] = {}
    for section in ("header", "body", "footer"):
        for row in table_ast.get(section) or ():
            cells = row.get("cells") or ()
            merged = any((cell.get("colspan") or 1, cell.get("rowspan") or 1) != (1, 1) for cell in cells)
            if len(cells) != width or merged:
                continue
            texts = {
                index: _word(text) for index, cell in enumerate(cells)
                if (text := str(cell.get("text") or "").strip())
            }
            places.setdefault(tuple(texts.values()), set()).add(tuple(texts))
    return places


def with_empty_cells(table_ast: dict[str, Any], reading: DataOutput) -> DataOutput:
    """``reading`` with the empty cells of a row that it left out, where the table has them.

    A row that starts with an empty cell may come back without it, and its texts would
    then be read under the wrong columns: on 006.pdf, slide 8, "C-I | 0.221" would put
    the bond under "Molecule" and the length under "Bond". The row takes the places the
    same texts have in the table. A row the table has with other texts, or in two ways,
    stays as it was read, and so does a reading with merged cells.
    """
    if not short_rows(reading):
        return reading
    width = max(sum(cell.colspan for cell in row.cells) for row in reading.rows)
    places = _places(table_ast, width)
    rows = []
    for row in reading.rows:
        found = places.get(tuple(_word(cell.text) for cell in row.cells), set())
        if len(found) == 1 and len(row.cells) == sum(cell.colspan for cell in row.cells) < width:
            [filled] = found
            cells = dict(zip(filled, row.cells, strict=True))
            row = DataRow(cells=[cells.get(index) or DataCell(text="") for index in range(width)])
        rows.append(row)
    return reading.model_copy(update={"rows": rows})
