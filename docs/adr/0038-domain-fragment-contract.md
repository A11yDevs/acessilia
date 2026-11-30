# 0038. Curated domain fragments: the planning/domain-fragment@1 contract

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](0038-domain-fragment-contract.pt-br.md)

- **Status:** Proposed
- **Date:** 2026-11-30
- **Components:** core, Toolbox
- **Issues:** [#640](https://github.com/A11yDevs/acessilia/issues/640), [#934](https://github.com/A11yDevs/acessilia/issues/934), [#632](https://github.com/A11yDevs/acessilia/issues/632)
- **Related:** [ADR-0029](0029-symbolic-core-every-step-planned.md) (the domain is composed from versioned fragments), [ADR-0037](0037-causal-planning-profile.md) (the causal profile that consumes them), [ADR-0004](0004-single-source-of-truth-for-contracts.md) (contract ownership)

## Context

ADR-0029 decided that the effective domain is the core's workflow actions plus curated PDDL fragments of the capabilities, **and versions**, in the catalogue snapshot, and that composition checks names and types without translating tool schemas. No fragment format existed:

- The Toolbox's `core/pddl.py` derives "fragments" from the capability manifests (`semantics.requires/produces`). Its predicates have no parameters, its types are guessed from name prefixes, and it serves the latest version only. That is the generic translation ADR-0029 and #632 rule out.
- The core loads one frozen domain (2.4) and composes nothing.

ADR-0037 makes the formula pilot (#934 PR 2) depend on this composition and forbids a second mechanism. Without a common schema, the pilot is blocked.

## Decision

### The fragment document

A fragment is a JSON document validated by the JSON Schema `planning/domain-fragment@1` (`libs/core/src/acessilia_core/planning/schemas/domain-fragment-1.schema.json`):

- `owner`: either a capability at its exact contract version (`{"capability": "math.convert", "version": 1}`), the same integer version the catalogue and the SDK pin, or the core (`{"core": name, "version": n}`) for the core's workflow actions.
- `revision`: the curated revision of the fragment for that owner and version. A fix to the fragment without a new capability contract bumps it.
- `requirements`: a subset of `:strips :typing :negative-preconditions :equality :action-costs`. Anything else needs a new schema version.
- `types` (`{child: parent}`), `predicates` (`{name: [types]}`), and `functions`, where only `total-cost` is allowed.
- `actions`: each with a `name`, a `binding` (the owner capability and version, or `"symbolic"` for core actions) and its `pddl` text, `(:action ...)`, written by hand.

The digest of a fragment is the SHA-256 of its canonical JSON.

### Composition

`acessilia_core.planning.fragments.compose(base, fragments, offered=...)` composes one core fragment (the base) with capability fragments. It refuses, naming the fragment and the symbol:

- a capability composed twice, or at a version the catalogue snapshot does not offer;
- a type redeclared with another parent, an undeclared parent, or a type cycle;
- a predicate redeclared with another signature, or using an undeclared type;
- an action name defined twice; an action using an unknown predicate, a wrong arity, an undeclared variable or a variable whose type is not a subtype of the predicate's; a negative precondition or equality without its requirement; a cost other than `(increase (total-cost) <non-negative integer>)`;
- a capability action not bound to its fragment's owner, or a core action bound to a capability.

The output is deterministic and independent of the order of the fragments. It carries the domain text, its digest, and the owner, version, revision and digest of every fragment. That list is the domain part of the plan and checkpoint identity of ADR-0037.

The core reads only enough PDDL to check names and types (`planning/pddl_sexpr.py`). Full PDDL validation is the Fast Downward translator's, in the pinned CI job.

### Backends

Only Fast Downward plans a composed domain. The internal planner interprets domain 2.4 alone; this matches ADR-0037 and narrows ADR-0029's "both backends" to the 2.4 profile, as ADR-0037 proposes. The CI job of #790 solves composed fixtures and rejects any of them missing or skipped.

### Ownership and transition

By ADR-0004, operational contracts the Toolbox publishes are owned by the Toolbox. This ADR proposes that the Toolbox adopts this schema and serves curated fragments per capability and version (REST `/planning/domain-fragments` and MCP resources), replacing the derived ones. Until it does:

- curated fragments may live in the core under this schema, as a declared, temporary dependency (ADR-0037);
- exit criterion: the Toolbox serves the same documents for the capabilities and versions in its catalogue snapshot, and the core reads them from there.

### Not decided here

- The production core base of the causal profile and the real formula fragments (#934 PR 2).
- Wiring a composed domain into `PlanningEngine`, its refusal by the internal planner at runtime, and the profile identity (#934 PR 3, ADR-0037).
- Moving the fixed stages into actions, reducing `toolbox_gate` to a report, and migrating method by method (#640 PR 2, later slices).

## Consequences

- The pilot has a contract to build on, and no second composition mechanism.
- The Toolbox's derived fragments are not compatible with this schema. Adopting it is follow-up work in the Toolbox, which this ADR's review asks its owners to accept.
- Domain 2.4, its description and its frozen pair are unchanged (`test_domain_identity`).
- Compliance:
  - `libs/core/tests/test_domain_fragments.py` covers the schema, the digest and every refusal above;
  - the `fast_downward` tests in `libs/core/tests/test_fast_downward_domain.py` solve composed fixtures in the pinned CI job.
- Acceptance needs the Core and Toolbox owners' review (ADR process, steps 4–5) in a later PR.
