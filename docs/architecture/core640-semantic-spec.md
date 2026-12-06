# Semantic specification proposals for logical consumption (#640)

[Brazilian Portuguese](core640-semantic-spec.pt-br.md)

**Status: Draft proposals for maintainer decision; no PL-02 implementation.**
Scope: the minimum pilot aggregate of logical decision, effect and recovery
progress, under the D1–D7 direction supplied by the maintainer. This document
elaborates [#640](https://github.com/A11yDevs/acessilia/issues/640), not a new ADR.
The architectural reference is [ADR-0041 at 45e6992a](https://github.com/A11yDevs/acessilia/blob/45e6992a79db3063c864f1c1e18e1fa9522cea67/docs/adr/0041-pilot-logical-commitment.md)
([Core #1096](https://github.com/A11yDevs/acessilia/pull/1096)). Its status is
**Accepted — direction and A01–A05 explicitly ratified; implementation
prerequisites remain**. The maintainer explicitly ratified D1–D7, the
clause-limited ADR-0020 reconciliation and A01–A05 on **2026-12-06**, including
single-host per component's persistence boundary.

Ratification and source incorporation are distinct. The ADR's source register
pins the following amended documentation revisions:

| Ratified amendments | Source incorporation reference |
| --- | --- |
| A01–A03, `A01–A03@1` | [Toolbox #260](https://github.com/A11yDevs/acessilia-toolbox/pull/260), HEAD `79d1518b365c10973ab0675bff1a46ada751b411`: [Constitution EN](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.md) / [PT](https://github.com/A11yDevs/acessilia-toolbox/blob/79d1518b365c10973ab0675bff1a46ada751b411/docs/constitution.pt-br.md). |
| A04–A05, ADR-0006 v2 | [Core #1098](https://github.com/A11yDevs/acessilia/pull/1098), HEAD `63d8d3e592f3c6a93e7a4e4aab3ae90db2327443`: [ADR-0006 EN](https://github.com/A11yDevs/acessilia/blob/63d8d3e592f3c6a93e7a4e4aab3ae90db2327443/docs/adr/0006-availability-and-failover.md) / [PT](https://github.com/A11yDevs/acessilia/blob/63d8d3e592f3c6a93e7a4e4aab3ae90db2327443/docs/adr/0006-availability-and-failover.pt-br.md). |

These references establish incorporation in the cited source revisions, not
merge, deployment or runtime qualification. This specification edits neither
source nor ADR. Ratification of D1–D7/A01–A05 does not settle S1–S5, select a
protocol or authorize PL-02 implementation.

## 1. Fixed boundaries and decision authority

The supplied direction fixes one atomic application-owned SQLite transaction in
the existing Core `history.db` for the selected decision/effect/progress aggregate.
Domain tables may represent that aggregate; the existing `operation_journal`
remains the sole Core operational correlation journal. Toolbox operational state
stays in its **independent database and authority**. No transaction spans the two
stores, the artifact store, file checkpoints, providers or external publication.
SQLite on each side is the bounded single-host pilot, not multi-host availability
or a permanent Toolbox backend requirement. Each component has its own
persistence boundary; Core/Toolbox co-location or shared databases, volumes or
authorities are not required.

Core owns logical policy through domain ports; the application owns persistence
and transaction adapters. This document adds no port signature, schema, key
encoding, migration or endpoint. It selects no Event Sourcing, second journal,
RocksDB, PostgreSQL or additional infrastructure. `PlanningEngine`,
`obligations@2.4`, bootstrap, ADR-0016/0019/0026/0035/0036/0040, F8/F9 safeguards,
`observe` and production durable-off defaults remain unchanged. In particular,
local wait expiry is not terminal failure, physical drain or a new-work permit.

Sections S1–S5 are **proposals**, including their suggested rejection/suspension
rules and alternatives. Maintainers choose and ratify them after technical owner
consultation and independent architectural assessment. No option is approved by
this text. Architectural acceptance, implementation authorization, qualification
and release/gate decisions remain separate. #735 owns integrated G07/G08.

## S1. Proposed semantic uniqueness of authorized consumption

### S1.1 Equivalence before encoding

Candidate rule: two requests address the same unit when they claim the same
**authorized logical effect slot** in the same workflow/document lineage and
access scope, on the same semantic target generation and relevant input/context,
under an equivalent effect contract. The unit identifies *what may be applied
once*, not the delivery that happened to supply it. Authorization must bind that
unit; issuing a new authorization token is not by itself new work.

The candidate effect slot includes the intended update/obligation semantics and
its effect location. Two obligations or methods that would apply the same update
to that location must be compared, not automatically separated by their IDs.
A newly copied task, target or workflow UUID likewise cannot establish a distinct
lineage or a second effect entitlement by itself. Isolation of truly independent
jobs/documents still requires explicit ownership and authorization evidence.

Relevant context is the contract-declared subset that changes the meaning of the
effect: for example source/input generation, target content, crop or variable
bindings. The expected transaction revision is a concurrency guard; neither an
unrelated manifest revision nor the revision produced by applying this very
effect automatically creates another unit. A material change may authorize new
work only through a valid plan and an explicitly justified new semantic unit.

Opaque consumption IDs reference units and survive redelivery, restart and
plan/checkpoint replacement. Plan/step, HTTP `attempt_id`, call/operation ID,
result digest and fresh UUID are **insufficient uniqueness discriminators**.
In particular, putting the result digest into the equivalence discriminator
would turn a conflicting result into a new effect. Operational correlation and
the original envelope remain mandatory evidence, not the logical deduplication
rule. A transactional guard must enforce both ID binding and semantic uniqueness
with the decision/effect/progress update, including concurrent different IDs.
No serialized tuple/hash/UUID generation scheme or constraint DDL is proposed.
No UUIDv7, watermark or time-based replay inference is introduced.

### S1.2 Proposed replay, collision and fan-out dispositions

| Input situation | Proposed semantic disposition |
| --- | --- |
| Authorized identical committed replay, including after revision advance | Return the recorded decision before current-context checks for new consumption; no effect, progress, goal, artifact, budget or dependent-release increment. |
| Same unit, fresh opaque ID and equivalent evidence | Resolve to the existing unit/decision or reject the alias; never apply a second effect. Alias representation remains open. |
| Same opaque ID bound to a different unit | Binding collision; preserve existing state and deny application. |
| Same unit, conflicting result/outcome, effect or binding | Report conflict and preserve any committed decision/effect; do not make the conflict disappear with another ID, operation or plan. |
| Prior attempt or transaction acknowledgement ambiguous | Reconcile the same unit; suspend acceptance and dependent work until commitment or noncommitment is independently established. |
| New unit with stale current context or failed expected-revision guard | No new effect; re-evaluate current authorization/context under supported planning policy. This is not an automatic replan or resend permit. |
| Distinct authorized units served by one operation | Permit only contract-valid fan-out, retaining the original result and operational binding; prove each unit independently. |

Envelope validation and applicable authenticity, scope and decision-access
authorization precede lookup. Historical replay confers no new access. The
recorded comparison contract determines identical evidence; an adapter may not
silently erase a changed outcome, input, provenance or historical contract
identity. No-recognition/provider semantics remain a separate approved choice.

**Fan-out proposal:** evaluate eligibility per authorized target/effect, without
rewriting the original observation's call/target/input seal. An envelope bound to
one target does not authorize arbitrary retargeting. A multi-target contract or
an explicitly reviewed derivation must justify each consumer. Partial progress
must retain which units committed; retrying a batch must not repeat them.

**Open choices S1:** (A) per-target/effect units with independently committed
progress, or (B) an explicitly indivisible authorized group. Overlapping groups
must share an equivalence guard for the same underlying effect; changing grouping
cannot bypass uniqueness. Maintainers must choose granularity, effect-contract
alias equivalence, lineage/generation rules, context projection and collision
vocabulary, including when genuinely changed work is distinct. The final approved
predicate needs positive and negative examples independent of its encoding.

## S2. Proposed bounded retention and recovery eligibility

### S2.1 Dependency horizons, not an inherited TTL

Propose a documented dependency graph for every retained unit: logical
decision/effect/progress and comparison evidence; original journal correlation;
resumable plans/checkpoints and compatible readers; Toolbox outcome/result/marker;
artifact bytes/references; and any supported restore/rollback recovery points.
The stores retain their own ownership and limits. No single TTL synchronizes
them, and no numerical duration is selected here.

For each dependency, owners must declare its required horizon, admission and
resume conditions, expiry signal, maximum retained scope and disposition when it
cannot be supplied. Distinguish at least: authorized redelivery/replay horizon,
new-consumption/restart eligibility, historical compatibility/rollback window,
artifact availability, and operational physical-lifetime obligations. A replay
of an already materialized logical decision may need less evidence than new
application, but that reduced witness set must itself be approved.

**Open choices S2:** (A) one bounded supported recovery window whose dependencies
are all guaranteed, with earlier refusal of work that cannot fit; or (B)
dependency-specific bounded windows with narrower per-action eligibility.
Either requires explicit budgets/limits and a disposition for expiry or prolonged
uncertainty. Infrastructure measurements and owner guarantees must justify the
chosen bounds; an inherited cache deadline is not justification. Admission must
not promise recoverability beyond the evidence that can actually be retained.

### S2.2 Proposed eligibility, GC and post-expiry behavior

| State/action | Proposed condition or disposition |
| --- | --- |
| Resume/new application | Recorded profile, authorization and all dependencies for that action are supported and available; uncertainty suspends it. |
| Replay without new application | Retained decision and approved minimum replay evidence are sufficient under authorized historical scope; current revision alone does not reject it. |
| Logical GC candidate | No live dependent action requires the fact, or those actions have an explicit approved retirement disposition; GC eligibility is checked against concurrent admission/resume/commit. |
| Checkpoint/plan replacement or terminal/cancelled job | Insufficient alone for deleting decisions, correlation, inputs or recovery evidence. Cancellation is not deletion consent. |
| Missing/expired decision, correlation, result or artifact | No proof of historical noncommitment or new-work eligibility; refuse the unsupported action or persist the approved suspension/terminal disposition. |
| Required evidence horizon exceeded | End the supported recovery/replay action explicitly; no silent resurrection, automatic new UUID/POST, fabricated absence or indefinite promise to retain everything. |

GC must preserve a coherent aggregate and dependency references at the declared
recovery point. Propose racing GC against resume, late delivery and transaction
commit as a required oracle. Readers must distinguish safely retired work,
unsupported history and unknown state; this text chooses no tombstone layout or
permanent deduplication record. An old unit cannot become eligible merely by
being presented with fresh IDs after its evidence expires. Any later independent
work needs demonstrably distinct semantics and fresh valid authorization.

Boundedness and uncertainty must be resolved together: stop admitting dependent
work, suspend or retire unsupported actions through the approved policy rather
than silently prolonging every record. The operational owner must separately
resolve physical execution risk under DO-03; deleting logical state, job
termination, cancellation acknowledgement, lease expiry, GC or a retention
horizon **does not prove physical drain or release physical capacity**. No
logical retention policy overrides that accounting or authorizes a replacement
execution while the original may still be active.

## S3. Proposed adoption profile, representation and compatibility

Propose an explicit immutable adoption/persistence profile identity and version
recorded for each **new opt-in job**. It is distinct from `obligations@2.4`, the
observation contract, the Toolbox operational profile, a DB schema version and
an application release. The concrete name/version and compatibility range remain
open. Restarts, changed configuration or a flag toggle cannot upgrade, downgrade
or erase the recorded profile. No backfill from checkpoints or successful HTTP.

**Candidate minimum logical representation (concepts, not columns):**

- original profile/representation/contract/validator identities and versions;
- authorized scope and semantic unit/equivalence evidence, opaque identity and
  target/effect/input/context binding;
- original task/call/operation/command/authority correlation and actual outcome
  evidence: contract-bound logical values/metadata and available references,
  digests/provenance, not copied binary bytes or the whole result payload;
- committed decision, authorized logical effect, expected/committed revision and
  durable progress needed to reconstruct that same effect;
- retained authorization/plan/step context, applicable comparison and eligibility
  disposition, and dependency/retention facts needed for supported recovery.

Current logical state/revisions may advance through authorized transitions;
committed decisions and effect/progress facts stay immutable throughout their
bounded retention. Stable identity bindings cannot be reassigned by mutable
plans. Referenced immutable artifacts retain their owner and availability limits.
Represent only the selected logical aggregate, not the entire manifest or every
operational result. File checkpoints are compatible projections, not another
commitment authority. Logical state may describe an uncertain *observation of a
transaction* without inventing partially committed SQL rows. The exact minimal
witness for each supported action remains a decision.

Readers/adapters must preserve historical values/hashes and source identities,
per #908, validate the recorded profile before use, and refuse unsupported or
ambiguous data before writing. A read projection is not a migration or new
commitment. Any migration needs separately approved losslessness, rollback and
retention evidence; a deployment flag is not an adapter. The domain port needs
conditional aggregate commitment/lookup semantics independent of SQLite; this
text adds no API or second persistence abstraction.

### Proposed rollback matrix (requirements, not implemented support)

| Recorded job/store | Target reader/binary | Proposed admissibility |
| --- | --- | --- |
| Legacy job, unchanged compatible storage | Qualified legacy or new legacy-aware reader | Preserve historical identity and existing F8/F9 behavior; no invented commitment. |
| Pilot job, same profile/representation | Qualified compatible pilot reader | Resume only with the retained dependencies and conditional/replay semantics above. |
| Pilot job, explicitly supported older representation reader | Qualified adapter path | Allowed only after round-trip/losslessness and write/rollback behavior are demonstrated; otherwise refuse/suspend. |
| Pilot job, legacy/unknown binary | Reader unable to understand commitments | Do not route it for resume or writes; flag-off is insufficient. Deployment compatibility must prevent unsafe access. |
| Legacy job requested as pilot | Any reader | No automatic upgrade/backfill; any future migration is a separate decision. |
| Mixed job profiles in one `history.db` | Older binary or schema rollback | Requires whole-store read/write compatibility qualification, not just job routing; otherwise stop incompatible access. |
| Profile disabled for future jobs | Compatible reader for existing pilot jobs | Keep existing recorded jobs recoverable or explicitly suspended; do not reinterpret them as legacy. |

**Open choices S3:** profile identity/version, minimum representation, supported
historical window, read-only versus read/write adapters, whole-store/schema
compatibility, and the exact rollback matrix. No combination is certified here.

## S4. Proposed restore domain and older-snapshot rule

Candidate initial support is limited to a qualified, WAL-consistent acquisition
and restore of the Core aggregate at a declared recovery point, compatible with
its recorded profile and retained dependencies, in the single-host pilot.
Acquisition under concurrent writes, reconstruction consistency, operational
binding, artifact availability and binary/schema/profile compatibility are
**separate proofs**. Copying `history.db` without required WAL commits is not a
qualified snapshot. Separate Core and Toolbox stores need compatible evidence
for the actions resumed; there is no cross-store atomic snapshot claim.

An older internally consistent snapshot proves only its declared recovery point.
It **does not prove absence of later logical commitments**, later external
publications or still-active executions. A proposed restore assessment must fence
normal writes/resume and inventory possible post-snapshot work. Replay known in
the snapshot can be considered only within approved scope after reconciliation;
missing units cannot be treated as uncommitted because the snapshot lacks them.
If absence of later commitments cannot be established, refuse/suspend affected
work rather than replay or resubmit. Do not expose divergent restored stores as
the same active authority. A fresh authority or UUID does not erase ambiguity.

**Open choices S4:** which recovery points are supported, how admission/writes
are quiesced or fenced during assessment, and the evidence that reconciles
post-snapshot activity without another journal or infrastructure. If the existing
retained sources cannot supply it, older-snapshot resume remains unsupported.
Host/disk loss, power-loss durability, cross-host failover, disaster recovery,
RPO/RTO and arbitrary time travel are **not promised**. They require separately
authorized and measured qualification; SQLite/WAL/FULL alone is insufficient.

## S5. Proposed artifact boundary and availability evidence

Bytes remain in their owner artifact store; the logical aggregate retains only
logical data and necessary metadata/bindings (such as owner/reference, media type,
size, digest and provenance when actually available). A digest identifies expected
content; a reference names it. Neither proves that bytes exist, can be retrieved
under current authorization, are unexpired or are durable in the tested failure
domain. Do not infer an outcome from cache/artifact presence or make a copied
artifact a competing result authority.

New application/reconstruction that needs bytes must verify retrieval,
authorization, integrity and contract suitability at its supported boundary.
Unavailable bytes cause the approved explicit refusal/suspension; no local
recomputation, provider resend or claimed effect from metadata alone. An authorized
historical replay that needs only retained logical evidence need not republish
or refetch artifacts, subject to the approved minimum replay contract. External
artifact publication/email remains outside the SQL transaction and retains its
own lifecycle, idempotency, cancellation and retention guarantees (ADR-0035).

**Open choices S5:** which effects need bytes versus logical values at each
action, the minimal retained metadata/availability witness, artifact-retention
coordination, and external publication reconciliation. No BLOB layout, full
reference-only workflow or atomic SQL-plus-artifact guarantee is selected.

## 2. Independent oracles and required evidence

The [private PL-02 corpus](core640-pl02-oracles.md) and
[correlated-observation contract](correlated-observation-contract.md) are inputs,
not proof of a production protocol. Extend the specification with versioned
fixtures only after the semantic choices are approved; consumption aliases stay
opaque scenario labels. Existing observation readers and #639 delivery preserve
original binding but supply no logical commitment authority.

| Oracle family | Required independent distinction/evidence |
| --- | --- |
| O1 — Equivalence and anti-bypass | Same unit under changed UUID/task/call/operation/plan/grouping versus genuinely distinct authorized lineage/target/context; conflicting outcomes cannot evade the guard. |
| O2 — Replay/conflict/concurrency | Authorized late replay after revision advance; same-ID collision; different-ID simultaneous same-unit deliveries; distinct fan-out and overlapping groups. Observe real overlap and one authorized semantic application, without duplicated effect/progress/goal/budget/publication/dependent-release increments; predefine the expected deltas, including zero where inapplicable. |
| O3 — Conditional transaction and failure | Fail before/during/after commit, lose acknowledgement, replace plan/checkpoint, restart in a fresh process; independently observe all-or-none decision/effect/progress, expected-revision races, stable correlation and blocked dependents during uncertainty. |
| O4 — Retention/GC | Each dependency expires first; concurrent GC/resume/late delivery; safe retirement versus unknown; bounded admission/storage; no new UUID/POST, resurrection, false absence or DO-03 capacity release from logical cleanup. |
| O5 — Profile/rollback | Real historical fixtures, unchanged values/hashes, mixed-store readers, unknown version, flag changes and every supported read/write adapter transition; reject unsupported combinations before mutation. |
| O6 — Restore | Concurrent-write/WAL acquisition preserving retained commits; compatible and missing dependencies; snapshot older than a known later commitment; divergent authority refusal; never infer noncommitment from snapshot absence. |
| O7 — Artifacts | Available reference with matching bytes; missing/expired/unauthorized/corrupt bytes despite reference/digest; metadata-only replay versus byte-dependent new effect; external-publication failure outside SQL. |

Record exact Core/SDK/Toolbox SHAs, profiles/contracts/validators, backend/domain
and description hashes, manifest/plan bindings, actual outcomes and original
operation/authority, target/context, PIDs, transaction/failpoint boundaries,
retention/restore recovery points, authorization and artifact availability.
Counters and effect witnesses must come from independently inspected state,
not the same success flag or helper that produces the decision. Distinguish
HTTP attempts, provider executions, redeliveries, logical applications and plan
creation. `operation.finished`, HTTP 200 and synthetic fixture success do not
prove a committed logical effect or G07/G08. Physical drain has its own oracle.

## 3. Acceptance and decisions still open

**Acceptance of this specification:** maintainers explicitly dispose of S1–S5
(options, rejected alternatives and unresolved items), document consistency with
ADR-0041's ratified direction/limited ADR-0020 scope, and obtain Core/application,
SDK, Toolbox and storage owner consultation plus independent architectural
assessment. D1–D7/A01–A05 ratification is recorded above, not an open semantic
choice. Every chosen rule must have positive, negative, concurrency and
expiry/restore examples; EN/PT
must agree. No unresolved choice becomes a default through this document.

**Before any affected implementation authorization:** maintainers must approve
the semantic equivalence predicate and fan-out granularity; dependency horizons
and post-expiry disposition; profile/representation/reader/rollback matrix;
restore domain; and artifact evidence. The already ratified A01–A05 do not
resolve these prerequisites or grant implementation authorization. No unresolved
semantic choice is an implicit implementation default.

**Subsequent implementation acceptance:** qualify O1–O7 against the real
transaction/adapter and retained historical fixtures, preserving domain ports and
independent databases. Bound
contention, transaction size, uncertainty resolution, admission and storage with
measured justified limits. Approve the representative provider/corpus and the
complementary consequence-driven replan case separately. Private fixtures and
this docs-only PR cannot satisfy those requirements.

**Still open:** all concrete S1–S5 choices above, numerical bounds, key/record/API
encoding, migration strategy, supported binary/schema/version combinations,
backup tooling and implementation, and the final #640/#735 qualification matrix.
No PL-02 implementation, activation, merge, deployment or gate declaration is
authorized by this specification.
