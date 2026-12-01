# Causal planning pilot: formulas (#934, PRs 2 and 3a)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](causal-planning-formulas.pt-br.md)

The first family planned under the causal profile of [ADR-0037](../adr/0037-causal-planning-profile.md). The domain is composed from curated fragments ([ADR-0038](../adr/0038-domain-fragment-contract.md)), and the problem is projected from the observed formulas. **It is not wired into the runtime yet** ([#1012](https://github.com/A11yDevs/acessilia/issues/1012)): domain 2.4 stays the default, and only Fast Downward plans this problem.

## What changes against domain 2.4

In domain 2.4, `verbalize-formula` is one obligation per formula with two alternative methods, `mathml` and `latex-verbalizer`. The plan produces one of them, and the canonical build regenerates the rest outside the plan (`canonical-math` in the [inventory](causal-planning-inventory.md)).

In the pilot, there is no obligation. The goal is the delivery of each formula, and the planner composes the steps:

| Action | Fragment | Needs | Gives | Cost |
|---|---|---|---|---|
| `recognize-formula` | `math.recognize@1` | `has-region` | `has-latex`; drops `has-region`, `has-mathml`, `has-speech` | 15 (`formula-recognizer`) |
| `convert-formula-to-mathml` | `math.convert@1` | `has-latex` | `has-mathml` | 10 (`mathml`) |
| `verbalize-formula` | `math.verbalize@1` | `has-latex` | `has-speech` | 20 (`latex-verbalizer`) |
| `deliver-formula` | core, symbolic | `has-mathml`, `has-speech` | `formula-delivered` | 0 |
| `deliver-formula-degraded` | core, symbolic | `has-latex`, `degradation-allowed` | `formula-delivered` | 1000 |

- Conversion and verbalization are independent routes from LaTeX, as the real contracts are: `math.verbalize` reads LaTeX, not MathML.
- Recognition mirrors its handler: the new LaTeX drops the MathML and speech of the old content (`invalidate_derived_results`), and a recognition is recorded once. A plan never reuses a result that recognition replaces.
- The costs are the legacy method costs (`DEFAULT_METHOD_COSTS`), so the two profiles stay comparable.
- With the pilot's costs, the degraded route never wins over a viable accessible one. That is a preference, not the authorization, which is policy (`degradation-allowed`).

The fragments are package data in `libs/core/src/acessilia_core/planning/domains/fragments/`. They are curated in the core until the Toolbox serves them ([acessilia-toolbox#221](https://github.com/A11yDevs/acessilia-toolbox/issues/221)).

## Facts and their evidence

`planning.causal_formulas.compile_formula_problem(manifest, offered=..., allow_degraded_delivery=...)` is a pure projection: no Toolbox call, no file read, no change to the manifest.

| Predicate | Evidence |
|---|---|
| `has-latex` | non-empty text with LaTeX markup, or with `metadata.latex_markup` (`manifest.builder.formula_has_latex`) |
| `has-region` | no LaTeX, no recognition recorded, and the manifest shows a crop is possible (`enrichment.common.formula_crop_evidence`): a saved crop, or a crop page and a usable provenance box in a renderable source. A recorded failure (`formula_recognition_failure`) keeps it, as the step retries |
| `has-mathml`, `has-speech` | a non-empty text result that is still current under the document's variables (`formula_conversions.conversion_is_current`) |
| `degradation-allowed` | policy: the caller allows degraded delivery (`allow_degraded_delivery`, as the legacy `delivery-policy` does) and the snapshot cannot offer the full route. It does not depend on the initial LaTeX: recognition can produce it in the same plan, and the degraded action still requires `has-latex` |

A result is current when this core produced it and the variables it used mark the same LaTeX as the document's current ones. A result of unknown origin (the extractor, a legacy checkpoint) or one corrected outside the core is kept, as ADR-0036 keeps it. The presence of a key alone is not evidence.

A formula classified `unresolved` is left out, as the recognition step leaves it out: classification stays perception, in Python.

## Catalogue snapshot and identity

`offered` is required. It holds the snapshot's `capability@version` refs. A fragment the snapshot does not offer, or offers at another version, is left out, so its actions do not exist for the planner. The full route (the fragments whose actions produce MathML or speech) is derived from the fragments. The result carries:

- the composed domain, with its fragment references and action bindings;
- the digest of the problem text, and the digest of the snapshot's refs (neither is a hash of the manifest or of the whole catalogue);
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
- a document without formulas has an empty plan.

## Planning (#934 PR 3a)

`planning.causal_engine.CausalPlanningEngine` plans this problem with Fast Downward, the profile's only backend. The internal planner, or `both`, is refused when the engine is built (`UnsupportedPlanningProfile`), with no fallback; `SUPPORTED_BACKENDS` lists each profile's backends.

- **The run.** `planning.fast_downward.run_fast_downward` is the one call both profiles share. It passes the driver's overall time and memory limits and reads the last plan file and the search statistics. The search defaults to `astar(blind())`, the 2.4 backend's, so the controlled comparison of ADR-0037 runs the same search. The limits (60 s, 2 GB) are provisional; #1009 fixes the definitive configuration.
- **Outcomes.** `solved`, `unsolvable` (exit codes 10–12), `resource-limit` (20–24, or the process timeout), `invalid-plan` (a plan the validator rejects) and `error` (anything else). A plan is returned only when solved and valid.
- **The contract.** `planning.causal_plan.CausalPlan` (`schemas/causal_plan.schema.json`, `urn:a11y-devs:schema:causal-plan:1.0.0`). Each step names the action, the element ids it transforms, its binding (`capability@version`, or `null` for a symbolic action, from `ComposedDomain.bindings`) and its cost. The identity is the profile (`causal`, 1), the manifest, the composed domain and every fragment reference, the snapshot digest, the problem digest and the planner configuration. `NominalPlan` stays the 2.4 contract.
- **The independent validator.** `validate_causal_plan` reads the composed domain and the problem from their text (`planning.causal_pddl`) and replays the plan: binding, argument types, preconditions, effects (deletions, then additions) and cost of each step, then the goal and the total. It covers exactly what `planning/domain-fragment@1` admits, and rejects any other construction.

## Not yet

- The closed loop (#934 PR 3b): executing a plan's actions through their bindings, confirming each effect by a new projection of the observed manifest, bounded replanning and the execution outcomes.
- Checkpoint identity, profile migration and rollback, and the opt-in wiring into the runtime with the fail-closed catalogue on the production path (#934 PR 3c, #1012). Its gates, recorded in #1012:
  - the variable context: the projection reads the manifest's variables, the canonical build the delivered payload's;
  - content revision: a result's validity relies on the executor's #840 invalidation, not on a revision stored in its provenance;
  - `unresolved` formulas, left out here, must stay pending for human review;
  - the render capability a crop needs (`pdf.render`), the whole catalogue identity, and the observed effects of each action;
  - the legacy alternatives (vision fallback, human review) as fragments or as listed exceptions.
- Exhausted attempts as degradation evidence (closed loop, #934 PR 3b).
- Differential validation against the 2.4 profile and the `math-reference` case (#934 PR 4, #1010).
