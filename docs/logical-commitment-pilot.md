# Logical commitment pilot for formulas

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](logical-commitment-pilot.pt-br.md).

`LOGICAL_COMMITMENT_PILOT` (default `false`) makes a **new** job record each
formula recognition as a logical commitment: a decision, its effect and its
progress, in one SQLite transaction
([ADR-0041](adr/0041-pilot-logical-commitment.md), #1068). It is experimental.
Do not turn it on in production.

## What it needs

- A Toolbox that accepts durable submissions of `math.recognize@2`: durable
  storage configured and the asynchronous option on. Otherwise the job is refused
  before anything is written or submitted.
- The provider named by `TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER` (default `pp-formulanet`)
  served by that Toolbox at version 2, which for the default needs
  A11yDevs/acessilia-toolbox#339. The job is refused in the same way, both when it
  is created and before new calls are reserved. If the Toolbox stops serving the
  provider after the calls were reserved, the job suspends.
- `TOOLBOX_TIMEOUT_SECONDS` above 30. With less, no submission would ever start, so
  the job is refused in the same way.
- `PDDL_PLANNING_PROFILE=obligations@2.4`. The service does not start with the
  option and another profile.
- `PDDL_EXECUTE_DRY_RUN=false`. The default is `true`, which only simulates the plan:
  the job would end as done with no formula recognized. The service does not start
  with the option and a dry run, nor with an empty or unknown value here, with or
  without the pilot.
- `TOOLBOX_VERIFY_AUTHORITY=true`. The default is `false`, and then the result of a call
  sent before an interruption could not be read. The service does not start with the
  option and without it. Do not turn it off while any job is in progress: a resumed
  job outside the pilot would stop verifying the Toolbox in its new operations (#1281).

## When the option counts

It is read once, when the job is created. The job's record then keeps its mode.

- Turning the option off does not change a job that already has it.
- Turning it on does not enroll an older or resumed job.
- A pilot job needs `PDDL_PLANNING_PROFILE=obligations@2.4` until it ends, even with
  the option off. Resumed under another profile, it suspends before the pipeline
  starts (`commitment_planning_profile`), because that profile writes LaTeX without
  a commitment.
- It also needs `PDDL_EXECUTE_DRY_RUN=false` until it ends. Resumed under a dry run,
  it suspends before the pipeline starts (`commitment_dry_run`): no new Toolbox
  operation and no new effect.
  The same goes for `TOOLBOX_VERIFY_AUTHORITY=true` (`commitment_verify_authority`).
- Correcting the configuration does not bring a suspended job back. It keeps the
  upload, the checkpoints and the journal for their usual time, and ends in the
  `error` status. A new execution is a
  [new submission](f9-automatic-recovery.md#recovery-and-a-new-execution). Before a
  restart, check the three options if a pilot job is in progress.
- The reason of a suspension is in the service log and in the job's record, in the
  `recovery_required` field. The jobs API does not show it. The suspension also
  records the job's status and the interrupted attempt.
- A pilot job that cannot go on fails or suspends, with a reason. It never moves
  to the ordinary path.

## What it guarantees

- Each formula has at most one effect, even if the process ends at any point, the
  answer to a commit is lost or the job is resumed.
- The manifest and the checkpoint never hold a pilot LaTeX that is not committed.
  A checkpoint may be behind; the resumption applies the **recorded** effect again.
- Changing the provider or the agreement threshold before a resumption does not
  create a second effect.
- A reading of a formula that changed in the meantime is refused.
- A job interrupted after its first checkpoint goes on by itself to the delivery, within
  the limits of the next section. It makes only the calls
  it can prove were never sent, and those that may be repeated. Nothing already
  sent is sent again under another identity.
- A job cancelled before the last check of the transaction writes no decision, effect
  or progress, even if the operation had already finished. A request that arrives
  after that check lost the race: that one effect stays recorded. Nothing is
  delivered in either case.
- A formula is identified by its place and content in the document, not by the ID the
  job gives it. The same formula under another ID gets no second effect.
- An accepted effect that changes a formula leaves the rest of the document to a
  new plan, within `PDDL_MAX_DISCOVERY_REPLANS`. This is the same limit that the
  discoveries of the document spend. Without a replan left, only the replanning ends:
  the current plan goes on, and the job with it. When no goal is left, there is nothing
  to plan and the job completes.

## What it does not guarantee

- **There is no vision fallback.** The ordinary path asks the vision model when
  `math.recognize` gives no usable reading. That model has no identified operation,
  so a pilot job does not ask it: the formula keeps its text and the reason. **A
  pilot job may deliver fewer formulas with LaTeX.**
- A formula without a box on its page (`bbox`) is not submitted, because nothing
  would name its place reliably. It keeps its text and the reason `region_unavailable`.
- It covers only the LaTeX of formulas. Every other step works as before.
- A definite refusal (for example, a conflict or an expired window) fails the job.
  Nothing is delivered by the ordinary path.
- It is not exactly-once execution at the provider. A job whose submission cannot
  be proven suspends (`recovery_required`) instead of submitting again. This is so
  when the process ends during a call and the Toolbox no longer has its result, says it
  failed or does not know it.
- A job that was still in the queue when the service stopped suspends, as any other job.
- The proof does not hold for a pilot job created by a version that did not yet keep the
  operation journal until the window ends: it may have lost its rows when its pipeline
  finished. Upgrade to this version with no pilot job in progress.
- The recovery window is seven days from the creation of the job's lineage. After
  it, the resumption reads `expired` and applies nothing.
- An unfinished pilot job is never resumed from a backup of the database; see
  [Backup and restoration](#backup-and-restoration).

## Backup and restoration

A backup of `history.db` does not say what was sent after it: in a restored database,
a missing journal row no longer means that a call was never sent. An unfinished pilot
job therefore ends in the `error` status (`recovery_required: database_restored`), and
its document has to be submitted again. Its decisions, effects and journal stay for
consultation until the periodic cleanup. This holds **only for pilot jobs**: the others
follow [Automatic recovery](f9-automatic-recovery.md) as before.

1. **Back up**, with the service running or stopped:

   ```bash
   docker compose exec acessilia \
     python -m backend.database_backup backup /app/var/data/history-2026-12-24.db
   ```

   Do not copy `history.db` while the service runs: part of the data is still in the
   `-wal` file. The command writes one complete file, readable only by its owner, and
   never replaces an existing one; the destination's file system must support hard links.
   It is not an exact copy: it comes ready to be restored. The unfinished pilot jobs are already ended in the
   copy; the service's own database does not change. The copy holds job requests and
   token hashes, so keep it private. Move it to another machine: in the same volume it
   does not protect against the loss of the disk.
2. **Restore**: stop the service, move `history.db`, `history.db-wal` and
   `history.db-shm` away, and put the copy in the place of `history.db`. Keep the owner
   of the original file.
3. **If the copy did not come from the command** (a machine snapshot, a copied file),
   mark it before starting the service:

   ```bash
   docker compose run --rm acessilia python -m backend.database_backup mark-restored
   ```

   It refuses to run while the service runs, and it can be repeated.
4. **Start** the service.

**What is guaranteed.** The pilot repeats a call only with proof that it was never sent, or
that it may be repeated. When the proof is lost, as in a restoration, the job stops. It is a
cautious rule on what the service can prove, not a promise about what the provider ran.

**Limit.** The service does not notice a restoration by itself
([#1291](https://github.com/A11yDevs/acessilia/issues/1291)). If the copy came from
elsewhere and step 3 is skipped, a pilot job may be resumed on a proof that no longer
holds. In staging and production, pass the compose file with `-f`.

## The time a job declares

Before the first submission, the remaining work must fit in the window. The step
declares the longest time the configured limits allow:

```text
ceil(formulas / VISION_CONCURRENCY) x (2 x (TOOLBOX_RETRIES + 1) + 1) x TOOLBOX_TIMEOUT_SECONDS
```

Each formula may use every attempt to render its crop, every attempt to store it
and one wait for its operation. The wait already includes storing the crop, so the
account is an upper bound on purpose. With the defaults (2, 1 and 3600 s), an obligation
of up to 66 formulas fits in seven days. A larger one is refused with
`window_exceeded`; lower `TOOLBOX_TIMEOUT_SECONDS` to accept it.

A resumption repeats the account for the formulas still undecided, against the time
left in the window. It may therefore refuse a job that was accepted when it started.

## The envelope approved for 0.3.0

AEP-0002 and AEP-0003 were accepted with four points left for a later decision. The
maintainer approved them on 2026-12-26 as this page describes them
([#PRNUM](https://github.com/A11yDevs/acessilia/pull/PRNUM)):

| Point | Approved for 0.3.0 |
| --- | --- |
| Output semantics | An accepted recognition records one decision, one effect and one progress for its formula, in one transaction |
| Supported combination | One host, `obligations@2.4`, and `math.recognize@2` served by `pp-formulanet` |
| Numerical bounds | A seven-day window, and the account of the previous section: up to 66 formulas in an obligation with the defaults |
| Rollout and rollback | New jobs only, off by default, not for production. An enrolled job keeps its mode until it ends, and does not resume from a restored database |

Host reboot and power loss are outside the guarantee
([ADR-0044](adr/0044-recoverable-identified-operations.md)). This approval turns nothing
on and declares no gate met. A change to a value here needs a new decision, and repeats
the integrated run if that run has started.

## Other effects

- The job neither reads nor writes the whole-document cache, because a cache hit
  proves no decision.
- The operation journal of the job is kept until its seven days end, even when the job
  finishes or is cancelled.
- The periodic cleanup removes the content of expired lineages. It drops a job's
  pointer only when the lineage was collected and neither the job's record nor a
  checkpoint exists. It frees no capacity at the Toolbox.

How a resumed job treats each remote operation is in
[Automatic recovery](f9-automatic-recovery.md).
