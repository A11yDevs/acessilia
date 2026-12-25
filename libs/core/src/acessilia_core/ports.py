"""What a run needs from the service that hosts it (ADR-0016, step 4).

The core does not own the service's state: its caches, its job checkpoints
and its registry of remote operations live in ``backend/services``. A run
receives them as ``RunPorts``, built by its caller for that job, so the core
imports nothing from it; ``tests/test_run_ports.py`` checks that.

``RunPorts.none()`` keeps no state, for a script or a test that hosts no
service: its region cache stores nothing, and it has no job, so no
checkpoints and no registered operations.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, NewType, Protocol, TypeVar

from acessilia_core.config import VisionConfig
from acessilia_sdk.toolbox.errors import (
    ToolboxError,
    ToolboxOperationCancelled,
    ToolboxOperationFailed,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.operation import (
    OperationAttemptInfo,
    new_operation_id,
    operation_context,
)
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
)

_log = logging.getLogger(__name__)

if TYPE_CHECKING:
    from acessilia_core.identified_recognition import IdentifiedRecognitions
    from acessilia_core.observations import (
        CallBinding,
        CorrelatedObservation,
        PlanBinding,
    )
    from acessilia_core.planning.commitment import JobCommitments


@dataclass(frozen=True)
class RetainedOperationOutcome:
    """Already observed data with its original call context, never a command.

    An HTTP attempt or plan binding is supplied only when actually retained.
    Reading or redelivering this value does not consume a remote attempt.
    """

    call: CallBinding
    outcome: Mapping[str, object]
    attempt_id: str | None = None
    plan_binding: PlanBinding | None = None


class FormulaRecognitionDelivery(Protocol):
    """Opt-in read-only delivery for the planned formula-recognizer (#639).

    The host supplies already retained outcomes and receives validated
    observations. Neither method may submit work, acknowledge consumption,
    apply a logical effect or advance workflow/progress. Repeated reads may
    return the same outcome; this port is not a journal or decision store.
    """

    def read(self, obligation_id: str) -> Sequence[RetainedOperationOutcome]:
        """Read retained data without deleting it or reserving new identities."""

    def deliver(self, observation: CorrelatedObservation) -> None:
        """Expose a correlated observation without accepting its logical effect."""


class RegionCache(Protocol):
    """Stored answers for a region image, keyed on its content and a variant.

    The variant names everything else the answer depends on (the prompt, the
    model, the budget, the locale); the core builds it with
    :func:`acessilia_core.cache_keys.options_cache_key`.
    """

    async def get(self, content: bytes, variant: str, *, ttl_seconds: int) -> Any | None:
        """The stored payload, or ``None`` when absent or older than ``ttl_seconds``."""

    async def put(self, content: bytes, variant: str, payload: Any) -> None:
        """Store ``payload`` (JSON-ready) for ``content`` under ``variant``."""


#: The phases of a run the core checkpoints, in order (#407). A job resumes
#: from the last phase stored for it; the service stores them by name.
PHASE_MEDIA = "media"
PHASE_MANIFEST = "manifest"
PHASE_ENRICHED = "enriched"
PHASE_PLAN = "plan"
PHASE_EXECUTION = "execution"
CHECKPOINT_PHASES: tuple[str, ...] = (
    PHASE_MEDIA, PHASE_MANIFEST, PHASE_ENRICHED, PHASE_PLAN, PHASE_EXECUTION,
)
#: The causal profile's closed loop (#934, ADR-0037): written only by
#: ``execution.causal_checkpoint_store``. Neither the 2.4 run nor its
#: recovery reads it (the service's recovery checks the 2.4 phases); the
#: service only stores it and removes it with the job. It is not one of the
#: 2.4 run's ordered phases.
PHASE_CAUSAL = "causal"
#: Every phase a service stores for a job: the 2.4 run's, and the causal loop's.
STORED_PHASES: tuple[str, ...] = (*CHECKPOINT_PHASES, PHASE_CAUSAL)


class JobCheckpoints(Protocol):
    """The durable checkpoints of one job, by phase (ADR-0020).

    Bound to the job by the service, which names and stores them; the core
    only says which phase it writes. ``job_id`` names the job in the log.
    Methods are blocking. The 2.4 run calls ``save`` off the event loop, and
    ``load`` and ``remove`` directly, as it did before the port, each once
    per phase. The causal loop's store (``causal_checkpoint_store``) calls
    ``load`` before each ``save`` of its phase, to check its generation.
    """

    job_id: str
    #: Optional: the service's own processing options the checkpoints depend
    #: on, by stage name (``run_identity.STAGE_FIELDS``), such as the model
    #: revision for ``enrichment`` and ``execution``. Absent means none.
    options: Mapping[str, Mapping[str, Any]]

    def load(self, phase: str) -> dict[str, Any] | None:
        """The phase's payload, ``None`` when absent; raises when it exists
        but cannot be trusted, so the phase is not resumed from it."""

    def save(self, phase: str, payload: dict[str, Any]) -> None:
        """Store the phase's JSON-ready payload, replacing the previous one."""

    def remove(self, phase: str) -> None:
        """Drop the phase's payload, if any."""


#: A normalization slot includes its immutable input/context digest, so distinct
#: batches or revisions never reuse an extraction slot or another request's id.
NormalizationOperationSlot = NewType("NormalizationOperationSlot", str)
CallOperationSlot = NewType("CallOperationSlot", str)
OperationKind = Literal["upload", "primary", "secondary"] | NormalizationOperationSlot | CallOperationSlot


class RemoteOperations(Protocol):
    """The registry of one job's remote operations (ADR-0019).

    Bound to the job by the service, which keeps the operation ids durable
    and cancels the job's operations. The core registers each logical call
    around it and sends its id to the Toolbox. ``job_id`` labels the calls.
    """

    job_id: str

    def begin(self, kind: OperationKind) -> str:
        """Register one call and return its operation id, the same across
        retries and a restart; raises when the job is being cancelled, so no
        new call starts."""

    def finish(self, operation_id: str) -> None:
        """Mark the call finished."""


class CapabilityRecords(Protocol):
    """Where a capability decision becomes a durable record (option B).

    The maintainer ratified option B for the C-05/C-10 observability
    (2026-12-10): the operational journal in ``history.db`` carries the call in
    flight, and this port carries the compact record of what the Core did with
    the answer, through the helper of
    :mod:`acessilia_core.capability_records`. The service owns the storage; the
    core only describes the decision.

    ``record`` takes the JSON-ready record the helper builds (capability,
    operation, scope, input_digest, target_ids, applied and the nullable
    response fingerprint, versions and journal operation id). It may raise: the
    helper logs and continues, because a record that could not be stored must
    not fail the document it describes.
    """

    def record(self, decision: Mapping[str, Any]) -> None:
        """Store one decision durably, replacing an earlier one with its key."""


class AdmissionObserver(Protocol):
    """Receives the admission signals the hosting service aggregates (#829).

    The core reports *what happened* (a method step was deferred by local
    capacity, with how many targets); the service owns the process counters
    and their export. An implementation must be thread-safe: handlers run on
    the executor's worker thread, under ``run_blocking``/``run_sync``.
    """

    def record_deferred_step(self, *, method: str, kind: str, targets: int) -> None:
        """Record one method step deferred by a local admission rejection."""


class NoAdmissionObserver:
    """An observer that records nothing, for a run outside the service."""

    def record_deferred_step(self, *, method: str, kind: str, targets: int) -> None:
        return None


class NoRegionCache:
    """A region cache that stores nothing: every region is described again."""

    async def get(self, content: bytes, variant: str, *, ttl_seconds: int) -> Any | None:
        return None

    async def put(self, content: bytes, variant: str, payload: Any) -> None:
        return None


_Shared = TypeVar("_Shared")


class RunServices:
    """Infrastructure one run shares between its stages and its plan's methods.

    What belongs here (ADR-0029: infrastructure, not planning facts): the
    vision provider breaker, the text-span reader and the progress reporter.
    They serve the enrichment before planning and the methods that run it
    inside the plan (#640, M2), so a provider outage, a fetched page or a
    progress message counts for the whole document.

    What does not: planning decisions, managers, or any dependency a method
    could take as a parameter. Their lifetime is one run of one document: a
    caller builds one ``RunPorts`` per job (``backend/services/run_ports.py``),
    and reusing it for another document would give that document the first
    one's text-span reader.

    ``shared`` builds an object the first time its key is asked for, and
    returns that same object afterwards, whatever arguments the caller's
    factory closes over: the first call wins. The run's plan executes one step
    at a time, so the objects are not shared across threads concurrently.
    """

    def __init__(self) -> None:
        self._items: dict[str, Any] = {}
        #: Reports a progress message from a method running on the executor's
        #: worker thread; set by the orchestrator once it has its event loop,
        #: ``None`` outside a run with a status callback.
        self.progress: Callable[[str], None] | None = None
        #: Persists the manifest a composite method is enriching, mid-step, as
        #: ``step_checkpoint(obligation_id, manifest_payload)`` (#836): set by
        #: the orchestrator to its execution checkpoint, ``None`` outside a job.
        #: Blocking, so a method calls it off its event loop.
        self.step_checkpoint: Callable[[str, dict[str, Any]], None] | None = None

    def shared(self, key: str, build: Callable[[], _Shared]) -> _Shared:
        """The run's object under ``key``, built by ``build`` the first time."""
        if key not in self._items:
            self._items[key] = build()
        return self._items[key]


@dataclass
class RunOutcome:
    """What one run reused or produced, for the service's audit record (#944, #979).

    Mutable and per run: the core records a phase when a checkpoint is reused,
    and records obligations removed under the active retirement policy. The
    service reads the object after ``execute`` to store the attempt's result.
    ``unknown`` until evidence exists; a caller never infers an origin without
    it.
    """

    result_origin: Literal["produced", "cache", "resumed", "unknown"] = "unknown"
    reused_phases: list[str] = field(default_factory=list)
    retired_obligations: dict[str, Any] | None = None

    def mark_reused(self, phase: str) -> None:
        """Record that ``phase`` came from a checkpoint of this job."""
        if phase not in self.reused_phases:
            self.reused_phases.append(phase)

    def mark_cached(self) -> None:
        """Record a cache hit, clearing checkpoint reuse and retirement state."""
        self.result_origin = "cache"
        self.reused_phases.clear()
        self.retired_obligations = None

    def record_retired_obligations(
        self,
        *,
        policy_version: str,
        removed_ids: Sequence[str],
        obligations: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        """Record retired obligations removed during this run (#979).

        Accumulates ordered, deduplicated removed ids and per-obligation
        status/attempt summaries under one policy version so cleaning active
        state is distinguishable from losing execution history.
        """
        if not removed_ids:
            return
        if self.retired_obligations is None:
            self.retired_obligations = {
                "policy_version": policy_version,
                "removed_ids": [],
                "obligations": [],
            }
        elif self.retired_obligations["policy_version"] != policy_version:
            raise ValueError(
                "conflicting retirement policy versions in one run: "
                f"{self.retired_obligations['policy_version']!r} vs {policy_version!r}"
            )
        recorded_ids: list[str] = self.retired_obligations["removed_ids"]
        for obligation_id in removed_ids:
            if obligation_id not in recorded_ids:
                recorded_ids.append(obligation_id)
        recorded_entries: list[dict[str, Any]] = self.retired_obligations["obligations"]
        for entry in obligations:
            normalized = dict(entry)
            if normalized not in recorded_entries:
                recorded_entries.append(normalized)


@dataclass(frozen=True)
class RunPorts:
    """The service state one run reaches, built by its caller for that job."""

    region_cache: RegionCache
    #: ``None`` outside a job: nothing is checkpointed and nothing resumes.
    checkpoints: JobCheckpoints | None
    #: ``None`` outside a job: the remote calls are neither registered nor
    #: labelled with an operation id, as before ADR-0019.
    operations: RemoteOperations | None
    #: What the run's stages and methods share; a new run gets its own.
    services: RunServices = field(default_factory=RunServices)
    #: What the run reused or produced; the service reads it after the run.
    outcome: RunOutcome = field(default_factory=RunOutcome)
    #: Where the methods report admission deferrals (#829); a service-owned
    #: counter sink, or a no-op outside a service.
    admission: AdmissionObserver = field(default_factory=NoAdmissionObserver)
    #: Default-off delivery adapter, separate from legacy formula enrichment.
    #: This does not enable durable submission or logical consumption (#640).
    formula_recognition_delivery: FormulaRecognitionDelivery | None = None
    #: Where a capability decision becomes durable (option B, #1130/#1135);
    #: ``None`` outside a job, where there is no record to attach it to.
    capability_records: CapabilityRecords | None = None
    #: Default-off submission and recovery of identified ``math.recognize@2``
    #: calls (``acessilia_core.identified_recognition``), for the pilot below.
    identified_recognitions: IdentifiedRecognitions | None = None
    #: The commitment store of a job enrolled in the pilot (ADR-0041), ``None``
    #: for every other job. With it, the formula recognition applies only
    #: committed effects (``pipeline.enrichment.formula_commitment``).
    logical_commitments: JobCommitments | None = None

    @classmethod
    def none(cls) -> RunPorts:
        """Ports that keep no state, for a run outside the service."""
        return cls(region_cache=NoRegionCache(), checkpoints=None, operations=None)


def operation_fingerprint(capability: str, **fields: Any) -> str:
    """Deterministic SHA-256 fingerprint sealing an operation's logical command binding."""
    encoded = json.dumps(
        {"capability": capability, **fields},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _accepts_kwarg(fn: Any, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        param.name == name
        or param.kind is inspect.Parameter.VAR_KEYWORD
        for param in params
    )


def _begin_operation(
    operations: RemoteOperations,
    kind: OperationKind,
    *,
    authority: str | None,
    capability: str | None,
    request_fingerprint: str | None,
    verify_authority: bool,
) -> str:
    begin = operations.begin
    if _accepts_kwarg(begin, "verify_authority"):
        return begin(  # type: ignore[call-arg]
            kind, authority=None, capability=capability,
            request_fingerprint=request_fingerprint, verify_authority=verify_authority,
        )
    if _accepts_kwarg(begin, "authority"):
        return begin(  # type: ignore[call-arg]
            kind,
            authority=authority,
            capability=capability,
            request_fingerprint=request_fingerprint,
        )
    return begin(kind)


def _finish_operation(
    operations: RemoteOperations,
    operation_id: str,
    *,
    state: str,
    persist: bool,
) -> None:
    finish = operations.finish
    if _accepts_kwarg(finish, "state") and _accepts_kwarg(finish, "persist"):
        finish(operation_id, state=state, persist=persist)  # type: ignore[call-arg]
    elif _accepts_kwarg(finish, "state"):
        finish(operation_id, state=state)  # type: ignore[call-arg]
    else:
        finish(operation_id)


#: Confirmed, authoritative terminal outcomes distinct from cancellation
#: (ADR-0040 decision B: ``provider_output_invalid`` is neither provider
#: unavailability nor permission for implicit recovery -- it is its own,
#: separately governed terminal signal). ``ToolboxInvalidInput`` (``400
#: invalid_input``) is deliberately NOT here: the ratified contract
#: (c5f75142, candidate decision 3 and ADR-0019's retained-operation
#: guarantee) preserves this legacy synchronous code for a *second*,
#: unrelated case besides genuine pre-admission validation failure -- a
#: retry whose sealed command fingerprint conflicts with an already-admitted,
#: retained record for the same operation_id. That refusal happens on the
#: retry, not on the original submission, and proves nothing about whether
#: the original was ever admitted; today's wire exchange exposes both as the
#: same plain ``ToolboxInvalidInput`` with no field to tell them apart (the
#: versioned candidate's typed scoped-conflict contract, once #632 lands,
#: will). Treating every ``ToolboxInvalidInput`` as confirmed-terminal would
#: let a conflict refusal on attempt 2 wrongly finalize and clear an
#: operation whose attempt 1 may already have been admitted or succeeded.
_CONFIRMED_TERMINAL_FAILURE: tuple[type[ToolboxError], ...] = (
    ToolboxProviderOutputInvalid,
    ToolboxOperationFailed,
)


def _classify_failure_state(exc: BaseException, *, submitted: bool) -> str | None:
    """Classify a post-submission failure conservatively (#639/#1084 AR-03).

    Only :class:`ToolboxOperationCancelled` (a confirmed terminal transition,
    ADR-0035) and :data:`_CONFIRMED_TERMINAL_FAILURE` are authoritative enough
    to finalize as terminal. :class:`ToolboxOperationFailed` carries a
    terminal failure confirmed by the operation authority (#1199 RV-03), so
    it is finalized instead of being retried as an unresolved record. Every
    other :class:`ToolboxError` -- a timeout,
    an unavailable instance, an authentication failure, a 404 while the
    original submission may still commit, invalid input that may actually be
    a command-conflict refusal against a retained record, a generic contract
    violation, or any other unmapped error -- does not prove what the
    admission's outcome was, so identity and uncertainty are preserved
    (``unresolved``) rather than declaring a terminal failure and clearing
    the reservation.
    """
    if not submitted:
        return None
    if isinstance(exc, ToolboxOperationCancelled):
        return "cancelled"
    if isinstance(exc, _CONFIRMED_TERMINAL_FAILURE):
        return "failed"
    return "unresolved"


class OperationFinalizationError(RuntimeError):
    """Persisting a remote operation's outcome failed (#639 SDK-02).

    Carries the intended ``state`` and the ``operation_id`` so the caller can
    reconcile. The original failure is chained as ``__cause__``; any in-flight
    primary error is preserved as ``__context__``. The operation was not
    recorded as concluded and stays recoverable.
    """

    def __init__(self, operation_id: str, state: str) -> None:
        super().__init__(
            f"Could not persist {state!r} state for operation {operation_id}"
        )
        self.operation_id = operation_id
        self.state = state


def _finalize_remote_operation(
    operations: RemoteOperations,
    operation_id: str,
    outcome_state: str | None,
) -> None:
    if outcome_state is None:
        _finish_operation(operations, operation_id, state="reserved", persist=False)
        return
    try:
        _finish_operation(operations, operation_id, state=outcome_state, persist=True)
    except Exception as exc:
        # Never swallow: a terminal state that could not be persisted must not
        # look concluded. The journal entry stays as it was (still
        # submitted/unresolved), so the operation remains recoverable.
        raise OperationFinalizationError(operation_id, outcome_state) from exc


@dataclass(frozen=True)
class FailedCall:
    """What :func:`remote_operation` knew when a call failed.

    ``operation_id`` is the journal's row, ``None`` without a journal.
    ``maybe_admitted`` is false only when no attempt was ever sent under that
    identity, so the Toolbox cannot hold a result for it.
    """

    operation_id: str | None = None
    maybe_admitted: bool = True


def failed_call(error: BaseException) -> FailedCall:
    """The call ``error`` came from; one of unknown origin may have been admitted."""
    found = getattr(error, "_failed_call", None)
    return found if isinstance(found, FailedCall) else FailedCall()


@contextmanager
def answer_of(operation_id: str | None) -> Iterator[None]:
    """Read the answer of a call that returned: an error here keeps its operation."""
    try:
        yield
    except Exception as exc:
        _attach_failed_call(exc, FailedCall(operation_id))
        raise


def _attach_failed_call(error: BaseException, call: FailedCall) -> None:
    error._failed_call = call  # type: ignore[attr-defined]


def _finalize_after_failure(
    operations: RemoteOperations,
    operation_id: str,
    exc: BaseException,
    *,
    submitted: bool,
) -> None:
    """Best-effort terminal write on the failure path; never replaces ``exc``.

    A failed write is logged and attached to ``exc`` as a note; the journal
    keeps no terminal state, so the operation stays recoverable.
    """
    outcome_state = _classify_failure_state(exc, submitted=submitted)
    try:
        _finalize_remote_operation(operations, operation_id, outcome_state)
    except Exception as finalization_error:
        _log.warning(
            "Could not persist terminal state for operation_id=%s "
            "state=%s job_id=%s",
            operation_id,
            outcome_state,
            operations.job_id,
            exc_info=finalization_error,
        )
        exc.add_note(
            f"Terminal state {outcome_state!r} for operation {operation_id} "
            f"(job {operations.job_id}) could not be persisted: "
            f"{(finalization_error.__cause__ or finalization_error)!r}"
        )


@contextmanager
def _unjournaled_operation(
    task_id: str, *, authority: str | None, verify_authority: bool
) -> Iterator[str]:
    """A call outside a job: an identity for its headers, and no journal row."""
    ephemeral_id = new_operation_id()
    attempts: list[OperationAttemptInfo] = []
    try:
        with operation_context(
            task_id,
            ephemeral_id,
            authority_id=None if verify_authority else authority,
            verify_authority=verify_authority,
            on_before_attempt=attempts.append,
        ):
            yield ephemeral_id
    except BaseException as exc:
        _attach_failed_call(exc, FailedCall(maybe_admitted=bool(attempts)))
        raise


@contextmanager
def remote_operation(
    operations: RemoteOperations | None,
    kind: OperationKind,
    *,
    authority: str | None = None,
    capability: str | None = None,
    request_fingerprint: str | None = None,
    fallback_task_id: str | None = None,
    verify_authority: bool = False,
) -> Iterator[str | None]:
    """Centralized pre-submit correlation, authority binding and outcome tracking (#639).

    Inside a job (``operations`` is not ``None``):
    1. Reserves/recovers the durable ``operation_id`` and ``authority`` BEFORE
       entering the SDK call (fail-closed if persistence fails).
    2. Attaches a pre-attempt hook to :func:`operation_context` so the SDK
       triggers ``mark_submitted`` with ``authority_id`` and ``attempt_id``
       BEFORE placing bytes on the wire.
    3. Finalizes the durable state conservatively according to the outcome
       (``finished``, ``cancelled``, ``unresolved``, or ``failed``), never
       marking a timed-out or unsubmitted call as ``finished``.

    ``verify_authority`` opts into the SDK's live AR-02 confirmation
    (:mod:`acessilia_sdk.toolbox.authority`): the Core's own ``authority``
    guess is then never journaled as a pre-verified identity (only the
    SDK's own live-confirmed value, reported back through the pre-attempt
    hook, is), and ``operation_context`` is told to run the probe/confirm
    step unconditionally inside ``_with_failover`` rather than trusting the
    endpoint's configured placeholder. Defaults to ``False`` for compatibility;
    the extraction and normalization callers explicitly enable verification
    against Toolbox's operations-authority surface (#259).
    """
    if operations is None:
        if is_automatic_recovery():  # no permission: only the journal says what was sent
            raise ToolboxRecoveryRequired("missing_journal")
        if fallback_task_id is None:
            yield None
            return
        with _unjournaled_operation(
            fallback_task_id, authority=authority, verify_authority=verify_authority
        ) as ephemeral_id:
            yield ephemeral_id
        return

    operation_id = _begin_operation(
        operations,
        kind,
        authority=None if verify_authority else authority,
        capability=capability,
        request_fingerprint=request_fingerprint,
        verify_authority=verify_authority,
    )
    # A recovered operation retains its admitted profile even after config changes.
    requires_verification = getattr(operations, "requires_verification", None)
    if callable(requires_verification):
        verify_authority = verify_authority or requires_verification(operation_id)
    authority_lookup = getattr(operations, "authority_for", None)
    bound_authority = (
        authority_lookup(operation_id)
        if callable(authority_lookup)
        else (None if verify_authority else authority)
    )
    mark_fn = getattr(operations, "mark_submitted", None)
    submitted = False

    def _before_attempt(info: OperationAttemptInfo) -> None:
        nonlocal submitted
        if callable(mark_fn):
            mark_fn(
                kind,
                info.operation_id,
                attempt_id=info.attempt_id,
                authority=info.authority_id,
            )
        submitted = True

    try:
        with operation_context(
            operations.job_id,
            operation_id,
            authority_id=bound_authority,
            verify_authority=verify_authority,
            on_before_attempt=_before_attempt,
        ):
            yield operation_id
    except BaseException as exc:
        # The primary error always propagates unchanged (typed Toolbox errors,
        # CancelledError, KeyboardInterrupt, ...). A failed terminal write is
        # recorded as a note and a warning; the journal keeps no terminal
        # state, so the operation stays recoverable. An authority bound before
        # this call was bound by an earlier attempt, which was sent.
        _attach_failed_call(
            exc, FailedCall(operation_id, submitted or bound_authority is not None)
        )
        _finalize_after_failure(operations, operation_id, exc, submitted=submitted)
        raise
    else:
        # Success path is fail-closed: an unpersisted "finished" must not
        # look concluded.
        _finalize_remote_operation(operations, operation_id, "finished")


def region_cache_for(ports: RunPorts, vision: VisionConfig) -> RegionCache | None:
    """The run's region cache, or ``None`` when the run turns it off
    (``VisionConfig.region_cache_enabled``)."""
    return ports.region_cache if vision.region_cache_enabled else None


__all__ = [
    "CallOperationSlot",
    "CHECKPOINT_PHASES",
    "PHASE_CAUSAL",
    "PHASE_ENRICHED",
    "PHASE_EXECUTION",
    "PHASE_MANIFEST",
    "PHASE_MEDIA",
    "PHASE_PLAN",
    "STORED_PHASES",
    "AdmissionObserver",
    "JobCheckpoints",
    "NoAdmissionObserver",
    "NoRegionCache",
    "NormalizationOperationSlot",
    "OperationFinalizationError",
    "OperationKind",
    "RegionCache",
    "RemoteOperations",
    "RunOutcome",
    "RunPorts",
    "RunServices",
    "operation_fingerprint",
    "region_cache_for",
    "remote_operation",
]
