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
- Correcting the configuration does not bring a suspended job back. It keeps the
  upload, the checkpoints and the journal for their usual time, and ends in the
  `error` status. A new execution is a
  [new submission](f9-automatic-recovery.md#recovery-and-a-new-execution). Before a
  restart, check both options if a pilot job is in progress.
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
  be proven suspends (`recovery_required`) instead of submitting again.
- The recovery window is seven days from the creation of the job's lineage. After
  it, the resumption reads `expired` and applies nothing.
- It does not cover restoring a backup of the database.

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

## Other effects

- The job neither reads nor writes the whole-document cache, because a cache hit
  proves no decision.
- The operation journal of a job that did not finish is kept until its seven days
  end.
- The periodic cleanup removes the content of expired lineages. It drops a job's
  pointer only when the lineage was collected and neither the job's record nor a
  checkpoint exists. It frees no capacity at the Toolbox.

How a resumed job treats each remote operation is in
[Automatic recovery](f9-automatic-recovery.md).
