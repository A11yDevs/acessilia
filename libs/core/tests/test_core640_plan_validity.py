"""PL-01/05 fixtures against the delivered static 2.4 execution boundary.

Synthetic handler successes below exercise plan validity, not remote result
acceptance or durable logical commitment.
"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
from pddl_support import build_orchestrator

from acessilia_core.execution.binding import validate_binding
from acessilia_core.execution.executor import ExecutionResume
from acessilia_core.execution.models import ExecutionStepResult, MethodResult
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.handlers.review import _handle_human_review_method
from acessilia_core.planning.models import NominalPlan
from acessilia_core.planning.planner_agent import PlannerAgent

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/core640/v1/planning.json").read_text(encoding="utf-8")
)


def _inputs():
    return (
        ProcessingManifest.model_validate(deepcopy(FIXTURE["manifest"])),
        NominalPlan.model_validate(deepcopy(FIXTURE["plan"])),
    )


def test_versioned_plan_keeps_the_complete_original_binding():
    manifest, plan = _inputs()
    original = deepcopy(FIXTURE["manifest"])
    canonical = json.dumps(original, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert hashlib.sha256(canonical.encode()).hexdigest() == plan.manifest_sha256
    assert manifest.model_dump(mode="json", by_alias=True) == original
    planner = PlannerAgent()
    assert planner.domain.name == "acessilia-obligations"
    assert f"obligations@{planner.domain.version}" == FIXTURE["profile"]
    validate_binding(planner.domain, plan, manifest)
    compiled, regenerated = planner.plan(manifest)
    assert compiled.sha256 == plan.problem_sha256
    assert regenerated.model_dump(exclude={"generated_at"}) == plan.model_dump(exclude={"generated_at"})


@pytest.mark.parametrize("case", FIXTURE["binding_changes"], ids=lambda case: case["id"])
def test_changed_manifest_is_rejected_before_any_handler_even_with_identical_projection(case):
    manifest, plan = _inputs()
    payload = manifest.model_dump(mode="json", by_alias=True)
    parent = payload
    for part in case["path"][:-1]:
        parent = parent[part]
    parent[case["path"][-1]] = deepcopy(case["value"])
    changed = ProcessingManifest.model_validate(payload)
    compiled, _ = PlannerAgent().plan(changed)
    assert (compiled.sha256 == plan.problem_sha256) is case["same_projection"]
    executor = build_orchestrator().executor
    calls = []
    executor.registry.register("human-review", lambda *_: calls.append("unauthorized"))
    with pytest.raises(ValueError):
        executor.execute(plan, changed)
    assert calls == []
    assert changed.model_dump(mode="json", by_alias=True) == payload


@pytest.mark.parametrize("field,value", [
    ("name", "another-domain"), ("version", "2.3"),
    ("domain_sha256", "0" * 64), ("description_sha256", "0" * 64),
])
def test_changed_domain_identity_is_rejected_before_execution(field, value):
    manifest, plan = _inputs()
    payload = plan.model_dump(mode="json", by_alias=True)
    payload["domain"][field] = value
    changed = NominalPlan.model_validate(payload)
    with pytest.raises(ValueError):
        build_orchestrator().executor.execute(changed, manifest)


@pytest.mark.parametrize("retarget", [False, True], ids=["expected-effect", "selective-retarget"])
def test_valid_independent_work_continues_after_a_predecessor(retarget):
    manifest, plan = _inputs()
    executor = build_orchestrator().executor
    calls = []

    def synthetic_success(working, obligation_id):
        calls.append(obligation_id)
        if retarget and obligation_id == "o-first":
            working.obligations[1].target_ids = ["c"]
        return MethodResult(success=True, validated=True)

    executor.registry.register("human-review", synthetic_success)
    updated, report = executor.execute(plan, manifest)
    expected = ["o-first", "o-independent"] if retarget else FIXTURE["oracles"]["method_calls"]
    assert calls == expected
    dependent = next(step for step in report.steps if step.obligation_id == "o-dependent")
    assert dependent.status == ("skipped" if retarget else "succeeded")
    assert report.status == ("replan-required" if retarget else "completed")
    assert report.replan_required is retarget
    assert updated.obligations[0].status == updated.obligations[2].status == "satisfied"
    assert manifest.model_dump(mode="json", by_alias=True) == FIXTURE["manifest"]


def test_checkpoint_round_trip_continues_without_repeating_the_completed_predecessor():
    manifest, plan = _inputs()
    executor = build_orchestrator().executor
    calls = []
    snapshots = []

    class Interrupted(BaseException):
        pass

    def success(_working, obligation_id):
        calls.append(obligation_id)
        return MethodResult(success=True, validated=True)

    def interrupt(snapshot):
        snapshots.append(json.loads(json.dumps(snapshot)))
        if len(snapshot["results"]) == 2:
            raise Interrupted

    executor.registry.register("human-review", success)
    with pytest.raises(Interrupted):
        executor.execute(plan, manifest, on_step=interrupt)
    saved = snapshots[-1]
    assert saved["plan_id"] == plan.plan_id
    assert calls == ["o-first"]
    # A fresh executor has no previous in-memory execution state.
    fresh = build_orchestrator().executor
    fresh.registry.register("human-review", success)
    updated, report = fresh.execute(plan, manifest, resume=ExecutionResume(
        manifest=ProcessingManifest.model_validate(saved["manifest"]),
        results=[ExecutionStepResult.model_validate(item) for item in saved["results"]],
        replan_required=saved["replan_required"],
    ))
    assert calls == FIXTURE["oracles"]["method_calls"]
    assert report.status == FIXTURE["oracles"]["completed_status"]
    assert all(item.status == "satisfied" for item in updated.obligations)
    assert [item.index for item in report.steps] == list(range(len(plan.steps)))


def test_real_human_review_does_not_fabricate_success_or_a_durable_pause():
    manifest, _ = _inputs()
    before = manifest.model_dump(mode="json", by_alias=True)
    result = _handle_human_review_method(manifest, "o-first")
    assert result.success is FIXTURE["oracles"]["human_review_success"]
    assert result.validated is FIXTURE["oracles"]["human_review_validated"]
    assert result.message and result.artifacts == []
    assert manifest.model_dump(mode="json", by_alias=True) == before
