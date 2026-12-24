"""The causal profile's closed loop: plan, execute, observe, replan within bounds (#934 PR 3b).

Each round plans the formula pilot from the manifest as it is now, runs the
plan (``execute_causal_plan``, which checks every step before and after it
runs) and ends the job, or plans again:

- a capability that could not serve (``unavailable``) leaves the catalogue
  snapshot for the rest of the job: its availability changed;
- a capability that failed, or whose effect was not observed, spends one unit
  of its **failure budget**, counted per capability across every formula of
  the job; at ``failure_budget`` it leaves the snapshot too. One formula a
  capability cannot handle may thus stop it for the others: a deliberate,
  coarse granularity whose cost #1010 measures. Without the full route,
  degraded delivery is planned when the policy allows it, as the composition
  and the facts state (ADR-0037); the loop orders nothing;
- a step whose preconditions no longer held called nothing and spends
  nothing; nor does a capability that **declined** a target for a reason
  local to it (a reader's refusal, a lost crop, a drawing), once per
  capability and target: the round it ends is not counted toward
  ``max_replans``. A second decline of the same target keeps its status and
  is charged to the budget like a failure (``StepRecord.charged``); a plan made for an older manifest is planned again; a carried-out
  plan with an open goal (a formula found, a result made stale) is a
  discovery. Each of these replans.

Every replan counts toward ``max_replans``. A capability with no handler in
the registry is not offered at all, as the 2.4 profile leaves out methods
without a handler. A handler that raised is a defect: the loop ends with
``error`` instead of spending the capability's budget. A plan the executor's
validator refuses ends it with ``invalid-plan``. Exceptions of the planner
(a usage or configuration error) propagate.

The report gives each formula a final status from the last observation and
the deliveries the executor confirmed, each tied to the content revision it
delivered:

- ``delivered``: a confirmed full delivery of the current content, whose
  MathML and speech are still observed;
- ``delivered-degraded``: a confirmed degraded delivery of the current
  content, whose LaTeX is still observed;
- ``ready``: MathML and speech are observed, but no delivery of this
  content was confirmed;
- ``pending``: none of the above;
- ``needs-review``: classified ``unresolved``, outside the pilot's goals.

``completed`` means the pilot's goals were delivered; ``needs_review`` lists
the formulas left for human review, so an empty plan never reads as full
accessibility (#1012).

With a checkpoint store, the job decides first how to reuse it
(``causal_checkpoint.decide_resume``: fresh, resumed, migrated, or the
explicit ``incompatible`` policy) and saves its state after every step,
accounted step by step, and every round. A store that raises on ``load``
is not a decision: its error propagates under either policy. Nothing here is
wired into the runtime (#934 PR 3c-3c).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal, Protocol

from acessilia_core.execution.causal_actions import CausalActionRegistry
from acessilia_core.execution.causal_checkpoint import (
    CHECKPOINT_SCHEMA_ID,
    CausalCheckpoint,
    CausalCheckpointStore,
    CausalJobIdentity,
    DeliveryRecord,
    IncompatiblePolicy,
    JobScope,
    LoopOutcome,
    MigrationRecord,
    PendingCall,
    ResumeDecision,
    RoundRecord,
    StepRecord,
    causal_job_identity,
    decide_resume,
)
from acessilia_core.execution.causal_executor import (
    CausalExecution,
    CausalStepResult,
    Delivery,
    StepJournal,
    execute_causal_plan,
)
from acessilia_core.hashing import json_sha256
from acessilia_core.manifest.contracts import (
    ManifestOrigin,
    read_planning_manifest,
    require_same_contract,
)
from acessilia_core.manifest.derived import content_revision
from acessilia_core.manifest.models import ProcessingManifest
from acessilia_core.pipeline.enrichment.formula_evidence import forget_failures
from acessilia_core.planning.causal_engine import CausalPlanningResult
from acessilia_core.planning.causal_formulas import (
    observe_formulas,
    pilot_formulas,
    set_evidence_mode,
)
from acessilia_core.planning.causal_plan import CausalPlanError, CausalStep

FormulaStatus = Literal["delivered", "delivered-degraded", "ready", "pending", "needs-review"]
FULL_DELIVERY = "deliver-formula"
DEGRADED_DELIVERY = "deliver-formula-degraded"
#: The review route (core fragment revision 3): a formula with no route left, delivered for human review.
REVIEW_ROUTE = "route-formula-to-review"
#: A planning outcome without a plan ends the loop with the same name.
_NO_PLAN: Mapping[str, LoopOutcome] = MappingProxyType({
    "unsolvable": "unsolvable",
    "search-incomplete": "search-incomplete",
    "resource-limit": "resource-limit",
    "invalid-plan": "invalid-plan",
    "error": "error",
})


class CausalPlanner(Protocol):
    """What the loop needs from a planner: ``CausalPlanningEngine.plan``."""

    def plan(
        self,
        manifest: ProcessingManifest,
        *,
        offered: Iterable[str],
        allow_degraded_delivery: bool,
        delivered: Iterable[str] = (),
        review_allowed: bool = False,
    ) -> CausalPlanningResult:
        """The planning result for ``manifest`` under the snapshot ``offered``.

        ``delivered`` holds the formulas whose delivery is already confirmed;
        ``review_allowed`` lets the plan route a formula to human review.
        """
        raise NotImplementedError


@dataclass(frozen=True)
class CausalRound:
    planning: CausalPlanningResult
    #: The snapshot the round planned under.
    offered: frozenset[str]
    execution: CausalExecution | None = None
    #: Why the executor refused the plan, when it did.
    refused: str = ""


@dataclass(frozen=True)
class CausalRunReport:
    outcome: LoopOutcome
    #: The rounds of this run (the ones before a resume are in ``history``).
    rounds: tuple[CausalRound, ...]
    #: Capability ref -> why it left the snapshot (``no-handler``,
    #: ``unavailable``, ``failures-exhausted``).
    withdrawn: Mapping[str, str]
    #: Capability ref -> how many times its handler was called, across resumes
    #: (an interrupted call included).
    calls: Mapping[str, int]
    #: Formula id -> its final status.
    formulas: Mapping[str, FormulaStatus]
    message: str = ""
    #: How this run reused the job's checkpoint.
    resume: ResumeDecision = ResumeDecision("fresh")
    #: Every round of the job, across resumes, as the checkpoint keeps them.
    history: tuple[RoundRecord, ...] = ()
    #: Calls a stopped job made whose step was never journaled.
    interrupted: tuple[PendingCall, ...] = ()

    @property
    def replans(self) -> int:
        """The job's replans, across resumes: every round run after the first.

        It measures what was run, not the ``max_replans`` budget, which does
        not count the rounds a free decline ended.
        """
        return max(0, len(self.history) - 1)

    @property
    def needs_review(self) -> tuple[str, ...]:
        """The formulas left for human review, outside the pilot's goals."""
        return tuple(element_id for element_id, status in self.formulas.items() if status == "needs-review")


