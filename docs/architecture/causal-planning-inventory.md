# Causal planning inventory and baseline (#934, PR 1)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](causal-planning-inventory.pt-br.md)

This is the first step of [#934](https://github.com/A11yDevs/acessilia/issues/934): move the causal composition of workflows from the core's Python into the symbolic PDDL domain. It records which Python rules decide the composition today, what they are, and how much they weigh, before any of them moves. The decisions that follow from it are in [ADR-0037](../adr/0037-causal-planning-profile.md).

## Files

These files are the source of truth, and this page summarizes them:

| File | Role |
|---|---|
| [`causal-planning-inventory.json`](causal-planning-inventory.json) | The **live** inventory: curated concerns, each bound to real source symbols (`path::Qualified.name`). It changes as rules move; a test refuses a symbol that does not exist at `HEAD`. |
| [`causal-planning-inventory-0.3.43.json`](causal-planning-inventory-0.3.43.json), [`causal-planning-inventory-0.3.34.json`](causal-planning-inventory-0.3.34.json) | **Frozen** snapshots, one per baseline. They are never edited. |
| [`causal-planning-baseline-0.3.43.json`](causal-planning-baseline-0.3.43.json) | The current baseline, at Core 0.3.43 (`ee453806`), measured with the 0.3.43 snapshot. |
| [`causal-planning-baseline-0.3.34.json`](causal-planning-baseline-0.3.34.json) | The historical baseline, at Core 0.3.34 (`61229c78`), measured with the 0.3.34 snapshot. Kept for comparison. |

Each baseline records the digests of its inventory, its tool ([`scripts/bench/causal_planning.py`](../../scripts/bench/causal_planning.py)) and the AST metric (`scripts/architecture_metrics.py`). A test checks that every archived baseline names its frozen snapshot by digest and that its phase counts add up. Timings are not compared.

| Baseline | Revision | Inventory | Tool version |
|---|---|---|---|
| 0.3.34 | `61229c78` | `causal-planning-inventory-0.3.34.json` | `6055d8ac:scripts/bench/causal_planning.py` (schema 1) |
| 0.3.43 | `ee453806` | `causal-planning-inventory-0.3.43.json` | the commit that last wrote the baseline (`git log -1 -- docs/architecture/causal-planning-baseline-0.3.43.json`), schema 2 |

When a migration removes a symbol, the live inventory is updated and records where the rule went. The snapshots and archived baselines stay as they are.

## How a baseline is produced

The tool measures one revision. It refuses to run when the runtime differs from that revision, in either sense:

- **Files:** a tracked change or an untracked file under the runtime sources (`libs/*/src`, `backend`, `tests/differential`, the `pyproject.toml` files and `uv.lock`).
- **Imports:** `acessilia_core`, `acessilia_sdk` or `docstruct` loaded from anywhere other than this checkout's `libs/*/src` (a wheel or another checkout), or a domain file outside it.

The measuring files (the tool, the metric, the inventory) may be newer than the revision. The runtime may not. The Fast Downward pin is read from the measured revision and recorded as informative, because the internal backend does not run it.

Procedure:

```bash
git worktree add ../measure <revision>
cd ../measure
uv sync --frozen                    # editable install of libs/* from uv.lock
# copy in the tool, metric and inventory snapshot if they are newer than <revision>
uv run python scripts/bench/causal_planning.py --revision <revision> \
  --inventory docs/architecture/causal-planning-inventory-<version>.json \
  --out docs/architecture/causal-planning-baseline-<version>.json
```

The static part alone can be reproduced for any revision, because it reads the sources from Git and runs nothing:

```bash
uv run python scripts/bench/causal_planning.py --static-only --revision 61229c78 \
  --inventory docs/architecture/causal-planning-inventory-0.3.34.json
```

This reproduces the static figures of the 0.3.34 baseline exactly.

## Where the composition is decided today

The domain (2.4) has three generic actions: `start-job`, `execute-obligation` and `complete-job`. A method is an object, and the nominal effect of an action is "the obligation is satisfied". Everything else is decided in Python before the problem reaches a planner:

- **Detectors and templates** create the obligations. These are the intermediate goals, for example `verbalize-formula` for every formula or `recognize-formulas` for the document.
- **Reconciliation and coverage rules** declare their dependencies.
- **A method list per kind** fixes the alternatives, each with a cost (`method-costs`).
- The compiler keeps the closure of the selected goals through those declared edges (`problem-closure`) and projects it. The default planner (`InternalReferencePlanner`) orders it topologically and picks the cheapest runnable method locally. Fast Downward solves the same problem, but it receives the decomposition already made.

## The concerns, classified

The live inventory holds 28 curated concerns, not an exhaustive count of rules. A source symbol may play several roles. A rule's optional `roles` name the parts of a mixed or multi-role symbol; only the causal part is meant to move, not all the code of a symbol.

| Classification | Concerns | What it is | Destination under #934 |
|---|---|---|---|
| **causal** | `base-needs`, `type-reclassification`, `document-causality` | Python decides which intermediate goals exist, their order and their alternatives | Becomes domain structure: typed actions, preconditions and effects (ADR-0037) |
| **mixed** | `text-needs`, `layout-needs`, `fusion-needs`, `formula-recognition`, `formula-methods`, `canonical-math`, `problem-closure`, `degraded-release` | Perception, policy, verification or a local algorithm interleaved with causal choices | Split by `roles`: perception, policy and evaluation stay in Python; the causal part moves |
| **projection** | `need-materialization`, `availability`, `problem-projection`, `planning-seam`, `retired-kinds` | Builds facts, identities and the problem from observed state | Stays in Python; it projects new facts instead of prebuilt chains |
| **policy** | `bootstrap`, `document-coverage`, `delivery-policy`, `replan-policy`, `method-costs` | Admission, criticality, preferences, budgets, goals | Stays in Python as policy, stated as goals, constraints and action costs |
| **verification** | `nominal-validation`, `derived-invalidation`, `observed-execution`, `checkpoint-identity` | Independent checks of plans, results and resumed state | Stays; it validates the new profile's semantics too |
| **operational** | `local-runtime-debt` | Local execution; the SDK composition (`formula-sdk`) was removed in #639 | #804, not #934 |
| **legacy-search** | `reference-search` | The internal planner's specialized search | Reference for domain 2.4 only; the new profile does not run on it |

Revisions after the first review of PR #1008:

- `problem-closure` is split from `problem-projection`. `_dependency_closure` decides which subgoals are relevant through the declared edges, which is causal, and refuses cycles and unknown dependencies, which is verification. `_resolve_roots` stays in `problem-projection`: it reads the job's goal selection and decides no order.
- `degraded-release` is split from `document-causality`. `_release_exhausted` applies a policy decision (a non-critical step may be degraded) by rewriting edges, which is causal.
- `method-costs` (`DEFAULT_METHOD_COSTS`) is added as policy: a preference between alternatives that becomes action costs in the new profile.
- `need-materialization` and `formula-methods` gain `roles`, separating projection, policy, causal, verification and operational parts.

## Rules duplicated between Python and PDDL

- **Dependencies:** `document-causality` declares the edges between document steps in Python, and the compiler projects them as PDDL facts. The ordering is therefore stated once in Python and replayed in PDDL, never inferred by the planner.
- **Alternatives:** `base-needs`, `method-costs` and `formula-methods` give every kind its method list and costs. In the domain, the alternatives are only `admissible` facts over those lists.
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

Static weight of the curated concerns. Nonblank lines of function spans and of whole modules are **upper bounds** of maintenance, not causal LOC to remove: a mixed symbol's span is not all causal, and a module holds much more than the curated symbols.

The two inventories differ, so the comparison separates the common cohort from what was added:

| | 0.3.34 | 0.3.43 |
|---|---|---|
| Common cohort: the 24 concerns of 0.3.34 (including the parts split off as `problem-closure` and `degraded-release`), nonblank function span lines | 1,804 | 1,865 |
| Added in 0.3.43: `retired-kinds` (#977) | — | 55 |
| Added in 0.3.43: `method-costs`, a declaration (43 nonblank lines, outside the function spans) | — | — |
| All curated function spans, deduplicated | 1,804 | 1,920 |
| Core module lines (nonblank, bounding modules) | 7,348 | 7,906 |
| Core functions in those modules | 296 | 316 |
| Transitional local methods | 19 | 16 |

The largest change in the cohort is `derived-invalidation`, from 29 to 85 lines, which is the selective invalidation of #871.

Per family at 0.3.43 (nonblank function span lines; a span shared by two concerns counts in both):

| Family | Concerns | Lines |
|---|---|---|
| formulas | 4 | 516 |
| document | 6 | 369 |
| planning | 5 | 258 |
| recovery | 2 | 180 |
| execution | 1 | 132 |
| fusion | 1 | 84 |
| capabilities | 3 | 82 |
| text | 1 | 76 |
| layout | 1 | 63 |
| lifecycle | 1 | 55 |
| delivery | 1 | 49 |
| bootstrap | 1 | 48 |
| output | 1 | 8 |

Whole pipeline per differential case, on the **internal backend** only. This is an offline contract simulator: no network, no real provider latency, the catalogue gate off, and a fake Toolbox that does not fail, so calls equal attempts.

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

Calls are counted as the Toolbox receives them, by phase. They do not map one to one onto actions. "Calls outside the executor" are the bootstrap (extraction and media inspection), which is legitimate, and the canonical build. A call outside the executor is not a violation by itself. In `formulas`, though, the canonical build makes 3 `math.verbalize` calls that the plan does not contain (`canonical-math`, ADR-0036). A causal profile that claims to plan every semantic step has to account for them.

Wall-clock medians are in the JSON. They vary between runs of the simulator and are not compared here. They measure the internal backend and are not the reference of ADR-0037's performance gate, which compares like with like on Fast Downward (#1009).

### Between 0.3.34 and 0.3.43

Eight of the nine cases keep the same canonical output; their calls differ only by `document.text.normalize`, after `norm-fix` moved to the Toolbox (#804). In `dual-provider`, the canonical output changes and `math.convert` drops from 5 to 4 calls. That is the change #871 intended and recorded in the differential references (`intended.json`, "core 0.3.40 (#871)"): the conversion of the routed page's formula is now preserved instead of redone. The case description now says the same, as #1005 resolved; the two baselines are not equivalent in output, and the difference is explained, not hidden.

## Limits

- The inventory is curated, not exhaustive, and its LOC figures are upper bounds.
- Only the default internal backend is measured. Fast Downward is validated separately by the pinned CI (#790); its instrumentation and a comparable reference are #1009.
- The harness is offline (#1010 plans the catalogue, availability and failure scenario and the semantic comparator).
- Each case runs in a fresh process, and its memory figure includes imports.
