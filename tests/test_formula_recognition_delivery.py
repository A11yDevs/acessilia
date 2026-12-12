"""Default-off planned-consumer delivery with the existing journal (#639).

Synthetic #632 fixtures exercise read-only delivery, not provider/runtime
qualification or #640 logical consumption. No SDK submission runs here.
"""

from __future__ import annotations

import copy
import json
from dataclasses import replace
from pathlib import Path

import pytest

from acessilia_core.observations import (
    ObservationBindingMismatch,
    ObservationContractError,
    compare_result_deliveries,
    read_correlated_observation,
)
from acessilia_core.operation_delivery import (
    CallCorrelationUnavailable,
    RetainedOperationOutcome,
    operation_call_binding,
)
from acessilia_core.pipeline.handlers import formula_recognition as handler
from acessilia_core.pipeline.handlers.messages import MSG_FORMULA_DELIVERY_PENDING
from acessilia_core.ports import RunPorts
from acessilia_core.remote_call_correlation import CallOperationLookup
from acessilia_sdk.toolbox.operation import current_operation
from backend.config.settings import settings
from backend.services import operation_journal as journal
from backend.services.operation_registry import JobOperations, OperationRegistry
from tests.core_config_support import core_config
from tests.pddl_support import build_element, build_manifest, build_obligation

FIXTURES = Path(__file__).resolve().parents[1] / "libs/core/tests/fixtures/correlated-observation/v1/observations.json"


class Delivery:
    def __init__(self, retained=()):
        self.retained = retained
        self.reads = []
        self.observations = []

    def read(self, obligation_id):
        self.reads.append(obligation_id)
        return self.retained

    def deliver(self, observation):
        self.observations.append(observation)


def _retained(name="result"):
    payload = json.loads(FIXTURES.read_text(encoding="utf-8"))[name]
    observation = read_correlated_observation(payload)
    return observation, RetainedOperationOutcome(
        observation.call, payload["outcome"], observation.operation.attempt_id, observation.plan_binding,
    )


def _journal(observation):
    slot, fingerprint = operation_call_binding(observation.call)
    journal.reserve(
        observation.task_id, str(slot), authority=observation.operation.authority_id,
        capability="math.recognize@1", request_fingerprint=fingerprint,
        candidate_operation_id=observation.operation.operation_id, verify_authority=True,
    )
    journal.mark_submitted(
        observation.task_id, str(slot), observation.operation.operation_id,
        authority=observation.operation.authority_id, attempt_id="original-attempt",
    )
    journal.set_state(observation.task_id, observation.operation.operation_id, "unresolved")
    return JobOperations(observation.task_id, OperationRegistry())


def _cannot_mutate(*_args, **_kwargs):
    pytest.fail("read-only delivery attempted execution, mutation or progress")