@dataclass
class _Loop:
    """The state one job's rounds share, and what its checkpoint keeps."""

    snapshot: set[str]
    withdrawn: dict[str, str]
    failure_budget: int
    failures: Counter[str] = field(default_factory=Counter)
    calls: Counter[str] = field(default_factory=Counter)
    deliveries: dict[str, Delivery] = field(default_factory=dict)
    history: list[RoundRecord] = field(default_factory=list)
    pending: list[PendingCall] = field(default_factory=list)
    interrupted: list[PendingCall] = field(default_factory=list)
    migrations: list[MigrationRecord] = field(default_factory=list)
    outcome: LoopOutcome | None = None
    message: str = ""

    def restore(self, checkpoint: CausalCheckpoint) -> None:
        """Take what ``checkpoint`` kept, and reconcile the calls it left pending.

        A pending call was made, but its step was never journaled: it is
        counted and recorded as interrupted, and planned again.
        """
        self.withdrawn = {**self.withdrawn, **checkpoint.withdrawn}
        self.snapshot -= set(self.withdrawn)
        self.failures = Counter(checkpoint.failures)
        self.calls = Counter(checkpoint.calls)
        self.deliveries = checkpoint.restored_deliveries()
        self.history = list(checkpoint.history)
        self.migrations = list(checkpoint.migrations)
        self.interrupted = [*checkpoint.interrupted, *checkpoint.pending]
        self.calls.update(call.binding for call in checkpoint.pending)
        self.outcome, self.message = checkpoint.outcome, checkpoint.message

    def payload(self, scope: JobScope, identity: CausalJobIdentity, manifest: ProcessingManifest) -> dict[str, Any]:
        state = manifest.model_dump(mode="json", by_alias=True)
        return CausalCheckpoint.model_validate({
            "$schema": CHECKPOINT_SCHEMA_ID, "scope": scope, "identity": identity,
            "identity_sha256": identity.digest(), "content_sha256": "0" * 64, "manifest": state,
            "withdrawn": dict(self.withdrawn), "failures": dict(self.failures), "calls": dict(self.calls),
            "deliveries": {element_id: DeliveryRecord(action=d.action, revision=d.revision)
                           for element_id, d in self.deliveries.items()},
            "history": self.history, "pending": self.pending, "interrupted": self.interrupted,
            "migrations": self.migrations, "outcome": self.outcome, "message": self.message,
        }).sealed().model_dump(mode="json", by_alias=True)

    def charges(self, step: CausalStepResult) -> bool:
        """Whether ``step`` spends its capability's failure budget.

        A failure or an unobserved effect does. A decline is local to its
        target and observed (``causal_executor``), so a capability declines a
        target once for free; declining the same target again (a crop lost
        twice) is no progress and is charged, which bounds the job. The step
        keeps its observed status either way: the charge is the loop's
        accounting, recorded beside it (``StepRecord.charged``).
        """
        if step.binding is None:
            return False
        if step.status in {"failed", "effect-not-observed"}:
            return True
        if step.status != "declined":
            return False
        key = (step.binding, list(step.arguments))
        return any((past.binding, past.arguments) == key and past.status == "declined"
                   for record in self.history for past in record.steps)

    def counted_rounds(self) -> int:
        """The rounds ``max_replans`` counts: all but those a free decline ended.

        Free declines are at most one per capability and target, so the
        rounds they end are bounded by the job's targets and readers.
        """
        return sum(1 for record in self.history if not _free_decline(record))

    def record(self, step: CausalStepResult, manifest: ProcessingManifest, *, charged: bool) -> None:
        """Account one journaled step: calls, confirmed deliveries, failures and withdrawals.

        Done step by step, before the checkpoint is saved, so a job stopped
        inside a round keeps what that round spent. The step's pending call,
        if any, is settled.
        """
        self.pending.clear()
        if step.called and step.binding:
            self.calls[step.binding] += 1
        if step.binding is None:
            if step.status == "confirmed":
                revisions = {element.id: content_revision(element) for element in manifest.elements}
                self.deliveries.update({element_id: Delivery(step.action, revisions[element_id])
                                        for element_id in step.arguments})
            return
        if step.status == "unavailable":
            self.withdrawn[step.binding] = "unavailable"
        elif charged:
            self.failures[step.binding] += 1
            if self.failures[step.binding] >= self.failure_budget:
                self.withdrawn[step.binding] = "failures-exhausted"
        self.snapshot -= set(self.withdrawn)


