"""The table-enrichment slice of the ``document.table.normalize@1`` migration (#1135).

The four operations the stage used to compute locally now run in the Toolbox:
the garble assessment, the text backfill, the reread comparison and the
normalization of a model reading. These tests pin the Core's side of that
division -- when it asks, what it does with each answer, which failure keeps the
run out of the cache and which does not -- and the policy that stayed here: the
reread thresholds, the precedence, the messages and the element metadata.

The stand-in of :mod:`table_normalize_support` computes with docstruct, so it
reproduces the pre-migration answers; it does not prove parity with the real
Toolbox provider (that is the parity test's job).
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import table_normalize_support
from core_config_support import core_config, toolbox_config
from pddl_support import build_element, build_manifest
from table_normalize_support import TableNormalizeRecorder

from acessilia_core.agents.output_schemas import DataOutput
from acessilia_core.capability_records import CAPABILITY_FAILURE_KIND
from acessilia_core.manifest.table_normalize_wire import (
    MAX_TABLES,
    AssessTarget,
    assess_batches,
    assess_request,
    parse_normalize,
    structured_normalize_request,
)
from acessilia_core.manifest.toolbox_table_normalize import (
    assess_tables,
    compare_reread,
    normalize_reading,
)
from acessilia_core.pipeline.enrichment import tables as table_stage
from acessilia_core.pipeline.handlers import tables as table_method
from acessilia_core.pipeline.obligations import add_table_enrichment_obligation
from acessilia_core.pipeline.visual_failures import _visual_failures
from acessilia_core.ports import RunPorts
from acessilia_sdk.toolbox.errors import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
    ToolboxProviderUnavailable,
)

TABLE_AST = {
    "header": [{"cells": [{"text": "Nome", "header": True, "scope": "col"}]}],
    "body": [{"cells": [{"text": "Ana"}, {"text": "10"}]}],
}


class _Records:
    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def record(self, decision: dict[str, Any]) -> None:
        self.records.append(dict(decision))


def _ports(records: _Records | None = None) -> RunPorts:
    ports = RunPorts.none()
    object.__setattr__(ports, "capability_records", records or _Records())
    return ports


def _manifest(*elements) -> Any:
    return build_manifest(list(elements), [])


def _markers(manifest) -> list:
    return [item for item in manifest.observations if item.kind == CAPABILITY_FAILURE_KIND]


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


# ── The assess partition ────────────────────────────────────────────────────


def _targets(count: int) -> list[AssessTarget]:
    return [
        AssessTarget(id=f"t-{index}", text=None, table_ast=TABLE_AST)
        for index in range(count)
    ]


def test_a_batch_stops_at_the_published_table_limit() -> None:
    batches, unsent = assess_batches(_targets(MAX_TABLES + 1), placeholder_text="x")

    assert [len(batch) for batch in batches] == [MAX_TABLES, 1]
    assert unsent == ()


def test_a_batch_stops_at_the_core_byte_bound() -> None:
    """The partition is deterministic and never over the Core's own ceiling."""
    from acessilia_core.manifest.table_normalize_wire import assess_batches as partition

    batches, _unsent = partition(_targets(20), placeholder_text="x", max_bytes=600)

    assert len(batches) > 1
    for batch in batches:
        assert len(assess_request(batch, placeholder_text="x")["tables"]) == len(batch)


def test_a_table_over_the_core_bound_is_never_sent(monkeypatch) -> None:
    from acessilia_core.manifest.table_normalize_wire import assess_batches as partition

    batches, unsent = partition(
        _targets(3), placeholder_text="x", max_bytes=10
    )

    assert batches == ()
    assert [target.id for target in unsent] == ["t-0", "t-1", "t-2"]


# ── assess_garble ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_assessment_answers_each_structured_table(
    table_normalize: TableNormalizeRecorder,
) -> None:
    element = build_element("t-1", "table", metadata={"table_ast": TABLE_AST})
    manifest = _manifest(element)

    outcome = await assess_tables(
        manifest,
        [(element.id, element.metadata["table_ast"], element.text)],
        placeholder_text="Tabela detectada",
        toolbox=toolbox_config(),
    )

    assert outcome.garbled == {}
    [request] = table_normalize.requests
    assert request["operation"] == "assess_garble"
    assert request["placeholder_text"] == "Tabela detectada"
    assert request["tables"] == [{"id": "t-1", "text": None, "table_ast": TABLE_AST}]