@pytest.fixture(autouse=True)
def isolated_journal(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    journal.reset_migration_cache()
    try:
        yield
    finally:
        journal.reset_migration_cache()


@pytest.fixture
def manifest():
    return build_manifest(
        [build_element("formula-a", "formula", text="original text")],
        [build_obligation("recognize-formulas", ["formula-a"], ["formula-recognizer"])],
    )


def _ports(operations, delivery, monkeypatch):
    ports = replace(RunPorts.none(), operations=operations, formula_recognition_delivery=delivery)
    ports.services.progress = _cannot_mutate
    ports.services.step_checkpoint = _cannot_mutate
    for name in ("begin", "finish", "mark_submitted"):
        monkeypatch.setattr(operations, name, _cannot_mutate)
    monkeypatch.setattr(handler, "_recognize_formulas", _cannot_mutate)
    monkeypatch.setattr("acessilia_core.ports.new_operation_id", _cannot_mutate)
    return ports


def _run(manifest, ports):
    return handler._handle_formula_recognizer_method(
        manifest, manifest.obligations[0].id, config=core_config(), ports=ports,
    )


RECOGNITION_V2_PAYLOAD = {
    "contract": "math-recognition@2",
    "outcome": "recognized",
    "candidates": [
        {"latex": "x^2", "confidence": 0.9, "text_layer_agreement": None}
    ],
    "equation_number": {"label": "", "stripped_latex": ""},
    "provenance": {
        "capability": "math.recognize",
        "capability_version": 2,
        "provider": "rapid-latex-ocr",
        "provider_version": "0.1",
        "docstruct_version": "0.6.2",
        "cache_hit": False,
        "recognition_mode": "remote_ocr",
    },
}


@pytest.mark.parametrize(
    ("version", "payload"),
    [(1, {"latex": "x^2", "confidence": 0.9}), (2, RECOGNITION_V2_PAYLOAD)],
    ids=["v1-latex", "v2-recognition"],
)
def test_the_retained_reader_binds_both_recognition_versions(version, payload):
    """A journal written before the ``@2`` migration stays readable (#1131)."""
    from acessilia_core.observations.validation import _validate_result

    original, retained = _retained("result")
    observation = original.model_copy(
        update={
            "call": retained.call.model_copy(update={"capability_version": version}),
            "outcome": original.outcome.model_copy(update={"payload": payload}),
        }
    )

    _validate_result(observation)  # Both versions, each with its own reader.


def test_the_retained_reader_refuses_another_recognition_version():
    from acessilia_core.observations.validation import (
        ObservationContractError,
        _validate_result,
    )

    original, retained = _retained("result")
    observation = original.model_copy(
        update={
            "call": retained.call.model_copy(update={"capability_version": 3}),
            "outcome": original.outcome.model_copy(
                update={"payload": RECOGNITION_V2_PAYLOAD}
            ),
        }
    )

    with pytest.raises(ObservationContractError, match="does not bind"):
        _validate_result(observation)


@pytest.mark.parametrize("name", ["result", "reference_result", "failure", "cancelled", "inconclusive"])
def test_retained_outcome_delivery_does_not_apply_effect_or_progress(name, manifest, monkeypatch):
    original, retained = _retained(name)
    operations = _journal(original)
    delivery = Delivery((retained,))
    ports = _ports(operations, delivery, monkeypatch)
    before_manifest = manifest.model_dump(mode="json")
    before_rows = journal.list_task_entries(operations.job_id)
    before_outcome = copy.deepcopy(retained.outcome)

    result = _run(manifest, ports)

    assert not result.success and not result.validated
    assert result.failure_kind is None and result.artifacts == []
    assert result.message == MSG_FORMULA_DELIVERY_PENDING
    assert delivery.reads == [manifest.obligations[0].id]
    delivered, = delivery.observations
    assert delivered.call == original.call
    assert delivered.operation.operation_id == original.operation.operation_id
    assert delivered.operation.authority_id == original.operation.authority_id
    assert delivered.operation.attempt_id == retained.attempt_id
    assert delivered.operation.profile is None  # Never inferred from the fixture or configuration.
    assert delivered.plan_binding == retained.plan_binding
    assert delivered.model_dump(mode="json", exclude_unset=True)["outcome"] == before_outcome
    assert retained.outcome == before_outcome
    assert manifest.model_dump(mode="json") == before_manifest
    assert journal.list_task_entries(operations.job_id) == before_rows
    assert current_operation() is None
    assert ports.outcome.result_origin == "unknown" and ports.outcome.reused_phases == []


def test_replay_after_registry_restart_preserves_historical_context(manifest, monkeypatch):
    original, retained = _retained()
    operations = _journal(original)
    before = journal.list_task_entries(operations.job_id)
    delivery = Delivery((retained,))
    _run(manifest, _ports(operations, delivery, monkeypatch))

    manifest.revision += 1
    manifest.elements.clear()
    manifest.obligations[0].target_ids = ["a-current-target"]
    delivery.retained = (replace(
        retained, attempt_id="retained-later-attempt",
        plan_binding=retained.plan_binding.model_copy(update={"plan_id": "replacement-plan"}),
    ),)
    restarted = JobOperations(operations.job_id, OperationRegistry())
    result = _run(manifest, _ports(restarted, delivery, monkeypatch))

    assert not result.success and not result.validated
    first, replay = delivery.observations
    assert compare_result_deliveries(first, replay) == "redelivery"
    assert replay.call == original.call
    assert replay.plan_binding.plan_id == "replacement-plan"
    assert replay.operation.attempt_id == "retained-later-attempt"
    assert journal.list_task_entries(operations.job_id) == before


def test_conflicting_results_are_delivered_without_deciding_consumption(manifest, monkeypatch):
    original, retained = _retained()
    operations = _journal(original)
    conflicting = copy.deepcopy(retained.outcome)
    conflicting["payload"]["latex"] = "another valid result"
    delivery = Delivery((retained, replace(retained, outcome=conflicting)))
    before = journal.list_task_entries(operations.job_id)

    result = _run(manifest, _ports(operations, delivery, monkeypatch))

    assert not result.success and not result.validated
    assert compare_result_deliveries(*delivery.observations) == "conflict"
    assert journal.list_task_entries(operations.job_id) == before


#: The versions whose retained outcomes this adapter delivers: ``@1`` for the
#: runs recorded before the migration and ``@2`` after it (#1131). A version
#: outside the pair is still a foreign binding.
@pytest.mark.parametrize("field,value", [
    ("request_fingerprint", "changed-command"), ("input_fingerprint", "changed-input"),
    ("context_fingerprint", "changed-context"), ("manifest_revision", 4),
    ("capability_id", "math.convert"), ("capability_version", 3),
])
def test_conflicting_call_binding_is_refused(field, value, manifest, monkeypatch):
    original, retained = _retained()
    operations = _journal(original)
    altered = replace(retained, call=retained.call.model_copy(update={field: value}))
    delivery = Delivery((altered,))
    before = journal.list_task_entries(operations.job_id)

    with pytest.raises(ObservationBindingMismatch):
        _run(manifest, _ports(operations, delivery, monkeypatch))

    assert delivery.observations == []
    assert journal.list_task_entries(operations.job_id) == before


@pytest.mark.parametrize("state", ["absent", "unknown"])
def test_unrecoverable_journal_never_authorizes_submission(state, manifest, monkeypatch):
    original, retained = _retained()
    if state == "unknown":
        operations = _journal(original)
        monkeypatch.setattr(journal, "lookup", lambda *_args: journal.JournalLookup("unknown", error="unreadable"))
    else:
        operations = JobOperations(original.task_id, OperationRegistry())
    delivery = Delivery((retained,))
    before = journal.list_task_entries(operations.job_id)

    with pytest.raises(CallCorrelationUnavailable):
        _run(manifest, _ports(operations, delivery, monkeypatch))

    assert delivery.observations == []
    assert journal.list_task_entries(operations.job_id) == before
    if state == "absent":
        assert not settings.db_path.exists()


def test_owner_payload_validation_runs_before_delivery(manifest, monkeypatch):
    original, retained = _retained()
    operations = _journal(original)
    invalid = copy.deepcopy(retained.outcome)
    invalid["payload"]["latex"] = 12
    delivery = Delivery((replace(retained, outcome=invalid),))

    with pytest.raises(ObservationContractError):
        _run(manifest, _ports(operations, delivery, monkeypatch))

    assert delivery.observations == []


def test_journal_is_rechecked_at_delivery_boundary(manifest, monkeypatch):
    original, retained = _retained()
    operations = _journal(original)
    delivery = Delivery((retained,))
    before = journal.list_task_entries(operations.job_id)
    original_lookup = operations.lookup_call
    lookups = []

    def lookup(slot):
        lookups.append(slot)
        if len(lookups) == 1:
            return original_lookup(slot)
        return CallOperationLookup("unknown", error="journal became unavailable")

    monkeypatch.setattr(operations, "lookup_call", lookup)
    with pytest.raises(CallCorrelationUnavailable):
        _run(manifest, _ports(operations, delivery, monkeypatch))

    assert len(lookups) == 2
    assert delivery.observations == []
    assert journal.list_task_entries(operations.job_id) == before


@pytest.mark.parametrize("operations", [None, object()])
def test_missing_journal_read_port_is_explicitly_unavailable(operations, manifest):
    delivery = Delivery((_retained()[1],))
    ports = replace(RunPorts.none(), operations=operations, formula_recognition_delivery=delivery)

    with pytest.raises(CallCorrelationUnavailable):
        _run(manifest, ports)

    assert delivery.reads == [] and delivery.observations == []


def test_no_retained_outcomes_remains_pending_without_falling_through(manifest, monkeypatch):
    operations = JobOperations("fixture-task", OperationRegistry())
    delivery = Delivery()
    result = _run(manifest, _ports(operations, delivery, monkeypatch))
    assert not result.success and not result.validated
    assert delivery.observations == []
    assert not settings.db_path.exists()


def test_delivery_does_not_invent_attempt_or_plan_binding(manifest, monkeypatch):
    original, retained = _retained()
    operations = _journal(original)
    delivery = Delivery((replace(retained, attempt_id=None, plan_binding=None),))
    _run(manifest, _ports(operations, delivery, monkeypatch))
    delivered, = delivery.observations
    assert delivered.operation.attempt_id is None and delivered.plan_binding is None


def test_default_port_runs_the_existing_formula_recognizer(manifest, monkeypatch):
    ports = RunPorts.none()
    assert ports.formula_recognition_delivery is None
    calls = []

    async def legacy(*args):
        calls.append(args)

    monkeypatch.setattr(handler, "_recognize_formulas", legacy)
    monkeypatch.setattr(handler, "deliver_operation_outcome", _cannot_mutate)
    result = _run(manifest, ports)
    assert result.success and result.validated
    assert len(calls) == 1
    assert calls[0][0] is manifest and calls[0][3] is ports
