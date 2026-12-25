# 0041. Atomic logical commitment for a bounded pilot

[Brazilian Portuguese](0041-pilot-logical-commitment.pt-br.md)

- **Status:** Accepted — direction and A01–A05 explicitly ratified; implementation prerequisites remain
- **Date:** 2026-12-06
- **Components:** Core, application persistence, SDK, Toolbox, infrastructure
- **Issues:** [#640](https://github.com/A11yDevs/acessilia/issues/640), [#639](https://github.com/A11yDevs/acessilia/issues/639), [#632](https://github.com/A11yDevs/acessilia/issues/632), [#735](https://github.com/A11yDevs/acessilia/issues/735), [Toolbox #255](https://github.com/A11yDevs/acessilia-toolbox/issues/255)
- **Ratification:** 2026-12-06, by the maintainer: D1–D7 direction, clause-limited normative reconciliation of [ADR-0020](0020-job-resumption-and-operation-journal.md), and preservation of Stateless Toolbox.
- **Explicit amendment ratification:** 2026-12-06, by the maintainer, A01–A05 as a block, including the editorial clarification that single-host qualifies each component’s persistence boundary, without requiring Core/Toolbox co-location or shared databases, volumes or authorities. Source-document incorporation is tracked below.

## Context

PL-02 distinguishes the remote operation/command, its result, the authorized
logical consumption/effect, and the plan/step. [Correlated observations](../architecture/correlated-observation-contract.md)
and the [#639 delivery boundary](../../libs/core/src/acessilia_core/operation_delivery.py)
preserve operational correlation; they do not commit a logical effect. The
[private oracles](../architecture/core640-pl02-oracles.md) describe acceptance
conditions, not a persistence protocol.

The operational correlation journal already uses `history.db`. Phase checkpoints
are separate JSON files. Atomic file replacement and a SQLite commit do not form
one transaction. A resumed step, a received result or a restored checkpoint does
not prove that decision, effect and progress committed together. ADR-0020's
historical replay/cleanup assumptions therefore need a profile-limited disposition.

The maintainer ratified the D1–D7 direction, its ADR-0020 reconciliation and
preservation of Stateless Toolbox on **2026-12-06**. Semantic uniqueness and
retention policy remain open as **conditions of implementation authorization**,
not permission to infer a protocol. Ratification records an architectural
direction, not an implemented or qualified guarantee. The maintainer subsequently
explicitly ratified A01–A05 as a block on the same date; implementation
prerequisites remain independent of that normative ratification. The transversal
See [ADR-0044](0044-recoverable-identified-operations.md) for recoverable-operations;
this ADR neither accepts it nor changes its operational contracts.

## Decision (direction ratified; implementation conditions remain)

### 1. Bounded, versioned pilot

The scope is the minimum logical aggregate of the representative 0.3.0 slice
selected through #640/#735. `math.recognize@1` through `formula-recognizer` remains
the preliminary candidate, not an approved provider/output/no-recognition choice.
The aggregate contains the committed decision, the authorized logical effect and
the durable progress needed to recover that effect, with their binding and
expected revision. It need not move the whole manifest or all job state into SQL. Committing one
unit does not by itself complete every obligation/job goal or authorize unplanned
work. The existing [ADR-0026 export gate](0026-strict-canonical-export-gate.md) remains required.

Adoption is incremental, through an explicitly versioned, opt-in profile for
**new jobs**. Its identity/version and compatibility matrix must be recorded
before implementation acceptance. This adoption/persistence profile is neither a
new planning domain nor a synonym for the Toolbox operational profile.
Persisted profile identity survives restart,
configuration changes and plan/checkpoint replacement. There is no automatic
backfill, upgrade of old jobs, reconstruction of historical commitments from a
successful response/checkpoint, or downgrade by toggling a flag. Legacy jobs keep
their recorded contract; existing F9 conservative suspension is not relaxed.

Dynamic composition, multi-host coordination, brokers, event sourcing and the
broader 0.4.0 refactor are outside this decision. Bootstrap remains knowledge
acquisition, `obligations@2.4` remains the supported planning baseline, and the
causal profile is not promoted.

### 2. Pilot SQLite, independent authorities and persistence categories

The hosting application must commit the pilot's **decision, effect and progress
atomically in one SQLite transaction in the existing `history.db`**. Domain tables
for that aggregate are permitted in the same database. They are not another
operational journal, correlation authority or persistence service. Their exact
layout is not specified here. The existing operational journal remains the sole
Core mapping to the original operation/authority; the Toolbox remains owner of
operational admission, execution, cancellation and result.

SQLite is the selected technology for **both the Core application's pilot
persistence and the Toolbox's pilot operational persistence**, in independent
databases with independent authorities. Core `history.db` is not the Toolbox
store; neither component directly opens or mutates the other's database.
Single-host qualifies **each component’s own persistence boundary**; it does not
require Core and Toolbox to share a host, database, volume or authority. This
release introduces no additional persistence infrastructure, Event Sourcing,
parallel journal, RocksDB or PostgreSQL. Future technology evolution remains
possible through domain guarantees; it is not a migration proposal for this release.

| Persistence category | Required distinction |
|---|---|
| Mutable current state | Current aggregate revision, progress and operational lifecycle may advance through authorized transitions in their owning domain. Current state is not itself the historical decision record. |
| Committed decisions | Decision and committed effect/progress facts remain immutable throughout their bounded retention; later current-state updates must not rewrite them or turn replay into another effect. |
| Stable identity bindings | Consumption identity and its explicit authorization/operation/result binding survive replay, restart and plan/checkpoint changes; mutable plan state cannot reassign the same unit or authority. |
| Immutable artifacts by reference/digest | Referenced bytes/digests identify immutable content when actually available. References do not turn artifact storage into decision authority or imply unlimited availability/retention. |

Logical domain state must not overwrite operational lifecycle state or infer
Toolbox success from cache/artifact presence. Operation-to-consumption cardinality
is not constrained to one: one operation may serve distinct authorized consumptions.
Bindings and retained evidence do not create a competing Toolbox result authority.

[ADR-0016](0016-core-package.md) is preserved: the Core owns logical models/policy,
receives persistence through application-owned ports and imports no SQLite,
backend or environment configuration. The application owns the technology and
transaction boundary. Ports express required domain guarantees, including atomicity,
conditional revision, uniqueness and replay, rather than a speculative backend
API. Preserve existing ports and coordinate any necessary evolution; do not add
speculative abstractions/adapters for hypothetical technologies. This docs-only
record changes no port or implementation.

File checkpoints may remain compatible projections or carry state outside the
selected aggregate. They cannot be the sole proof of an aggregate's commitment,
nor may their replacement erase that proof. Recovery of the selected aggregate
must use its authoritative transaction, without claiming that unrelated file,
provider, artifact or email effects participate in it. Necessary projection/reconstruction work and historical identities remain subject
to #908 and explicit review; no speculative adapter is prescribed.

### 3. Stable opaque identity and semantic uniqueness

An authorized logical unit receives an opaque stable consumption identity,
persisted and explicitly bound to its scope, target/obligation, relevant input
and context, operation/authority, result/contract and authorization. Only actually
available result/reference/digest/provenance may be recorded. Plan/step and HTTP
attempt are context/diagnostics, not sole consumption keys.

The same authorized unit must retain its identity across replay, restart and
plan/checkpoint replacement. Distinct consumptions require distinct authorizations
and genuinely distinct semantic units; assigning another opaque ID is insufficient.
**Transactional semantic uniqueness is mandatory in addition to identifier
uniqueness**: competing deliveries or different proposed IDs must not apply the
same authorized effect twice. The semantic equivalence/collision criterion is
still open below; no serialized key, generation algorithm or DDL is chosen.
No UUIDv7, watermark or time-based replay inference is introduced.

### 4. Conditional commitment and historical replay

After envelope validation and applicable authentication/authorization of scope
and decision access, consult the recorded consumption decision. An identical
replay of a committed decision returns that decision without mutation **before**
validating current context for a new consumption, even when the current revision
advanced. Historical replay grants neither new access nor a new effect.

For conflicting content/binding, preserve the committed decision and effect and
report the conflict. An uncommitted or ambiguous prior outcome must be reconciled
before acceptance. For a new consumption, validate current authorization,
operation/result binding, valid plan/step, target, input and relevant context.
The transaction must condition commitment on the expected logical revision and
enforce semantic uniqueness with the decision/effect/progress update. A stale
revision cannot authorize the same update through a new ID.

A committed transaction is the logical boundary, not an HTTP response, memory
flag or best-effort checkpoint save. Lost/ambiguous acknowledgement requires
lookup/reconciliation of the same identity. Unknown persistence or operational
state suspends acceptance and dependent work; it grants no new remote submission,
identity, fallback or implicit replan. F8 (`ToolboxOperationWaitTimeout`) remains
**non-terminal in the planned flow**: it ends the local wait, not the operation
or the job. It establishes neither terminal failure nor proven absence and does
not authorize a new execution; recovery/reconciliation keeps the same operation
and authority. Existing F9 safeguards remain. Further execution requires a valid
authorized plan and the supported bounded policy.

### 5. Bounded retention, restore and rollback

Retention must be limited and coordinated by dependencies among operational
correlation, logical decisions/effects/progress, resumable checkpoints and retained
Toolbox results/markers/references. No arbitrary numerical window is established
here. A terminal/cancelled job, expired cache or replaced checkpoint is not alone
proof that all dependent recovery facts may be deleted. Unresolved state cannot
be converted into proven absence and reexecution by cleanup.

The policy must bound storage and define what happens when safe recovery is no
longer available: explicit suspension or an authorized terminal disposition,
without implicit resurrection or indefinite retention. The concrete policy and
windows remain open. Cancellation is not deletion consent (ADR-0035).

Backup/snapshot acquisition must produce a **WAL-consistent recovery point**
preserving all commits required by retention at that point, including committed
data still in the WAL. Copying only the main `history.db` file is not evidence
of that consistency. The acquisition procedure must be qualified under concurrent
writes and relevant WAL states, with independent evidence that all retained
commits at the declared recovery point are preserved. No tool or implementation
is selected here. Backup acquisition consistency, restore consistency and
binary/schema/profile compatibility are separate requirements; qualification of
one does not establish the others.

Restore must preserve a consistent logical aggregate and its original operational
binding, with the required artifacts/projections or an explicit refusal/suspension.
Do not expose divergent restored stores as the same active authority. Rollback
must declare supported binaries/schema/profile combinations; drain or refuse an
unsupported transition. Disabling the profile for future jobs does not rewrite
existing jobs or fabricate legacy commitments. Neither restore nor rollback may
silently rebind an operation or rerun work whose outcome is uncertain.

**Decided on 2026-12-24.** After a restoration of `history.db`, an unfinished pilot job
is never resumed: it ends, and the document is submitted again. The
[pilot's guide](../logical-commitment-pilot.md#backup-and-restoration) has the procedure
and its limit.

## Stateless Toolbox: invariant versus pilot topology

The [Toolbox constitution at 2c5e2885](https://github.com/A11yDevs/acessilia-toolbox/blob/2c5e2885655b245556861dacc4ed4a93933b40d0/docs/constitution.md)
Identity and principles 2/6 describe a stateless operational boundary;
[ADR-0006](0006-availability-and-failover.md) targets compatible stateless replicas.
Authoritative durable operation records create a distinction that must be made
explicit, not a silent reversal of those principles.

**Architectural invariant:** the Toolbox remains stateless regarding Core workflow,
goals/planning, agent session and semantic decisions, including logical consumption
and commitment. It never acquires that authority through a durable operation store.
Executors remain substitutable; process identity is not operational authority.
Only ephemeral resources belong to a particular executor instance. Durable
operational authority belongs to the deployment's qualified persistence boundary.

Operational persistence must be explicitly contracted, bounded and owned; it
confers no agentic or logical sovereignty on the Toolbox. Core agentic/logical
sovereignty, executor substitutability and technology-independent persistence
guarantees remain architectural invariants.

That operational persistence may cover admission/command binding, execution
attempts/ownership, cancellation arbitration, terminal outcome and available
payload/reference/digest, with limited retention. It is not agent memory or a
Core logical ledger. Core `history.db` and the Toolbox operational store are
**different ownership domains**: the Toolbox does not open the Core database,
and the Core consumes operational records through published SDK/contracts.

**Pilot limitation:** single-host qualifies each component’s independent SQLite
persistence boundary. Core and Toolbox need not be co-located; no shared
database, volume or authority is required or implied. Each component retains its own storage across
process replacement within its declared host boundary. It is not multi-host availability,
shared network-filesystem WAL or resilience to host/disk loss. A restart-safe
process boundary is not a proven host-failure boundary. Worker replacement still
requires operational ownership/fencing and conservative physical-lifetime handling;
lease expiry alone cannot prove that an old provider stopped.

Horizontal scalability through stateless compatible replicas behind a balancer
remains the architectural evolution target of
ADR-0006. A future topology must preserve access to the same operational authority
and artifacts when an executor changes; it needs separate contract/storage/failure
qualification. SQLite is a bounded pilot backend, **not a permanent architectural
requirement for the Toolbox**. No broker, shared-database migration or replica
implementation is authorized by this ADR.

### Constitutional amendment texts — explicitly ratified 2026-12-06

**The maintainer explicitly ratified A01–A05 as a block on 2026-12-06**, with
the single-host clarification incorporated below. This is normative ratification,
not implementation authorization, runtime qualification or release acceptance.
The dated addenda preserve source wording/history and delimit pilot applicability.
The source-incorporation register below distinguishes ratification from the
publication/merge state of each repository; it never invents a source revision.

#### A01 — Toolbox Constitution, Identity addendum

> Stateless exposure means that workflow, planning, agent-session state and
> semantic decisions remain exclusively with the Agentic Core. Executors are
> substitutable. A deployment may retain bounded authoritative operational
> records independently of a particular executor instance; those records do not
> transfer logical consumption or commitment authority from the Core.

Applicability: architectural invariant; the concrete persistence/topology below
is limited to the explicitly adopted pilot profile.

#### A02 — Toolbox Constitution, principle 2 addendum

> “Decision state” here means agent/logical semantic decision state, not
> operational admission, execution ownership, cancellation arbitration or terminal
> result. Executor-instance state remains ephemeral. Authoritative operational
> persistence belongs to the deployment's qualified persistence boundary and must
> survive executor replacement within its declared failure domain. Retained
> records do not make the Toolbox owner of workflow, planning or logical effects.

Applicability: statelessness and substitutability remain invariants; the pilot
qualifies process replacement within each component’s own host boundary, not
co-location or host/disk-loss survival.

#### A03 — Toolbox Constitution, principle 6 addendum

> Agent/workflow state and logical decisions/effects/progress belong to the Core
> or its persistence layer. Authoritative operational admission, command binding,
> execution, cancellation and result/payload-reference-digest records belong to
> the Toolbox deployment's operational persistence, with limited retention.
> Artifacts remain in their owner store; cache/locks are not authoritative results.
> The pilot selects SQLite for Core and Toolbox in independent databases and
> authorities. No executor may acquire Core semantic authority through this store.

Applicability: ownership separation is invariant; SQLite single-host is the
bounded pilot technology/topology, not a permanent architectural requirement.

#### A04 — ADR-0006, primary mechanism/shared-state addendum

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

#### A05 — ADR-0006, secondary failover addendum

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

ADR-0019 identifiers/ownership, ADR-0035 logical cancellation versus physical
publication and ADR-0040 code-first invalid-output handling remain intact. No
successful logical outcome is inferred from cache/artifact existence. Observe
remains the deployment default. Direction ratification, constitutional amendment
ratification and implementation authorization are distinct; none alone activates
the durable profile or an output-enforcement gate.


### Source-incorporation register — ratified revision 2026-12-06

| Amendment/source | Version/reference | Incorporation/publication state |
|---|---|---|
| A01–A03, Toolbox Constitution Identity and principles 2/6 | [Amended constitution EN](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.md) / [PT](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.pt-br.md); revision `A01–A03@1`, 2026-12-06; HEAD `79d1518b365c10973ab0675bff1a46ada751b411` | Ratified and incorporated in separate [Toolbox Draft #260](https://github.com/A11yDevs/acessilia-toolbox/pull/260), preserving the historical [2c5e2885 baseline](https://github.com/A11yDevs/acessilia-toolbox/blob/2c5e2885655b245556861dacc4ed4a93933b40d0/docs/constitution.md). No source merge is claimed. |
| D1–D7 direction and ADR-0020 reconciliation | ADR-0041 in [Core Draft #1096](https://github.com/A11yDevs/acessilia/pull/1096), ratified 2026-12-06 | Recorded here; implementation prerequisites remain. |
| A04–A05, ADR-0006 | [v2 — ratified pilot addenda](https://github.com/A11yDevs/acessilia/blob/63d8d3e592f3c6a93e7a4e4aab3ae90db2327443/docs/adr/0006-availability-and-failover.md#v2--ratified-pilot-addenda-2026-12-06), revision 2026-12-06; HEAD `63d8d3e592f3c6a93e7a4e4aab3ae90db2327443` | Incorporated in separate [Draft #1098](https://github.com/A11yDevs/acessilia/pull/1098), preserving original text. No ADR-0006 source changes are carried by #1096; a Draft is not a merge. |

The Coordinator supplied both source PR/HEAD references; the table pins each
immutable amended version rather than a moving branch or historical baseline.
Publication in these Drafts is not a merge. The dated revisions identify
documentation addenda, not a new wire contract, profile identifier or persistence
implementation.

## Clause reconciliation with ADR-0020

The maintainer ratified this C01–C18 clause map on **2026-12-06**. ADR-0020's
affected scopes are now **Superseded by ADR-0041** for the explicitly adopted pilot
profile; this is a normative direction, not activation of any profile or creation
of historical commitments. ADR-0020 remains Accepted for all unaffected scopes
and legacy/unselected jobs. Its historical text remains intact beneath dated
scope annotations. A01–A05 were subsequently explicitly ratified as a block on
the same date; their source-incorporation register is separate from this clause
map. Implementation prerequisites below and existing safeguards still apply.

| Clause | Affected scope in ADR-0020 | Ratified pilot disposition |
|---|---|---|
| C01 | Context: unfinished-step replay is safe/finished replay only wasteful | Idempotent capability alone does not authorize logical reapplication or uncertain resubmission. |
| C02 | Checkpoints: files per phase and manifest/execution rows as recovery source | Keep file compatibility; selected logical aggregate is authoritative in one SQL transaction. Media/unrelated phase state is unchanged. |
| C03 | Checkpoints: unusable file implies job failure | Reject unsafe file reuse; consult compatible aggregate recovery and suspend unknown state. Do not invent commitments. |
| C04 | Configuration identity: redo changed phase and all following phases; legacy warning reuse | Configuration change cannot erase/reapply a committed unit or opt old jobs into the pilot. New work requires current authorization. |
| C05 | Payloads: no second representation | Domain aggregate tables are permitted in the same DB; no second correlation authority or divergent authoritative logical copy. |
| C06 | Recovery: startup queued/processing rules and re-enqueue/fail conditions | Queue/reconciliation eligibility requires safe recorded-profile recovery; queue entry alone grants no execution/commit. Preserve queue idempotence. |
| C07 | Recovery: cancellation removes upload/checkpoints | Cleanup obeys dependency retention; cancel intent does not erase needed recovery evidence. |
| C08 | Recovery: only explicit cancellation clears retained state | Preserve shutdown/cancellation distinction; deletion also needs the coordinated safe-retention disposition. |
| C09 | Recovery: latest-file progress and unchanged executor/fail-open semantics | Restore committed progress; distinguish historical replay from new conditional consumption and suspend uncertainty. Valid planning, one budget owner and waiting semantics stay required. |
| C10 | Delivery: automatic export re-run on resume | Trigger only from safe authoritative pilot recovery and applicable external-operation contracts; external publication/email are outside the SQL transaction. Existing email-duplication limitation remains. |
| C11 | Recovery: terminal/cancel cleanup and seven-day sweep | Pilot cleanup is bounded and dependency-coordinated, not an arbitrary inherited cache deadline. |
| C12 | Journal mapping: reuse joins rather than repeats provider | Keep sole operational correlation; retained authority/outcome and conservative recovery qualify any execution claim. |
| C13 | Journal: expired-operation repeat and row deletion; identity-only operational role retained | No expiry-driven resurrection or unsafe cleanup. Same-DB logical tables are separate from the existing correlation journal; Toolbox still owns outcome. |
| C14 | Consequences: restart/latest checkpoint and unfinished-call repetition | Resume the same recorded aggregate/operation safely; do not equate restart with permission to repeat. |
| C15 | Consequences: no usable checkpoint always fails | Profile-specific aggregate recovery or suspension; no fabricated historical success. |
| C16 | Consequences: resume flag restores old behaviour | Flag may stop scheduling, not downgrade an existing profile or discard commitments. |
| C17 | Consequences: Toolbox restart loses results/provider runs again | Pilot uses qualified retained operational records; unavailable/expired authority is inconclusive, not a resend permit. |
| C18 | Consequences: exactly one added table and cleanup ownership | Same history.db may contain logical domain tables; coordinate their retention without another journal/service. |

Retained without supersession: the historical incident/date; task-scoped ports
and no-task benchmark/CLI behavior; checkpoint version/hash validation; graceful
shutdown is not cancellation; no repeated confirmation email and the explicit
external delivery/email limits; operational mapping ownership and extension of
call coverage; bounded file projections; the requirement for legacy regression
suites. Those suites remain necessary, with additional pilot evidence below.
No blanket executor retry/replan policy or external exactly-once guarantee is added.

## Alternatives considered and not selected

- A recoverable split commitment across journal and files: not selected for the
  pilot's minimum aggregate because it introduces additional ambiguous cuts and
  reconciliation proof. Files outside that aggregate may remain separate.
- A separate logical journal/database, broker or distributed transaction service:
  duplicates authority or exceeds the bounded pilot scope.
- Opaque IDs without semantic uniqueness, or keys based only on operation/plan/
  HTTP attempt: cannot prevent duplicate effects or distinguish authorized units.
- Hash-only identity as the primary choice: not the selected direction; explicit
  binding and a semantic uniqueness rule are required regardless of encoding.
- Automatic historical backfill, flag-based downgrade or unbounded tombstones:
  invent evidence, weaken compatibility or violate limited retention.

## Consequences, risks and necessary evidence

The minimum pilot obtains one logical transaction boundary while operational
ownership and external effects remain separate. This requires a host persistence
adapter, compatible projections/migration and explicit lifecycle/retention policy;
none is implemented here. SQLite writer contention, transaction size, conditional
revision races, semantic collisions, restore of stale snapshots and profile mixing
need measured bounds. WAL/FULL and qualified SQLite do not by themselves prove
filesystem/controller durability, reboot/power-loss recovery or multi-host HA.

Implementation acceptance requires: approved semantic uniqueness/profile/retention
choices; real transactions showing atomic decision/effect/progress and conditional
revision under competing deliveries; identical committed replay after revision
advance, conflict preservation and distinct authorized consumptions; failpoints
before/during/after commit, lost ack, replaced plan/checkpoint, unavailable storage,
retention and supported restore/rollback. Witnesses must be independent of a
self-reported commit flag. Private fixture success is not this evidence.

#735 must record the shared G07/G08 run with actual compatible Core/SDK/Toolbox,
provider/corpus/contracts and storage, operational recovery, logical application
and a consequence-driven valid replan or explicit bounded termination. Qualify
executor substitutability and authority continuity within the selected failure
domain. Host reboot/power-loss, arm64 and production storage remain separately
unproven until exercised; external effects keep their own guarantees.

## Open semantic decisions — conditions of implementation authorization

Maintainers must resolve and approve the following conditions before authorizing
implementation of the affected slice. Ratifying D1–D7 does not supply defaults
for unresolved semantics, approve a speculative adapter or authorize production
implementation. Evidence acceptance and release acceptance remain later, distinct
steps. A01–A05 ratification does not resolve these implementation prerequisites
or authorize a protocol by inference.

1. **Consumption semantic uniqueness:** which authorized work/target/obligation,
   effect and relevant revision make the same unit; collision/conflict handling,
   fan-out authorization and the guard relating that unit to the opaque ID.
   A second ID or a distinct plan is not a second authorization.
2. **Limited retention policy:** dependencies and bounded horizons for logical
   decisions, operational correlation/results/markers, checkpoints and restore;
   safe GC and explicit suspension/terminal disposition without resurrection.
   No numerical windows or infinite retention are approved here.
3. Profile identity/version, minimum aggregate representation and adapter,
   compatible historical window and supported rollback; limits/observability of
   contention, ambiguity and termination; final capability/provider/no-recognition
   semantics and complementary qualification case.
4. **Restore and artifacts:** the supported consistent backup/restore and rollback
   envelope, original-authority reconciliation, immutable artifact/reference/digest
   availability and integrity, and safe suspension when required evidence is
   missing. Qualification criteria must be approved before PL-02 implementation
   authorization; this record supplies no backup tool or new persistence adapter.

Core/application, SDK, Toolbox and infrastructure owners must review their
boundaries. Architect provides the independent architectural assessment and
recommendations; maintainers decide and ratify the affected normative clauses
through the applicable governance process. Decision and ratification belong
exclusively to maintainers. Architectural assessment, normative acceptance,
implementation authorization and release acceptance remain distinct. #640 supplies
technical evidence and #735 integrated acceptance. This direction ratification
authorizes no implementation, rollout, merge or feature/gate activation. It
supersedes only the mapped ADR-0020 pilot scopes. A01–A05 are explicitly ratified,
with source incorporation/version references in the register.

## Decision history

- **2026-12-06 — Proposed:** initial D1–D7 record and reconciliation submitted in
  Draft #1096; documentary review clarified WAL-consistent backup acquisition,
  non-terminal F8 and maintainers' exclusive decision/ratification authority.
- **2026-12-06 — Direction ratified:** maintainer ratified D1–D7, the C01–C18
  normative reconciliation and preservation of Stateless Toolbox. Implementation
  conditions remain open; A01–A05 await explicit constitutional ratification.
  No implementation, runtime qualification or release acceptance is recorded.

- **2026-12-06 — A01–A05 explicitly ratified as a block:** maintainer also approved
  the editorial clarification that single-host applies to each component’s own
  persistence boundary, without requiring co-location or shared databases,
  volumes or authorities. Canonical ADR-0006 v2 A04/A05 addenda are recorded in
  separate Draft #1098, at the version pinned in the incorporation register;
  this Draft #1096 records D1–D7. Toolbox A01–A03 is incorporated in separate
  Draft #260, at the version pinned in the register. Implementation
  prerequisites, observe and durable-off remain unchanged.