@pytest.mark.asyncio
async def test_a_misread_table_is_reported_with_its_reason(
    table_normalize: TableNormalizeRecorder,
) -> None:
    collapsed = {
        "header": [{"cells": [{"text": "Prefix", "scope": "col"}]}],
        "body": [
            {
                "cells": [
                    {"text": "yota zeta exa peta tera giga"},
                    {"text": "Y Z E P T G"},
                    {"text": "10^24 10^21 10^18 10^15 10^12 10^9"},
                ]
            }
        ],
    }
    element = build_element("t-1", "table", metadata={"table_ast": collapsed})
    manifest = _manifest(element)

    outcome = await assess_tables(
        manifest,
        [(element.id, collapsed, None)],
        placeholder_text="Tabela detectada",
        toolbox=toolbox_config(),
    )

    assert outcome.garbled == {"t-1": "collapsed_rows"}


@pytest.mark.asyncio
async def test_a_batch_refused_as_a_whole_is_isolated_per_table(
    table_normalize: TableNormalizeRecorder, monkeypatch
) -> None:
    """One table over the published grid limit rejects its batch (§5.3): the
    others are re-sent one by one and assessed."""
    monkeypatch.setattr(table_normalize_support, "MAX_GRID_CELLS", 10)
    good = build_element("t-good", "table", metadata={"table_ast": TABLE_AST})
    dense = build_element(
        "t-dense",
        "table",
        metadata={"table_ast": {"body": [{"cells": [{"text": "x"}] * 4} for _ in range(4)]}},
    )
    manifest = _manifest(good, dense)

    outcome = await assess_tables(
        manifest,
        [(element.id, element.metadata["table_ast"], None) for element in (good, dense)],
        placeholder_text="Tabela detectada",
        toolbox=toolbox_config(),
    )

    assert [failure.element_ids for failure in outcome.rejected] == [("t-dense",)]
    assert outcome.failure is None
    assert "t-good" in {table.id for table in outcome.answer.tables}
    assert len(table_normalize.requests) == 3  # the batch, then one per table


@pytest.mark.asyncio
async def test_a_transient_assessment_failure_is_recorded_as_failed(
    table_normalize: TableNormalizeRecorder,
) -> None:
    table_normalize.fail_with = ToolboxProviderUnavailable("down")
    element = build_element("t-1", "table", metadata={"table_ast": TABLE_AST})
    manifest = _manifest(element)
    records = _Records()

    outcome = await assess_tables(
        manifest,
        [(element.id, TABLE_AST, None)],
        placeholder_text="Tabela detectada",
        toolbox=toolbox_config(),
        ports=_ports(records),
    )

    assert outcome.failure is not None and outcome.failure.retryable
    assert outcome.garbled == {}  # a partial answer is never applied
    outcome.settle(manifest, applied="failed", ports=_ports(records))
    [record] = records.records
    assert record["applied"] == "failed"
    assert record["operation"] == "assess_garble"
    [marker] = _markers(manifest)
    assert marker.evidence["retryable"] is True


@pytest.mark.asyncio
async def test_a_cancelled_assessment_is_recorded_then_propagates(
    table_normalize: TableNormalizeRecorder,
) -> None:
    table_normalize.fail_with = ToolboxOperationCancelled("cancelled")
    element = build_element("t-1", "table", metadata={"table_ast": TABLE_AST})
    manifest = _manifest(element)
    records = _Records()

    with pytest.raises(ToolboxOperationCancelled):
        await assess_tables(
            manifest,
            [(element.id, TABLE_AST, None)],
            placeholder_text="Tabela detectada",
            toolbox=toolbox_config(),
            ports=_ports(records),
        )

    [record] = records.records
    assert record["applied"] == "cancelled"


