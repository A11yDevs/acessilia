"""Submit and recover one job's identified ``math.recognize@2`` calls (#1068).

The service side of ``acessilia_core.identified_recognition``: the crop and
the original binding are retained with the job's checkpoints, the identity
lives in the existing operation journal and the call runs on the Toolbox's
durable profile, always at the authority the journal names. Only a
job of the commitment pilot receives this adapter, and it takes no logical
decision.

**What the journal row allows** is decided in one place,
:meth:`JobIdentifiedRecognitions.recognize`, in a first run and in an
automatic recovery alike:

===================================  ==========================================
Row                                  Allowed
===================================  ==========================================
``reserved``, never submitted        one submission, under the same identity
any other state                      ``status`` and ``result`` only, no new POST
absent, unreadable or conflicting    nothing: the run suspends
===================================  ==========================================

``mark_submitted`` commits before the first byte leaves, so a ``reserved`` row
without ``submitted_at`` proves that nothing was sent. **Submitting such a
reservation is the only submission this adapter makes in an automatic
recovery**; the durable client does not consult ``automatic_recovery``, so this
adapter is the guard. New identities are created only by :meth:`prepare`. In a
recovery it needs the job's proof that a missing row was never sent
(``recovery_permission``), and a formula with a row but without its retained
command is never prepared again.

A refusal **before admission** (``attempt_refused`` with 503, a full queue)
proves that the attempt wrote nothing, so the run that sent it repeats the same
command under the same identity, at growing intervals and within the one local
wait. A recovery never repeats a command whose row says it may have been sent.

An **uncertain** submission (the answer was lost, or it proves nothing) is not sent
again either: the operation is read under the same identity and at the same
authority, with what is left of the wait. ``404`` stays inconclusive, because the
command may still be admitted, and suspends.
"""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
import time
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, TypeVar

from acessilia_core.config import ToolboxConfig
from acessilia_core.identified_recognition import (
    RECOGNITION_NOT_PREPARED,
    IdentifiedRecognition,
    IdentifiedRecognitionUnsupported,
    RecognitionUnavailable,
    retained_preparation,
)
from acessilia_core.logger import logger
from acessilia_core.observations import (
    MATH_RECOGNITION_CONTRACT,
    CorrelatedObservation,
    ObservationBindingMismatch,
    ObservationContractError,
    PlanBinding,
)
from acessilia_core.operation_delivery import (
    CallCorrelationUnavailable,
    deliver_operation_outcome,
    operation_call_binding,
)
from acessilia_core.remote_call_correlation import call_target_slot
from acessilia_core.toolbox.toolbox_client import make_toolbox_client, toolbox_endpoints
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import ToolboxError, ToolboxOperationCancelled
from acessilia_sdk.toolbox.capabilities import provider_default
from acessilia_sdk.toolbox.clients import ToolboxArtifactClient, ToolboxDurableClient
from acessilia_sdk.toolbox.clients.durable import DurableOutcome, DurableResult
from acessilia_sdk.toolbox.clients.math import (
    RECOGNIZE_CAPABILITY,
    RECOGNIZE_V2_VERSION,
    recognition_document,
)
from acessilia_sdk.toolbox.config import MATH_RECOGNIZE_V2_PROVIDER_KEY
from acessilia_sdk.toolbox.recovery import (
    ToolboxRecoveryRequired,
    is_automatic_recovery,
)
from backend.services import job_checkpoint, operation_journal as journal
from backend.services.durable_submission import NOTHING_SENT, submit_with_journal
from backend.services.operation_registry import JobOperations
from backend.services.recovery_permission import pilot_recovery, unreserved_reason

#: How often a status is read when the Toolbox does not say.
DEFAULT_POLL_SECONDS = 1.0
#: First and longest intervals between two attempts at a full Toolbox.
REFUSED_RETRY_SECONDS = 1.0
MAX_REFUSED_RETRY_SECONDS = 30.0
#: Longest sleep between two checks of the job's own cancellation.
CANCEL_CHECK_SECONDS = 1.0
#: A submission is not started with less than this left of the local wait: one
#: cut short may never have been sent, and its row could then only be read.
MIN_SUBMIT_SECONDS = 30.0
#: Total time to ask the authority to cancel. It is outside the local wait: a job
#: cancelled at its end must still free the place its operation holds.
CANCEL_REQUEST_SECONDS = 30.0

