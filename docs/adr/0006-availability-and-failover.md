# 0006. Availability through replicas; SDK failover as a secondary mechanism

- **Status:** Accepted
- **Date:** 2026-10-18
- **Revision:** v2 — A04–A05 pilot addenda, 2026-12-06
- **Ratification:** Explicitly ratified by the maintainer on 2026-12-06 for the bounded pilot profile only.
- **Components:** core, SDK, Toolbox, infrastructure
- **Issues:** [#150](https://github.com/A11yDevs/acessilia/issues/150), [#152](https://github.com/A11yDevs/acessilia/issues/152) (P6)

> **Pilot precedence:** The [v2 addenda](#v2--ratified-pilot-addenda-2026-12-06)
> qualify the primary/shared-state and secondary failover clauses only for the
> explicitly adopted pilot. The original decision and its audit below are
> preserved as history and continue to apply outside that scope.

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

## v2 — Ratified pilot addenda (2026-12-06)

The maintainer explicitly ratified A04–A05 on **2026-12-06**. This revision
appends those addenda to the canonical ADR without deleting the 2026-10-18
decision or the 2026-12-01 audit. It applies only to the explicitly adopted,
versioned, opt-in pilot profile for new jobs described by ADR-0041. It does not
migrate legacy/unselected jobs, activate a profile, authorize implementation,
merge or deployment, or declare a runtime/release gate satisfied.

### A04 — Primary mechanism and shared state

> Compatible stateless replicas behind a balancer remain the architectural
> evolution target. Substitution must preserve access to the original operational
> authority and retained artifacts/results as well as contract compatibility;
> artifact/cache compatibility alone is insufficient. The explicitly adopted
> pilot uses independent Core and Toolbox SQLite databases, each within its own
> qualified single-host persistence boundary. This does not require co-location
> or shared databases, volumes or authorities. This pilot does not deliver
> multi-host HA or authorize additional infrastructure. A future topology requires
> separate qualification.

Single-host bounds the qualified persistence of **each component separately**.
Core and Toolbox may run on different hosts. Single-host imposes no co-location
requirement; they share no database, volume or authority. Neither component
opens or mutates the other's store. Core's application-owned `history.db` and
Toolbox's operational database remain independent, accessed through their
respective contracts.

Core retains logical and agentic sovereignty: workflow, planning, semantic
decisions and logical effects/progress belong to Core and its application
persistence. Toolbox remains stateless with respect to that state; executor
instances remain substitutable. Only bounded, explicitly contracted operational
records (admission, command binding, execution ownership, cancellation and
result/payload-reference-digest) may persist in Toolbox's own qualified boundary,
independently of an executor instance. Cache, locks and artifact presence are
not authoritative operational results or proof of logical commitment. Retention
and recovery guarantees remain explicit and bounded; no numerical window or
perpetual guarantee is introduced here.

SQLite is the bounded pilot choice, not a permanent architectural dependency
of these guarantees. Persistence mechanisms remain technologically independent:
contracts express domain guarantees rather than requiring a particular engine.
Horizontal scalability through compatible stateless, substitutable executors
remains an architectural objective. This single-host pilot qualifies neither
multi-host HA nor survival of host/disk loss, and claims no deployed replica set.
Future mechanisms/topologies require separate qualification without transferring
Core semantic authority to Toolbox.

### A05 — Secondary failover and bound-operation recovery

> For an identified operation bound to an authority, timeout, network failure,
> 503/504 or a compatible catalogue alone cannot authorize another execution on
> an independent authority. Recover/reconcile through a compatible endpoint
> serving the original authority, or suspend/refuse safely. In the planned flow,
> F8 (`ToolboxOperationWaitTimeout`) remains non-terminal, not proven absence or
> permission for another execution. No silent fallback or logical reapplication
> follows from endpoint replacement.

This qualifies recovery of bound identified operations in the adopted pilot,
synchronous or asynchronous. A replacement endpoint must preserve the original
operational authority and access to the retained result/artifact; endpoint or
catalogue compatibility alone cannot establish that continuity. If recovery is
unavailable or inconclusive, suspend/refuse safely rather than submit another
execution to an independent authority. F8 does not prove failure, absence,
cancellation or terminal completion. A different endpoint or operation identifier
does not grant another logical application.

This addendum introduces no endpoint, wire state or general retry/replan policy
and does not rewrite independent-deployment behavior outside the pilot. The
remaining ADR-0006 clauses, including observability and no silent fallbacks,
remain intact. ADR-0019 operation ownership, ADR-0035 cancellation/publication
boundaries and ADR-0040 invalid-output classification remain unchanged.

### Cross-references and revision provenance

- **Core ADR-0041:** [EN](https://github.com/A11yDevs/acessilia/blob/fa6df47a85534584d825f62113c7a73e50afd5de/docs/adr/0041-pilot-logical-commitment.md) / [PT](https://github.com/A11yDevs/acessilia/blob/fa6df47a85534584d825f62113c7a73e50afd5de/docs/adr/0041-pilot-logical-commitment.pt-br.md),
  A04–A05 source in [Draft PR #1096](https://github.com/A11yDevs/acessilia/pull/1096),
  read at HEAD `fa6df47a85534584d825f62113c7a73e50afd5de`. That snapshot records explicit
  maintainer ratification of A01–A05; this dated revision incorporates A04–A05
  into their canonical source. Direction ratification, amendment ratification, implementation
  authorization and runtime/release acceptance remain separate.
- **Toolbox Constitution A01–A03@1 (2026-12-06):** separate
  [Draft PR #260](https://github.com/A11yDevs/acessilia-toolbox/pull/260),
  read at HEAD `79d1518b365c10973ab0675bff1a46ada751b411`; [EN](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.md) / [PT](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.pt-br.md).
  Its Identity and principles 2/6 own the corresponding Toolbox wording; this
  Core revision neither edits that constitution nor transfers its authority.
- **Related preserved contracts:** [ADR-0019](0019-operation-identifiers-and-cancellation.md),
  [ADR-0035](0035-cancellation-publication-boundary.md),
  [ADR-0040](0040-provider-output-validation.md).

### Revision history

- **v1 — 2026-10-18:** Accepted replica availability and secondary SDK failover.
- **2026-12-01:** #938 configuration/catalogue audit retained above.
- **v2 — 2026-12-06:** Explicit maintainer ratification of A04–A05, limited to
  the adopted pilot; original text and unaffected scopes preserved. Documentation
  only; no implementation or runtime qualification recorded.