@dataclass
class _Job:
    """One run of the loop: its inputs, and where it saves its checkpoint."""

    manifest: ProcessingManifest
    planner: CausalPlanner
    registry: CausalActionRegistry
    allow_degraded_delivery: bool
    review_allowed: bool
    scope: JobScope
    identity: CausalJobIdentity
    store: CausalCheckpointStore | None
    on_step: StepJournal | None
    loop: _Loop

    def save(self) -> None:
        if self.store is not None:
            self.store.save(self.loop.payload(self.scope, self.identity, self.manifest))

    def intend(self, step: CausalStep, manifest: ProcessingManifest) -> None:
        """Save the call ``step`` is about to make, before it is made."""
        assert step.binding is not None
        revisions = {element.id: content_revision(element) for element in manifest.elements
                     if element.id in step.arguments}
        key = {"scope": self.scope.model_dump(), "binding": step.binding, "revisions": revisions}
        self.loop.pending = [PendingCall(operation_id=json_sha256(key), binding=step.binding,
                                         arguments=list(step.arguments), revisions=revisions)]
        self.save()

    def journal(self, step: CausalStepResult) -> None:
        """Record ``step`` in the history and the checkpoint before the caller's journal sees it."""
        charged = self.loop.charges(step)
        self.loop.history[-1].steps.append(StepRecord.of(step, charged=charged))
        self.loop.record(step, self.manifest, charged=charged)
        if step.status == "error":
            # A handler defect ends the job: saved in the same write as the
            # step, so a stop right after it cannot lose the outcome.
            self.loop.outcome, self.loop.message = "error", step.message
        self.save()
        if self.on_step is not None:
            self.on_step(step)

    def finish(self, outcome: LoopOutcome, message: str) -> tuple[LoopOutcome, str]:
        """End the job: the outcome is saved in the same write as what decided it."""
        self.loop.outcome, self.loop.message = outcome, message
        self.save()
        return outcome, message

    def round(self, rounds: list[CausalRound]) -> tuple[LoopOutcome | None, str]:
        """Plan and run one round; an outcome ends the loop, and is already saved.

        A terminal outcome is saved in the same write that records the
        round's conclusion, so a job stopped between them cannot lose it: a
        resume under the same identity returns it. A round that was only
        started (planned, or with a call pending) stays recoverable.
        """
        snapshot = frozenset(self.loop.snapshot)
        delivered = _confirmed(self.manifest, self.loop.deliveries)
        planning = self.planner.plan(self.manifest, offered=snapshot,
                                     allow_degraded_delivery=self.allow_degraded_delivery, delivered=delivered,
                                     review_allowed=self.review_allowed)
        record = RoundRecord(offered=sorted(snapshot), planning_outcome=planning.outcome,
                             plan_sha256=planning.plan.plan_sha256 if planning.plan else None)
        self.loop.history.append(record)
        if planning.plan is None:
            rounds.append(CausalRound(planning, snapshot))
            return self.finish(_NO_PLAN.get(planning.outcome, "error"), planning.message)
        self.save()
        try:
            execution = execute_causal_plan(self.manifest, planning.plan, planning.problem, self.registry,
                                            on_step=self.journal, on_call=self.intend)
        except CausalPlanError as exc:
            rounds.append(CausalRound(planning, snapshot, refused=str(exc)))
            record.refused = str(exc)
            return self.finish("invalid-plan", str(exc))
        rounds.append(CausalRound(planning, snapshot, execution))
        record.execution_outcome = execution.outcome
        failed = execution.failed_step
        if failed is not None and failed.status == "error":
            return self.finish("error", execution.message)
        if execution.outcome == "completed" and _all_delivered(self.manifest, self.loop.deliveries):
            return self.finish("completed", "")
        self.save()
        return None, ""


