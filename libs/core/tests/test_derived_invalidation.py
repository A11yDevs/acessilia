"""Derived element metadata follows the content it was computed from (#840).

An element's inline-math mark, MathML, speech and normalized LaTeX describe
the text or table AST they were derived from. A handler that rewrites that
content must drop them; a handler that leaves it unchanged must keep them, so
no extra Toolbox or model call is made for an unchanged element.
"""

from __future__ import annotations

import pytest
from pddl_support import NOW, build_element, build_manifest, build_obligation

from acessilia_core.execution.executor import ExecutorAgent, MethodRegistry
from acessilia_core.execution.models import MethodResult
from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.derived import (
    content_revision,
    derived_write_log,
    invalidate_changed_results,
    invalidate_derived_results,
    invalidate_formula_conversions,
    record_derived,
    snapshot_derived_results,
)
from acessilia_core.manifest.models import Obligation
from acessilia_core.pipeline.handlers import text as text_handlers
from acessilia_core.pipeline.handlers.fusion import _adopt_secondary_table
from acessilia_core.planning.domain_bundle import DomainBundle
from acessilia_core.planning.models import DomainIdentity, NominalPlan, PlanStep

SPACING_CALCULO = "C\u00b4 alculo"
CALCULO = "C\u00e1lculo"


def _table(text: str, *, marked: bool = False):
    metadata = {"table_ast": {"body": [{"cells": [{"text": text}]}]}}
    if marked:
        metadata["inline_math_detection"] = {"marked": 1, "unmatched": 0}
    return build_element("t1", "table", metadata=metadata)


def _unicode_obligation() -> Obligation:
    return Obligation(
        id="o-unicode",
        kind="repair-legacy-unicode",
        target_ids=["t1"],
        admissible_methods=["unicode-repair", "human-review"],
        method_costs={"unicode-repair": 5, "human-review": 100},
        rationale="Legacy text needs Unicode repair",
    )


def test_content_revision_tracks_text_and_table_ast() -> None:
    paragraph = build_element("p1", "paragraph", text="before")
    table = _table("before")
    paragraph_revision = content_revision(paragraph)
    table_revision = content_revision(table)

    paragraph.text = "after"
    table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "after"

    assert content_revision(paragraph) != paragraph_revision
    assert content_revision(table) != table_revision


def test_unchanged_content_keeps_derived_results() -> None:
    table = _table(CALCULO, marked=True)
    table.metadata["mathml"] = "<math/>"
    before = content_revision(table)

    changed = invalidate_derived_results(table, before=before)

    assert changed is False
    assert table.metadata["inline_math_detection"] == {"marked": 1, "unmatched": 0}
    assert table.metadata["mathml"] == "<math/>"


def test_changed_content_drops_derived_results() -> None:
    paragraph = build_element(
        "p1",
        "paragraph",
        text="inicial",
        metadata={
            "inline_math_detection": {"marked": 1, "unmatched": 0},
            "mathml": "<math/>",
            "verbalization": "x igual a 1",
            "latex_normalized": "x=1",
            "source": "keep-me",
        },
    )
    before = content_revision(paragraph)

    paragraph.text = "alterado"
    changed = invalidate_derived_results(paragraph, before=before)

    assert changed is True
    for key in (
        "inline_math_detection",
        "mathml",
        "verbalization",
        "latex_normalized",
    ):
        assert key not in paragraph.metadata
    assert paragraph.metadata["source"] == "keep-me"


def test_snapshot_drops_only_stale_results_of_changed_elements() -> None:
    changed = build_element(
        "p1", "paragraph", text="before", metadata={"inline_math_detection": {"marked": 1}}
    )
    unchanged = build_element(
        "p2", "paragraph", text="same", metadata={"inline_math_detection": {"marked": 0}}
    )
    manifest = build_manifest([changed, unchanged], [])
    before = snapshot_derived_results(manifest)

    changed.text = "after"

    invalidated = invalidate_changed_results(manifest, before)

    assert invalidated == {"p1"}
    assert "inline_math_detection" not in changed.metadata
    assert unchanged.metadata["inline_math_detection"] == {"marked": 0}


def test_snapshot_dropping_a_table_mark_flags_it_for_re_marking() -> None:
    table = _table("before", marked=True)
    manifest = build_manifest([table], [])
    before = snapshot_derived_results(manifest)

    table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "after"

    assert invalidate_changed_results(manifest, before) == {"t1"}
    assert "inline_math_detection" not in table.metadata
    assert table.metadata["inline_math_stale"] is True


