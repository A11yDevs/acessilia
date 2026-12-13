"""PL-01 (#640): content and context changes under the same id and type during
an execution (``execution.plan_context``).

The fixture (``fixtures/core640/v1/planning.json``) plans ``o-first`` (target
``a``), ``o-dependent`` (target ``b``, depends on ``o-first``) and
``o-independent`` (target ``c``), in that order. Synthetic handler successes
are test doubles for ordinary planned effects; they exercise plan validity,
not remote result acceptance.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest
from pddl_support import build_orchestrator

from acessilia_core.execution.executor import ExecutionResume
from acessilia_core.execution.models import ExecutionStepResult, MethodResult
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.planning.models import NominalPlan

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/core640/v1/planning.json").read_text(encoding="utf-8")
)


def _inputs():
    return (
        ProcessingManifest.model_validate(deepcopy(FIXTURE["manifest"])),
        NominalPlan.model_validate(deepcopy(FIXTURE["plan"])),
    )


def _element(manifest, element_id):
    return next(element for element in manifest.elements if element.id == element_id)


def _content(manifest, element_id):
    _element(manifest, element_id).text = "Rewritten by o-first."


def _context(manifest, element_id):
    _element(manifest, element_id).metadata["region_crop"] = {"sha256": "b" * 64}


def _run(effect, *, target):
    """Run the plan; ``o-first``'s step applies ``effect`` to ``target``."""
    manifest, plan = _inputs()
    executor = build_orchestrator().executor
    calls = []

    def handler(working, obligation_id):
        calls.append(obligation_id)
        if obligation_id == "o-first":
            effect(working, target)
        return MethodResult(success=True, validated=True)

    executor.registry.register("human-review", handler)
    updated, report = executor.execute(plan, manifest)
    return calls, updated, report


def _status(report, obligation_id):
    return next(step.status for step in report.steps if step.obligation_id == obligation_id)


@pytest.mark.parametrize("effect", [_content, _context], ids=["content", "context"])
def test_a_change_by_a_non_predecessor_invalidates_only_the_affected_step(effect):
    calls, updated, report = _run(effect, target="c")
    # o-independent does not depend on o-first: its target is stale.
    assert calls == ["o-first", "o-dependent"]
    assert _status(report, "o-independent") == "skipped"
    assert _status(report, "o-dependent") == "succeeded"
    assert report.status == "replan-required" and report.replan_required
    statuses = {item.id: item.status for item in updated.obligations}
    assert statuses["o-first"] == statuses["o-dependent"] == "satisfied"
    assert statuses["o-independent"] != "satisfied"


@pytest.mark.parametrize("effect", [_content, _context], ids=["content", "context"])
def test_an_expected_predecessor_effect_does_not_invalidate_the_plan(effect):
    calls, updated, report = _run(effect, target="b")
    assert calls == FIXTURE["oracles"]["method_calls"]
    assert report.status == FIXTURE["oracles"]["completed_status"]
    assert not report.replan_required
    assert all(item.status == "satisfied" for item in updated.obligations)


def test_a_context_changed_back_to_the_planned_one_is_not_stale():
    def round_trip(working, element_id):
        element = _element(working, element_id)
        original = element.text
        element.text = "temporary"
        element.text = original

    calls, _, report = _run(round_trip, target="c")
    assert calls == FIXTURE["oracles"]["method_calls"]
    assert report.status == "completed"


def test_the_planning_manifest_is_never_mutated():
    _run(_content, target="c")
    manifest, _ = _inputs()
    assert manifest.model_dump(mode="json", by_alias=True) == FIXTURE["manifest"]


@pytest.mark.parametrize("legacy", [False, True], ids=["recorded", "legacy-checkpoint"])
def test_a_resume_keeps_who_changed_which_target(legacy):
    """Interrupted right after ``o-first``'s step changed ``c``. The execution
    checkpoint records the change, so a fresh executor still invalidates
    ``o-independent``; a checkpoint from before the record does not attribute
    it and continues as before."""
    manifest, plan = _inputs()
    snapshots = []

    class Interrupted(BaseException):
        pass

    def first(working, obligation_id):
        if obligation_id == "o-first":
            _content(working, "c")
        return MethodResult(success=True, validated=True)

    def interrupt(snapshot):
        snapshots.append(json.loads(json.dumps(snapshot)))
        if len(snapshot["results"]) == 2:
            raise Interrupted

    executor = build_orchestrator().executor
    executor.registry.register("human-review", first)
    with pytest.raises(Interrupted):
        executor.execute(plan, manifest, on_step=interrupt)
    saved = snapshots[-1]
    assert saved["context_changes"] == {"c": ["o-first"]}

    calls = []

    def success(_working, obligation_id):
        calls.append(obligation_id)
        return MethodResult(success=True, validated=True)

    fresh = build_orchestrator().executor
    fresh.registry.register("human-review", success)
    _, report = fresh.execute(plan, manifest, resume=ExecutionResume(
        manifest=ProcessingManifest.model_validate(saved["manifest"]),
        results=[ExecutionStepResult.model_validate(item) for item in saved["results"]],
        replan_required=saved["replan_required"],
        context_changes=None if legacy else saved["context_changes"],
    ))
    if legacy:
        assert calls == ["o-dependent", "o-independent"]
        assert report.status == "completed"
    else:
        assert calls == ["o-dependent"]
        assert _status(report, "o-independent") == "skipped"
        assert report.status == "replan-required"
