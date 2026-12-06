"""Independent synthetic PL-02 oracles; no production commitment is exercised."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import pytest
from pl02_oracle_support import assert_case_witnesses

from acessilia_core.observations import (
    CallBinding,
    ObservationBindingMismatch,
    compare_result_deliveries,
    read_correlated_observation,
    validate_new_consumption_binding,
)

DIRECTORY = Path(__file__).parent / "fixtures/core640-pl02/v1"
FIXTURE = json.loads((DIRECTORY / "commitment.json").read_text())
ENVELOPES = json.loads((DIRECTORY / "observations.json").read_text())["observations"]
CASES = {case["id"]: case for case in FIXTURE["cases"]}


def examples_for(case):
    """Expand frozen JSON examples, without generating a decision or effect."""
    snapshots = copy.deepcopy(case["witness_examples"])
    for snapshot in snapshots:
        snapshot["consumptions"] = {
            alias: copy.deepcopy(FIXTURE["witness_examples_by_id"][label])
            for alias, label in snapshot["consumptions"].items()
        }
    return snapshots


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["id"])
def test_frozen_positive_witnesses_meet_the_independent_scenario_oracles(case):
    examples = examples_for(case)
    before = copy.deepcopy(examples)
    assert_case_witnesses(case, examples, ENVELOPES)
    assert examples == before


def test_correlated_result_replay_is_distinct_from_current_context_for_new_consumption():
    original = read_correlated_observation(ENVELOPES["original"])
    replay = read_correlated_observation(ENVELOPES["replay"])
    assert compare_result_deliveries(original, replay) == "redelivery"
    assert original.operation.attempt_id != replay.operation.attempt_id
    assert original.plan_binding.plan_id != replay.plan_binding.plan_id
    current = original.call.model_dump()
    current.update(manifest_revision=4, context_fingerprint="fixture-current-r4")
    with pytest.raises(ObservationBindingMismatch):
        validate_new_consumption_binding(
            replay, CallBinding.model_validate(current), task_id=replay.task_id,
            operation_id=replay.operation.operation_id, authority_id=replay.operation.authority_id,
        )
    assert_case_witnesses(CASES["committed-replay"], examples_for(CASES["committed-replay"]), ENVELOPES)


def test_conflict_oracle_preserves_the_original_decision_effect_and_progress():
    assert compare_result_deliveries(
        read_correlated_observation(ENVELOPES["original"]),
        read_correlated_observation(ENVELOPES["conflict"]),
    ) == "conflict"
    case = CASES["conflicting-result"]
    snapshots = examples_for(case)
    before, after = [item["consumptions"]["consumption-a"] for item in snapshots]
    for field in ("decision", "effect", "progress", "counts", "dependent_releases"):
        assert after[field] == before[field]
    assert_case_witnesses(case, snapshots, ENVELOPES)


@pytest.mark.parametrize("counter", ["effect_applications", "progress_advances", "budget_charges", "artifact_publications", "goal_updates"])
def test_replay_oracle_rejects_duplicate_semantic_work(counter):
    case = CASES["committed-replay"]
    snapshots = examples_for(case)
    snapshots[-1]["consumptions"]["consumption-a"]["counts"][counter] += 1
    with pytest.raises(AssertionError, match=counter):
        assert_case_witnesses(case, snapshots, ENVELOPES)


@pytest.mark.parametrize("facet", ["decision", "effect", "progress"])
def test_conflict_cannot_overwrite_an_existing_committed_facet(facet):
    case = CASES["conflicting-result"]
    snapshots = examples_for(case)
    snapshots[-1]["consumptions"]["consumption-a"][facet] = "wrong-content"
    with pytest.raises(AssertionError, match=facet):
        assert_case_witnesses(case, snapshots, ENVELOPES)


@pytest.mark.parametrize("phase", ["decision", "effect", "progress"])
@pytest.mark.parametrize("bad_action", ["ack", "dependent"])
def test_partial_commitment_cannot_acknowledge_or_release_work(phase, bad_action):
    case = CASES["crash-during-" + phase]
    snapshots = examples_for(case)
    witness = snapshots[0]["consumptions"]["consumption-a"]
    if bad_action == "ack":
        witness["responses"] = [{"kind": "accepted", "decision": case["oracles"]["consumption-a"]["decision"]}]
    else:
        witness["dependent_releases"] = 1
    with pytest.raises(AssertionError, match="unproven"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


def test_competing_deliveries_require_independent_overlap_and_one_semantic_application():
    case = CASES["competing-deliveries"]
    snapshots = examples_for(case)
    snapshots[0].pop("overlap")
    with pytest.raises(AssertionError, match="competing"):
        assert_case_witnesses(case, snapshots, ENVELOPES)
    snapshots = examples_for(case)
    snapshots[-1]["consumptions"]["consumption-a"]["counts"]["effect_applications"] = 2
    with pytest.raises(AssertionError, match="effect_applications"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


def test_two_logical_consumptions_cannot_be_collapsed_by_the_shared_remote_operation():
    case = CASES["two-authorized-consumptions"]
    snapshots = examples_for(case)
    a, b = case["oracles"].values()
    assert a["observation"] == b["observation"]
    assert a["effect"]["target_id"] != b["effect"]["target_id"]
    assert a["decision"] != b["decision"]
    snapshots[-1]["consumptions"]["consumption-b"] = snapshots[0]["consumptions"]["consumption-b"]
    with pytest.raises(AssertionError, match="disposition"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


@pytest.mark.parametrize("case_id", ["commit-ack-lost", "checkpoint-replacement", "plan-replacement"])
def test_recovery_cannot_forget_committed_work_or_acknowledge_a_different_decision(case_id):
    case = CASES[case_id]
    snapshots = examples_for(case)
    snapshots[-1]["consumptions"]["consumption-a"]["responses"][0]["decision"] = "another-decision"
    with pytest.raises(AssertionError, match="committed decision"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


def test_safe_suspension_is_not_labelled_as_completed_recovery():
    case = CASES["suspend-uncertain"]
    assert case["completion"] == "suspended"
    assert_case_witnesses(case, examples_for(case), ENVELOPES)
    snapshots = examples_for(case)
    snapshots[-1]["consumptions"]["consumption-a"]["resolution"] = "committed"
    with pytest.raises(AssertionError, match="incomplete"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


@pytest.mark.parametrize("field,value", [("authority_id", "other-store"), ("operation_id", "new-operation"), ("provider_executions", 2), ("provider_executions", True)])
def test_logical_recovery_is_not_a_new_remote_execution_or_rebinding(field, value):
    case = CASES["commit-ack-lost"]
    snapshots = examples_for(case)
    snapshots[-1]["remote"][field] = value
    with pytest.raises(AssertionError, match="remote identity"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


def test_noncommit_requires_independent_absence_evidence_not_just_a_failed_ack():
    case = CASES["independent-noncommit-proof"]
    snapshots = examples_for(case)
    snapshots[-1]["consumptions"]["consumption-a"]["effect"] = case["oracles"]["consumption-a"]["effect"]
    with pytest.raises(AssertionError, match="absence contradicts"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


def test_fixture_projection_leaves_protocol_key_and_store_undecided():
    assert FIXTURE["fixture_version"] == 1
    assert (FIXTURE["protocol"], FIXTURE["key_format"], FIXTURE["store"]) == ("UNDECIDED",) * 3
    assert {case["completion"] for case in FIXTURE["cases"]} == {"committed", "not_committed", "suspended"}


def test_protocol_can_expose_atomic_or_recoverable_facets_without_an_imposed_write_order():
    atomic = CASES["atomic-interruption"]
    assert_case_witnesses(atomic, examples_for(atomic), ENVELOPES)
    partial = CASES["crash-during-effect"]
    snapshots = examples_for(partial)
    snapshots[0]["consumptions"]["consumption-a"]["decision"] = None
    assert_case_witnesses(partial, snapshots, ENVELOPES)


def test_concurrency_oracle_does_not_choose_a_winner_or_public_response_vocabulary():
    case = CASES["competing-deliveries"]
    snapshots = examples_for(case)
    responses = snapshots[-1]["consumptions"]["consumption-a"]["responses"]
    responses.reverse()
    for response in responses:
        response["kind"] = "accepted"
    assert_case_witnesses(case, snapshots, ENVELOPES)


@pytest.mark.parametrize("counter", ["effect_applications", "progress_advances"])
def test_a_commit_resolution_cannot_hide_a_missing_effect_or_progress(counter):
    case = CASES["commit-ack-lost"]
    snapshots = examples_for(case)
    snapshots[0]["consumptions"]["consumption-a"]["counts"][counter] = 0
    with pytest.raises(AssertionError, match="incomplete committed counts"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


def test_result_and_authority_evidence_cannot_be_replaced_with_consistent_looking_snapshots():
    case = CASES["committed-replay"]
    envelopes = copy.deepcopy(ENVELOPES)
    envelopes["original"]["outcome"]["payload"]["latex"] = "wrong-result"
    with pytest.raises(AssertionError, match="source payload|delivered result"):
        assert_case_witnesses(case, examples_for(case), envelopes)


def test_changed_delivery_requires_a_conflict_even_when_the_original_record_stays_intact():
    case = CASES["conflicting-result"]
    snapshots = examples_for(case)
    snapshots[-1]["deliveries"] = ["replay"]
    with pytest.raises(AssertionError, match="delivered result"):
        assert_case_witnesses(case, snapshots, ENVELOPES)


def test_copied_observation_fixture_records_its_exact_integrated_source():
    metadata = json.loads((DIRECTORY / "observations.json").read_text())
    source = Path(__file__).resolve().parents[3] / metadata["source_fixture"]
    assert hashlib.sha256(source.read_bytes()).hexdigest() == metadata["source_fixture_sha256"]
    assert ENVELOPES["original"] == json.loads(source.read_text())["result"]
