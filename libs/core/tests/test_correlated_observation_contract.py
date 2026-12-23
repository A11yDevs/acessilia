"""#632's pure boundary: correlation and typed content never apply an effect."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from acessilia_core.observations import (
    MATH_RECOGNITION_CONTRACT,
    OBSERVATION_SCHEMA_ID,
    RECOGNITION_OBSERVATION_SCHEMA_ID,
    CallBinding,
    ObservationBindingMismatch,
    ObservationContractError,
    compare_result_deliveries,
    read_correlated_observation,
    validate_new_consumption_binding,
)
from acessilia_core.observations.schema import correlated_observation_schema

FIXTURE = json.loads((Path(__file__).parent / "fixtures/correlated-observation/v1/observations.json").read_text())
FIXTURE_V1_1 = json.loads(
    (Path(__file__).parent / "fixtures/correlated-observation/v1.1/observations.json").read_text()
)
LATEX_CONTRACT = FIXTURE["result"]["outcome"]["contract"]
RECOGNITION_CONTRACT = FIXTURE_V1_1["result"]["outcome"]["contract"]
ROOT = Path(__file__).resolve().parents[3]


def example(name="result"):
    return copy.deepcopy(FIXTURE[name])


def change(payload, path, value):
    *parents, key = path.split(".")
    for parent in parents:
        payload = payload[parent]
    payload[key] = value


def check_current(observation, call=None, **overrides):
    expected = dict(task_id="fixture-task", operation_id="fixture-operation-a", authority_id="fixture-store-a")
    expected.update(overrides)
    validate_new_consumption_binding(observation, call or observation.call, **expected)


@pytest.mark.parametrize("name", ["result", "reference_result", "failure", "cancelled", "inconclusive"])
def test_frozen_fixture_has_explicit_contract_and_round_trips_without_inventing_fields(name):
    payload = example(name)
    before = copy.deepcopy(payload)
    observation = read_correlated_observation(payload)
    Draft202012Validator(correlated_observation_schema()).validate(payload)
    assert observation.model_dump(mode="json", by_alias=True, exclude_unset=True) == before
    assert payload == before
    check_current(observation)
    with pytest.raises(ValidationError):
        observation.task_id = "another-task"


def test_generated_schema_has_distinct_identity_and_is_synchronized():
    schema = correlated_observation_schema()
    Draft202012Validator.check_schema(schema)
    assert schema["$id"] == OBSERVATION_SCHEMA_ID
    assert {"$schema", "schema_version"}.issubset(schema["required"])
    assert json.loads((ROOT / "schemas/correlated_observation.schema.json").read_text()) == schema


@pytest.mark.parametrize("path,value", [
    ("$schema", "urn:a11y-devs:schema:processing-manifest:1.1.0"),
    ("schema_version", "2.0.0"), ("task_id", "   "), ("call.call_id", ""),
    ("call.manifest_revision", True), ("call.capability_version", "1"),
    ("operation.profile", "unknown-profile"),
    ("outcome.contract.identity", "urn:a11y-devs:schema:mathml:1.0.0"),
    ("outcome.contract.version", "2.0.0"),
    ("outcome.contract.validator_id", "acessilia_sdk.toolbox.results.MathmlResult"),
    ("outcome.contract.validator_version", 2),
    ("outcome.contract.validator_version", True),
    ("outcome.payload", {"latex": ""}), ("outcome.payload", {"latex": True}),
    ("outcome.payload", {"latex": "x", "confidence": 2}),
    ("outcome.kind", "accepted"), ("plan_binding.step_index", -1),
    ("outcome.code", "provider_output_invalid"), ("outcome.code", "provider_timeout"),
])
def test_wrong_contract_reader_shape_or_type_is_refused(path, value):
    payload = example()
    change(payload, path, value)
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


@pytest.mark.parametrize("field", ["$schema", "schema_version", "task_id", "call", "operation", "outcome"])
def test_missing_envelope_fields_cannot_select_an_implicit_contract(field):
    payload = example()
    payload.pop(field)
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


@pytest.mark.parametrize("where", ["root", "call", "operation", "outcome", "outcome.contract"])
def test_boundary_fields_are_closed(where):
    payload = example()
    selected = payload
    if where != "root":
        for key in where.split("."):
            selected = selected[key]
    selected["unapproved_extension"] = True
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


@pytest.mark.parametrize("evidence", [
    {"state": "running", "terminal": True},
    {"state": "finished", "terminal": False},
    {"observed_authority_id": "fixture-store-b"},
    {"physical_execution": "assumed-drained"},
])
def test_contradictory_evidence_cannot_certify_a_result(evidence):
    payload = example()
    payload["outcome"]["evidence"] = evidence
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


def test_cancel_acknowledgement_remains_inconclusive_and_physical_work_is_independent():
    payload = example("inconclusive")
    payload["outcome"].pop("code")
    payload["outcome"]["evidence"]["state"] = "reconciling"
    assert read_correlated_observation(payload).outcome.kind == "inconclusive"
    payload["outcome"]["kind"] = "cancelled"
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)
    cancelled = read_correlated_observation(example("cancelled"))
    assert cancelled.outcome.evidence.physical_execution == "possibly_active"


def test_reference_digest_is_not_replaced_with_a_hash_of_json_payload():
    payload = example("reference_result")
    payload["outcome"]["digest"] = "sha256:" + "b" * 64
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)
    payload = example("reference_result")
    payload["outcome"]["reference"]["artifact_id"] = "sha256:" + "b" * 64
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), object()])
def test_non_json_provenance_is_refused_without_synthesizing_provenance(value):
    payload = example()
    payload["outcome"]["provenance"] = {"received_value": value}
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


def test_unregistered_capability_cannot_borrow_the_latex_validator():
    payload = example()
    payload["call"]["capability_id"] = "math.convert"
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


@pytest.mark.parametrize("path", ["call.call_id", "call.target_id", "call.context_fingerprint", "call.input_fingerprint", "call.request_fingerprint"])
def test_new_consumption_rejects_a_different_current_call_binding(path):
    original = read_correlated_observation(example())
    changed = example()["call"]
    changed[path.split(".")[-1]] = "changed-context"
    with pytest.raises(ObservationBindingMismatch):
        check_current(original, CallBinding.model_validate(changed))


@pytest.mark.parametrize("field", ["task_id", "operation_id", "authority_id"])
def test_scope_and_original_operational_binding_are_checked(field):
    with pytest.raises(ObservationBindingMismatch):
        check_current(read_correlated_observation(example()), **{field: "wrong-binding"})


def test_redelivery_ignores_new_http_attempt_plan_and_physical_diagnostics():
    original = read_correlated_observation(example())
    payload = example()
    payload["operation"]["attempt_id"] = "fixture-http-2"
    payload["plan_binding"] = {"plan_id": "replacement-plan", "step_index": 2}
    payload["outcome"]["evidence"] = {"state": "finished", "terminal": True, "physical_execution": "drained"}
    delivered = read_correlated_observation(payload)
    assert compare_result_deliveries(original, delivered) == FIXTURE["oracles"]["new_http_attempt"]


def test_changed_result_is_a_conflict_without_mutating_recorded_content():
    original = read_correlated_observation(example())
    payload = example()
    payload["outcome"]["payload"]["latex"] = "x - y"
    assert compare_result_deliveries(original, read_correlated_observation(payload)) == "conflict"
    assert original.outcome.payload["latex"] == "x + y"


def test_current_revision_check_is_separate_from_committed_replay_comparison():
    original = read_correlated_observation(example())
    current = original.call.model_copy(update={"manifest_revision": 4, "context_fingerprint": "advanced"})
    with pytest.raises(ObservationBindingMismatch):
        check_current(original, current)
    assert compare_result_deliveries(original, read_correlated_observation(example())) == "redelivery"


def test_distinct_authorized_consumptions_are_not_deduplicated_by_operation_id():
    original = read_correlated_observation(example())
    payload = example()
    payload["call"]["call_id"] = "second-call"
    payload["call"]["target_id"] = "formula-b"
    delivered = read_correlated_observation(payload)
    check_current(delivered)
    assert delivered.operation.operation_id == original.operation.operation_id
    with pytest.raises(ObservationBindingMismatch):
        compare_result_deliveries(original, delivered)


@pytest.mark.parametrize("kind", ["failure", "cancelled", "inconclusive"])
def test_non_results_are_not_misclassified_as_result_conflicts(kind):
    with pytest.raises(ObservationContractError):
        compare_result_deliveries(read_correlated_observation(example()), read_correlated_observation(example(kind)))


def test_payload_extensions_retain_the_existing_sdk_reader_compatibility_policy():
    payload = example()
    payload["outcome"]["payload"]["producer_extension"] = {"available": True}
    observation = read_correlated_observation(payload)
    assert observation.outcome.payload == payload["outcome"]["payload"]
    assert compare_result_deliveries(read_correlated_observation(example()), observation) == "conflict"


@pytest.mark.parametrize("code", ["operation_wait_timeout", "operation_result_expired", "operation_outcome_uncertain", "operation_not_found"])
def test_known_inconclusive_codes_cannot_be_reclassified_as_terminal_failure(code):
    payload = example("failure")
    payload["outcome"]["code"] = code
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)
    payload["outcome"] = {"kind": "inconclusive", "code": code}
    assert read_correlated_observation(payload).outcome.kind == "inconclusive"


def test_result_requires_content_and_cannot_fabricate_an_artifact_digest():
    payload = example()
    payload["outcome"].pop("payload")
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)
    payload = example()
    payload["outcome"]["digest"] = "sha256:" + "a" * 64
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


def test_only_received_provenance_is_preserved_and_input_data_is_not_aliased():
    payload = example()
    payload["outcome"]["provenance"] = {"published": {"provider": "fixture-only"}}
    observation = read_correlated_observation(payload)
    payload["outcome"]["provenance"]["published"]["provider"] = "mutated"
    assert observation.outcome.provenance == {"published": {"provider": "fixture-only"}}


def test_result_comparison_distinguishes_json_boolean_from_number_in_received_provenance():
    payload = example()
    payload["outcome"]["provenance"] = {"received_flag": True}
    recorded = read_correlated_observation(payload)
    payload["outcome"]["provenance"]["received_flag"] = 1
    delivered = read_correlated_observation(payload)
    assert compare_result_deliveries(recorded, delivered) == "conflict"


# -- the envelope of ``math.recognize@2`` (1.1.0) ------------------------------


def example_v1_1(name="result"):
    return copy.deepcopy(FIXTURE_V1_1[name])


@pytest.mark.parametrize("name", ["result", "reference_result", "failure", "cancelled", "inconclusive"])
def test_the_recognition_envelope_round_trips_in_its_own_version(name):
    payload = example_v1_1(name)
    observation = read_correlated_observation(payload)
    Draft202012Validator(correlated_observation_schema("1.1.0")).validate(payload)
    assert observation.model_dump(mode="json", by_alias=True, exclude_unset=True) == payload
    assert not Draft202012Validator(correlated_observation_schema()).is_valid(payload)
    assert not Draft202012Validator(correlated_observation_schema("1.1.0")).is_valid(example(name))


def test_the_recognition_schema_has_its_own_identity_and_is_synchronized():
    schema = correlated_observation_schema("1.1.0")
    assert schema["$id"] == RECOGNITION_OBSERVATION_SCHEMA_ID
    path = ROOT / "schemas/correlated_observation.v1.1.schema.json"
    assert json.loads(path.read_text()) == schema
    assert MATH_RECOGNITION_CONTRACT.model_dump(mode="json") == RECOGNITION_CONTRACT


@pytest.mark.parametrize("name", ["result", "reference_result"])
@pytest.mark.parametrize("build,capability_version,contract", [
    (example, 1, RECOGNITION_CONTRACT),
    (example, 2, LATEX_CONTRACT),
    (example, 2, RECOGNITION_CONTRACT),
    (example, 3, LATEX_CONTRACT),
    (example_v1_1, 1, LATEX_CONTRACT),
    (example_v1_1, 1, RECOGNITION_CONTRACT),
    (example_v1_1, 2, LATEX_CONTRACT),
    (example_v1_1, 3, RECOGNITION_CONTRACT),
])
def test_an_incompatible_envelope_capability_and_contract_are_refused(
    build, capability_version, contract, name
):
    """Also for a result by reference, where no reader looks at the content."""
    payload = build(name)
    payload["call"]["capability_version"] = capability_version
    payload["outcome"]["contract"] = dict(contract)
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


@pytest.mark.parametrize("path,value", [
    ("$schema", OBSERVATION_SCHEMA_ID), ("schema_version", "1.0.0"), ("schema_version", "1.2.0"),
    ("call.capability_id", "math.convert"),
    ("outcome.contract.version", "1.0.0"), ("outcome.contract.validator_version", True),
    ("outcome.contract.validator_id", LATEX_CONTRACT["validator_id"]),
    ("outcome.payload", {"latex": "x + y"}), ("outcome.payload.outcome", "legitimate_absence"),
])
def test_a_recognition_envelope_with_a_wrong_identity_or_document_is_refused(path, value):
    payload = example_v1_1()
    change(payload, path, value)
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)


@pytest.mark.parametrize("name", ["failure", "cancelled", "inconclusive"])
def test_the_recognition_envelope_binds_its_capability_in_every_outcome(name):
    payload = example_v1_1(name)
    payload["call"]["capability_version"] = 1
    with pytest.raises(ObservationContractError):
        read_correlated_observation(payload)
    # The first envelope never restricted the call of an outcome without a result.
    payload = example(name)
    payload["call"]["capability_version"] = 2
    assert read_correlated_observation(payload).outcome.kind == name


def test_recognition_results_are_compared_only_with_their_own_version():
    recorded = read_correlated_observation(example_v1_1())
    assert compare_result_deliveries(recorded, read_correlated_observation(example_v1_1())) == "redelivery"
    changed = example_v1_1()
    changed["outcome"]["payload"]["candidates"][0]["latex"] = "x - y"
    assert compare_result_deliveries(recorded, read_correlated_observation(changed)) == "conflict"
    with pytest.raises(ObservationBindingMismatch):
        compare_result_deliveries(recorded, read_correlated_observation(example()))
    # A copy skips the reader; the comparison still refuses the pair.
    forged = read_correlated_observation(example()).model_copy(update={"call": recorded.call})
    for pair in [(recorded, forged), (forged, recorded)]:
        with pytest.raises(ObservationContractError):
            compare_result_deliveries(*pair)
