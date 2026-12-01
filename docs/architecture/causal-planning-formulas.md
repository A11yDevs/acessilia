# Causal planning pilot: formulas (#934, PRs 2, 3a, 3b, 3c-1 and 3c-2)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](causal-planning-formulas.pt-br.md)

The first family planned under the causal profile of [ADR-0037](../adr/0037-causal-planning-profile.md). The domain is composed from curated fragments ([ADR-0038](../adr/0038-domain-fragment-contract.md)), and the problem is projected from the observed formulas. **It is not wired into the runtime yet** ([#1012](https://github.com/A11yDevs/acessilia/issues/1012)): domain 2.4 stays the default, and only Fast Downward plans this problem.

## What changes against domain 2.4

In domain 2.4, `verbalize-formula` is one obligation per formula with two alternative methods, `mathml` and `latex-verbalizer`. The plan produces one of them, and the canonical build regenerates the rest outside the plan (`canonical-math` in the [inventory](causal-planning-inventory.md)).

In the pilot, there is no obligation. The goal is the delivery of each formula, and the planner composes the steps:

| Action | Fragment | Needs | Gives | Cost |
|---|---|---|---|---|
| `crop-formula-region` | `pdf.render@2` | `has-region` | `has-crop`; drops `has-region` | 5 |
| `recognize-formula` | `math.recognize@1` | `has-crop`, `awaits-math-reading` | `has-latex`; drops `has-crop`, `awaits-math-reading`, `has-mathml`, `has-speech` | 15 (`formula-recognizer`) |
| `read-formula-by-vision` | `vision.formula@1` | `has-crop` | `has-latex`; drops `has-crop`, `awaits-math-reading`, `has-mathml`, `has-speech` | 20 (`vision-description`) |
| `convert-formula-to-mathml` | `math.convert@1` | `has-latex` | `has-mathml` | 10 (`mathml`) |
| `verbalize-formula` | `math.verbalize@1` | `has-latex` | `has-speech` | 20 (`latex-verbalizer`) |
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
| `has-latex` | non-empty text with LaTeX markup, or with `metadata.latex_markup` (`manifest.builder.formula_has_latex`) |
| `has-crop` | no LaTeX, no recognition recorded, and a saved crop (`metadata.region_crop`) |
| `has-region` | no LaTeX, no recognition recorded, no saved crop, and a crop page and a usable provenance box in a renderable source (`enrichment.common.formula_region_evidence`). A recorded failure (`formula_recognition_failure`) keeps it, as the step retries |
| `awaits-math-reading` | `has-crop` or `has-region`, and `math.recognize` has not refused this formula (`metadata.formula_reading_refused`) |
| `has-mathml`, `has-speech` | a non-empty text result that is still current under the document's variables (`formula_conversions.conversion_is_current`) |
| `degradation-allowed` | policy: the caller allows degraded delivery (`allow_degraded_delivery`, as the legacy `delivery-policy` does) and the snapshot cannot offer the full route. It does not depend on the initial LaTeX: recognition can produce it in the same plan, and the degraded action still requires `has-latex` |

A result is current when this core produced it and the variables it used mark the same LaTeX as the document's current ones. A result of unknown origin (the extractor, a legacy checkpoint) or one corrected outside the core is kept, as ADR-0036 keeps it. The presence of a key alone is not evidence.

A formula classified `unresolved` is left out, as the recognition step leaves it out: classification stays perception, in Python. So is a formula every reader refused (no LaTeX, and a recorded `formula_recognition`): it keeps its text layer. Both are reported `needs-review`.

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
- without `math.verbalize@1` in the snapshot, the formula is delivered degraded;
- a result recognition replaces is made again, not reused;
- without the full route, a formula without LaTeX is recognized, then delivered degraded; with a restrictive policy, it has no plan;
- a formula with no LaTeX and no possible crop has no plan;
- a formula without LaTeX is cropped once, then read by `math.recognize` rather than by the more expensive vision reader; once `math.recognize` refused it, the vision reader reads the same crop;
- a document without formulas has an empty plan.

## Planning (#934 PR 3a)

`planning.causal_engine.CausalPlanningEngine` plans this problem with Fast Downward, the profile's only backend. The profiles and their backends are named once, in `planning.profiles` (`obligations@2.4`, `causal@1`). The internal planner, or `both`, is refused when the engine is built (`UnsupportedPlanningProfile`), with no fallback.

- **The run.** `planning.fast_downward.run_fast_downward` is the one call both profiles share. It passes the driver's overall time and memory limits and reads the last plan file and the search statistics. At its timeout, it kills the planner's whole process group and keeps the partial statistics. The search defaults to `astar(blind())`, the 2.4 backend's, so the controlled comparison of ADR-0037 runs the same search; it is a controlled baseline, not a performance choice. The limits (60 s, 2 GB) are provisional; #1009 fixes the definitive configuration. The 2.4 backend keeps its behaviour: it accepts only exit 0 with a plan, and a timeout or a failure to start raises the original exception.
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
  - `math.convert@1` and `math.verbalize@1`, through the same per-formula functions as the 2.4 methods (`convert_formula`, `verbalize_formula`);
  - no recognition yet: the legacy step adds the vision fallback, which is not a fragment (#1012).

  A capability without a handler is not offered to the planner. A handler states an expected failure as its outcome: `failed` (no result) or `unavailable` (ADR-0007).
- **Execution.** `execution.causal_executor.execute_causal_plan` first passes the plan through `validate_causal_plan`, and runs nothing for a plan made for an older manifest (`stale-plan`). It then checks each step twice, against the observed state (`observe_formulas`, the compiler's projection, plus the problem's policy facts):
  - **before the call:** the step's preconditions must hold. An earlier step may have changed what the plan assumed; the step then calls nothing and ends as `precondition-not-observed`.
  - **after the call:** a capability step is confirmed when the representation atoms its action adds are observed and the ones it deletes are not. An action with no observable effect is never confirmed. A handler that reports success without the result ends as `effect-not-observed`. A delivery calls nothing, and records the formula's content revision.

  Each capability step runs inside the derived-write log, so a content change invalidates the old results (#840). An exception a handler raises is a defect (`error`), never a capability failure. Exceptions of the journal callback and of the observation propagate. The first unconfirmed step stops the run. Each step is journaled with the plan digest, and whether a handler was called (`on_step`).
- **MathML evidence is structural.** In both the compiler and the observation, `has-mathml` needs well-formed XML whose root is `<math>`, with the MathML namespace or none (`formula_conversions.is_mathml`). Document types and entity declarations are refused before parsing. MathML is not checked for equivalence to the LaTeX. Legacy text that is not MathML is converted again.
- **Rounds.** These rules are Python policy; what to call and in which order is the plan's:
  - a capability that could not serve leaves the catalogue snapshot for the rest of the job;
  - a capability that failed, or whose effect was not observed, spends its **failure budget** (`failure_budget` ≥ 1). The budget is per capability, across all the job's formulas, so one formula it cannot handle may stop it for the others. This granularity is deliberate, and #1010 measures its cost;
  - a lost precondition or a stale plan spends nothing and replans;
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

`execution.causal_actions.formula_action_registry(config, source=..., vision=...)` registers the readers next to the conversions. Each runs on the formulas of its step, and the executor confirms its effect by observation:

| Binding | Handler | Outcome |
|---|---|---|
| `pdf.render@2` | registered with a `FormulaSource` (the source file and the run's data directory). Crops the region (`_toolbox_formula_crop`) and saves it as a content-addressed artifact, recorded as `region_crop` | a box or source the Toolbox refuses: `failed`; another Toolbox error: `unavailable` |
| `math.recognize@1` | always registered. Reads the saved crop (`pipeline.enrichment.formula_readers.recognize_formula_crop`); the first ranked candidate the text layer accepts becomes the formula's LaTeX, recorded as the legacy step records it | no accepted candidate: `failed`, and the refusal is recorded under `formula_reading_refused`, so `awaits-math-reading` goes and the crop is left to the vision reader; an outage: `unavailable` |
| `vision.formula@1` | registered with a vision reader port (`FormulaVisionReader`; `formula_readers.vision_formula_reader` adapts the vision model and its breaker). Folds the answer as the legacy fallback does (`fold_vision_formula_reading`) | LaTeX the text layer refuses: a final refusal, recorded as a `text-layer` recognition with every refused reading, so the formula leaves the goals as `needs-review`; a sure description of something else: the formula becomes a picture; no answer: `failed`, nothing recorded; an open breaker: `unavailable` |

A crop that can no longer be read is forgotten, so the next round crops the region again. The vision reader is a capability the core serves, not the Toolbox (`causal_formulas.CORE_CAPABILITIES`): it has no SDK contract version, and the caller offers it in the snapshot.

The planner decides that vision follows a refusal of `math.recognize`, through the facts and the costs:

- with both offered, a crop is read by `math.recognize` (15), not by vision (20);
- a refusal of `math.recognize` removes `awaits-math-reading` and spends one unit of its failure budget, as any failure does; the next round plans the vision reader on the same crop, which is not rendered again;
- without `math.recognize` (not offered, withdrawn, or exhausted), the vision reader is planned at once;
- a reading the vision reader cannot give either ends the formula's goal for review, and the job delivers the other formulas.

A vision answer that turns the formula into a picture is not an effect the action promises, so the step is not confirmed and spends one unit of the vision reader's budget: the per-family observer contract is #1034. Without the vision reader offered, a formula `math.recognize` refused has no reading left, and the job is unsolvable, as any goal without a route is.

## Not yet

- The rollback to the 2.4 profile, the checkpoint store adapter, and the opt-in wiring into the runtime with the fail-closed catalogue on the production path (#934 PR 3c-3, #1012, #1040). Its gates, recorded in #1012:
  - the variable context: the projection reads the manifest's variables, the canonical build the delivered payload's;
  - content revision: a result's validity relies on the executor's #840 invalidation, not on a revision stored in its provenance;
  - `unresolved` formulas stay `pending` in the loop's report; the runtime must route them to human review;
  - the whole catalogue identity, and offering `vision.formula@1` in the snapshot when the vision model is configured;
  - routing the `needs-review` formulas to the human review flow.
- Storing the loop's checkpoint in the job's checkpoints (a `causal` phase), and the rollback to the 2.4 profile (#934 PR 3c-3).
- Differential validation against the 2.4 profile and the `math-reference` case (#934 PR 4, #1010).
