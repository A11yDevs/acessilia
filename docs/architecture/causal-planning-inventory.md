# Causal planning inventory and baseline (#934, PR 1)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](causal-planning-inventory.pt-br.md)

This is the first step of [#934](https://github.com/A11yDevs/acessilia/issues/934): move the causal composition of workflows from the core's Python into the symbolic PDDL domain. It records which Python rules decide the composition today, what they are, and how much they weigh, before any of them moves. The decisions that follow from it are in [ADR-0037](../adr/0037-causal-planning-profile.md).

Two files are the source of truth, and this page summarizes them:

- [`causal-planning-inventory.json`](causal-planning-inventory.json): the curated concerns. Each one binds real source symbols (`path::Qualified.name`); a test refuses a symbol that does not exist.
- [`causal-planning-baseline-0.3.43.json`](causal-planning-baseline-0.3.43.json): the measured baseline. It is produced by [`scripts/bench/causal_planning.py`](../../scripts/bench/causal_planning.py) at the revision the inventory names. The tool refuses a working tree whose runtime differs from that revision.

[`causal-planning-baseline-0.3.34.json`](causal-planning-baseline-0.3.34.json) is the same measurement at Core 0.3.34 (`61229c78`), kept for comparison.

## Where the composition is decided today

The domain (2.4) has three generic actions: `start-job`, `execute-obligation` and `complete-job`. A method is an object, and the nominal effect of an action is "the obligation is satisfied". Everything else is decided in Python before the problem reaches a planner:

- **Detectors and templates** create the obligations. These are the intermediate goals, for example `verbalize-formula` for every formula or `recognize-formulas` for the document.
- **Reconciliation and coverage rules** declare their dependencies.
- **A method list per kind** fixes the alternatives, each with a cost.
- The compiler projects the already-built closure of selected obligations. The default planner (`InternalReferencePlanner`) orders it topologically and picks the cheapest runnable method locally. Fast Downward solves the same problem, but it receives the decomposition already made.

## The concerns, classified

The inventory holds 25 curated concerns, not an exhaustive count of rules. A source symbol may play several roles.

| Classification | Concerns | What it is | Destination under #934 |
|---|---|---|---|
| **causal** | `base-needs`, `type-reclassification`, `document-causality` | Python decides which intermediate goals exist, their order and their alternatives | Becomes domain structure: typed actions, preconditions and effects (ADR-0037) |
| **mixed** | `text-needs`, `layout-needs`, `fusion-needs`, `formula-recognition`, `formula-methods`, `canonical-math` | Perception or a local algorithm interleaved with causal choices | Split: perception and evaluation stay in Python; the causal part moves |
| **projection** | `need-materialization`, `availability`, `problem-projection`, `planning-seam`, `retired-kinds` | Builds facts, identities and the problem from observed state | Stays in Python; it projects new facts instead of prebuilt chains |
| **policy** | `bootstrap`, `document-coverage`, `delivery-policy`, `replan-policy` | Admission, criticality, budgets, goals | Stays in Python as policy, stated as goals and constraints |
| **verification** | `nominal-validation`, `derived-invalidation`, `observed-execution`, `checkpoint-identity` | Independent checks of plans, results and resumed state | Stays; it validates the new profile's semantics too |
| **operational** | `local-runtime-debt`, `formula-sdk` | Local execution and SDK composition | #804 and #639, not #934 |
| **legacy-search** | `reference-search` | The internal planner's specialized search | Reference for domain 2.4 only; the new profile does not run on it |

## Rules duplicated between Python and PDDL

- **Dependencies:** `document-causality` declares the edges between document steps in Python, and the compiler projects them as PDDL facts. The ordering is therefore stated once in Python and replayed in PDDL, never inferred by the planner.
- **Alternatives:** `base-needs` and `formula-methods` give every kind its method list and costs. In the domain, the alternatives are only `admissible` facts over those lists.
- **Readiness:** `reference-search` and `nominal-validation` both re-derive which obligation is ready from the same dependency facts.

These duplications are the measure of the work: in the new profile, each should be stated once, as domain structure.

## Scope already delivered by other issues

| Issue | Delivered | What #934 reuses |
|---|---|---|
| #640 | Enrichment steps moved into the plan (M1–M4b); closed loop with failure and discovery replans and budgets; resume from checkpoints; job goals kept apart from the plan selection (#883); declared step predecessors (#865) | The executor, checkpoints, replan budgets and the differential harness. The composition of fragments (#640 PR 2) is a dependency and is not reimplemented |
| #804 | 16 transitional methods remain. `norm-fix` was migrated; `latex-normalizer` (#977), `rep-guard` (#988) and `pandoc-code` (#997) were retired after the pre-migration audit | The retirement mechanism (`manifest/retired.py`, `pipeline/retired_checkpoints.py`) and the audit policy in `toolbox-runtime-placement` |
| #735 | Toolbox as the single operational executor; separation of the operational SDK; MCP transport | Capability bindings by id and exact version |
| #871 | Formula conversions carry provenance and are invalidated selectively (ADR-0036) | A pilot fact about a conversion must carry the same provenance |

## Baseline (Core 0.3.43, `ee453806`)

Static weight of the curated concerns. These are upper bounds, not a removal target:

| | 0.3.34 | 0.3.43 |
|---|---|---|
| Curated concerns | 24 | 25 (`retired-kinds` added) |
| Nonblank lines in the curated function spans | 1,804 | 1,920 |
| Core module lines (nonblank, bounding modules) | 7,348 | 7,906 |
| Core functions in those modules | 296 | 316 |
| Transitional local methods | 19 | 16 |

Whole pipeline per differential case. This is an offline contract simulator: no network and no real provider latency.

| Case | Compilations | Searches | Executions | Capability calls | Calls outside the executor |
|---|---|---|---|---|---|
| degraded | 2 | 2 | 2 | 17 | 3 |
| dual-provider | 2 | 2 | 2 | 23 | 10 |
| formulas | 2 | 2 | 2 | 19 | 5 |
| inline-math | 1 | 1 | 1 | 15 | 7 |
| mostly-visual | 2 | 2 | 2 | 6 | 2 |
| multi-page | 1 | 1 | 1 | 17 | 3 |
| tables | 1 | 1 | 1 | 6 | 2 |
| text-and-picture | 1 | 1 | 1 | 6 | 2 |
| text-normalization | 1 | 1 | 1 | 4 | 2 |

"Calls outside the executor" are the bootstrap (extraction and media inspection) and the canonical build. In `formulas`, the canonical build makes 3 `math.verbalize` calls that the plan does not contain (`canonical-math`, ADR-0036). A causal profile that claims to plan every semantic step has to account for them.

Wall-clock medians are in the JSON. They vary between runs of the simulator and are not compared here.

## Limits

- The inventory is curated, not exhaustive, and its LOC figures bound whole modules.
- The default internal backend is measured; Fast Downward is validated separately by the pinned CI (#790).
- Each case runs in a fresh process, and its memory figure includes imports.
