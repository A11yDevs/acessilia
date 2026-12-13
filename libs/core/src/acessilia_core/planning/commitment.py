"""Logical consumption identity and durable commitment for PL-02 (#640).

The Core owns the policy; the application owns the storage (ADR-0016). This
module imports no SQLite, backend or environment configuration. The hosting
application implements :class:`LogicalCommitments` on its persistence and
commits each decision, its effect and its progress in one transaction, as
ADR-0041 requires. ``backend/services/logical_commitment.py`` is the pilot
adapter on ``history.db``.

Four identities stay separate (PL-02):

- the remote operation and its command: ``observation.operation`` and the
  sealed ``observation.call``, owned by the operational journal;
- the result: ``observation.outcome``, owned by the operational authority;
- the logical consumption: :class:`ConsumptionUnit`, the authorized update of
  one effect slot on one target generation. ``consumption_id`` is its opaque
  name. Its :meth:`ConsumptionUnit.semantic_key` is the uniqueness guard;
- the plan and step: :class:`PlanAuthorization`, recorded as context. It
  never names a consumption, so replacing a plan cannot create a new one.

:func:`consume_observation` applies the PL-02 acceptance order. It checks
scope first. It then looks up the recorded decision, and an identical replay
returns that decision before any check of the current context. A conflict
leaves the committed effect in place. A new consumption commits only against
the expected logical revision. Storage uncertainty suspends acceptance; it
never grants a new effect, a new identity or a replan.

Semantic choices this pilot makes, pending S1–S5 ratification (Decision 1,
2026-12-12): one unit per target and effect (S1 option A). The equivalence
discriminator is the scope, effect kind, target, effect contract and
input/context fingerprints. Plan, step, operation, HTTP attempt and result
digest are evidence, not discriminators. A fresh ID for the same unit with
equivalent evidence resolves to the recorded decision; with different
evidence it is a conflict. Retention (S2), restore (S4) and artifact bytes
(S5) are outside this module: it stores no bytes and deletes nothing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from acessilia_core.hashing import json_sha256
from acessilia_core.observations import (
    CallBinding,
    CorrelatedObservation,
    ResultOutcome,
)

#: The opt-in adoption/persistence profile of a new job (ADR-0041 §1). It is
#: not a planning domain, an observation contract or a Toolbox profile. A job
#: keeps the profile it was enrolled with; there is no backfill or downgrade.
PILOT_PROFILE = "core640.logical-commitment.pilot@1"

#: Version of the equivalence predicate behind :meth:`ConsumptionUnit.semantic_key`.
UNIT_KEY_VERSION = "unit:v1:"

NonEmpty = Annotated[str, Field(min_length=1, pattern=r"\S")]
JsonObject = dict[str, JsonValue]

ResultKind = Literal["accepted", "replay", "conflict", "rejected", "suspended", "not_committed"]
RejectReason = Literal[
    "scope",
    "not_a_result",
    "binding_mismatch",
    "binding_collision",
    "unauthorized",
    "stale_observation",
    "revision_conflict",
    "profile",
]


class CommitmentStoreUnavailable(RuntimeError):
    """The store could not be read or committed: the state is unknown, not absent."""


class CommitmentProfileError(RuntimeError):
    """The job was not enrolled in this profile, or was enrolled in another one."""


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class ConsumptionUnit(_Frozen):
    """What may be applied once: an authorized effect on one target generation.

    ``task_id`` is the authorized scope (the job's lineage). ``effect_kind``
    and ``target_id`` locate the effect. ``capability_id`` and
    ``capability_version`` name the effect contract. The fingerprints are the
    relevant input and context that the contract declares. ``obligation_id``
    is context: two obligations that would apply the same update to the same
    place are the same unit, so it is not part of the key.
    """

    task_id: NonEmpty
    effect_kind: NonEmpty
    target_id: NonEmpty
    capability_id: NonEmpty
    capability_version: int = Field(ge=1)
    input_fingerprint: NonEmpty
    context_fingerprint: NonEmpty
    obligation_id: NonEmpty | None = None

    def semantic_key(self) -> str:
        """The transactional uniqueness guard; never a plan, operation or digest."""
        return UNIT_KEY_VERSION + json_sha256(self.model_dump(mode="json", exclude={"obligation_id"}))

    def matches_call(self, call: CallBinding) -> bool:
        """Whether the sealed call binding produced input for this unit."""
        return (
            call.target_id == self.target_id
            and call.capability_id == self.capability_id
            and call.capability_version == self.capability_version
            and call.input_fingerprint == self.input_fingerprint
            and call.context_fingerprint == self.context_fingerprint
        )


class PlanAuthorization(_Frozen):
    """The valid plan step that authorizes new consumptions, and its state basis.

    ``basis_revision`` is the logical revision the plan was generated from.
    It binds the plan to the symbolic state it saw, in the recorded decision.
    It is context and evidence only: a replacement plan does not rename a
    consumption, and an advanced revision does not invalidate a valid plan.
    """

    plan_id: NonEmpty
    step_index: int = Field(ge=0)
    basis_revision: int = Field(ge=0)
    units: frozenset[str]


@dataclass(frozen=True)
class CurrentContext:
    """The current state a NEW consumption is validated against.

    ``revision`` is the logical revision read from the store; the commit is
    conditional on it. ``calls`` maps each target to its current call binding.
    An observation whose binding differs is stale. A replay is never checked
    against this context.
    """

    task_id: str
    revision: int
    plan: PlanAuthorization | None
    calls: Mapping[str, CallBinding]


@dataclass(frozen=True)
class ConsumptionRequest:
    """One delivered observation, proposed as one authorized consumption.

    The observation must come from the delivery boundary
    (``operation_delivery.deliver_correlated_observation``), which checks it
    against the original journal correlation. ``effect`` and ``progress`` are
    what the effect contract derives from the result for this unit.
    """

    consumption_id: str
    unit: ConsumptionUnit
    observation: CorrelatedObservation
    effect: JsonObject
    progress: JsonObject


@dataclass(frozen=True)
class CommittedConsumption:
    """A committed decision with its effect and progress, as the store holds it."""

    consumption_id: str
    semantic_key: str
    operation_id: str
    authority_id: str
    outcome_sha256: str
    effect_sha256: str
    decision: JsonObject
    effect: JsonObject
    progress: JsonObject
    committed_revision: int


@dataclass(frozen=True)
class CommitmentLookup:
    """Proven absence and unknown state stay distinct, as in the journal."""

    status: Literal["found", "absent", "unknown"]
    record: CommittedConsumption | None = None
    error: str | None = None


CommitOutcome = Literal["committed", "duplicate", "revision_conflict"]


class LogicalCommitments(Protocol):
    """The application port for the pilot aggregate (ADR-0041 §2).

    ``commit`` must, in ONE transaction: check that the job is enrolled in
    ``profile`` and that its logical revision equals ``expected_revision``;
    refuse a second record with the same consumption ID or semantic key;
    store the decision, effect and progress; and advance the revision by one.
    It returns ``duplicate`` or ``revision_conflict`` without writing anything.
    It raises :class:`CommitmentStoreUnavailable` when the outcome is unknown,
    including a commit whose acknowledgement was lost. Committed records are
    immutable.
    """

    def revision(self, task_id: str) -> int:
        """The job's current logical revision; raises when unknown or not enrolled."""

    def find_by_id(self, task_id: str, consumption_id: str) -> CommitmentLookup:
        """The committed record named by ``consumption_id``."""

    def find_by_unit(self, task_id: str, semantic_key: str) -> CommitmentLookup:
        """The committed record of the unit with ``semantic_key``."""

    def commit(self, task_id: str, record: CommittedConsumption, *, expected_revision: int) -> CommitOutcome:
        """Commit decision, effect and progress atomically, or write nothing."""

    def record_conflict(self, task_id: str, consumption_id: str, semantic_key: str, evidence: JsonObject) -> None:
        """Keep the evidence of a conflicting delivery; never touch the committed record."""


@dataclass(frozen=True)
class ConsumptionResult:
    """What the Core decided about one delivery.

    Only ``accepted`` applied an effect. ``replay`` returns the recorded
    decision unchanged. ``conflict``, ``rejected`` and ``not_committed``
    changed no state. ``suspended`` means the outcome is unknown: no
    acceptance, dependent work or new plan until it is reconciled.
    """

    kind: ResultKind
    decision: JsonObject | None = None
    reason: RejectReason | str | None = None
    revision: int | None = None

    @property
    def applied_effect(self) -> bool:
        return self.kind == "accepted"


def outcome_sha256(observation: CorrelatedObservation) -> str:
    """Digest of the delivered result, without volatile operational diagnostics."""
    return json_sha256(observation.outcome.model_dump(mode="json", exclude={"evidence"}))


def _evidence(request: ConsumptionRequest) -> dict[str, str]:
    operation = request.observation.operation
    return {
        "semantic_key": request.unit.semantic_key(),
        "operation_id": operation.operation_id,
        "authority_id": operation.authority_id,
        "outcome_sha256": outcome_sha256(request.observation),
        "effect_sha256": json_sha256(request.effect),
    }


def _recorded_evidence(record: CommittedConsumption) -> dict[str, str]:
    return {
        "semantic_key": record.semantic_key,
        "operation_id": record.operation_id,
        "authority_id": record.authority_id,
        "outcome_sha256": record.outcome_sha256,
        "effect_sha256": record.effect_sha256,
    }


def _scope_problem(request: ConsumptionRequest, context: CurrentContext) -> RejectReason | None:
    """Step 1: envelope, scope and decision access, before any lookup."""
    observation = request.observation
    if not request.consumption_id.strip():
        return "binding_mismatch"
    if not (request.unit.task_id == observation.task_id == context.task_id):
        return "scope"
    if not isinstance(observation.outcome, ResultOutcome):
        # Failure, cancellation and inconclusive outcomes grant no effect.
        return "not_a_result"
    if not request.unit.matches_call(observation.call):
        return "binding_mismatch"
    return None


def _from_record(
    store: LogicalCommitments, request: ConsumptionRequest, record: CommittedConsumption
) -> ConsumptionResult:
    """Step 2/3: replay an identical decision or preserve it against a conflict."""
    evidence = _evidence(request)
    if record.semantic_key != evidence["semantic_key"]:
        # The same opaque ID already names another unit.
        return ConsumptionResult("rejected", reason="binding_collision", revision=record.committed_revision)
    if _recorded_evidence(record) == evidence:
        return ConsumptionResult("replay", decision=record.decision, revision=record.committed_revision)
    reason = "conflicting_evidence"
    recorded: JsonObject = {**_recorded_evidence(record)}
    delivered: JsonObject = {**evidence}
    try:
        store.record_conflict(
            request.unit.task_id,
            request.consumption_id,
            evidence["semantic_key"],
            {"recorded": recorded, "delivered": delivered},
        )
    except CommitmentStoreUnavailable:
        # Still a conflict: nothing is applied; only its evidence is missing.
        reason = "conflicting_evidence_unrecorded"
    return ConsumptionResult("conflict", decision=record.decision, reason=reason, revision=record.committed_revision)


def _recorded_decision(store: LogicalCommitments, request: ConsumptionRequest) -> ConsumptionResult | None:
    """The recorded outcome of this consumption, or ``None`` on proven absence."""
    task_id = request.unit.task_id
    try:
        by_id = store.find_by_id(task_id, request.consumption_id)
        by_unit = store.find_by_unit(task_id, request.unit.semantic_key())
    except CommitmentStoreUnavailable:
        return ConsumptionResult("suspended", reason="lookup_unknown")
    if by_id.status == "unknown" or by_unit.status == "unknown":
        return ConsumptionResult("suspended", reason="lookup_unknown")
    record = by_id.record or by_unit.record
    if record is None:
        return None
    return _from_record(store, request, record)


def _new_consumption_problem(request: ConsumptionRequest, context: CurrentContext) -> RejectReason | None:
    """Step 4: current authorization, plan, target, input and context."""
    plan = context.plan
    if plan is None or request.unit.semantic_key() not in plan.units:
        return "unauthorized"
    current = context.calls.get(request.unit.target_id)
    if current is None:
        return "unauthorized"
    if request.observation.call != current:
        # Produced under another manifest revision, input or context.
        return "stale_observation"
    return None


def _decision_for(request: ConsumptionRequest, context: CurrentContext) -> CommittedConsumption:
    evidence = _evidence(request)
    plan = context.plan
    if plan is None:  # _new_consumption_problem refuses this first
        raise ValueError("a new consumption requires an authorizing plan")
    observed_plan = request.observation.plan_binding
    decision: JsonObject = {
        "kind": "accepted",
        "profile": PILOT_PROFILE,
        "consumption_id": request.consumption_id,
        **evidence,
        "target_id": request.unit.target_id,
        "effect_kind": request.unit.effect_kind,
        "plan_id": plan.plan_id,
        "step_index": plan.step_index,
        "plan_basis_revision": plan.basis_revision,
        "observed_plan": observed_plan.model_dump(mode="json") if observed_plan else None,
        "expected_revision": context.revision,
        "committed_revision": context.revision + 1,
    }
    return CommittedConsumption(
        consumption_id=request.consumption_id,
        semantic_key=evidence["semantic_key"],
        operation_id=evidence["operation_id"],
        authority_id=evidence["authority_id"],
        outcome_sha256=evidence["outcome_sha256"],
        effect_sha256=evidence["effect_sha256"],
        decision=decision,
        effect=request.effect,
        progress=request.progress,
        committed_revision=context.revision + 1,
    )


def consume_observation(
    store: LogicalCommitments,
    request: ConsumptionRequest,
    context: CurrentContext,
) -> ConsumptionResult:
    """Decide one delivery in the PL-02 acceptance order, committing at most once.

    1. Scope: the unit, the observation and the context name the same job; the
       observation is a result and was produced for this unit.
    2. Lookup: an identical committed replay returns its recorded decision,
       even after the revision advanced; a fresh ID for the same unit and
       equivalent evidence resolves to the same decision.
    3. Conflict: different evidence for a recorded unit is recorded and
       reported; the committed decision and effect stay.
    4. New consumption: the current plan must authorize the unit and the
       observation must match the current call binding, otherwise it is
       stale. The store commits decision, effect and progress against
       ``context.revision``. A competing commit of the same unit resolves to
       its decision. An unknown outcome suspends.
    """
    problem = _scope_problem(request, context)
    if problem is not None:
        return ConsumptionResult("rejected", reason=problem)
    recorded = _recorded_decision(store, request)
    if recorded is not None:
        return recorded
    problem = _new_consumption_problem(request, context)
    if problem is not None:
        return ConsumptionResult("rejected", reason=problem, revision=context.revision)
    record = _decision_for(request, context)
    try:
        outcome = store.commit(request.unit.task_id, record, expected_revision=context.revision)
    except CommitmentProfileError:
        return ConsumptionResult("rejected", reason="profile")
    except CommitmentStoreUnavailable:
        # Lost acknowledgement or storage failure: reconcile the same identity.
        return ConsumptionResult("suspended", reason="commit_unknown")
    if outcome == "duplicate":
        return _recorded_decision(store, request) or ConsumptionResult("suspended", reason="duplicate_unseen")
    if outcome == "revision_conflict":
        return ConsumptionResult("rejected", reason="revision_conflict", revision=context.revision)
    return ConsumptionResult("accepted", decision=record.decision, revision=record.committed_revision)


def reconcile(store: LogicalCommitments, request: ConsumptionRequest) -> ConsumptionResult:
    """Resolve a suspended consumption from the store, without committing anything.

    Found and identical: the commitment happened, return its decision.
    Proven absent: it did not commit (``not_committed``); the caller may decide
    the SAME consumption again with :func:`consume_observation`. Unknown: stay
    suspended. This never allocates an identity or submits remote work.
    """
    recorded = _recorded_decision(store, request)
    if recorded is None:
        return ConsumptionResult("not_committed", reason="absent")
    return recorded


ContinuationKind = Literal["replan", "continue", "no_plan", "terminate", "suspend"]


@dataclass(frozen=True)
class Continuation:
    """What the loop does after a consumption decision.

    ``release_dependents`` is true only after a new accepted effect: a replay
    was already released and nothing else committed anything.
    """

    kind: ContinuationKind
    reason: str
    release_dependents: bool = False


def decide_continuation(
    result: ConsumptionResult,
    *,
    state_changed: bool,
    replans: int,
    max_replans: int,
) -> Continuation:
    """Bounded continuation after a consumption (PL-02, PL-04).

    Only an accepted effect that changed the symbolic state can ask for a new
    plan, and only within ``max_replans``. Past it, the loop terminates
    explicitly. A stale, conflicting, unauthorized or replayed delivery changes
    nothing, so no plan is generated. An unknown outcome suspends.
    """
    if not isinstance(replans, int) or not isinstance(max_replans, int) or replans < 0 or max_replans < 0:
        raise ValueError("replans and max_replans must be nonnegative integers")
    if result.kind == "suspended":
        return Continuation("suspend", result.reason or "unknown")
    if result.kind != "accepted":
        return Continuation("no_plan", str(result.reason or result.kind))
    if not state_changed:
        return Continuation("continue", "effect_without_state_change", release_dependents=True)
    if replans >= max_replans:
        return Continuation("terminate", "replan_budget_exhausted", release_dependents=True)
    return Continuation("replan", "state_changed", release_dependents=True)


__all__ = [
    "PILOT_PROFILE",
    "UNIT_KEY_VERSION",
    "CommitmentLookup",
    "CommitmentProfileError",
    "CommitmentStoreUnavailable",
    "CommittedConsumption",
    "ConsumptionRequest",
    "ConsumptionResult",
    "ConsumptionUnit",
    "Continuation",
    "CurrentContext",
    "LogicalCommitments",
    "PlanAuthorization",
    "consume_observation",
    "decide_continuation",
    "outcome_sha256",
    "reconcile",
]
