# AEP-0003 — Core closed-loop planning and logical commitment

[Brazilian Portuguese](AEP-0003-closed-loop-planning.pt-br.md)

- **Identifier** AEP-0003, Reserved — maintainer decision, 2026-12-06; canonical address in the [reserved index]
- **Canonical repository and path** `A11yDevs/acessilia:docs/aep/AEP-0003-closed-loop-planning.md`
- **Tracking issue** [Core #640]
- **Target release** Core 0.3.0
- **Owner and affected domains** #640 owns Core logical planning/consumption; the application owns persistence adapters, #632 the observation contract, #639 correlation/delivery and Toolbox #322 operational authority. Architectural planning owner: Marcelo Akira; communicate Applications effects to Jonatha and Observability/Evaluation effects to Eduardo under [human governance until 1.0.0 (#1077)]. Each area decides autonomously without internal/collective approval; backup contacts are referential. Preserve independent reviews, risk-proportionate assessment, existing technical gates and human merge.
- **Decision record location** [Core AEP index](https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md) and #640 will link any future human baseline decision in the documentation PR. This AEP has no accepted baseline.
- **Evidence cutoff and sources** Product baseline Core `0a0643c534fb8d68dde6cccb44818c85e1e216b4`; integrated [PR #1101] documentary base at `e586799acbe96033e1ecb1cf2ceee773491bbe21`, preserving the #1099 merge, domain autonomy and reserved IDs; recoverable [S735] / [S640] sources at `03a472278222bb28ca5d8ea9b4333d460fb43d27`. [AEP-0001 R1 ratification] is recorded; [R1 integration/equivalence] is verified and establishes the official planning baseline, with RV-01 resolved. This AEP remains Proposed, with no inferred own acceptance.
- **Decision update, 2026-12-23** S1–S5 were ratified on 2026-12-14, and PL-02 implementation was authorized on 2026-12-23 for new opt-in jobs, off by default ([specification status][Specification #1097], [#1237](https://github.com/A11yDevs/acessilia/pull/1237)). The maintainer chose `pp-formulanet` as the pilot provider after the comparison required by [D5, 2026-12-14](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7710243519) ([#1245](https://github.com/A11yDevs/acessilia/pull/1245)). This AEP remains Proposed, revision R1 Draft: none of these decisions accepts it.

## 1. Objective, constraints and scope

Qualify #640's contribution to G08 under static `obligations@2.4`, using **PL-01–PL-07 in [S640], tracked in [Core #640]** as the delivery and own-acceptance source. This AEP is Proposed, revision R1 Draft; it references those criteria without duplicating their specification. [Core #735] and [AEP-0002] retain integrated qualification and global acceptance. [Core #639] / [AEP-0001] and [Toolbox #322] retain separate client and operational acceptance.

The former Toolbox #255 was closed on 2026-12-12; its remaining G07 integration work is tracked in [Toolbox #322].

Preserve `PlanningEngine`, bootstrap knowledge acquisition, [ADR-0036] selective formula invalidation, [ADR-0026] canonical export, job goals apart from a selected plan, and F8/F9 conservative recovery. F8 local wait expiry is non-terminal and grants no new execution. Causal planning stays experimental; dynamic composition, bootstrap elimination, provider competition, hierarchical planning, full reference-only control and systematic optimization remain later work.

The [Core Constitution], amended [Toolbox Constitution], applicable accepted ADRs and published contracts govern. Apply the reconciled dispositions in [Core #1068]. Where older #640 planning text leaves technology/protocol open, [ADR-0041]'s accepted pilot direction and the ratified S1–S5 constrain the choice; semantics they leave open still require a human decision.

| Architectural source | Status and applicability |
| --- | --- |
| [ADR-0041], D1–D7 and C01–C18 | Accepted direction, ratified 2026-12-06; only mapped ADR-0020 pilot scopes are superseded. Decision/effect/progress for the selected aggregate belong in one application-owned SQLite transaction in existing Core `history.db`. The operational journal remains the sole Core correlation authority. Implementation conditions remain open. |
| ADR-0041 A01–A03 → [Toolbox Constitution] | Explicitly ratified; source amendments incorporated through [Toolbox #260] (merged). Stateless executor substitution and separate operational versus logical authority remain required. |
| ADR-0041 A04–A05 → [ADR-0006 v2] | Explicitly ratified; source addenda incorporated through [Core #1098] (merged). Preserve original authority on recovery and the bounded pilot exception. |
| [Specification #1097], S1–S5 | **Ratified by the maintainer on 2026-12-14** (semantic uniqueness, bounded retention, adoption/representation/compatibility, restore and artifacts); each section links its [#1068](https://github.com/A11yDevs/acessilia/issues/1068) comment. PL-02 implementation authorized on 2026-12-23 ([#1237](https://github.com/A11yDevs/acessilia/pull/1237)): new opt-in jobs, off by default, after the existing code is aligned with S1–S5. O1–O7 qualification is pending. |

Core and Toolbox use independent pilot SQLite databases and authorities. Single-host qualifies each component's own persistence boundary; co-location or shared databases/volumes are not required. No transaction spans operational storage, files, artifacts, providers or external publication. No second journal/service, distributed exactly-once guarantee or multi-host HA is introduced. Normative ratification, semantic choice, implementation authorization and qualification are separate cuts.

## 2. PL-01–PL-07 deliverables and dependencies

The detailed positive/negative cases are frozen in [S640]; tracking remains in [Core #640]. The following matrix identifies the handoffs and evidence needed for its G08 contribution, not a completion checklist.

| Delivery / owner | Scope and required evidence | Prerequisite deliverable |
| --- | --- | --- |
| PL-01 — #640 plan validity/continuation | Complete document/problem/domain/plan/context binding, selective invalidation, valid independent continuation and resume on the supported backend matrix. | #632 `PlanningEngine` regressions; [#1089] fixtures; #908 adapters when the path needs them. |
| PL-02 — #640 logical consumption; application persistence | Authorized semantic unit and immutable bindings; committed replay before new-context checks; conflict preservation; conditional atomic decision/effect/progress, concurrency, partial progress and real persistence-cut recovery. | S1–S5 ratified (2026-12-14) and implementation authorized (2026-12-23); code aligned with them ([#1238](https://github.com/A11yDevs/acessilia/pull/1238)) and joined to the opt-in flow ([#1241](https://github.com/A11yDevs/acessilia/pull/1241)); a job enrolled in the pilot requires `obligations@2.4` until it ends; [#1091] contract, [#1092] correlation/read surface and [#1093] independent oracles. |
| PL-03 — Core journal owner / #639; #640 recovery consumer | Recoverable original operation/work/authority binding before submission; unknown differs from proven absence; same-identity recovery or suspension without a parallel journal. | SDK-01 in #639, qualified journal fixes/regressions and stable call/target handoff. Preserve existing F9 suspension. |
| PL-04 — #640 failure/termination | Cause-aware eligibility, cancellation distinct from unavailability, fresh catalogue where required, finite persistent failure/discovery budgets, bounded valid replan or explicit termination. | #632/#639/Toolbox typed outcomes; [Core #1003] cancellation and [Core #940] catalogue deliverables applicable to the selected path; approved limits/outcomes. |
| PL-05 — #640 bootstrap/exceptions; #804 migration | Initial knowledge acquisition remains bootstrap, restricted to the closed list in [AEP-0002], section 1; preserve ADR-0036, export order, pending job goals and unsuccessful/unvalidated human-review escalation under valid plan authorization. | #804 remote computation/retirement evidence; existing bootstrap, formula and export regressions. |
| PL-06 — #640 logical scenario; #735 integration | For the approved consequence case, prove accepted observation → persisted effect/progress → changed symbolic state → newly generated valid plan, preserving the accepted effect; independent fixtures qualify the logical boundary and supply its trace to the real #735 run. No-alternative termination is an additional case, not a substitute for the new plan. | Capability `math.recognize@2`, provider `pp-formulanet` ([#1245](https://github.com/A11yDevs/acessilia/pull/1245)) and complementary Stale Observation case ([decision](https://github.com/A11yDevs/acessilia/issues/640#issuecomment-7664369461)), all approved; output semantics still to approve. The real run additionally needs compatible published #639/Toolbox deliverables and belongs only in #735. |
| PL-07 — #640 reproducible evidence | Identified corpus/configuration, declared backends/contracts/catalogue modes, independent oracles, predefined tolerances, intentional differences and viability limits. | Executor-owned regression evidence and applicable #370 minimum measurements; broader research remains outside acceptance. |

Dependencies are contracts, decisions, adapters, fixtures and exercised revisions. Formal closure of #639, #322 or #908, integrated qualification and release publication are not prerequisites for #640's own acceptance. Independent fixture-based work can proceed within its authorization; the PL-02 implementation follows the ratified S1–S5 and cannot infer what they leave open.

## 3. Evidence references and limits

| Reference | Available contribution at the cutoff | Evidence still required |
| --- | --- | --- |
| [#1089] (merged) | Synthetic v1 plan/manifest and journal-failure fixtures, baseline binding/continuation/cancellation regressions. | Complete in-flight revalidation, actual logical consumption and persistent closed-loop behavior on the declared matrix. |
| [#1091] (merged), [observation contract] | Versioned correlated envelopes/readers and replay/conflict/current-binding comparisons. | Authorization and real commitment; a validated envelope is not an accepted effect. |
| [#1092] (merged) | Stable call/target correlation, read-only journal lookup and correlated result delivery; retained HTTP-double evidence. | Authorized production caller wiring and real compatible Toolbox/provider integration; delivery does not commit logical state. |
| [#1093] (merged), [PL-02 oracles] | Private synthetic expectations and independent oracle helpers for replay/conflict/concurrency and decision/effect/progress cuts. | Real transaction/overlap/failure witnesses, independent effect/progress inspection and fresh-process recovery against an authorized adapter. |
| [Specification #1097] (merged document) | S1–S5 semantic decisions, ratified on 2026-12-14 under the ADR-0041 direction. | O1–O7 qualification against the real transaction and adapter; ratification is not evidence of behavior. |
| [#1238](https://github.com/A11yDevs/acessilia/pull/1238), [#1241](https://github.com/A11yDevs/acessilia/pull/1241) (merged) | S1–S5 in code, joined to the real opt-in flow, with process-failure tests against a simulated Toolbox. | O1–O7 qualification, S4 restore included, and the run against a real Toolbox and provider. |

**None of these artifacts demonstrates the integrated #735 run, and the tests of #1241 do not replace the O1–O7 qualification.** Preserve fixture provenance and versioning; do not reinterpret synthetic snapshots, checkpoint restoration, a returned success or a self-reported `committed` flag as independent commitment evidence. The detailed expectations stay with their owners above.

## 4. Own acceptance, integration and transition

#640's own acceptance requires PL-01–PL-07's applicable logical tests, real persistence-boundary evidence, approved profile/backend matrix, documented exceptions, regression/differential results and explicit gaps. Supply this package as the #640 contribution to G08. #639 separately proves client/lifecycle interoperability; Toolbox #322 separately proves operational ownership and recovery.

Link that package to the **single shared G07/G08 evidence record in [Core #735]**, also referenced by [AEP-0002]. No second run register is created here. #735 requires actual compatible Core/SDK/Toolbox/provider/contracts/storage, an actual selected remote call, operational recovery, logical commitment and the approved consequence-driven new-plan case; explicit bounded termination is additionally exercised where no valid alternative remains. A pre-recognition discovery plan or releasing an existing planned step alone does not prove a new plan derived from durable acceptance. The shared package may contain multiple scenarios/artifacts, each identifying the compatible frozen combination actually exercised; do not combine incompatible revisions to claim the integrated chain. The PL-06 case requires accepted observation → changed symbolic state → newly generated plan; bounded termination in another case does not substitute for it. An accepted effect generates a new plan while a selected goal stays open and budget remains. When no goal remains, the job completes: there is nothing left to plan. Qualification therefore uses a document in which a goal stays open after the accepted effect. The complementary Stale Observation case proves the opposite: the observation is rejected, logical state does not change and no new plan is generated. Neither case replaces the other.

Adopt only the explicitly versioned opt-in persistence profile for new jobs under ADR-0041. Keep historical jobs/checkpoints under their recorded contracts; no backfill of inferred commitments, implicit opt-in or flag-based downgrade. Retention, WAL-consistent backup, coherent restore, artifact availability and supported rollback must follow the ratified S1–S5 decisions and their qualification; missing/ambiguous state suspends rather than resurrecting work. The pilot window is the 7 days ratified in S2; this AEP selects no other numerical window, key encoding, schema or adapter.

ID allocation and autonomous #1077 responsibility are already recorded in the [reconciled R1 process](https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md). AEP revision decisions belong to the domain maintainer without internal/collective approval; backup contacts are referential. Reassess governance while preparing 1.0.0. AEP acceptance and the pilot exercise are not release gates. [AEP-0001 R1 ratification] and verified [R1 integration/equivalence] resolve RV-01: R1 is the official planning baseline after the actual #1099 merge and comparison with the ratified bytes; #639 retains its deliverables and own acceptance. This does not accept this AEP or authorize implementation, deployment, activation or homologation; R2, S1–S5, PL-02 and #735 remain separate. The essential [S735]/[S640] sources are now frozen, with recovery and extraction boundaries described in [AEP-0002]; later changes require explicit reconciliation without silent replacement. PL-02 implementation was authorized on 2026-12-23, within the limits in the table of section 1. Its qualification under ADR-0041 / S1–S5 and any activation remain pending and need their own evidence and decisions; none of this promotes this Draft. `observe` and durable-off remain unchanged. This document claims no homologation, gate completion, merge permission, deployment or activation.

[Core #640]: https://github.com/A11yDevs/acessilia/issues/640
[Core #735]: https://github.com/A11yDevs/acessilia/issues/735
[Core #639]: https://github.com/A11yDevs/acessilia/issues/639
[Core #1068]: https://github.com/A11yDevs/acessilia/issues/1068
[Core #1077]: https://github.com/A11yDevs/acessilia/issues/1077
[Core #1003]: https://github.com/A11yDevs/acessilia/issues/1003
[Core #940]: https://github.com/A11yDevs/acessilia/issues/940
[Toolbox #322]: https://github.com/A11yDevs/acessilia-toolbox/issues/322
[Toolbox #260]: https://github.com/A11yDevs/acessilia-toolbox/pull/260
[Core #1098]: https://github.com/A11yDevs/acessilia/pull/1098
[#1089]: https://github.com/A11yDevs/acessilia/pull/1089
[#1091]: https://github.com/A11yDevs/acessilia/pull/1091
[#1092]: https://github.com/A11yDevs/acessilia/pull/1092
[#1093]: https://github.com/A11yDevs/acessilia/pull/1093
[Specification #1097]: ../architecture/core640-semantic-spec.md
[observation contract]: ../architecture/correlated-observation-contract.md
[PL-02 oracles]: ../architecture/core640-pl02-oracles.md
[AEP-0001]: https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/AEP-0001-client-sdk.md
[AEP-0002]: AEP-0002-030-integration.md
[Core Constitution]: ../constitution.md
[Toolbox Constitution]: https://github.com/A11yDevs/acessilia-toolbox/blob/e8eadeeb64bdfb557c113e6249e4c743a8a3e652/docs/constitution.md
[ADR-0006 v2]: ../adr/0006-availability-and-failover.md#v2--ratified-pilot-addenda-2026-12-06
[ADR-0026]: ../adr/0026-strict-canonical-export-gate.md
[ADR-0036]: ../adr/0036-formula-conversion-invalidation.md
[ADR-0041]: ../adr/0041-pilot-logical-commitment.md

[PR #1099]: https://github.com/A11yDevs/acessilia/pull/1099
[human governance until 1.0.0 (#1077)]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md#human-governance-until-100-1077
[reconciled R1 index/process]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md
[S735]: https://github.com/A11yDevs/acessilia/blob/03a472278222bb28ca5d8ea9b4333d460fb43d27/docs/aep/history/core-735-source.json
[S640]: https://github.com/A11yDevs/acessilia/blob/03a472278222bb28ca5d8ea9b4333d460fb43d27/docs/aep/history/core-640-source.json
[reserved index]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md#initial-pilot-index
[AEP-0001 R1 ratification]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/history/aep-0001-r1-decision.md
[R1 integration/equivalence]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/history/increment-1-r1-proposal.md#integrated-r1-planning-baseline--1099
[PR #1101]: https://github.com/A11yDevs/acessilia/pull/1101
