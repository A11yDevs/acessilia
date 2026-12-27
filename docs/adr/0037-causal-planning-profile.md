# 0037. A causal planning profile: the domain decides the composition

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](0037-causal-planning-profile.pt-br.md)

- **Status:** Proposed
- **Disposition:** kept Proposed until 0.4.0, by maintainer decision of 2026-12-14 ([#1068](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7705518056)). It is experimental, and its acceptance needs the Fast Downward backend and acceptance criteria. Release 0.3.0 does not require it.
- **Date:** 2026-11-30
- **Components:** core, Toolbox
- **Issues:** [#934](https://github.com/A11yDevs/acessilia/issues/934), [#640](https://github.com/A11yDevs/acessilia/issues/640), [#735](https://github.com/A11yDevs/acessilia/issues/735), [#619](https://github.com/A11yDevs/acessilia/issues/619), [#1009](https://github.com/A11yDevs/acessilia/issues/1009), [#1010](https://github.com/A11yDevs/acessilia/issues/1010)
- **Proposed amendments:** [ADR-0029](0029-symbolic-core-every-step-planned.md) (backends per profile, granularity of actions, semantics of facts) and, prospectively and for the causal profile only, [ADR-0036](0036-formula-conversion-invalidation.md) (regeneration of conversions). See "Relation to earlier ADRs".

## Context

ADR-0029 decided that every semantic step is planned. Since #640, the enrichment steps are steps of the plan, but the plan does not compose them. The [causal inventory](../architecture/causal-planning-inventory.md) shows that Python still decides which intermediate goals exist, how they depend on each other, and which methods may serve them. The domain (2.4) only executes that decomposition, through three generic actions.

The same ordering and the same alternatives are stated in Python and replayed as PDDL facts. Adding a strategy means changing Python templates, not the domain. Fast Downward receives a problem whose causal structure is already solved, and the default internal planner cannot run any other domain.

## Decision

### A separate, versioned profile

- The causal composition is a new **domain profile**, versioned apart from domain 2.4. The 2.4 profile stays the default and stays unchanged (`test_domain_identity`) until the new profile meets the acceptance criteria below.
- The profile is part of the identity of plans and checkpoints (see "Profiles, checkpoints and migration"). A plan or checkpoint of one profile is never resumed under the other.
- The internal planner rejects the new profile explicitly; there is no silent fallback. Fast Downward is the reference backend of the new profile, with the pinned CI of #790.

### Relation to earlier ADRs

While this ADR is Proposed, the changes below are proposed amendments; the earlier ADRs stay in force as written.

**ADR-0029.** On acceptance, these clauses change, and the rest of ADR-0029 holds:

- "CI must ... solve a set of fixture problems with the internal planner and with Fast Downward" applies to the 2.4 profile only. The causal profile is validated by Fast Downward and by the independent validator.
- "The internal planner and Fast Downward stay interchangeable behind [`PlanningEngine`]": a common interface does not mean every backend supports every profile. The engine refuses a profile its backend does not support.
- The granularity of actions and the semantics of facts are those below.

**ADR-0036.** Its decision stays accepted and implemented for the 2.4 profile; this ADR does not rewrite it. Prospectively, and only for a family that has switched to the causal profile:

- The deterministic part stays a projection: the selective invalidation, reading evidence and preparing facts (ADR-0036 decisions 2–5).
- The regeneration of affected conversions (`math.convert`, `math.verbalize`), which ADR-0036 decision 1 keeps outside the plan, becomes planned actions.
- Any capability call that stays outside the plan for a switched family is an exception. It names its scope (family and capability), justification, owner and exit criterion, and is listed in the PR that switches the family. An open-ended exception cannot stand in for the migration.

When the formula family switches, the accepting PR records that ADR-0036 decision 1 no longer applies to that profile, by a new ADR or by this one's acceptance.

### Granularity of actions

- One action is one semantic transformation of a document representation. It is bound to one Toolbox capability, by id and exact version, or it is symbolic (record, `human-review`, complete). A composite capability is one action, and its internal operations are not actions (ADR-0029).
- Actions are typed and parameterized by the element they transform. Their preconditions and nominal effects are representation predicates, not "the obligation is satisfied". For example: LaTeX available, MathML available, speech available.
- Preconditions and effects come from the real capability contracts, not from an illustrative chain. Today `math.recognize` produces LaTeX from a region, and `math.convert` (LaTeX to MathML) and `math.verbalize` (LaTeX to speech) both read marked LaTeX (`_handle_mathml_method`, `_handle_latex_verbalizer_method`). They are independent routes from LaTeX, not a chain OCR → LaTeX → MathML → speech. A dependency the contracts do not state is not modelled, because it would add calls.
- Methods are no longer objects chosen among in a list. An alternative is another action with its own preconditions and cost.

### Semantics of facts

- The core projects the initial state from the observed manifest. Each fact must be backed by evidence the core can verify again. The presence of a metadata key, or a satisfied obligation, is not a fact by itself.
- Evidence is classified per representation predicate, following ADR-0036's provenance:
  - **produced by a planned action:** provenance with the variables used and the digest of the value, at the current content revision (#840);
  - **from the extractor:** accepted as observed, with its source recorded;
  - **corrected externally:** the digest no longer matches; the value is accepted and the stale attribution is not;
  - **legacy, without provenance:** preserved conservatively and accepted as available. Missing provenance does not erase a valid result.
- A fact is valid for one content revision and one math-variable context. When either changes, the projection invalidates the dependent facts before planning again.
- A nominal effect is confirmed only by a valid observation after execution. The executor records it; the plan does not assume it.
- Goals state the deliverable, not the steps. Full delivery (the representations that policy requires, for example speech) is the goal. Degraded delivery (readable LaTeX, as `delivery-policy` allows today) is admitted only when policy allows it and the full route is unavailable or exhausted. That priority is stated by policy, as goals and action costs. A cheap degraded route must never win over a viable accessible one by cost alone, and the priority is not imposed by Python ordering code.
- Perception (detectors), evaluation and acceptance of results, admission, budgets and verification stay in Python (inventory classifications *policy*, *projection* and *verification*). Only the *causal* concerns, and the causal part of the *mixed* ones (their `roles` in the inventory), move into the domain.

### Ownership of fragments

- The actions of a capability belong to a fragment versioned with that capability (ADR-0029). The composition of fragments is #640 PR 2.
- The pilot does not build a second composition mechanism. If #640 PR 2 is not available, the pilot's fragment is curated in the core under the same schema, as a declared, temporary dependency with an exit criterion: it moves to the Toolbox when the Toolbox serves fragments. If no common fragment schema is stable yet, that is a blocking dependency of the pilot.

### Profiles, checkpoints and migration

- The identity of a plan or checkpoint is: profile name and version; digest of the composed domain and its fragments; digest of the capability catalogue and bindings; checkpoint schema version.
- **Resume:** with the same identity, a job resumes as today (ADR-0020).
- **Migration:** a change of profile is explicit, never implicit. The job re-plans from its latest observed manifest. It keeps the operation journal, the accepted results and the budgets. Pending operations are reconciled by operation id before planning. Evidence whose provenance is incompatible with the new profile is not reused, and no effect is applied twice.
- **Rejection or restart:** when the latest observed state cannot be reused safely, the job is rejected or restarted, as an explicit, recorded policy, never silently.
- **Rollback** to the 2.4 profile follows the same rules in the other direction.
- `pipeline/retired_checkpoints.py` (#977) is a precedent, not this mechanism. It acts only when retired kinds are present, and it re-plans from the saved plan's own initial manifest, so partial progress may be lost when the plan id changes. The mechanism above is #934 PR 3, with tests for failure, partial progress and rollback. For the causal profile, `execution.causal_checkpoint` implements the identity, resume and migration (#934 PR 3c-1). It resumes from the latest observed manifest and never continues inside a plan; the rollback to the 2.4 profile is part of the runtime wiring (3c-3).

### Pilot and acceptance

The pilot is the formula family (#934 PR 2): recognition, conversion to MathML and verbalization, as the contracts above define them. It is chosen because the baseline shows its gap: the canonical build makes `math.verbalize` calls that no plan contains (`canonical-math`). The new profile replaces the 2.4 default for a family only when, on the differential cases and the `math-reference` case:

- every plan passes an independent validator of preconditions, effects, goals, costs and bindings;
- the delivered documents are semantically equivalent to the 2.4 profile, under a comparator and a list of volatile fields fixed before the comparison (#1010). Plans need not be textually equal;
- capability calls do not grow for equivalent cases and policies, and calls outside the executor for that family drop to zero or are listed exceptions (see ADR-0036 above). Calls are counted by family, capability, attempt and accepted result (#1010);
- the formula states are covered: no LaTeX; LaTeX, MathML or speech already valid; unknown origin; changed variable context; capability unavailable; no solution; capability failure. The necessary calls are planned, and valid results are reused;
- planning performance meets the protocol below;
- a new route, introduced by a fragment and a capability contract, changes the plan without changes to the search or to Python ordering code (#934 PR 4).

**Performance protocol.** Two comparisons are reported, never mixed:

- **Controlled:** 2.4 + Fast Downward versus causal + Fast Downward, with the same build, search configuration and limits. It isolates the cost of the causal modelling. The gate applies here: per case, planning latency stays within twice the 2.4 + Fast Downward reference, or within an absolute tolerance for cases of a few milliseconds, whichever is larger.
- **Operational:** 2.4 + internal (today's default) versus causal + Fast Downward. It reports the cost of switching the default and is judged against the end-to-end pipeline time, not against the sub-millisecond topological search of the internal planner.

Each measurement records backend and build, search configuration, time and memory limits, domain and fragment identity, machine and repetitions. It separates composition, compilation, translation and grounding, search, plan parsing and validation, reports total planning latency, and counts failures and timeouts. The absolute tolerance and its justification are fixed before measuring. A later change of protocol is recorded as such, never applied silently after seeing a result. The instrumentation of Fast Downward and the comparable reference are delivered before the pilot is accepted (#1009, #934 PR 3/4).

The current baseline (`causal-planning-baseline-0.3.43.json`) measures the internal backend only. It is the regression reference of the 2.4 profile, not the reference of the gate.

### Compatibility

- Retired kinds stay a projection of the problem (`retired-kinds`), never a rewrite of domain structure.
- Python causal rules are removed only after a family passes acceptance and has a rollback plan (#934 PR 5). The live inventory then records where each removed rule went; archived snapshots are not edited.

### Open decisions and review

This ADR stays Proposed. Open decisions:

| Decision | Owner | Settled in |
|---|---|---|
| Fragment schema and composition | Core and Toolbox | #640 PR 2 |
| Search configuration, limits and absolute tolerance of the gate | Core | #1009, before the pilot is accepted |
| Semantic comparator and volatile fields | Core | #934 PR 4a (#1010): `tests/differential/profiles.py`, `profile_volatile.json`; see `docs/architecture/causal-planning-comparison.md` |
| Policy to reject or restart a non-reusable checkpoint | Core | #934 PR 3c-1: `reject` by default, `restart` only explicitly (`execution.causal_checkpoint`) |
| Format of the outside-the-plan exception list | Core | #934 PR 2 |

Acceptance needs the review of the Core and Toolbox owners (ADR process, steps 4–5) in a later PR, which also turns the proposed amendments into amendments.

## Consequences

- The causal concerns of the inventory are the work list. Their removal is measured against the baseline, in behaviour and maintenance, not in lines alone. Part of the complexity moves into the domain, the contracts and the validator.
- The 2.4 profile and its internal planner stay as a supported legacy profile. Running both profiles over the same cases is the comparison #619 needs, between planning pre-decomposed obligations and planning by states and goals.
- Follow-up work:
  - #934 PR 2: the formula pilot and its fragment;
  - #934 PR 3: the planner and executor in the closed loop, and profile migration;
  - #934 PR 4: differential validation and extensibility;
  - #934 PR 5: expansion to other families and removal of the replaced Python.
- Compliance: the inventory test (`tests/test_causal_planning_baseline.py`) binds every concern to real symbols and every archived baseline to its frozen inventory. The baseline tool refuses a working tree that differs from the measured revision and a runtime not loaded from that checkout. The acceptance criteria above are checked in the PRs that switch a family.