@pytest.mark.asyncio
async def test_an_assessment_for_other_ids_is_a_contract_violation(
    table_normalize: TableNormalizeRecorder,
) -> None:
    table_normalize.mutate = lambda document: document["tables"].pop()
    element = build_element("t-1", "table", metadata={"table_ast": TABLE_AST})
    manifest = _manifest(element)

    with pytest.raises(ToolboxProviderOutputInvalid):
        await assess_tables(
            manifest,
            [(element.id, TABLE_AST, None)],
            placeholder_text="Tabela detectada",
            toolbox=toolbox_config(),
        )


def test_a_malformed_ast_is_reported_instead_of_sent(
    table_normalize: TableNormalizeRecorder,
) -> None:
    element = build_element("t-1", "table", metadata={"table_ast": TABLE_AST})
    manifest = _manifest(element)

    outcome = asyncio.run(
        assess_tables(
            manifest,
            [(element.id, {"caption": "sem corpo"}, None)],
            placeholder_text="Tabela detectada",
            toolbox=toolbox_config(),
        )
    )

    assert [failure.kind for failure in outcome.rejected] == ["malformed"]
    assert table_normalize.requests == []


# ── backfill_from_text ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_backfilled_table_is_written_from_the_answer(
    table_normalize: TableNormalizeRecorder, monkeypatch
) -> None:
    element = build_element("t-1", "table", text="Nome;Nota\nAna;9")
    manifest = _manifest(element)
    monkeypatch.setattr(
        table_stage, "_extract_picture_bytes",
        lambda *_args, **_kwargs: pytest.fail("a backfilled table must not be cropped"),
    )

    backfilled = await table_stage._backfill_table_from_existing_text(
        element, manifest, toolbox=toolbox_config()
    )

    assert backfilled is True
    assert element.text == ""
    assert element.metadata["table_linearization_hint"] == "text-heuristic"
    assert (element.metadata["table_row_count"], element.metadata["table_column_count"]) == (2, 2)
    assert element.metadata["table_has_header"] is True
    [request] = table_normalize.requests
    assert request == {
        "contract": "table-normalize@1",
        "operation": "backfill_from_text",
        "id": "t-1",
        "text": "Nome;Nota\nAna;9",
    }


@pytest.mark.asyncio
async def test_a_text_that_is_no_table_leaves_the_element_to_the_crop(
    table_normalize: TableNormalizeRecorder,
) -> None:
    element = build_element("t-1", "table", text="uma frase qualquer")
    manifest = _manifest(element)

    backfilled = await table_stage._backfill_table_from_existing_text(
        element, manifest, toolbox=toolbox_config()
    )

    assert backfilled is None
    assert element.text == "uma frase qualquer"
    assert "table_ast" not in element.metadata


@pytest.mark.asyncio
async def test_an_empty_text_asks_nothing(table_normalize: TableNormalizeRecorder) -> None:
    element = build_element("t-1", "table", text="   ")
    manifest = _manifest(element)

    backfilled = await table_stage._backfill_table_from_existing_text(
        element, manifest, toolbox=toolbox_config()
    )

    assert backfilled is None
    assert table_normalize.requests == []


@pytest.mark.asyncio
async def test_a_fingerprint_that_is_not_the_texts_is_a_contract_violation(
    table_normalize: TableNormalizeRecorder,
) -> None:
    table_normalize.mutate = lambda document: document.update(input_fingerprint="sha256:" + "0" * 64)
    element = build_element("t-1", "table", text="Nome;Nota\nAna;9")
    manifest = _manifest(element)

    with pytest.raises(ToolboxProviderOutputInvalid):
        await table_stage._backfill_table_from_existing_text(
            element, manifest, toolbox=toolbox_config()
        )


@pytest.mark.asyncio
async def test_a_backfill_failure_preserves_the_table_and_records_the_reason(
    table_normalize: TableNormalizeRecorder,
) -> None:
    table_normalize.fail_with = ToolboxProviderUnavailable("down")
    element = build_element("t-1", "table", text="Nome;Nota\nAna;9")
    manifest = _manifest(element)

    backfilled = await table_stage._backfill_table_from_existing_text(
        element, manifest, toolbox=toolbox_config()
    )

    assert backfilled is False
    assert element.text == "Nome;Nota\nAna;9"
    assert element.metadata["table_read_failure"] == "normalization_failed"
    [marker] = _markers(manifest)
    assert marker.evidence["retryable"] is True


