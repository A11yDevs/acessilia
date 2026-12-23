"""Tarefa 09A (#1068): identified, recoverable ``math.recognize@2`` calls.

Real SQLite journal, real retained files and the real durable client, against a
Toolbox faked at the HTTP level that deduplicates by operation id. ``Crash``
stands for the end of the process: what follows runs on a new adapter, inside
``automatic_recovery``, as the worker resumes a job. Oracle: the number of
submissions and executions the fake saw, and the row the journal kept.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
import respx

from acessilia_core.identified_recognition import (
    RECOGNITION_NOT_PREPARED,
    IdentifiedRecognitionUnsupported,
    RecognitionInput,
    RecognitionInputMismatch,
    RecognitionUnavailable,
    identified_recognition,
    prepare_recognitions,
    recognize_prepared,
)
from acessilia_core.observations import MATH_RECOGNITION_CONTRACT, PlanBinding
from acessilia_core.operation_delivery import operation_call_binding
from acessilia_sdk.runtime import run_sync
from acessilia_sdk.toolbox import (
    ToolboxOperationCancelled,
    ToolboxProviderOutputInvalid,
)
from acessilia_sdk.toolbox.recovery import ToolboxRecoveryRequired, automatic_recovery
from backend.config.settings import settings
from backend.services import (
    identified_recognition as adapter,
    job_checkpoint,
    operation_journal as journal,
)
from backend.services.identified_recognition import JobIdentifiedRecognitions
from backend.services.run_ports import service_run_ports
from tests.core_config_support import toolbox_config
from tests.journal_fault_support import COMMIT, READ, journal_fault
from tests.pddl_support import build_element, build_manifest

URL = "http://identified.test"
AUTH = "tbx-identified-01"
TASK = "identified-task"
OPERATION = "X-Acessilia-Operation-Id"
HEADERS = {"X-Acessilia-Authority-Id": AUTH}
IMAGES = {name: b"\x89PNG\r\n\x1a\n" + name.encode() for name in ("formula-a", "formula-b")}
SUSPENDED = pytest.raises(ToolboxRecoveryRequired)


class Crash(BaseException):
    """The process ended here."""


def recognition(latex: str) -> dict:
    return {
        "contract": "math-recognition@2", "outcome": "recognized",
        "candidates": [{"latex": latex, "confidence": 0.7, "text_layer_agreement": None}],
        "equation_number": {"label": "", "stripped_latex": ""},
        "provenance": {
            "capability": "math.recognize", "capability_version": 2, "provider": "fixture",
            "provider_version": "1", "docstruct_version": "1", "cache_hit": False,
            "recognition_mode": "remote_ocr",
        },
    }


async def _no_time(_call: str) -> None:
    """The answer comes at once."""


class Toolbox:
    """The durable profile: authority, artifacts, ``:submit``, status, result, cancel."""

    def __init__(self, router: respx.MockRouter) -> None:
        self.asynchronous = True
        self.refusals = 0
        self.refusal = {"admission_committed": False, "refusal_stage": "pre_admission"}
        self.attempts: list[str] = []
        self.lose_submit_response = False
        self.pending_reads = 0
        self.final = "finished"
        self.error: dict | None = None
        self.document = recognition("x + y")
        self.before_submit = lambda: None
        self.spend = _no_time
        self.stored: set[str] = set()
        self.submissions: list[str] = []
        self.commands: dict[str, dict] = {}
        self.cancelled: set[str] = set()
        router.route(host="identified.test").mock(side_effect=self._answer)

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        """The request takes effect when it arrives; the answer may be slow."""
        response = self._handle(request)
        name = request.url.path.replace(":", "/").rpartition("/")[2]
        await self.spend(name if name in {"artifacts", "submit", "result", "cancel", "authority"} else "status")
        return response

    def _handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/v1/operations/authority":
            return httpx.Response(200, headers=HEADERS, json={"authority_id": AUTH})
        if path == "/v1/artifacts":
            image = next(item for item in IMAGES.values() if item in request.read())
            artifact = "sha256:" + hashlib.sha256(image).hexdigest()
            self.stored.add(artifact)
            return httpx.Response(200, json={"artifact_id": artifact})
        if path.endswith(":submit"):
            return self._submit(request)
        operation = path.split("/")[3].split(":")[0]
        if operation not in self.commands:
            return self._refuse(404, "operation_not_found")
        if path.endswith(":cancel"):
            self.cancelled.add(operation)
            return self._status(operation, 200)
        if path.endswith("/result"):
            return httpx.Response(200, headers=HEADERS, json={
                **self._identity(operation), "status": "succeeded", "document": self.document,
                "provenance": {"provider_version": "1"},
            })
        self.pending_reads -= 1
        return self._status(operation, 200)

    def _refuse(self, status: int, code: str, **details) -> httpx.Response:
        return httpx.Response(status, headers=HEADERS, json={"code": code, "message": code, "details": details})

    def _identity(self, operation: str) -> dict:
        return {"contract_version": "operations.v1-candidate", "authority_id": AUTH, "operation_id": operation}

    def _status(self, operation: str, http_status: int, **extra) -> httpx.Response:
        state = "running" if self.pending_reads >= 0 and http_status == 200 else self.final
        if operation in self.cancelled:
            state = "cancelled"
        if http_status == 202:
            state = "queued"
        return httpx.Response(http_status, headers=HEADERS, json={
            **self._identity(operation), "state": state,
            "terminal": state in {"finished", "failed", "cancelled"},
            "cancel_requested": operation in self.cancelled, "error": self.error, **extra,
        })

    def _submit(self, request: httpx.Request) -> httpx.Response:
        if not self.asynchronous:
            return self._refuse(503, "operation_authority_unavailable")
        operation = request.headers.get(OPERATION)
        if operation is None:
            return self._refuse(400, "invalid_input", field="operation_id")
        self.before_submit()
        self.attempts.append(operation)
        if len(self.attempts) <= self.refusals:
            return self._refuse(503, "operation_authority_unavailable", **self.refusal)
        body = json.loads(request.content)
        assert body["artifact_id"] in self.stored
        self.submissions.append(operation)
        replayed = operation in self.commands
        assert self.commands.setdefault(operation, body) == body
        if self.lose_submit_response:
            raise httpx.ReadTimeout("response lost after admission")
        return self._status(operation, 200 if replayed else 202, poll_after_ms=1)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(adapter, "DEFAULT_POLL_SECONDS", 0.001)
    monkeypatch.setattr(adapter, "REFUSED_RETRY_SECONDS", 0.001)
    monkeypatch.setattr(adapter, "MIN_SUBMIT_SECONDS", 0.0)
    journal.reset_migration_cache()
    # The job's extraction already used the journal: the table exists.
    journal.reserve(TASK, "primary", candidate_operation_id="extraction")
    yield
    journal.reset_migration_cache()


@pytest.fixture
def toolbox():
    with respx.mock(assert_all_called=False) as router:
        yield Toolbox(router)


def port(cancelled=lambda: False, **config) -> JobIdentifiedRecognitions:
    config = {"base_url": URL, "base_urls": "", "retries": 0, "timeout_seconds": 5, **config}
    return JobIdentifiedRecognitions(TASK, toolbox_config(**config), cancelled=cancelled)


ELEMENTS = [build_element(name, "formula", text="s(t) = s0") for name in IMAGES]
MANIFEST = build_manifest(ELEMENTS, [])


def command(element=ELEMENTS[0], provider="fixture"):
    return identified_recognition(
        MANIFEST, element, IMAGES[element.id], provider=provider, text_layer_hint=element.text
    )


def prepare(adapter_port, build=command, elements=ELEMENTS):
    return run_sync(prepare_recognitions(adapter_port, elements, build, concurrency=2))[0]


def recognize(adapter_port, requests):
    return run_sync(recognize_prepared(adapter_port, requests, concurrency=2))


def no_render(_element):
    pytest.fail("a recovery must not render or build a call")


def row(request=None):
    slot, _ = operation_call_binding((request or command()).call)
    return journal.lookup(TASK, str(slot)).entry


@contextmanager
def restarted():
    journal.reset_migration_cache()
    with automatic_recovery():
        yield port()


def test_every_formula_is_recognized_once_under_its_journaled_identity(toolbox):
    requests = prepare(port())
    assert toolbox.submissions == [] and [row(item).state for item in requests] == ["reserved"] * 2

    binding = PlanBinding(plan_id="plan-1", step_index=2)
    observations = run_sync(
        recognize_prepared(port(), requests, concurrency=2, plan_binding=binding)
    )

    assert [item.call for item in observations] == [item.call for item in requests]
    assert {item.operation.operation_id for item in observations} == set(toolbox.submissions)
    assert len(toolbox.submissions) == 2
    assert all(item.plan_binding == binding for item in observations)
    assert {item.schema_version for item in observations} == {"1.1.0"}
    assert observations[0].outcome.contract == MATH_RECOGNITION_CONTRACT
    assert observations[0].outcome.payload["candidates"][0]["latex"] == "x + y"
    assert [row(item).state for item in requests] == ["finished"] * 2
    assert toolbox.commands[row().operation_id] == {
        "artifact_id": command().input.artifact_id, "provider": "fixture", "version": 2,
        "language": "pt-BR", "no_cache": False,
        "parameters": {"separate_equation_number": True, "text_layer_hint": "s(t) = s0"},
    }


def test_no_setting_provides_the_port():
    assert service_run_ports(TASK, attempt_id="attempt").identified_recognitions is None


# -- preparation -------------------------------------------------------------


def test_a_toolbox_without_durable_submission_is_refused_before_any_write(toolbox):
    toolbox.asynchronous = False
    with pytest.raises(IdentifiedRecognitionUnsupported):
        prepare(port())
    assert row() is None and not list(settings.data_dir.glob("jobs/**/call-input-*"))


def test_every_input_is_retained_before_the_first_identity_exists(toolbox, monkeypatch):
    def crash(*_args, **_kwargs):
        raise Crash

    with monkeypatch.context() as patch:
        patch.setattr(journal, "reserve", crash)
        with pytest.raises(Crash):
            prepare(port())
    assert len(list(settings.data_dir.glob("jobs/**/call-input-*"))) == 2

    # The retained crop is not a proof: without a row, recovery submits nothing.
    with restarted() as recovered, SUSPENDED as suspended:
        prepare(recovered, no_render)
    assert suspended.value.reason == "journal_correlation_unavailable"
    assert toolbox.submissions == [] and row() is None


def test_recovery_without_a_retained_input_suspends_and_does_not_render(toolbox):
    with restarted() as recovered, SUSPENDED as suspended:
        prepare(recovered, no_render)
    assert suspended.value.reason == RECOGNITION_NOT_PREPARED


def without_crop(element):
    return RecognitionUnavailable(command(element).call.call_id, element.id, "no_crop")


def test_a_formula_without_a_crop_does_not_suspend_the_recovery(toolbox):
    first = run_sync(prepare_recognitions(
        port(), ELEMENTS,
        lambda item: without_crop(item) if item is ELEMENTS[0] else command(item), concurrency=2,
    ))
    with restarted() as recovered:
        again = run_sync(prepare_recognitions(recovered, ELEMENTS, no_render, concurrency=2))
        recognize(recovered, again[0])
    assert again == first
    assert [item.call.target_id for item in again[0]] == ["formula-b"]
    assert again[1] == [without_crop(ELEMENTS[0])]
    assert row() is None and len(toolbox.submissions) == 1


def test_an_obligation_without_any_crop_asks_nothing_of_the_toolbox(toolbox):
    toolbox.asynchronous = False
    assert prepare(port(), without_crop) == []
    with restarted() as recovered:
        assert prepare(recovered, no_render) == []


@pytest.mark.parametrize("reseal", [False, True])
def test_a_damaged_reason_suspends(toolbox, reseal):
    prepare(port(), without_crop, ELEMENTS[:1])
    (path,) = settings.data_dir.glob("jobs/**/call-input-*")
    if reseal:  # intact on disk, but it names another formula
        payload = without_crop(ELEMENTS[1]).as_payload()
        job_checkpoint.save(TASK, path.stem, payload)
    else:
        path.write_text(path.read_text().replace("no_crop", "another"))
    with restarted() as recovered, SUSPENDED as suspended:
        prepare(recovered, no_render, ELEMENTS[:1])
    assert suspended.value.reason == "recognition_input_unreadable"


# -- what each journal state allows during recovery --------------------------


def test_a_never_sent_reservation_is_submitted_with_the_original_identity(toolbox):
    prepare(port())
    reserved = row()
    with restarted() as recovered:
        requests = prepare(recovered, no_render)
        recognize(recovered, requests)
    assert len(toolbox.submissions) == 2 and reserved.operation_id in toolbox.submissions
    assert toolbox.commands[reserved.operation_id]["provider"] == "fixture"


@pytest.mark.parametrize("state", ["submitted", "started", "unresolved", "cancel_requested", "finished"])
def test_an_operation_that_may_have_been_sent_is_only_read(toolbox, state):
    requests = prepare(port())
    recognize(port(), requests)
    sent = list(toolbox.submissions)
    with journal._connection(write=True) as connection:
        connection.execute("UPDATE operation_journal SET state=? WHERE slot != 'primary'", (state,))

    with restarted() as recovered:
        observations = recognize(recovered, prepare(recovered, no_render))
    assert toolbox.submissions == sent and len(observations) == 2


def test_a_crash_between_the_intent_and_the_request_suspends_without_a_post(toolbox):
    def crash():
        raise Crash

    toolbox.before_submit = crash
    requests = prepare(port(), elements=ELEMENTS[:1])
    with pytest.raises(Crash):
        recognize(port(), requests)
    assert row().state == "submitted"

    toolbox.before_submit = lambda: None
    with restarted() as recovered, SUSPENDED as suspended:
        recognize(recovered, prepare(recovered, no_render, ELEMENTS[:1]))
    assert suspended.value.reason == "operation_not_found" and toolbox.submissions == []


@pytest.mark.parametrize("damage", ["absent", "unreadable", "conflict", "lost-store"])
def test_a_missing_unreadable_or_conflicting_row_suspends(toolbox, monkeypatch, damage):
    requests = prepare(port())
    if damage == "absent":
        journal.forget(TASK)
    elif damage == "conflict":
        with journal._connection(write=True) as connection:
            connection.execute("UPDATE operation_journal SET request_fingerprint='other'")
    elif damage == "lost-store":
        settings.db_path.unlink()
    with restarted() as recovered:
        if damage == "unreadable":
            with journal_fault(monkeypatch, READ), SUSPENDED:
                recognize(recovered, requests)
        else:
            with SUSPENDED:
                recognize(recovered, requests)
            with SUSPENDED:
                prepare(recovered, no_render)
    assert toolbox.submissions == []


def test_a_damaged_retained_input_suspends(toolbox):
    prepare(port())
    for path in settings.data_dir.glob("jobs/**/call-input-*"):
        path.write_text(path.read_text().replace("fixture", "another"))
    with restarted() as recovered, SUSPENDED as suspended:
        prepare(recovered, no_render)
    assert suspended.value.reason == "recognition_input_unreadable"


# -- uncertainty, waiting and cancellation in a running job ------------------


def test_a_lost_response_suspends_and_recovery_reads_the_same_operation(toolbox):
    toolbox.lose_submit_response = True
    requests = prepare(port(), elements=ELEMENTS[:1])
    with SUSPENDED as suspended:
        recognize(port(), requests)
    assert suspended.value.reason == "submission_unresolved" and row().state == "unresolved"

    with restarted() as recovered:
        (observation,) = recognize(recovered, prepare(recovered, no_render, ELEMENTS[:1]))
    assert toolbox.submissions == [observation.operation.operation_id]


def test_a_full_queue_is_asked_again_under_the_same_identity(toolbox):
    toolbox.refusals = 3
    (request,) = prepare(port(), elements=ELEMENTS[:1])
    (observation,) = recognize(port(), [request])
    assert toolbox.attempts == [observation.operation.operation_id] * 4
    assert len(toolbox.submissions) == 1 and row().state == "finished"


def test_the_intervals_between_refused_attempts_grow_up_to_a_limit(toolbox, monkeypatch):
    toolbox.refusals = 5
    monkeypatch.setattr(adapter, "MAX_REFUSED_RETRY_SECONDS", 0.004)
    pauses = []

    async def pause(_self, seconds):
        pauses.append(seconds)

    monkeypatch.setattr(JobIdentifiedRecognitions, "_pause", pause)
    recognize(port(), prepare(port(), elements=ELEMENTS[:1]))
    assert pauses[:5] == [0.001, 0.002, 0.004, 0.004, 0.004]


def test_a_queue_full_until_the_end_of_the_wait_suspends_and_recovery_only_reads(toolbox, monkeypatch):
    # Only the pauses spend the wait, so the attempts do not depend on the machine.
    clock = [0.0]

    async def pause(_self, seconds):
        clock[0] += seconds

    monkeypatch.setattr(JobIdentifiedRecognitions, "_pause", pause)
    monkeypatch.setattr(adapter, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(adapter, "REFUSED_RETRY_SECONDS", 1.0)
    monkeypatch.setattr(adapter, "MIN_SUBMIT_SECONDS", 10.0)
    toolbox.refusals = 10_000
    requests = prepare(port(), elements=ELEMENTS[:1])
    with SUSPENDED as suspended:
        recognize(port(timeout_seconds=50), requests)
    assert suspended.value.reason == "submission_attempt_refused"
    assert suspended.value.http_status == 503 and row().state == "submitted"

    attempts, toolbox.refusals = len(toolbox.attempts), 0
    assert attempts == 6  # at 0, 1, 3, 7, 15 and 31 s of the 50 s
    with restarted() as recovered, SUSPENDED as suspended:
        recognize(recovered, prepare(recovered, no_render, ELEMENTS[:1]))
    assert suspended.value.reason == "operation_not_found"
    assert len(toolbox.attempts) == attempts and toolbox.submissions == []


@pytest.mark.parametrize("refusal", [
    {}, {"admission_committed": True, "refusal_stage": "pre_admission"}, {"admission_committed": False},
])
def test_another_503_is_uncertain_and_not_repeated(toolbox, refusal):
    toolbox.refusals, toolbox.refusal = 1, refusal
    with SUSPENDED as suspended:
        recognize(port(), prepare(port(), elements=ELEMENTS[:1]))
    assert suspended.value.reason == "submission_unresolved"
    assert len(toolbox.attempts) == 1 and row().state == "unresolved"


def test_a_job_cancelled_while_the_queue_is_full_stops_asking(toolbox):
    toolbox.refusals = 10_000
    requests = prepare(port(), elements=ELEMENTS[:1])
    with pytest.raises(ToolboxOperationCancelled):
        recognize(port(cancelled=lambda: len(toolbox.attempts) >= 2), requests)
    assert len(toolbox.attempts) == 2 and toolbox.submissions == []


def test_a_journal_that_cannot_record_the_intent_sends_nothing(toolbox, monkeypatch):
    requests = prepare(port(), elements=ELEMENTS[:1])
    with journal_fault(monkeypatch, COMMIT), SUSPENDED:
        recognize(port(), requests)
    assert toolbox.submissions == [] and row().state == "reserved"


def test_the_end_of_the_local_wait_is_not_the_end_of_the_operation(toolbox, monkeypatch):
    toolbox.pending_reads = 10_000
    requests = prepare(port(), elements=ELEMENTS[:1])
    with monkeypatch.context() as patch:
        # Only the pauses between two reads spend the wait.
        ControlledWait(patch, toolbox)
        patch.setattr(adapter, "MIN_SUBMIT_SECONDS", 0.0)
        with SUSPENDED as suspended:
            recognize(port(timeout_seconds=0.05), requests)
    assert suspended.value.reason == "operation_wait_timeout" and row().state == "submitted"

    toolbox.pending_reads = 3
    with restarted() as recovered:
        recognize(recovered, prepare(recovered, no_render, ELEMENTS[:1]))
    assert len(toolbox.submissions) == 1


def test_cancelling_the_job_cancels_the_operation_at_its_authority(toolbox):
    toolbox.pending_reads = 10_000
    requests = prepare(port(), elements=ELEMENTS[:1])
    with pytest.raises(ToolboxOperationCancelled):
        recognize(port(cancelled=lambda: bool(toolbox.submissions)), requests)
    assert toolbox.cancelled == {row().operation_id}


def test_a_cancelled_job_submits_nothing(toolbox):
    requests = prepare(port(), elements=ELEMENTS[:1])
    with pytest.raises(ToolboxOperationCancelled):
        recognize(port(cancelled=lambda: True), requests)
    assert toolbox.submissions == [] and row().state == "reserved"


def test_a_suspension_reaches_the_caller_and_wins_over_another_failure(toolbox):
    requests = prepare(port())
    damaged = replace(requests[0], input=replace(requests[0].input, byte_size=1))
    journal_row = row(requests[1])
    with journal._connection(write=True) as connection:
        connection.execute("DELETE FROM operation_journal WHERE slot=?", (journal_row.slot,))
    with SUSPENDED:
        recognize(port(), [damaged, requests[1]])


# -- terminal outcomes -------------------------------------------------------


@pytest.mark.parametrize(("final", "error", "kind", "code"), [
    ("failed", {"code": "provider_timeout"}, "failure", "provider_timeout"),
    ("cancelled", None, "cancelled", "operation_cancelled"),
])
def test_a_terminal_failure_is_observed_and_not_retried(toolbox, final, error, kind, code):
    toolbox.final, toolbox.error = final, error
    (observation,) = recognize(port(), prepare(port(), elements=ELEMENTS[:1]))
    assert (observation.outcome.kind, observation.outcome.code) == (kind, code)
    assert row().state == final and len(toolbox.submissions) == 1


def test_a_failure_whose_code_says_uncertain_suspends(toolbox):
    toolbox.final, toolbox.error = "failed", {"code": "operation_outcome_uncertain"}
    with SUSPENDED as suspended:
        recognize(port(), prepare(port(), elements=ELEMENTS[:1]))
    assert suspended.value.reason == "unconfirmed_result"


def test_an_answer_outside_the_contract_is_a_provider_defect(toolbox):
    toolbox.document = {**recognition("x"), "candidates": []}
    with pytest.raises(ToolboxProviderOutputInvalid):
        recognize(port(), prepare(port(), elements=ELEMENTS[:1]))


# -- the crop's bytes (S5) ---------------------------------------------------


@pytest.mark.parametrize("change", [
    {"content": IMAGES["formula-b"]}, {"byte_size": 1}, {"media_type": "image/jpeg"}, {"sha256": "0" * 64},
])
def test_bytes_that_differ_from_the_declared_input_are_never_sent(toolbox, change):
    (request,) = prepare(port(), elements=ELEMENTS[:1])
    damaged = replace(request, input=replace(request.input, **change))
    with pytest.raises(RecognitionInputMismatch):
        recognize(port(), [damaged])
    assert toolbox.stored == set() and toolbox.submissions == []


def test_a_crop_must_be_an_image():
    with pytest.raises(RecognitionInputMismatch):
        RecognitionInput.declare(b"%PDF-1.7")


def test_a_store_that_answers_another_digest_stops_the_submission(toolbox, monkeypatch):
    requests = prepare(port(), elements=ELEMENTS[:1])

    async def upload(_self, _path):
        return "sha256:" + "0" * 64

    monkeypatch.setattr(adapter.ToolboxArtifactClient, "upload", upload)
    with SUSPENDED as suspended:
        recognize(port(), requests)
    assert suspended.value.reason == "recognition_input_digest_mismatch"
    assert toolbox.submissions == [] and row().state == "reserved"


def test_retained_inputs_do_not_make_a_job_resumable_and_go_with_it(toolbox):
    prepare(port())
    assert job_checkpoint.inspect_resumability(TASK) == "absent"
    job_checkpoint.clear(TASK)
    assert port().retained(command().call.call_id, "formula-a") is None


# -- one local wait for every call -------------------------------------------


class ControlledWait:
    """The adapter's clock and timeouts, moved only by what each answer costs."""

    def __init__(self, monkeypatch, toolbox, **seconds):
        self.now = 0.0
        self.seconds = seconds
        self.allowed: dict[str, float] = {}
        monkeypatch.setattr(adapter, "time", SimpleNamespace(monotonic=lambda: self.now))
        monkeypatch.setattr(
            adapter, "asyncio", SimpleNamespace(timeout=self._timeout, sleep=self._sleep)
        )
        monkeypatch.setattr(adapter, "MIN_SUBMIT_SECONDS", 10.0)
        toolbox.spend = self._spend

    def _timeout(self, seconds):
        self._left, self._scope = seconds, asyncio.timeout(None)
        return self._scope

    async def _sleep(self, seconds):
        self.now += seconds

    async def _spend(self, call):
        self.allowed[call] = self._left
        cost = self.seconds.get(call, 0.0)
        if cost < self._left:
            self.now += cost
            return
        self.now += self._left
        self._scope.reschedule(asyncio.get_running_loop().time())
        await asyncio.Event().wait()


