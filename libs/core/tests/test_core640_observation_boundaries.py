"""PL-04 typed observations at an existing boundary; no commitment protocol."""

import json
from pathlib import Path

import pytest
from pddl_support import (
    build_element,
    build_manifest,
    build_obligation,
    build_orchestrator,
)

from acessilia_core.execution.models import MethodResult
from acessilia_core.planning.planner_agent import PlannerAgent
from acessilia_sdk.toolbox import errors

FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures/core640/v1/outcomes.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["id"])
def test_terminal_or_inconclusive_observation_cannot_authorize_implicit_fallback(case):
    obligation = build_obligation("describe-image", ["picture"], ["vision-description", "human-review"])
    obligation.method_costs = {"vision-description": 1, "human-review": 100}
    manifest = build_manifest([build_element("picture", "picture")], [obligation])
    before = manifest.model_dump(mode="json", by_alias=True)
    _, plan = PlannerAgent().plan(manifest)
    executor = build_orchestrator().executor
    exception = getattr(errors, case["exception"])(case["id"])
    calls, fallback, observed = [], [], []

    def receive(working, obligation_id):
        calls.append(obligation_id)
        observed.append(working)
        raise exception

    def alternative(*_args):
        fallback.append(True)
        return MethodResult(success=True, validated=True)

    executor.registry.register("vision-description", receive)
    executor.registry.register("human-review", alternative)
    updated, report = executor.execute(plan, manifest)
    oracle = FIXTURE["oracle"]
    assert len(calls) == oracle["handler_calls"]
    assert len(fallback) == oracle["fallback_calls"]
    failed = observed[0].obligations[0]
    assert failed.status == oracle["obligation_status"]
    assert len(failed.attempts) == oracle["attempts"]
    assert failed.attempts[0].status == oracle["attempt_status"]
    assert case["exception"] in failed.attempts[0].message
    assert report.status == oracle["report_status"]
    assert report.replan_required is oracle["replan_required"]
    assert report.failed_step_index == 1
    assert report.steps[1].message == f"{case['exception']}: {case['id']}"
    assert updated.obligations[0].status == "failed"
    assert observed[0].artifacts == []
    assert manifest.model_dump(mode="json", by_alias=True) == before
