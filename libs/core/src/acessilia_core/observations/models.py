"""Core-owned correlated observations; no persistence or logical acceptance."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

OBSERVATION_SCHEMA_ID = "urn:a11y-devs:schema:correlated-observation:1.0.0"
OBSERVATION_SCHEMA_VERSION = "1.0.0"
LATEX_SCHEMA_ID = "urn:a11y-devs:schema:latex:1.0.0"
LATEX_VALIDATOR_ID = "acessilia_sdk.toolbox.results.LatexResult"
NonEmpty = Annotated[str, Field(min_length=1, pattern=r"\S")]
JsonObject = dict[str, JsonValue]


class ObservationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class CallBinding(ObservationModel):
    """Immutable call context supplied by the Core, not inferred from a URL."""

    call_id: NonEmpty
    target_id: NonEmpty
    manifest_id: NonEmpty
    manifest_revision: int = Field(ge=1)
    context_fingerprint: NonEmpty
    input_fingerprint: NonEmpty
    capability_id: NonEmpty
    capability_version: int = Field(ge=1)
    request_fingerprint: NonEmpty


class OperationBinding(ObservationModel):
    """Original journal binding; attempt_id is HTTP diagnostics only."""

    operation_id: NonEmpty
    authority_id: NonEmpty
    profile: Literal["operations.v1-candidate"] | None = None
    attempt_id: NonEmpty | None = None


class OutcomeEvidence(ObservationModel):
    """Only signals actually observed; absence never becomes confirmation."""

    state: Literal["queued", "running", "reconciling", "finished", "failed", "cancelled"] | None = None
    terminal: bool | None = None
    physical_execution: Literal["idle", "active", "possibly_active", "drained"] | None = None
    observed_authority_id: NonEmpty | None = None

    @model_validator(mode="after")
    def consistent_terminal_signal(self) -> OutcomeEvidence:
        if self.state is not None and self.terminal is not None:
            if self.terminal != (self.state in {"finished", "failed", "cancelled"}):
                raise ValueError("state and terminal contradict each other")
        return self


class PayloadContract(ObservationModel):
    """Explicit first-slice contract and derived reader selection."""

    identity: Literal["urn:a11y-devs:schema:latex:1.0.0"]
    version: Literal["1.0.0"]
    validator_id: Literal["acessilia_sdk.toolbox.results.LatexResult"]
    validator_version: Literal[1]

    @field_validator("validator_version", mode="before")
    @classmethod
    def integer_validator_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("validator_version must be an integer, not a boolean or float")
        return value


class BaseOutcome(ObservationModel):
    code: NonEmpty | None = None
    evidence: OutcomeEvidence | None = None
    provenance: JsonObject | None = None


class ResultOutcome(BaseOutcome):
    kind: Literal["result"]
    contract: PayloadContract
    payload: JsonObject | None = None
    reference: JsonObject | None = None
    digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")] | None = None

    @model_validator(mode="after")
    def available_result(self) -> ResultOutcome:
        if self.payload is None and self.reference is None:
            raise ValueError("a result requires an available payload or reference")
        if self.digest is not None and self.reference is None:
            raise ValueError("digest describes a supplied artifact reference, not invented payload bytes")
        if self.evidence is not None:
            if self.evidence.terminal is False or self.evidence.state not in {None, "finished"}:
                raise ValueError("a result contradicts the observed operational state")
        return self


class FailureOutcome(BaseOutcome):
    kind: Literal["failure"]

    @model_validator(mode="after")
    def consistent_failure(self) -> FailureOutcome:
        if self.evidence is not None:
            if self.evidence.terminal is False or self.evidence.state not in {None, "failed"}:
                raise ValueError("a failure contradicts the observed operational state")
        return self


class CancelledOutcome(BaseOutcome):
    kind: Literal["cancelled"]

    @model_validator(mode="after")
    def consistent_cancellation(self) -> CancelledOutcome:
        if self.evidence is not None:
            if self.evidence.terminal is False or self.evidence.state not in {None, "cancelled"}:
                raise ValueError("cancellation acknowledgement is not terminal cancellation")
        return self


class InconclusiveOutcome(BaseOutcome):
    """Pending, transport uncertainty, expiry and unavailable result stay explicit."""

    kind: Literal["inconclusive"]


Outcome = Annotated[
    ResultOutcome | FailureOutcome | CancelledOutcome | InconclusiveOutcome,
    Field(discriminator="kind"),
]


class PlanBinding(ObservationModel):
    """Authorization context, never a logical consumption key."""

    plan_id: NonEmpty
    step_index: int = Field(ge=0)


class CorrelatedObservation(ObservationModel):
    schema_ref: Literal["urn:a11y-devs:schema:correlated-observation:1.0.0"] = Field(alias="$schema")
    schema_version: Literal["1.0.0"]
    task_id: NonEmpty
    call: CallBinding
    operation: OperationBinding
    outcome: Outcome
    plan_binding: PlanBinding | None = None

    @model_validator(mode="after")
    def consistent_authority_echo(self) -> CorrelatedObservation:
        evidence = self.outcome.evidence
        if evidence is not None and evidence.observed_authority_id is not None:
            if evidence.observed_authority_id != self.operation.authority_id:
                raise ValueError("observed authority differs from the original journal binding")
        return self

    @model_validator(mode="after")
    def consistent_known_code(self) -> CorrelatedObservation:
        required_kind = {
            "operation_wait_timeout": "inconclusive",
            "operation_result_expired": "inconclusive",
            "operation_outcome_uncertain": "inconclusive",
            "operation_not_found": "inconclusive",
            "operation_cancelled": "cancelled",
        }.get(self.outcome.code or "")
        if required_kind is not None and self.outcome.kind != required_kind:
            raise ValueError("outcome kind contradicts the published operational code")
        return self

    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False,
        json_schema_extra={
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": OBSERVATION_SCHEMA_ID,
            "description": "Core correlated observation boundary; use the full reader for payload and binding validation. No logical effect is applied.",
        },
    )
