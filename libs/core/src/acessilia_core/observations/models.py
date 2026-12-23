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
#: The envelope of ``math.recognize@2``, whose results declare their own contract.
RECOGNITION_OBSERVATION_SCHEMA_ID = "urn:a11y-devs:schema:correlated-observation:1.1.0"
RECOGNITION_OBSERVATION_SCHEMA_VERSION = "1.1.0"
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


class DeclaredContract(ObservationModel):
    """The payload contract and local validator that a result names."""

    identity: str
    version: str
    validator_id: str
    validator_version: int

    @field_validator("validator_version", mode="before")
    @classmethod
    def integer_validator_version(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("validator_version must be an integer, not a boolean or float")
        return value


class PayloadContract(DeclaredContract):
    """Explicit first-slice contract and derived reader selection."""

    identity: Literal["urn:a11y-devs:schema:latex:1.0.0"]
    version: Literal["1.0.0"]
    validator_id: Literal["acessilia_sdk.toolbox.results.LatexResult"]
    validator_version: Literal[1]


class MathRecognitionContract(DeclaredContract):
    """The published ``math-recognition@2`` document and the SDK reader of it."""

    identity: Literal["urn:a11y-devs:schema:math-recognition-result:2.0.0"]
    version: Literal["2.0.0"]
    validator_id: Literal["acessilia_sdk.toolbox.clients.math.recognition_payload"]
    validator_version: Literal[1]


#: What the producer of a ``math.recognize@2`` result declares.
MATH_RECOGNITION_CONTRACT = MathRecognitionContract(
    identity="urn:a11y-devs:schema:math-recognition-result:2.0.0", version="2.0.0",
    validator_id="acessilia_sdk.toolbox.clients.math.recognition_payload", validator_version=1,
)


class BaseOutcome(ObservationModel):
    kind: str
    code: NonEmpty | None = None
    evidence: OutcomeEvidence | None = None
    provenance: JsonObject | None = None

    @model_validator(mode="after")
    def consistent_outcome_state(self) -> BaseOutcome:
        expected = {"result": "finished", "failure": "failed", "cancelled": "cancelled"}.get(self.kind)
        if expected is not None and self.evidence is not None:
            if self.evidence.terminal is False or self.evidence.state not in {None, expected}:
                raise ValueError("outcome contradicts operational evidence; acknowledgement is not terminal")
        return self


class DeliveredResult(BaseOutcome):
    """A result of either envelope version; each version closes its contract."""

    kind: Literal["result"]
    contract: DeclaredContract
    payload: JsonObject | None = None
    reference: JsonObject | None = None
    digest: Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")] | None = None

    @model_validator(mode="after")
    def available_result(self) -> DeliveredResult:
        if self.payload is None and self.reference is None:
            raise ValueError("a result requires an available payload or reference")
        if self.digest is not None and self.reference is None:
            raise ValueError("digest describes a supplied artifact reference, not invented payload bytes")
        return self


class ResultOutcome(DeliveredResult):
    contract: PayloadContract


class RecognitionResultOutcome(DeliveredResult):
    contract: MathRecognitionContract


class FailureOutcome(BaseOutcome):
    kind: Literal["failure"]


class CancelledOutcome(BaseOutcome):
    kind: Literal["cancelled"]


class InconclusiveOutcome(BaseOutcome):
    """Pending, transport uncertainty, expiry and unavailable result stay explicit."""

    kind: Literal["inconclusive"]


Outcome = Annotated[
    ResultOutcome | FailureOutcome | CancelledOutcome | InconclusiveOutcome,
    Field(discriminator="kind"),
]
RecognitionOutcome = Annotated[
    RecognitionResultOutcome | FailureOutcome | CancelledOutcome | InconclusiveOutcome,
    Field(discriminator="kind"),
]


class PlanBinding(ObservationModel):
    """Authorization context, never a logical consumption key."""

    plan_id: NonEmpty
    step_index: int = Field(ge=0)


class CorrelatedObservation(ObservationModel):
    """What every envelope version shares; the reader returns one of the versions."""

    schema_ref: str = Field(alias="$schema")
    schema_version: str
    task_id: NonEmpty
    call: CallBinding
    operation: OperationBinding
    outcome: BaseOutcome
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
            "provider_output_invalid": "failure",
            "provider_timeout": "failure",
        }.get(self.outcome.code or "")
        if required_kind is not None and self.outcome.kind != required_kind:
            raise ValueError("outcome kind contradicts the published operational code")
        return self


_DIALECT = "https://json-schema.org/draft/2020-12/schema"
_DESCRIPTION = (
    "Core correlated observation boundary; use the full reader for payload and binding "
    "validation. No logical effect is applied."
)


class CorrelatedObservationV1_0(CorrelatedObservation):  # noqa: N801 - the envelope version
    """The first envelope: a result is an ``artifact/latex@1`` of ``math.recognize@1``."""

    schema_ref: Literal["urn:a11y-devs:schema:correlated-observation:1.0.0"] = Field(alias="$schema")
    schema_version: Literal["1.0.0"]
    outcome: Outcome

    model_config = ConfigDict(
        title="CorrelatedObservation",
        json_schema_extra={
            "$schema": _DIALECT, "$id": OBSERVATION_SCHEMA_ID, "description": _DESCRIPTION,
        },
    )


class CorrelatedObservationV1_1(CorrelatedObservation):  # noqa: N801 - the envelope version
    """The envelope of ``math.recognize@2`` and of no other capability version."""

    schema_ref: Literal["urn:a11y-devs:schema:correlated-observation:1.1.0"] = Field(alias="$schema")
    schema_version: Literal["1.1.0"]
    outcome: RecognitionOutcome

    @model_validator(mode="after")
    def recognition_call(self) -> CorrelatedObservationV1_1:
        if (self.call.capability_id, self.call.capability_version) != ("math.recognize", 2):
            raise ValueError("this envelope version does not bind this capability version")
        return self

    model_config = ConfigDict(
        title="CorrelatedObservation",
        json_schema_extra={
            "$schema": _DIALECT, "$id": RECOGNITION_OBSERVATION_SCHEMA_ID,
            "description": _DESCRIPTION,
            "allOf": [{"properties": {"call": {"properties": {
                "capability_id": {"const": "math.recognize"},
                "capability_version": {"const": 2},
            }}}}],
        },
    )
