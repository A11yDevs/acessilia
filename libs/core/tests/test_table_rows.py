"""Which rows of a table a new reading lost (#1364)."""

from __future__ import annotations

import pytest

from acessilia_core.agents.output_schemas import DataOutput
from acessilia_core.pipeline.enrichment.table_rows import (
    missing_rows,
    short_rows,
    with_empty_cells,
)

HEADER = ["Molecule", "Bond", "Length"]
BODY = [["CH3I", "C-H", "0.110"], ["", "C-I", "0.221"], ["ClBr", "Cl-Br", "0.214"]]
READ = [["CH₃I", "C-H", "0.110"], ["", "C-I", "0.221"], ["ClBr", "Cl-Br", "0.214"]]
NOTE = "Lengths in nanometers"


def _ast(body, header=(), footer=()):
    sections = {"header": header, "body": body, "footer": footer}
    return {
        name: [{"cells": [{"text": text} for text in row]} for row in rows]
        for name, rows in sections.items() if rows
    }


def _reading(rows, **fields):
    return DataOutput(
        kind="table", language="en", confidence=0.9, **fields,
        rows=[{"cells": [{"text": text} for text in row]} for row in rows],
    )


@pytest.mark.parametrize(("table", "reading"), [
    (_ast(BODY, header=[HEADER]), _reading([HEADER, *READ])),
    # The footer comes back as a note, as a row, or was a row and comes back as a note.
    (_ast(BODY, header=[HEADER], footer=[[NOTE]]), _reading([HEADER, *READ], notes=[NOTE])),
    (_ast(BODY, header=[HEADER], footer=[[NOTE]]), _reading([HEADER, *READ, [NOTE, "", ""]])),
    (_ast([HEADER, *BODY, [NOTE, "", ""]]), _reading([HEADER, *READ], notes=[NOTE])),
    (_ast([["Bond lengths", "", ""], HEADER, *BODY]), _reading([HEADER, *READ], caption="Bond lengths")),
    # A header of two lines comes back as one.
    (_ast(BODY, header=[HEADER, ["", "", "(nm)"]]), _reading([["Molecule", "Bond", "Length (nm)"], *READ])),
    # Rows without text do not count.
    (_ast([HEADER, ["", "", ""], *BODY]), _reading([HEADER, *READ])),
])
def test_a_reading_with_every_row_misses_none(table, reading) -> None:
    assert missing_rows(table, reading) is None


@pytest.mark.parametrize(("table", "reading", "counts"), [
    (_ast(BODY, header=[HEADER]), _reading([HEADER, READ[0], READ[2]]), (3, 4)),
    # A note or a caption that was not a row of the table does not stand in for one.
    (_ast(BODY, header=[HEADER]), _reading([HEADER, READ[0], READ[2]], notes=[NOTE], caption="Bonds"), (3, 4)),
    (_ast(BODY, header=[HEADER], footer=[[NOTE]]), _reading([HEADER, READ[0], READ[2]], notes=[NOTE]), (4, 5)),
    # A lost footer is a lost row.
    (_ast(BODY, header=[HEADER], footer=[[NOTE]]), _reading([HEADER, *READ]), (4, 5)),
    # A row of dashes has no word to be found by.
    (_ast([["a", "1"], ["-", "-"], ["b", "2"]]), _reading([["a", "1"], ["b", "2"]]), (2, 3)),
    # One of two equal rows.
    (_ast([["a", "1"], ["a", "1"]]), _reading([["a", "1"]]), (1, 2)),
])
def test_a_missing_row_is_counted(table, reading, counts) -> None:
    assert missing_rows(table, reading) == counts


def test_a_lost_row_beside_a_split_one_is_not_seen() -> None:
    """The limit of a count, stated: the C-I row is gone and another came back as two."""
    split = [HEADER, ["CH₃I", "C-H", ""], ["", "", "0.110"], READ[2]]

    assert missing_rows(_ast(BODY, header=[HEADER]), _reading(split)) is None


#: Slide 8 of 006.pdf as the staging model reads it: the empty cell is left out.
SHORT = ["C—I", "0.221"]


def _texts(reading):
    return reading.table_rows()


def test_a_row_without_its_empty_cell_gets_it_back() -> None:
    reading = _reading([["Table 12-9"], HEADER, READ[0], SHORT, READ[2]])

    filled = with_empty_cells(_ast(BODY, header=[HEADER]), reading)

    assert short_rows(reading) == 1
    assert _texts(filled) == [["Table 12-9"], HEADER, READ[0], ["", *SHORT], READ[2]]
    assert short_rows(filled) == 0


@pytest.mark.parametrize("table", [
    pytest.param(_ast([BODY[0], ["", "C-I", "0.227"]], header=[HEADER]), id="other-texts"),
    pytest.param(_ast([["", "C-I", "0.221"], ["C-I", "", "0.221"]], header=[HEADER]), id="two-places"),
    pytest.param(_ast([["", "", "C-I", "0.221"]]), id="other-width"),
])
def test_a_short_row_whose_place_is_not_known_stays_short(table) -> None:
    reading = _reading([HEADER, READ[0], SHORT])

    assert _texts(with_empty_cells(table, reading)) == _texts(reading)
    assert short_rows(with_empty_cells(table, reading)) == 1


def test_a_row_under_a_merged_cell_is_not_short() -> None:
    reading = _reading([HEADER, READ[0], SHORT])
    reading.rows[1].cells[0].rowspan = 2

    assert short_rows(reading) == 0
    assert with_empty_cells(_ast(BODY, header=[HEADER]), reading) is reading
