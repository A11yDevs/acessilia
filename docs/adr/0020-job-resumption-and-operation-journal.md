# Resuming a job from its durable checkpoint

- **Status:** Accepted
- **Date:** 2026-11-14
- **Components:** core, Toolbox (through the operation identifiers of ADR-0019)
- **Issues:** #407, #380, #409

<!-- ADR-0041-PROPOSAL C00 -->
> **Ratified disposition — 2026-12-06.** ADR-0041's direction and C01–C18
> reconciliation were ratified by the maintainer. This ADR remains Accepted for
> unaffected scopes and legacy/unselected jobs. The marked scopes are
> **superseded under ADR-0041** only for its explicitly adopted pilot profile;
> see [the ratified clause map](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020).
> Historical text is preserved. This neither activates a profile nor authorizes
> implementation; ADR-0041's prerequisites remain. A01–A05 were explicitly
> ratified separately on 2026-12-06; see ADR-0041 for source incorporation/version
> references. Ratification does not authorize PL-02 implementation.
<!-- /ADR-0041-PROPOSAL -->

## Context

A job interrupted by an API restart is lost. `recover_pending_jobs`
(`backend/api/worker.py`) marks a job left in `processing` as failed, naming
the stage it was on, and a long document restarts from zero if the user submits
it again. The Toolbox result cache only helps once a run has finished, and a
retry after a restart used a new `operation_id`, so the Toolbox could not join
the work it had already done.

<!-- ADR-0041-PROPOSAL C01 -->
> **C01 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only the replay-safety conclusion; identifier ownership remains.
<!-- /ADR-0041-PROPOSAL -->

