"""PL-06 logical-boundary fixtures (#640): accepted and stale observations.

Test-local fakes only: ``FakeLogicalObserver`` is not a commitment protocol,
key format or store. It orders the real Core contract checks (replay lookup,
then new-consumption binding) and applies a synthetic effect to a manifest
copy. Planning uses the real ``PlannerAgent``; no provider or remote call.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest

from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.observations import (
    CallBinding,
    ObservationBindingMismatch,
    compare_result_deliveries,
    read_correlated_observation,
    validate_new_consumption_binding,
)
from acessilia_core.planning.models import NominalPlan
from acessilia_core.planning.planner_agent import PlannerAgent

TESTS = Path(__file__).parent
PLANNING = json.loads((TESTS / "fixtures/core640/v1/planning.json").read_text(encoding="utf-8"))
ENVELOPES = json.loads(
    (TESTS / "fixtures/core640-pl02/v1/observations.json").read_text(encoding="utf-8")
)["observations"]
OBLIGATION = "o-first"  # synthetic target of the authorized logical work


def _step_obligations(plan: NominalPlan) -> list[str]:
    return [step.obligation_id for step in plan.steps if step.obligation_id]


class FakeLogicalObserver:
    """Counts every semantic effect; the planner call is the only plan source."""

    def __init__(self, manifest: ProcessingManifest, plan: NominalPlan, authorized: CallBinding):
        self.manifest, self.plan, self.authorized = manifest, plan, authorized
        self.decisions: dict[str, str] = {}
        self.recorded: dict[str, object] = {}
        self.effects = 0
        self.plans_generated = 0

    def accept(self, unit: str, payload: dict) -> str:
        observation = read_correlated_observation(payload)
        recorded = self.decisions.get(unit)
        if recorded is not None:
            # Committed replay is answered before current-context checks.
            # Explicit branch, not a bare assert: it survives ``python -O``.
            if compare_result_deliveries(self.recorded[unit], observation) == "conflict":
                return "conflict"  # committed decision and effect are preserved
            return recorded
        validate_new_consumption_binding(
            observation, self.authorized, task_id=observation.task_id,
            operation_id=observation.operation.operation_id,
            authority_id=observation.operation.authority_id,
        )
        next(o for o in self.manifest.obligations if o.id == OBLIGATION).status = "satisfied"
        self.effects += 1
        self.decisions[unit] = "accepted"
        self.recorded[unit] = observation
        self.plan = self._replan()
        return "accepted"

    def _replan(self) -> NominalPlan:
        self.plans_generated += 1
        return PlannerAgent().plan(self.manifest)[1]


def _observer(*, authorized_changes: dict | None = None) -> FakeLogicalObserver:
    manifest = ProcessingManifest.model_validate(deepcopy(PLANNING["manifest"]))
    plan = NominalPlan.model_validate(deepcopy(PLANNING["plan"]))
    call = read_correlated_observation(ENVELOPES["original"]).call.model_dump()
    call.update(authorized_changes or {})
    return FakeLogicalObserver(manifest, plan, CallBinding.model_validate(call))


def test_accepted_observation_changes_symbolic_state_and_yields_one_new_plan_applied_once():
    observer = _observer()
    first_plan = observer.plan
    assert OBLIGATION in _step_obligations(first_plan)

    assert observer.accept("consumption-a", ENVELOPES["original"]) == "accepted"
    new_plan = observer.plan
    assert new_plan.plan_id != first_plan.plan_id
    assert new_plan.manifest_sha256 != first_plan.manifest_sha256
    assert OBLIGATION not in _step_obligations(new_plan)  # accepted effect kept, not repeated
    assert _step_obligations(new_plan) == ["o-dependent", "o-independent"]
    assert (observer.effects, observer.plans_generated) == (1, 1)

    # Immediate replay, a re-delivery with another HTTP attempt, and a late
    # replay after the manifest revision advanced do not apply anything again.
    observer.authorized = CallBinding.model_validate(
        {**observer.authorized.model_dump(), "manifest_revision": 4, "context_fingerprint": "fixture-current-r4"}
    )
    for label in ("original", "replay", "replay"):
        assert observer.accept("consumption-a", ENVELOPES[label]) == "accepted"
    assert (observer.effects, observer.plans_generated) == (1, 1)
    assert observer.plan is new_plan


@pytest.mark.parametrize(
    "changes",
    [
        {"manifest_revision": 4, "context_fingerprint": "fixture-current-r4"},
        {"input_fingerprint": "fixture-crop-changed"},
    ],
    ids=["stale-revision-and-context", "stale-input"],
)
def test_stale_observation_has_no_effect_and_no_plan_change(changes):
    observer = _observer(authorized_changes=changes)
    manifest_before = observer.manifest.model_dump(mode="json", by_alias=True)
    plan_before = observer.plan.model_dump(mode="json", by_alias=True)

    with pytest.raises(ObservationBindingMismatch):
        observer.accept("consumption-a", ENVELOPES["original"])

    assert observer.effects == 0
    assert observer.decisions == {}
    assert observer.plans_generated == 0
    assert observer.manifest.model_dump(mode="json", by_alias=True) == manifest_before
    assert observer.plan.model_dump(mode="json", by_alias=True) == plan_before
    # Not simulated through the executor flag: no execution report exists, and
    # a later valid delivery of the same unit still commits exactly once.
    observer.authorized = _observer().authorized
    assert observer.accept("consumption-a", ENVELOPES["original"]) == "accepted"
    assert (observer.effects, observer.plans_generated) == (1, 1)


def test_conflicting_result_for_a_committed_unit_is_rejected_without_a_new_effect():
    observer = _observer()
    assert observer.accept("consumption-a", ENVELOPES["original"]) == "accepted"
    plan, manifest = observer.plan, observer.manifest.model_dump(mode="json", by_alias=True)

    assert observer.accept("consumption-a", ENVELOPES["conflict"]) == "conflict"

    assert observer.decisions == {"consumption-a": "accepted"}
    assert (observer.effects, observer.plans_generated) == (1, 1)
    assert observer.plan is plan
    assert observer.manifest.model_dump(mode="json", by_alias=True) == manifest
