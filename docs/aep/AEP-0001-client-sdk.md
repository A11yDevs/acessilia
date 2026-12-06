# AEP-0001 — Client SDK and durable Toolbox operation integration

- **Identifier** AEP-0001, reserved by maintainer decision on 2026-12-06; see the [Core index](README.md#initial-pilot-index)
- **Canonical repository and path** `A11yDevs/acessilia:docs/aep/AEP-0001-client-sdk.md`
- **Tracking issues** [Core #639]
- **Target release or horizon** Core 0.3.0
- **Owner and affected domains** Core #639 owns the distributed client and its integration. The affected technical areas include Core workflow and logical state, SDK contracts and consumers, and Toolbox runtime and operational contracts. Marcelo Akira owns the architectural planning decision under the [human governance model](README.md#human-governance-until-100-1077); Jonatha owns Applications and Eduardo owns Observability & Evaluation. Each decides autonomously in their area; communicate cross-domain effects and seek alignment when needed, without a collective approval gate. Backup contacts are organizational references, not formal delegates.
- **Decision record location** The [Core AEP index](README.md) or [Core #639] links to any future human decision comment in an authorized documentation PR. The reconciled #639 currently governs planning.
- **Evidence cutoff and source revisions** 2026-12-06T22:39:07Z, Core `0a0643c534fb8d68dde6cccb44818c85e1e216b4`; integration commits and exact exercised revisions are distinguished in the [increment 1 evidence record](history/increment-1-r1-proposal.md). The earlier review used Core `f5ee6c730158d0244be738ac91a797dc280e01b1` and Toolbox `9043b0b30f192339277468e410389829af01526c`
- **Source issue body** #639, edit recorded in GitHub body history at `2026-12-05T14:03:04Z`, 28,217 UTF-8 bytes, SHA-256 `b68fbaca8232512ca4e924701f377d9fa2b2f078bdd03c7e6633febcf6fb2395`. See AEP §8 for the candidate archive.

## 1. Objective and authority

Deliver a separately installable client SDK and integrate one representative durable Toolbox operation. Preserve supported synchronous and public client paths. Use REST as the primary transport. MCP HTTP remains a non-blocking evolution.

Use the published release scope and gates in [Core #735], DN dispositions in [Core #1068], DO dispositions in [Toolbox #255], and SDK-01 through SDK-06 in the reconciled [Core #639]. AEP §§3–8 restate those SDK obligations for documentary review. The [Core Constitution] and [Toolbox Constitution], applicable accepted ADRs and owner-published contracts govern. [Core #735] retains integrated release acceptance under G01–G10. Recording or accepting this plan authorizes neither dispatch, implementation nor default enablement. Publication and release retain their own approval processes. AEP adoption is not a 0.3.0 release gate; independently authorized work continues under #735 and its existing G01–G10, with documentation integration ordered #1099 then #1100.

Apply [ADR-0019] and [ADR-0020] for identifiers, cancellation and resumption, including the publication boundary amended by [ADR-0035] and the pilot-scoped reconciliation in [ADR-0041]. Apply [ADR-0006 v2] A04/A05 for independent persistence boundaries and recovery through the original operational authority. Their ratified direction does not establish implementation acceptance or qualify this SDK delivery. Apply [ADR-0032] for runtime placement and [ADR-0036] for selective invalidation. [ADR-0027] and [ADR-0028] remain proposed. Refer normative conflicts and required clarifications, including those involving [ADR-0017] and the SDK boundary, to #1068. Proposed architecture, existing behavior and unresolved changes are separate evidence.

## 2. Scope and ownership

| Owner | In scope |
| --- | --- |
| [Core #639] | Client distribution, dependencies, bindings, entry points and compatibility aliases. Submit, query authoritative status, retrieve results, request cancellation, classify typed errors, and deliver correlated results. Integrate with the Core-owned journal and demonstrate real HTTP interoperability with a compatible published Toolbox revision. |
| [Core #632] | Coordinate the public REST boundary, owner-published contracts and interoperable fixtures. |
| [Toolbox #255] | Publish operational contracts and own admission, operational authority, durability, persistence, workers, attempt ownership and fencing, resource accounting, cancellation, recovery, retention and terminal publication. |
| [Core #640] | Own plan validity, observation checks against operation, target and context, durable idempotent logical commitment, symbolic state and bounded replanning. |
| [Core #804] | Identify actual consumers and migrate or retire operational paths. Provide differential and path-retirement evidence for the client split. |
| [Core #908] | Own logical contract identity, historical checkpoints and plan bindings. Supply explicit adapters where the slice crosses the changed logical contract. |
| [Core #1003] | Own the typed-cancellation correction in the SDK and affected consumers and its regression evidence. |
| [Core #735] | Own the shared G07/G08 run, evidence index and integrated release acceptance. |

The Core keeps workflow objectives, plan bindings, logical state and decisions. The client implements the remote interface and integrates correlation. The Toolbox executes the operational work and owns its terminal outcome. Existing public job and client compatibility must be checked for paths affected by this change.

For navigation to the separate logical-consumption proposals, see the [#1097 semantic specification at HEAD `6b163d24`](https://github.com/A11yDevs/acessilia/blob/6b163d24ff6128f2e689883e0d9d6d03fb74ff1d/docs/architecture/core640-semantic-spec.md). Its draft semantic choices and PL-02 implementation remain outside this SDK evidence; this link neither copies nor approves them.

The scope covers one representative durable path. Broader asynchronous migration and repository or package proliferation remain outside this delivery. G01–G10 and issue-level acceptances retain their existing authority.

## 3. SDK-01 — Recoverable operational identity

Require a recoverable operation identity and operation-to-command correlation **before first submission**. The Core journal owner persists the correlation between authorized logical work and its remote operation. #639 integrates that boundary with the SDK and verifies recovery behavior.

Keep authoritative proof of absence separate from inability to recover state. Journal read or write failure, a lost response, an unavailable or inconclusive lookup, and expiry do not establish that an operation was never admitted. After possible admission, keep the original identity and reconcile with the original operational authority. If identity or correlation cannot be verified, suspend the affected path and return an explicit unresolved outcome. Use only recovery actions allowed by the published contract and the Core workflow. A stale or expired lookup cannot stand in for a proven pre-admission refusal.

At the historical review baseline, the [journal returned no identity on SQLite read error], the [registry could fall back to a fresh UUID], and [recording the correlation could log a write error without propagating it]. Preserve these as historical findings, not current defects. Integrated [Core PR #1086] now reserves/retrieves identity transactionally in the existing `history.db`, propagates storage failure or reports `unknown`, and persists authority, verification profile and submission intent before dispatch. Its journal/registry regressions cover unavailable storage and lost-response restart. Integrated [Core PR #1092] adds stable call/target correlation, sealed bindings and read-only found/absent/unknown lookup and outcome delivery; missing, expired or mismatched correlation cannot create work. Its HTTP double is fixture evidence, not real Toolbox qualification or logical commitment. See the [evidence record](history/increment-1-r1-proposal.md) for source revisions and limitations. Exercise read and persistence failures before submission and after possible remote admission, including restart after a lost response. Verify that failure to obtain a recoverable correlation prevents first submission. After possible admission, recover the original identity and authority or report an unresolved outcome and suspend the affected path. Assert absence of duplicate execution, new identity allocation and authority switching in those failure cases.

## 4. SDK-02 — Client package and operational boundary

Inventory symbols by purpose and reachable consumer, and classify dependencies as legitimate or transitional. Preserve justified contract dependencies. Test the installed distribution and actual Core and CLI entry points, including retained aliases, fallback and recovery. #804 owns consumer migration and operational retirement. #639 owns distribution, dependencies, bindings and compatibility aliases.

| SDK surface | Disposition to verify |
| --- | --- |
| `operations/formula.py` | Identify composition, crop preparation, geometry and LaTeX candidate ranking. Migrate or retire operational work with #804 and preserve legitimate Core decisions. |
| `operations/fusion.py` | Migrate or retire dual-extraction composition and local Docstruct fusion for SDK and direct Core consumers. Verify that the distributed client and aliases cannot reach the displaced operation. |
| `operations/page_judge.py` | Move or retire operational render-and-judge composition through #804. Retain thin remote bindings. |
| `cli.py` | Exercise the installed executable and every retained formula or judgement command and alias. |
| `toolbox/clients/pdf.py` | Classify `plan_downscale`, which derives size locally, separately from `downscale_image`, which delegates rendering. Preserve valid input checks and no-op behavior. Justify any retained boundary preparation and route operational derivation through #804 where applicable. |
| `toolbox/results/layout.py` | Keep binding and validation for the structural-document boundary, justified Docstruct contracts and vocabulary. Use #908 where the logical identity is involved. |
| `runtime.py` | Keep legitimate synchronous integration with client coroutines. Capability workers belong to Toolbox. |
| REST client, catalogue, transport, DTOs and artifact references | Keep thin transport, binding validation, serialization and interoperable references. Apply the client error and failover rules to supported entry points. |

Prove isolated installation and absence of direct or indirect operational composition in the distributed client. Each retained alias needs known consumers, a compatible remote route and an exit criterion. G05 uses the independently owned Toolbox and Docstruct runtime evidence and directional dependency guards.

## 5. SDK-03 — Cancellation and compatibility

Reuse [Core #1003]. Translate the contractual `409 operation_cancelled` into a typed cancellation outcome distinct from other conflicts and provider failures. Cover primary cancellation with and without an existing local task-cancel marker. Treat cancellation as an intentional terminal outcome. It must never be classified as a recoverable failure or trigger execution retry, endpoint failover, a secondary-provider call, vision fallback or replanning motivated by that outcome.

Distinguish requesting cancellation, terminal operation cancellation, workflow cancellation and physical termination of work. Preserve authorized status lookup and recovery of the terminal outcome. Verify withholding of results and the applicable worker-drain, resource and admission behavior independently of the acknowledgement. Apply [ADR-0035] when cancellation races publication. A still-active workflow may make a legitimate later Core decision under a valid plan and its applicable policy. That decision is separate from any automatic retry or substitution of the cancelled operation. Preserve the existing atomic Core guard against new operations for tasks marked as cancelling, including cancel-before-snapshot, concurrent registration and cleanup after rejected registration.

Track [Toolbox #117] qualification through integrated [Toolbox PR #239] and [Core PR #1044]. The earlier open-PR references are historical; SDK classification and the Toolbox output guard are integrated, and [ADR-0040] is now present. Under the supported enforcing combination, classify invalid normalized fresh or cached output as `provider_output_invalid`, without availability retry, endpoint failover or unintended resend. An observe-only run cannot establish rejection. Qualifying compatible versions and making the compatible SDK available precede any separately authorized enforcement activation. ADR-0040 remains `observe` by default. The linked real-HTTP output-contract tests use simulated provider responses; neither their success nor integration authorizes enforcement or proves live provider qualification. Remaining qualification and activation stay with their owners.

## 6. SDK-04 — Operational authority and version compatibility

Consume the lifecycle contracts owned by [Toolbox #255] and fixtures coordinated by [Core #632]. Prove real HTTP compatibility with a published Toolbox revision. Identified synchronous and asynchronous calls for the selected capability share the same operational authority. A mixed-version endpoint or one with an independent authority cannot silently become a route to new execution. Under [ADR-0041] and [ADR-0006 v2], preserve the explicitly versioned opt-in profile across restart, flag changes and plan/checkpoint replacement; legacy jobs are not automatically migrated or downgraded. The logical adoption profile and the Toolbox operational profile are distinct. Core application persistence and Toolbox operational persistence use independent SQLite databases and authorities, each within its own qualified single-host boundary; no co-location, shared volume/database or direct access to the other store is implied. Core logical decision/effect/progress commitment is a separate #640 responsibility, not proof supplied by the correlation journal or a received result.

Under [ADR-0019], `attempt_id` identifies the HTTP attempt and a transport retry keeps the original `operation_id`. Redelivery of a persisted result is a separate event. Toolbox owns any decision to take a new operational attempt. After response loss, use authoritative status and result recovery within the published recovery, deduplication and expiry windows. Test both directions of cross-mode recovery, incompatible endpoints, explicit expiry, and transitions with pending operations. Preserve a compatible recovery path, drain pending work, or explicitly refuse an unsupported transition. No transition may silently re-execute under either the original or a new identity. A timeout, network failure or `503/504` does not authorize execution on an independent authority. F8 (`ToolboxOperationWaitTimeout`) ends the local wait and remains non-terminal in the planned flow; recover/reconcile the same operation and authority or suspend/refuse. Distributed exactly-once execution is outside the contract. Durable idempotent application to Core logical state belongs to [Core #640], with correlation to the operation, target and context.

## 7. SDK-05 — Deliverables, acceptance and shared evidence

| Delivery | Technical prerequisite and observable result |
| --- | --- |
| Client inventory and separation | #804 supplies the map of reachable consumers and migrates or retires each exposed path. #639 exercises the installed distribution, dependencies, entry points and aliases after their respective transitions. |
| Transport and lifecycle fixtures | Reuse #1003 cancellation evidence. Agree success, conflicting identity, uncertain admission, unavailable lookup, expiry and cancellation fixtures with #632 and Toolbox #255. Use #908's historical fixtures and adapters where the slice crosses that boundary. |
| Independent client qualification | Exercise fixtures first and then the compatible published Toolbox revision over real HTTP. Cover submission, query, retrieval, cancellation, supported synchronous paths, mixed versions, both cross-mode directions, journal failures, response loss, restart and a declared transition or rollback. Verify correlation and absence of unintended execution. |
| Integrated contribution | Pass the correlated result and client evidence to #640. Reference the same G07/G08 record in #735 for actual capability execution, operational recovery, idempotent logical application and bounded replanning. |

**Evidence classes at the cutoff**

| Class | Observed scope and limits |
| --- | --- |
| Fixtures and component regressions | #1086 journal/authority/cancellation regressions and #1092 call/target delivery tests support their named boundaries. #1092's retaining HTTP double observes two ingresses, one fixture execution and one retained redelivery; it is not real Toolbox/TCP/provider evidence. |
| Focal real HTTP | Integrated Toolbox [#257], [#258] and [#259] supply durable storage, the qualified SQLite image and identified REST execution. The #259 TCP run uses Core `19474f2ced6f98b7fb2b6517b27e8fa3c62006a3` and Toolbox `b51de85f33015ac0a43fda09c1200a130e43bc8e`, real SQLite 3.54.1, and reports one pass without skips. It covers discovery/admission, persisted intent at ingress, staged immutable input, inline replay, timeout/same-ID recovery, physical-capacity retention and authority-substitution refusal. It predates later #1086 cancellation reconciliation and #1092 delivery; it cannot qualify them by inference. |
| Later focal real HTTP cancellation | [CI 47688106051, job 146204234450](https://github.com/A11yDevs/acessilia-toolbox/actions/runs/47688106051/job/146204234450) exercises Toolbox `2c5e2885655b245556861dacc4ed4a93933b40d0` with Core `00a4da21ba64c1d7abf6889633dc4a9b9d77ace8`: **7 passed in 96.64s, no skips**, comprising the durable-boundary test and six cancellation scenarios over real TCP servers/stores. It covers A/B isolation, discovery-to-POST authority substitution, refusal/correlation, inconclusive responses, positive running/reconciling/finished responses and fresh-process restart recovery. Negative scope/authentication/expected-authority cases and substitution assert unchanged real stores before cancel intent can mutate. This later evidence qualifies those focal cancellation cases; remaining limits are recorded below and in the evidence record. |
| Homologation and integrated release | The complete supported combination, real provider, full F0–F11 matrix, production caller delivery with F9 recovery, logical commitment, host reboot/power-loss behavior and shared G07/G08 remain unqualified by those records. #639 own acceptance and #735 release acceptance remain separate. |

These are linked reports, not tests rerun for this documentation change. [Exact source and CI references](history/increment-1-r1-proposal.md) preserve the distinction between integrated code, exercised revisions and deployed/qualified combinations. Integrated code retains default-off authority verification and opt-in durable storage; activation needs its separate authorization. Current verified capability dispatch refuses at the first mismatched/unconfirmed configured endpoint rather than searching secondaries. The later real-server cancellation run supplies pre-mutation refusal and same-authority recovery evidence at its pinned pair; remaining qualification concerns a real provider, the complete Core workflow, #1092 delivery, PL-02 logical commitment, the full F0–F11 matrix and shared G07/G08, with retention, restore/rollback and deployment homologation assessed separately. Running/reconciling cancellation acknowledgements remain non-terminal; a retained finished outcome and its physical evidence remain distinct. Retained replay is synchronous, inline, capped at 64 KiB and retention-bounded. Async dispatch, reference-only replay and post-marker late-ID enforcement are outside the demonstrated slice.

**Own acceptance**

- **G04** — Installed client, entry points and retained aliases are free of operational composition under supported operation, failure and recovery.
- **G05 contribution** — Client dependency guards and independent Toolbox and Docstruct runtime evidence from their respective owners.
- **G06 contribution** — Demonstrated contract and validator compatibility with the actual versions, synchronous paths and applicable historical adapters.
- **G07 contribution** — Real HTTP recovery, correlated durable results, cancellation and absence of unintended execution under the declared supported transitions.

Own acceptance depends on the named deliverables and observed behavior. Formal closure of Toolbox #255 or Core #640, release publication and the integrated #735 outcome have their own acceptance. The shared run remains required for the release's G07/G08 evidence. Record the exact versions exercised in client qualification, including Core, SDK, Toolbox, relevant contracts and provider where applicable. Keep them separate from source baselines and link the exercised combination to the G10 evidence under #735.

The preliminary preferred capability is `math.recognize@1`, invoked via the Core planning method `formula-recognizer`. Provider selection is a separate pending decision. If selected, demonstrate actual remote recognition and a recoverable typed result with provider provenance, distinct from cache-only satisfaction, crop-only execution and vision degradation. See DN-06 in [Core #1068] and PL-06 in [Core #640]. Preserve `obligations@2.4`, bootstrap and ADR-0036. `document.structure.extract` may qualify asynchronous bootstrap recovery while remaining a bootstrap operation.

ADR-0041 and ADR-0006 v2 select independent SQLite persistence within each component's single-host pilot boundary. Pending human decisions include the final capability, provider and versions, concrete profile/compatibility combinations, semantic uniqueness, coordinated retention and deduplication windows, numerical limits, rollout and rollback policy, any complementary scenario and default enablement. Future topology changes need separate qualification. Inspected and exercised revisions are evidence provenance, not approval of these open choices.

## 8. SDK-06 — Reconciliation and historical evidence

Increment 1 proposes the reconciled text as an R1 candidate only. The [evidence and provenance record](history/increment-1-r1-proposal.md) identifies the original AEP and S639 hashes and the delta. **RV-01 remains unresolved:** the maintainer is favorable to R1 but explicitly defers ratification until the final HEAD and hashes are presented. No exact-byte R1 acceptance is recorded here. The separate maintainer decision reserves AEP-0001–0003 and their canonical addresses in the Core index; reservation does not establish an accepted baseline. A Draft PR, hash, integrated precursor or agent recommendation cannot ratify R1.

[Core #639] is the historical origin. [Snapshot S639](history/core-639-reconciled.pt-br.md) preserves its exact 28,217-byte reconciled body in this candidate. The [English rendering](history/core-639-reconciled.md) translates the embedded historical record and has a separate content identity. The previous body embedded in S639 has SHA-256 `7daa5783b4fb1d1f5ef45e5688e37661902f1e02b670836de2725d5944be1af6`. The [traceability matrix](history/core-639-traceability.md) maps source clauses to this AEP. The Draft PR report records the candidate commit, blob permalinks and separate digests for S639 and the English rendering. Before documentary acceptance, independently verify recovery from Git by commit and path, and retain the integrated source reference. The checksum verifies the recovered bytes.

The [November review], [0.3.0 milestone decision] and [original PR-plan reconstruction] record the earlier context and its limitations. The historical PR 1 retained thin typed wrappers. The suggestion to use only a generic client came from the November review and remains historical.

| Historical delivery | Current disposition |
| --- | --- |
| PR 1 — Client SDK and MCP client | Retain client separation, thin REST bindings and tested aliases with exit criteria. The requirement for primary MCP was superseded by DN-04. |
| PR 2 — Toolbox runtime and local compositions | Retain runtime independence. #804 owns operational consumers and migration. #639 owns distribution, dependencies and alias removal. A separately distributed operational SDK is outside the current delivery. |
| PR 3 — Asynchronous contracts and events | Reuse ADR-0019 identities and Toolbox-owned versioned REST lifecycle contracts with #632 interoperability fixtures. |
| PR 4 — Durable queue and workers | Toolbox #255 owns operational admission, persistence, workers and recovery. The historical technology choice is now bounded by ADR-0041/ADR-0006 v2 and integrated SQLite pilot evidence; broader topology and runtime qualification remain separate. |
| PR 5 — Core asynchronous coordinator | #639 owns client submission, tracking and correlated return. #640 owns logical application and replanning. #735 owns shared qualification. |

The historical text documents the reconstruction of sections 4 and 5. The lost original text remains an evidence gap. The table records planning dispositions and does not assert integration or closure of those historical PRs.

## 9. Transition, rollback and risks

Qualify transport and consumer compatibility with the owner-published contracts and the failure model in [Toolbox #255]. Preserve the physical publication and logical cancellation boundary in [ADR-0035]. The sequencing and supported options to recover, drain or refuse with pending operations are in AEP §6. Authority mismatch, lost correlation and duplicate execution remain risks until the failure cases in AEP §§3, 5 and 7 are demonstrated. Rollout and rollback policy, retention and default enablement remain pending as recorded in AEP §7.

[Core #639]: https://github.com/A11yDevs/acessilia/issues/639
[Core #632]: https://github.com/A11yDevs/acessilia/issues/632
[Core #640]: https://github.com/A11yDevs/acessilia/issues/640
[Core #735]: https://github.com/A11yDevs/acessilia/issues/735
[Core #804]: https://github.com/A11yDevs/acessilia/issues/804
[Core #908]: https://github.com/A11yDevs/acessilia/issues/908
[Core #1003]: https://github.com/A11yDevs/acessilia/issues/1003
[Core #1068]: https://github.com/A11yDevs/acessilia/issues/1068
[Core #1077]: https://github.com/A11yDevs/acessilia/issues/1077
[Toolbox #255]: https://github.com/A11yDevs/acessilia-toolbox/issues/255
[Core Constitution]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/constitution.md
[Toolbox Constitution]: https://github.com/A11yDevs/acessilia-toolbox/blob/9043b0b30f192339277468e410389829af01526c/docs/constitution.md
[ADR-0017]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0017-operational-sdk-and-agentic-core.md
[ADR-0019]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0019-operation-identifiers-and-cancellation.md
[ADR-0020]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0020-job-resumption-and-operation-journal.md
[ADR-0027]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0027-mcp-core-toolbox-contract.md
[ADR-0028]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0028-operational-execution-in-the-toolbox.md
[ADR-0032]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0032-toolbox-runtime-library-placement.md
[ADR-0035]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0035-cancellation-publication-boundary.md
[ADR-0036]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/docs/adr/0036-formula-conversion-invalidation.md
[journal returned no identity on SQLite read error]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/backend/services/operation_journal.py#L50-L67
[recording the correlation could log a write error without propagating it]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/backend/services/operation_journal.py#L70-L87
[registry could fall back to a fresh UUID]: https://github.com/A11yDevs/acessilia/blob/f5ee6c730158d0244be738ac91a797dc280e01b1/backend/services/operation_registry.py#L50-L52
[Toolbox #117]: https://github.com/A11yDevs/acessilia-toolbox/issues/117
[Toolbox PR #239]: https://github.com/A11yDevs/acessilia-toolbox/pull/239
[Core PR #1044]: https://github.com/A11yDevs/acessilia/pull/1044
[November review]: https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7081737028
[0.3.0 milestone decision]: https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7087286488
[original PR-plan reconstruction]: https://github.com/A11yDevs/acessilia/issues/639#issuecomment-7087800078

[Core PR #1086]: https://github.com/A11yDevs/acessilia/pull/1086
[Core PR #1092]: https://github.com/A11yDevs/acessilia/pull/1092
[#257]: https://github.com/A11yDevs/acessilia-toolbox/pull/257
[#258]: https://github.com/A11yDevs/acessilia-toolbox/pull/258
[#259]: https://github.com/A11yDevs/acessilia-toolbox/pull/259
[ADR-0040]: https://github.com/A11yDevs/acessilia/blob/0a0643c534fb8d68dde6cccb44818c85e1e216b4/docs/adr/0040-provider-output-validation.md
[ADR-0041]: https://github.com/A11yDevs/acessilia/blob/0a0643c534fb8d68dde6cccb44818c85e1e216b4/docs/adr/0041-pilot-logical-commitment.md
[ADR-0006 v2]: https://github.com/A11yDevs/acessilia/blob/0a0643c534fb8d68dde6cccb44818c85e1e216b4/docs/adr/0006-availability-and-failover.md#v2--ratified-pilot-addenda-2026-12-06
