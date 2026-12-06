# 0006. Availability through replicas; SDK failover as a secondary mechanism

- **Status:** Accepted
- **Date:** 2026-10-18
- **Components:** core, SDK, Toolbox, infrastructure
- **Issues:** [#150](https://github.com/A11yDevs/acessilia/issues/150), [#152](https://github.com/A11yDevs/acessilia/issues/152) (P6)

## Context

With local fallbacks removed
([ADR-0003](0003-remote-only-operational-capabilities.md)), the core depends
on the Toolbox being reachable. The Toolbox is already designed to be
stateless: artifacts live in object storage and caches in Valkey (Toolbox
constitution, principles 2 and 6). It also allows technical failover between
equivalent replicas (principle 5). Client-side failover between independent
Toolbox deployments was added to the SDK in
[#153](https://github.com/A11yDevs/acessilia/pull/153).

## Decision

**Primary mechanism: replicas behind a load balancer.**
- A Toolbox deployment runs stateless, compatible replicas behind one load
  balancer.
- The replicas share the artifact store (MinIO/S3) and the cache and locks
  (Valkey), so every `ArtifactRef` stays valid whichever replica answers.
- The core and the SDK see a single `base_url` (`TOOLBOX_BASE_URL`) that
  points at the balancer.

**Responsibilities:**

| Component | Responsible for |
|---|---|
| Toolbox | Compatible replicas, health checks, distributed execution, idempotent capabilities |
| Infrastructure | Load balancing, shared storage, failure recovery |
| SDK | Timeouts, bounded retries with backoff (idempotent calls only), uniform error mapping |
| Core | What to do when a capability is unavailable: fail the step, or degrade it visibly as a business decision |

**Secondary mechanism: SDK failover across independent deployments.**
- The SDK's multi-endpoint failover (`endpoints=`) is reserved for
  independent Toolbox deployments, for example another site.
- It moves to the next endpoint only when an instance could not serve the
  request (timeout, network error, 503, 504). 4xx errors and contract
  violations are raised at once.
- It uses a secondary endpoint only if that endpoint's catalogue publishes the
  capability at the expected contract version, for the requested provider.
- When every endpoint fails, it reports every cause in one error
  (`ToolboxUnavailable`).
- Automatic re-upload of an artifact unknown to another deployment is not a
  failover mechanism. It is off by default (`resend_file_on_missing_artifact`),
  because it adds traffic and complexity and risks inconsistent artifacts.

**No silent fallbacks.** No path silently produces a result through a
different implementation. Failovers are observable: the SDK calls an
`on_failover` hook and the core logs it.

## Consequences

- **Infrastructure work:** a deployment with replicas, a balancer and shared
  MinIO/Valkey is needed. It is tracked as an infrastructure issue in the
  #152 backlog.
- **#150 F1:** keeps `TOOLBOX_BASE_URL` as the single primary endpoint. An
  optional `TOOLBOX_BASE_URLS` serves only independent deployments.
- **Audit of [#938](https://github.com/A11yDevs/acessilia/issues/938) (2026-12-01):** production pins `TOOLBOX_BASE_URL` and an
  empty `TOOLBOX_BASE_URLS`; staging defaults the URL to the host-local Toolbox
  but does not override the list, so an inherited `.env` can add independent
  secondaries. These files prove one endpoint by default, not a live load
  balancer or replica set: compatible replicas behind a balancer remain the
  intended architecture, while the live server state was not audited.
  Primary-only catalogue inspection is aligned with the endpoint execution
  starts on when the list is empty. Independent secondaries remain a
  documented limitation; the gate does not union catalogues.
- **Verified today:** `libs/sdk/tests/test_failover.py` covers failover
  triggers, skipping incompatible secondaries, bounded retries and backoff,
  the combined error, and resend being off by default.
- **Planned verification:** an end-to-end check with two Toolbox replicas
  behind a balancer, where stopping one replica must not fail a job.

<!-- ADR-0041-SOURCE-ADDENDA -->
## ADR-0041 addenda — ratified 2026-12-06

The maintainer explicitly ratified [ADR-0041 A01–A05](0041-pilot-logical-commitment.md#constitutional-amendment-texts--explicitly-ratified-2026-12-06)
as a block on 2026-12-06. This dated source revision incorporates A04/A05 below;
the original text above is preserved as history. These addenda govern only the
explicitly adopted pilot profile where specified; other clauses/scopes remain.
The [source-incorporation register](0041-pilot-logical-commitment.md#source-incorporation-register--ratified-revision-2026-12-06)
tracks Core/Toolbox document versions separately from ratification and merge.

Core retains agentic/logical sovereignty. Toolbox workflow/planning/session and
semantic-decision statelessness, executor substitutability and horizontal
scalability remain architectural invariants. Operational persistence is bounded
and explicitly contracted. Persistence mechanisms remain technology-independent
at the domain boundary: SQLite is selected for this pilot, not a permanent
architectural technology mandate or an additional infrastructure proposal.

### A04 — ADR-0006, primary mechanism/shared-state addendum

> Compatible stateless replicas behind a balancer remain the architectural
> evolution target. Substitution must preserve access to the original operational
> authority and retained artifacts/results as well as contract compatibility;
> artifact/cache compatibility alone is insufficient. The explicitly adopted
> pilot uses independent Core and Toolbox SQLite databases, each within its own
> qualified single-host persistence boundary. This does not require co-location
> or shared databases, volumes or authorities. This pilot does not deliver
> multi-host HA or authorize additional infrastructure. A future topology requires
> separate qualification.

Applicability: the SQLite exception is pilot-only; the stateless/substitutable
executor objective remains. Existing replica infrastructure is not claimed here.

### A05 — ADR-0006, secondary failover addendum

> For an identified operation bound to an authority, timeout, network failure,
> 503/504 or a compatible catalogue alone cannot authorize another execution on
> an independent authority. Recover/reconcile through a compatible endpoint
> serving the original authority, or suspend/refuse safely. In the planned flow,
> F8 (`ToolboxOperationWaitTimeout`) remains non-terminal, not proven absence or
> permission for another execution. No silent fallback or logical reapplication
> follows from endpoint replacement.

Applicability: bound-operation recovery within the adopted pilot profile,
synchronous or asynchronous; it does not invent a new endpoint, wire state or
blanket retry/replan policy, or rewrite independent-deployment behavior outside
that scope. ADR-0006's existing history and other clauses remain intact.

These source addenda do not qualify storage, restore or runtime behavior, activate
a profile, authorize implementation or accept a release. PL-02 requires approved
semantic uniqueness, retention, profile/compatibility, restore and artifact
prerequisites in ADR-0041; observe/durable-off remain. No co-location or shared
Core/Toolbox database, volume or authority is required or implied.
<!-- /ADR-0041-SOURCE-ADDENDA -->
