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
from dataclasses import replace
from pathlib import Path

import pytest
from pddl_support import build_element, build_manifest, build_obligation

from acessilia_core.observations import (
    MATH_RECOGNITION_CONTRACT,
    RECOGNITION_OBSERVATION_SCHEMA_ID,
    RECOGNITION_OBSERVATION_SCHEMA_VERSION,
    CallBinding,
    read_correlated_observation,
)
from acessilia_core.planning.commitment import (
    CapabilityRef,
    CommitmentLookup,
    CommitmentProfileError,
    CommitmentStoreUnavailable,
    CommittedConsumption,
    ConsumptionRequest,
    ConsumptionResult,
    ConsumptionUnit,
    CurrentContext,
    LineageState,
    PlanAuthorization,
    TargetState,
    admission_problem,
    consume_observation,
    decide_continuation,
    reconcile,
)
from acessilia_core.planning.planner_agent import PlannerAgent

ENVELOPES = json.loads(
    (Path(__file__).parent / "fixtures/core640-pl02/v1/observations.json").read_text()
)["observations"]
TASK = "fixture-task"
LINEAGE = "fixture-lineage"
SCOPE = "fixture-scope"
WINDOW = 100.0


class MemoryCommitments:
    """The port's contract in memory: one lock is the transaction."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.now = 0.0
        self.jobs = {TASK: LINEAGE}
        self.revision = 0
        self.records: dict[str, CommittedConsumption] = {}
        self.conflicts: list[dict] = []
        self.fail_lookup = False
        self.lose_ack = False

    def lineage(self, task_id):
        if task_id not in self.jobs:
            raise CommitmentProfileError(task_id)
        return LineageState(self.jobs[task_id], SCOPE, self.revision, WINDOW, self.now)

    def find(self, lineage_id, by, value):
        if self.fail_lookup:
            raise CommitmentStoreUnavailable("lookup failed")
        if self.now >= WINDOW:
            return CommitmentLookup("expired")
        for record in self.records.values():
            if getattr(record, by) == value:
                return CommitmentLookup("found", record=record)
        return CommitmentLookup("absent")

    def commit(self, lineage_id, record, *, expected_revision):
        with self.lock:
            if self.now >= WINDOW:
                return "expired"
            if any(
                r.consumption_id == record.consumption_id or r.semantic_key == record.semantic_key
                for r in self.records.values()
            ):
                return "duplicate"
            if self.revision != expected_revision:
                return "revision_conflict"
            self.records[record.consumption_id] = record
            self.revision = record.committed_revision
        if self.lose_ack:
            raise CommitmentStoreUnavailable("acknowledgement lost")
        return "committed"

    def record_conflict(self, lineage_id, consumption_id, semantic_key, evidence):
        self.conflicts.append({"consumption_id": consumption_id, "evidence": evidence})
        return True


def _recognition_v2(latex):
    """The other method's document: another shape and confidence, the same formula."""
    return {
        "contract": "math-recognition@2",
        "outcome": "recognized",
        "candidates": [{"latex": latex, "confidence": 0.7, "text_layer_agreement": None}],
        "equation_number": {"label": "", "stripped_latex": ""},
        "provenance": {
            "capability": "math.recognize", "capability_version": 2, "provider": "fixture-provider",
            "provider_version": "1", "docstruct_version": "1", "cache_hit": False,
            "recognition_mode": "remote_ocr",
        },
    }


def latex_of(obs):
    payload = obs.outcome.payload
    return payload["candidates"][0]["latex"] if "candidates" in payload else payload["latex"]


def observation(label: str = "original", *, task_id=TASK, operation_id=None, latex=None, **call_changes):
    payload = copy.deepcopy(ENVELOPES[label])
    payload["task_id"] = task_id
    payload["call"].update(call_changes)
    if operation_id is not None:
        payload["operation"]["operation_id"] = operation_id
    if latex is not None:
        payload["outcome"]["payload"]["latex"] = latex
    if payload["call"]["capability_version"] == 2:
        payload["$schema"] = RECOGNITION_OBSERVATION_SCHEMA_ID
        payload["schema_version"] = RECOGNITION_OBSERVATION_SCHEMA_VERSION
        payload["outcome"]["contract"] = MATH_RECOGNITION_CONTRACT.model_dump(mode="json")
        payload["outcome"]["payload"] = _recognition_v2(payload["outcome"]["payload"]["latex"])
    return read_correlated_observation(payload)


