# The PDDL pipeline — Agno, manifest, PDDL, comparison and nominal execution

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](pddl_pipeline.pt-br.md)

## Purpose

This release validates the minimal cycle:

```text
document
  → Informational-Structural Agent (Agno + Toolbox)
  → processing-manifest.json
  → Planner Agent (Agno + PDDL tools)
  → problem.pddl
  → nominal-plan.json
  → Executor Agent (Agno Workflow)
  → execution-report.json + revised manifest
```

Agno coordinates the tools and the workflow. Extraction, problem compilation,
contract validation and effect application are deterministic functions.
No LLM writes PDDL directly.

## macOS compatibility

- Python 3.12;
- `agno==3.0.5`;
- Fast Downward optional.

```bash
uv sync --extra dev
uv run python scripts/generate_pddl_schemas.py
uv run pytest
```

Agno is pinned in `pyproject.toml` and locked in `uv.lock`. Structure extraction
runs on the Acessilia Toolbox ([ADR-0003](adr/0003-remote-only-operational-capabilities.md)),
so Docling is not installed locally.

Fast Downward is only required when using `--planner fast-downward` or
`--planner both`. The `internal` backend is the pipeline's reference planner and works
without any external binary.

## 1. Informational-Structural Agent

`InformationalStructuralAgent` builds an `agno.agent.Agent` with the tool
`extract_processing_manifest`. The Python method `process()` uses the same
deterministic implementation, which allows testing without an LLM call.
An Agno model can be injected via the `model` argument; the CLI needs no API key
because it invokes the deterministic tool directly.

The structure comes from the Toolbox through `ToolboxManifestExtractor`, so the
`manifest` and `pipeline` commands need a reachable Toolbox (`TOOLBOX_BASE_URL`,
see `.env.example`).

```bash
uv run python scripts/pddl_pipeline.py manifest document.pdf \
  -o output/processing-manifest.json \
  --no-ocr
```

Manifest 1.1 adds to each obligation:

- the admissible methods;
- a non-negative integer cost per method;
- the observed attempts;
- the outcome of every attempt.

The file is only persisted after it passes the Pydantic model and JSON
Schema Draft 2020-12.

## 2. Planner Agent and PDDL processor

`PlannerAgent` loads an inseparable pair:

- `core/planning/domains/domain_v2.4.pddl`;
- `core/planning/domains/domain_description_v2.4.md`.

The loader checks version, name, hashes and mandatory clauses. The compiler:

1. picks the root obligations;
2. computes the transitive closure of their predecessors;
3. projects state, types, dependencies, methods, attempts and costs;
4. generates `problem.pddl`;
5. requires `(:metric minimize (total-cost))`;
6. validates the projection before invoking any planner.

```bash
uv run python scripts/pddl_pipeline.py plan output/processing-manifest.json \
  -o output
```

By default, obligations already marked as `selected` are the roots. If none are
marked, all unsatisfied obligations are selected. To choose specific roots:

```bash
uv run python scripts/pddl_pipeline.py plan output/processing-manifest.json \
  -o output \
  --select obligation-describe-image-000012
```

### Backends

Internal planner:

```bash
uv run python scripts/pddl_pipeline.py plan output/processing-manifest.json \
  -o output \
  --planner internal
```

Fast Downward:

```bash
uv run python scripts/pddl_pipeline.py plan output/processing-manifest.json \
  -o output \
  --planner fast-downward \
  --fast-downward /path/to/fast-downward.py \
  --fast-downward-search 'astar(blind())'
```