@pytest.mark.parametrize("slow,state,submissions", [
    ("artifacts", "reserved", 0),
    ("submit", "submitted", 1),
    ("status", "submitted", 1),
    ("result", "submitted", 1),
])
def test_a_slow_call_ends_with_the_wait_and_keeps_the_identity(
    toolbox, monkeypatch, slow, state, submissions
):
    requests = prepare(port(), elements=ELEMENTS[:1])
    reserved = row().operation_id
    with monkeypatch.context() as patch:
        wait = ControlledWait(patch, toolbox, **{slow: 10_000.0})
        with SUSPENDED as suspended:
            recognize(port(timeout_seconds=100), requests)
    assert suspended.value.reason == "operation_wait_timeout" and wait.now == 100
    assert row().operation_id == reserved and row().state == state
    assert len(toolbox.submissions) == submissions

    toolbox.spend = _no_time
    with restarted() as recovered:
        (observation,) = recognize(recovered, prepare(recovered, no_render, ELEMENTS[:1]))
    assert toolbox.submissions == [observation.operation.operation_id] == [reserved]


def test_each_call_gets_only_what_the_earlier_ones_left(toolbox, monkeypatch):
    requests = prepare(port(), elements=ELEMENTS[:1])
    wait = ControlledWait(monkeypatch, toolbox, artifacts=40.0, submit=30.0, status=20.0, result=5.0)
    recognize(port(timeout_seconds=100), requests)
    assert wait.allowed == {"artifacts": 100, "submit": 60, "status": 30, "result": 10}
    assert wait.now == 95 and row().state == "finished" and len(toolbox.submissions) == 1


