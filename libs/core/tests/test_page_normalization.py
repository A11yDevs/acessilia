"""Page-cohort goals, selected plans and compatibility with older normalization."""

from __future__ import annotations

import pytest
from pddl_support import build_element, build_manifest, build_obligation
from structure_repair_support import structure_toolbox

from acessilia_core.execution.executor import ExecutorAgent, MethodRegistry
from acessilia_core.execution.models import MethodResult
from acessilia_core.manifest.builder import inspect_document_needs
from acessilia_core.manifest.detectors.text import (
    detect_text_and_formula_normalizations,
)
from acessilia_core.manifest.models import ProcessingManifest, validate_obligation_graph
from acessilia_core.pipeline import document_obligations as steps
from acessilia_core.pipeline.handlers.rescue import _add_restored_needs
from acessilia_core.planning.planner_agent import PlannerAgent


def _element(element_id, *, page=1, text="Already clean.", kind="paragraph"):
    element = build_element(element_id, kind, text=text)
    element.page_number = page
    return element


def test_pages_include_clean_prose_but_never_concatenate_targets():
    elements = [_element("a"), _element("b", text="ﬁ"), _element("c", page=2)]
    before = [item.model_dump() for item in elements]
    candidates = detect_text_and_formula_normalizations(elements)
    assert [[item.id for item in c.targets] for c in candidates] == [["a", "b"], ["c"]]
    assert [c.evidence for c in candidates] == [
        {"scope": "page", "page_number": 1, "elements": 2},
        {"scope": "page", "page_number": 2, "elements": 1},
    ]
    assert [item.model_dump() for item in elements] == before


@pytest.mark.parametrize("kind", ["paragraph", "heading", "title", "list_item", "caption"])
def test_eligible_clean_prose_is_planned_without_a_local_prediction(kind):
    assert len(detect_text_and_formula_normalizations([_element("a", kind=kind)])) == 1


@pytest.mark.parametrize("kind", ["code", "picture", "table", "footnote", "page_header", "page_footer"])
def test_other_element_types_remain_outside_prose_normalization(kind):
    assert detect_text_and_formula_normalizations([_element("a", kind=kind, text="ﬁ")]) == []


@pytest.mark.parametrize("text", [None, ""])
def test_empty_prose_creates_no_page_goal(text):
    assert detect_text_and_formula_normalizations([_element("a", text=text)]) == []


def test_unknown_pages_form_one_cohort_and_large_ids_remain_bounded_and_stable():
    elements = [_element(f"element-{i}-" + "x" * 80, page=None) for i in range(257)]
    _, first = inspect_document_needs(elements)
    _, second = inspect_document_needs(elements)
    goals = [item for item in first if item.kind == "normalize-text"]
    assert len(goals) == 1 and len(goals[0].target_ids) == 257
    assert len(goals[0].id) < 256
    assert goals[0].id == next(item.id for item in second if item.kind == "normalize-text")


def test_a_selected_page_does_not_execute_an_unselected_page():
    elements = [_element("a"), _element("b", page=2)]
    _, obligations = inspect_document_needs(elements)
    manifest = build_manifest(elements, obligations)
    goals = [item for item in obligations if item.kind == "normalize-text"]
    _, plan = PlannerAgent().plan(manifest, selected_roots=[goals[0].id])
    calls = []

    def normalize(working, obligation_id):
        calls.append(next(item.target_ids for item in working.obligations if item.id == obligation_id))
        return MethodResult(success=True, validated=True)

    registry = MethodRegistry()
    registry.register("norm-fix", normalize)
    result, _ = ExecutorAgent(registry).execute(plan, manifest)
    assert calls == [["a"]]
    assert next(item for item in result.obligations if item.id == goals[1].id).status == "candidate"


def test_page_goals_wait_for_all_shared_target_producers(monkeypatch):
    manifest = build_manifest([_element("a"), _element("b")], [])
    _, manifest.obligations = inspect_document_needs(manifest.elements)
    producer = steps.DocumentStep(
        kind="producer", method="norm-fix", obligation_id="producer",
        rationale="Test producer.", applies=lambda element: True,
        pending=lambda manifest: ["b"],
    )
    monkeypatch.setattr(steps, "DOCUMENT_STEPS", (producer,))
    steps.reconcile_document_steps(manifest)
    goal = next(item for item in manifest.obligations if item.kind == "normalize-text")
    assert goal.dependencies == ["producer"]
    _, plan = PlannerAgent().plan(manifest, selected_roots=[goal.id])
    assert [step.obligation_id for step in plan.steps if step.obligation_id] == ["producer", goal.id]
    validate_obligation_graph(manifest)


