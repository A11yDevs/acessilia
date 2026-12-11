# Versioned PDDL domains and descriptions

Each shipped planning domain is a pair of package-data files:

- `domain_vX.Y.pddl`: the PDDL domain;
- `domain_description_vX.Y.md`: the prose description of that domain.

`DomainBundle` loads the pair together and records both SHA-256 digests in the
plan. The executor rejects a saved plan whose `DomainBundle.description_sha256`
does not match (`EXE_DOMAIN_DESCRIPTION_CHANGED`), and the same applies to the
domain file. A shipped pair is therefore **frozen**: editing it in place
invalidates the plans already bound to it.

## Current and historical descriptions

`domain_description_v2.4.md` is the current pinned description. Its gates
section still mentions the removed `observe` mode because it describes the
domain that shipped with it; that text is **historical**, not a statement
about the living configuration. The living reference for the current gate
modes is:

- [`docs/architecture/pddl-state-projection.md`](../../../../../../docs/architecture/pddl-state-projection.md);
- [`docs/toolbox_integration.md`](../../../../../../docs/toolbox_integration.md).

The older `v2.2` and `v2.3` files are pinned historical pairs and differential
fixtures; the runtime loads only the default pair, so a resumed pre-2.4 plan
replans under the current domain instead of loading the old one.

## Changing a domain or its description

Do not edit a pinned pair to correct its prose or behavior. Ship a new version:

1. add `domain_vX.Y.pddl` and `domain_description_vX.Y.md` with the next
   version;
2. point `DEFAULT_DOMAIN_PATH`/`DEFAULT_DESCRIPTION_PATH` in
   `planning/domain_bundle.py` at the new pair;
3. handle the plan migration, so a saved plan built under the previous version
   replans instead of failing. The plan checkpoint's identity includes the
   `pddl_domain` option (`orchestrator._checkpoint_options`), so
   `RunCheckpoints.load` discards it and the planning phase runs again
   (`pipeline/checkpointing.py`); the executor's binding checks
   (`execution/executor.py`) are the backstop. `pipeline/retired_checkpoints.py`
   migrates a checkpoint only when the change also retires an obligation kind.
4. add the differential fixture and the migration test.

The freeze policy is part of the versioned contract, not a convenience: the
hash is how a resumed job knows that the plan it reads was built with the
domain it is about to execute.

## Composed domains (#640, ADR-0038)

A composed domain is not a frozen pair of this directory. It is rendered by
`planning.fragments.compose` from curated `planning/domain-fragment@1`
documents (the schema is `planning/schemas/domain-fragment-1.schema.json`),
and its identity is the digest of the text plus the owner, version, revision
and digest of every fragment. Only Fast Downward plans it; the internal
planner interprets domain 2.4 alone. No composed domain is wired into the
runtime yet (#934 PR 2/3), so the 2.4 pair above stays the default.

The curated production fragments live in `fragments/` (the causal formula
pilot, #934 PR 2: the core base `core-causal-formulas-1.json`, `pdf.render`
v2, `math.recognize` and `vision.formula` v1, and `math.convert` and
`math.verbalize` v2). They
are curated here until the Toolbox serves them (acessilia-toolbox#221); see
`docs/architecture/causal-planning-formulas.md`.
