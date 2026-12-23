"""Deliver owner-validated observations through the existing journal binding.

This boundary returns data to the Core. It neither submits remote work nor
accepts a logical effect, compares commitment records or checks the current
manifest revision. The observation package owns envelope/payload validation.
"""

from __future__ import annotations

from collections.abc import Mapping

from acessilia_core.observations import (
    OBSERVATION_SCHEMA_ID,
    OBSERVATION_SCHEMA_VERSION,
    RECOGNITION_OBSERVATION_SCHEMA_ID,
    RECOGNITION_OBSERVATION_SCHEMA_VERSION,
    CallBinding,
    CorrelatedObservation,
    ObservationBindingMismatch,
    PlanBinding,
    read_correlated_observation,
)
from acessilia_core.ports import (
    CallOperationSlot,
    RetainedOperationOutcome as RetainedOperationOutcome,
)
from acessilia_core.remote_call_correlation import (
    CorrelatedOperations,
    call_request_fingerprint,
    call_target_slot,
)
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_CAPABILITY,
    RECOGNIZE_V2_VERSION,
)


class CallCorrelationUnavailable(RuntimeError):
    """A retained correlation cannot be established; this grants no new work."""


def operation_call_binding(call: CallBinding) -> tuple[CallOperationSlot, str]:
    """Adapt the #632-owned call binding to the existing operational journal."""
    return call_target_slot(call.call_id, call.target_id), call_request_fingerprint(
        capability=f"{call.capability_id}@{call.capability_version}",
        request_fingerprint=call.request_fingerprint,
        input_fingerprint=call.input_fingerprint,
        context_fingerprint=call.context_fingerprint,
        manifest_id=call.manifest_id,
        manifest_revision=call.manifest_revision,
        target_id=call.target_id,
    )


def _envelope_version(call: CallBinding) -> tuple[str, str]:
    """The envelope a call is observed in, whatever its outcome."""
    if (call.capability_id, call.capability_version) == (RECOGNIZE_CAPABILITY, RECOGNIZE_V2_VERSION):
        return RECOGNITION_OBSERVATION_SCHEMA_ID, RECOGNITION_OBSERVATION_SCHEMA_VERSION
    return OBSERVATION_SCHEMA_ID, OBSERVATION_SCHEMA_VERSION


def deliver_operation_outcome(
    operations: CorrelatedOperations,
    call: CallBinding,
    outcome: Mapping[str, object],
    *,
    attempt_id: str | None = None,
    plan_binding: PlanBinding | None = None,
) -> CorrelatedObservation:
    """Wrap observed SDK outcome data with the original journal correlation.

    The producer supplies only fields it actually observed, including the
    explicit payload contract/reader and any provenance/reference. No digest,
    provider, physical evidence or contract profile is inferred here. The
    owner reader validates the resulting typed outcome before Core delivery.
    """
    slot, _ = operation_call_binding(call)
    lookup = operations.lookup_call(slot)
    record = lookup.record
    if lookup.status != "found" or record is None or not record.authority:
        raise CallCorrelationUnavailable("outcome has no recoverable original journal correlation")
    operation: dict[str, object] = {
        "operation_id": record.operation_id, "authority_id": record.authority,
    }
    if attempt_id is not None:
        operation["attempt_id"] = attempt_id
    schema_id, schema_version = _envelope_version(call)
    envelope: dict[str, object] = {
        "$schema": schema_id,
        "schema_version": schema_version,
        "task_id": operations.job_id,
        "call": call.model_dump(mode="json"),
        "operation": operation,
        "outcome": dict(outcome),
    }
    if plan_binding is not None:
        envelope["plan_binding"] = plan_binding.model_dump(mode="json")
    # Re-read the journal at the delivery boundary: deletion/substitution
    # between building and delivering cannot silently authorize another call.
    return deliver_correlated_observation(operations, envelope)


def deliver_correlated_observation(
    operations: CorrelatedOperations,
    payload: object,
) -> CorrelatedObservation:
    """Read, correlate and return an observation without applying an effect.

    The caller still owns authentication and authorization. This function
    requires the original verified journal correlation, never fabricates one,
    and never derives permission to submit from absent/unknown/expired state.
    Historical delivery uses its original call binding: #640 must consult an
    authorized committed decision before validating NEW consumption against
    current context. No current-revision check is introduced here.
    """
    observation = read_correlated_observation(payload)
    if observation.task_id != operations.job_id:
        raise ObservationBindingMismatch("observation is outside this job's scope")
    slot, fingerprint = operation_call_binding(observation.call)
    lookup = operations.lookup_call(slot)
    record = lookup.record
    if lookup.status != "found" or record is None:
        raise CallCorrelationUnavailable("observation has no recoverable journal correlation")
    if not record.verify_authority or not record.authority or record.authority.casefold() == "unknown":
        raise CallCorrelationUnavailable("observation has no verified original authority binding")
    if (
        observation.operation.operation_id != record.operation_id
        or observation.operation.authority_id != record.authority
        or record.request_fingerprint != fingerprint
        or record.capability != f"{observation.call.capability_id}@{observation.call.capability_version}"
    ):
        raise ObservationBindingMismatch("observation differs from its original operational correlation")
    return observation
