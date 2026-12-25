# F9: suspend recovery when retained outcome evidence is missing

Contract reference: `c5f75142383c1b9c0ce7a62aa76cb4a7fa34d298`, human
ratification decision 4. This change does not activate durable operations,
authority verification or ADR-0040 enforcement, declare release gates, or
qualify a deployment. Deduplication remains bounded by retention; no UUIDv7,
retention watermark, new service or permanent expired-identity index is added.

A pending job can retain its upload and a usable media checkpoint after the
Toolbox has removed an extraction's outcome marker. Before this correction,
restart recovery could POST the extraction again with the old operation ID.
If the Core journal had also expired, it could allocate a fresh ID. Either
path could execute the provider again after the ratified window.

## Recovery and a new execution

The worker marks jobs reconstructed from durable requests as automatic
recovery. The stored request cannot turn this flag off. Its execution context
propagates through the pipeline and the worker's executor threads. A newly
submitted job has a distinct task ID and remains a new execution.

During automatic recovery:

- The journal reservation atomically requires the existing slot correlation.
  Missing, expired, unreadable or conflicting correlation suspends recovery;
  it never allocates an operation ID.
- An identified capability can only GET its retained result at the first
  configured endpoint with the journal's original expected authority. The
  response must confirm authority, operation, capability/version, provider,
  candidate contract profile and successful result. A conflicting task echo
  is refused; the current strict response does not require that echo.
- A missing/expired result or marker (404/410), a pending result, an outage,
  unverified authority, substitution or malformed answer suspends recovery.
  No retry, provider degradation, failover or new admission follows the read.
- A GET preflight followed by an ordinary execution POST is deliberately
  excluded: pruning between those requests could make that POST a new
  admission. No POST capable of executing the recovered capability is sent.
- Content-addressed, unidentified artifact staging remains available for the
  existing verified extraction path. Other REST submissions are refused.

