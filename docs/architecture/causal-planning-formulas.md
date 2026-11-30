# Causal planning pilot: formulas (#934, PR 2)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](causal-planning-formulas.pt-br.md)

The first family planned under the causal profile of [ADR-0037](../adr/0037-causal-planning-profile.md). The domain is composed from curated fragments ([ADR-0038](../adr/0038-domain-fragment-contract.md)), and the problem is projected from the observed formulas. **It is not wired into the runtime yet** ([#1012](https://github.com/A11yDevs/acessilia/issues/1012)): domain 2.4 stays the default, and only Fast Downward plans this problem.

## What changes against domain 2.4

In domain 2.4, `verbalize-formula` is one obligation per formula with two alternative methods, `mathml` and `latex-verbalizer`. The plan produces one of them, and the canonical build regenerates the rest outside the plan (`canonical-math` in the [inventory](causal-planning-inventory.md)).

In the pilot, there is no obligation. The goal is the delivery of each formula, and the planner composes the steps:

| Action | Fragment | Needs | Gives | Cost |
|---|---|---|---|---|
| `recognize-formula` | `math.recognize@1` | `has-region` | `has-latex` | 15 (`formula-recognizer`) |
| `convert-formula-to-mathml` | `math.convert@1` | `has-latex` | `has-mathml` | 10 (`mathml`) |
| `verbalize-formula` | `math.verbalize@1` | `has-latex` | `has-speech` | 20 (`latex-verbalizer`) |
| `deliver-formula` | core, symbolic | `has-mathml`, `has-speech` | `formula-delivered` | 0 |
| `deliver-formula-degraded` | core, symbolic | `has-latex`, `degradation-allowed` | `formula-delivered` | 1000 |

- Conversion and verbalization are independent routes from LaTeX, as the real contracts are: `math.verbalize` reads LaTeX, not MathML.
- The costs are the legacy method costs (`DEFAULT_METHOD_COSTS`), so the two profiles stay comparable.
- The degraded route is expensive so that it never wins over a viable accessible one.

The fragments are package data in `libs/core/src/acessilia_core/planning/domains/fragments/`. They are curated in the core until the Toolbox serves them ([acessilia-toolbox#221](https://github.com/A11yDevs/acessilia-toolbox/issues/221)).

## Facts and their evidence

`planning.causal_formulas.compile_formula_problem(manifest, offered=...)` is a pure projection: no Toolbox call, no change to the manifest.

| Predicate | Evidence |
|---|---|
| `has-latex` | LaTeX markup in the text, or `metadata.latex_markup` |
| `has-region` | a page in a source that can be rendered, and no recognition recorded yet |
| `has-mathml`, `has-speech` | a non-empty result that is still current under the document's variables (`formula_conversions.conversion_is_current`) |
| `degradation-allowed` | policy: the snapshot cannot offer `math.convert@1` and `math.verbalize@1`, and the formula keeps its LaTeX |

A result is current when this core produced it and the variables it used mark the same LaTeX as the document's current ones. A result of unknown origin (the extractor, a legacy checkpoint) or one corrected outside the core is kept, as ADR-0036 keeps it. The presence of a key alone is not evidence.

A formula classified `unresolved` is left out, as the recognition step leaves it out: classification stays perception, in Python.

## Catalogue snapshot and identity

`offered` is required. It holds the snapshot's `capability@version` refs. A fragment the snapshot does not offer is left out, so its actions do not exist for the planner. The result carries:

- the composed domain, with its fragment references and action bindings;
- the problem text and its digest;
- the digest of the snapshot;
- the map from PDDL objects to element ids.

## Planned outcomes

The pinned Fast Downward job solves problems compiled from manifests:

- a formula without LaTeX is recognized, converted and verbalized, then delivered;
- a formula with LaTeX is not recognized;
- a formula whose results are all current is only delivered;
- a current result is reused, and only the stale one is redone;
- without `math.verbalize@1` in the snapshot, the formula is delivered degraded;
- a formula with no LaTeX and no region has no plan.

## Not yet

- Wiring into the planner, the executor and the checkpoints, and the fail-closed catalogue on the production path (#1012, #934 PR 3).
- Exhausted attempts as degradation evidence (closed loop, #934 PR 3).
- Differential validation against the 2.4 profile and the `math-reference` case (#934 PR 4, #1010).