def unit_for(obs, **changes) -> ConsumptionUnit:
    call = obs.call
    fields = {
        "lineage_id": LINEAGE,
        "access_scope": SCOPE,
        "effect_kind": "formula.latex",
        "target_slot": f"region-of-{call.target_id}",
        "target_id": call.target_id,
        "effect_contract": "set-formula-latex",
        "target_generation": "fixture-content-1",
        "declared_context": "fixture-declared-context",
        "satisfied_by": frozenset({
            CapabilityRef(capability_id="math.recognize", capability_version=1),
            CapabilityRef(capability_id="math.recognize", capability_version=2),
        }),
        **changes,
    }
    return ConsumptionUnit(**fields)


def request_for(obs, consumption_id="consumption-a", unit=None, equation_number="") -> ConsumptionRequest:
    unit = unit or unit_for(obs)
    return ConsumptionRequest(
        consumption_id=consumption_id,
        unit=unit,
        observation=obs,
        result={"latex": latex_of(obs), "equation_number": equation_number},
        effect={"latex": latex_of(obs)},
        progress={"satisfied": [unit.target_id]},
    )


def context_for(
    store, *units, calls=None, targets=None, plan_id="plan-1", basis=None, task_id=TASK, work_seconds=10.0
) -> CurrentContext:
    revision = store.revision
    return CurrentContext(
        task_id=task_id,
        revision=revision,
        plan=PlanAuthorization(
            plan_id=plan_id, step_index=1,
            basis_revision=revision if basis is None else basis,
            units=frozenset(unit.semantic_key() for unit in units),
        ),
        calls=calls if calls is not None else {u.target_id: observation().call for u in units},
        targets=targets if targets is not None else {u.target_id: current_target(u) for u in units},
        work_seconds=work_seconds,
    )


def current_target(unit, generation="fixture-content-1") -> TargetState:
    """The authoritative reading of the unit's target; never the unit's own claim."""
    return TargetState(slot=f"region-of-{unit.target_id}", generation=generation)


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
    [{"target_slot": "region-b"}, {"effect_kind": "formula.mathml"}, {"effect_contract": "append-latex"},
     {"target_generation": "content-2"}, {"declared_context": "ctx-2"}, {"lineage_id": "other-lineage"},
     {"access_scope": "other-scope"}],
)
def test_each_discriminator_names_a_distinct_unit(change):
    """S1 changed the set: job, capability and call input left it (O1 items 3 and 4)."""
    obs = observation()
    assert unit_for(obs).semantic_key().startswith("unit:v2:")
    assert unit_for(obs).semantic_key() != unit_for(obs, **change).semantic_key()


# --- S1, O1: equivalence and anti-bypass -----------------------------------

OTHER_METHOD = {
    "capability_version": 2, "call_id": "call-b",
    "input_fingerprint": "page-image", "context_fingerprint": "ctx-b", "request_fingerprint": "command-b",
}


def _deliver(store, obs, consumption_id, unit=None, **context):
    request = request_for(obs, consumption_id, unit)
    calls = {request.unit.target_id: obs.call}
    return consume_observation(
        store, request, context_for(store, request.unit, calls=calls, task_id=obs.task_id, **context)
    )


def test_o1_1_another_attempt_or_delivery_id_is_the_same_unit():
    store = MemoryCommitments()
    _, first = accepted(store)
    result = _deliver(store, observation("replay"), "delivery-2")
    assert result.kind == "replay" and result.decision == first.decision and len(store.records) == 1


def test_o1_2_redelivery_under_another_plan_is_the_same_unit():
    store = MemoryCommitments()
    _, first = accepted(store)
    result = _deliver(store, observation("replay"), "fresh-uuid", plan_id="plan-9", basis=0)
    assert result.kind == "replay" and result.decision == first.decision and store.revision == 1


def test_o1_3_two_methods_or_obligations_with_the_same_update_are_one_unit():
    store = MemoryCommitments()
    _, first = accepted(store)
    obs = observation(operation_id="operation-b", **OTHER_METHOD)
    result = _deliver(store, obs, "consumption-b", unit_for(obs, obligation_id="another-obligation"))
    assert result.kind == "replay" and result.decision == first.decision
    assert len(store.records) == 1 and store.revision == 1


