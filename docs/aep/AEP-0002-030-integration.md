# AEP-0002 — Core 0.3.0 integration

[Brazilian Portuguese](AEP-0002-030-integration.pt-br.md)

- **Identifier** AEP-0002, Reserved — maintainer decision, 2026-12-06; canonical address in the [reserved index]
- **Canonical repository and path** `A11yDevs/acessilia:docs/aep/AEP-0002-030-integration.md`
- **Tracking issue** [Core #735]
- **Target release** Core 0.3.0
- **Owner and affected domains** #735 coordinates Core, SDK, Toolbox, Docstruct and provider evidence. Executor owners are identified below. Architectural planning owner: Marcelo Akira; communicate Applications effects to Jonatha and Observability/Evaluation effects to Eduardo under [human governance until 1.0.0 (#1077)]. Each area decides autonomously without internal/collective approval; backup contacts are referential. Preserve independent reviews, risk-proportionate assessment, existing technical gates and human merge.
- **Decision record location** [Core AEP index](https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md) and #735 will link any future human baseline decision in the documentation PR. This AEP has no accepted baseline.
- **Evidence cutoff and sources** Product baseline Core `0a0643c534fb8d68dde6cccb44818c85e1e216b4`; integrated [PR #1101] documentary base at `e586799acbe96033e1ecb1cf2ceee773491bbe21`, preserving the #1099 merge, domain autonomy and reserved IDs; recoverable [S735] / [S640] sources at `03a472278222bb28ca5d8ea9b4333d460fb43d27`. [AEP-0001 R1 ratification] is recorded; [R1 integration/equivalence] is verified and establishes the official planning baseline, with RV-01 resolved. This AEP remains Proposed, with no inferred own acceptance.
- **Decision update, 2026-12-23** S1–S5 were ratified on 2026-12-14, and PL-02 implementation was authorized on 2026-12-23 for new opt-in jobs, off by default ([specification status][#1097 specification], [#1237](https://github.com/A11yDevs/acessilia/pull/1237)). The maintainer chose `pp-formulanet` as the pilot provider after the comparison required by [D5, 2026-12-14](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7710243519) ([#1245](https://github.com/A11yDevs/acessilia/pull/1245)). This AEP remains Proposed, revision R1 Draft: none of these decisions accepts it.

## 1. Objective and scope

Coordinate the 0.3.0 deliverables and their integration cuts using [S735]'s G01–G10, tracked in [Core #735]. This AEP is Proposed, revision R1 Draft. #735 retains progress, the gate evidence index, unresolved conditions and the maintainer's global acceptance decision. Executor plans retain their own deliverables and acceptance; this document references them without replacing their checklists or creating another evidence register.

Preserve Core ownership of workflow, valid planning, logical state and result acceptance; Toolbox ownership of operational document computation and outcome; and independent Docstruct. REST is primary. The supported planning baseline is `obligations@2.4`, with bootstrap and [ADR-0036] preserved. Qualify one representative durable asynchronous slice under the revised DN-06 in [Core #1068]. `math.recognize@2` through `formula-recognizer`, served by `pp-formulanet`, is the pilot capability and provider. The maintainer chose it after the comparison required by [D5, 2026-12-14](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7710243519), recorded in [#1245](https://github.com/A11yDevs/acessilia/pull/1245): one born-digital document with 16 formulas, no scanned page. [Toolbox #339](https://github.com/A11yDevs/acessilia-toolbox/pull/339) binds the provider to `@2`; `rapid-latex-ocr` stays selectable and `docling-math` refuses `@2`. Compatible versions still require a human decision. The complementary case is Stale Observation ([decision of 2026-12-13](https://github.com/A11yDevs/acessilia/issues/640#issuecomment-7664369461)).

Dynamic fragment composition, causal-profile promotion, bootstrap elimination, full reference-only control, provider competition, hierarchical planning and systematic optimization remain outside this acceptance. Synchronous/asynchronous delivery does not determine PDDL participation.

### Preparation before the first plan

The [Core Constitution], contract 4.7, forbids execution without a valid plan. Obtaining the facts from which the planning problem is formulated comes before that scope. The maintainer chose a fixed preparation with a closed list on 2026-12-23:

- Before the first plan the Core only obtains or represents the original content. Recognizing, describing, correcting or judging content requires a plan.
- The list has seven capabilities: `media.inspect`; `document.structure.extract` without provider options; `document.fusion.candidate`; `document.structure.arrange`; `document.structure.repair` with `dry_run` only; `document.text.repair_unicode` in `detect` mode only; and `document.visual.context` with `analyze_ownership` only. `acessilia_core.planning.preparation` declares it, with contract version 1 of each and the four repairs that may be detected, and a guard test enforces it ([#1251](https://github.com/A11yDevs/acessilia/pull/1251)). The guard sees what the Core requests, not the options that the Toolbox's own configuration gives an extraction provider; that part is tracked in [#1262](https://github.com/A11yDevs/acessilia/issues/1262) and [Toolbox #352](https://github.com/A11yDevs/acessilia-toolbox/issues/352).
- All computation of these steps belongs to the Toolbox (G02/G03). The Core keeps the order of the steps, the validation of the answers and the derivation of observations and obligations.
- Adding a capability, a mode or an option to the list is an architecture decision with a material revision of this AEP.

Eliminating the bootstrap stays in 0.4.0 ([#816](https://github.com/A11yDevs/acessilia/issues/816)).

## 2. Authority and integration dependencies

The [Core Constitution], [Toolbox Constitution], applicable accepted ADRs and owner-published contracts govern. [Core #1068] owns normative reconciliation and requirement-to-verification ownership; its completion does not demonstrate product conformity. [ADR-0041] records the ratified D1–D7/A01–A05 pilot direction with implementation conditions still open. The transversal [ADR-0044] is Accepted for the single-host pilot only. Refer normative conflicts to #1068; this AEP changes no normative status.

| Deliverable | Owner / executor plan | Required dependency and handoff evidence |
| --- | --- | --- |
| Published REST and observation boundary | [Core #632], Toolbox contract owners | Versioned owner-published contracts, validators and interoperability fixtures before consumer binding; distinguish contract validation from logical acceptance. |
| Independent client and durable operational lifecycle | [Core #639] / [AEP-0001]; [Toolbox #322] | Recoverable original operation/authority correlation, compatible published Toolbox revision, independent runtime and lifecycle evidence. Each plan applies its own acceptance. |
| Logical observation consumption and closed loop | [Core #640] / [AEP-0003] | Agreed #632/#639 fixtures, authorized commitment semantics and adapter, persistent decision/effect/progress and bounded planning evidence. No dependency on formal #639 closure. |
| Migrated consumers and retired operational paths | [Core #804], [Core #758], [Core #643] | Published capabilities, inventory and differential/negative tests across reachable paths, including cancellation, recovery and export. Reuse [Core #1003] for typed cancellation. |
| Logical contract and historical compatibility | [Core #908] | Distinct versioned identity, explicit adapters, real checkpoint/plan-binding fixtures and documented exit from the ADR-0031 exception where applicable. |
| Minimum reproducible viability evidence | [Core #370] (milestone proposal pending) | Identified corpus, configuration, versions and agreed measurements/limits; no broader optimization prerequisite. |
| Frozen integration candidate | [Core #735] | Compatible exercised revisions of the above deliverables, linked evidence and declared transition/rollback. Issue closure and release publication are separate cuts. |

The former Toolbox #255 was closed on 2026-12-12; its remaining G07 integration work is tracked in [Toolbox #322], which covers only G07. G05 remains under the Toolbox runtime owner's authority.

## 3. G01–G10 matrix and evidence index

The full criteria and mandatory fault scenarios are frozen in [S735]; tracking and integrated evidence remain in [Core #735]. The table routes evidence to that issue's **single gate evidence index**; it does not report any gate as passed. Each indexed entry must identify the requirement, accountable owner, exact exercised revisions, environment/configuration, observable result, immutable artifact link and remaining conditions.

| Gate | Evidence owner(s) | Integration cut / index destination |
| --- | --- | --- |
| G01 — Governance | #1068; affected normative owners | Approved dispositions actually incorporated in both repositories, exceptions with scope/owner/exit and verification mapping → #735 G01. |
| G02 — Operational migration | #804, #643; capability owners | All supported reachable operational paths execute remotely or are demonstrably retired; negative failure/cancellation/fallback evidence → #735 G02. |
| G03 — Docstruct boundary | #758, #804, #639; Docstruct owner | Symbol-by-purpose inventory, direct/indirect guards and G02 behavior; justified vocabulary/contract uses and library independence → #735 G03. |
| G04 — Client SDK | #639 | Isolated installed client, no operational compositions, supported aliases/bindings/typed errors and recovery → #735 G04. |
| G05 — Runtime independence | Toolbox runtime owner; Docstruct owner | Runtime installation/tests without Core/client SDK, directional guards and compatible Docstruct pin → #735 G05. |
| G06 — Contracts | #632, #639, #908; Toolbox contract owners | One authoritative source per contract, published versions/validators, lifecycle interoperability and historical adapter evidence → #735 G06. |
| G07 — Durable execution | Toolbox #322, #639 | Actual durable lifecycle, recovery, cancellation, bounded physical concurrency and correlated delivery → the **one shared G07/G08 record in #735**. |
| G08 — Closed-loop planning | #640 | `obligations@2.4`, bootstrap/ADR-0036, valid binding, durable idempotent effects and bounded replanning/termination → that **same G07/G08 record**. |
| G09 — Quality | #804, #643, #639, #640; export owner | Independent differential evidence for content, structure, accessibility, identity, provenance, errors/checkpoints and the [ADR-0026] export order → #735 G09. |
| G10 — Integrated qualification | #735; participating owners | Frozen Core/SDK/Toolbox/Docstruct/provider/contracts, actual cross-repository run, pending-operation/historical recovery, viability limits and supported transition/rollback → #735 G10. |

The shared G07/G08 record is **required and not established by this Draft**. #735 owns its location and identity; both gate entries and all executor contributions must link the same record. Keep raw operational outcome/recovery evidence separate from Core observation decision, effect/progress, checkpoint and resulting plan within that record. Follow #735's mandatory loss/restart/worker-failure, persistence-cut, duplicate/late/stale, cancellation/publication, saturation and consequence-driven replan cases. A discovery replan before recognition alone does not prove replanning caused by durable acceptance. Fixtures, an HTTP double, per-repository CI and merged documentation do not replace this run.

The single package may contain multiple scenarios and artifacts. Each cross-boundary guarantee must identify the compatible frozen combination actually exercised; do not stitch incompatible revisions into a purported complete chain. The approved PL-06 case must demonstrate **accepted observation → persisted effect/progress → changed symbolic state → newly generated valid plan**, preserving the accepted effect. Bounded termination in another scenario remains required where applicable and does not replace this new-plan demonstration. An accepted effect generates a new plan while a selected goal stays open and budget remains. When no goal remains, the job completes: there is nothing left to plan. Qualification therefore uses a document in which a goal stays open after the accepted effect. The complementary Stale Observation case proves the opposite: the observation is rejected, logical state does not change and no new plan is generated. Neither case replaces the other.

### Reconciliation with the frozen sources

[S735] and [S640] do not change. Where they differ from later decisions, this text prevails:

| Source | Reconciliation |
| --- | --- |
| They name `math.recognize@1` and Toolbox #255. | The pilot uses `math.recognize@2`; the remaining G07 work is in [Toolbox #322]. |
| G04 asks for an SDK without operational compositions. | Two milestones. For 0.3.0, the distributed SDK executes no local composition. The `formula` and `judge` names, already deprecated, leave in the next major version of the SDK. G04 in 0.3.0 is judged by the first milestone. |
| G06 lists the published operation errors. | [Toolbox #344](https://github.com/A11yDevs/acessilia-toolbox/pull/344) adds the terminal code `409 operation_interrupted_before_execution`: the interruption is proven to precede the provider's execution. It does not authorize automatic resubmission. The candidate package under `docs/adr/candidate/` is a frozen copy and does not list it. |
| The observation envelope is version `1.0.0`. | `math.recognize@2` uses `1.1.0` ([#1240](https://github.com/A11yDevs/acessilia/pull/1240)); `1.0.0` is unchanged. |
| G02/G09 preserve the delivered formats. | Known limit of 0.3.0: when the HTML request exceeds the Toolbox limit, the document is delivered without the HTML and with a warning (maintainer decision, 2026-12-24). Any other TXT or HTML failure still fails the job. |

## 4. Acceptance cuts, transition and remaining decisions

1. **Documentary revision:** the responsible domain maintainer records any decision on the exact bytes under the [index process](https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md); all three IDs are already Reserved. AEP acceptance and the pilot exercise are not release gates or prerequisites for independently authorized 0.3.0 work. The essential #735/#640 sources are frozen below; later changes require explicit reconciliation without silently replacing the snapshots.
2. **Executor acceptance:** each linked plan proves its own boundary against specific contracts, fixtures and compatible revisions. #639, #640 and Toolbox #322 do not require one another's formal closure or release publication.
3. **Integrated qualification:** #735 receives the compatible deliverables and the single shared G07/G08 record plus G01–G10 evidence, with explicit gaps and agreed limits.
4. **Global acceptance / enablement:** the authorized maintainer decides in #735; documentary acceptance, implementation authorization, default enablement and release remain separate decisions.

Preserve original operational authority and pending work during transition. Apply the profile-scoped compatibility, retention, restore and rollback limits in [ADR-0041] and the executor plans; drain, retain compatible recovery or refuse unsupported transitions. Do not infer absence or permission to resubmit from expiry, unavailable state or rollback. S1–S5 are ratified in the [#1097 specification]; their O1–O7 qualification is pending. Remaining decisions include output semantics, supported matrix, numerical bounds and rollout/rollback envelope. No homologation or gate completion is declared. `observe` and durable-off remain unchanged; this Draft itself authorizes no implementation, merge, deployment or activation; the PL-02 authorization of 2026-12-23 is a separate decision and does not cover activation.

## 5. Recoverable sources and documentary dependency

[S735] and [S640] are the only shared snapshots of these sources, reused by both AEPs. Each JSON preserves the exact body in `body_lines`, origin, retrieval, SHA-256/byte identities and character/byte/line extraction boundaries. Recover the body by joining `body_lines` with LF, without adding another newline. `reconciled_scope` contains the captured current criteria; `archived_previous_body` is historical; `post_history_references` resolves source references. The body digest differs from the JSON file digest. Live links continue to track progress without changing the pinned bytes.

The [reconciled R1 index/process] preserves autonomous governance and reserved IDs; [AEP-0001 R1 ratification] retains the original human decision, and [R1 integration/equivalence] records its effect after the actual [PR #1099] merge. Reassess governance while preparing 1.0.0. [AEP-0001 R1 ratification] accepts the immutable [AEP-0001] bytes at `0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7`; Integration at `975bc01089071d6cbac04c156852c3b864f0ac08` and equivalence of all 29,963 bytes are verified: R1 is the official planning baseline and RV-01 is resolved; #639 retains its deliverables and own acceptance. Ratification authorizes no implementation, deployment, activation or homologation and decides neither R2, S1–S5, PL-02 nor #735 integrated acceptance. The R1 AEP and governance model are not restated here; this branch preserves them, adding only the candidate index context to the reconciled README. Integration must retain that content and the R1/RV-01 record rather than restore earlier versions.

[Core #735]: https://github.com/A11yDevs/acessilia/issues/735
[Core #1068]: https://github.com/A11yDevs/acessilia/issues/1068
[Core #1077]: https://github.com/A11yDevs/acessilia/issues/1077
[Core #632]: https://github.com/A11yDevs/acessilia/issues/632
[Core #639]: https://github.com/A11yDevs/acessilia/issues/639
[Core #640]: https://github.com/A11yDevs/acessilia/issues/640
[Core #804]: https://github.com/A11yDevs/acessilia/issues/804
[Core #758]: https://github.com/A11yDevs/acessilia/issues/758
[Core #643]: https://github.com/A11yDevs/acessilia/issues/643
[Core #908]: https://github.com/A11yDevs/acessilia/issues/908
[Core #370]: https://github.com/A11yDevs/acessilia/issues/370
[Core #1003]: https://github.com/A11yDevs/acessilia/issues/1003
[Toolbox #322]: https://github.com/A11yDevs/acessilia-toolbox/issues/322
[AEP-0001]: https://github.com/A11yDevs/acessilia/blob/0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7/docs/aep/AEP-0001-client-sdk.md
[AEP-0003]: AEP-0003-closed-loop-planning.md
[Core Constitution]: ../constitution.md
[Toolbox Constitution]: https://github.com/A11yDevs/acessilia-toolbox/blob/e8eadeeb64bdfb557c113e6249e4c743a8a3e652/docs/constitution.md
[ADR-0026]: ../adr/0026-strict-canonical-export-gate.md
[ADR-0036]: ../adr/0036-formula-conversion-invalidation.md
[ADR-0041]: ../adr/0041-pilot-logical-commitment.md
[ADR-0044]: ../adr/0044-recoverable-identified-operations.md
[#1097 specification]: ../architecture/core640-semantic-spec.md

[PR #1099]: https://github.com/A11yDevs/acessilia/pull/1099
[human governance until 1.0.0 (#1077)]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md#human-governance-until-100-1077
[reconciled R1 index/process]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md
[S735]: https://github.com/A11yDevs/acessilia/blob/03a472278222bb28ca5d8ea9b4333d460fb43d27/docs/aep/history/core-735-source.json
[S640]: https://github.com/A11yDevs/acessilia/blob/03a472278222bb28ca5d8ea9b4333d460fb43d27/docs/aep/history/core-640-source.json
[reserved index]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/README.md#initial-pilot-index
[AEP-0001 R1 ratification]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/history/aep-0001-r1-decision.md
[R1 integration/equivalence]: https://github.com/A11yDevs/acessilia/blob/e586799acbe96033e1ecb1cf2ceee773491bbe21/docs/aep/history/increment-1-r1-proposal.md#integrated-r1-planning-baseline--1099
[PR #1101]: https://github.com/A11yDevs/acessilia/pull/1101
