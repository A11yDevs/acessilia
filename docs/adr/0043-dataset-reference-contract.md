# 0043. Dataset reference contract ownership and migration

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](0043-dataset-reference-contract.pt-br.md)

- **Status:** Proposed
- **Date:** 2026-11-11
- **Components:** Dataset, Core, Toolbox
- **Issues:** [Dataset reference layout](https://github.com/A11yDevs/acessilia-dataset/issues/9),
  [Core scorecards](https://github.com/A11yDevs/acessilia/issues/388),
  [Toolbox provider](https://github.com/A11yDevs/acessilia-toolbox/issues/141)

## Context

Core scorecards and the Toolbox provider rely on Dataset paths and annotation
semantics. During migration, both consumers need a versioned manifest and a
revision that keeps the legacy paths available.

## Decision

| Component | Responsibility |
|---|---|
| Dataset | Publish and validate input, reference and content schemas at the same revision as the files. Declare the version and supported migration for contract changes. |
| Core | Own evaluation criteria, scorecard protocols and historical fixtures. Verify the pinned references in CI without a Toolbox service. See [the benchmark guide](../bench.md#dataset-references) for local exports and comparison rules. |
| Toolbox | Own public response schemas. Resolve inputs and references at one immutable SHA, and record it in cache keys and provenance. Publish coverage and selectors in the item metadata. |

### Where the Dataset model lives

The Dataset component is a data repository, not a service: it owns the stored
files, the reference manifest schema and the migration metadata, and publishes
them at one revision. The runtime model belongs to the Toolbox:
`acessilia_toolbox.core.dataset` normalizes `DatasetInfo`, `SplitInfo`,
`ItemSummary`, `DatasetItem` and `DatasetArtifactRef`, and the published
`artifact/dataset-*@1` schemas define how those models serialize over REST and
MCP. The Core keeps readers for evaluation only: the benchmark harness uses
`scripts/bench/dataset_reference.py`, pinned by
`scripts/bench/dataset.lock.json` (repository, revision, references schema
version and digest), and does not redefine the model. Evaluation stays in the
Core, storage and schema in the Dataset, and serving in the Toolbox.

When a revision declares the new layout, consumers require a valid manifest
and all required references. Empty collections, tasks without annotations
and annotated negatives remain distinct states.

Declaring the layout disables the legacy fallback. A present but invalid,
incomplete or unsupported manifest is an explicit error for every consumer:
it is never hidden by reading a legacy path or by serializing an empty
collection. Consumers read legacy paths only when the revision does not
declare the versioned layout at all. Serialized REST and MCP responses keep
the same distinction: a failure is an error response, an empty collection is
a valid result, and a task without annotations is not an absent task.

The Toolbox response remains at `@1`. The schemas accept `null` for
`sha256` and `artifact_id`, matching existing responses, and add the optional
`deprecated` split field. Required fields, extension properties and producer
validation stay as defined by the existing contract. Removing fields,
requiring formerly optional fields, narrowing a type or changing field
semantics requires a new major schema or capability version and a migration.

### Migration order

1. Verify both consumers against the legacy commit. Preserve regression
   fixtures with their source revisions and hashes.
2. Review Dataset permissions and tag an immutable transition commit with
   the versioned references and legacy paths side by side. The transition tag
   is required: Dataset maintainers publish it before consumer CI pins the
   revision, it never moves, and it keeps the tested commit reachable if the
   merge changes the SHA.
3. Point both consumers to the same fetchable upstream SHA, resolved from
   the transition tag and never from a moving branch, and run their CI.
   If the merge changes the SHA, keep the tested commit reachable via the
   transition tag or update both pins to the published commit.
4. Retire the legacy paths in a later tag after both consumers pass their
   regressions. Ship the Toolbox deprecation flag for at least one release
   before removing the splits from the default layout. Keep explicit
   historical revisions accessible under the provider policy.

## Consequences

Each consumer can migrate independently while the layouts coexist. The Dataset
validator checks the schemas and migration hashes. Core's offline smoke test
and Toolbox's pinned-fixture tests check consumer compatibility. Maintainers
review redistribution permissions before publication.