`astar(blind())` is the conservative default because it preserves costs and supports
domain axioms/derived predicates. An alias can be given explicitly with
`--fast-downward-alias`, as long as its heuristics support the features of the current
domain (axioms and derived predicates). CI checks Fast Downward 26.6 against the current domain
([#790](https://github.com/A11yDevs/acessilia/issues/790)).

The internal backend is not meant to replace a general-purpose planner. It exploits
the specific structure of the domain: it sorts the obligations DAG and picks the
cheapest admissible, runnable, never-tried method. It is a simple, reproducible oracle for
validating the pipeline.

### Running both backends

For differential studies:

```bash
uv run python scripts/pddl_pipeline.py plan output/processing-manifest.json \
  -o output \
  --planner both \
  --fast-downward /path/to/fast-downward.py \
  --fast-downward-search 'astar(blind())' \
  --preferred-plan internal
```

The domain is loaded once and the manifest compiled once, so both backends receive
the exact same bytes of `domain_v2.4.pddl` and `problem.pddl`, identified by SHA-256.

The outputs are:

```text
output/
├── problem.pddl
├── nominal-plan.internal.json
├── nominal-plan.fast-downward.json
├── nominal-plan.json
└── planning-comparison.json
```

`nominal-plan.json` is a logical copy of the backend defined by `--preferred-plan`
and can be supplied directly to the Executor. The default is `internal`; use
`--preferred-plan fast-downward` to run the Fast Downward plan.

If only one backend solves the problem, its plan is still preserved and the report
receives the verdict `inconclusive`. The command stops producing the canonical plan
only when exactly the preferred backend fails.

## 3. Comparison for studies

Before comparison, each plan passes independent validation of:

- domain and problem identity and hashes;
- closure of the selected obligations;
- preconditions and causal order;
- an admissible, available and not-yet-tried method;
- the type and cost of every obligation;
- termination in `complete-job`.

The report distinguishes four verdicts:

| Verdict | Meaning |
|---|---|
| `identical` | same actions, parameters, methods, costs and order |
| `equivalent` | same semantic content and cost, differing only in the order between independent actions |
| `different` | both solve, but cost, methods, actions or closure diverge |
| `inconclusive` | at least one backend did not produce a valid plan |

Beyond the verdict, `planning-comparison.json` records:

- wall time per backend;
- configuration and statistics published by Fast Downward;
- total cost and number of steps;
- closure equality and executed obligations; methodology agreement between backends;
- method selection equality;
- action sequence and action-multiset equality;
- the cost delta in the direction Fast Downward minus internal;
- each result's exclusive steps; error type and message, when applicable.

A costly coincidence match is not treated as equivalence. Conversely, an order
difference between causally independent obligations is not mistakenly classified as a
divergence.

## 4. Nominal JSON plan

The plan contains:

- domain and description identity and hashes;
- manifest identity, revision and hash; problem.pddl hash; planning backend; selected closure;
- total expected cost;
- typed, ordered actions.

The effect of `execute-obligation` means success in the nominal model. The Executor
only confirms that effect after the handler returns both `success=true` and
`validated=true`.

## 5. Executor Agent with Agno Workflow

Each action in the plan becomes an `agno.workflow.Step`. The Workflow executes steps
in sequence and stops on the first error.

Dry-run, without confirming effects:

```bash
uv run python scripts/pddl_pipeline.py execute \
  output/processing-manifest.json \
  output/nominal-plan.json \
  -o output/execution
```

Real execution requires handlers:

```bash
uv run python scripts/pddl_pipeline.py execute \
  output/processing-manifest.json \
  output/nominal-plan.json \
  -o output/execution \
  --live \
  --handler-module meu_projeto.handlers
```

The module must provide:

```python
from acessilia_core.execution.models import MethodResult


def describe_image(manifest, obligation_id):
    # invokes the tool, validates the result and produces artifacts
    return MethodResult(
        success=True,
        validated=True,
        message="Validated description",
        artifacts=[],
    )


def register_handlers(registry):
    registry.register("vision-description", describe_image)
```

The registry is bound as in a service run (`bind_run`): a handler that needs
the run's configuration or ports declares them after `*`, annotated with their
type (`*, config: CoreConfig`, `*, ports: RunPorts`). A handler that breaks
this contract stops `execute` before the plan runs (#543).

On failure:

- the attempt is recorded in the manifest; the effect `satisfied` is not confirmed;
- the report flags a failure or `replan-required`; a fresh compilation emits `(tried obligation method)`;
- the planner picks an alternate, when any remains.

A handler that adds content may also add its processing needs: after
`rescue-omitted` restores a block, the block's own obligations
(`normalize-text`, `repair-legacy-unicode`, `repair-heading-hierarchy`, ...)
join the manifest (#594). No plan covers them yet, so when the handler
succeeds the executor selects them and, if one is still open, reports
`replan-required`. The rest of the plan still runs first, as after a failed
method, and `complete-job` checks the plan's selection plus these new goals.
The replan takes them as roots, within the failure and discovery budgets. A
checkpoint resume keeps the selection the checkpoint recorded for an
obligation the plan's manifest does not have: selected if the handler that
added it succeeded, not selected if it failed.

`Obligation.selected` is a job goal; `NominalPlan.selected_obligations` is
the current plan's scope ([ADR-0031](adr/0031-job-goals-and-plan-selection.md),
#883). A partial plan leaves the other goals selected. Open goals outside
its scope carry an optional `deferred_reason`: `outside-plan`, or
`failure-budget-exhausted` when discovery policy excludes otherwise
replannable failed work and its dependents. Exhausted or permanently blocked
work uses the broader `outside-plan`, which promises no future eligibility.
Replan decisions recompute reasons even with no roots. The payload includes them.
Taking up a deferred goal in a later plan clears the reason. The final
delivery check judges every open goal: a critical one fails the job, a
retryable refinement leaves a warning and prevents caching, even if the plan
completed. The existing human-review-only cache exception still applies.
Old checkpoints remain readable and keep their hashes when no deferral is
present; resumes recover cleared goal flags only if the planning manifest
retains them. If both manifests already lost a goal, it cannot be inferred.

### 5.1 `dual-provider-fusion` method

The `dual-provider-fusion` method (Phase 5) represents extraction fused from
two toolbox providers (default `docling` + `mineru`) via `docstruct.fusion`.
The handler registered in `METHOD_HANDLERS` (`libs/core/src/acessilia_core/pipeline/handlers/registry.py`)
reuses `acessilia_core.pipeline.fusion.extract_fused`, persists the fused payload to
`data_dir/artifacts/fusion/<obligation_id>.json`, and returns it in
`MethodResult.artifacts`. The `ExecutorAgent` then incorporates the artifact
into the manifest and associates its `artifact_id` with the executed attempt
(provenance).

The handler is **strict**: if only one provider participated (the
single-provider fallback inside `extract_fused`), the planned
`dual-provider-fusion` action is treated as a **failure**, recording
`(tried ...)` and allowing replanning to a single-provider method. This keeps
the planned semantics aligned with what actually executed.

Compilation rules:

- only emitted as admissible when `FUSION_MODE=dual`;
- cost higher than the single-provider equivalent, so the planner prefers it
  only when text quality is critical or the single method is unavailable;
- the PDDL domain itself is unchanged — `dual-provider-fusion` is just another
  `method` symbol with its own `supports`/`admissible`/`execution-cost`.

The `FusionAgent` (`libs/core/src/acessilia_core/agents/fusion_agent.py`) exposes the
deterministic tools `fuse_providers`, `audit_document`, `classify_block` and
`needs_reinfer` over the pure `docstruct` library, following the same
deterministic-core + optional-Agno-envelope pattern as the
Informational-Structural agent. See [docstruct_algorithms.md](docstruct_algorithms.md)
for how the underlying algorithms work.

### 5.3 Agents added for Dr.DocBench (PR #125)

Four more agents follow the same pattern (pure `process_*` method + JSON tool
envelope), each wrapping a deterministic policy from `docstruct`:

| Agent | Tools | Library |
|---|---|---|
| `AdjudicationAgent` | `route_page`, `decide_from_transcription`, `filter_decisions`, `judge_pair`, `should_judge`, `select_page`, `swap_low_agreement`, `oracle_headroom` | `fusion.adjudication`, `fusion.judge`, `fusion.page_select`, `fusion.oracle` |
| `PageLevelAgent` | `fuse_page`, `select_page`, `swap_low_agreement`, `page_agreement`, `join_tail`, `move_header_footer_to_end`, `upscale_factor`, `decide_orientation` | `fusion.page_select`, `fusion.tailjoin`, `fusion.hf_end`, `imaging.policy` |
| `OrderAdjudicationAgent` | `parse_order`, `kendall_tau`, `complete_order`, `adjudicate_order`, `refine_reading_order` | `fusion.xycut` |
| `TableSpecialistAgent` | `extract_table`, `normalize_table`, `is_valid_table`, `build_candidates`, `select_table`, `select_greedy` | `fusion.table_specialist` |

`FusionAgent` also gained the deterministic post-processing tools
(`chunk_verse`, `extract_line_numbers`, `join_tail`, `guard_repetition`,
`normalize_text`, `normalize_formula`, `refine_reading_order`,
`move_header_footer_to_end`).

The domain v2.3 adds the matching obligation kinds (`adjudicate-page`,
`fuse-providers`, `refine-reading-order`, `normalize-formula`,
`rescue-omitted-block`, `guard-repetition`, `join-tail-blocks`,
`select-table-source`, `chunk-verse`, `extract-line-numbers`,
`normalize-text`, `repair-legacy-unicode`). Since Core 0.3.37 (#804), no
obligation of kind `normalize-formula` is planned: the formula conversions
strip the delimiters immediately. After #1111 (following #804), the
detector stopped emitting the `normalize-formula-detected` observation on
new manifests too, so the kind now appears only in historical or legacy
manifests — which `ProcessingManifest.model_validate` still accepts and
which drop theirs before planning. Since Core 0.3.39 (#986), `guard-repetition` is
observation-only too: its count describes the fusion's intermediate merge,
guarded against the providers' own texts, and re-guarding the delivered text
without references failed the job or cut legitimate repetition. The PDDL structure is unchanged: each is an ordinary
`obligationkind` symbol with its own `supports`/`admissible`/`execution-cost`.
Deterministic methods cost 5–15; model-consuming methods cost 40–60, so the
planner only reaches for them when the deterministic path is unavailable.

## 6. End-to-end execution

```bash
uv run python scripts/pddl_pipeline.py pipeline document.pdf \
  -o output/job-001 \
  --no-ocr \
  --planner both \
  --fast-downward /path/to/fast-downward.py \
  --preferred-plan internal \
  --execute-dry-run
```

Key outputs:

```text
output/job-001/
├── processing-manifest.json
├── problem.pddl
├── nominal-plan.json
├── nominal-plan.internal.json
├── nominal-plan.fast-downward.json
├── planning-comparison.json
├── manifest-after-execution.json
└── execution-report.json
```

## 7. Versioned contracts

| File | Contract |
|---|---|
| `processing_manifest.schema.json` | structure, observations, obligations, costs and attempts |
| `nominal_plan.schema.json` | auditable nominal plan |
| `causal_plan.schema.json` | a plan of the causal profile: actions of a composed domain, the element ids they transform, their `capability@version` bindings and the plan's identity; validated by `planning.causal_plan.validate_causal_plan`, not yet wired into the runtime ([causal planning pilot](architecture/causal-planning-formulas.md)) |
| `causal_checkpoint.schema.json` | the checkpoint of a causal planning job: its identity (profile, composed domain and fragments, catalogue, bindings, policy and bounds), the last observed manifest, budgets, withdrawals, confirmed deliveries and history; read by `execution.causal_checkpoint.decide_resume`, not yet wired into the runtime |
| `planning_comparison.schema.json` | the outcome of both planners' comparison, normalized |
| `execution_report.schema.json` | observed steps and replan decision |
| `domain_v2.4.pddl` | general action and cost semantics |
| `domain_description_v2.4.md` | human contract and compiler rules |
| `planning/schemas/domain-fragment-1.schema.json` | `planning/domain-fragment@1`: a curated PDDL fragment of one capability at its exact version, or of the core; composed by `planning.fragments.compose`, not yet wired into the runtime ([ADR-0038](adr/0038-domain-fragment-contract.md)) |

The six schemas of the root `schemas/` directory are generated from the Pydantic models; the fragment schema is written by hand, as package data of the core, until the Toolbox publishes it (ADR-0038):

```bash
uv run python scripts/generate_pddl_schemas.py
```

CI must fail if any generated file diverges from the versioned schemas.

## Limitations

- one document/job per PDDL instance; the internal planner covers only the 2.2 obligations domain;
- the comparison covers plans and metrics published by both backends, not artifact quality at runtime;
- description, linearization, verbalization and export methods still need registration in real form;
- the workflow halts after a failure and returns state to the Planner; the automatic replan loop is left for the next iteration.