def test_o1_3_another_method_with_a_different_effect_is_a_conflict_not_a_second_effect():
    store = MemoryCommitments()
    accepted(store)
    obs = observation(operation_id="operation-b", latex="x - y", **OTHER_METHOD)
    assert _deliver(store, obs, "consumption-b").kind == "conflict"
    assert store.records["consumption-a"].effect["latex"] == "x + y" and store.revision == 1
    assert store.conflicts[0]["evidence"]["delivered"]["capability_version"] == 2


@pytest.mark.parametrize("method", [{}, OTHER_METHOD])
def test_o2_6_a_material_difference_that_the_effect_hides_is_a_conflict(method):
    store = MemoryCommitments()
    first, _ = accepted(store)
    obs = observation(operation_id="operation-b", **method)
    request = request_for(obs, "consumption-b", equation_number="(3)")
    assert request.effect == first.effect
    result = consume_observation(store, request, context_for(store, request.unit, calls={"formula-a": obs.call}))
    assert result.kind == "conflict" and len(store.records) == 1 and store.revision == 1
    evidence = store.conflicts[0]["evidence"]
    assert evidence["delivered"]["effect_sha256"] == evidence["recorded"]["effect_sha256"]
    assert evidence["delivered"]["result_sha256"] != evidence["recorded"]["result_sha256"]


def test_o2_6_a_delivery_that_does_not_declare_its_result_is_refused():
    store = MemoryCommitments()
    request = replace(request_for(observation()), result={})
    result = consume_observation(store, request, context_for(store, request.unit))
    assert result.reason == "result_undeclared" and store.records == {}


def test_o1_3_an_undeclared_capability_does_not_satisfy_the_unit():
    store = MemoryCommitments()
    obs = observation(**OTHER_METHOD)
    only_v1 = frozenset({CapabilityRef(capability_id="math.recognize", capability_version=1)})
    unit = unit_for(obs, satisfied_by=only_v1)
    assert _deliver(store, obs, "consumption-a", unit).reason == "binding_mismatch" and store.records == {}


def test_o1_4_a_copied_job_uuid_is_the_same_unit():
    store = MemoryCommitments()
    _, first = accepted(store)
    store.jobs["copied-task"] = LINEAGE
    obs = observation(task_id="copied-task", operation_id="operation-of-the-copy")
    result = _deliver(store, obs, "consumption-of-the-copy")
    assert result.kind == "replay" and result.decision == first.decision and len(store.records) == 1


def test_o1_4_a_copied_target_uuid_is_the_same_unit():
    """The copy names the same place of the same document with an ID of its own."""
    store = MemoryCommitments()
    _, first = accepted(store)
    store.jobs["copied-task"] = LINEAGE
    obs = observation(
        task_id="copied-task", operation_id="operation-of-the-copy", target_id="copied-uuid", call_id="copied-call")
    unit = unit_for(obs, target_slot="region-of-formula-a")
    result = _deliver(store, obs, "consumption-of-the-copy", unit)
    assert result.kind == "replay" and result.decision == first.decision and len(store.records) == 1


def test_o1_5_a_new_target_generation_under_a_valid_plan_is_a_distinct_unit():
    store = MemoryCommitments()
    accepted(store)
    obs = observation(operation_id="operation-b", latex="z")
    unit = unit_for(obs, target_generation="fixture-content-2")
    unplanned = request_for(obs, "consumption-b", unit)
    changed = {"formula-a": current_target(unit, "fixture-content-2")}
    refused = consume_observation(
        store, unplanned, context_for(store, calls={"formula-a": obs.call}, targets=changed))
    assert refused.reason == "unauthorized" and len(store.records) == 1
    assert _deliver(store, obs, "consumption-b", unit, targets=changed).kind == "accepted"
    assert len(store.records) == 2


@pytest.mark.parametrize("claim", [{"target_generation": "fixture-content-2"}, {"target_slot": "elsewhere"}])
def test_o1_5_a_renamed_generation_or_slot_of_an_unchanged_target_grants_nothing(claim):
    """The plan lists the new key, but the target is still the one already decided."""
    store = MemoryCommitments()
    accepted(store)
    obs = observation(operation_id="operation-b", latex="z")
    result = _deliver(store, obs, "consumption-b", unit_for(obs, **claim))
    assert result.kind == "rejected" and result.reason == "stale_target"
    assert len(store.records) == 1 and store.revision == 1


