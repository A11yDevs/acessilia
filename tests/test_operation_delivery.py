"""#639 retained call correlation and #632-owned outcomes delivered to Core.

The opaque preassigned slots exercise existing registry behavior separately
from the approved namespace. Outcome fixtures are consumed from the #632
owner without editing them. Remote admission is represented by its actual
pre-attempt hook, not a real HTTP/provider qualification.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import cast

import httpx
import pytest
import respx

from acessilia_core.observations import (
    ObservationBindingMismatch,
    compare_result_deliveries,
    read_correlated_observation,
    validate_new_consumption_binding,
)
from acessilia_core.operation_delivery import (
    CallCorrelationUnavailable,
    deliver_correlated_observation,
    deliver_operation_outcome,
    operation_call_binding,
)
from acessilia_core.ports import OperationKind, remote_operation
from acessilia_sdk.toolbox.clients.math import ToolboxMathClient
from acessilia_sdk.toolbox.errors import ToolboxOperationWaitTimeout
from acessilia_sdk.toolbox.operation import (
    ATTEMPT_ID_HEADER,
    AUTHORITY_ID_HEADER,
    EXPECTED_AUTHORITY_ID_HEADER,
    OPERATION_ID_HEADER,
    TASK_ID_HEADER,
    OperationAttemptInfo,
    current_operation,
)
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry

CONTRACT_FIXTURES = (
    Path(__file__).resolve().parents[1]
    / "libs/core/tests/fixtures/correlated-observation/v1/observations.json"
)


def _observation(name="result"):
    return copy.deepcopy(json.loads(CONTRACT_FIXTURES.read_text(encoding="utf-8"))[name])


def _retain(payload, *, verified=True):
    observation = read_correlated_observation(payload)
    slot, fingerprint = operation_call_binding(observation.call)
    journal.reserve(
        observation.task_id, str(slot), authority=observation.operation.authority_id,
        capability=f"{observation.call.capability_id}@{observation.call.capability_version}",
        request_fingerprint=fingerprint, candidate_operation_id=observation.operation.operation_id,
        verify_authority=verified,
    )
    journal.mark_submitted(
        observation.task_id, str(slot), observation.operation.operation_id,
        authority=observation.operation.authority_id, attempt_id="original-http-attempt",
    )
    journal.set_state(observation.task_id, observation.operation.operation_id, "unresolved")
    return JobOperations(observation.task_id, OperationRegistry())


@pytest.fixture(autouse=True)
def isolated_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    journal.reset_migration_cache()
    journal.reset_observability_metrics()
    try:
        yield
    finally:
        journal.reset_migration_cache()


@pytest.mark.parametrize("second_task,second_slot", [
    ("job-a", "opaque-call-b"), ("job-b", "opaque-call-a"),
])
def test_distinct_preassigned_call_slots_do_not_alias_identical_commands(second_task, second_slot):
    registry = OperationRegistry()
    first = registry.begin(
        "job-a", cast(OperationKind, "opaque-call-a"), authority="store-a",
        capability="math.recognize@1", request_fingerprint="identical-command",
    )
    second = registry.begin(
        second_task, cast(OperationKind, second_slot), authority="store-a",
        capability="math.recognize@1", request_fingerprint="identical-command",
    )
    assert first.operation_id != second.operation_id
    assert journal.lookup("job-a", "opaque-call-a").entry.operation_id == first.operation_id
    assert journal.lookup(second_task, second_slot).entry.operation_id == second.operation_id


def test_retained_call_correlation_and_attempt_intent_survive_fresh_registry():
    task = "job-retained"
    slot = cast(OperationKind, "opaque-retained-call")
    attempts = []
    operation_ids = []

    for attempt_id in ("http-attempt-1", "http-attempt-2"):
        operations = JobOperations(task, OperationRegistry())
        with pytest.raises(ToolboxOperationWaitTimeout):
            with remote_operation(
                operations, slot, capability="math.recognize@1",
                request_fingerprint="immutable-command", verify_authority=True,
            ) as operation_id:
                operation_ids.append(operation_id)
                context = current_operation()
                assert context is not None and context.on_before_attempt is not None
                before = journal.lookup(task, str(slot)).entry
                assert before.operation_id == operation_id
                assert before.request_fingerprint == "immutable-command"
                assert before.verify_authority
                context.on_before_attempt(OperationAttemptInfo(
                    task, operation_id, attempt_id, "store-a",
                ))
                # This is the point at which the SDK may dispatch: the real
                # journal must already contain this attempt and its authority.
                recorded = journal.lookup(task, str(slot)).entry
                assert recorded.last_attempt_id == attempt_id
                assert recorded.submitted_at is not None
                assert recorded.authority == "store-a"
                attempts.append(recorded.attempt_count)
                raise ToolboxOperationWaitTimeout("admitted operation still running")
        assert journal.lookup(task, str(slot)).entry.state == "unresolved"

    assert operation_ids[0] == operation_ids[1]
    assert attempts == [1, 2]
    assert len(journal.list_task_entries(task)) == 1


@pytest.mark.parametrize("change", ["fingerprint", "authority"])
def test_retained_slot_cannot_deliver_a_command_or_authority_substitution(change):
    task, slot = "job-conflict", cast(OperationKind, "opaque-fixed-call")
    journal.reserve(
        task, str(slot), authority="store-a", capability="math.recognize@1",
        request_fingerprint="original-command", candidate_operation_id="retained-operation",
    )
    journal.mark_submitted(task, str(slot), "retained-operation", authority="store-a")
    journal.set_state(task, "retained-operation", "unresolved")
    before = journal.lookup(task, str(slot))
    error = (journal.OperationCorrelationConflictError if change == "fingerprint"
             else journal.OperationAuthorityMismatchError)
    with pytest.raises(error):
        OperationRegistry().begin(
            task, slot, authority="store-b" if change == "authority" else "store-a",
            capability="math.recognize@1",
            request_fingerprint="other-command" if change == "fingerprint" else "original-command",
        )
    assert journal.lookup(task, str(slot)) == before
    assert len(journal.list_task_entries(task)) == 1


@pytest.mark.parametrize("name", ["result", "reference_result", "failure", "cancelled", "inconclusive"])
def test_owner_outcomes_are_delivered_without_applying_effects_or_mutating_correlation(name, monkeypatch):
    payload = _observation(name)
    before_payload = copy.deepcopy(payload)
    operations = _retain(payload)
    before_rows = journal.list_task_entries(operations.job_id)

    def cannot_mutate(*_args, **_kwargs):
        pytest.fail("result delivery attempted to mutate or submit work")

    monkeypatch.setattr(operations, "begin", cannot_mutate)
    monkeypatch.setattr(operations, "finish", cannot_mutate)
    monkeypatch.setattr(operations, "mark_submitted", cannot_mutate)
    delivered = deliver_correlated_observation(operations, payload)
    assert delivered.outcome.kind == payload["outcome"]["kind"]
    assert delivered.model_dump(mode="json", by_alias=True, exclude_unset=True) == before_payload
    assert payload == before_payload
    assert journal.list_task_entries(operations.job_id) == before_rows


@pytest.mark.parametrize("name", ["result", "reference_result", "failure", "cancelled", "inconclusive"])
def test_sdk_outcome_data_is_wrapped_using_the_existing_journal_not_a_fabricated_identity(name):
    payload = _observation(name)
    operations = _retain(payload)
    call = read_correlated_observation(payload).call
    before = journal.list_task_entries(operations.job_id)
    delivered = deliver_operation_outcome(
        operations, call, payload["outcome"], attempt_id="observed-delivery-attempt",
    )
    assert delivered.call == call
    assert delivered.operation.operation_id == before[0].operation_id
    assert delivered.operation.authority_id == before[0].authority
    assert delivered.operation.attempt_id == "observed-delivery-attempt"
    assert delivered.operation.profile is None
    assert delivered.plan_binding is None
    data = delivered.model_dump(mode="json", by_alias=True, exclude_unset=True)
    assert data["outcome"] == payload["outcome"]
    assert journal.list_task_entries(operations.job_id) == before


def test_delivery_refuses_another_task_before_reading_its_correlation(monkeypatch):
    payload = _observation()
    operations = JobOperations("another-task", OperationRegistry())

    def cannot_read(*_args):
        pytest.fail("delivery looked up another task's journal binding")

    monkeypatch.setattr(operations, "lookup_call", cannot_read)
    with pytest.raises(ObservationBindingMismatch):
        deliver_correlated_observation(operations, payload)
    assert not settings.db_path.exists()


@pytest.mark.parametrize("field,value", [
    ("input_fingerprint", "another-input"), ("context_fingerprint", "another-context"),
    ("request_fingerprint", "another-command"), ("manifest_revision", 4),
])
def test_delivery_preserves_the_original_call_seal_for_newly_altered_context(field, value):
    payload = _observation()
    operations = _retain(payload)
    before = journal.list_task_entries(operations.job_id)
    payload["call"][field] = value
    with pytest.raises(ObservationBindingMismatch):
        deliver_correlated_observation(operations, payload)
    assert journal.list_task_entries(operations.job_id) == before


@pytest.mark.parametrize("reason", ["absent", "expired", "unknown", "unverified"])
def test_unavailable_correlation_never_authorizes_a_new_operation(reason, monkeypatch):
    payload = _observation()
    operations = _retain(payload, verified=reason != "unverified")
    if reason in {"absent", "expired"}:
        journal.forget(operations.job_id)
    elif reason == "unknown":
        monkeypatch.setattr(journal, "lookup", lambda *_: journal.JournalLookup("unknown", error="unavailable"))

    def cannot_begin(*_args, **_kwargs):
        pytest.fail("missing correlation was treated as authorization for new work")

    monkeypatch.setattr(operations, "begin", cannot_begin)
    before = journal.list_task_entries(operations.job_id)
    with pytest.raises(CallCorrelationUnavailable):
        deliver_correlated_observation(operations, payload)
    assert journal.list_task_entries(operations.job_id) == before


def test_late_redelivery_keeps_original_context_without_requiring_a_current_revision():
    payload = _observation()
    operations = _retain(payload)
    first = deliver_correlated_observation(operations, payload)
    payload["operation"]["attempt_id"] = "later-http-attempt"
    payload["plan_binding"]["plan_id"] = "replacement-plan"
    later = deliver_correlated_observation(operations, payload)
    assert compare_result_deliveries(first, later) == "redelivery"
    current = later.call.model_copy(update={"manifest_revision": later.call.manifest_revision + 1})
    # A Core observer checks this only for a new logical consumption, after
    # looking up any authorized committed decision; delivery does not do so.
    with pytest.raises(ObservationBindingMismatch):
        validate_new_consumption_binding(
            later, current, task_id=operations.job_id,
            operation_id=later.operation.operation_id, authority_id=later.operation.authority_id,
        )


def test_conflicting_valid_results_are_delivered_as_data_for_the_core_to_decide():
    payload = _observation()
    operations = _retain(payload)
    before = journal.list_task_entries(operations.job_id)
    first = deliver_correlated_observation(operations, payload)
    payload["outcome"]["payload"]["latex"] = "different valid result"
    other = deliver_correlated_observation(operations, payload)
    assert compare_result_deliveries(first, other) == "conflict"
    assert journal.list_task_entries(operations.job_id) == before


@pytest.mark.parametrize("field,value", [("call_id", "another-call"), ("target_id", "another-target")])
def test_distinct_authorized_calls_or_targets_do_not_share_an_operation_for_identical_input(field, value):
    first_payload = _observation()
    first_operations = _retain(first_payload)
    second_payload = copy.deepcopy(first_payload)
    second_payload["call"][field] = value
    second_payload["operation"]["operation_id"] = "second-authorized-operation"
    second_operations = _retain(second_payload)
    first = deliver_correlated_observation(first_operations, first_payload)
    second = deliver_correlated_observation(second_operations, second_payload)
    assert first.call.input_fingerprint == second.call.input_fingerprint
    assert first.operation.operation_id != second.operation.operation_id
    assert first.call != second.call
    assert len(journal.list_task_entries(first_operations.job_id)) == 2


@pytest.mark.asyncio
async def test_sdk_synchronous_retained_fixture_delivers_original_binding_and_observed_call_counts():
    """Real SDK/journal with an HTTP double, not Toolbox/provider qualification.

    The authority fixture deliberately retains the result throughout this
    test. This demonstrates client ingress/attempt/delivery correlation;
    production retention, response-loss recovery and actual execution counts
    still require the independent Toolbox and shared real-HTTP evidence.
    """
    template = _observation()
    original = read_correlated_observation(template)
    call = original.call
    slot, fingerprint = operation_call_binding(call)
    url, authority = "http://correlated-delivery.test", "fixture-store-a"
    ingress, deliveries = [], []
    counts = {"fixture_executions": 0, "retained_redeliveries": 0}
    retained = None

    def execute(request):
        nonlocal retained
        row = journal.lookup(original.task_id, str(slot)).entry
        assert row.operation_id == request.headers[OPERATION_ID_HEADER]
        assert row.last_attempt_id == request.headers[ATTEMPT_ID_HEADER]
        assert row.authority == request.headers[EXPECTED_AUTHORITY_ID_HEADER] == authority
        assert row.submitted_at is not None and row.request_fingerprint == fingerprint
        assert request.headers[TASK_ID_HEADER] == original.task_id
        ingress.append((row.operation_id, row.last_attempt_id))
        if retained is None:
            counts["fixture_executions"] += 1
            retained = {
                "status": "succeeded", "capability": "math.recognize",
                "provider": "fixture-provider", "document": {"latex": "x + y", "confidence": 0.9},
                "provenance": {"provider_version": "fixture-1"},
            }
        else:
            counts["retained_redeliveries"] += 1
        return httpx.Response(200, headers={AUTHORITY_ID_HEADER: authority}, json=retained)

    with respx.mock() as router:
        router.get(f"{url}/v1/operations/authority").respond(
            200, headers={AUTHORITY_ID_HEADER: authority}, json={"authority_id": authority},
        )
        post = router.post(f"{url}/v1/capabilities/math.recognize:execute").mock(side_effect=execute)
        for plan_id in ("first-plan", "replacement-plan"):
            operations = JobOperations(original.task_id, OperationRegistry())
            client = ToolboxMathClient(base_url=url, provider="fixture-provider", api_key="fixture-key", retries=0)
            try:
                with remote_operation(
                    operations, slot, capability="math.recognize@1",
                    request_fingerprint=fingerprint, verify_authority=True,
                ):
                    raw = await client.recognize(artifact_id="sha256:" + "a" * 64)
                outcome = {
                    "kind": "result", "contract": template["outcome"]["contract"],
                    "payload": raw["document"], "provenance": raw["provenance"],
                }
                plan = original.plan_binding.model_copy(update={"plan_id": plan_id})
                deliveries.append(deliver_operation_outcome(
                    operations, call, outcome, attempt_id=ingress[-1][1], plan_binding=plan,
                ))
            finally:
                await client.close()
        assert post.call_count == 2

    assert counts == {"fixture_executions": 1, "retained_redeliveries": 1}
    assert len(ingress) == 2 and ingress[0][0] == ingress[1][0]
    assert ingress[0][1] != ingress[1][1]
    assert all(item.call == call and item.task_id == original.task_id for item in deliveries)
    assert all(item.operation.authority_id == authority for item in deliveries)
    assert compare_result_deliveries(*deliveries) == "redelivery"
    assert len(journal.list_task_entries(original.task_id)) == 1