def run_causal_loop(
    manifest: ProcessingManifest,
    planner: CausalPlanner,
    registry: CausalActionRegistry,
    *,
    offered: Iterable[str],
    allow_degraded_delivery: bool,
    max_replans: int = 2,
    failure_budget: int = 2,
    on_step: StepJournal | None = None,
    checkpoint: CausalCheckpointStore | None = None,
    incompatible: IncompatiblePolicy = "reject",
    corrupted: IncompatiblePolicy | None = None,
    strict_evidence: bool = False,
    review_allowed: bool = False,
    recognize_provider: str | None = None,
) -> CausalRunReport:
    """Run the pilot on ``manifest`` (changed in place) until it is delivered or a bound is reached.

    With a ``checkpoint`` store, the job first decides how to reuse what it
    holds (``decide_resume``; ``incompatible`` is the explicit policy for a
    checkpoint it cannot reuse, and ``corrupted`` for one that fails its
    integrity checks, ``incompatible`` unless stated; an error the store raises on ``load``
    propagates under either policy), then saves its state before every handler
    call, after every step and round, and when it ends. A resumed or migrated
    job continues from the observed manifest it saved, which replaces
    ``manifest``'s contents; its rounds count toward ``max_replans`` across
    resumes; a job that already ended returns its outcome without planning
    again; one whose goals are all delivered completes without a new round.

    ``strict_evidence`` projects the manifest under the strict evidence mode
    (#1053, ``causal_formulas.strict_evidence``): the loop states it on the
    manifest, after a resume replaced its contents, and it is part of the
    job's identity, so turning it on migrates a job and forgets its
    deliveries. ``review_allowed`` lets a plan route a formula with no
    route left to human review (``route-formula-to-review``), at a cost above
    every other route; such a formula ends ``needs-review``, and the others
    are still delivered (#1012). ``recognize_provider`` is the provider the
    run calls for ``math.recognize``: a failure recorded on another one is
    forgotten, so its crop is read again.
    """
    if offered is None:
        raise ValueError("The catalogue snapshot is required (#1012)")
    if max_replans < 0 or failure_budget < 1:
        raise ValueError(f"max_replans must be >= 0 and failure_budget >= 1, got {max_replans}, {failure_budget}")
    requested = frozenset(offered)
    identity = causal_job_identity(offered=requested, registry=registry, allow_degraded_delivery=allow_degraded_delivery,
                                   max_replans=max_replans, failure_budget=failure_budget,
                                   strict_evidence=strict_evidence, review_allowed=review_allowed)
    decision, kept = decide_resume(checkpoint.load() if checkpoint else None, identity, manifest,
                                   incompatible=incompatible, corrupted=corrupted)
    loop = _Loop(set(requested & registry.refs()), {ref: "no-handler" for ref in sorted(requested - registry.refs())},
                 failure_budget)
    if kept is not None:
        _adopt(manifest, kept.manifest)
        loop.restore(kept)
    set_evidence_mode(manifest, strict=strict_evidence)
    if recognize_provider is not None:
        forget_failures(manifest, "math.recognize", recognize_provider)
    job = _Job(manifest, planner, registry, allow_degraded_delivery, review_allowed, JobScope.of(manifest), identity,
               checkpoint, on_step, loop)
    rounds: list[CausalRound] = []
    outcome, message = _run(job, kept is not None, max_replans, rounds)
    return CausalRunReport(
        outcome, tuple(rounds), MappingProxyType(loop.withdrawn), MappingProxyType(dict(loop.calls)),
        MappingProxyType(_statuses(manifest, loop.deliveries)), message, decision, tuple(loop.history),
        tuple(loop.interrupted),
    )


