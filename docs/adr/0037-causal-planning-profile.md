# 0037. A causal planning profile: the domain decides the composition

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](0037-causal-planning-profile.pt-br.md)

- **Status:** Proposed
- **Date:** 2026-11-30
- **Components:** core, Toolbox
- **Issues:** [#934](https://github.com/A11yDevs/acessilia/issues/934), [#640](https://github.com/A11yDevs/acessilia/issues/640), [#735](https://github.com/A11yDevs/acessilia/issues/735), [#619](https://github.com/A11yDevs/acessilia/issues/619)
- **Amends:** [ADR-0029](0029-symbolic-core-every-step-planned.md) (granularity of actions, semantics of facts, acceptance)

## Context

ADR-0029 decided that every semantic step is planned. Since #640, the enrichment steps are steps of the plan, but the plan does not compose them. The [causal inventory](../architecture/causal-planning-inventory.md) shows that Python still decides which intermediate goals exist, how they depend on each other, and which methods may serve them. The domain (2.4) only executes that decomposition, through three generic actions.

The same ordering and the same alternatives are stated in Python and replayed as PDDL facts. Adding a strategy means changing Python templates, not the domain. Fast Downward receives a problem whose causal structure is already solved, and the default internal planner cannot run any other domain.

## Decision

### A separate, versioned profile

- The causal composition is a new **domain profile**, versioned apart from domain 2.4. The 2.4 profile stays the default and stays unchanged (`test_domain_identity`) until the new profile meets the acceptance criteria below.
- The profile is part of the plan's and the checkpoints' identity. A plan or checkpoint of one profile is never resumed under the other. A job that changes profile re-plans from its observed state, with the existing migration of saved states (`pipeline/retired_checkpoints.py`, #977).
- The internal planner rejects the new profile explicitly; there is no silent fallback. Fast Downward is the reference backend of the new profile, with the pinned CI of #790.

### Granularity of actions

- One action is one semantic transformation of a document representation. It is bound to one Toolbox capability, by id and exact version, or it is symbolic (record, `human-review`, complete). A composite capability is one action, and its internal operations are not actions (ADR-0029).
- Actions are typed and parameterized by the element they transform. Their preconditions and nominal effects are representation predicates, not "the obligation is satisfied". For example: LaTeX available, MathML available, speech available.
- Methods are no longer objects chosen among in a list. An alternative is another action with its own preconditions and cost.

### Semantics of facts

- The core projects the initial state from the observed manifest. Each fact must be backed by evidence the core can verify again:
  - **provenance** of the result, such as the conversion provenance of ADR-0036;
  - **content revision**, under the derived-content invalidation of #840.

  The presence of a metadata key, or a satisfied obligation, is not a fact by itself.
- Goals state the deliverable, not the steps. An example goal is "the formula is accessible": speech available, or the degraded delivery that `delivery-policy` allows. Policies stay in Python and express themselves as goals and constraints.
- Perception (detectors), evaluation and acceptance of results, admission, budgets and verification stay in Python (inventory classifications *policy*, *projection* and *verification*). Only the *causal* concerns, and the causal part of the *mixed* ones, move into the domain.

### Ownership of fragments

- The actions of a capability belong to a fragment versioned with that capability (ADR-0029). The composition of fragments is #640 PR 2.
- The pilot does not build a second composition mechanism. If #640 PR 2 is not available, the pilot's fragment is curated in the core under the same schema, declared as that dependency, and moves to the Toolbox when the Toolbox serves fragments.

### Pilot and acceptance

The pilot is the formula chain (#934 PR 2): recognition, conversion to MathML and verbalization. It is chosen because the baseline shows its gap: the canonical build makes `math.verbalize` calls that no plan contains (`canonical-math`). The new profile replaces the 2.4 default for a family only when, on the differential cases and the `math-reference` case:

- every plan passes an independent validator of preconditions, effects, goals, costs and bindings;
- the delivered documents are semantically equivalent to the 2.4 profile. Plans need not be textually equal;
- capability calls do not grow, and calls outside the executor for that family drop to zero or are justified;
- planning time stays within twice the 2.4 profile's compile and search time per case. Planning time here is the simulator's measure from `scripts/bench/causal_planning.py`;
- a new route, introduced by a fragment and a capability contract, changes the plan without changes to the search or to Python ordering code (#934 PR 4).

### Compatibility

- Retired kinds and the checkpoint migration stay a projection of the problem (`retired-kinds`), never a rewrite of domain structure.
- Python causal rules are removed only after a family passes acceptance and has a rollback plan (#934 PR 5).

## Consequences

- The causal concerns of the inventory are the work list. Their removal is measured against the baseline (`causal-planning-baseline-0.3.43.json`), in behaviour and maintenance, not in lines alone. Part of the complexity moves into the domain, the contracts and the validator.
- The 2.4 profile and its internal planner stay as a supported legacy profile. Running both profiles over the same cases is the comparison #619 needs, between planning pre-decomposed obligations and planning by states and goals.
- Follow-up work:
  - #934 PR 2: the formula pilot and its fragment;
  - #934 PR 3: the planner and executor in the closed loop;
  - #934 PR 4: differential validation and extensibility;
  - #934 PR 5: expansion to other families and removal of the replaced Python.
- Compliance: the inventory test (`tests/test_causal_planning_baseline.py`) binds every concern to real symbols, and the baseline tool refuses a working tree that differs from the measured revision. The acceptance criteria above are checked in the PRs that switch a family.
