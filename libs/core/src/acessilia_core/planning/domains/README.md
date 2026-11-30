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

The older `v2.2` and `v2.3` files remain next to it for the same reason: they
are the pairs that historical plans were built with.

## Changing a domain or its description

Do not edit a pinned pair to correct its prose or behavior. Ship a new version:

1. add `domain_vX.Y.pddl` and `domain_description_vX.Y.md` with the next
   version;
2. point `DEFAULT_DOMAIN_PATH`/`DEFAULT_DESCRIPTION_PATH` in
   `planning/domain_bundle.py` at the new pair;
3. handle the plan migration, so a saved plan built under the previous version
   replans instead of failing (the existing migration lives in
   `pipeline/retired_checkpoints.py` and `planning/domain_bundle.py`);
4. add the differential fixture and the migration test.

The freeze policy is part of the versioned contract, not a convenience: the
hash is how a resumed job knows that the plan it reads was built with the
domain it is about to execute.