def _run(job: _Job, resumed: bool, max_replans: int, rounds: list[CausalRound]) -> tuple[LoopOutcome, str]:
    """The rounds of one run, and how the job ends; the end is saved in the checkpoint."""
    loop = job.loop
    if loop.outcome is not None:
        return loop.outcome, loop.message
    if resumed and _all_delivered(job.manifest, loop.deliveries):
        return job.finish("completed", "every goal was already delivered")
    while loop.counted_rounds() <= max_replans:
        ended, message = job.round(rounds)
        if ended is not None:
            return ended, message
    # Recomputed the same way by a job stopped before this write.
    return job.finish(
        "replan-limit",
        f"the replan budget is spent: {loop.counted_rounds()} rounds counted ({len(loop.history)} run), "
        f"max_replans={max_replans}",
    )


def _free_decline(record: RoundRecord) -> bool:
    """Whether a free decline ended ``record``: its last step, declined and not charged."""
    return bool(record.steps) and record.steps[-1].status == "declined" and not record.steps[-1].charged


def _adopt(manifest: ProcessingManifest, payload: Mapping[str, Any]) -> None:
    """Replace ``manifest``'s contents with the saved one, keeping the caller's object."""
    restored = read_planning_manifest(payload, origin=ManifestOrigin.CORE_CHECKPOINT)
    require_same_contract(manifest, restored)
    for name in type(manifest).model_fields:
        setattr(manifest, name, getattr(restored, name))


def _status(delivery: Delivery | None, revision: str, facts: frozenset[str]) -> FormulaStatus:
    """A goal formula's status: a confirmed delivery counts only for the content it delivered."""
    full = {"has-mathml", "has-speech"} <= facts
    if delivery is not None and delivery.revision == revision:
        if delivery.action == FULL_DELIVERY and full:
            return "delivered"
        if delivery.action == DEGRADED_DELIVERY and "has-latex" in facts:
            return "delivered-degraded"
        if delivery.action == REVIEW_ROUTE:
            return "needs-review"
    return "ready" if full else "pending"


def _statuses(manifest: ProcessingManifest, deliveries: Mapping[str, Delivery]) -> dict[str, FormulaStatus]:
    """Each formula's status from the last observation and the confirmed deliveries."""
    formulas = {element.id: element for element in manifest.elements if element.type == "formula"}
    goals = {element.id for element in pilot_formulas(manifest)}
    observed = observe_formulas(manifest, formulas)
    return {
        element_id: (
            _status(deliveries.get(element_id), content_revision(element), observed[element_id])
            if element_id in goals else "needs-review"
        )
        for element_id, element in formulas.items()
    }


def _confirmed(manifest: ProcessingManifest, deliveries: Mapping[str, Delivery]) -> list[str]:
    """The goal formulas whose delivery, or routing to review, of the current content is confirmed."""
    statuses = _statuses(manifest, deliveries)
    return [element.id for element in pilot_formulas(manifest)
            if statuses[element.id] in {"delivered", "delivered-degraded"}
            or (statuses[element.id] == "needs-review" and element.id in deliveries)]


def _all_delivered(manifest: ProcessingManifest, deliveries: Mapping[str, Delivery]) -> bool:
    return len(_confirmed(manifest, deliveries)) == len(pilot_formulas(manifest))