def test_o1_5_a_target_without_an_authoritative_reading_is_not_admitted():
    store = MemoryCommitments()
    assert _deliver(store, observation(), "consumption-a", targets={}).reason == "unauthorized"
    assert store.records == {}


@pytest.mark.parametrize("change", [{"lineage_id": "other"}, {"access_scope": "other"}])
def test_o1_6_another_lineage_or_scope_is_distinct_and_cannot_be_claimed(change):
    store = MemoryCommitments()
    accepted(store)
    obs = observation()
    unit = unit_for(obs, **change)
    assert unit.semantic_key() != unit_for(obs).semantic_key()
    result = _deliver(store, obs, "consumption-b", unit)
    assert result.kind == "rejected" and result.reason == "scope" and result.decision is None


def test_o1_7_another_location_or_effect_is_a_distinct_unit():
    store = MemoryCommitments()
    accepted(store)
    elsewhere = observation(target_id="formula-b", call_id="call-b")
    assert _deliver(store, elsewhere, "consumption-b").kind == "accepted"
    obs = observation()
    assert _deliver(store, obs, "consumption-c", unit_for(obs, effect_kind="formula.alt-text")).kind == "accepted"
    assert len(store.records) == 3


def test_o1_8_no_fresh_identifier_grants_a_second_effect():
    store = MemoryCommitments()
    accepted(store)
    store.jobs["copied-task"] = LINEAGE
    for number, obs in enumerate([
        observation("replay"), observation("conflict"), observation(operation_id="operation-b"),
        observation(task_id="copied-task"), observation(operation_id="operation-c", latex="other digest"),
    ]):
        result = _deliver(store, obs, f"fresh-{number}", plan_id=f"plan-{number}")
        assert result.kind in {"replay", "conflict"} and not result.applied_effect
    assert list(store.records) == ["consumption-a"] and store.revision == 1


def test_o1_9_regrouping_overlapping_effects_shares_the_guard():
    """Group A is {latex, alt-text}; group B is {latex, mathml}, by another method."""
    store = MemoryCommitments()
    group_a = observation()
    group_b = observation(operation_id="operation-b", **OTHER_METHOD)
    kinds = [
        _deliver(store, obs, f"{group}-{effect}", unit_for(obs, effect_kind=effect)).kind
        for group, obs, effects in (
            ("a", group_a, ("formula.latex", "formula.alt-text")),
            ("b", group_b, ("formula.latex", "formula.mathml")),
        )
        for effect in effects
    ]
    assert kinds == ["accepted", "accepted", "replay", "accepted"]
    assert sorted(store.records) == ["a-formula.alt-text", "a-formula.latex", "b-formula.mathml"]


# --- S2: recovery window ---------------------------------------------------


def test_s2_replay_and_consumption_past_the_window_are_expired_not_unknown_or_absent():
    store = MemoryCommitments()
    request, _ = accepted(store)
    other = request_for(observation(target_id="formula-b", call_id="call-b"), "consumption-b")
    store.now = WINDOW
    for late in (request, other):
        result = consume_observation(store, late, context_for(store, late.unit))
        assert result.kind == "expired" and result.decision is None and not result.applied_effect
        assert reconcile(store, late).kind == "expired"
    assert len(store.records) == 1 and store.revision == 1
    terminal = decide_continuation(result, state_changed=False, replans=0, max_replans=2)
    assert terminal.kind == "terminate" and not terminal.release_dependents


def test_s2_expiry_between_lookup_and_commit_is_expired():
    store = MemoryCommitments()
    request, commit = request_for(observation()), store.commit

    def expire_then_commit(*args, **kwargs):
        store.now = WINDOW
        return commit(*args, **kwargs)

    store.commit = expire_then_commit
    assert consume_observation(store, request, context_for(store, request.unit)).kind == "expired"
    assert store.records == {}


