# The projection of observed state into PDDL (#640, PR 1)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](pddl-state-projection.pt-br.md)

[ADR-0029](../adr/0029-symbolic-core-every-step-planned.md) compiles each
planning problem from observed state: the manifest's facts, the obligations,
the results already recorded and one catalogue snapshot. This page documents
what `PddlProblemCompiler.compile` (`planning/pddl_processor.py`) projects
today, for domain v2.4, and what is still missing.
`libs/core/tests/test_pddl_state_projection.py` has one test per rule, so a
change to the projection is a visible diff.

## Inputs

`compile(manifest, *, selected_roots=None, unavailable_methods=(), catalogue=None)`. The
orchestrator calls it through the `PlanningEngine` (#744) with a
`PlanningProblem`:

- `manifest`: the processing manifest, as observed so far;
- `selected_roots`: the obligations to plan, or `None` (see below);
- `unavailable_methods`: the methods the plan must not use: those without a
  registered handler. A plan checkpoint from before domain 2.4 also carries
  the methods the gate excluded by name;
- `catalogue` (`CatalogueFacts`, domain 2.4): the Toolbox catalogue snapshot,
  as each method's requirements (capability, provider) and what the snapshot
  offers. The availability gate builds it (`catalogue_facts()`).

## Rules

| Observed state | PDDL | Notes |
|---|---|---|
| Manifest status `extracted` or `planned` | `(queued)` | The plan starts with `start-job` |
| Any other status (`processing`, `failed`) | `(processing)` | A replan continues the job |
| Manifest status `completed` | refused (`ValueError`) | A completed job is not planned |
| — | `(= (total-cost) 0)`, goal `(completed)`, metric `minimize (total-cost)` | Every problem |
| Roots: `selected_roots`; without them, the obligations marked `selected`; without those, every obligation not `satisfied` | — | An unknown root is refused |
| The roots and their transitive `dependencies` | one `obligation` object and `(selected o)` each | Obligations outside the closure are not projected at all |
| Obligation `kind` | `(kind-of o k)`, one `obligationkind` object | |
| Status `satisfied` | `(satisfied o)` | |
| Any other status (`candidate`, `pending`, `in_progress`, `failed`) | `(pending o)` | A `failed` obligation with an untried method can still be planned |
| `dependencies` | `(depends-on o predecessor)` | |
| Each admissible method | `(supports m k)`, `(admissible m o)` | `supports` comes from the manifest's admissible methods, not from a catalogue |
| `method_costs[m]` | `(= (execution-cost m o) cost)` | 50 when the manifest declares no cost |
| A method not in `unavailable_methods` | `(available m)` | The core has a handler for it |
| A method's catalogue requirements | `(requires m c p)`, `capability` and `provider` objects | The capability is bound to its exact contract version, `capability_id@version` (for example `math.convert@2`, symbol `math-convert-2`): the version the SDK client calls and the catalogue check requires. Two deliberate exceptions keep the bare id: a capability outside the SDK allowlist, which the check always blocks, and the facts of a plan checkpoint from 0.3.10, which its replans keep (`toolbox_gate.capability_ref`). Only for methods of this problem. A method without requirements has none, so it is runnable whatever the catalogue says. Every method whose handler calls the Toolbox is declared; the others are classified in `toolbox_gate.py`, the local ones as transitional, validation or symbolic (#804) ([#789](https://github.com/A11yDevs/acessilia/issues/789)) |
| The required pairs the snapshot offers | `(offered c p)` | The default mode: what the snapshot publishes in a compatible version; nothing without a snapshot (fail closed). Gate `off`: no catalogue facts. A plan checkpoint built under the former `observe` mode keeps its assumed facts: every requirement is offered, and the metadata says `offered_source: assumed` and lists the methods it assumed (`assumed_runnable_methods`) |
| — | `(runnable m)`, derived by the domain | `available` and every requirement offered. `execute-obligation` needs it |
| An attempt `failed` or `rejected` | `(tried o m)` | A `succeeded` attempt is not projected; its result is the obligation's status. A `failed` attempt rules the method out for that obligation; a transient unavailability records no attempt (see below) |
| Ids, kinds, methods, capabilities and providers | PDDL symbols (`[a-z][a-z0-9-]*`), unique across the whole problem | PDDL objects share one namespace whatever their type. The projection keeps both directions of the mapping |

Duplicated facts are emitted once. The problem does not depend on the order
of the obligations or of their methods in the manifest. Distinct values that
normalize to the same symbol get distinct symbols (a hash suffix), within a
type and across types: an obligation named like its kind, or a method, a
capability and a provider all called `docling`. The types are named in a fixed
order (obligation, kind, method, capability, provider), and the first keeps
the plain symbol. The validator refuses an object declared twice.

An empty root set, or a manifest without obligations, projects no obligation:
the plan is `start-job`, `complete-job`.

## What is not projected

- The document itself: elements, text, targets, observations and artifacts
  stay in the manifest. The plan names obligations and methods only.
- Obligations outside the selected closure.
- Successful attempts, and the results of methods, except through the
  obligation's status.

## Checks

The compiler refuses a problem it cannot plan, before the planner runs. The
checks run in this order, and the first one that fails is the one reported:

1. **Roots.** An unknown root (see the rules table).
2. **Dependencies.** A dependency on an unknown obligation, naming the
   obligation that has it, or a cycle in the selected closure, naming only the
   cycle (`a -> b -> a`). A cycle among unselected obligations does not stop
   the problem. The manifest model refuses both too; the compiler checks again
   because a replan changes the manifest in place, and so every planner
   backend fails the same way
   ([#783](https://github.com/A11yDevs/acessilia/issues/783)). Both use one
   walk (`manifest/dependencies.py`), so they find the same cycle; each words
   its own message (the model's is in Portuguese, the compiler's in English).
3. **Unknown unavailable methods.** An unavailable method that the manifest
   does not declare: a typo, not a capability gap.
4. **Causal state.** A satisfied obligation with an unsatisfied predecessor.
   The manifest model refuses this state too; the compiler checks again
   because a replan changes the manifest in place.
5. **Catalogue v2.3.** For a kind in the v2.3 catalogue, admissible methods
   outside it, or a method without a cost.
6. **Methods.** A pending obligation with no method that is admissible,
   runnable and not tried.
7. **Job status.** A `completed` manifest.
8. **The rendered problem.** `PddlProblemValidator` checks it against the
   projection.

## Identity

- `CompiledProblem.sha256` is the hash of the problem text. It changes
  exactly when the projected state changes, and the plan records it
  (`problem_sha256`). The coordinator checks it since #744.
- `manifest_sha256` is the hash of the whole manifest, including what is not
  projected.
- The job's inline-math policy is not part of that binding. The executor
  validates the plan against the manifest it receives and applies the policy
  to its own working copy (#1054), so a legacy checkpoint without the field
  keeps the hash and still runs with the job's value. A caller cannot
  substitute a different initial manifest for the binding.
- The planning checkpoint's identity includes the domain's hashes. The
  executor refuses a plan built under another domain, so after a domain
  change (2.3 → 2.4) a resumed job plans again instead of failing.
- A resumed run reproduces the plan checkpoint's catalogue decision: it does
  not read the catalogue again. A capability that disappeared is found when
  its call fails at execution, and the attempt then counts as `tried` (see
  below).
- Catalogue refresh policy (#940, `planning/catalogue_refresh.py`). Only a
  failure replan that follows an ordinary failure of a Toolbox method under
  `enforce` takes a new catalogue observation (the obligation left `pending`
  with alternatives). An admission refusal (`admission_rejected`), a
  cancellation, an authority refusal or invalid provider output (the
  obligation `failed`), an uncertain outcome (the run suspends), a discovery
  replan and a resume keep the plan's decision. The observation goes through
  the shared cache, so it is at most `TOOLBOX_CATALOG_REFRESH_SECONDS` old;
  refreshes are bounded by `max_replans`, and nothing polls per action. It
  replaces the decision only when the catalogue facts or blocked methods
  change; an unreadable catalogue is an unknown state and keeps the previous
  decision. A replaced decision is kept in `superseded_decisions` with the
  `plan_id` it explained, its `catalog_revision`, `offered_source`,
  `blocked_methods`, `assumed_runnable_methods` and the `refresh_trigger`.
- Context changes during an execution (#640 PL-01,
  `execution/plan_context.py`). The executor records which obligation's step
  changed each element's content revision (text, table AST) or visual
  revision (source image). A planned step whose target a step outside its
  dependency closure changed under the same id and type is skipped and the
  run asks for a replan; a predecessor's expected effect does not invalidate
  it, and independent steps keep running. The record (`context_changes`) is
  part of the execution checkpoint; a checkpoint from before it leaves the
  earlier changes unattributed and continues as before.
- The two are different identities. Two manifests that differ only outside
  the projection (an element's text, an observation) produce the same
  problem, so `problem_sha256` is the identity of the planning state, never
  of the document state. Checkpoints, delegation contracts and replanning
  keep both.

## What `tried` means (#640 PL-04)

`tried` comes from a `failed` or `rejected` attempt. The executor classifies
the failure of a step before it records one:

| Failure | Attempt / `tried` | Obligation | Replan |
|---|---|---|---|
| Semantic failure or rejection (the method ran; the result is insufficient or not validated) | recorded, `tried` | `pending` while an untried alternative exists, else `failed` | failure replan, within `max_replans` |
| Invalid provider output (`ToolboxProviderOutputInvalid`, ADR-0040) | recorded, `tried` | `failed` | none implied |
| Permanent incompatibility (`ToolboxCapabilityNotFound`, `ToolboxProviderNotFound`, `ToolboxProviderNotBound`, `ToolboxIncompatibleEndpoint`) | recorded, `tried`: the binding is excluded for the obligation | as a semantic failure | failure replan to an alternative, within `max_replans` |
| Transient unavailability, provably before admission (a `ToolboxTimeout` or `ToolboxProviderUnavailable` raised from `httpx.ConnectTimeout` or `httpx.ConnectError`, on every endpoint of a `ToolboxUnavailable`) | none: the method stays eligible | `pending`; the step has `failure_kind="provider_unavailable"` | failure replan of the same method, within `max_replans` only; a #940 catalogue observation |
| Transport failure after submission (read or write timeout, `ReadError`, `RemoteProtocolError`, on any endpoint) | none | unchanged | none: an uncertain outcome; the run suspends (`ToolboxRecoveryRequired("uncertain_outcome")`) for recovery by the operation identity |
| Timeout or unavailability answered by HTTP (502, 503, 504: no transport cause) | recorded, `tried` | as a semantic failure | unchanged policy |
| Local admission refusal (`admission_rejected`, #828) | none | `pending` | as a transient unavailability |
| Cancellation (`ToolboxOperationCancelled`, #1003) | recorded | `failed` | none: no retry, fallback or replan |
| Uncertain outcome (`ToolboxRecoveryRequired`) | none | unchanged | none: the run suspends |

The two budgets are separate and finite: `max_replans` (2) for failure
replans, `max_discovery_replans` (3) for replans after changed obligations.
A deferred obligation (transient or admission) and its dependents are left
out of a discovery replan once the failure budget is spent, so the discovery
budget never extends the failure one. The plan checkpoint keeps both
counters, both limits and the deferred obligations
(`admission_deferred_ids`, a name that predates the transient kind), so a
restart resumes them. When the loop stops it logs the cause and the counters;
the open goals keep their `deferred_reason` and reach the delivery check.

A failure a method handler catches and returns as an untyped
`MethodResult(success=False)` stays a semantic failure: only the typed
exceptions above, or a typed `failure_kind`, are classified.

## Backends

Both backends are checked against the current domain in CI. The
`planning backends (Fast Downward)` job runs
`libs/core/tests/test_fast_downward_domain.py` with Fast Downward 26.6 from a
pinned image (`scripts/planning/fast_downward.env`, run through
`fast_downward_docker.sh`, with `astar(blind())`).
The two backends must agree with and without a catalogue, with every
requirement offered and with the snapshot restricting them, and with names
shared across types. The job fails unless each of
these cases ran and passed ([#790](https://github.com/A11yDevs/acessilia/issues/790)). Locally the
tests are deselected by default; select them with `-m fast_downward` and point
`ACESSILIA_FAST_DOWNWARD` to that script or to a Fast Downward build. The
derived predicates need a search whose heuristics support axioms, such as the
default `astar(blind())`.

## What ADR-0029 still asks for

| ADR-0029 | Today | Next |
|---|---|---|
| Capability and provider availability are predicates of the problem | Done in domain 2.4: `requires`, `offered` and the derived `runnable` | — |
| `toolbox_gate` is reduced to reporting | Done: the snapshot is the input (`enforce` is the default), and the gate logs the decision and records it in `canonical_metadata.pddl_toolbox_availability` | — |
| Operational actions are bound to a capability id and exact version | The requirement facts name `capability_id@version`; the methods still name local handlers | #640, PR 2: the actions themselves, with the domain fragments |
| A result updates the state once per `operation_id` | The manifest's statuses and attempts | #640, PR 3, with the journal of ADR-0020 |
| Enrichment steps are actions; inspection and extraction are the bootstrap | All three run before planning | Enrichment: #640, PR 2, designed in [workflow-actions.md](workflow-actions.md). The bootstrap stays in 0.3.0; planning it is [#816](https://github.com/A11yDevs/acessilia/issues/816) (0.4.0) |

`domain_description_v2.4.md` is versioned package data: its hash binds saved
plans, so it keeps the mode set it shipped with, including `observe`. This page
and [toolbox_integration.md](../toolbox_integration.md) are the living reference
for the current gate modes.