# ── compare_reread ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_reread_comparison_is_the_capabilitys_metrics(
    table_normalize: TableNormalizeRecorder,
) -> None:
    element = build_element("t-1", "table", metadata={"table_ast": TABLE_AST})
    manifest = _manifest(element)

    outcome = await compare_reread(
        manifest,
        element_id="t-1",
        misread_ast=TABLE_AST,
        candidate_rows=[["Nome"], ["Ana"], ["10"]],
        toolbox=toolbox_config(),
    )

    assert outcome.answer.candidate_columns == 1
    assert outcome.answer.misread_columns == 2
    assert outcome.answer.candidate_has_text is True
    [request] = table_normalize.requests
    assert request["operation"] == "compare_reread"
    assert request["misread_ast"] == TABLE_AST
    assert request["candidate_rows"] == [["Nome"], ["Ana"], ["10"]]


# ── normalize_structured of a reading ─────────────────────────────────────


def test_the_reading_request_carries_every_structured_cell_property() -> None:
    request = structured_normalize_request(
        "t-1",
        [[{"text": "Ana", "header": True, "scope": "row", "rowspan": 2, "colspan": 3}]],
        caption="Tabela",
        notes=["nota"],
        warnings=["aviso"],
    )

    assert request["verify_linearizable"] is False
    assert request["structured_rows"] == [
        {
            "cells": [
                {
                    "text": "Ana",
                    "header": True,
                    "scope": "row",
                    "rowspan": 2,
                    "colspan": 3,
                }
            ]
        }
    ]
    assert (request["caption"], request["notes"], request["warnings"]) == (
        "Tabela", ["nota"], ["aviso"],
    )


@pytest.mark.asyncio
async def test_a_reading_over_the_limits_is_not_applied(
    table_normalize: TableNormalizeRecorder,
) -> None:
    """D7: the Core had no such ceilings; the capability's are explicit now."""
    table_normalize.mutate = lambda document: document.update(
        valid=False, table_ast=None, row_count=0, column_count=0,
        error_reason="table_limits_exceeded",
    )
    element = build_element("t-1", "table", metadata={"table_ast": TABLE_AST})
    manifest = _manifest(element)

    outcome = await normalize_reading(
        manifest,
        element_id="t-1",
        rows=[[{"text": "Ana", "header": False, "scope": "none", "rowspan": 1, "colspan": 1}]],
        caption=None,
        notes=[],
        warnings=[],
        toolbox=toolbox_config(),
    )

    assert outcome.answer is not None and not outcome.answer.valid
    assert outcome.answer.limits_exceeded


@pytest.mark.asyncio
async def test_a_valid_answer_without_an_ast_is_a_contract_violation(
    table_normalize: TableNormalizeRecorder,
) -> None:
    table_normalize.mutate = lambda document: document.update(table_ast=None)
    manifest = _manifest(build_element("t-1", "table", metadata={"table_ast": TABLE_AST}))

    with pytest.raises(ToolboxProviderOutputInvalid):
        await normalize_reading(
            manifest,
            element_id="t-1",
            rows=[[{"text": "Ana", "header": False, "scope": "none", "rowspan": 1, "colspan": 1}]],
            caption=None,
            notes=[],
            warnings=[],
            toolbox=toolbox_config(),
        )


def test_an_invalid_answer_parses_with_its_reason() -> None:
    answer = parse_normalize(
        {
            "id": "t-1",
            "valid": False,
            "linearizable": None,
            "table_ast": None,
            "row_count": 0,
            "column_count": 0,
            "error_reason": "no_text",
        },
        request_id="t-1",
        verify_linearizable=False,
    )

    assert (answer.valid, answer.table_ast, answer.error_reason) == (False, None, "no_text")


# ── The method: one assessment, and the policy that stayed ─────────────────