ADR-0019 defined `task_id`, `operation_id` and `attempt_id`, made the Toolbox
join a known operation, and left the core's durable journal to this issue. All
capabilities the document pipeline calls are idempotent (`execution.idempotent`
in the Toolbox contract, honoured by the SDK in #406); `dataset.sample` is the
only non-idempotent capability and the document pipeline does not call it.
Repeating an unfinished pipeline step is therefore safe; repeating a finished
one is only wasteful.

## Decision

### Checkpoints

<!-- ADR-0041-PROPOSAL C02 -->
> **C02 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only authority for the selected aggregate and its manifest/execution projections; unrelated phases remain.
<!-- /ADR-0041-PROPOSAL -->

The core must write one JSON checkpoint per pipeline phase, under
`DATA_DIR/jobs/<task_id>/checkpoints/`. The core writes them through the job's
`JobCheckpoints` port, which the service binds to the task id
(`FileJobCheckpoints`; [ADR-0016](0016-core-package.md), step 4):

| Phase | Written when | Holds |
|---|---|---|
| `media` | `media.inspect` returned (or degraded) | the inspection and its configuration |
| `manifest` | structural extraction passed the page limit, then as each enrichment object completes | the extracted manifest, kept current with the objects already finished |
| `enriched` | the enrichment steps finished | the enriched manifest |
| `plan` | a plan was built | the plan, the comparison, the manifest it was built from, the gate decision and the replan count |
| `execution` | after every plan step | the working manifest, the step results so far and `replan_required` |

<!-- ADR-0041-PROPOSAL C03 -->
> **C03 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only failure/recovery disposition for the pilot; version/hash validation stays required.
<!-- /ADR-0041-PROPOSAL -->

A checkpoint must carry a schema version and the SHA-256 of its payload. It must
be replaced atomically, so a process killed mid-write leaves the previous
version, never a truncated one. A checkpoint from another version, with a
mismatched hash, or unreadable must not be used to resume; it is logged and the
job fails as it does today rather than continuing on data this build cannot
read.

Checkpoints exist only inside a job. The benchmark and the CLI call the
orchestrator without a task id and write none, keeping their behaviour
unchanged.

<!-- ADR-0041-PROPOSAL C04 -->
> **C04 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only automatic redo and warning-based adoption; binding checks remain and committed facts are not erased.
<!-- /ADR-0041-PROPOSAL -->

A checkpoint is reused only under the configuration it was written in
(#549). Each phase records a digest of the configuration of the stages it
holds (`run_identity.STAGE_FIELDS`, the fields of the processing identity,
so no credential): the media inspection, then the extraction (fusion and
document options), the enrichment (the models and the vision options), the
plan (the availability gate), and the execution (all of them), each with the
Toolbox deployment and providers. The manifest checkpoint written during the
enrichment also holds the enrichment's stage, since it carries its progress.
The digests also cover the run's options outside its `CoreConfig`: the
orchestrator's planner options (for the plan and the execution) and dry-run
switch (for the execution), and the service's model revision
(`PROCESSING_MODEL_REVISION`, for the enrichment and the execution), which
the service declares on its checkpoint port. A resumed run whose
configuration changed redoes the first phase that holds a changed stage and
every phase after it, keeps the earlier ones, and logs which stages changed;
an identity missing one of the phase's stages, or unreadable, counts as a
change. One limit: the enrichment writes its progress into the manifest
checkpoint (#407), so after a change to the enrichment's stage (a model, for
example) the extraction runs again too; only the media inspection is kept. A
checkpoint written before these digests existed is reused with a warning, as
it was before.

<!-- ADR-0041-PROPOSAL C05 -->
> **C05 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only the ban on a new logical representation: same-DB domain tables are permitted, without duplicate authority.
<!-- /ADR-0041-PROPOSAL -->

The checkpoint payloads are the pydantic documents the pipeline already carries
(`ProcessingManifest`, `NominalPlan`, `PlanningComparison`, `ExecutionReport`
steps); no second representation is introduced.

### Recovery

<!-- ADR-0041-PROPOSAL C06 -->
> **C06 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only pilot recovery/re-enqueue eligibility and failure disposition; queue idempotence remains.
<!-- /ADR-0041-PROPOSAL -->

On startup, `recover_pending_jobs` must keep its rule for `cancelling` (the job
becomes `cancelled`) and for `queued` (the job is enqueued again). For a job left
`processing` it must:

1. re-enqueue the job when resumption is enabled
   (`JOB_RESUME_ON_RESTART`), the upload still exists, and every checkpoint is
   usable;
2. fail it as today, with the stage it was on, in every other case;
3. leave a job already back in the queue untouched, so a repeated recovery
   neither enqueues it twice nor invalidates its status and checkpoints.

<!-- ADR-0041-PROPOSAL C07 -->
> **C07 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only deletion on cancellation; preserve dependency-bound recovery evidence.
<!-- /ADR-0041-PROPOSAL -->

A recovered job waiting in the queue has no in-memory task yet. It must still be
cancellable: the cancellation removes its queue entry, upload and checkpoints,
and records the terminal status as it does for a queue-only job.

<!-- ADR-0041-PROPOSAL C08 -->
> **C08 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only the final unconditional state-clearing permission; shutdown is still not cancellation.
<!-- /ADR-0041-PROPOSAL -->

A graceful shutdown is not a cancellation. The API must mark the process as
shutting down before it stops the queue worker, and an interrupted job must keep
its `processing` record, upload, checkpoints and operation ids. The next startup
then resumes it. Only an explicit user cancellation clears that state.

<!-- ADR-0041-PROPOSAL C09 -->
> **C09 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only source of committed progress and pilot semantic freeze/fail-open continuation; valid plans and budget ownership remain.
<!-- /ADR-0041-PROPOSAL -->

A resumed run must restore the durable progress the job shows (stage, progress,
start time), skip the one-time confirmation e-mail, and let the orchestrator
load the latest phase and continue. It must not change the executor's
semantics: the plan binding is validated against the manifest it was planned
from, `max_retries=0` and the fail-open behaviour for a failed
`execute-obligation` stay, `complete-job` still refuses an open obligation, the
replan budget has one owner, and `run_blocking` still waits.

<!-- ADR-0041-PROPOSAL C10 -->
> **C10 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only automatic export re-run permission; physical publication/email stay outside the transaction and their limitations remain.
<!-- /ADR-0041-PROPOSAL -->

Delivery is not checkpointed. A resume after the pipeline finished re-runs the
local and Toolbox exports from the completed canonical document; every export is
idempotent. The confirmation e-mail is never re-sent. A crash between sending
the result e-mail and recording `email_delivery` can still duplicate it, as
before this ADR.

<!-- ADR-0041-PROPOSAL C11 -->
> **C11 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only unconditional terminal/cancel deletion and inherited seven-day pilot sweep.
<!-- /ADR-0041-PROPOSAL -->

Checkpoints must be removed when a job reaches a terminal state or is cancelled,
and swept by the periodic cleanup after the longest cache retention (7 days) so
a job that disappears without a terminal state does not leave data forever.

### Operation journal

<!-- ADR-0041-PROPOSAL C12 -->
> **C12 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only the unconditional provider-join/repetition inference; original correlation ownership remains.
<!-- /ADR-0041-PROPOSAL -->

The core must keep a durable mapping of `(task_id, logical slot)` to
`operation_id` in the same SQLite database as the job records. The registry must
reuse that id when the same logical call starts again, so a phase re-run after a
restart names the operation the Toolbox already knows and the Toolbox joins it
instead of running the provider twice (ADR-0019).

<!-- ADR-0041-PROPOSAL C13 -->
> **C13 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only expiry-driven repetition and unconditional deletion; identity-only operational correlation and Toolbox outcome ownership stay.
<!-- /ADR-0041-PROPOSAL -->

The journal stores identity only: the Toolbox owns the operation state and its
result. If the Toolbox no longer retains an operation, the repeat runs under the
same id, which is safe because the pipeline only names idempotent capabilities.
Rows are removed when the job ends and swept after 7 days otherwise.

The slots covered are the ones the core already names: the artifact upload, the
primary extraction and the secondary extraction. Extending coverage to other
Toolbox calls does not change this ADR.

### Delivery of a resumed job

*Note of 2026-12-24 (AEP-0002, task 12A-2): an exception to F9 for the delivery.*
F9 (`docs/f9-automatic-recovery.md`) runs a resumed job in the SDK's automatic
recovery mode, which admits no new Toolbox execution and suspends the job when
an operation cannot be settled. That mode keeps covering all of the document's
processing (`process()`). The delivery that follows (the exports, the PDF/UA
audit and the audio) runs outside it and may repeat a call. The exception holds
only there, and for these reasons together:

- the document is finished, and the delivery starts again from it;
- no model is called;
- every capability it calls is idempotent, which
  `tests/test_canonical_export_delivery.py` checks one by one;
- the repeat is the same operation. Each call has its own journal slot, derived
  from the capability, the content, the options, the provider and the cache
  policy, so the Toolbox joins or replays it while it retains it, and executes
  it again under the same id once it does not.

What the exception does not relax:

- A call is repeated only at the authority recorded for it. By default that is
  the configured address; with `TOOLBOX_VERIFY_AUTHORITY=true` it is the
  authority the Toolbox confirms before the call. When that authority is down,
  or another one answers, nothing is sent.
- In that case, or when the journal cannot be read or the answer is lost again,
  a resumed job suspends in TXT and HTML (`delivery_unsettled`) and keeps its
  document and its journal. An optional format is left out with a warning.
- TXT and HTML of the same document always ask the same thing. The PDF/UA file
  is not promised to be the same bytes twice, so its audit may be a new
  operation in the resumed job.
- The delivery's rows are settled when the job ends, not when the processing
  does: the finished ones are forgotten and the uncertain ones are kept for the
  cancellation and the sweep. An interrupted or cancelled job keeps all of them,
  and so does a job of the logical commitment pilot however it ends, until the sweep.

*Note of 2026-12-24 (AEP-0002, task 12B): the delivery begins with the assembly.*
The pages and the canonical document are assembled by
`document.canonical.prepare@1`, after the plan and before the exports. The
recovery mode now covers the pipeline (`execute()`) and ends with it, and the
assembly is the first phase of the delivery, with the same reasons, the same
journal and the same limits:

- its input is the finished run, whose execution checkpoint is saved, or a
  cached result; the plan, its effects and the pilot's acceptance are over, and
  the assembly reopens none of them;
- `document.canonical.prepare`, `math.convert` and `math.verbalize`, the three
  capabilities it calls, are idempotent, and no model is called. Each call is
  an operation of the job's journal, conversions included;
- a resumed job whose assembly gets no answer, or cannot read or confirm its
  operation, suspends with `delivery_unsettled`, as TXT and HTML do. Without a
  conversion the formula keeps its LaTeX, and the job goes on;
- a job resumed during the plan still admits no new execution, and a refusal
  there still suspends it.

Before, this phase ran inside the recovery mode: a job restarted after its plan
suspended whenever a formula still lacked a conversion. It now finishes, which
`tests/test_assembly_in_recovery.py` checks.

## Consequences

<!-- ADR-0041-PROPOSAL C14 -->
> **C14 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only latest-file/repeat-on-interruption assumptions for the pilot.
<!-- /ADR-0041-PROPOSAL -->

- Restarting the API during extraction, enrichment, planning or plan execution
  continues the document from the last checkpoint. A graceful shutdown keeps the
  job resumable instead of marking it cancelled. An interruption inside one
  phase repeats only that phase's unfinished calls; the enrichment steps persist
  each completed object, so a restart skips them, and every operation is
  idempotent.
<!-- ADR-0041-PROPOSAL C15 -->
> **C15 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only unconditional failure from file-checkpoint absence.
<!-- /ADR-0041-PROPOSAL -->

- A job without a usable checkpoint fails exactly as before, so the recovery
  message and the failure e-mail keep working for jobs killed before the first
  checkpoint.
- The checkpoint is one overwritten file per phase, not a growing history. Its
  size is the size of the manifest/plan it already holds; the cost is bounded by
  the number of plan steps.
<!-- ADR-0041-PROPOSAL C16 -->
> **C16 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only automatic return to old semantics; stopping scheduling does not downgrade recorded profiles.
<!-- /ADR-0041-PROPOSAL -->

- `JOB_RESUME_ON_RESTART=false` restores the old behaviour without a code
  revert.
<!-- ADR-0041-PROPOSAL C17 -->
> **C17 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only the pilot assumption of lost results and automatic provider repetition.
<!-- /ADR-0041-PROPOSAL -->

- A Toolbox restart still loses its in-flight operation results; the core keeps
  the id but the retry runs the provider again. No durable cross-process
  operation journal exists in the Toolbox, and this ADR does not claim one.
<!-- ADR-0041-PROPOSAL C18 -->
> **C18 — ratified 2026-12-06:** `Superseded by ADR-0041`
> ([Ratified direction](0041-pilot-logical-commitment.md#clause-reconciliation-with-adr-0020)),
> only for explicitly adopted pilot-profile jobs; no activation or implementation authorization. Scope: Only exclusive table count and unconditional cleanup; no second correlation journal is permitted.
<!-- /ADR-0041-PROPOSAL -->

- The journal adds one SQLite table to `history.db`; the checkpoints add one
  directory per job under `DATA_DIR`. Cleanup owns both.
- Compliance is checked by `tests/test_job_resume.py` (checkpoint integrity,
  recovery, executor continuation, restored progress and the journal reused
  across a simulated restart) and by the existing cancellation, queue and
  executor suites, which must pass unchanged.

## References

- #407 (this work), #380 and #409 (operation identifiers and cancellation,
  ADR-0019), #406 (retry only idempotent capabilities), #350 (local extraction
  deadline).