def test_first_result_on_an_element_outside_the_snapshot_follows_its_revision() -> None:
    table = _table("start")
    manifest = build_manifest([table], [])
    before = snapshot_derived_results(manifest)
    assert "t1" not in before

    with derived_write_log():
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "intermediate"
        table.metadata["inline_math_detection"] = {"marked": 1, "unmatched": 0}
        record_derived(table, "inline_math_detection")
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "final"

        assert invalidate_changed_results(manifest, before) == {"t1"}
    assert "inline_math_detection" not in table.metadata
    assert table.metadata["inline_math_stale"] is True


def test_first_result_on_an_element_outside_the_snapshot_is_kept_for_final_revision() -> None:
    table = _table("start")
    manifest = build_manifest([table], [])
    before = snapshot_derived_results(manifest)

    with derived_write_log():
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "final"
        table.metadata["inline_math_detection"] = {"marked": 1, "unmatched": 0}
        record_derived(table, "inline_math_detection")

        assert invalidate_changed_results(manifest, before) == set()
    assert table.metadata["inline_math_detection"] == {"marked": 1, "unmatched": 0}
    assert "inline_math_stale" not in table.metadata


def test_intermediate_result_is_dropped_when_content_returns_to_its_initial_revision() -> None:
    table = _table("A", marked=True)
    manifest = build_manifest([table], [])
    before = snapshot_derived_results(manifest)

    with derived_write_log():
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "B"
        table.metadata["inline_math_detection"] = {"marked": 2, "unmatched": 0}
        record_derived(table, "inline_math_detection")
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "A"

        assert invalidate_changed_results(manifest, before) == {"t1"}
    assert "inline_math_detection" not in table.metadata
    assert table.metadata["inline_math_stale"] is True


def test_result_rewritten_for_the_initial_revision_is_kept() -> None:
    table = _table("A", marked=True)
    manifest = build_manifest([table], [])
    before = snapshot_derived_results(manifest)

    with derived_write_log():
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "B"
        table.metadata["inline_math_detection"] = {"marked": 2, "unmatched": 0}
        record_derived(table, "inline_math_detection")
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "A"
        table.metadata["inline_math_detection"] = {"marked": 1, "unmatched": 0}
        record_derived(table, "inline_math_detection")

        assert invalidate_changed_results(manifest, before) == set()
    assert table.metadata["inline_math_detection"] == {"marked": 1, "unmatched": 0}
    assert "inline_math_stale" not in table.metadata


def test_inherited_result_survives_a_round_trip_to_the_initial_revision() -> None:
    table = _table("A", marked=True)
    manifest = build_manifest([table], [])
    before = snapshot_derived_results(manifest)

    table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "B"
    table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "A"

    assert invalidate_changed_results(manifest, before) == set()
    assert table.metadata["inline_math_detection"] == {"marked": 1, "unmatched": 0}


def test_snapshot_keeps_a_result_recorded_for_the_final_revision() -> None:
    table = _table("before", marked=True)
    manifest = build_manifest([table], [])
    before = snapshot_derived_results(manifest)

    with derived_write_log():
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "after"
        table.metadata["inline_math_detection"] = dict(
            table.metadata["inline_math_detection"]
        )
        record_derived(table, "inline_math_detection")

        assert invalidate_changed_results(manifest, before) == set()
    assert table.metadata["inline_math_detection"] == {"marked": 1, "unmatched": 0}
    assert "inline_math_stale" not in table.metadata


def test_snapshot_drops_a_result_recorded_before_a_later_content_change() -> None:
    table = _table("before", marked=True)
    manifest = build_manifest([table], [])
    before = snapshot_derived_results(manifest)

    with derived_write_log():
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "intermediate"
        table.metadata["inline_math_detection"] = dict(
            table.metadata["inline_math_detection"]
        )
        record_derived(table, "inline_math_detection")
        table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "final"

        assert invalidate_changed_results(manifest, before) == {"t1"}
    assert "inline_math_detection" not in table.metadata
    assert table.metadata["inline_math_stale"] is True


def test_adopting_identical_content_keeps_the_mark_and_does_not_flag_stale() -> None:
    table = _table("same", marked=True)

    _adopt_secondary_table(
        table,
        {
            "text": "",
            "metadata": {"table_ast": {"body": [{"cells": [{"text": "same"}]}]}},
        },
    )

    assert table.metadata["inline_math_detection"] == {"marked": 1, "unmatched": 0}
    assert "inline_math_stale" not in table.metadata


def test_changed_table_cells_drop_the_inline_math_mark() -> None:
    table = _table(CALCULO, marked=True)
    before = content_revision(table)

    table.metadata["table_ast"]["body"][0]["cells"][0]["text"] = "Calculo"

    assert invalidate_derived_results(table, before=before) is True
    assert "inline_math_detection" not in table.metadata


