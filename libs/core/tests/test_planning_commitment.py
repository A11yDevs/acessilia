"""PL-02 logical consumption and commitment policy (#640), on an in-memory port.

The real transaction is ``backend/services/logical_commitment.py``, exercised
by ``tests/test_logical_commitment_store.py``. Here the port is a small
in-memory store with the same contract, so the Core's acceptance order,
identity rules and continuation can be tested alone (the ``core alone`` job).
The Stale Observation case is Maintainer Decision 4 (2026-12-12).
"""

from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

import pytest
from pddl_support import build_element, build_manifest, build_obligation

from acessilia_core.observations import CallBinding, read_correlated_observation
from acessilia_core.planning.commitment import (
    CommitmentLookup,
    CommitmentStoreUnavailable,
    CommittedConsumption,
    ConsumptionRequest,
    ConsumptionResult,
    ConsumptionUnit,
    CurrentContext,
    PlanAuthorization,
    consume_observation,
    decide_continuation,
    reconcile,
)
from acessilia_core.planning.planner_agent import PlannerAgent

ENVELOPES = json.loads(
    (Path(__file__).parent / "fixtures/core640-pl02/v1/observations.json").read_text()
)["observations"]
TASK = "fixture-task"


class MemoryCommitments:
    """The port's contract in memory: one lock is the transaction."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.revisions = {TASK: 0}
        self.records: dict[str, CommittedConsumption] = {}
        self.conflicts: list[dict] = []
        self.fail_lookup = False
        self.lose_ack = False

    def revision(self, task_id):
        return self.revisions[task_id]

    def _find(self, predicate):
        if self.fail_lookup:
            raise CommitmentStoreUnavailable("lookup failed")
        for record in self.records.values():
            if predicate(record):
                return CommitmentLookup("found", record=record)
        return CommitmentLookup("absent")

    def find_by_id(self, task_id, consumption_id):
        return self._find(lambda record: record.consumption_id == consumption_id)

    def find_by_unit(self, task_id, semantic_key):
        return self._find(lambda record: record.semantic_key == semantic_key)

    def commit(self, task_id, record, *, expected_revision):
        with self.lock:
            if any(
                r.consumption_id == record.consumption_id or r.semantic_key == record.semantic_key
                for r in self.records.values()
            ):
                return "duplicate"
            if self.revisions[task_id] != expected_revision:
                return "revision_conflict"
            self.records[record.consumption_id] = record
            self.revisions[task_id] = record.committed_revision
        if self.lose_ack:
            raise CommitmentStoreUnavailable("acknowledgement lost")
        return "committed"

    def record_conflict(self, task_id, consumption_id, semantic_key, evidence):
        self.conflicts.append({"consumption_id": consumption_id, "evidence": evidence})


def observation(label: str = "original", **call_changes):
    payload = copy.deepcopy(ENVELOPES[label])
    payload["call"].update(call_changes)
    return read_correlated_observation(payload)


def unit_for(obs, **changes) -> ConsumptionUnit:
    call = obs.call
    fields = {
        "task_id": obs.task_id,
        "effect_kind": "formula.latex",
        "target_id": call.target_id,
        "capability_id": call.capability_id,
        "capability_version": call.capability_version,
        "input_fingerprint": call.input_fingerprint,
        "context_fingerprint": call.context_fingerprint,
        **changes,
    }
    return ConsumptionUnit(**fields)


def request_for(obs, consumption_id="consumption-a", unit=None) -> ConsumptionRequest:
    unit = unit or unit_for(obs)
    return ConsumptionRequest(
        consumption_id=consumption_id,
        unit=unit,
        observation=obs,
        effect={"target_id": unit.target_id, "latex": obs.outcome.payload["latex"]},
        progress={"satisfied": [unit.target_id]},
    )


def context_for(store, *units, calls=None, plan_id="plan-1", basis=None) -> CurrentContext:
    revision = store.revision(TASK)
    return CurrentContext(
        task_id=TASK,
        revision=revision,
        plan=PlanAuthorization(
            plan_id=plan_id, step_index=1,
            basis_revision=revision if basis is None else basis,
            units=frozenset(unit.semantic_key() for unit in units),
        ),
        calls=calls if calls is not None else {u.target_id: observation().call for u in units},
    )


def accepted(store) -> tuple[ConsumptionRequest, ConsumptionResult]:
    request = request_for(observation())
    result = consume_observation(store, request, context_for(store, request.unit))
    assert result.kind == "accepted"
    return request, result


# --- identity --------------------------------------------------------------


def test_semantic_key_ignores_plan_operation_attempt_result_and_obligation():
    original, replay, conflict = (observation(label) for label in ("original", "replay", "conflict"))
    assert original.operation.attempt_id != replay.operation.attempt_id
    keys = {unit_for(obs).semantic_key() for obs in (original, replay, conflict)}
    assert len(keys) == 1
    assert unit_for(original, obligation_id="o-1").semantic_key() == unit_for(original, obligation_id="o-2").semantic_key()


@pytest.mark.parametrize(
    "change",
    [{"target_id": "formula-b"}, {"effect_kind": "formula.mathml"}, {"input_fingerprint": "crop-2"},
     {"context_fingerprint": "ctx-2"}, {"capability_version": 2}, {"task_id": "other-task"}],
)
def test_each_discriminator_names_a_distinct_unit(change):
    obs = observation()
    assert unit_for(obs).semantic_key() != unit_for(obs, **change).semantic_key()


# --- acceptance order ------------------------------------------------------


def test_new_consumption_commits_decision_effect_and_progress_once():
    store = MemoryCommitments()
    request, result = accepted(store)
    record = store.records["consumption-a"]
    assert result.revision == 1 and store.revision(TASK) == 1
    assert record.effect == {"target_id": "formula-a", "latex": "x + y"}
    assert record.progress == {"satisfied": ["formula-a"]}
    assert result.decision == record.decision
    assert result.decision["plan_id"] == "plan-1" and result.decision["plan_basis_revision"] == 0
    assert result.decision["expected_revision"] == 0 and result.decision["committed_revision"] == 1
    assert result.decision["observed_plan"] == {"plan_id": "fixture-plan-1", "step_index": 1}


def test_identical_late_replay_returns_the_decision_after_revision_advance_and_plan_replacement():
    store = MemoryCommitments()
    request, first = accepted(store)
    store.revisions[TASK] = 7  # later commitments advanced the state
    late = request_for(observation("replay"))  # new HTTP attempt, same result
    stale_context = CurrentContext(task_id=TASK, revision=7, plan=None, calls={})
    result = consume_observation(store, late, stale_context)
    assert result.kind == "replay" and result.decision == first.decision
    assert len(store.records) == 1 and store.revisions[TASK] == 7


def test_fresh_id_for_the_same_unit_resolves_to_the_recorded_decision():
    store = MemoryCommitments()
    _, first = accepted(store)
    alias = request_for(observation(), consumption_id="consumption-alias")
    result = consume_observation(store, alias, context_for(store, alias.unit))
    assert result.kind == "replay" and result.decision == first.decision
    assert list(store.records) == ["consumption-a"]


def test_conflicting_result_is_recorded_and_the_committed_effect_stays():
    store = MemoryCommitments()
    _, first = accepted(store)
    conflicting = request_for(observation("conflict"))
    result = consume_observation(store, conflicting, context_for(store, conflicting.unit))
    assert result.kind == "conflict" and result.decision == first.decision
    assert store.records["consumption-a"].effect["latex"] == "x + y"
    assert store.revisions[TASK] == 1 and len(store.conflicts) == 1


def test_same_id_for_another_unit_is_a_binding_collision():
    store = MemoryCommitments()
    accepted(store)
    other = observation(target_id="formula-b", call_id="call-b")
    request = request_for(other, consumption_id="consumption-a")
    result = consume_observation(store, request, context_for(store, request.unit, calls={"formula-b": other.call}))
    assert result == ConsumptionResult("rejected", reason="binding_collision", revision=1)
    assert len(store.records) == 1


def test_one_operation_serves_two_authorized_units_with_partial_progress():
    store = MemoryCommitments()
    obs = observation()
    a = request_for(obs, "consumption-a", unit_for(obs, effect_kind="formula.latex"))
    b = request_for(obs, "consumption-b", unit_for(obs, effect_kind="formula.alt-text"))
    calls = {"formula-a": obs.call}
    assert consume_observation(store, a, context_for(store, a.unit, b.unit, calls=calls)).kind == "accepted"
    # Retrying the batch replays the committed unit and commits only the other.
    kinds = [consume_observation(store, r, context_for(store, a.unit, b.unit, calls=calls)).kind for r in (a, b)]
    assert kinds == ["replay", "accepted"]
    assert sorted(store.records) == ["consumption-a", "consumption-b"] and store.revisions[TASK] == 2


@pytest.mark.parametrize(
    ("label", "mutate", "reason"),
    [
        ("scope", lambda r: ConsumptionRequest(r.consumption_id, r.unit.model_copy(update={"task_id": "x"}), r.observation, r.effect, r.progress), "scope"),
        ("binding", lambda r: ConsumptionRequest(r.consumption_id, r.unit.model_copy(update={"input_fingerprint": "x"}), r.observation, r.effect, r.progress), "binding_mismatch"),
    ],
)
def test_scope_and_binding_are_checked_before_lookup(label, mutate, reason):
    store = MemoryCommitments()
    store.fail_lookup = True  # a lookup would suspend: these never reach it
    result = consume_observation(store, mutate(request_for(observation())), context_for(store))
    assert result.kind == "rejected" and result.reason == reason


def test_non_result_outcome_grants_no_effect():
    payload = copy.deepcopy(ENVELOPES["original"])
    payload["outcome"] = {"kind": "inconclusive", "code": "operation_wait_timeout"}
    obs = read_correlated_observation(payload)
    store = MemoryCommitments()
    request = ConsumptionRequest("consumption-a", unit_for(obs), obs, {}, {})
    assert consume_observation(store, request, context_for(store, request.unit)).reason == "not_a_result"
    assert store.records == {}


def test_unit_outside_the_current_plan_is_unauthorized():
    store = MemoryCommitments()
    request = request_for(observation())
    result = consume_observation(store, request, context_for(store))
    assert result.reason == "unauthorized" and store.records == {}


def test_expected_revision_guard_refuses_a_stale_context():
    store = MemoryCommitments()
    request = request_for(observation())
    context = context_for(store, request.unit)
    store.revisions[TASK] = 1  # another unit committed after the context was read
    result = consume_observation(store, request, context)
    assert result.kind == "rejected" and result.reason == "revision_conflict"
    assert store.records == {}


def test_competing_deliveries_apply_one_effect_and_return_one_decision():
    store = MemoryCommitments()
    entered, barrier = [], threading.Barrier(2)
    commit = store.commit

    def overlapping_commit(task_id, record, *, expected_revision):
        entered.append(record.consumption_id)
        barrier.wait(timeout=5)  # both deliveries passed lookup before either commits
        return commit(task_id, record, expected_revision=expected_revision)

    store.commit = overlapping_commit
    requests = [request_for(observation(), "delivery-a"), request_for(observation("replay"), "delivery-b")]
    context = context_for(store, requests[0].unit)
    results: list[ConsumptionResult] = [None, None]  # type: ignore[list-item]
    threads = [
        threading.Thread(target=lambda i=i: results.__setitem__(i, consume_observation(store, requests[i], context)))
        for i in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert sorted(entered) == ["delivery-a", "delivery-b"]
    assert sorted(r.kind for r in results) == ["accepted", "replay"]
    assert results[0].decision == results[1].decision
    assert len(store.records) == 1 and store.revisions[TASK] == 1


# --- uncertainty and recovery ---------------------------------------------


def test_unknown_lookup_suspends_without_effect():
    store = MemoryCommitments()
    store.fail_lookup = True
    request = request_for(observation())
    result = consume_observation(store, request, context_for(store, request.unit))
    assert result.kind == "suspended" and store.records == {}
    assert decide_continuation(result, state_changed=False, replans=0, max_replans=2).kind == "suspend"


def test_lost_acknowledgement_suspends_then_reconciles_to_the_same_decision():
    store = MemoryCommitments()
    store.lose_ack = True
    request = request_for(observation())
    first = consume_observation(store, request, context_for(store, request.unit))
    assert first.kind == "suspended"
    assert not decide_continuation(first, state_changed=True, replans=0, max_replans=2).release_dependents
    recovered = reconcile(store, request)
    assert recovered.kind == "replay" and recovered.decision == store.records["consumption-a"].decision
    assert store.revisions[TASK] == 1


def test_reconcile_proves_absence_and_allocates_nothing():
    store = MemoryCommitments()
    request = request_for(observation())
    assert reconcile(store, request).kind == "not_committed"
    store.fail_lookup = True
    assert reconcile(store, request).kind == "suspended"
    assert store.records == {}


# --- continuation: bounded replanning and the Stale Observation case --------


def test_continuation_is_bounded_and_terminates_explicitly():
    result = ConsumptionResult("accepted", decision={}, revision=1)
    assert decide_continuation(result, state_changed=True, replans=0, max_replans=2).kind == "replan"
    terminal = decide_continuation(result, state_changed=True, replans=2, max_replans=2)
    assert terminal.kind == "terminate" and terminal.reason == "replan_budget_exhausted"
    assert decide_continuation(result, state_changed=False, replans=0, max_replans=2).kind == "continue"
    with pytest.raises(ValueError):
        decide_continuation(result, state_changed=True, replans=-1, max_replans=2)


def _symbolic_loop(store, request, context, manifest, planner_calls):
    """Consume, apply the committed effect to the symbolic state, maybe replan."""
    before = json.dumps(manifest.model_dump(mode="json"), sort_keys=True)
    result = consume_observation(store, request, context)
    if result.kind == "accepted":
        # The committed effect discovers a new obligation: the state changes.
        manifest.obligations.append(build_obligation("describe-image", ["picture"], ["vision-description"]))
        manifest.obligations[-1].id = "o-discovered"
    changed = json.dumps(manifest.model_dump(mode="json"), sort_keys=True) != before
    continuation = decide_continuation(result, state_changed=changed, replans=0, max_replans=2)
    plan = None
    if continuation.kind == "replan":
        planner_calls.append(request.consumption_id)
        _, plan = PlannerAgent().plan(manifest)
    return result, changed, continuation, plan


def _formula_manifest():
    return build_manifest(
        [build_element("formula-a", "formula"), build_element("picture", "picture")],
        [build_obligation("describe-image", ["picture"], ["vision-description", "human-review"])],
    )


def test_accepted_observation_changes_state_and_generates_a_new_plan():
    store, manifest, planner_calls = MemoryCommitments(), _formula_manifest(), []
    request = request_for(observation())
    result, changed, continuation, plan = _symbolic_loop(
        store, request, context_for(store, request.unit), manifest, planner_calls
    )
    assert result.kind == "accepted" and changed and continuation.kind == "replan"
    assert planner_calls == ["consumption-a"] and plan is not None
    assert "o-discovered" in {step.obligation_id for step in plan.steps if step.obligation_id}


def test_stale_observation_is_rejected_changes_no_state_and_generates_no_plan():
    """Decision 4: rejected observation -> no state change -> no plan."""
    store, manifest, planner_calls = MemoryCommitments(), _formula_manifest(), []
    stale = observation()  # produced at manifest revision 3
    current_call = CallBinding(**{
        **stale.call.model_dump(), "manifest_revision": 4, "context_fingerprint": "fixture-context-a-r4",
    })
    request = request_for(stale, unit=unit_for(stale))
    context = context_for(store, request.unit, calls={"formula-a": current_call})
    before = manifest.model_dump(mode="json")
    result, changed, continuation, plan = _symbolic_loop(store, request, context, manifest, planner_calls)
    assert result.kind == "rejected" and result.reason == "stale_observation"
    assert store.records == {} and store.revisions[TASK] == 0 and store.conflicts == []
    assert not changed and manifest.model_dump(mode="json") == before
    assert continuation.kind == "no_plan" and not continuation.release_dependents
    assert planner_calls == [] and plan is None


def test_continuation_accepts_bool_counters_as_ints():
    result = ConsumptionResult("accepted", decision={}, revision=1)
    assert decide_continuation(result, state_changed=True, replans=True, max_replans=2).kind == "replan"
