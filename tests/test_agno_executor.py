from __future__ import annotations

from importlib.util import find_spec

import pytest

from acessilia_core.execution.executor import ExecutorAgent, MethodRegistry
from acessilia_core.execution.models import MethodResult
from acessilia_core.pipeline.handlers.review import _handle_human_review_method
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired
from tests.test_pddl_planning import make_manifest


@pytest.mark.skipif(find_spec("agno") is None, reason="Agno não instalado")
def test_executor_runs_nominal_plan_as_agno_workflow_dry_run():
    manifest = make_manifest()
    _, plan = PlannerAgent().plan(
        manifest,
        selected_roots=["o-describe"],
    )

    resulting_manifest, report = ExecutorAgent().execute(
        plan,
        manifest,
        dry_run=True,
    )

    assert report.status == "dry-run-completed"
    assert [step.status for step in report.steps] == [
        "simulated",
        "simulated",
        "simulated",
        "simulated",
    ]
    assert resulting_manifest == manifest


@pytest.mark.skipif(find_spec("agno") is None, reason="Agno não instalado")
def test_failed_method_is_recorded_and_replanning_uses_alternative():
    manifest = make_manifest()
    _, plan = PlannerAgent().plan(
        manifest,
        selected_roots=["o-describe"],
    )
    registry = MethodRegistry()
    registry.register("human-review", _handle_human_review_method)
    registry.register(
        "docling",
        lambda _manifest, _obligation: MethodResult(
            success=True,
            validated=True,
        ),
    )
    registry.register(
        "vision",
        lambda _manifest, _obligation: MethodResult(
            success=False,
            validated=False,
            message="falha controlada",
        ),
    )

    updated, report = ExecutorAgent(registry).execute(plan, manifest)

    assert report.status == "replan-required"
    described = next(
        item for item in updated.obligations if item.id == "o-describe"
    )
    assert described.status == "pending"
    assert described.attempts[0].method == "vision"

    _, replanned = PlannerAgent().plan(
        updated,
        selected_roots=["o-describe"],
    )
    methods = [
        step.method
        for step in replanned.steps
        if step.obligation_id == "o-describe"
    ]
    assert methods == ["human-review"]


@pytest.mark.skipif(find_spec("agno") is None, reason="Agno não instalado")
def test_handler_exception_is_recorded_as_failed_attempt_and_replan_is_requested():
    manifest = make_manifest()
    _, plan = PlannerAgent().plan(
        manifest,
        selected_roots=["o-describe"],
    )
    registry = MethodRegistry()
    registry.register("human-review", _handle_human_review_method)
    registry.register(
        "docling",
        lambda _manifest, _obligation: MethodResult(
            success=True,
            validated=True,
        ),
    )

    def failing_handler(_manifest, _obligation):
        raise RuntimeError("falha inesperada")

    registry.register("vision", failing_handler)

    updated, report = ExecutorAgent(registry).execute(plan, manifest)

    assert report.status == "replan-required"
    described = next(
        item for item in updated.obligations if item.id == "o-describe"
    )
    assert described.status == "pending"
    assert len(described.attempts) == 1
    assert described.attempts[0].method == "vision"
    assert described.attempts[0].status == "failed"
    assert described.attempts[0].message == "RuntimeError: falha inesperada"


def test_recovery_required_leaves_the_planned_method_unconsumed():
    manifest = make_manifest()
    _, plan = PlannerAgent().plan(manifest, selected_roots=["o-describe"])
    registry = MethodRegistry()
    seen = []
    snapshots = []
    error = ToolboxRecoveryRequired("result_unavailable", http_status=404)

    def uncertain(working, obligation_id):
        seen.append(next(item for item in working.obligations if item.id == obligation_id))
        raise error

    def alternative(*_args):
        pytest.fail("Recovery uncertainty must not authorize an alternative method")

    registry.register("vision", uncertain)
    registry.register("docling", lambda *_args: MethodResult(success=True, validated=True))
    registry.register("human-review", alternative)
    with pytest.raises(ToolboxRecoveryRequired) as raised:
        ExecutorAgent(registry).execute(plan, manifest, on_step=snapshots.append)

    assert raised.value is error  # reason, HTTP status and original traceback survive Agno
    assert len(seen) == 1
    expected = next(item for item in manifest.obligations if item.id == "o-describe")
    assert seen[0].status == expected.status and seen[0].attempts == []
    assert snapshots
    assert all(not snapshot["replan_required"] for snapshot in snapshots)
    assert all(
        result["status"] != "failed"
        for snapshot in snapshots for result in snapshot["results"]
    )
