# Acessilia Enhancement Proposals

This is the draft guide for the initial AEP pilot under [Core #1072](https://github.com/A11yDevs/acessilia/issues/1072). The maintainer decision for [Core #1077](https://github.com/A11yDevs/acessilia/issues/1077) establishes autonomous responsibility by domain until the model is reassessed during preparation for 1.0.0. The AEP pilot text and exact revision acceptance remain distinct from that governance decision. [Core #1071](https://github.com/A11yDevs/acessilia/issues/1071) coordinates broader AAD adoption.

## Purpose and when to use an AEP

An Acessilia Enhancement Proposal records a significant architectural initiative, its constraints, delivery boundaries, decisions and acceptance evidence. Use an AEP when work spans several coordinated changes and would benefit from a stable, independently reviewable planning baseline. Typical cases include cross-repository changes, changes to public contracts or operational authority, and migrations with material transition or rollback risks.

A normal issue and PR are sufficient for routine implementation, localized fixes and documentation changes within an accepted design. A diagram, separate specification or AEP adds value only when it resolves a concrete coordination or verification need.

## What each artifact owns

| Artifact | Authority or purpose |
| --- | --- |
| Constitution | Foundational project constraints and governance. |
| Accepted ADR | An architectural decision, its rationale and its applicable consequences. Draft or proposed ADRs retain their status. |
| Published contract | The precise behavior and compatibility obligations of an interface, under its declared owner and applicable norms. |
| AEP | The scope, boundaries, dependencies and acceptance criteria of an architectural initiative. Its accepted revision governs planning within applicable norms. |
| Issue | Discussion, tracking, decisions linked to their source, implementation progress and evidence links. |
| PR | Review and integration of an exact change, with its diff, checks and supporting evidence. A documentation PR carries the proposed AEP and the primary human decision record for the revision it reviews. |

Constitutions and applicable accepted ADRs govern AEPs. Contract owners maintain versioned contracts under those constraints. If an AEP requires a change to a normative decision, link the proposed amendment to the appropriate process and record the material decision before the affected work proceeds. Keep approved directions, current implementation, temporary exceptions, experiments and pending choices distinguishable.

## Canonical homes and global identifiers

Store each AEP under `docs/aep/` in its owning repository. Use `docs/aep/README.md` in Core as the ecosystem index and `docs/aep/TEMPLATE.md` in Core as the shared template. A cross-repository AEP has one canonical document. Other repositories, issues and PRs link to it. A shared AEP may track more than one issue while retaining each issue's delivery ownership and acceptance criteria.

Use the global sequence `AEP-NNNN` and a descriptive filename of the form `AEP-NNNN-short-slug.md`. An identifier in a draft is provisional until reserved.

The reservation procedure is:

1. Check the Core index and open documentation PRs for a conflicting reservation.
2. The responsible maintainer allocates the identifier, owner and canonical repository; record that decision in the Core index through the documentation change. An allocation reserves the ID, not acceptance of the AEP text. No collective approval is required for allocation.
3. Recheck uniqueness before integrating that change. If two drafts propose the same ID, resolve the collision before either uses it as a reserved ID.
4. Keep the ID when the document is revised or moved. Record a withdrawn reservation as **Withdrawn** and keep its index entry with the withdrawal decision link. Once reserved, an ID is never reused, including after withdrawal, rejection of the AEP or supersession. A distinct successor uses a fresh ID and links to its predecessor.
5. The Core index coordinates global uniqueness. The responsible Toolbox domain maintainer decides within their authority and communicates cross-domain effects to the affected maintainers.

The index records the identifier, reservation and AEP status, canonical repository and path, tracking issues and a link to the accepted baseline decision. It leaves implementation progress, checklists and workflow status in issues and Project.

## AEP lifecycle and decision records

Use a reservation entry and a short AEP-level status in the index. **Provisional** identifies an unreserved draft, **Reserved** records a confirmed allocation, and **Withdrawn** preserves an abandoned reservation. An AEP is **Proposed** before initial acceptance, **Accepted** on explicit human acceptance of a revision (with planning effect pending if integration/equivalence is still outstanding), **Rejected** when the initiative itself is expressly declined, or **Superseded** when an accepted distinct successor takes over. A proposal withdrawn before acceptance can be marked **Withdrawn**. Preserve the reason and record link for each terminal disposition.

A revision is **Draft** while being prepared. For the pilot, **In Review** starts when an exact candidate is submitted for formal review in an authorized documentation PR. Comments on unpublished drafts are preparatory review. The PR records the outcome for each revision as accepted, rejected or deferred. An accepted replacement will supersede the previous baseline under the same ID once it takes effect. Rejection or deferral of R2 leaves accepted R1 in force and the AEP **Accepted**. Track those revision outcomes in their PRs without editing R1. Issues track implementation status separately.

The primary acceptance record is an identifiable human's decision comment in the documentation PR for that revision. For AEP-0001 R1, the maintainer expressly directed the separate versioned [ratification record](history/aep-0001-r1-decision.md), linked from #1099 and this index; that record transcribes the explicit human decision and is its primary record. Record the AEP ID, canonical repository and path, revision label, exact reviewed commit and file permalink, SHA-256 of the approved Markdown bytes for this pilot, accountable approver and authority, outcome, scope, rationale, conditions or open decisions, and how the previous accepted revision is affected. The Core index and tracking issue link to the primary decision record. Leave the decision text in its primary record and link to related records as needed. The AEP may point to its tracking issue or the index without embedding its own commit or hash.

After merge or squash, compare the integrated file with the approved file from Git. For example, run `git show '<review-commit>:<path>' | shasum -a 256` and repeat with the integration commit. Matching bytes establish equivalence even when commit IDs differ. If the bytes differ, compare the exact diff. Every difference must be explicitly covered by the recorded approval, otherwise send the resulting revision back for review and obtain an explicit decision. Metadata changes follow the same rule. Record the integrated permalink, hashes and comparison result in the same PR, linked to the primary decision record, and link the governing baseline from the index or issue only after verification. A branch link locates the latest file.

The [human governance model](#human-governance-until-100-1077) identifies autonomous domain responsibility. Review recommendations, merges, silence, Project transitions and shared credentials do not establish a human decision on the exact AEP revision. Documentation approval, permission to publish, implementation authorization, default enablement and product release acceptance have separate authority.

<a id="minimum-human-governance-proposal-1077"></a>

## Human governance until 1.0.0 (#1077)

The maintainer decision under [Core #1077](https://github.com/A11yDevs/acessilia/issues/1077), supplied on 2026-12-06, establishes the following model. Each maintainer has autonomy and responsibility for decisions in their area, without internal approval by the other maintainers. Existing [CODEOWNERS](../../.github/CODEOWNERS) remains the operational reviewer list; repository access or a shared login does not itself identify the accountable human decision-maker.

| Domain | Accountable human | Organizational backup reference | Responsibility |
| --- | --- | --- | --- |
| Architecture & Reliability | Marcelo Akira (`@marceloakira`) | Eduardo (`@fragaeduardo`) | Core logical/SDK boundaries, Toolbox operational authority, persistence, recovery and cross-repository contracts. |
| Applications | Jonatha (`@jhonata192`) | Marcelo Akira (`@marceloakira`) | Application/CLI consumers, public behavior, UX/accessibility and transition effects. |
| Observability & Evaluation | Eduardo (`@fragaeduardo`) | Jonatha (`@jhonata192`) | Evidence scope, telemetry semantics, measurement and reproducibility. |

Backup references help contributors find a contact; they confer no formal delegation, approval power or substitution procedure. The maintainers handle availability and disagreements directly, without a new quorum, voting mechanism or escalation gate.

For work spanning Core/Toolbox or several domains, identify the responsible maintainer and affected areas and communicate the decision to the affected maintainers, seeking alignment when needed. Each maintainer retains responsibility within their own area; collective approval is not a mandatory gate. Record relevant communication or unresolved implications in the existing issue/PR when they affect scope or risk, without adding an approval checklist or ceremony. AEP-0001 touches architecture/reliability, applications and evaluation; its architectural planning responsibility belongs to Marcelo Akira.

Preserve independent technical reviews, architectural assessments proportionate to risk, existing technical gates and human merge authorization. Domain autonomy does not permit agents to approve themselves, bypass mandatory checks or merge autonomously. A favorable planning opinion, an ID reservation and an approval to merge are separate from acceptance of exact R1 bytes.

Use the existing documentation PR and the primary human decision record described above for an AEP revision, with **identity, scope, authority, outcome, reviewed commit SHA, permanent file link, Markdown SHA-256, conditions and effect on the prior baseline**. A responsible domain maintainer can make that decision without collecting internal approvals. When credentials are shared, identify the human and their authority in the record; login or merge alone is insufficient. Link the accepted baseline only after integrated-byte verification. Editorial changes use the same explicit byte-comparison rule; “editorial” does not automatically cover changed bytes.

Reassess this governance model while preparing 1.0.0, considering project maturity, community participation and the need for controls. This does not introduce controls now or delay the 0.3.0 work. AEP adoption and completion of the pilot exercise are not release gates; #735 and its existing G01–G10 retain release authority. Keep the documentation integration order **[#1099](https://github.com/A11yDevs/acessilia/pull/1099) → [#1100](https://github.com/A11yDevs/acessilia/pull/1100)** without making their acceptance a prerequisite for independently authorized 0.3.0 execution. Contributors use public issues and PRs without Orca or AI tooling; sensitive reports follow the existing disclosure route.

## Material revisions

A change to scope, architecture, public contracts, operational authority, acceptance criteria, material dependencies, rollout or rollback guarantees, or significant risk requires a new review and human decision. Record the diff against the accepted revision, affected domains and decisions, and the implementation evidence or authorization that would need revalidation. The preceding accepted revision remains the governing reference until an authorized replacement is accepted and its integration verified.

Routine progress and new evidence go in the issue or PR. Editorial changes after acceptance follow the explicit approved/integrated-byte comparison above. Preserve original decisions, alternatives and material historical dispositions in Git and linked records. When a mutable issue is an essential source, preserve its source text once in a reviewed Git snapshot and cite the exact commit and path. Record its origin, exact content hash and extraction boundaries. A checksum verifies recovered bytes.

### Pilot exercise for R1 and R2

R2 is a separate later exercise, not a prerequisite for R1 acceptance or the 0.3.0 release.

1. After presenting the final revision and under separate publication authorization, use the documentation PR to record the responsible maintainer's actual decision on R1 and verify the integrated bytes. Link its decision and immutable document from the index or tracking issue.
2. In a later authorized documentation PR, propose R2 for the same ID using a real open decision, such as durable result retention and deduplication windows. Record the R1 permalink, R2 candidate commit and material diff. Keep any illustrative parameters explicitly hypothetical.
3. In the R2 PR, list the affected delivery units, PRs, evidence and existing executions by reading the tracking issues and any applicable operational records. Match them to the changed dependency or acceptance criterion. Record the source revision and authorization, the revalidation needed and who must decide. Mark missing evidence or the absence of active work explicitly and use labelled examples for the exercise if needed.
4. Show that R1 still resolves from the index or issue while R2 is in review. Record a rejection or deferral in the R2 PR and check that the R1 permalink, file hash and governing status still match. If R2 is accepted later, verify the integrated content, link the new governing revision and retain the previous decision and source.
5. For real work affected by a change, refer new dispatch decisions to the authorized human and operational owner pending revalidation. Preserve ongoing executions' link to their source plan and authorization. Any interruption or migration requires its own decision. Independent work may continue under its existing authorization. This documentary exercise requires no product change or dispatch.

## Issues, pull requests and Project

The tracking issue links the canonical AEP and the primary decision for the accepted baseline. It retains discussion, progress, evidence and related work. An implementation PR cites the issue, applicable AEP revision and delivery it implements. For cross-repository work, each owner links the applicable contract and evidence from its repository.

An AEP reference is separate from an operational `plan_ref`, action authorization and any applicable local ACP PR report. The Planner proposes scope, the Reviewer checks fidelity, the Architect assesses boundaries, and authorized humans make decisions. Developers and a future Coordinator use the applicable workflow and separate authorization for execution.

The GitHub Project tracks administrative and workflow state. A milestone entry, assignment or To Do status grants no implementation authority and does not change an accepted AEP revision. The 0.3.0 product release remains governed by [Core #735 and G01–G10](https://github.com/A11yDevs/acessilia/issues/735).

## Initial pilot index

| Identifier | Reservation | AEP status | Initiative | Canonical repository and path | Tracking issues | Accepted baseline (decision link) |
| --- | --- | --- | --- | --- | --- | --- |
| AEP-0001 | Reserved — maintainer decision, 2026-12-06 | Accepted — R1 official planning baseline | Client SDK and durable Toolbox operation integration | `A11yDevs/acessilia:docs/aep/AEP-0001-client-sdk.md` ([integrated R1](https://github.com/A11yDevs/acessilia/blob/975bc01089071d6cbac04c156852c3b864f0ac08/docs/aep/AEP-0001-client-sdk.md)) | [Core #639](https://github.com/A11yDevs/acessilia/issues/639) | [R1 ratification](history/aep-0001-r1-decision.md) · [verified integration](history/increment-1-r1-proposal.md#integrated-r1-planning-baseline--1099) |
| AEP-0002 | Reserved — maintainer decision, 2026-12-06 | Accepted — R1 official planning baseline | Core 0.3.0 integration | `A11yDevs/acessilia:docs/aep/AEP-0002-030-integration.md` ([integrated R1](https://github.com/A11yDevs/acessilia/blob/23702ebdcefa6a48e97501b923821770f5b7186d/docs/aep/AEP-0002-030-integration.md)) | [Core #735](https://github.com/A11yDevs/acessilia/issues/735) | [R1 decision](https://github.com/A11yDevs/acessilia/pull/1259#issuecomment-8045763568) |
| AEP-0003 | Reserved — maintainer decision, 2026-12-06 | Accepted — R1 official planning baseline | Core closed-loop planning and logical commitment | `A11yDevs/acessilia:docs/aep/AEP-0003-closed-loop-planning.md` ([integrated R1](https://github.com/A11yDevs/acessilia/blob/23702ebdcefa6a48e97501b923821770f5b7186d/docs/aep/AEP-0003-closed-loop-planning.md)) | [Core #640](https://github.com/A11yDevs/acessilia/issues/640) | [R1 decision](https://github.com/A11yDevs/acessilia/pull/1259#issuecomment-8045763568) |

The [maintainer reservation decision](https://github.com/A11yDevs/acessilia/issues/1077#aep-identifier-reservations) allocates these three IDs and canonical addresses; withdrawn entries stay in this index and their IDs are never reused.

The Architecture & Reliability owner explicitly ratified AEP-0001 R1 on 2026-12-06 at source `0b777abe3a32e2759cffd52f4ffa6d81ae9d41d7`, AEP SHA-256 `7ef361fed967c3bf64259e9f1707e8ab84aa820e54b6d3367d4da6e9255747c7`, with agreement to the other source hashes in the [decision record](history/aep-0001-r1-decision.md). The [evidence record](history/increment-1-r1-proposal.md) preserves prior candidates. **RV-01 is resolved and R1 is the official planning baseline:** [#1099](https://github.com/A11yDevs/acessilia/pull/1099) was integrated into `develop` at [merge `975bc010`](https://github.com/A11yDevs/acessilia/commit/975bc01089071d6cbac04c156852c3b864f0ac08); the [integrated AEP](https://github.com/A11yDevs/acessilia/blob/975bc01089071d6cbac04c156852c3b864f0ac08/docs/aep/AEP-0001-client-sdk.md) is byte-identical to the ratified source with the same SHA-256. The [integration evidence](history/increment-1-r1-proposal.md#integrated-r1-planning-baseline--1099) records the fulfilled publication conditions; #639 retains delivery ownership and its own acceptance. The frozen AEP retains its pre-ratification status wording; this index and the integration evidence carry current status without changing either the ratified bytes or the original decision record. No implementation, deployment, activation, homologation or release acceptance follows from this ratification; independently authorized 0.3.0 work continues. R2 is separate and does not block R1.

The Architecture & Reliability owner accepted AEP-0002 R1 and AEP-0003 R1 on 2026-12-24 at commit `23702ebdcefa6a48e97501b923821770f5b7186d`, SHA-256 `74668a5b60115c76b5ba707e7fdb3c59f330828f82acc8a2967dd452ae786620` and `4c2b8f6c6f4aab029bafc4259610ea7a802a179710d2d8401d8fbcd2d7142850`. The [decision record](https://github.com/A11yDevs/acessilia/pull/1259#issuecomment-8045763568) states the scope and the decisions still open; the maintainer made those four on 2026-12-26, in [the envelope approved for 0.3.0](../logical-commitment-pilot.md#the-envelope-approved-for-030). That commit is the integration of [#1259](https://github.com/A11yDevs/acessilia/pull/1259), so the accepted and integrated bytes are the same. Both files keep their "Proposed, R1 Draft" wording as part of those bytes; this index carries the current status. No gate, activation, deployment or release acceptance follows from it.

The #735 and #640 R1 baselines share the single G07/G08 record and global acceptance under #735; executor plans retain their own acceptance. The record may hold several compatible scenarios/artifacts; PL-06 requires accepted observation, changed symbolic state and a newly generated valid plan. AEP acceptance and the pilot exercise add no release gate.