def test_unicode_repair_drops_the_mark_of_a_table_it_rewrote() -> None:
    table = _table(SPACING_CALCULO, marked=True)
    obligation = _unicode_obligation()
    manifest = build_manifest([table], [obligation])

    result = text_handlers._handle_unicode_repair_method(manifest, obligation.id)

    assert result.success is True
    assert table.metadata["table_ast"]["body"][0]["cells"][0]["text"] == CALCULO
    assert "inline_math_detection" not in table.metadata
    assert table.metadata["inline_math_stale"] is True


def test_formula_variable_change_drops_conversions_but_not_normalization() -> None:
    formula = build_element(
        "f1",
        "formula",
        text="h(12+h)",
        metadata={
            "mathml": "<math/>",
            "verbalization": "h de doze mais h",
            "latex_normalized": "h(12+h)",
        },
    )
    manifest = build_manifest([formula], [])

    invalidate_formula_conversions(manifest)

    assert "mathml" not in formula.metadata
    assert "verbalization" not in formula.metadata
    assert formula.metadata["latex_normalized"] == "h(12+h)"


@pytest.mark.parametrize("element_type", ["paragraph", "table"])
def test_invalidation_is_idempotent_when_content_does_not_change(element_type: str) -> None:
    element = (
        _table(CALCULO, marked=True)
        if element_type == "table"
        else build_element("p1", "paragraph", text=CALCULO, metadata={"mathml": "<math/>"})
    )
    before = content_revision(element)

    assert invalidate_derived_results(element, before=before) is False
    assert invalidate_derived_results(element, before=before) is False
    assert element.metadata["inline_math_detection" if element_type == "table" else "mathml"]


def _single_step_plan(executor: ExecutorAgent, manifest, obligation) -> NominalPlan:
    return NominalPlan(
        plan_id="plan-derived",
        generated_at=NOW,
        manifest_id=manifest.manifest_id,
        manifest_revision=manifest.revision,
        manifest_sha256=json_sha256(
            manifest.model_dump(mode="json", by_alias=True)
        ),
        domain=DomainIdentity(
            name=executor.domain.name,
            version=executor.domain.version,
            domain_sha256=executor.domain.domain_sha256,
            description_sha256=executor.domain.description_sha256,
        ),
        problem_name="derived-invalidation",
        problem_sha256="2" * 64,
        planner="internal",
        selected_obligations=[obligation.id],
        expected_total_cost=5,
        steps=[
            PlanStep(index=0, action="start-job"),
            PlanStep(
                index=1,
                action="execute-obligation",
                obligation_id=obligation.id,
                obligation_kind=obligation.kind,
                method="rewrite",
                expected_cost=5,
            ),
            PlanStep(index=2, action="complete-job"),
        ],
    )


def test_executor_drops_stale_results_a_handler_forgot_to_invalidate() -> None:
    element = build_element(
        "p1",
        "paragraph",
        text="before",
        metadata={
            "inline_math_detection": {"marked": 1, "unmatched": 0},
            "mathml": "<math/>",
        },
    )
    obligation = build_obligation("normalize-text", ["p1"], ["rewrite"])
    obligation.selected = True
    manifest = build_manifest([element], [obligation])
    manifest.status = "planned"

    def rewrite(current, _obligation_id):
        current.elements[0].text = "after"
        return MethodResult(success=True, validated=True)

    registry = MethodRegistry()
    registry.register("rewrite", rewrite)
    executor = ExecutorAgent(registry=registry, domain=DomainBundle.load())

    updated, _report = executor.execute(
        _single_step_plan(executor, manifest, obligation), manifest
    )

    assert updated.elements[0].text == "after"
    assert "inline_math_detection" not in updated.elements[0].metadata
    assert "mathml" not in updated.elements[0].metadata


def test_executor_keeps_a_result_recorded_for_the_final_revision() -> None:
    element = build_element(
        "p1",
        "paragraph",
        text="before",
        metadata={"mathml": "<math/>"},
    )
    obligation = build_obligation("normalize-text", ["p1"], ["rewrite"])
    obligation.selected = True
    manifest = build_manifest([element], [obligation])
    manifest.status = "planned"

    def rewrite(current, _obligation_id):
        current.elements[0].text = "after"
        current.elements[0].metadata["mathml"] = "<math/>"
        record_derived(current.elements[0], "mathml")
        return MethodResult(success=True, validated=True)

    registry = MethodRegistry()
    registry.register("rewrite", rewrite)
    executor = ExecutorAgent(registry=registry, domain=DomainBundle.load())

    updated, _report = executor.execute(
        _single_step_plan(executor, manifest, obligation), manifest
    )

    assert updated.elements[0].metadata["mathml"] == "<math/>"