A job of the commitment pilot may go further, with a proof: see
[A pilot job goes on to the delivery](#a-pilot-job-goes-on-to-the-delivery).

### The one submission a recovery may make

Identified formula recognition (`backend/services/identified_recognition.py`,
#1068) runs on the durable profile, whose client does not consult the automatic
recovery scope. Its adapter is therefore the guard, and the journal row decides:

| Row | Allowed during recovery |
| --- | --- |
| `reserved`, with no `submitted_at` | One `:submit`, with the original identity, authority and command |
| `submitted`, `started`, `unresolved`, `cancel_requested` or terminal | `status` and `result` reads, polled within the local wait; no new POST |
| Absent, unreadable or conflicting | Nothing: the run suspends |

The submission intent is committed before the first byte leaves, so the first
row is positive proof that nothing was sent. It is the only exception to the
rules above within the processing; absence still never authorizes admission. The crop and its
original binding are retained with the job's checkpoints before any identity is
reserved, and a recovery that finds neither suspends without rendering again,
unless the proof below covers the call.
A formula that has no crop has no call: the preparation retains the reason with
the same integrity checks, and the recovery goes on without reading it.

The run that sent a command may repeat it, under the same identity, only after
a refusal **before admission** (503 with `admission_committed: false` and
`refusal_stage: pre_admission`, for example a full queue), which proves that the
attempt wrote nothing. It repeats at growing intervals within the one local wait
and then suspends. Any other uncertain answer (a lost response, another 503) is not
sent again: the run reads the operation under the same identity and at the same
authority, with what is left of the wait. A `404` suspends, because the command may
still be admitted. A recovery
never repeats what an earlier run sent: its row already says `submitted`.

The local wait of a formula is `TOOLBOX_TIMEOUT_SECONDS` for all its calls
together: storing the crop, `:submit`, `status` and `result`. Each call gets only
the time that is left, whatever its own HTTP timeout is. What the end of the
wait leaves behind depends on when it comes:

| The wait ends | Row | Recovery |
| --- | --- | --- |
| before `:submit` | `reserved` | makes the one submission |
| during or after `:submit` | `submitted`, same identity | only reads |

A `:submit` cut short may never have been sent, and a recovery could then only
suspend again. The adapter therefore starts no `:submit`, first or repeated,
with less than 30 seconds left (`MIN_SUBMIT_SECONDS`), so a
`TOOLBOX_TIMEOUT_SECONDS` of 30 or less submits nothing.

The request to cancel the operation of a cancelled job is outside this wait. It is
sent once, with its own total limit of 30 seconds (`CANCEL_REQUEST_SECONDS`), so
a job cancelled at the end of the wait still frees its place in the Toolbox.

Before the first write, the adapter checks that the Toolbox accepts durable
submissions by sending a `:submit` without an operation identity, which the
Toolbox refuses before reading the command. This is a stopgap until the Toolbox
publishes whether `:submit` is enabled.

Only a job of the [logical commitment pilot](logical-commitment-pilot.md), off by
default, uses this adapter.

### A pilot job goes on to the delivery

For most jobs a missing journal row says nothing: the call may never have been sent, or
its row may have expired. A job of the pilot can tell. While its lineage is within
its seven days, no row of the job is deleted, and every identified call writes its row
before anything is sent. The lineage and the journal are in the same `history.db`
and are read in the same transaction. So a missing row is a call that was never
sent, and the job may make it. The table covers the document's processing; the
delivery follows [its own rule](#the-delivery-is-outside-the-recovery), the same as in
any other job:

| Call of a recovered pilot job | Allowed |
| --- | --- |
| Identified, already sent | Reads only. An operation still running is polled within `TOOLBOX_TIMEOUT_SECONDS` |
| Identified, `reserved` and never sent | One submission, same identity |
| Identified, no row, window proven | A new reservation and one submission |
| No identity, `idempotent` in its published contract (for example, a formula's conversion) | Executed again, as any job does after a network failure |
| No identity, not `idempotent` | Nothing: the run suspends |
| `math.recognize` without an identity | Never |
| Lineage missing, window ended or store unreadable | Nothing: the run suspends |

"One submission" is one command. The run that makes it follows the client's
ordinary rules: it repeats the command, under the same identity, only when the
answer proves that nothing was admitted.

The permission is one object that the service puts in the recovery
(`backend/services/recovery_permission.py`), after `enroll_job` finds the lineage
that was there before the interruption. The SDK infers nothing: the client, the
transport and the journal ask that object, and without it they refuse as
described above. The window is checked again in the transaction that reserves a call and in
the one that records its submission. The detections of heading gaps, layout and legacy
Unicode, skipped in other recoveries, run with it, so that the delivered files are the same.

Limits:

- A call that was sent and whose result cannot be read (`404`, `410`, a failure, another
  authority, or still running when the wait ends) suspends the job. It never gets a
  new identity, even when it is `idempotent`. This includes a process that ends
  between recording the submission and sending its first byte.
- A formula whose row exists but whose retained command was lost is not prepared again
  (`recognition_not_prepared`).
- A pilot job that was only in the queue has no lineage yet, so it suspends like any
  other queued job.
- Other jobs do not change.

Suspension is persisted as the existing local `error` status with an explicit
`recovery_required` reason, and the attempt is marked `interrupted`. This is
not a remote failure, cancellation or proof of physical drain. It stops the
existing polling UI and prevents another startup from automatically enqueuing
that job. Uploads, checkpoints and journal evidence are preserved at suspension
and remain subject to their existing bounded cleanup policies. This holds for the
first run as well as for a recovery, even when every journaled operation had
already finished; a cancellation that arrives first keeps its own cleanup, but
the journal rows stay until the sweep retires them: they say how each remote
operation ended. A pilot job keeps its rows until then even when it completes.

A cancellation asks the Toolbox to cancel only what may be active: a call that was
never sent and one that already ended are left out.

To request a new execution, the caller explicitly submits a **new job** using
the existing submission flow. The old task/operation is not silently reset,
rebound or assigned a replacement identity. This change adds no same-task
operator override or reconciliation UI.

### The delivery is outside the recovery

The rules above cover the document's processing. The delivery that follows (the
exports, the PDF/UA audit and the audio) starts again from the finished document
and may repeat its idempotent calls, each under the identity and at the
authority its journal row records. What cannot be settled there suspends the job
in TXT and HTML and leaves an optional format out with a warning. This holds for
a pilot job too: the permission above ends with the processing, and a delivery
call already sent is asked again under the same identity. The reasons
and the limits are in
[ADR-0020](adr/0020-job-resumption-and-operation-journal.md#delivery-of-a-resumed-job).

## Availability limits

Conservative suspension also applies to recovered legacy operations whose
original authority cannot be verified, and to a previously unattempted slot
for which recovery has no durable correlation. This includes queue recovery:
a missing row cannot prove that a prior identity was never expired. New legacy
submissions keep the existing default-off behavior; automatic recovery does
not infer permission for a fresh execution from a missing record.

Outside the pilot, non-terminal retained operations suspend rather than poll or acquire work.
Only the first configured endpoint is read; routing to another endpoint that
might host the same authority remains outside this change. Reference-only
results remain limited by the Toolbox's current result endpoint. No automatic
reconciliation policy, dispatcher, retention scheduler, provider/model policy,
operator authorization API or retention-window negotiation is introduced.

## Regression evidence

`tests/test_automatic_recovery.py` exercises `recover_pending_jobs`, its actual
worker callback, service, checkpoint loader, extractor and SDK with mocked
Toolbox HTTP outcomes. The normative cases require **zero execution POSTs**:

| Retained evidence | Result | Provider delta |
| --- | --- | --- |
| Payload and marker | GET 200, reuse result | 0 |
| Payload expired, marker retained | GET 410, suspend | 0 |
| Marker expired | GET 404, suspend | 0 |
| Journal expired | Suspend before allocating an ID or reading a result | 0 |

Additional cases cover wrong authority/result, outage, pending state, legacy
correlation, preservation across repeated recovery, explicit new submission,
UUID-allocation refusal and context propagation into executor threads.
`libs/sdk/tests/test_automatic_recovery.py` covers read errors without retries
or independent-endpoint fallback, direct transport bypass and concurrent scope
isolation. `tests/test_recovery_permission.py` covers the pilot's table, its proof and
its limits. Existing journal, worker/checkpoint, cancellation, SDK and architecture
checks remain applicable; complexity ceilings only decrease.

### Planned operations and exception propagation

The focused independent review found that an operation reached from a nominal
plan had a different failure path from initial extraction. `ExecutorAgent`
caught `ToolboxRecoveryRequired` as an ordinary handler exception, recorded a
failed method attempt, requested an alternative-method replan, wrapped it in
`RuntimeError`, then converted that exception into a failed step. The service
and worker could no longer recognize and persist the recovery suspension.

Both executor boundaries now propagate the original exception before recording
an attempt, failed step or replan request. Agno 3.0.5 also defaults to skipping
escaping step exceptions, so these steps explicitly use `on_error="fail"` with
zero retries. Ordinary method failures still follow the existing failed-result
and replanning path. No recovery exception or replacement result is synthesized.

The resulting chain is the planned handler, `remote_operation`, the journal's
existing-correlation reservation, SDK retained-result read, both executor
boundaries, service evidence-preserving cleanup, and the worker's persisted
`error`/`recovery_required` status with an `interrupted` job attempt. A result
read consumes neither a method attempt nor a journal submission attempt.
Unresolved journal entries and conservative physical reservations remain
unresolved; suspension is not evidence of remote completion or drain.

The added regressions run a real planned `norm-fix` operation with `human-review`
available, through the restart worker, service, pipeline, handler, SDK and
SQLite journal. They cover 404, 410, outage, legacy unverified correlation and
an unattempted slot in both processing and queued jobs. They require no
alternative, replan, new submission or identity; unchanged method/submission
attempt counts and physical accounting; preserved checkpoints, upload and
journal; and no second enqueue after persisted suspension. A direct public
executor regression verifies the exception instance survives the Agno workflow.

Legacy jobs reconstructed at startup still suspend if their retained outcome
cannot be verified. Queued jobs that never started, including those with no
checkpoint or journal row, are also reconstructed in recovery mode and suspend
at the first operation without durable correlation. This conservative
availability cost predates the executor fix: absence cannot distinguish an
unattempted operation from an expired identity. The fix makes planned operations
obey that same policy. Newly submitted jobs keep the existing defaults and can
create their own identities. No migration, same-task override, or change to
SQLite-first, observe, durable-off or bounded retention is introduced.

Run focused tests through the machine-wide lock, with one pytest process:

```sh
test-heavy uv run --locked --extra dev pytest -n 0 tests/test_automatic_recovery.py
test-heavy uv run --locked --extra dev pytest -n 0 libs/sdk/tests/test_automatic_recovery.py
```

These committed tests are regression evidence, not homologation or E2E.
The focused local TCP investigation reused the earlier Toolbox source
(`5d79b48`), deterministic counted provider and native SQLite 3.54.1, with
Core/SDK/worker code from this PR. All **10 cases passed** against a separate
single-worker Uvicorn process over loopback: retained result, payload expiry,
marker expiry, marker plus journal expiry, and default retention with an
eight-day-old checkpoint, each through initial extraction and a planned method
with an available alternative. Every case observed `provider_delta=0`, no new
execution POST and persisted suspension. The successful-result control stops
deliberately after retrieval, before downstream models/export/delivery; the
planned TCP method uses the same extraction capability, while the committed
regression uses the actual normalization handler.

## Process-crash evidence (#900)

[tests/test_core_process_recovery.py](../tests/test_core_process_recovery.py)
covers the process-crash boundary this document leaves pending, under the same
policy. A Core subprocess reaches `document.structure.extract` with the
journal's operation id and bound authority; the Toolbox answers and retains the
result; the process is killed with `SIGKILL` where it is about to commit the
manifest checkpoint, so the answer is available while the Core has confirmed no
progress.

A second OS process resumes the same task in automatic recovery. It reads the
retained result at the original authority under the original operation id
(`X-Acessilia-Expected-Authority-Id`, fresh attempt id), sends no admission and
executes no provider again. The media checkpoint the killed process committed
is kept unchanged, the journal keeps its one row, and the rebuilt manifest is
the one the extraction answered. The run then suspends with a documented
reason, because the next work has no durable correlation: recovery still never
invents an identity. The differential fake's request log, headers, executions
and reads are the transport evidence; the harness and its recorded references
are unchanged.

This is one fault placement with one killed process. Reboot, power loss,
concurrent interruption patterns, other operations and the wider campaign
remain pending, as does qualifying a SQLite build at or above the ratified
floor in the image: the test assumes a qualified build, exactly as
`tests/conftest.py` does for the suite's journal tests.

Local scripts, JSON results and logs are in `/tmp/f9-independent-review` and
are not CI dependencies. The local investigation establishes the focal real TCP
transport path; #900 adds one abrupt process death to it. Reboot, power loss,
external provider behavior, end-to-end delivery and production storage
qualification remain pending.
