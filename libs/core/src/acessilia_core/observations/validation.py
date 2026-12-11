"""Pure observation readers and comparisons, without journal access or effects."""

from __future__ import annotations

import json
from typing import Literal

from pydantic import ValidationError

from acessilia_core.observations.models import (
    CallBinding,
    CorrelatedObservation,
    ResultOutcome,
)
from acessilia_sdk.toolbox.clients.math import RECOGNIZE_V2_VERSION, recognition_payload
from acessilia_sdk.toolbox.errors import ToolboxContractViolation
from acessilia_sdk.toolbox.reference import ArtifactReference
from acessilia_sdk.toolbox.results import LatexResult, read_result


class ObservationContractError(ValueError):
    """Wrong identity, reader, shape or contradictory operational evidence."""


class ObservationBindingMismatch(ValueError):
    """The supplied observation is not bound to the expected authorized work."""


def _validate_result(observation: CorrelatedObservation) -> None:
    outcome = observation.outcome
    if not isinstance(outcome, ResultOutcome):
        return
    call = observation.call
    # ``@1`` and ``@2`` are both bindable: a journal written before the
    # migration keeps its ``artifact/latex@1`` payload, one written after it
    # carries the published ``artifact/math-recognition-result@2`` document, and
    # each is read by its own reader (#1131).
    if call.capability_id != "math.recognize" or call.capability_version not in (
        1,
        RECOGNIZE_V2_VERSION,
    ):
        raise ObservationContractError("the selected result reader does not bind this capability version")
    if outcome.payload is not None:
        if call.capability_version == 1:
            read_result(outcome.payload, LatexResult)
        else:
            recognition_payload(outcome.payload)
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
        observation = CorrelatedObservation.model_validate(payload)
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
    if not isinstance(recorded.outcome, ResultOutcome) or not isinstance(delivered.outcome, ResultOutcome):
        raise ObservationContractError("result comparison requires two result outcomes")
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
