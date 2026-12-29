"""A structured table with no text under it is read again from its image (#1364).

006.pdf, slide 6, is only an image: text recognition delivered 10⁸ as "108" and
10¹⁷ as "1011", in a table whose shape was right, and nobody was told.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from core_config_support import core_config, model_config, toolbox_config, vision_config
from pddl_support import build_element, build_manifest, build_obligation
from table_normalize_support import TableNormalizeRecorder

from acessilia_core.agents.output_schemas import DataOutput
from acessilia_core.manifest.models import BoundingBox, PageDescriptor, Provenance
from acessilia_core.pipeline.enrichment import (
    image_only_tables as module,
    tables as table_stage,
)
from acessilia_core.pipeline.enrichment.image_only_tables import (
    MAX_IMAGE_TABLE_REREADS,
    NO_TEXT_LAYER,
    image_only_tables,
    unread_image_tables,
)
from acessilia_core.pipeline.handlers.tables import _handle_table_enrichment_method
from acessilia_core.pipeline.validators import reading_warnings
from acessilia_core.pipeline.visual_failures import (
    _visual_failures,
    records_visual_failures,
)
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import (
    ToolboxCapabilityNotFound,
    ToolboxError,
    ToolboxInvalidInput,
    ToolboxOperationCancelled,
)

READ = [["Order (m)", "Fact"], ["108m", "distance from the Tena to the Moon"], ["1 m", "height of a child"]]
RIGHT = [["Order (m)", "Fact"], ["10⁸ m", "distance from the Earth to the Moon"], ["1 m", "height of a child"]]


def _table(identifier: str, page: int = 1, rows=READ, **metadata):
    header, *body = rows
    element = build_element(identifier, "table", metadata={
        "table_ast": {
            "header": [{"cells": [{"text": text, "scope": "col"} for text in header]}],
            "body": [{"cells": [{"text": text} for text in row]} for row in body],
        },
        **metadata,
    })
    element.page_number = page
    # Bottom-left origin, as Docling gives it: 100 to 300 points from the top.
    element.provenance = [Provenance(page_number=page, bbox=BoundingBox(
        left=50, top=700, right=550, bottom=500, coord_origin="BOTTOMLEFT"))]
    return element


def _manifest(*tables, media_type="application/pdf"):
    manifest = build_manifest(list(tables), [])
    manifest.source.media_type = media_type
    manifest.pages = [
        PageDescriptor(page_number=page, width=600.0, height=800.0, element_ids=[])
        for page in sorted({table.page_number for table in tables})
    ]
    return manifest


def _spans(monkeypatch, *boxes, error: Exception | None = None):
    """Every page has one span in each of ``boxes``; returns the pages asked for."""
    asked: list[list[int]] = []

    async def fetch(_source, pages, **_kwargs):
        asked.append(pages)
        if error is not None:
            raise error
        lines = [{"spans": [{"text": "x", "bbox": list(box)}]} for box in boxes]
        return {page: {"page_number": page, "lines": lines} for page in pages}

    monkeypatch.setattr(module, "fetch_text_spans", fetch)
    return asked


def _find(manifest, targets=None, visual_review=True):
    return asyncio.run(image_only_tables(
        manifest, Path("/tmp/deck.pdf"), visual_review=visual_review, targets=targets,
        toolbox=toolbox_config(),
    ))


def test_a_table_is_image_only_when_no_text_is_inside_its_box(monkeypatch) -> None:
    # A title above the table and a page number below it are not the table's text.
    asked = _spans(monkeypatch, (60, 20, 300, 60), (500, 760, 520, 780))

    assert _find(_manifest(_table("t-1"), _table("t-2", page=3))) == {
        "t-1": NO_TEXT_LAYER, "t-2": NO_TEXT_LAYER,
    }
    assert asked == [[1, 3]]


def test_a_table_with_text_inside_its_box_is_left_alone(monkeypatch) -> None:
    _spans(monkeypatch, (60, 150, 200, 165))

    assert _find(_manifest(_table("t-1"))) == {}


def test_every_table_of_an_image_is_image_only_without_a_call(monkeypatch) -> None:
    asked = _spans(monkeypatch)

    assert _find(_manifest(_table("t-1"), media_type="image/png")) == {"t-1": NO_TEXT_LAYER}
    assert asked == []


def _cacheable(manifest) -> bool:
    return not records_visual_failures(_visual_failures(manifest))


@pytest.mark.parametrize("error", [ToolboxError("down"), FileNotFoundError("deck.pdf")])
def test_a_text_layer_that_could_not_be_read_keeps_the_run_out_of_the_cache(
    monkeypatch, error
) -> None:
    manifest = _manifest(_table("t-1"))
    _spans(monkeypatch, error=error)

    assert _find(manifest) == {}
    assert not _cacheable(manifest)

    # Once the same call answers, nothing is left to try again.
    _spans(monkeypatch)
    assert _find(manifest) == {"t-1": NO_TEXT_LAYER}
    assert _cacheable(manifest)


@pytest.mark.parametrize(
    "error", [ToolboxCapabilityNotFound("not offered"), ToolboxInvalidInput("refused")]
)
def test_an_answer_that_would_not_change_does_not_block_the_cache(monkeypatch, error) -> None:
    manifest = _manifest(_table("t-1"))
    _spans(monkeypatch, error=error)

    assert _find(manifest) == {}
    assert _cacheable(manifest)


def test_a_cancelled_job_is_not_taken_for_a_failure(monkeypatch) -> None:
    _spans(monkeypatch, error=ToolboxOperationCancelled("cancelled"))

    with pytest.raises(ToolboxOperationCancelled):
        _find(_manifest(_table("t-1")))


def test_what_is_not_looked_for(monkeypatch) -> None:
    asked = _spans(monkeypatch)
    # Read by the model, whether for want of a structure, a bad shape or this reason.
    replaced = _table("t-1", table_linearization_hint="data-agent-structured")
    unstructured = build_element("t-2", "table", text="Order Fact")

    assert _find(_manifest(replaced)) == {}
    assert _find(build_manifest([unstructured], [])) == {}
    assert _find(_manifest(_table("t-1")), targets=frozenset({"other"})) == {}
    assert _find(_manifest(_table("t-1"), media_type="text/html")) == {}
    assert _find(_manifest(_table("t-1")), visual_review=False) == {}
    assert asked == []


def _read_again(monkeypatch, manifest, *readings, named=None):
    """Read the tables ``named`` (all of them by default) as image-only ones.

    The model answers each call with the next of ``readings``, and repeats the last."""
    TableNormalizeRecorder().install(monkeypatch)
    calls = []

    class Agent:
        def __init__(self, **_kwargs):
            pass

        async def process_region(self, **kwargs):
            calls.append(kwargs)
            return readings[min(len(calls), len(readings)) - 1]

    monkeypatch.setattr(table_stage, "DataAgent", Agent)
    sides = []

    def crop(*_args, max_side, **_kwargs):
        sides.append(max_side)
        return b"image", 1

    monkeypatch.setattr(table_stage, "_extract_picture_bytes", crop)
    asyncio.run(table_stage._enrich_table_structures(
        manifest, Path("/tmp/deck.pdf"),
        vision=vision_config(table_visual_review=True, retry_pass_delay_seconds=0),
        toolbox=toolbox_config(), models=model_config(),
        image_only=named if named is not None else {
            element.id: NO_TEXT_LAYER for element in manifest.elements
        },
    ))
    assert set(sides) <= {1280}  # a larger crop only takes longer to read
    return calls


def _reading(rows, **fields):
    return DataOutput(
        kind="table", language="en", confidence=0.9, **fields,
        rows=[{"cells": [{"text": text, "scope": "none" if index else "col"} for text in row]}
              for index, row in enumerate(rows)],
    )


def test_the_reading_from_the_image_replaces_the_recognized_text(monkeypatch) -> None:
    table = _table("t-1")
    manifest = _manifest(table)

    calls = _read_again(monkeypatch, manifest, _reading(RIGHT))

    assert len(calls) == 1
    assert table.metadata["table_ast"]["body"][0]["cells"][0]["text"] == "10⁸ m"
    assert table.metadata["table_review"]["outcome"] == "replaced"
    assert unread_image_tables(manifest) is None


@pytest.mark.parametrize(
    "reading", [None, _reading([["a", "b"], ["another table", "of another page"]])],
    ids=["no answer", "another table"],
)
def test_a_table_that_keeps_the_recognized_text_is_told_to_the_reader(monkeypatch, reading) -> None:
    table = _table("t-1", page=6)
    manifest = _manifest(table)

    _read_again(monkeypatch, manifest, reading)

    assert table.metadata["table_ast"]["body"][0]["cells"][0]["text"] == "108m"
    unread = unread_image_tables(manifest)
    assert unread == {"count": 1, "pages": [6]}
    [warning] = reading_warnings({"sections": [], "metadata": {"pddl_unread_image_tables": unread}})
    assert "6" in warning


def test_a_refused_reading_is_not_asked_three_times(monkeypatch) -> None:
    calls = _read_again(
        monkeypatch, _manifest(_table("t-1")), _reading([["a", "b"], ["another", "table"]])
    )

    assert len(calls) == 1


def test_the_tables_over_the_limit_are_told_to_the_reader(monkeypatch) -> None:
    tables = [_table(f"t-{n}", page=n) for n in range(1, MAX_IMAGE_TABLE_REREADS + 3)]
    manifest = _manifest(*tables)

    calls = _read_again(monkeypatch, manifest, _reading(RIGHT))

    assert len(calls) == MAX_IMAGE_TABLE_REREADS
    assert unread_image_tables(manifest) == {"count": 2, "pages": [11, 12]}


def test_a_reading_that_cannot_be_normalized_is_told_to_the_reader(monkeypatch) -> None:
    table = _table("t-1", page=6)
    manifest = _manifest(table)

    async def refused(*_args, **_kwargs):
        table.metadata["table_read_failure"] = "normalization_rejected"

    monkeypatch.setattr(table_stage._TableReader, "_normalize", refused)
    _read_again(monkeypatch, manifest, _reading(RIGHT))

    unread = unread_image_tables(manifest)
    assert unread == {"count": 1, "pages": [6]}
    assert reading_warnings({"sections": [], "metadata": {"pddl_unread_image_tables": unread}})
    assert table.metadata["table_review"]["attempts"] == 1


def test_a_refused_table_is_not_asked_again_but_an_unanswered_one_is(monkeypatch) -> None:
    refused, unanswered = _table("t-1"), _table("t-2")
    _read_again(monkeypatch, _manifest(refused), _reading([["a", "b"], ["another", "table"]]))
    _read_again(monkeypatch, _manifest(unanswered), None)
    _spans(monkeypatch)

    assert _find(_manifest(refused, unanswered)) == {"t-2": NO_TEXT_LAYER}


def test_the_limit_counts_the_tables_of_an_earlier_run(monkeypatch) -> None:
    tables = [_table(f"t-{n}", page=n) for n in range(1, MAX_IMAGE_TABLE_REREADS + 3)]
    manifest = _manifest(*tables)
    _spans(monkeypatch)
    first = {table.id: NO_TEXT_LAYER for table in tables[2:-1]}  # nine of the twelve
    assert len(_read_again(monkeypatch, manifest, _reading(RIGHT), named=first)) == 9

    named = _find(manifest)
    assert set(named) == {"t-1", "t-2", "t-12"}
    assert len(_read_again(monkeypatch, manifest, _reading(RIGHT), named=named)) == 1
    assert unread_image_tables(manifest) == {"count": 2, "pages": [2, 12]}
    # And a third run has nothing left to ask.
    assert _find(manifest) == {}


def test_an_unanswered_table_goes_before_the_ones_never_asked(monkeypatch) -> None:
    tables = [_table(f"t-{n}", page=n) for n in range(1, MAX_IMAGE_TABLE_REREADS + 2)]
    manifest = _manifest(*tables)
    last = tables[-1]
    _read_again(monkeypatch, manifest, None, named={last.id: NO_TEXT_LAYER})

    _read_again(monkeypatch, manifest, _reading(RIGHT))

    assert last.metadata["table_review"]["outcome"] == "replaced"
    assert unread_image_tables(manifest) == {"count": 1, "pages": [10]}


#: Slide 33 of 006.pdf: the charges are what was misread, so few words match.
IONS = [
    ["ENXOFRE", ""], ["S2-", "Sulfito"], ["SO 4", "Sulfato"], ["SO 2- 3", "Sulfito"],
    ["S2O32 2-", "Tiossulfato"], ["S2O8 2- 8", "Persulfato"], ["S4O6 2- 6", "Tetrationato"],
]
IONS_RIGHT = [
    ["ENXOFRE", ""], ["S²⁻", "Sulfito"], ["SO₄²⁻", "Sulfato"], ["SO₃²⁻", "Sulfito"],
    ["S₂O₃²⁻", "Tiossulfato"], ["S₂O₈²⁻", "Persulfato"], ["S₄O₆²⁻", "Tetracionato"],
]


def test_a_right_reading_that_shares_less_than_half_of_the_words_is_kept(monkeypatch) -> None:
    table = _table("t-1", rows=IONS)

    _read_again(monkeypatch, _manifest(table), _reading(IONS_RIGHT))

    assert table.metadata["table_review"]["outcome"] == "replaced"


def test_the_method_finds_reads_and_reports_the_image_only_tables(monkeypatch) -> None:
    TableNormalizeRecorder().install(monkeypatch)
    _spans(monkeypatch)
    answers = [_reading(RIGHT), _reading([["a", "b"], ["another", "table"]])]

    class Agent:
        def __init__(self, **_kwargs):
            pass

        async def process_region(self, **_kwargs):
            return answers.pop(0)

    monkeypatch.setattr(table_stage, "DataAgent", Agent)
    monkeypatch.setattr(
        table_stage, "_extract_picture_bytes", lambda *_a, **_k: (b"image", 1)
    )
    manifest = _manifest(_table("t-1", page=6), _table("t-2", page=8))
    obligation = build_obligation("enrich-tables", ["t-1", "t-2"], ["table-enrichment"])
    manifest.obligations = [obligation]
    config = core_config(
        vision={"table_visual_review": True, "retry_pass_delay_seconds": 0},
        document={"inline_math_detection": "off"},
    )

    result = _handle_table_enrichment_method(
        manifest, obligation.id, config=config, ports=RunPorts.none()
    )

    assert result.success
    assert unread_image_tables(manifest) == {"count": 1, "pages": [8]}
    assert answers == []


#: Slide 8 of 006.pdf: the second bond of CH₃I has no molecule beside it.
BONDS = [["Molecule", "Bond", "Length"], ["CH3I", "C-H", "0.110"], ["", "C-I", "0.221"], ["ClBr", "Cl-Br", "0.214"]]
BONDS_SHORT = [["Molecule", "Bond", "Length"], ["CH₃I", "C-H", "0.110"], ["ClBr", "Cl-Br", "0.214"]]
BONDS_RIGHT = [["Molecule", "Bond", "Length"], ["CH₃I", "C-H", "0.110"], ["", "C-I", "0.221"], ["ClBr", "Cl-Br", "0.214"]]


#: What the hosted model answered for slide 4 of 006.pdf: one row for each header cell.
ONLY_HEADER = DataOutput(
    kind="table", language="en", confidence=0.99,
    rows=[{"cells": [{"text": text, "header": True, "scope": "colgroup"}]} for text in BONDS[0]],
)


def test_a_reading_with_only_the_header_is_asked_again(monkeypatch) -> None:
    table = _table("t-1", rows=BONDS)
    manifest = _manifest(table)

    calls = _read_again(monkeypatch, manifest, ONLY_HEADER, ONLY_HEADER, _reading(BONDS_RIGHT))

    assert len(calls) == 3
    assert table.metadata["table_ast"]["body"][0]["cells"][0]["text"] == "CH₃I"
    assert unread_image_tables(manifest) is None


def test_a_whole_reading_with_every_cell_marked_as_header_is_kept(monkeypatch) -> None:
    table = _table("t-1", rows=BONDS)
    manifest = _manifest(table)
    marked = DataOutput(
        kind="table", language="en", confidence=0.9,
        rows=[{"cells": [{"text": text, "header": True} for text in row]} for row in BONDS_RIGHT],
    )

    assert len(_read_again(monkeypatch, manifest, marked)) == 1
    assert table.metadata["table_review"]["outcome"] == "replaced"


def test_a_reading_that_lost_a_row_is_asked_once_more(monkeypatch) -> None:
    table = _table("t-1", rows=BONDS)
    manifest = _manifest(table)

    calls = _read_again(monkeypatch, manifest, _reading(BONDS_SHORT), _reading(BONDS_RIGHT))

    assert len(calls) == 2
    body = table.metadata["table_ast"]["body"]
    assert [row["cells"][-1]["text"] for row in body] == ["0.110", "0.221", "0.214"]
    assert unread_image_tables(manifest) is None


def test_a_reading_that_keeps_losing_a_row_does_not_replace_the_table(monkeypatch) -> None:
    table = _table("t-1", rows=BONDS, page=8)
    manifest = _manifest(table)

    calls = _read_again(monkeypatch, manifest, _reading(BONDS_SHORT))

    assert len(calls) == 3
    assert table.metadata["table_ast"]["body"][1]["cells"][2]["text"] == "0.221"
    assert unread_image_tables(manifest) == {"count": 1, "pages": [8]}


NOT_A_TABLE = DataOutput(kind="formula", latex="x", language="en", confidence=0.9)


@pytest.mark.parametrize(("readings", "calls_made", "why"), [
    # Lost rows and too few words: the words decide, and no other reading is asked for.
    ([_reading([["Month", "Sales", "Region"], ["May", "12", "North"]]), _reading(BONDS_RIGHT)], 1, "of its words"),
    ([_reading(BONDS_SHORT), None], 2, "row(s) with text"),
    ([_reading(BONDS_SHORT), NOT_A_TABLE], 2, "row(s) with text"),
    ([ONLY_HEADER], 3, "only the header"),
    ([_reading(BONDS_SHORT), _reading([["Month", "Sales", "Region"], ["May", "12", "North"]])], 2, "of its words"),
    # One without an answer, then the three of the retry pass: the most a table costs.
    ([None, _reading(BONDS_SHORT)], 4, "row(s) with text"),
])
def test_how_many_readings_a_table_gets_before_it_is_kept(monkeypatch, readings, calls_made, why) -> None:
    table = _table("t-1", rows=BONDS, page=8)
    manifest = _manifest(table)

    calls = _read_again(monkeypatch, manifest, *readings)

    assert len(calls) == calls_made
    assert why in table.metadata["table_review"]["why"]
    assert table.metadata["table_review"]["attempts"] == calls_made
    assert table.metadata["table_ast"]["body"][1]["cells"][2]["text"] == "0.221"
    assert unread_image_tables(manifest) == {"count": 1, "pages": [8]}


def test_a_note_recognized_as_a_row_is_not_a_lost_row(monkeypatch) -> None:
    note = "Lengths in nanometers"
    table = _table("t-1", rows=[*BONDS, [note, "", ""]])
    manifest = _manifest(table)

    calls = _read_again(monkeypatch, manifest, _reading(BONDS_RIGHT, notes=[note]))

    assert len(calls) == 1
    assert table.metadata["table_review"]["outcome"] == "replaced"


def test_a_row_read_without_its_empty_cell_keeps_its_columns(monkeypatch) -> None:
    table = _table("t-1", rows=BONDS)
    manifest = _manifest(table)
    read = [BONDS_RIGHT[0], BONDS_RIGHT[1], ["C—I", "0.221"], BONDS_RIGHT[3]]

    calls = _read_again(monkeypatch, manifest, _reading(read))

    assert len(calls) == 1
    [row] = [
        cells for row in table.metadata["table_ast"]["body"]
        if "0.221" in (cells := [cell["text"] for cell in row["cells"]])
    ]
    assert row == ["", "C—I", "0.221"]


def test_a_reading_with_cells_missing_does_not_replace_the_table(monkeypatch) -> None:
    table = _table("t-1", rows=BONDS, page=8)
    manifest = _manifest(table)
    read = [BONDS_RIGHT[0], BONDS_RIGHT[1], ["C—I", "0.227"], BONDS_RIGHT[3]]

    calls = _read_again(monkeypatch, manifest, _reading(read))

    assert len(calls) == 3
    assert "cells missing" in table.metadata["table_review"]["why"]
    assert unread_image_tables(manifest) == {"count": 1, "pages": [8]}