def test_calls_that_fit_alone_do_not_outlive_the_wait_together(toolbox, monkeypatch):
    requests = prepare(port(), elements=ELEMENTS[:1])
    wait = ControlledWait(monkeypatch, toolbox, artifacts=40.0, submit=40.0, status=40.0)
    with SUSPENDED as suspended:
        recognize(port(timeout_seconds=100), requests)
    assert suspended.value.reason == "operation_wait_timeout" and wait.now == 100
    assert row().state == "submitted" and len(toolbox.submissions) == 1


def test_a_submission_is_not_started_at_the_end_of_the_wait(toolbox, monkeypatch):
    requests = prepare(port(), elements=ELEMENTS[:1])
    with monkeypatch.context() as patch:
        ControlledWait(patch, toolbox, artifacts=91.0)  # 9 s left of the 10 s a submission needs
        with SUSPENDED as suspended:
            recognize(port(timeout_seconds=100), requests)
    assert suspended.value.reason == "operation_wait_timeout"
    assert toolbox.attempts == [] and row().state == "reserved" and row().submitted_at is None

    toolbox.spend = _no_time
    with restarted() as recovered:
        recognize(recovered, prepare(recovered, no_render, ELEMENTS[:1]))
    assert len(toolbox.submissions) == 1


@pytest.mark.parametrize("poll", [0.001, 5.0], ids=["before-another-read", "no-time-for-another-read"])
def test_a_job_cancelled_at_the_end_of_the_wait_still_cancels_the_operation(toolbox, monkeypatch, poll):
    toolbox.pending_reads = 10_000
    requests = prepare(port(), elements=ELEMENTS[:1])
    wait = ControlledWait(monkeypatch, toolbox, status=99.5)  # half a second left
    monkeypatch.setattr(adapter, "_poll_seconds", lambda *_args: poll)
    with pytest.raises(ToolboxOperationCancelled):
        recognize(port(cancelled=lambda: "status" in wait.allowed, timeout_seconds=100), requests)
    assert wait.now == 99.5 and toolbox.cancelled == {row().operation_id}


def test_a_cancel_request_without_an_answer_has_its_own_limit(toolbox, monkeypatch):
    async def no_answer(call):
        if call == "cancel":
            await asyncio.Event().wait()

    toolbox.spend = no_answer
    monkeypatch.setattr(adapter, "CANCEL_REQUEST_SECONDS", 0.05)
    requests = prepare(port(), elements=ELEMENTS[:1])
    with pytest.raises(ToolboxOperationCancelled):
        recognize(port(cancelled=lambda: bool(toolbox.submissions), timeout_seconds=3600), requests)


def test_an_answer_in_slow_pieces_does_not_outlive_the_wait():
    """An HTTP timeout is per phase, so every piece in time would keep a call open."""
    async def trickle():
        while True:
            await asyncio.sleep(0.001)

    with SUSPENDED as suspended:
        run_sync(adapter._within(adapter.time.monotonic() + 0.02, trickle))
    assert suspended.value.reason == "operation_wait_timeout"
