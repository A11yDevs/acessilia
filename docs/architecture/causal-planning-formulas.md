# Causal planning pilot: formulas (#934, PRs 2, 3a, 3b, 3c-1, 3c-2, 3c-3a, 3c-3b, 3c-3c-1 and 3c-3c-2)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](causal-planning-formulas.pt-br.md)

The first family planned under the causal profile of [ADR-0037](../adr/0037-causal-planning-profile.md). The domain is composed from curated fragments ([ADR-0038](../adr/0038-domain-fragment-contract.md)), and the problem is projected from the observed formulas. **It is not wired into the runtime yet** ([#1012](https://github.com/A11yDevs/acessilia/issues/1012)): domain 2.4 stays the default, and only Fast Downward plans this problem.

## What changes against domain 2.4

In domain 2.4, `verbalize-formula` is one obligation per formula with two alternative methods, `mathml` and `latex-verbalizer`. The plan produces one of them, and the canonical build regenerates the rest outside the plan (`canonical-math` in the [inventory](causal-planning-inventory.md)).

In the pilot, there is no obligation. The goal is the delivery of each formula, and the planner composes the steps:

| Action | Fragment | Needs | Gives | Cost |
|---|---|---|---|---|
| `crop-formula-region` | `pdf.render@3` | `has-region` | `has-crop`; drops `has-region` | 5 |
| `recognize-formula` | `math.recognize@2` | `has-crop`, `awaits-math-reading` | `has-latex`; drops `has-crop`, `awaits-math-reading`, `has-mathml`, `has-speech` | 15 (`formula-recognizer`) |
| `read-formula-by-vision` | `vision.formula@1` | `has-crop` | `has-latex`; drops `has-crop`, `awaits-math-reading`, `has-mathml`, `has-speech` | 20 (`vision-description`) |
| `convert-formula-to-mathml` | `math.convert@2` | `has-latex` | `has-mathml` | 10 (`mathml`) |
| `verbalize-formula` | `math.verbalize@2` | `has-latex` | `has-speech` | 20 (`latex-verbalizer`) |
| `deliver-formula` | core, symbolic | `has-mathml`, `has-speech` | `formula-delivered` | 0 |
| `deliver-formula-degraded` | core, symbolic | `has-latex`, `degradation-allowed` | `formula-delivered` | 1000 |

- Conversion and verbalization are independent routes from LaTeX, as the real contracts are: `math.verbalize` reads LaTeX, not MathML.
- Both readers mirror the legacy step: the new LaTeX drops the MathML and speech of the old content (`invalidate_derived_results`), and a reading is recorded once, so it consumes the crop. A plan never reuses a result that a reading replaces.
- Rendering is its own action: the readers read the saved crop it makes, so recognition depends on `pdf.render` through the facts, not through a fixed sequence. Its cost is the same on every reading route, so it never decides between them.
- The costs are the legacy method costs (`DEFAULT_METHOD_COSTS`), so the two profiles stay comparable.
- With the pilot's costs, the degraded route never wins over a viable accessible one. That is a preference, not the authorization, which is policy (`degradation-allowed`).

The fragments are package data in `libs/core/src/acessilia_core/planning/domains/fragments/`. They are curated in the core until the Toolbox serves them ([acessilia-toolbox#221](https://github.com/A11yDevs/acessilia-toolbox/issues/221)).

## Facts and their evidence

`planning.causal_formulas.compile_formula_problem(manifest, offered=..., allow_degraded_delivery=...)` is a pure projection: no Toolbox call, no file read, no change to the manifest.

| Predicate | Evidence |
|---|---|
| `has-latex` | non-empty text that a recorded recognition accepted (`formula_recognition` by `math.recognize` or `vision`, while it is about the current content; see *Evidence validity*), or with LaTeX markup or `metadata.latex_markup` (`manifest.builder.formula_has_latex`) |
| `has-crop` | no LaTeX, a crop reference still about the formula (`metadata.region_crop_ref`, see *Evidence validity*), and no current final refusal by the vision reader |
| `has-region` | no LaTeX, no current crop, and a crop page and a usable provenance box in a renderable source (`enrichment.common.formula_region_evidence`) that the renderer has not refused for this source and region. A recorded failure (`formula_recognition_failure`) keeps it, as the step retries |
| `awaits-math-reading` | `has-crop` or `has-region`, and no current refusal by `math.recognize` (`metadata.formula_reading_refused`, about this source, content and crop) nor failure of its provider on that crop (`metadata.formula_reading_failed`) |
| `has-mathml`, `has-speech` | a non-empty text result that is still current for the formula's content (`formula_conversions.conversion_is_current`) |
| `degradation-allowed` | policy: the caller allows degraded delivery (`allow_degraded_delivery`, as the legacy `delivery-policy` does) and the snapshot cannot offer the full route. It does not depend on the initial LaTeX: recognition can produce it in the same plan, and the degraded action still requires `has-latex` |

A result is current when this core produced it for the formula's current content. The document's variables do not change it here: the assembly converts again what they mark (#1305). A result of unknown origin (the extractor, a legacy checkpoint) or one corrected outside the core is kept, as ADR-0036 keeps it. The presence of a key alone is not evidence.

A formula classified `unresolved` is left out, as the recognition step leaves it out: classification stays perception, in Python. So is a formula with no reading left: no LaTeX, and either a `text-layer` recognition record (every reader refused it, so it keeps its text layer) or a region the renderer refused with no crop. A reading that was produced is never this, whatever its markup. Both are reported `needs-review`.

## Catalogue snapshot and identity

`offered` is required. It holds the snapshot's `capability@version` refs. A fragment the snapshot does not offer, or offers at another version, is left out, so its actions do not exist for the planner. The full route (the fragments whose actions produce MathML or speech) is derived from the fragments. The result carries:

- the composed domain, with its fragment references and action bindings;
- the digest of the problem text, and the digest of every capability ref the snapshot offered, composed or not (not a hash of the whole catalogue: providers and the availability decision are a gate of #1012);
- the manifest's id, revision and digest: the projection is not injective, so two manifests can give the same problem text;
- the map from PDDL objects to element ids.

## Planned outcomes

The pinned Fast Downward job solves problems compiled from manifests:

- a formula without LaTeX is recognized, converted and verbalized, then delivered;
- a formula with LaTeX is not recognized;
- a formula whose results are all current is only delivered;
- a current result is reused, and only the stale one is redone;
- without `math.verbalize@2` in the snapshot, the formula is delivered degraded;
- a result recognition replaces is made again, not reused;
- without the full route, a formula without LaTeX is recognized, then delivered degraded; with a restrictive policy, it has no plan;
- a formula with no LaTeX and no possible crop has no plan;
- a formula without LaTeX is cropped once, then read by `math.recognize` rather than by the more expensive vision reader; once `math.recognize` refused it, the vision reader reads the same crop;
- a document without formulas has an empty plan.

## Planning (#934 PR 3a)

`planning.causal_engine.CausalPlanningEngine` plans this problem with Fast Downward, the profile's only backend. The profiles and their backends are named once, in `planning.profiles` (`obligations@2.4`, `causal@1`). The internal planner, or `both`, is refused when the engine is built (`UnsupportedPlanningProfile`), with no fallback.

- **The run.** `planning.fast_downward.run_fast_downward` is the one call both profiles share. It passes the driver's overall time and memory limits and reads the last plan file and the search statistics. At its timeout, it sends `SIGTERM` to the planner's whole process group and gives an adapter `CLEANUP_TIMEOUT_SECONDS` to stop and clean up; the Docker wrapper uses that window to stop, remove and confirm the absence of its named, per-run-labelled container; it refuses a name owned by another run and reports a surviving container after an ambiguous `docker start -a` status as infrastructure failure. It then sends `SIGKILL` even if the leader already exited, because a child can outlive it, and keeps the partial statistics. The search defaults to `astar(blind())`, the 2.4 backend's, so the controlled comparison of ADR-0037 runs the same search; it is a controlled baseline, not a performance choice. The limits (60 s, 2 GB) are provisional; #1009 fixes the definitive configuration. The 2.4 backend keeps its behaviour: it accepts only exit 0 with a plan, and a timeout or a failure to start raises the original exception.
- **Outcomes**, following Fast Downward's documented exit codes:
  - `solved`: exit 0 with a plan;
  - `solved-at-limit`: exits 1–3 with a plan, which only portfolios return. The plan is validated but not claimed optimal;
  - `unsolvable`: the task is proved unsolvable. That is exits 10 and 11, or exit 12 when a search known to be complete (`COMPLETE_SEARCHES`, no alias) reported an exhausted state space;
  - `search-incomplete`: exits 12 and 13 otherwise. The search ended without a plan, and that is no proof;
  - `resource-limit`: exits 20–24, or the process timeout;
  - `invalid-plan`: output that is not a valid plan of the problem;
  - `error`: anything else, including exits 30–37 (for example, a memory limit on macOS) and a planner that cannot start.

  A plan is returned only with `solved` or `solved-at-limit`, after the validator. A usage or configuration error raises instead: an unsupported backend, a missing planner, or an invalid snapshot. The result times compilation, search and validation apart.
- **The contract.** `planning.causal_plan.CausalPlan` (`schemas/causal_plan.schema.json`, `urn:a11y-devs:schema:causal-plan:1.0.0`). Each step names the action, the element ids it transforms, its binding and its cost. The binding is always stated: `capability@version`, or `null` for a symbolic action, taken from `ComposedDomain.bindings`. The plan carries the identity of its context:
  - the profile;
  - the manifest's id, revision and digest, as `CausalProblem` records them when it is compiled;
  - the composed domain and every fragment reference;
  - the snapshot digest, which covers every offered capability ref, not only the composed ones;
  - the problem's name and digest;
  - the planner configuration.

  `plan_sha256` is the digest of the concrete plan, everything but the time it was written, and `plan_id` is its short form. Two valid orders of the same actions are two plans. `NominalPlan` stays the 2.4 contract.
- **The independent validator.** `validate_causal_plan` is the trust boundary the executor will rely on. Whatever built the plan object, it checks the contract again: the schema, the profile, the indices, the total and the plan digest. It then checks that the identity is the problem's, and that the domain and problem texts match their digests. Next, it reads both texts (`planning.causal_pddl`) and replays the plan: binding, argument types, preconditions, effects (deletions, then additions) and cost of each step, then the goal and the total.
- **What the reader accepts.** It accepts the subset of `planning/domain-fragment@1` that a validated composition emits, and the problem form the compiler emits, and checks their invariants again: requirements, a type hierarchy without cycles, typed signatures, unique sections, and a goal of ground positive atoms. It rejects any other construction, and malformed text, with `CausalPddlError`. It is not a general PDDL validator.

## Closed loop (#934 PR 3b)

`execution.causal_loop.run_causal_loop` plans, executes and observes in rounds, within bounds.

- **Actions by binding.** `execution.causal_actions.CausalActionRegistry` is a read-only map from a capability binding (`capability@version`, version ≥ 1) to its handler, never from an action name. The production registry (`formula_action_registry`) holds:
  - `math.convert@2` and `math.verbalize@2`, through the same per-formula functions as the 2.4 methods (`convert_formula`, `verbalize_formula`);
  - with a `FormulaSource`, the crop actions: `pdf.render@3`, `math.recognize@2` and, with a vision reader, `vision.formula@1` (#934 PR 3c-2, *Recognition as an action*).

  A capability without a handler is not offered to the planner. A handler states an expected failure as its outcome: `failed` (no result) or `unavailable` (ADR-0007).
- **Execution.** `execution.causal_executor.execute_causal_plan` first passes the plan through `validate_causal_plan`, and runs nothing for a plan made for an older manifest (`stale-plan`). It then checks each step twice, against the observed state (`observe_formulas`, the compiler's projection, plus the problem's policy facts):
  - **before the call:** the step's preconditions must hold. An earlier step may have changed what the plan assumed; the step then calls nothing and ends as `precondition-not-observed`.
  - **after the call:** a capability step is confirmed when the representation atoms its action adds are observed and the ones it deletes are not. An action with no observable effect is never confirmed. A handler that reports success without the result ends as `effect-not-observed`. A delivery calls nothing, and records the formula's content revision.

  Each capability step runs inside the derived-write log, so a content change invalidates the old results (#840). An exception a handler raises is a defect (`error`), never a capability failure. Exceptions of the journal callback and of the observation propagate. The first unconfirmed step stops the run. Each step is journaled with the plan digest, and whether a handler was called (`on_step`).
- **MathML evidence is structural.** In both the compiler and the observation, `has-mathml` needs well-formed XML whose root is `<math>`, with the MathML namespace or none (`formula_conversions.is_mathml`). Document types and entity declarations are refused before parsing. MathML is not checked for equivalence to the LaTeX. Legacy text that is not MathML is converted again.
- **Rounds.** These rules are Python policy; what to call and in which order is the plan's:
  - a capability that could not serve leaves the catalogue snapshot for the rest of the job;
  - a capability that failed, or whose effect was not observed, spends its **failure budget** (`failure_budget` ≥ 1). The budget is per capability, across all the job's formulas, so one formula it cannot handle may stop it for the others. This granularity is deliberate, and #1010 measures its cost;
  - a lost precondition or a stale plan spends nothing and replans; nor does a target a capability declined (#934 PR 3c-2, below);
  - a carried-out plan with an open goal (a formula found, a result made stale) is a discovery;
  - every replan counts toward `max_replans` (≥ 0), and the loop then ends with `replan-limit`;
  - a planning outcome without a plan ends the loop with its name;
  - a plan the executor's validator refuses ends it with `invalid-plan`;
  - a handler's exception ends it with `error`;
  - a planner's exception (a usage or configuration error) propagates.

  Without the full route, degraded delivery is planned when the policy allows it, and the problem is unsolvable when it does not.
- **Report.** It holds the rounds (snapshot, planning result, execution, or the reason the plan was refused), the withdrawn capabilities and why, and the calls per capability. Each formula gets a final status:
  - `delivered`: a confirmed full delivery of its current content, with MathML and speech still observed;
  - `delivered-degraded`: a confirmed degraded delivery of its current content, with LaTeX still observed;
  - `ready`: the representations are observed, but no delivery of this content was confirmed;
  - `pending`: none of the above;
  - `needs-review`: classified `unresolved` and outside the pilot's goals.

  `completed` means the pilot's goals were delivered; `needs_review` lists what is left for a person, so an empty plan never reads as full accessibility.

## Checkpoints and resume (#934 PR 3c-1)

With a checkpoint store (`run_causal_loop(…, checkpoint=…)`), the loop saves its state at five points:
- before each handler call;
- after each step;
- after each round;
- when the job ends;
- after a migration or a terminal resume, which saves on its next write.

Steps are accounted one at a time, so a job stopped inside a round keeps what that round spent. The contract is `execution.causal_checkpoint.CausalCheckpoint` (`schemas/causal_checkpoint.schema.json`). It holds:

- the document it belongs to (`scope`: manifest id, source document id, source digest) and the job's identity;
- a content digest;
- the last observed manifest;
- the failure counts, withdrawals and calls;
- the confirmed deliveries, each with its content revision;
- the history of every round (its length is the rounds used);
- the pending and interrupted calls;
- the migrations;
- the terminal outcome and its message.

**Identity** (ADR-0037). The job's identity is made of:

- the profile (`causal@1`) and the checkpoint schema;
- the domain the job plans in, composed for the requested refs it has handlers for, and every fragment reference;
- the digest of the catalogue's refs, and the digest of the refs with a handler (the bindings);
- the delivery policy and the bounds (`max_replans`, `failure_budget`).

**Resume decision** (`decide_resume`):

| Checkpoint | Decision | Kept |
|---|---|---|
| none | `fresh` | nothing |
| same scope and identity | `resumed` | everything, the terminal outcome included |
| same scope, profile and schema, another identity | `migrated`, recorded in `migrations` | the observed manifest (accepted results), the history, the failure counts, the `failures-exhausted` withdrawals, the calls and the interrupted calls. When the **domain** changed (catalogue, bindings, fragments), the other withdrawals and the deliveries are dropped. When only the **policy or bounds** changed, they are kept, except degraded deliveries once the policy forbids them. The new failure budget applies to the restored counts, and a withdrawal stays definitive for the job. The terminal outcome is cleared |
| another document, a manifest newer than the saved one, another profile, an unknown schema, a corrupted payload, an invalid manifest | the explicit `incompatible` policy | `reject` (the default) raises `CausalCheckpointRejected`, and the caller's manifest is untouched; `restart` starts from the caller's manifest and records why (decision `restarted`) |

The policy name and the decision name differ on purpose: `restart` is what the caller allows, and `restarted` is what happened.

**Terminal state.** A job that ended (any outcome) saves it, in the same write that records what decided it (the round, or the journaled step of a handler defect), so a stop between the two cannot lose it. A pending call or a round only started is never read as an outcome. Resumed under the same identity, it returns that outcome without planning again; only a migration (a new identity) may try again. A resumed job whose goals are all delivered already completes without a new round. Confirmed deliveries of the current content enter the problem as `formula-delivered` facts, so a partially delivered job never delivers a formula twice.

**Integrity.** `content_sha256` covers the whole payload, and the saved manifest is validated before any reuse, so a corrupted or partially written checkpoint is caught. The digest detects accidents; it is not an authentication. The store is trusted not to be forged, and its adapter (3c-3) answers for atomicity and isolation.

**No effect twice, within what is persisted.** A resumed or migrated job never continues inside a plan. It plans again from the observed manifest, which replaces the caller's, with the confirmed deliveries as facts. Before each handler call, the loop saves a **pending** call, with a stable operation id built from the document, the binding, the elements and their content revisions. A job stopped between that call and the journal of its step finds the call pending: it is counted, recorded as **interrupted**, and planned again, since its unsaved result was lost. The remote side of such a call is not reconciled: that needs idempotent capabilities, and is a gate of the runtime wiring (#1012, #1040). Rounds count toward `max_replans` across resumes, and a job that runs out of them says so (`the replan budget is spent: …`).

## Recognition as an action (#934 PR 3c-2)

`execution.causal_actions.formula_action_registry(config, source=..., vision=...)` registers the readers next to the conversions. Each runs on the formulas of its step, and the executor confirms its effect by observation. A handler says how each target went: `succeeded`, `declined` (no result for a reason local to the target, recorded so the action's preconditions no longer hold there), `failed` (retried within the capability's budget) or `unavailable` (the capability is down).

| Binding | Handler | Outcome |
|---|---|---|
| `pdf.render@3` | registered with a `FormulaSource` (the source file and the run's data directory). Crops the region (`_toolbox_formula_crop`) and saves it as a content-addressed artifact, recorded as `region_crop` | no crop of the box (a sliver, a box, media or source the Toolbox refuses): `declined`, recorded under `formula_reading_refused`, so the region is not rendered again and the formula leaves the goals; a source that cannot be read: `failed`; another Toolbox error: `unavailable`, with its detail |
| `math.recognize@2` | always registered. Reads the saved crop (`pipeline.enrichment.formula_readers.recognize_formula_crop`); the first ranked candidate the text layer accepts becomes the formula's LaTeX, recorded as the legacy step records it | no accepted candidate: `declined`, recorded under `formula_reading_refused`, so `awaits-math-reading` goes and the crop is left to the vision reader; a provider that failed on this crop (`502 provider_execution_failed`): `declined` too, recorded under `formula_reading_failed`, since there was no reading to refuse; an outage: `unavailable` |
| `vision.formula@1` | registered with a vision reader port (`FormulaVisionReader`; `formula_readers.vision_formula_reader` adapts the vision model and its breaker). Folds the answer as the legacy fallback does (`fold_vision_formula_reading`) | LaTeX the text layer refuses: `declined`, a final refusal recorded as a `text-layer` recognition with every refused reading, so the formula leaves the goals as `needs-review`; a sure description of something else: `declined`, the formula becomes a picture; no answer, an uncertain one, or admission pressure on the model runner: `failed`, nothing recorded; an open breaker: `unavailable`; a shutdown of the runner: the job is interrupted (`CausalCallInterrupted`), neither failed nor in error, and its pending call is reconciled on resume |

- **An accepted reading is LaTeX.** The reader records `latex_markup`, so a reading without markup (`x = 1`, `2^8`) is `has-latex` for the conversions. A reading is a new content: the results of the old one are dropped even when the text did not change, as the action's effect states. Earlier refusals are kept in the reading's `rejected`, and a stale `formula_recognition_failure` is cleared.
- **A lost crop** (its file cannot be read) is forgotten and the step is `declined`: the next round crops the region again.
- **The vision reader** is a capability the core serves, not the Toolbox (`causal_formulas.CORE_CAPABILITIES`). It has no SDK contract version, so `toolbox_gate.capability_ref` returns its bare name; its ref comes from its fragment (`core_capability_refs()`, `vision.formula@1`), and the caller offers it in the snapshot.

The planner decides that vision follows a refusal of `math.recognize`, through the facts and the costs:

- with both offered, a crop is read by `math.recognize` (15), not by vision (20). This preference holds under an optimal search, the engine's default (`astar(blind())`); a satisficing alias may read by vision first, at a higher cost and with a correct result;
- a refusal of `math.recognize`, or a failure of its provider on the crop, removes `awaits-math-reading`; the next round plans the vision reader on the same crop, which is not rendered again;
- without `math.recognize` (not offered, withdrawn, or exhausted), the vision reader is planned at once;
- a reading the vision reader cannot give either ends the formula's goal for review, and the job delivers the other formulas.

**A decline is local.** The executor keeps a handler's `declined` only when the observation shows it: the action's precondition no longer holds for that target (a recorded refusal or provider failure, a lost crop, a formula that became a picture). Otherwise it is a failure. In the loop, a decline spends no failure budget and withdraws nothing, and the round it ends is not counted toward `max_replans`, so refusals of some formulas never stop a healthy reader for the others. Each capability declines a target once for free: a second decline of the same target (a crop lost again) keeps its observed status, `declined`, in the execution, the journal callback, the history and the checkpoint, and is charged to the budget like a failure; the history records the charge beside it (`StepRecord.charged`). This bounds the free rounds to one per capability and target. Step records gained the `declined` status and the `charged` flag, so the checkpoint schema is `causal-checkpoint:1.1.0`. `CausalRunReport.replans` counts the rounds run after the first, not the `max_replans` budget; a 1.0.0 checkpoint follows the `incompatible` policy.

A formula turned into a picture leaves the formula goals without spending the vision reader's budget; that the picture's own goals are met is the per-family observer contract (#1034). Without the vision reader offered, a formula `math.recognize` refused has no reading left, and the job is unsolvable, as any goal without a route is; routing such formulas to human review is a gate of the wiring (#1012).

## Evidence validity (#934 PR 3c-3a, #1048)

The projection reads facts from the manifest alone, and a manifest may be restored from a checkpoint or edited outside the core. So the evidence the pilot reads records what it is about, and is a fact only while that still holds. Reading it does no I/O (`pipeline.enrichment.formula_evidence`).

| Evidence | Recorded | A fact while |
|---|---|---|
| a crop (`has-crop`) | `region_crop_ref`: the artifact id, the path relative to the run's data directory, the SHA-256 of the bytes, and the source digest, content revision and region (page and box) it was cut from | the source, the formula's content and its region are the same, and the path is the content-addressed crop artifact of that digest (`artifacts/regions/<scope>/<sha256>.png`: relative, no `..`, `.` or NUL). The legacy `region_crop` (an absolute path) stays beside it for the legacy step but is no evidence: a formula with only that is cropped again |
| a refusal (`awaits-math-reading`, a refused region, a final refusal) | `formula_reading_refused`, reader → the refused readings, the source digest, the content revision, and the crop digest (a reader) or the region (the renderer) | the source, the content and that crop or region are the same. A refusal of another source, older content or another crop is no reason not to ask again. Records from before 0.3.57 (`{reader: rejected}`) carry no identity, so those readers are asked again |
| a provider failure (`awaits-math-reading`) | `formula_reading_failed`, reader → the provider, the source digest, the content revision and the crop digest. Kept in the manifest, never exported | the source, the content, the crop and the provider are the same; the loop forgets a failure of another provider when it starts or resumes. It is no refusal and no absence of formula. A formula another reader answered loses it |
| an accepted reading (`has-latex`) | `formula_recognition` by `math.recognize` or `vision`, with the content revision the reading left | the content is that revision. A record without a revision (the legacy step, the 2.4 profile) is read as before |
| a conversion (`has-mathml`, `has-speech`) | `formula_conversion[key].revision`: the content revision the conversion read, beside the variables and the digest | the content revision is the current one, so a result of replaced content is stale even when the #840 invalidation did not run. A null revision (a record from before) is read as before; a malformed one is stale |

Every identity field is required: a missing or null one is no evidence, so two absent values never match. The legacy `text-layer` record is history, not a refusal: the pilot's final refusal is the vision reader's current refusal, and a formula with only the legacy record is read again.

The readers resolve a crop against the data directory they were given, refuse a path that resolves outside it (a symbolic link included), refuse a file larger than a formula crop, and check the bytes against the recorded digest. Any expected failure of a path from the manifest (a NUL byte, a link loop, a missing file) is a crop that cannot be read, never a handler error: the crop is forgotten and declined, and the region is cropped again. A checkpoint resumed with another data directory therefore costs one free decline and one render. The crop actions (`pdf.render@3`, `math.recognize@2`, `vision.formula@1`) are registered only with a `FormulaSource`, whose data directory they read from.

**Policy.** Evidence is validated when it is read, not erased when the content changes: a record that becomes current again (the same source, content, region and crop) is reused, which is correct, since it is about exactly that. The records stay in the manifest as history for audit. For compatibility, results without provenance (extraction), results corrected outside the core, and legacy records without a revision are kept; whether the profile needs a strict mode before activation, and binding the source file to the manifest's digest, are #1053.

What the causal profile trusts from a manifest is what these checks accept; everything else is re-derived.

## Checkpoint store (#934 PR 3c-3b, #1040)

`execution.causal_checkpoint_store.JobCausalCheckpointStore` is the `CausalCheckpointStore` the runtime wiring plugs in. It keeps the causal checkpoint in the job's own checkpoints (`ports.JobCheckpoints`), in the `causal` phase (`ports.PHASE_CAUSAL`). That phase is stored by the service (`ports.STORED_PHASES`), but it is not one of the 2.4 run's ordered phases (`CHECKPOINT_PHASES`). Neither the 2.4 run nor its recovery reads it: `job_checkpoint.resumable` checks the phases of the profile it resumes, the 2.4 ones by default.

| Gate (#1040) | Decision |
|---|---|
| Atomicity | `JobCheckpoints.save` replaces a phase atomically: the service writes a temporary file, `fsync`s it, then `os.replace`s it. A process that stops mid-write leaves the previous checkpoint, never a partial one. That is atomic replacement, not durability: the directory is not `fsync`ed after the rename, so a power loss may keep the previous checkpoint, and a killed process may leave an orphan temporary file. The checkpoint's content digest still detects a partial payload |
| Failures | A checkpoint that cannot be trusted raises on `load`, as `JobCheckpoints.load` does, and so does a phase this adapter did not write (an envelope, generation or writer it does not recognize). A failed `save` raises. Neither is read as "no checkpoint", nor as an `incompatible` decision: the loop propagates the error under `reject` and `restart` alike, because it cannot tell a corrupted checkpoint from a transient failure. An untrusted causal phase never blocks a 2.4 resumption |
| Isolation | One store per job, keyed by the job. The check is optimistic, and only optimistic. An envelope carries a generation and a revision, a random token drawn for every write, so a checkpoint that was removed and written again is never taken for the one a store saw (the ABA case). A `save` or `remove` raises `CausalCheckpointConflict` when the stored envelope is not the one the store last loaded or saved, and a store does either only after it has loaded. That detects another run's write made between two of the store's operations, but does not exclude it: the check reads before it writes, and the port has no compare-and-swap, so two writers inside that window are not detected. Exclusive execution of a job, through its whole run and its rollback (forced or not), is an activation gate of the runtime wiring (#1012, #934 PR 3c-3c). Today the service runs a job in one worker at a time; the wiring must keep that guarantee, or take a lock per job |
| Phase and rollback | Only `causal`. A rollback to the 2.4 profile removes it (`remove`, the `CausalCheckpointStore` port's rollback) under the same check, and raises when the phase stays, since the service's `remove` is best effort. Only `remove(force=True)` drops a checkpoint that cannot be trusted. `force` is on the adapter only, not on the port: it is an administrative action by an authorized operator (#1012), outside the isolation guarantee, never an automatic fallback. The sweep of a terminal job removes every phase |
| Write cost | Every save writes the whole manifest and history: about 5 saves per formula, each about the size of the manifest (0.64 MB for 1000 blocks). Each save first reads the stored envelope back, which the file store parses and hashes whole, so a save costs about one read and one write of the manifest. With `measure`, the store counts saves and estimates the bytes written and read: the size of each envelope serialized compactly, not the service's document nor physical I/O. Writing the manifest only when it changed, and compacting the history, are a gate for long documents (#1055) |
| Remote idempotency | An interrupted call is counted, recorded and planned again, but its remote side is not reconciled. The pilot's capabilities hold no remote state, so such a call may run twice, at the cost of the call. A capability with remote state must accept the pending call's `operation_id` as an idempotency key first |
| Trust | The content digest detects accidents, not forgery. The checkpoint stays in the job's data directory, which only the service writes. Crossing a trust boundary needs a signature or a MAC |

## The formula stage (#934 PR 3c-3c-1)

`pipeline.causal_stage.run_causal_formula_stage` is how a job runs the pilot. The 2.4 run stays as it is (ADR-0037): the stage runs on the manifest the 2.4 execution left, before the unsatisfied obligations are checked and the document is exported. The results it writes carry their provenance, so the canonical build reuses them instead of calling the Toolbox again. Nothing calls it yet; the orchestrator wiring is #934 PR 3c-3c-2.

| Step | Decision |
|---|---|
| Catalogue (#1012) | The run's availability decision only covers the 2.4 methods. `planning.causal_catalogue` evaluates the pilot's own calls (`toolbox_gate.causal_pilot_requirements`: `pdf.render`, `math.recognize`, `math.convert`, `math.verbalize`, on the providers the run calls) on the **same** catalogue snapshot, with the same check. Each offered capability is a `capability@version` ref; the others are withheld with their reasons. `vision.formula@1` is offered only when the run has a vision reader. Without a snapshot the stage raises `CausalCatalogueUnavailable`: it never falls back to an unchecked catalogue. Identity: the plan and checkpoint identity digests the offered refs, which decide the pilot's actions. The snapshot's catalogue revision (providers and implementations) is recorded in the stage's metadata but is not part of that identity, so a provider change alone does not migrate a job. Whether it should is an activation gate of #1012 |
| Source (#1053) | `FormulaSource.bound` checks, before any call, that the file the crops are cut from has the digest the manifest records (`manifest.source.sha256`). A different file, a missing or unreadable one (with its cause), or a manifest without a digest raises `FormulaSourceMismatch` |
| Strict evidence (#1053) | The stage runs the loop with `strict_evidence=True`, which the loop records on the manifest (`extractor.configuration["causal_evidence"]`), so the planner and the executor project it the same way. Only what this core produced for the current content counts as evidence. The following do not count, so they are derived again: a conversion without provenance; one corrected outside the core; one without a content revision; one without a well-formed variable context (an empty list is a valid one); an accepted reading recorded without a revision; and the extraction's `latex_markup` flag. The check is structural: the hashes show that this core produced the result for this content, not that it is mathematically equivalent. Markup in the formula's own text is still LaTeX. The mode is part of the job's identity (`strict_evidence`, checkpoint schema `causal-checkpoint:1.2.0`), so turning it on migrates a job and forgets its deliveries. A 1.1.0 checkpoint (Core 0.3.59) is upgraded, not rejected as an unknown schema. It is first validated as 1.1.0: its content digest; an identity that states 1.1.0 and has none of the fields 1.2.0 added; and the identity digest its writer recorded. Only then does the identity gain the two fields with their `False` defaults (how it ran), and the digests are recomputed. The job resumes, or migrates to the identity it asks for. An inconsistent old checkpoint follows the `incompatible` policy |
| Review route (#1012) | The core fragment, revision 3, adds `route-formula-to-review`. It delivers a formula for human review under the `review-allowed` policy fact, at a cost (10000) above every other route. A formula with no route left is therefore reviewed, and the others are still delivered: one formula never makes the whole problem unsolvable. The loop reports it as `needs-review`. The policy is the loop's `review_allowed` (default off, as before); the stage turns it on. The cost is a preference, not a proof that no route exists: an optimal search (`astar(blind())`, the default) never routes a formula to review when another route is offered, but a satisficing alias or a plan accepted at a limit may. The search configuration on the production path is an activation gate (#1012, #1010) |
| Routing (#1012) | The causal profile is authoritative for the formulas of a job that opts in. The loop's report is written back on each formula's `verbalize-formula` obligation, whatever the 2.4 run had left there, and its attempts stay as history. **Delivered:** satisfied, once the obligations it depends on are (otherwise listed as `blocked`). Attempts only ever use the 2.4 formula template's methods (`human-review` on an escalation): the 2.4 profile turns every admissible method into a method it may plan, and the delivered manifest refuses an attempt with a method that is not admissible. How the causal profile delivered each formula is recorded on its element (`formula_causal_delivery`, internal, never exported; #1065 review). **Delivered degraded:** open, as the 2.4 profile leaves a formula exported as its LaTeX: a warning while the LaTeX is readable. **`needs-review`** (unresolved, refused by every reader, or routed to review): escalated to human review, as the 2.4 profile escalates a formula it cannot classify; the obligation stays open, any deferral is cleared, and its last attempt is `human-review`. It is a warning while the formula keeps its LaTeX; with nothing readable it still fails the job, as in 2.4. **`ready` or `pending`** (the loop ended without delivering it): open, with an attempt that names the status and how the loop ended, even where the 2.4 run had satisfied the obligation, so an empty or partial plan never reads as full accessibility. Routing is idempotent: an attempt equal to the last one is not added again, so a stage resumed from its checkpoint, which holds the manifest before routing, repeats no history |
| Unvalidated results (#1059 review) | After the loop, a conversion the strict mode does not accept and the loop did not derive again is moved under `formula_unvalidated`, a reserved `{key: value}` field. It holds the rejected result that remained under each key, not a history of every replaced conversion; an earlier value of another shape is kept under `previous`. It is kept as history, since it may be a human correction, but it is no longer the formula's representation: neither the readability gate nor the export takes it for a validated result, and the canonical build converts the formula again or exports its LaTeX. The readability gate (`obligations._formula_has_readable_content`) also counts MathML only when it is structurally MathML, in both profiles |
| Loop error | A loop that ends in `error` (a handler defect) raises `CausalStageFailed`, carrying its report. Nothing is written back on the obligations |
| Artifact identity (#1053) | A crop is evidence only when its path's scope is this source's and this formula's (`formula_evidence.crop_scope`), so a crop artifact of another formula or source is not a crop of this one, even with the same bytes |
| Data directory (#1053) | A crop is resolved inside the run's data directory and its confinement and digest are checked before it is read. A file swapped between that check and the read is outside the pilot's threat model, because only the service that runs the job writes its data directory. The directory is not opened through a handle (`openat`/`O_NOFOLLOW`); a deployment that shares it with an untrusted writer must change that first |
| Store errors (#1012) | The stage uses the job's store with `incompatible="reject"`. An error the store raises propagates |

## Runtime wiring (#934 PR 3c-3c-2)

The stage runs in a job when the service opts in: `PDDL_PLANNING_PROFILE=causal@1`. The default, `obligations@2.4`, runs as before. `pipeline.causal_runtime` gives the stage the run's inputs and decides what a failure means; the orchestrator calls it after the 2.4 execution and its replans, before the unsatisfied obligations are checked and the payload is built.

| Gate (#1012) | Decision |
|---|---|
| Opt-in | `Settings.pddl_planning_profile` is passed to `PddlAccessibilityOrchestrator(planning_profile=...)`. An unknown profile, or `causal@1` without Fast Downward (`PDDL_FAST_DOWNWARD`), is refused when the orchestrator is built, so the service does not start rather than failing a job |
| Inputs | The run's source file and data directory, the vision model as a formula reader with the run's provider breaker, and the job's `JobCausalCheckpointStore` (none outside a job: nothing resumes). The catalogue: with the availability gate `off` there is none, and nothing is queried; otherwise the snapshot `toolbox_gate.catalog_cache` holds, none when it cannot be read. A blank `PDDL_PLANNING_PROFILE` means the default; there is no deprecated `PMV_` alias |
| Search | `CausalPlanningEngine` with its own optimal search (`astar(blind())`). The 2.4 alias and search options (`PDDL_FAST_DOWNWARD_ALIAS`, `PDDL_FAST_DOWNWARD_SEARCH`) do not apply, so the review route stays a last resort |
| Isolation | The stage runs off the event loop on a deep copy of the manifest; only a stage that ends is adopted |
| Fallback | Each of these leaves the 2.4 manifest as it was, and the job delivers what the 2.4 profile delivers: no catalogue; a source that is not the manifest's document; a handler defect; a checkpoint that cannot be trusted (`CausalCheckpointStoreError`, which carries the service's error as its cause); an I/O error (`causal_runtime.FALLBACKS`); or a loop that ends without completing (a bound, no plan), whose partial stage is not adopted. The payload records the fallback and its reason, without the error's message, which only the log has (`canonical_metadata.pddl_causal_formulas`, with `fallback: obligations@2.4`, and the stage's report when there is one), adds a technical warning, and is not cached. An opt-in never makes a document worse than the 2.4 profile would; a stage that completes is authoritative for the formulas |
| Not a fallback | `CausalCheckpointConflict` fails the job, because another run of the same job saved the causal checkpoint and exclusivity was broken. A shutdown of the model runner interrupts the job, as in 2.4. Any other exception is a defect: it propagates and is never reported as a fallback |
| Dry run | A dry run (`PDDL_EXECUTE_DRY_RUN`) does not run the stage, nor roll a causal phase back: the payload records `outcome: skipped`. The 2.4 dry run calls no handler either |
| Restart | A sound checkpoint that is not for this run (for example, the 2.4 manifest moved on) restarts the stage (`incompatible="restart"`): its work was about another manifest. A checkpoint that fails its integrity checks inside a valid envelope (its content or identity digest does not match, or it cannot be read) is not restarted over (`corrupted="reject"`): the stage falls back, and the phase is kept for diagnosis. Integrity is checked first, so a changed or missing profile, or a saved manifest that is not the document the checkpoint's scope records, is a corruption, never an incompatibility. `decide_resume` tells the two apart; its `corrupted` policy follows `incompatible` unless stated |
| Exclusivity | The service runs a job in one worker at a time, and the stage runs inside that job's run; the conflict above detects a violation |
| Recovery | The service's recovery checks the 2.4 phases (`job_checkpoint.resumable`). A causal phase that cannot be trusted does not block it: the resumed run's stage falls back |
| Rollback | A 2.4 run removes a `causal` phase a causal run left (`discard_causal_checkpoint`, checked against its generation). One that cannot be trusted is kept and logged: only an operator drops it (`remove(force=True)`). The sweep of a terminal job removes every phase |
| Routed manifest | The stage's checkpoint holds the manifest before routing. Routing is idempotent, so a resumed stage routes again and repeats no history; the routed manifest is not persisted separately |
| Identity | `planning_profile` enters the checkpoint options only when it is not the default, so 2.4 checkpoints keep their identity. The processing cache adds the profile and the composed pilot domain digest (`causal_formulas.pilot_domain_sha256`), so a 2.4 document is never served to a causal job and a new fragment revision processes again. A provider change alone does not migrate a job (the decision of 3c-3c-1). The stage takes its own catalogue decision on the snapshot it reads: the 2.4 decision does not cover the pilot's calls. It is recorded with its revision beside the 2.4 plan's (`catalogue.plan_revision`). The offered refs are part of the job's identity, so a catalogue that changed between runs migrates the job |
| Variable context | The stage converts the LaTeX as it is. The assembly then reports, under the delivered document's variables, every conversion they affect (`document.canonical.prepare@1`, #871), and the core drops it and converts again the LaTeX the Toolbox marked: it costs a call, never a wrong result. That call stays outside the plan, so ADR-0037 asks for it as a listed exception, with an owner and an exit criterion, before the formula family switches to this profile |
| Delivery boundary | `formula_unvalidated` is internal metadata (`manifest.derived.FORMULA_UNVALIDATED`). It stays in the manifest but is left out of the delivered blocks, like the conversion provenance |

## Not yet

Activating the profile by default:
- differential validation against the 2.4 profile and the `math-reference` case, and the call cost of the strict mode on real documents (#934 PR 4, #1010);
- the checkpoint write cost on long documents (#1055).