_Answer = TypeVar("_Answer")


def _input_name(slot: str) -> str:
    return f"call-input-{hashlib.sha256(slot.encode('utf-8')).hexdigest()}"


def _capability(request: IdentifiedRecognition) -> str:
    return f"{request.call.capability_id}@{request.call.capability_version}"


class JobIdentifiedRecognitions:
    """The core's ``IdentifiedRecognitions`` port for one job."""

    def __init__(
        self,
        job_id: str,
        toolbox: ToolboxConfig,
        *,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> None:
        self.job_id = job_id
        self._toolbox = toolbox
        self._cancelled = cancelled

    def _client(self, client_cls: type[Any]) -> Any:
        """A client of the primary endpoint only: independent Toolboxes share
        no operation and no artifact, so neither may fail over."""
        return make_toolbox_client(
            client_cls, self._toolbox, endpoints=toolbox_endpoints(self._toolbox)[:1]
        )

    # -- preparation ---------------------------------------------------------

    def retained(
        self, call_id: str, target_id: str
    ) -> IdentifiedRecognition | RecognitionUnavailable | None:
        """The command retained before its identity was reserved, or the reason
        why the formula has none, verified."""
        slot = str(call_target_slot(call_id, target_id))
        try:
            payload = job_checkpoint.load(self.job_id, _input_name(slot))
            found = None if payload is None else retained_preparation(payload)
        except (job_checkpoint.CheckpointError, ValueError) as exc:
            raise ToolboxRecoveryRequired("recognition_input_unreadable") from exc
        named = found.call if isinstance(found, IdentifiedRecognition) else found
        if named is not None and (named.call_id, named.target_id) != (call_id, target_id):
            raise ToolboxRecoveryRequired("recognition_input_unreadable")
        if found is None and is_automatic_recovery():
            row = journal.lookup(self.job_id, slot, store_required=True)
            if row.is_unknown:
                raise ToolboxRecoveryRequired("journal_unavailable")
            if row.is_found:  # it was prepared, and what it asked for is lost
                raise ToolboxRecoveryRequired(RECOGNITION_NOT_PREPARED)
        return found

    def _retain(
        self, slot: str, prepared: IdentifiedRecognition | RecognitionUnavailable
    ) -> None:
        job_checkpoint.save(self.job_id, _input_name(slot), prepared.as_payload())

    def prepare(
        self, requests: Sequence[IdentifiedRecognition],
        unavailable: Sequence[RecognitionUnavailable] = (),
    ) -> None:
        """Retain every command and reason, then reserve every identity; submit nothing."""
        for request in requests:
            request.verify()
        missing = [request for request in requests if self._row(request) is None]
        if not missing and not unavailable:
            return
        permission = pilot_recovery()
        if is_automatic_recovery() and permission is None:
            raise ToolboxRecoveryRequired("journal_correlation_unavailable")
        authority = (
            run_sync(self._submission_authority({request.provider for request in missing}))
            if missing else None
        )
        if permission is not None:
            permission.check()  # before anything is written; each reservation checks again
        for reason in unavailable:
            self._retain(str(call_target_slot(reason.call_id, reason.target_id)), reason)
        for request in missing:
            self._retain(str(operation_call_binding(request.call)[0]), request)
        for request in missing:
            slot, fingerprint = operation_call_binding(request.call)
            try:
                journal.reserve(
                    self.job_id, str(slot), authority=authority,
                    capability=_capability(request), request_fingerprint=fingerprint,
                    verify_authority=True,
                    allow_create=permission is None,
                    absence_proof=None if permission is None else permission.confirm,
                )
            except journal.OperationJournalError as exc:
                raise ToolboxRecoveryRequired(unreserved_reason(exc, permission)) from exc

    async def confirm_supported(self) -> None:
        """Raise ``IdentifiedRecognitionUnsupported`` unless the Toolbox accepts
        durable submissions, serves the version with the job's provider and the
        job's local wait has room for one; admits and writes nothing."""
        wait = self._toolbox.timeout_seconds
        if wait <= MIN_SUBMIT_SECONDS:
            raise IdentifiedRecognitionUnsupported(
                f"TOOLBOX_TIMEOUT_SECONDS is {wait:g} and must be more than "
                f"{MIN_SUBMIT_SECONDS:g}: a submission would never be started"
            )
        provider = self._toolbox.providers.get(MATH_RECOGNIZE_V2_PROVIDER_KEY)
        await self._submission_authority(
            {provider or provider_default(MATH_RECOGNIZE_V2_PROVIDER_KEY)}
        )

    async def _submission_authority(self, providers: Collection[str]) -> str:
        """The authority to submit to, once it is known to serve ``providers``.

        A submission it refuses would leave a reserved identity and a suspended
        job, and the pilot has no other reader to fall back to.
        """
        client = self._client(ToolboxDurableClient)
        try:
            authority = await client.submission_authority(RECOGNIZE_CAPABILITY)
            for provider in providers:
                await client.confirm_provider(
                    RECOGNIZE_CAPABILITY, version=RECOGNIZE_V2_VERSION, provider=provider
                )
            return authority
        except ToolboxError as exc:
            raise IdentifiedRecognitionUnsupported(str(exc)) from exc
        finally:
            await client.close()

    def _row(self, request: IdentifiedRecognition) -> journal.JournalEntry | None:
        """This call's row, ``None`` only when a readable journal has none.

        A lost store is not an empty one, and a row bound to another command,
        capability or unverified authority is not this call's.
        """
        slot, fingerprint = operation_call_binding(request.call)
        found = journal.lookup(self.job_id, str(slot), store_required=True)
        if found.is_unknown:
            raise ToolboxRecoveryRequired("journal_unavailable")
        entry = found.entry
        if entry is not None and (
            entry.request_fingerprint != fingerprint
            or entry.capability != _capability(request)
            or not entry.verify_authority
            or not entry.authority
        ):
            raise ToolboxRecoveryRequired("journal_correlation_conflict")
        return entry

    # -- submission and recovery ---------------------------------------------

    def recognize(
        self, request: IdentifiedRecognition, *, plan_binding: PlanBinding | None = None
    ) -> CorrelatedObservation:
        """Submit a never-sent reservation, or recover the operation it became."""
        request.verify()
        entry = self._row(request)
        if entry is None:
            raise ToolboxRecoveryRequired("journal_correlation_unavailable")
        outcome = run_sync(self._outcome(request, entry))
        # The operation's own end is in the journal by now; a cancelled job does
        # not deliver it. The store checks again inside its transaction.
        if self._cancelled():
            raise ToolboxOperationCancelled("the job was cancelled before its result was used")
        try:
            return deliver_operation_outcome(
                JobOperations(self.job_id), request.call, outcome, plan_binding=plan_binding,
            )
        except (
            CallCorrelationUnavailable, ObservationBindingMismatch, ObservationContractError
        ) as exc:
            # The journal changed under the call, or the evidence contradicts
            # itself (a "failed" operation whose code says it is uncertain).
            raise ToolboxRecoveryRequired("unconfirmed_result") from exc

    async def _outcome(
        self, request: IdentifiedRecognition, entry: journal.JournalEntry
    ) -> dict[str, Any]:
        client = self._client(ToolboxDurableClient)
        # One local wait covers the submission and the operation it starts.
        deadline = time.monotonic() + self._toolbox.timeout_seconds
        try:
            poll = DEFAULT_POLL_SECONDS
            if entry.state == "reserved" and entry.submitted_at is None:
                poll = _poll_seconds(await self._submit(client, request, entry, deadline), poll)
            return await self._follow(client, entry, poll, deadline)
        finally:
            await client.close()

    async def _submit(
        self, client: ToolboxDurableClient, request: IdentifiedRecognition,
        entry: journal.JournalEntry, deadline: float,
    ) -> DurableOutcome:
        """Submit until it may be admitted, repeating only what was proven not to be.

        An uncertain answer is returned like an admission: the caller reads the
        operation, which is the only way to know.

        A wait with less than :data:`MIN_SUBMIT_SECONDS` left starts no attempt,
        so the row is still reserved and a recovery may submit it. One that ends
        during an attempt leaves the row submitted, and a recovery only reads.
        """
        self._stop_if_cancelled()
        await _within(deadline, lambda: self._store_input(request))
        authority = entry.authority
        assert authority is not None  # _row refuses a row without one
        if deadline - time.monotonic() < MIN_SUBMIT_SECONDS:
            raise _wait_ended()
        pause = REFUSED_RETRY_SECONDS
        while True:
            self._stop_if_cancelled()
            outcome = await _within(deadline, lambda: submit_with_journal(
                client, request.call.capability_id, task_id=self.job_id, slot=entry.slot,
                artifact_id=request.input.artifact_id, expected_authority_id=authority,
                request_fingerprint=entry.request_fingerprint, provider=request.provider,
                version=request.call.capability_version, parameters=request.parameters,
                language=request.language,
            ))
            left = deadline - time.monotonic() - pause
            if not _refused_before_admission(outcome) or left < MIN_SUBMIT_SECONDS:
                break
            await self._pause(pause)
            pause = min(pause * 2, MAX_REFUSED_RETRY_SECONDS)
        uncertain = outcome.unresolved and outcome.code not in NOTHING_SENT
        if uncertain:
            logger.warning(
                "Job {}: the answer to the submission of {} is uncertain ({}: {}); reading the operation",
                self.job_id, entry.operation_id, outcome.code, outcome.detail,
            )
        elif outcome.disposition not in {"admitted", "replayed"}:
            logger.warning(
                "Job {}: submission of {} is {} ({}: {}); suspending with its identity",
                self.job_id, entry.operation_id, outcome.disposition, outcome.code, outcome.detail,
            )
            raise ToolboxRecoveryRequired(
                f"submission_{outcome.disposition}", http_status=outcome.http_status
            )
        return outcome

    def _stop_if_cancelled(self) -> None:
        if self._cancelled():
            raise ToolboxOperationCancelled("the job was cancelled before submission")

    async def _store_input(self, request: IdentifiedRecognition) -> None:
        """Put the verified crop in the authority's store; nothing is submitted yet."""
        client = self._client(ToolboxArtifactClient)
        try:
            with tempfile.TemporaryDirectory(prefix="acessilia-recognition-") as directory:
                suffix = ".png" if request.input.media_type == "image/png" else ".jpg"
                path = Path(directory) / f"formula{suffix}"
                path.write_bytes(request.input.content)
                stored = await client.upload(path)
        except ToolboxError as exc:
            raise ToolboxRecoveryRequired("recognition_input_not_stored") from exc
        finally:
            await client.close()
        if stored != request.input.artifact_id:
            raise ToolboxRecoveryRequired("recognition_input_digest_mismatch")

    async def _follow(
        self, client: ToolboxDurableClient, entry: journal.JournalEntry, poll: float,
        deadline: float,
    ) -> dict[str, Any]:
        """Read the operation until it is terminal, the job is cancelled or the
        local wait ends. The end of the wait says nothing about the operation."""
        authority = entry.authority
        assert authority is not None  # _row refuses a row without one
        while True:
            if self._cancelled():
                await self._cancel(client, entry)
                raise ToolboxOperationCancelled("the job was cancelled")
            status = await _within(deadline, lambda: client.status(
                entry.operation_id, task_id=self.job_id, expected_authority_id=authority
            ))
            answer: DurableOutcome | DurableResult = status
            if status.state == "finished":
                answer = await _within(deadline, lambda: client.result(
                    entry.operation_id, task_id=self.job_id, expected_authority_id=authority
                ))
            if isinstance(answer, DurableResult) or answer.terminal:
                return self._terminal(entry, status, answer)
            if answer.unresolved and not _worth_reading_again(answer):
                raise ToolboxRecoveryRequired(
                    answer.code or "unconfirmed_result", http_status=answer.http_status
                )
            poll = _poll_seconds(answer, poll)
            if time.monotonic() + poll >= deadline and not self._cancelled():
                raise _wait_ended()
            await self._pause(poll)

    async def _cancel(self, client: ToolboxDurableClient, entry: journal.JournalEntry) -> None:
        """Ask the authority to cancel. The job's own cancellation may have read
        the journal before this operation was submitted, so it is asked again
        here; a failed request leaves the row as possibly active."""
        try:
            await client.cancel_operation(
                entry.operation_id, task_id=self.job_id,
                expected_authority_id=entry.authority or "",
                timeout_seconds=CANCEL_REQUEST_SECONDS,
            )
        except Exception as exc:  # noqa: BLE001 - the job still ends as cancelled
            logger.warning(
                "Job {}: could not cancel operation {}: {}", self.job_id, entry.operation_id, exc
            )

    async def _pause(self, seconds: float) -> None:
        until = time.monotonic() + seconds
        while (left := until - time.monotonic()) > 0 and not self._cancelled():
            await asyncio.sleep(min(left, CANCEL_CHECK_SECONDS))

    def _terminal(
        self, entry: journal.JournalEntry, status: DurableOutcome,
        answer: DurableOutcome | DurableResult,
    ) -> dict[str, Any]:
        """The observed outcome, once its terminal state is in the journal."""
        assert status.state is not None  # only a verified status is terminal
        try:
            journal.set_state(self.job_id, entry.operation_id, status.state)
        except journal.OperationJournalError as exc:
            raise ToolboxRecoveryRequired("journal_unavailable") from exc
        evidence = {
            "state": status.state, "terminal": True,
            "observed_authority_id": status.authority_id,
        }
        if isinstance(answer, DurableResult):
            envelope = dict(answer.payload)
            # A provider that broke its contract is a defect (ADR-0040), and
            # never an observation of "no formula".
            recognition_document(envelope)
            return {
                "kind": "result", "contract": MATH_RECOGNITION_CONTRACT.model_dump(mode="json"),
                "payload": envelope["document"], "evidence": evidence,
                "provenance": envelope.get("provenance"),
            }
        if status.state == "cancelled":
            return {"kind": "cancelled", "code": "operation_cancelled", "evidence": evidence}
        return {"kind": "failure", "code": _error_code(status.payload), "evidence": evidence}


def _wait_ended() -> ToolboxRecoveryRequired:
    """The local wait is over, which says nothing about the operation."""
    return ToolboxRecoveryRequired("operation_wait_timeout", http_status=504)


async def _within(deadline: float, call: Callable[[], Awaitable[_Answer]]) -> _Answer:
    """``call`` with only the time left of the one local wait.

    The bound is on the whole call: an HTTP timeout is per phase, so an answer
    that trickles in would outlive it. Nothing is started once the wait is over.
    """
    left = deadline - time.monotonic()
    if left <= 0:
        raise _wait_ended()
    try:
        async with asyncio.timeout(left) as wait:
            return await call()
    except TimeoutError as exc:
        if not wait.expired():
            raise
        raise _wait_ended() from exc


def _poll_seconds(outcome: DurableOutcome, current: float) -> float:
    """The interval the Toolbox asked for, or the one already in use."""
    asked = outcome.poll_after_ms
    return asked / 1000 if asked is not None and asked > 0 else current


def _refused_before_admission(outcome: DurableOutcome) -> bool:
    """The Toolbox's explicit proof that this attempt wrote nothing. The client
    gives a 503 this disposition only when the answer carries that proof."""
    return outcome.disposition == "attempt_refused" and outcome.http_status == 503


def _worth_reading_again(outcome: DurableOutcome) -> bool:
    """A lost read or a server error may pass; a refusal is an answer."""
    return outcome.http_status is None or outcome.http_status >= 500


def _error_code(payload: Mapping[str, Any]) -> str | None:
    error = payload.get("error")
    code = error.get("code") if isinstance(error, Mapping) else None
    return code if isinstance(code, str) and code else None


__all__ = ["JobIdentifiedRecognitions"]
