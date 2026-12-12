"""A table read in the wrong shape is read again from its image.

006.pdf slide 5 came back with each prefix table collapsed into one row of
ten values per cell, and slide 15 with every cell of the chlorine isotope
table doubled. Both had structure, so the table enrichment never looked at
them again.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from core_config_support import model_config, toolbox_config, vision_config
from pddl_support import build_element as _element, build_manifest as _manifest
from table_normalize_support import TableNormalizeRecorder, fake_table_normalize

from acessilia_core.agents.output_schemas import DataOutput
from acessilia_core.manifest.table_normalize_wire import (
    NormalizeAnswer,
    parse_normalize,
    structured_normalize_request,
)
from acessilia_core.pipeline.enrichment import tables as table_stage
from acessilia_core.pipeline.enrichment.tables import (
    _enrich_table_structures,
    _fold_table_reading,
)
from docstruct.tables.structured import table_ast_from_structured_rows


def _ast(rows: list[list[str]]) -> dict:
    header, *body = rows
    return {
        "header": [{"cells": [{"text": text, "scope": "col"} for text in header]}],
        "body": [{"cells": [{"text": text} for text in row]} for row in body],
    }


#: 006.pdf slide 5, the table of multiples as the extractor read it.
COLLAPSED = [
    ["Prefix", "symbol", "power"],
    [
        "yota zeta exa peta tera giga mega kilo hecto deca",
        "Y Z E P T G M k h da",
        "10^24 10^21 10^18 10^15 10^12 10^9 10^6 10^3 10^2 10^1",
    ],
]

PREFIXES = [
    ("yota", "Y", "10^24"), ("zeta", "Z", "10^21"), ("exa", "E", "10^18"),
    ("peta", "P", "10^15"), ("tera", "T", "10^12"), ("giga", "G", "10^9"),
    ("mega", "M", "10^6"), ("kilo", "k", "10^3"), ("hecto", "h", "10^2"),
    ("deca", "da", "10^1"),
]


@pytest.fixture(autouse=True)
def _capability(monkeypatch) -> TableNormalizeRecorder:
    """The Toolbox capability's stand-in: the stage no longer computes locally."""
    return TableNormalizeRecorder().install(monkeypatch)


def _local_ast(reading: DataOutput) -> dict:
    """The AST core 0.3.x built locally: the behaviour the migration preserves."""
    return table_ast_from_structured_rows(
        [row.cells for row in reading.rows],
        caption=reading.caption,
        notes=reading.notes,
        warnings=reading.warnings,
    )


def _normalized(reading: DataOutput, element_id: str = "t-1") -> NormalizeAnswer:
    """The capability's answer for one reading, through its stand-in."""
    request = structured_normalize_request(
        element_id,
        [[cell.model_dump() for cell in row.cells] for row in reading.rows],
        caption=reading.caption,
        notes=reading.notes,
        warnings=reading.warnings,
    )
    return parse_normalize(
        fake_table_normalize(request), request_id=element_id, verify_linearizable=False
    )


def _reading(rows: list[list[str]]) -> DataOutput:
    return DataOutput(
        kind="table",
        rows=[
            {"cells": [{"text": text, "scope": "col" if index == 0 else "none"} for text in row]}
            for index, row in enumerate(rows)
        ],
        language="pt-BR",
        confidence=0.9,
    )


