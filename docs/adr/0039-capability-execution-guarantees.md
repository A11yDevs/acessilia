# 0039. Capability execution guarantees and compatible metadata corrections

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](0039-capability-execution-guarantees.pt-br.md)

- **Status:** Accepted
- **Date:** 2026-11-30
- **Components:** core, SDK, Toolbox
- **Issues:** [acessilia-toolbox#197](https://github.com/A11yDevs/acessilia-toolbox/issues/197)
- **Implementation:** [Toolbox PR #220](https://github.com/A11yDevs/acessilia-toolbox/pull/220)
- **Builds on:** [ADR-0004](0004-single-source-of-truth-for-contracts.md), [ADR-0006](0006-availability-and-failover.md), [ADR-0019](0019-operation-identifiers-and-cancellation.md)

## Context

The Toolbox publishes separate determinism, idempotency and cacheability
flags. Neural speech synthesis has no general output-reproducibility
guarantee. Dataset queries accept a moving branch or default revision, so the
same query may observe different counts, item metadata or bytes. Some v1
manifests nevertheless advertised determinism, and `dataset.get_item` allowed
indefinite executor reuse. TTL-based adapter reuse does not turn mutable
remote state into a deterministic input.

The SDK's retry/failover policy consumes `idempotent`. Its catalogue projection
and the Core planning gate use capability versions/provider bindings, without
consuming the changed determinism/cacheability flags. The Core's processed
payload `cacheable` field is a separate result-level policy, not the Toolbox
manifest's execution-cache permission. A passing idempotency checker alone
does not prove that all published execution metadata is accurate.

## Decision

1. The Toolbox owns the published execution guarantees. Each flag must hold
   across all supported implementations and accepted inputs; a preferred
   deployment or optional immutable input cannot strengthen a capability-wide
   promise. Output determinism, repeated effects and permission to reuse a
   successful result are distinct. Core/SDK retain ownership of recovery
   policy; a flag publishes no deduplication or exactly-once implementation.
2. Correct the following v1 triples `(deterministic, idempotent, cacheable)`:

   | Capability | Corrected flags |
   |---|---|
   | `audio.synthesize@1` | `(false, true, true)` |
   | `dataset.get_item@1` | `(false, true, false)` |
   | `dataset.list_splits@1` | `(false, true, false)` |
   | `dataset.list_items@1` | `(false, true, false)` |
   | `dataset.get_artifact@1` | `(false, true, false)` |

   `dataset.list` and `dataset.describe` retain `(true, true, false)`: both
   providers derive them from unchanged local definitions, not remote state.
   Content-addressed artifact store/retrieve flags remain `(true, true, false)`;
   content identity does not remove the need to reach storage.
3. `cacheable` governs only the Toolbox executor cache. `no_cache` bypasses its
   reads, while successful cacheable results still populate it. Adapter
   metadata/mirror TTLs and upstream caches remain separate. Disabling executor
   reuse neither forces an uncached network response nor creates a consistent
   multi-query snapshot of a moving revision. This decision leaves current
   five-minute metadata and optional seven-day artifact mirroring policies
   intact. `get_item` has no adapter metadata cache.
4. Treat these as compatible v1 corrections for the current consumers: request
   and result shapes, accepted inputs, provider bindings and idempotency do not
   change; the flags now describe existing implementations honestly. This is a
   public metadata change, not a claim that weaker guarantees are harmless.
   Removing executor reuse can increase latency/upstream work, and clients
   requiring the previous stronger promise must migrate to an explicitly
   enforced contract before relying on it. An old advertised flag cannot make
   neural output or a moving branch reproducible. A future immutable-only
   dataset or stronger reproducibility requirement needs its own version and
   migration decision; it is not imposed on existing v1 inputs here.
5. Publish YAML/static contract/REST/MCP agreement in the Toolbox, then refresh
   consumer fixtures byte-for-byte with `capture_toolbox_contract.py --ref`
   from an immutable final Toolbox SHA, including schemas and checksums. The
   companion consumer PR may capture the reviewed Toolbox branch before merge;
   the public files at that SHA remain its provenance. If those files change,
   recapture before integration. Owners review both PRs together before release.
   Keep the live CI branch/ref selection policy unchanged. Do not extend the
   checker with unused determinism/cacheability requirements.

## Consequences

- Toolbox binding/publication tests pin the corrected triples. Real-provider
  mocked HTTP regressions exercise moving/default revisions through metadata
  expiry and optional mirror expiry, separately from the executor cache.
- Consumer regressions verify the refreshed snapshot and that catalogue
  eligibility and idempotent dataset retries remain independent of output
  determinism/cache permission. Existing non-idempotent retry refusals remain.
- The SDK registry, planner, result schemas and runtime recovery algorithm do
  not change. If a future policy starts consuming either corrected flag, its
  contract checks and migration must be added with that policy.
- Immutable Dataset references remain [Toolbox #141/PR #155](https://github.com/A11yDevs/acessilia-toolbox/pull/155).
  Full MCP transport/error parity remains proposed in [ADR-0027](0027-mcp-core-toolbox-contract.md).
