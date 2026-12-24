# The Core's planning manifest

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](core-planning-manifest.pt-br.md).

A job's checkpoints hold the manifest the Core plans and runs from. It has two
contracts, with the same fields and different identities
([#908](https://github.com/A11yDevs/acessilia/issues/908)):

| Contract | `$schema` | `schema_version` | Schema |
|---|---|---|---|
| Historical | `urn:a11y-devs:schema:processing-manifest:1.1.0` | `1.1.0` | `schemas/processing_manifest.schema.json` |
| The Core's own | `urn:a11y-devs:schema:core-planning-manifest:1.0.0` | `1.0.0` | `schemas/core_planning_manifest.schema.json` |

The Toolbox publishes a different schema under the historical identity, the
exception of [ADR-0031](adr/0031-job-goals-and-plan-selection.md). The Core's own
contract ends that ambiguity for the jobs that use it.

`CORE_PLANNING_MANIFEST_WRITES` (default `false`) makes **new** jobs write the
Core's own contract. This version does not turn it on.

## When the option counts

It counts once, when the job's manifest is first extracted.

- A job that already has a manifest checkpoint keeps its contract until it ends,
  whatever the option says then. This also holds when another setting changed and the
  document is extracted again.
- A job that stopped before its first manifest was saved has no contract yet, so
  it follows the option when it resumes.
- Changing the option makes no checkpoint stale and repeats no step.

The identity is part of the manifest's hash, and a plan is bound to that hash. So a
saved manifest is never rewritten from one contract to the other.

## When a job is suspended

A job whose checkpoints declare an unknown contract, or two different ones,
does not go on and does not start over. It is suspended with
`recovery_required: planning_manifest_contract`. Its upload, checkpoints and
operation journal are kept, under their usual cleanup
([Automatic recovery](f9-automatic-recovery.md)).

A resumed job checks this first, in all its manifest, enrichment, plan and execution
checkpoints. That includes the ones it would discard, such as an execution of
another plan. The experimental causal checkpoint keeps its own integrity check.

## Turning it on

1. Deploy a version that **reads** both contracts to every process that runs or
   resumes jobs. Keep the option off.
2. Check that no process of an older version is left.
3. Only then set `CORE_PLANNING_MANIFEST_WRITES=true` and restart the processes.

In the other order, an older process can pick up a job it cannot read.

Do not turn it on together with the causal profile (`PDDL_PLANNING_PROFILE=causal@1`)
until a test shows that a causal checkpoint whose manifest has an unknown contract
suspends the job, instead of restarting it under the `incompatible` policy.

## Going back

**Turning the option off** is safe at any time. New jobs use the historical
contract, and the jobs already started end in the one they have.

**Going back to a version that reads both contracts** is safe too, even if it
cannot write the new one.

**Going back to a version that only reads the historical contract** needs a drain
first. That version refuses the new record, fails the job and **deletes its
checkpoints**. So:

1. Turn the option off and restart the processes.
2. Wait until every job in the new contract has ended. This lists the jobs that
   still have files in it:

   ```bash
   grep -rl "core-planning-manifest" "$DATA_DIR"/jobs/*/checkpoints/
   ```

3. Refuse the jobs that remain. Cancel the ones queued or running, and ask for a new
   submission. No version resumes a suspended job by itself, so it does not block the
   change; its files leave with the usual cleanup.
4. Only then change the version.

Drain or refuse; **never resume an older copy**. Do not restore a backup of a
job's checkpoints, and do not edit the identity by hand to make an older version
accept them. The job's remote operations and decisions may already be ahead of that
copy.