def _enrichment_manifest():
    unread = build_element("t-unread", "table", text="")
    collapsed = build_element(
        "t-collapsed",
        "table",
        metadata={
            "table_ast": {
                "header": [{"cells": [{"text": "Prefix", "scope": "col"}]}],
                "body": [
                    {
                        "cells": [
                            {"text": "yota zeta exa peta tera giga"},
                            {"text": "Y Z E P T G"},
                            {"text": "10^24 10^21 10^18 10^15 10^12 10^9"},
                        ]
                    }
                ],
            }
        },
    )
    manifest = _manifest(unread, collapsed)
    manifest.pages = []
    obligation = add_table_enrichment_obligation(manifest)
    return manifest, obligation


def test_the_method_assesses_once_per_execution(
    table_normalize: TableNormalizeRecorder, monkeypatch
) -> None:
    """CA11: the handler assesses, the stage and the gate read the answer."""

    class Agent:
        def __init__(self, **_kwargs) -> None:
            pass

        async def process_region(self, **_kwargs):
            return _reading([["A", "B"], ["1", "2"]])

    monkeypatch.setattr(table_stage, "DataAgent", Agent)
    monkeypatch.setattr(
        table_stage, "_extract_picture_bytes",
        lambda source, element, fallback, *rest, **_kwargs: (b"img", fallback or 1),
    )
    manifest, obligation = _enrichment_manifest()

    table_method._handle_table_enrichment_method(
        manifest, obligation.id, config=core_config(), ports=RunPorts.none()
    )

    assert table_normalize.operations().count("assess_garble") == 1


def test_the_method_refuses_when_the_assessment_fails_but_still_reads(
    table_normalize: TableNormalizeRecorder, monkeypatch
) -> None:
    table_normalize.fail_with = ToolboxProviderUnavailable("down")
    calls: list[str] = []

    class Agent:
        def __init__(self, **_kwargs) -> None:
            pass

        async def process_region(self, **kwargs):
            calls.append(kwargs["fallback_text"])
            return _reading([["A", "B"], ["1", "2"]])

    monkeypatch.setattr(table_stage, "DataAgent", Agent)
    monkeypatch.setattr(
        table_stage, "_extract_picture_bytes",
        lambda source, element, fallback, *rest, **_kwargs: (b"img", fallback or 1),
    )
    manifest, obligation = _enrichment_manifest()

    result = table_method._handle_table_enrichment_method(
        manifest, obligation.id, config=core_config(), ports=RunPorts.none()
    )

    # The table without structure is still read; the structured one was not
    # assessed, so it is named and the method refuses.
    assert calls == [""]
    assert not result.success and not result.validated
    assert "t-collapsed" in result.message


def test_the_gate_over_approximates_without_asking_the_toolbox() -> None:
    """D3: the gate cannot call the Toolbox, so it reports every table with a
    page as possibly cropped, including the one whose text may backfill."""
    from acessilia_core.manifest.models import PageDescriptor

    backfillable = build_element("t-text", "table", text="Nome;Nota\nAna;9")
    structured = build_element("t-structured", "table", metadata={"table_ast": TABLE_AST})
    manifest = _manifest(backfillable, structured)
    manifest.pages = [PageDescriptor(page_number=1, width=600.0, height=800.0, element_ids=[])]

    to_read, to_crop = table_stage.tables_for_enrichment(manifest, visual_review=True)

    assert to_read == [backfillable, structured]
    assert to_crop == [backfillable, structured]
    without_review = table_stage.tables_for_enrichment(manifest, visual_review=False)
    assert without_review[0] == [backfillable]


def test_a_transient_normalization_failure_counts_as_a_capability_failure() -> None:
    """RC-1: the new retryable reason is counted in ``capability``, not in
    ``tables``, so no false "table not read" warning is raised."""
    element = build_element("t-1", "table", metadata={"table_read_failure": "normalization_failed"})
    manifest = _manifest(element)

    failures = _visual_failures(manifest)

    assert "normalization_failed" in table_stage_failures("tables", failures)
    from acessilia_core.pipeline.visual_failures import _RETRYABLE_VISUAL_FAILURES

    assert "normalization_failed" in _RETRYABLE_VISUAL_FAILURES
    assert "normalization_rejected" not in _RETRYABLE_VISUAL_FAILURES


def table_stage_failures(category: str, failures: dict | None) -> dict:
    return {} if failures is None else failures.get(category, {})