def test_reconciliation_prunes_ineligible_targets_without_reopening_closed_history(monkeypatch):
    monkeypatch.setattr(steps, "DOCUMENT_STEPS", ())
    elements = [_element("a"), _element("b", kind="formula")]
    open_goal = build_obligation("normalize-text", ["a", "b"], ["norm-fix"])
    closed = open_goal.model_copy(deep=True, update={"id": "history", "status": "satisfied"})
    manifest = build_manifest(elements, [open_goal, closed])
    steps.reconcile_document_steps(manifest)
    assert open_goal.target_ids == ["a"]
    assert closed.target_ids == ["a", "b"] and closed.status == "satisfied"
    elements[0].type = "formula"
    steps.reconcile_document_steps(manifest)
    assert manifest.obligations == [closed]
    validate_obligation_graph(manifest)


def test_older_serialized_per_element_goals_keep_ids_dependencies_and_scope(monkeypatch):
    monkeypatch.setattr(steps, "DOCUMENT_STEPS", ())
    elements = [_element("a"), _element("b")]
    first = build_obligation("normalize-text", ["a"], ["norm-fix"])
    first.status = "satisfied"
    second = first.model_copy(deep=True, update={
        "id": "legacy-second", "target_ids": ["b"], "status": "pending", "dependencies": [first.id],
    })
    old = build_manifest(elements, [first, second])
    restored = ProcessingManifest.model_validate_json(old.model_dump_json())
    steps.reconcile_document_steps(restored, replan=True)
    assert restored.model_dump() == old.model_dump()
    _, plan = PlannerAgent().plan(restored, selected_roots=[second.id])
    assert [step.obligation_id for step in plan.steps if step.obligation_id] == [second.id]


def test_restored_prose_forms_a_new_cohort_without_renormalizing_old_targets():
    old, restored = _element("old"), _element("restored")
    completed = build_obligation("normalize-text", ["old"], ["norm-fix"])
    completed.status = "satisfied"
    manifest = build_manifest([old, restored], [completed])
    _add_restored_needs(
        manifest, [restored], legacy_unicode_repair="off", toolbox=structure_toolbox()
    )
    goals = [item for item in manifest.obligations if item.kind == "normalize-text"]
    assert [(item.target_ids, item.status) for item in goals] == [(["old"], "satisfied"), (["restored"], "candidate")]


def test_restoring_a_heading_recomputes_heading_gaps_through_the_capability_not_from_bootstrap_facts(
    structure_repair,
):
    """RV-06 (#804 F1a): a routed page's lost block was never seen by the
    Toolbox at bootstrap time, so any heading-gap fact it published then is
    already stale once rescue restores a heading here -- Core cannot ask a
    bootstrap-time fact about an element the Toolbox never extracted.
    ``_add_restored_needs`` calls ``_derive_processing_needs`` with no
    ``heading_gap_facts`` by design, not by omission: this locks in that the
    rescue path asks ``document.structure.repair@1``'s ``detect_heading_gaps``
    for the post-splice heading sequence and keeps finding a real gap.
    """
    title = _element("title", kind="title")
    restored = _element("restored-heading", kind="heading")
    restored.hierarchy_level = 3  # a level-3 heading right after a title is a gap
    manifest = build_manifest([title, restored], [])
    _add_restored_needs(
        manifest, [restored], legacy_unicode_repair="off", toolbox=structure_toolbox()
    )
    gaps = [ob for ob in manifest.obligations if ob.kind == "repair-heading-hierarchy"]
    assert [ob.target_ids for ob in gaps] == [["restored-heading"]]


def test_upgrade_replan_keeps_legitimate_history_and_removes_an_obsolete_implicit_edge(monkeypatch):
    registry = tuple(
        steps.DocumentStep(
            kind=kind, method="norm-fix", obligation_id=kind,
            rationale="Upgrade fixture.", applies=lambda element: True,
            pending=lambda manifest: ["a"], predecessors=predecessors,
        )
        for kind, predecessors in (("producer", ()), ("declared", ("producer",)), ("independent", ()))
    )
    monkeypatch.setattr(steps, "DOCUMENT_STEPS", registry)
    obligations = [build_obligation(step.kind, ["a"], ["norm-fix"]) for step in registry]
    for step, obligation in zip(registry, obligations):
        obligation.id = step.kind
        obligation.dependencies = [] if step.kind == "producer" else ["producer"]
    obligations[0].status = "satisfied"
    history = obligations[-1].model_copy(deep=True, update={"id": "closed-history", "status": "satisfied"})
    old = build_manifest([_element("a")], [*obligations, history])
    restored = ProcessingManifest.model_validate_json(old.model_dump_json())
    steps.reconcile_document_steps(restored, replan=True)
    assert {item.id: item.dependencies for item in restored.obligations} == {
        "producer": [], "declared": ["producer"], "independent": [], "closed-history": ["producer"],
    }
    validate_obligation_graph(restored)