def _run(monkeypatch, rows, reading, image=b"image", review=True):
    """Enrich a table read as ``rows``; ``reading`` answers every call, or each
    call in turn when it is a list."""
    from acessilia_core.pipeline import orchestrator as pddl_module

    table = _element("t-1", "table", metadata={"table_ast": _ast(rows)})
    manifest = _manifest([table], [])
    calls = []

    class FakeDataAgent:
        def __init__(self, **_kwargs):
            pass

        async def process_region(self, **kwargs):
            calls.append(kwargs)
            if isinstance(reading, list):
                return reading[min(len(calls), len(reading)) - 1]
            return reading

    async def run_inline(function, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(table_stage, "DataAgent", FakeDataAgent)
    monkeypatch.setattr(table_stage, "_extract_picture_bytes", lambda *_args, **_kwargs: (image, 1))
    monkeypatch.setattr(pddl_module.asyncio, "to_thread", run_inline)
    asyncio.run(_enrich_table_structures(manifest, Path("/tmp/deck.pdf"), vision=vision_config(table_visual_review=review), toolbox=toolbox_config(), models=model_config()))
    return table, calls


def _body(table) -> list[list[str]]:
    return [[cell["text"] for cell in row["cells"]] for row in table.metadata["table_ast"]["body"]]


def test_a_collapsed_table_is_replaced_by_its_reading_from_the_image(monkeypatch):
    reading = _reading([["Prefix", "symbol", "power"], *map(list, PREFIXES)])

    table, calls = _run(monkeypatch, COLLAPSED, reading)

    assert len(calls) == 1
    assert len(_body(table)) == 10
    assert _body(table)[0] == ["yota", "Y", "10^24"]
    assert table.metadata["table_review"] == {
        "reason": "collapsed_rows", "outcome": "replaced", "attempts": 1,
    }
    assert table.metadata["table_ast_replaced"] == _ast(COLLAPSED)


def test_a_second_replacement_keeps_the_first_replaced_ast_as_evidence():
    """The original misread AST survives a later accepted replacement (#685).

    Two reason-folds need a restored or external manifest today: an accepted
    replacement cannot be garbled, so the core does not re-flag it. This pins
    the keep-first invariant for that case, even when the reasons differ.
    """
    table = _element("t-1", "table", metadata={"table_ast": _ast(COLLAPSED)})
    first = _reading([["Prefix", "symbol", "power"], *map(list, PREFIXES)])
    second = _reading([["Prefix", "symbol", "power"], ["yotta", "Y", "10^24"]])

    _fold_table_reading(table, first, _normalized(first), 1, "collapsed_rows", 1)
    _fold_table_reading(table, second, _normalized(second), 1, "duplicated_cells", 1)

    assert table.metadata["table_ast_replaced"] == _ast(COLLAPSED)
    assert table.metadata["table_ast"] == _local_ast(second)
    assert table.metadata["table_review"]["reason"] == "duplicated_cells"
    assert table.metadata["table_review"]["attempts"] == 2


def test_a_corrupt_replaced_ast_is_replaced_by_the_real_evidence():
    """A non-AST value in a restored manifest does not become permanent evidence."""
    table = _element(
        "t-1",
        "table",
        metadata={"table_ast": _ast(COLLAPSED), "table_ast_replaced": "not an AST"},
    )

    reading = _reading([["Prefix", "symbol", "power"], ["yota", "Y", "10^24"]])
    _fold_table_reading(table, reading, _normalized(reading), 1, "collapsed_rows", 1)

    assert table.metadata["table_ast_replaced"] == _ast(COLLAPSED)


def test_a_table_with_doubled_cells_is_read_again(monkeypatch):
    doubled = [
        ["Isotopes Isotopes", "Mass (u) Mass (u)", "Abundance (%) Abundance (%)"],
        ["35Cl 35Cl", "34.97 34.97", "75.76 75.76"],
        ["37Cl 37Cl", "36.97 36.97", "24.24 24.24"],
    ]
    reading = _reading(
        [["Isotopes", "Mass (u)", "Abundance (%)"], ["35Cl", "34.97", "75.76"], ["37Cl", "36.97", "24.24"]]
    )

    table, _ = _run(monkeypatch, doubled, reading)

    assert _body(table) == [["35Cl", "34.97", "75.76"], ["37Cl", "36.97", "24.24"]]
    assert table.metadata["table_review"]["reason"] == "duplicated_cells"


@pytest.mark.parametrize(
    "rows, why",
    [
        (COLLAPSED, "misread too: collapsed_rows"),
        ([["Country", "Capital", "Currency"], ["Japan", "Tokyo", "Yen"]], "of its words"),
        # 006.pdf, one try: every cell of the table on a row of its own.
        ([[name] for prefix in PREFIXES for name in prefix], "1 column(s), the table 3"),
        # 006.pdf, another try: the header row and nothing else.
        ([["Prefix", "symbol", "power"], ["yota", "Y", "10^24"]], "keeps only"),
    ],
    ids=["misread-again", "another-table", "one-column", "header-only"],
)
def test_a_reading_that_is_not_the_same_table_read_better_is_not_used(monkeypatch, rows, why):
    table, _ = _run(monkeypatch, COLLAPSED, _reading(rows))

    assert table.metadata["table_ast"] == _ast(COLLAPSED)
    assert table.metadata["table_review"]["outcome"] == "kept"
    assert table.metadata["table_review"]["attempts"] == 3
    assert why in table.metadata["table_review"]["why"]


def test_a_misread_table_gets_another_reading_after_a_bad_one(monkeypatch):
    bad = _reading([["Prefix"], ["symbol"], ["power"]])
    good = _reading([["Prefix", "symbol", "power"], *map(list, PREFIXES)])

    table, calls = _run(monkeypatch, COLLAPSED, [bad, good])

    assert len(calls) == 2
    assert len(_body(table)) == 10
    assert table.metadata["table_review"]["attempts"] == 2


def test_a_misread_table_without_an_image_is_kept_on_record(monkeypatch):
    table, calls = _run(monkeypatch, COLLAPSED, _reading([["a"]]), image=None)

    assert calls == []
    assert table.metadata["table_ast"] == _ast(COLLAPSED)
    assert table.metadata["table_review"] == {
        "reason": "collapsed_rows", "outcome": "kept", "why": "no image of the table",
        "attempts": 0,
    }


def test_a_table_read_well_is_not_read_again(monkeypatch):
    rows = [["Isotope", "Mass"], ["35Cl", "34.97"], ["37Cl", "36.97"]]

    table, calls = _run(monkeypatch, rows, _reading(rows))

    assert calls == []
    assert "table_review" not in table.metadata


def test_the_review_is_off_when_its_config_says_so(monkeypatch):
    table, calls = _run(monkeypatch, COLLAPSED, _reading([["a"]]), review=False)

    assert calls == []
    assert table.metadata["table_ast"] == _ast(COLLAPSED)
