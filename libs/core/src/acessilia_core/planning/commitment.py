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

The choices follow what the maintainer ratified on 2026-12-14 (#1068), with
the implementation authorized on 2026-12-23:

- S1, option A: one unit per target and effect
  (:mod:`~acessilia_core.planning.commitment_unit`). Job UUID, method, plan,
  step, operation, attempt and result digest are evidence, not discriminators.
- S2, option A: one fixed recovery window, and an explicit ``expired`` after it
  (:mod:`~acessilia_core.planning.commitment_lineage`).
- S3: an immutable profile identifier and version; anything else is refused.

Restore (S4) and artifact bytes (S5) are outside this module.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import Field, JsonValue

from acessilia_core.hashing import json_sha256
from acessilia_core.observations import (
    CallBinding,
    CorrelatedObservation,
    DeliveredResult,
)
from acessilia_core.planning.commitment_lineage import (
    PILOT_PROFILE,
    PILOT_PROFILE_VERSION,
    CommitmentExpired,
    CommitmentOriginError,
    CommitmentProfileError,
    CommitmentStoreUnavailable,
    FrozenModel,
    InheritedLineage,
    LineageOrigin,
    LineageState,
    NewSubmission,
    NonEmpty,
    admission_problem,
)
from acessilia_core.planning.commitment_unit import (
    UNIT_KEY_VERSION,
    CapabilityRef,
    ConsumptionUnit,
    DeliveryEvidence,
    TargetState,
    outcome_sha256,
)

JsonObject = dict[str, JsonValue]

ResultKind = Literal[
    "accepted", "replay", "conflict", "rejected", "suspended", "expired", "not_committed"
]
RejectReason = Literal[
    "scope",
    "not_a_result",
    "binding_mismatch",
    "binding_collision",
    "unauthorized",
    "stale_observation",
    "stale_target",
    "result_undeclared",
    "revision_conflict",
    "window_undeclared",
    "window_exceeded",
    "profile",
]


class PlanAuthorization(FrozenModel):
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
    An observation whose binding differs is stale. ``targets`` maps each target
    to its slot and generation, read from the authoritative state and never
    copied from the unit: a unit that claims others is refused. A replay is
    never checked against this context.

    ``work_seconds`` is the declared time the work that depends on this
    consumption still needs. A new consumption without it, or that does not
    fit in what is left of the recovery window, is refused (S2).
    """

    task_id: str
    revision: int
    plan: PlanAuthorization | None
    calls: Mapping[str, CallBinding]
    targets: Mapping[str, TargetState]
    work_seconds: float | None = None


@dataclass(frozen=True)
class ConsumptionRequest:
    """One delivered observation, proposed as one authorized consumption.

    The observation must come from the delivery boundary
    (``operation_delivery.deliver_correlated_observation``), which checks it
    against the original journal correlation. ``result``, ``effect`` and
    ``progress`` are what the effect contract derives for this unit.

    ``result`` is everything the contract holds material in the outcome, in a
    form that every method shares. It includes what the effect does not show,
    and leaves out what may differ between methods. It cannot be empty.
    ``effect`` never names the target by the job's own ID, which a copy may
    change.
    """

    consumption_id: str
    unit: ConsumptionUnit
    observation: CorrelatedObservation
    result: JsonObject
    effect: JsonObject
    progress: JsonObject


@dataclass(frozen=True)
class CommittedConsumption:
    """A committed decision with its effect and progress, as the store holds it."""

    consumption_id: str
    semantic_key: str
    evidence: DeliveryEvidence
    decision: JsonObject
    effect: JsonObject
    progress: JsonObject
    committed_revision: int


@dataclass(frozen=True)
class CommitmentLookup:
    """Proven absence, unknown state and an expired lineage stay distinct."""

    status: Literal["found", "absent", "unknown", "expired"]
    record: CommittedConsumption | None = None
    error: str | None = None


#: The two unique names of a committed record inside its lineage.
LookupKey = Literal["consumption_id", "semantic_key"]
CommitOutcome = Literal["committed", "duplicate", "revision_conflict", "expired"]


class LogicalCommitments(Protocol):
    """The application port for the pilot aggregate (ADR-0041 §2).

    The aggregate, its revision and its uniqueness belong to the lineage. A
    job only points at one, so an original and its copy share one guard.

    ``commit`` must, in ONE transaction: check that the lineage is of a
    supported profile, is inside its recovery window and has
    ``expected_revision``; refuse a second record with the same consumption ID
    or semantic key; store the decision, effect and progress; and advance the
    revision by one. It returns ``duplicate``, ``revision_conflict`` or
    ``expired`` without writing anything. It raises
    :class:`CommitmentStoreUnavailable` when the outcome is unknown, including
    a commit whose acknowledgement was lost. Committed records are immutable;
    only the expiry collection deletes them.
    """

    def lineage(self, task_id: str) -> LineageState:
        """The job's lineage, expired or not; raises when unknown or not enrolled."""

    def find(self, lineage_id: str, by: LookupKey, value: str) -> CommitmentLookup:
        """The committed record with this consumption ID, or of this unit."""

    def plan_basis(self, lineage_id: str, plan_id: str) -> int | None:
        """The basis revision this plan's decisions recorded, ``None`` when it took none;
        raises when unknown."""

    def commit(self, lineage_id: str, record: CommittedConsumption, *, expected_revision: int) -> CommitOutcome:
        """Commit decision, effect and progress atomically, or write nothing."""

    def record_conflict(
        self, lineage_id: str, consumption_id: str, semantic_key: str, evidence: JsonObject
    ) -> bool:
        """Keep the evidence of a conflicting delivery; ``False`` if the lineage expired."""


@dataclass(frozen=True)
class JobCommitments:
    """An enrolled job's own view of the store (``RunPorts.logical_commitments``)."""

    task_id: str
    store: LogicalCommitments


@dataclass(frozen=True)
class ConsumptionResult:
    """What the Core decided about one delivery.

    Only ``accepted`` applied an effect. ``replay`` returns the recorded
    decision unchanged. ``conflict``, ``rejected`` and ``not_committed``
    changed no state. ``suspended`` means the outcome is unknown: no
    acceptance, dependent work or new plan until it is reconciled. ``expired``
    is terminal: the recovery window is over, so the store no longer answers
    for this unit and never applies it again.
    """

    kind: ResultKind
    decision: JsonObject | None = None
    reason: RejectReason | str | None = None
    revision: int | None = None

    @property
    def applied_effect(self) -> bool:
        return self.kind == "accepted"


_EXPIRED = ConsumptionResult("expired", reason="recovery_window_expired")


def _evidence(request: ConsumptionRequest) -> DeliveryEvidence:
    operation, call = request.observation.operation, request.observation.call
    return DeliveryEvidence(
        operation_id=operation.operation_id,
        authority_id=operation.authority_id,
        capability_id=call.capability_id,
        capability_version=call.capability_version,
        input_fingerprint=call.input_fingerprint,
        context_fingerprint=call.context_fingerprint,
        request_fingerprint=call.request_fingerprint,
        outcome_sha256=outcome_sha256(request.observation),
        result_sha256=json_sha256(request.result),
        effect_sha256=json_sha256(request.effect),
    )


def _envelope_problem(request: ConsumptionRequest) -> RejectReason | None:
    """Step 1, before the store is read: the envelope belongs to this unit."""
    if not request.consumption_id.strip():
        return "binding_mismatch"
    if not isinstance(request.observation.outcome, DeliveredResult):
        # Failure, cancellation and inconclusive outcomes grant no effect.
        return "not_a_result"
    if not request.unit.accepts_call(request.observation.call):
        return "binding_mismatch"
    if not request.result:
        return "result_undeclared"
    return None


def _resolve_lineage(
    store: LogicalCommitments, request: ConsumptionRequest
) -> LineageState | ConsumptionResult:
    """Step 1, on the store: the delivering job's own lineage, scope and window."""
    try:
        state = store.lineage(request.observation.task_id)
    except CommitmentProfileError:
        return ConsumptionResult("rejected", reason="profile")
    except CommitmentStoreUnavailable:
        return ConsumptionResult("suspended", reason="lookup_unknown")
    if (request.unit.lineage_id, request.unit.access_scope) != (state.lineage_id, state.access_scope):
        return ConsumptionResult("rejected", reason="scope")
    return _EXPIRED if state.expired else state


def _from_record(
    store: LogicalCommitments, request: ConsumptionRequest, record: CommittedConsumption
) -> ConsumptionResult:
    """Step 2/3: replay an equivalent decision or preserve it against a conflict."""
    evidence, semantic_key = _evidence(request), request.unit.semantic_key()
    if record.semantic_key != semantic_key:
        # The same opaque ID already names another unit.
        return ConsumptionResult("rejected", reason="binding_collision", revision=record.committed_revision)
    if evidence.equivalent_to(record.evidence):
        return ConsumptionResult("replay", decision=record.decision, revision=record.committed_revision)
    reason = "conflicting_evidence"
    try:
        recorded = store.record_conflict(
            request.unit.lineage_id,
            request.consumption_id,
            semantic_key,
            {
                "task_id": request.observation.task_id,
                "recorded": record.evidence.model_dump(mode="json"),
                "delivered": evidence.model_dump(mode="json"),
            },
        )
        if not recorded:
            return _EXPIRED
    except CommitmentProfileError:
        return ConsumptionResult("rejected", reason="profile")
    except CommitmentStoreUnavailable:
        # Still a conflict: nothing is applied; only its evidence is missing.
        reason = "conflicting_evidence_unrecorded"
    return ConsumptionResult("conflict", decision=record.decision, reason=reason, revision=record.committed_revision)


def _recorded_decision(store: LogicalCommitments, request: ConsumptionRequest) -> ConsumptionResult | None:
    """The recorded outcome of this consumption, or ``None`` on proven absence."""
    lineage_id = request.unit.lineage_id
    try:
        by_id = store.find(lineage_id, "consumption_id", request.consumption_id)
        by_unit = store.find(lineage_id, "semantic_key", request.unit.semantic_key())
    except CommitmentProfileError:
        return ConsumptionResult("rejected", reason="profile")
    except CommitmentStoreUnavailable:
        return ConsumptionResult("suspended", reason="lookup_unknown")
    statuses = {by_id.status, by_unit.status}
    if "expired" in statuses:
        return _EXPIRED
    if "unknown" in statuses:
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
    target = context.targets.get(request.unit.target_id)
    if current is None or target is None:
        return "unauthorized"
    if (request.unit.target_slot, request.unit.target_generation) != (target.slot, target.generation):
        # The target did not change as the unit claims, or changed since.
        return "stale_target"
    if request.observation.call != current:
        # Produced under another manifest revision, input or context.
        return "stale_observation"
    return None


def _decision_for(request: ConsumptionRequest, context: CurrentContext) -> CommittedConsumption:
    evidence, unit = _evidence(request), request.unit
    observation = request.observation
    plan = context.plan
    if plan is None:  # _new_consumption_problem refuses this first
        raise ValueError("a new consumption requires an authorizing plan")
    observed_plan = observation.plan_binding
    decision: JsonObject = {
        "kind": "accepted",
        "profile": PILOT_PROFILE,
        "profile_version": PILOT_PROFILE_VERSION,
        "consumption_id": request.consumption_id,
        "semantic_key": unit.semantic_key(),
        "unit": {**unit.model_dump(mode="json", exclude={"satisfied_by"})},
        "task_id": observation.task_id,
        "call": observation.call.model_dump(mode="json"),
        **evidence.model_dump(mode="json"),
        "plan_id": plan.plan_id,
        "step_index": plan.step_index,
        "plan_basis_revision": plan.basis_revision,
        "observed_plan": observed_plan.model_dump(mode="json") if observed_plan else None,
        "expected_revision": context.revision,
        "committed_revision": context.revision + 1,
    }
    return CommittedConsumption(
        consumption_id=request.consumption_id,
        semantic_key=unit.semantic_key(),
        evidence=evidence,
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

    1. Scope: the observation is a result produced for this unit, the context
       is of the same job, and the unit is of that job's own lineage and
       access scope. After the recovery window the answer is ``expired``.
    2. Lookup: an identical committed replay returns its recorded decision,
       even after the revision advanced; a fresh ID for the same unit and
       equivalent evidence resolves to the same decision.
    3. Conflict: different evidence for a recorded unit is recorded and
       reported; the committed decision and effect stay.
    4. New consumption: the declared work must fit in the window, the current
       plan must authorize the unit, the unit's slot and generation must be the
       target's current ones and the observation must match the current call
       binding, otherwise it is stale. The store commits decision, effect
       and progress against ``context.revision``. A competing commit of the
       same unit resolves to its decision. An unknown outcome suspends.
    """
    problem = _envelope_problem(request)
    if problem is None and context.task_id != request.observation.task_id:
        problem = "scope"
    if problem is not None:
        return ConsumptionResult("rejected", reason=problem)
    state = _resolve_lineage(store, request)
    if isinstance(state, ConsumptionResult):
        return state
    recorded = _recorded_decision(store, request)
    if recorded is not None:
        return recorded
    window = admission_problem(state, context.work_seconds)
    problem = window if window != "expired" else None  # answered above
    problem = problem or _new_consumption_problem(request, context)
    if problem is not None:
        return ConsumptionResult("rejected", reason=problem, revision=context.revision)
    record = _decision_for(request, context)
    try:
        outcome = store.commit(request.unit.lineage_id, record, expected_revision=context.revision)
    except CommitmentProfileError:
        return ConsumptionResult("rejected", reason="profile")
    except CommitmentStoreUnavailable:
        # Lost acknowledgement or storage failure: reconcile the same identity.
        return ConsumptionResult("suspended", reason="commit_unknown")
    if outcome == "expired":
        return _EXPIRED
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
    suspended. Past the window: ``expired``, which proves nothing about a past
    commitment. This never allocates an identity or submits remote work.
    """
    problem = _envelope_problem(request)
    if problem is not None:
        return ConsumptionResult("rejected", reason=problem)
    state = _resolve_lineage(store, request)
    if isinstance(state, ConsumptionResult):
        return state
    recorded = _recorded_decision(store, request)
    if recorded is None:
        return ConsumptionResult("not_committed", reason="absent")
    return recorded


class CommitmentRefused(RuntimeError):
    """A pilot job cannot take this decision, for a definite reason. The step
    fails without another method or plan, and nothing uncommitted replaces it."""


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
    nothing, so no plan is generated. An unknown outcome suspends. An expired
    lineage terminates: it can accept nothing more.
    """
    if not isinstance(replans, int) or not isinstance(max_replans, int) or replans < 0 or max_replans < 0:
        raise ValueError("replans and max_replans must be nonnegative integers")
    if result.kind == "suspended":
        return Continuation("suspend", result.reason or "unknown")
    if result.kind == "expired":
        return Continuation("terminate", result.reason or "expired")
    if result.kind != "accepted":
        return Continuation("no_plan", str(result.reason or result.kind))
    if not state_changed:
        return Continuation("continue", "effect_without_state_change", release_dependents=True)
    if replans >= max_replans:
        return Continuation("terminate", "replan_budget_exhausted", release_dependents=True)
    return Continuation("replan", "state_changed", release_dependents=True)


__all__ = [
    "PILOT_PROFILE",
    "PILOT_PROFILE_VERSION",
    "UNIT_KEY_VERSION",
    "CapabilityRef",
    "CommitmentExpired",
    "CommitmentLookup",
    "CommitmentOriginError",
    "CommitmentProfileError",
    "CommitmentRefused",
    "CommitmentStoreUnavailable",
    "CommittedConsumption",
    "ConsumptionRequest",
    "ConsumptionResult",
    "ConsumptionUnit",
    "Continuation",
    "CurrentContext",
    "DeliveryEvidence",
    "InheritedLineage",
    "JobCommitments",
    "LineageOrigin",
    "LineageState",
    "LogicalCommitments",
    "LookupKey",
    "NewSubmission",
    "PlanAuthorization",
    "TargetState",
    "admission_problem",
    "consume_observation",
    "decide_continuation",
    "outcome_sha256",
    "reconcile",
]
