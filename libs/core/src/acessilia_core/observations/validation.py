"""Pure observation readers and comparisons, without journal access or effects."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, ValidationError

from acessilia_core.observations.models import (
    CallBinding,
    CorrelatedObservation,
    CorrelatedObservationV1_0,
    CorrelatedObservationV1_1,
    DeclaredContract,
    DeliveredResult,
    MathRecognitionContract,
    PayloadContract,
)
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_CAPABILITY,
    RECOGNIZE_V2_VERSION,
    recognition_payload,
)
from acessilia_sdk.toolbox.errors import ToolboxContractViolation
from acessilia_sdk.toolbox.reference import ArtifactReference
from acessilia_sdk.toolbox.results import LatexResult, read_result


class ObservationContractError(ValueError):
    """Wrong identity, reader, shape or contradictory operational evidence."""


class ObservationBindingMismatch(ValueError):
    """The supplied observation is not bound to the expected authorized work."""


#: The envelope names its own version; it is never guessed from the shape.
_ENVELOPE: TypeAdapter[CorrelatedObservationV1_0 | CorrelatedObservationV1_1] = TypeAdapter(
    Annotated[
        CorrelatedObservationV1_0 | CorrelatedObservationV1_1,
        Field(discriminator="schema_version"),
    ]
)
#: The one capability version whose results each envelope version carries, and
#: the contract they declare. The contract names the reader.
_RESULTS: dict[str, tuple[tuple[str, int], type[DeclaredContract]]] = {
    "1.0.0": ((RECOGNIZE_CAPABILITY, 1), PayloadContract),
    "1.1.0": ((RECOGNIZE_CAPABILITY, RECOGNIZE_V2_VERSION), MathRecognitionContract),
}


def _check_contract(observation: CorrelatedObservation, outcome: DeliveredResult) -> None:
    """The envelope version, the capability version and the contract must agree."""
    call = observation.call
    capability, contract = _RESULTS[observation.schema_version]
    if (call.capability_id, call.capability_version) != capability:
        raise ObservationContractError("the selected result reader does not bind this capability version")
    if not isinstance(outcome.contract, contract):
        raise ObservationContractError("the declared contract is not the one of this capability version")


def _validate_result(observation: CorrelatedObservation) -> None:
    outcome = observation.outcome
    if not isinstance(outcome, DeliveredResult):
        return
    _check_contract(observation, outcome)
    if outcome.payload is not None:
        if isinstance(outcome.contract, MathRecognitionContract):
            recognition_payload(outcome.payload)
        else:
            read_result(outcome.payload, LatexResult)
    if outcome.reference is not None:
        reference = ArtifactReference.from_dict(outcome.reference)
        if reference.artifact_id != reference.digest:
            raise ObservationContractError("artifact identity and digest differ")
        if outcome.digest is not None and outcome.digest != reference.digest:
            raise ObservationContractError("result digest differs from its artifact reference")


def read_correlated_observation(payload: object) -> CorrelatedObservation:
    """Read JSON data using the explicit envelope and published payload readers.

    Authentication/scope checks remain the caller's responsibility. This does
    not assert remote authenticity, dereference bytes, validate current logical
    authorization or commit any decision. Use again after serializing storage.
    """
    try:
        # Reject non-JSON/non-finite values even inside optional provenance.
        json.dumps(payload, allow_nan=False)
        observation = _ENVELOPE.validate_python(payload)
        _validate_result(observation)
    except (ValidationError, ToolboxContractViolation, TypeError, ValueError) as exc:
        raise ObservationContractError(str(exc)) from exc
    return observation


def validate_new_consumption_binding(
    observation: CorrelatedObservation,
    expected_call: CallBinding,
    *,
    task_id: str,
    operation_id: str,
    authority_id: str,
) -> None:
    """Validate context for a NEW consumption, after Core authorization.

    An identical replay of a committed decision must be looked up first after
    authentication/scope. Do not run this current-revision check as a condition
    of replaying that historical decision. #640 owns the decision protocol.
    """
    expected = (task_id, operation_id, authority_id, expected_call)
    actual = (
        observation.task_id, observation.operation.operation_id,
        observation.operation.authority_id, observation.call,
    )
    if actual != expected:
        raise ObservationBindingMismatch("task, operation, authority or current call context differs")


def compare_result_deliveries(
    recorded: CorrelatedObservation,
    delivered: CorrelatedObservation,
) -> Literal["redelivery", "conflict"]:
    """Compare two results for the SAME correlated call, without applying them.

    Plan replacement, a new HTTP attempt and updated physical diagnostics do
    not change the result. This is neither a consumption-key generator nor a
    decision lookup; distinct authorized consumptions of one operation remain
    #640's responsibility. Inconclusive progress is not a conflicting result.
    """
    if not isinstance(recorded.outcome, DeliveredResult) or not isinstance(delivered.outcome, DeliveredResult):
        raise ObservationContractError("result comparison requires two result outcomes")
    _check_contract(recorded, recorded.outcome)
    _check_contract(delivered, delivered.outcome)
    if (
        recorded.task_id != delivered.task_id
        or recorded.call != delivered.call
        or recorded.operation.model_dump(exclude={"attempt_id"})
        != delivered.operation.model_dump(exclude={"attempt_id"})
    ):
        raise ObservationBindingMismatch("deliveries do not describe the same correlated call")
    before = json.dumps(
        recorded.outcome.model_dump(mode="json", exclude={"evidence"}),
        sort_keys=True, ensure_ascii=False, allow_nan=False,
    )
    after = json.dumps(
        delivered.outcome.model_dump(mode="json", exclude={"evidence"}),
        sort_keys=True, ensure_ascii=False, allow_nan=False,
    )
    return "redelivery" if before == after else "conflict"
