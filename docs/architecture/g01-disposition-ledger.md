# G01 disposition ledger: findings A01–A18

> **Dispositions confirmed by the maintainer on 2026-12-26**
> ([#1322](https://github.com/A11yDevs/acessilia/pull/1322)).
> The section below is the current state. The ledger after it is the draft of
> 2026-12-12, kept as evidence and valid only at the revisions it names. G01
> acceptance stays in [Core #735](https://github.com/A11yDevs/acessilia/issues/735):
> confirming this ledger does not declare the gate met.

## Dispositions confirmed on 2026-12-26

Checked at Core `52ffe23a` and Toolbox `8b6096f`, plus the text changes of
[#1322](https://github.com/A11yDevs/acessilia/pull/1322) and its Toolbox
counterpart ([acessilia-toolbox#389](https://github.com/A11yDevs/acessilia-toolbox/pull/389)).

| ID | Disposition | State |
|---|---|---|
| A01 | Constitution 5.0.0 forbids execution without a valid plan ([#1237](https://github.com/A11yDevs/acessilia/pull/1237)) | Resolved |
| A02 | ADRs 0028, 0029, 0030 and 0038 Accepted. 0027 Proposed until 2027-03-31, 0037 until 0.4.0, 0042 and 0043 until after 0.3.0 ([decision of 2026-12-14](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7705518056)). 0044 Accepted on 2026-12-28 for the single-host pilot, after the G07/G08 run that [D1](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7709823220) required | Resolved |
| A03 | ADR-0028 Accepted; P2, P3 and principle 2.5 amended in constitution 4.0.0 | Resolved |
| A04 | The last eight Docstruct computations left the Core ([#1305](https://github.com/A11yDevs/acessilia/issues/1305)); `libs/README.md` limits in-process use to the contract modules | Resolved in the documents; the migration evidence belongs to G02 and G03 |
| A05 | ADR-0027 keeps its disposition. The Toolbox constitution names REST as the primary transport of 0.3.0, by addendum | Resolved: [acessilia-toolbox#389](https://github.com/A11yDevs/acessilia-toolbox/pull/389) merged |
| A06 | 0036 and 0041 Accepted; 0037 stays experimental and 0.3.0 does not require it | Resolved |
| A07 | The Toolbox constitution cites ADR-0015 | Resolved |
| A08 | ADR-0002 is not edited. `docs/architecture.md` and `libs/README.md` link ADR-0016 | Resolved |
| A09 | The overview and the library README separate the core package from the service | Resolved |
| A10 | Constitution 5.0.1 separates the purpose from the channels | Resolved |
| A11 | The SDK's i18n module is generic plumbing; each component supplies its own catalogs | Resolved |
| A12 | Per-criterion disposition across #735, #632, #639, #640 and #804, [published in #735](https://github.com/A11yDevs/acessilia/issues/735#issuecomment-8105062512). The run records times and memory as a reference, with no performance target for 0.3.0 | Resolved; the evidence of the remaining criteria comes from the run |
| A13 | Historical issues keep their language | Resolved, no action |
| A14 | The Toolbox constitution's amendment history is enough for 0.3.0; wider harmonization comes later | Deferred |
| A15 | Guard map [published in #735](https://github.com/A11yDevs/acessilia/issues/735#issuecomment-8105062512), with the four gaps that remain | Resolved; the indirect Docstruct uses stay in #779 (0.4.0) |
| A16 | `math.recognize@2` served by `pp-formulanet` ([#1245](https://github.com/A11yDevs/acessilia/pull/1245)), with the [envelope approved for 0.3.0](../logical-commitment-pilot.md#the-envelope-approved-for-030) | Decided; the evidence comes from the run |
| A17 | The core planning manifest has its own contract, on by default since Core 0.3.88 ([#908](https://github.com/A11yDevs/acessilia/issues/908)) | Implemented; the evidence comes from the run |
| A18 | Reference-only operation, the bootstrap reconsideration and provider competition stay in 0.4.0 (#914, #816, #818) | Deferred |

**Exceptions in force for 0.3.0**

| Exception | Reason | Owner | Exit criterion |
|---|---|---|---|
| MinerU recognizes formulas before the first plan ([scope](bootstrap-facts-f1a.md#the-closed-list-before-the-first-plan)) | Its `basic` tier has no switch for that step | Architecture & Reliability | MinerU can run without recognizing formulas, or a formula inside a sentence has a region of its own |
| `block.children` items are not checked by the canonical schema ([scope](../../libs/docstruct/README.md)) | Constraining them now could reject documents exported today | Architecture & Reliability | Release 0.4.0 constrains the items, with a compatibility plan |
| Host reboot and power loss are outside the durable guarantee ([ADR-0044](../adr/0044-recoverable-identified-operations.md)) | Never demonstrated; the pilot is off by default | Architecture & Reliability | A dedicated qualification on the target storage |

- **Source of findings:** [Core #1068](https://github.com/A11yDevs/acessilia/issues/1068), section "Finding ledger" (A01–A15 from the 2026-12-04 audit, A16–A18 added).
- **Prior evidence reused:** [G01 evidence index](https://github.com/A11yDevs/acessilia/issues/1068#issuecomment-7652904435), pinned to Core `b49f73d9` and Toolbox `824210ea`.
- **Revalidated at:** Core `origin/develop` `732818460dfda0d2cdb1248111d6fc491c950988`, Toolbox `origin/develop` `b382b89ad4c1cdad0dfdd2ae4583df87736d41bb` (2026-12-12). Line numbers are valid only at these revisions.
- **Action types:** *editorial* (meaning preserved), *normative* (constitution, ADR or contract meaning changes, maintainer approval), *plan* (issue or AEP text), *verification* (named check or evidence), *deferral* (later release, with rationale).

## Ledger of 2026-12-12

| ID | Category | Source | Proposed owner | Impact | Target | Action type | Current evidence | Disposition / closure criterion |
|---|---|---|---|---|---|---|---|---|
| A01 | Normative contradiction | Core constitution §5.5 | #640 (U4), #1068 | Constitution still authorizes execution without a plan, against DN-01 | 0.3.0 | Normative | `docs/constitution.md:111–113` still says "fallback to execution-without-plan", "execute deterministically", "switch to internal planner backend"; `docs/architecture.md` fails the job on planning failure | **Open decision.** Closed when a maintainer-approved §5.5/§4.7 amendment (with pt-BR mirror) states valid-plan execution, bootstrap boundary, bounded recovery and terminal failure. |
| A02 | ADR status inventory | Core ADR index | #1068 U1 | Proposed ADRs are used by plans and guards | 0.3.0 | Plan + normative | Index and file statuses agree for all 42 ADRs on `develop` (checked file by file). ADRs 0027, 0028, 0029, 0030, 0037, 0038, 0042, 0043 are Proposed. | **Inventory done** (see "ADRs referenced" below). Status decisions for 0027–0030 and 0037–0038 remain an **open decision** (evidence index E3–E6). |
| A03 | Ownership boundary | Core constitution P2/P3; ADRs 0002, 0017, 0028, 0032 | #639, #804 (U2) | SDK still described as operational owner | 0.3.0 | Normative | ADR-0028 Proposed; ADR-0032 Accepted; constitution P2/P4 still assigns library access to the SDK | **Open decision.** Closed by the ADR-0028 disposition and an amendment of P2/P4, with #639 migration evidence. |
| A04 | Ownership boundary | Core `libs/README.md`; #758 inventory | #804 (U2) | In-process Docstruct computation still allowed by documentation | 0.3.0 | Normative + verification | `libs/README.md:63` still allows "pure algorithms in-process"; #758 CLOSED (inventory available); #804 OPEN | **Open.** Closed when consumers and mixed symbols are classified under #804, the canonical export gate (ADR-0026) is kept separate, and the shrinking guard and exceptions are recorded. |
| A05 | Transport scope | ADR-0027; Toolbox constitution Identity | #632 (U3) | ADR states MCP primary, against DN-04 | 0.3.0 | Normative | ADR-0027 `:60` "MCP is the primary protocol"; Toolbox `docs/constitution.md:44` "Primary interfaces: REST and MCP" | **Open decision** (E3): revise, reject or defer ADR-0027. MCP HTTP parity is not a release gate. |
| A06 | Planning profiles | ADRs 0036, 0037, 0038; Toolbox #221 | #640 (U4) | Experimental profile/fragment ADRs mixed with 2.4 baseline | 0.3.0 (baseline) / later (fragments) | Normative + deferral | ADR-0036 and ADR-0041 Accepted; 0037/0038 Proposed; Toolbox #221 OPEN | **Open decision** (E5): keep 0037/0038 experimental and confirm neither is required for 0.3.0. #221 stays under its own scope. |
| A07 | Stale reference | Toolbox constitution P5 (EN, pt-BR) | Toolbox maintainers (U5) | Cites superseded ADR-0005 | 0.3.0 | Editorial | Toolbox `docs/constitution.md:205` cited ADR-0005; Core ADR-0015 supersedes it | **Fix prepared, not merged:** P5 now cites ADR-0015 (`artifact/reference@1`) and keeps ADR-0005 as superseded history, EN and pt-BR. Closed when merged into Toolbox `develop`. |
| A08 | Historical path | Core ADR-0002 | U1/U2 | ADR-0002 names `backend/` as the Core | 0.3.0 | Editorial | ADR-0002 `:29` "Core (`backend/`)"; ADR-0016 Accepted moves the Core to `libs/core` | **Proposed:** do not rewrite ADR-0002; add a cross-reference to ADR-0016 in current documentation (or a dated note in ADR-0002 if the maintainer allows). |
| A09 | Overview alignment | Core `docs/architecture.md`, component diagram | U2 | Backend and Core may be conflated | 0.3.0 | Editorial | `docs/architecture.md:16–18` already separates `acessilia_core` (ADR-0016) from the `backend/` service; `architecture.puml` references `libs/core` | **Mostly addressed.** Closed after a check that the overview, library README and diagram all link ADR-0016/0002 as the responsibility source. |
| A10 | Wording | Core constitution, purpose | U5 | Telegram presented as the service purpose | 0.3.0 | Editorial | `docs/constitution.md:13` "Simple Telegram-based user experience" | **Proposed editorial update** distinguishing purpose from channels (Telegram, Web, CLI), meaning preserved, with mirror. |
| A11 | Responsibility | SDK i18n vs Core catalogs | U2 | Risk of misclassifying SDK locale plumbing | 0.3.0 | Verification + editorial | `libs/sdk/src/*/i18n/` exists | **Open.** Closed when the SDK i18n module is confirmed generic plumbing and Core owns catalogs and messages, with derived guidance updated if needed. |
| A12 | Plan criteria | #735, #632, #639, #640, #804 | #1068 U1, #735 | Overlapping or outdated criteria | 0.3.0 | Plan | All five issues OPEN | **Open.** Closed by a per-criterion disposition across the five plans (evidence index step 8). |
| A13 | Language | Historical issues | U5 | None for new text | n/a | Editorial (rule) | English-first rule in Core constitution principle 8 | **Proposed: no action.** Keep historical text as written; new text in English with pt-BR mirrors. |
| A14 | Version history | Toolbox constitution | Toolbox maintainers (U5) | Cross-repository revisions hard to trace | 0.3.0 (minimum) / later (harmonization) | Plan + deferral | Toolbox constitution has an "Amendment history" with A01–A03@1 (2026-12-06) | **Partially addressed.** Proposed: trace each Toolbox normative change in that history; defer wider changelog harmonization explicitly. |
| A15 | Guard coverage | Core and Toolbox guards | U2, #779, #823 | Indirect-use gaps | 0.3.0 (map) / 0.4.0 (#779) | Verification | Toolbox #172 CLOSED (guard covers `acessilia_core`); named guards listed in the evidence index §3 | **Open.** Closed when the guard map is published in #735 G01 and indirect-use gaps are tracked with their owners. |
| A16 | Durable state / async | Toolbox durable store; Core journal | #639, #640, Toolbox #255 | Process-local registry vs durable state | 0.3.0 | Plan + verification | Toolbox #255 **CLOSED (completed) 2026-12-12**; `docs/durable-operations-store.md` on Toolbox `develop`; DN-06 final choice and shared G07/G08 record not established | **Open decision** (E1). Closed by the recorded DN-06 decision and the single representative qualification in #639/#640. |
| A17 | Contract identity | ADR-0031 exception; #908 | #908 (U2) | Planning envelope has no distinct identity | 0.3.0 | Normative + verification | ADR-0031 Accepted with a narrow exception; #908 OPEN | **Open decision** (E2). Closed by approved identity, adapters and read/upgrade evidence under #908, ending the ADR-0031 exception. |
| A18 | Boundary | #914, #816, #818, ADR-0030 | U2/U4/U5 | Materialized inputs vs reference-only control plane | 0.3.0 (boundary text) / 0.4.0 (#914, #818) | Normative + deferral | #914, #816, #818 OPEN; ADR-0030 Proposed | **Proposed:** document the 0.3.0 boundary; record reference-only operation, bootstrap reconsideration and provider competition as later work. Deferral of ADR-0030 needs maintainer confirmation (E6). |

**Note, 2026-12-23 (A01).** Constitution 5.0.0 resolves this finding: sections 4.7
and 5.5 now forbid execution without a valid plan
([#1237](https://github.com/A11yDevs/acessilia/pull/1237), [#1212](https://github.com/A11yDevs/acessilia/issues/1212)).
The row above keeps its original text, valid at the revisions it was checked against.

## ADRs referenced by the ledger

Statuses read from each ADR file on Core `develop` `73281846`; the index agrees.

| ADR | Status | Summary | Findings |
|---|---|---|---|
| [0002](../adr/0002-component-responsibilities.md) | Accepted | Component responsibilities and dependency direction | A03, A08 |
| [0004](../adr/0004-single-source-of-truth-for-contracts.md) | Accepted | One source of truth per contract | A17 |
| [0005](../adr/0005-artifact-references.md) | Superseded by 0015 | Reference-oriented processing with `ArtifactRef` | A07 |
| [0006](../adr/0006-availability-and-failover.md) | Accepted, v2 addenda merged in #1098 | Availability through replicas; SDK failover secondary | — |
| [0015](../adr/0015-artifact-reference-v1.md) | Accepted | `artifact/reference@1` contract | A07 |
| [0016](../adr/0016-core-package.md) | Accepted | The Core as the `acessilia_core` package | A08, A09 |
| [0017](../adr/0017-operational-sdk-and-agentic-core.md) | Accepted | Operational SDK and agentic Core boundaries | A03 |
| [0026](../adr/0026-strict-canonical-export-gate.md) | Accepted | Canonical schema validated at the Core export gate | A04 |
| [0027](../adr/0027-mcp-core-toolbox-contract.md) | Proposed | Versioned capability contracts over MCP | A05 |
| [0028](../adr/0028-operational-execution-in-the-toolbox.md) | Proposed | All document computation runs in the Toolbox | A03, A04 |
| [0029](../adr/0029-symbolic-core-every-step-planned.md) | Proposed | Every semantic workflow step is planned | A01, A06 |
| [0030](../adr/0030-providers-compete-per-capability.md) | Proposed | Providers compete per capability | A18 |
| [0031](../adr/0031-job-goals-and-plan-selection.md) | Accepted (narrow exception) | Job goals outlive plan selection | A17 |
| [0032](../adr/0032-toolbox-runtime-library-placement.md) | Accepted | Toolbox runtime library placement | A03 |
| [0036](../adr/0036-formula-conversion-invalidation.md) | Accepted | Selective formula invalidation outside the plan | A01, A06 |
| [0037](../adr/0037-causal-planning-profile.md) | Proposed | Causal planning profile | A06 |
| [0038](../adr/0038-domain-fragment-contract.md) | Proposed | `planning/domain-fragment@1` contract | A06 |
| [0041](../adr/0041-pilot-logical-commitment.md) | Accepted, A01–A05 ratified | Atomic logical commitment for a bounded pilot | A01, A06 |

## Open decisions for the maintainer, as of 2026-12-12

1. Confirm the proposed owner, target release and action type of each row.
2. ADR status package: 0027 (A05), 0028 (A03, A04), 0029 (A01), 0030 (A18), 0037/0038 (A06).
3. Core constitution §5.5/§4.7 amendment (A01) and P2/P4 amendment (A03).
4. Whether A08 may get a dated cross-reference note inside ADR-0002, or only in current documentation.
5. DN-06 capability decision (A16) and #908 planning-envelope design (A17).
