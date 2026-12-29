"""An image-only table is asked for in a short form first, and only kept whole (#370)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from core_config_support import model_config, toolbox_config
from pydantic import ValidationError

from acessilia_core.agents import data_agent as module
from acessilia_core.agents.output_schemas import DataOutput, TableGrid
from acessilia_core.agents.prompt_tools import load_region_prompt
from acessilia_core.pipeline.enrichment.table_rows import table_columns

ROWS = [["Prefix", "Symbol", "Power"], ["yotta", "Y", "10²⁴"], ["deca", "", "10¹"]]


def _grid(**changes) -> dict:
    return {
        "columns": 3, "merged_cells": False, "header_rows": 1, "first_column_header": True,
        "rows": ROWS, "caption": "", "notes": ["a note"], "language": "en", "confidence": 0.9,
        "warnings": [], **changes,
    }


LONG = {
    "kind": "table", "language": "en", "confidence": 0.9,
    "rows": [{"cells": [{"text": "from the long form"}]}],
}


def _agent(monkeypatch, *answers):
    """A data agent whose model gives ``answers`` in order; also the schemas asked for."""
    asked: list[type] = []
    left = list(answers)

    def agent(*, output_schema, **_kwargs):
        def run(**_run):
            asked.append(output_schema)
            answer = left.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return SimpleNamespace(content=answer if isinstance(answer, str) else json.dumps(answer))
        return SimpleNamespace(run=run)

    monkeypatch.setattr(module, "get_agno_model", lambda *_args, **_kwargs: object())
    monkeypatch.setattr(module, "Agent", agent)
    return module.DataAgent(models=model_config(), toolbox=toolbox_config()), asked


def _read(agent, **kwargs):
    return asyncio.run(agent.process_region(b"image", "table", page_num=5, **kwargs))


def test_a_whole_grid_is_the_table_and_the_long_form_is_not_asked_for(monkeypatch) -> None:
    agent, asked = _agent(monkeypatch, _grid())

    reading = _read(agent, min_columns=3)

    assert asked == [TableGrid]
    assert reading.table_rows() == ROWS
    assert (reading.caption, reading.notes, reading.language) == (None, ["a note"], "en")
    header, first, last = reading.rows
    assert [(cell.header, cell.scope) for cell in header.cells] == [(True, "col")] * 3
    for row in (first, last):
        assert [(cell.header, cell.scope) for cell in row.cells] == [
            (True, "row"), (False, "none"), (False, "none")
        ]


def test_a_first_column_of_data_is_not_a_header(monkeypatch) -> None:
    agent, _asked = _agent(monkeypatch, _grid(first_column_header=False, header_rows=0))

    assert not any(cell.header for row in _read(agent, min_columns=3).rows for cell in row.cells)


@pytest.mark.parametrize("answer", [
    # 006.pdf, slide 3: the third column was left out, and the rest looked complete.
    pytest.param(_grid(columns=2, rows=[row[:2] for row in ROWS]), id="a column is missing"),
    pytest.param(_grid(rows=[*ROWS, ["10¹"]]), id="a row is short"),
    pytest.param(_grid(columns=4), id="the count of columns is not that of the rows"),
    pytest.param(_grid(merged_cells=True), id="merged cells"),
    pytest.param(_grid(header_rows=3), id="nothing but headers"),
    pytest.param(_grid(rows=[]), id="no rows"),
    pytest.param('{"columns": 3, "rows": [["Pref', id="cut off"),
])
def test_an_answer_that_is_not_a_whole_grid_is_asked_for_in_the_long_form(
    monkeypatch, answer
) -> None:
    agent, asked = _agent(monkeypatch, answer, LONG)

    assert _read(agent, min_columns=3).table_rows() == [["from the long form"]]
    assert asked == [TableGrid, DataOutput]


def test_a_reading_with_more_columns_than_the_table_is_kept(monkeypatch) -> None:
    # The recognition may have joined two columns; the words are compared later.
    agent, asked = _agent(monkeypatch, _grid())

    assert _read(agent, min_columns=2).table_rows() == ROWS
    assert asked == [TableGrid]


def test_without_a_known_width_only_the_long_form_is_asked_for(monkeypatch) -> None:
    agent, asked = _agent(monkeypatch, LONG)

    assert _read(agent).table_rows() == [["from the long form"]]
    assert asked == [DataOutput]


def test_a_provider_that_failed_is_not_asked_again_for_the_long_form(monkeypatch) -> None:
    agent, asked = _agent(monkeypatch, ConnectionError("provider down"))

    assert _read(agent, min_columns=3) is None
    assert asked == [TableGrid]


def test_the_prompt_asks_for_what_the_schema_has() -> None:
    prompt = load_region_prompt("regiao_tabela_grade")

    for field in TableGrid.model_fields:
        assert field in prompt
    with pytest.raises(ValidationError):
        TableGrid.model_validate(_grid(cells=[]))


def test_the_width_of_a_table_counts_its_merged_cells() -> None:
    assert table_columns({
        "header": [{"cells": [{"text": "a", "colspan": 2}, {"text": "b"}]}],
        "body": [{"cells": [{"text": "1"}, {"text": "2"}]}],
    }) == 3
    assert table_columns({}) == 0