@pytest.mark.parametrize(("work_seconds", "reason"), [
    (None, "window_undeclared"), (-1.0, "window_undeclared"), (float("nan"), "window_undeclared"),
    (float("inf"), "window_undeclared"), (WINDOW + 1, "window_exceeded"),
])
def test_s2_work_that_does_not_fit_in_the_window_is_refused_early(work_seconds, reason):
    store = MemoryCommitments()
    request = request_for(observation())
    result = consume_observation(store, request, context_for(store, request.unit, work_seconds=work_seconds))
    assert result.kind == "rejected" and result.reason == reason and store.records == {}
    assert admission_problem(store.lineage(TASK), work_seconds) == reason
    assert admission_problem(store.lineage(TASK), WINDOW) is None


# --- acceptance order ------------------------------------------------------


def test_new_consumption_commits_decision_effect_and_progress_once():
    store = MemoryCommitments()
    request, result = accepted(store)
    record = store.records["consumption-a"]
    assert result.revision == 1 and store.revision == 1
    assert record.effect == {"latex": "x + y"}
    assert record.progress == {"satisfied": ["formula-a"]}
    assert result.decision == record.decision
    assert result.decision["plan_id"] == "plan-1" and result.decision["plan_basis_revision"] == 0
    assert result.decision["expected_revision"] == 0 and result.decision["committed_revision"] == 1
    assert result.decision["observed_plan"] == {"plan_id": "fixture-plan-1", "step_index": 1}


def test_identical_late_replay_returns_the_decision_after_revision_advance_and_plan_replacement():
    store = MemoryCommitments()
    request, first = accepted(store)
    store.revision = 7  # later commitments advanced the state
    late = request_for(observation("replay"))  # new HTTP attempt, same result
    stale_context = CurrentContext(task_id=TASK, revision=7, plan=None, calls={}, targets={})
    result = consume_observation(store, late, stale_context)
    assert result.kind == "replay" and result.decision == first.decision
    assert len(store.records) == 1 and store.revision == 7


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
    assert store.revision == 1 and len(store.conflicts) == 1


def test_s3_store_that_becomes_unsupported_before_the_conflict_is_recorded_is_refused():
    store = MemoryCommitments()
    accepted(store)

    def refuse(*_args):
        raise CommitmentProfileError("unsupported profile")

    store.record_conflict = refuse
    conflicting = request_for(observation("conflict"))
    result = consume_observation(store, conflicting, context_for(store, conflicting.unit))
    assert result == ConsumptionResult("rejected", reason="profile")
    assert store.records["consumption-a"].effect["latex"] == "x + y" and store.revision == 1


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
    assert sorted(store.records) == ["consumption-a", "consumption-b"] and store.revision == 2


@pytest.mark.parametrize(
    ("label", "mutate", "reason"),
    [
        ("scope", lambda r: ConsumptionRequest(r.consumption_id, r.unit.model_copy(update={"access_scope": "x"}), r.observation, r.result, r.effect, r.progress), "scope"),
        ("binding", lambda r: ConsumptionRequest(r.consumption_id, r.unit.model_copy(update={"target_id": "x"}), r.observation, r.result, r.effect, r.progress), "binding_mismatch"),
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
    request = ConsumptionRequest("consumption-a", unit_for(obs), obs, {}, {}, {})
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
    store.revision = 1  # another unit committed after the context was read
    result = consume_observation(store, request, context)
    assert result.kind == "rejected" and result.reason == "revision_conflict"
    assert store.records == {}


def test_competing_deliveries_apply_one_effect_and_return_one_decision():
    store = MemoryCommitments()
    entered, barrier = [], threading.Barrier(2)
    commit = store.commit

    def overlapping_commit(lineage_id, record, *, expected_revision):
        entered.append(record.consumption_id)
        barrier.wait(timeout=5)  # both deliveries passed lookup before either commits
        return commit(lineage_id, record, expected_revision=expected_revision)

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
    assert len(store.records) == 1 and store.revision == 1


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
    assert store.revision == 1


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
    assert store.records == {} and store.revision == 0 and store.conflicts == []
    assert not changed and manifest.model_dump(mode="json") == before
    assert continuation.kind == "no_plan" and not continuation.release_dependents
    assert planner_calls == [] and plan is None


def test_continuation_accepts_bool_counters_as_ints():
    result = ConsumptionResult("accepted", decision={}, revision=1)
    assert decide_continuation(result, state_changed=True, replans=True, max_replans=2).kind == "replan"
