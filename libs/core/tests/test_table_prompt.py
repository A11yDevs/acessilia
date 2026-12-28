"""The table prompt tells headers from data (#1330)."""

import pytest

from acessilia_core.agents.output_schemas import DataCell
from acessilia_core.agents.prompt_tools import load_region_prompt


@pytest.mark.parametrize("scope", ["none", "col", "colgroup", "row", "rowgroup"])
def test_the_prompt_and_the_schema_say_when_each_scope_applies(scope):
    description = DataCell.model_json_schema()["properties"]["scope"]["description"]

    assert f'scope="{scope}"' in load_region_prompt("regiao_tabela")
    # "col" and "row" alone are also part of "column", "colgroup" and "its row".
    assert ("none for a data cell" if scope == "none" else f"({scope})") in description
