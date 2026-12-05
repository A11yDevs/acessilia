# Acessilia Enhancement Proposals

This is the draft guide for the initial AEP pilot under [Core #1072](https://github.com/A11yDevs/acessilia/issues/1072). The minimum human governance agreement in [Core #1077](https://github.com/A11yDevs/acessilia/issues/1077) is pending. The rules below describe the proposed pilot process. [Core #1071](https://github.com/A11yDevs/acessilia/issues/1071) coordinates broader AAD adoption.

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

The proposed reservation procedure is:

1. Check the Core index and open documentation PRs for a conflicting reservation.
2. Ask the designated human maintainer to review the identifier, owner and canonical repository. The reservation is effective only when recorded through the reviewed index change.
3. Recheck uniqueness before integrating that change. If two drafts propose the same ID, resolve the collision before either uses it as a reserved ID.
4. Keep the ID when the document is revised or moved. Record a withdrawn reservation as **Withdrawn** and keep its index entry with the withdrawal decision link. Once reserved, an ID is never reused, including after withdrawal, rejection of the AEP or supersession. A distinct successor uses a fresh ID and links to its predecessor.
5. The Core index coordinates global uniqueness. Approval of a Toolbox AEP follows the human approval route for its affected domains.

The index records the identifier, reservation and AEP status, canonical repository and path, tracking issues and a link to the accepted baseline decision. It leaves implementation progress, checklists and workflow status in issues and Project.

## AEP lifecycle and decision records

Use a reservation entry and a short AEP-level status in the index. **Provisional** identifies an unreserved draft, **Reserved** records a confirmed allocation, and **Withdrawn** preserves an abandoned reservation. An AEP is **Proposed** before initial acceptance, **Accepted** with a governing revision, **Rejected** when the initiative itself is expressly declined, or **Superseded** when an accepted distinct successor takes over. A proposal withdrawn before acceptance can be marked **Withdrawn**. Preserve the reason and record link for each terminal disposition.

A revision is **Draft** while being prepared. For the pilot, **In Review** starts when an exact candidate is submitted for formal review in an authorized documentation PR. Comments on unpublished drafts are preparatory review. The PR records the outcome for each revision as accepted, rejected or deferred. An accepted replacement will supersede the previous baseline under the same ID once it takes effect. Rejection or deferral of R2 leaves accepted R1 in force and the AEP **Accepted**. Track those revision outcomes in their PRs without editing R1. Issues track implementation status separately.

The primary acceptance record is an identifiable human's decision comment in the documentation PR for that revision. Record the AEP ID, canonical repository and path, revision label, exact reviewed commit and file permalink, SHA-256 of the approved Markdown bytes for this pilot, accountable approver and authority, outcome, scope, rationale, conditions or open decisions, and how the previous accepted revision is affected. The Core index and tracking issue link to that comment. Leave the decision text in its primary record and link to related comments as needed. The AEP may point to its tracking issue or the index without embedding its own commit or hash.

After merge or squash, compare the integrated file with the approved file from Git. For example, run `git show '<review-commit>:<path>' | shasum -a 256` and repeat with the integration commit. Matching bytes establish equivalence even when commit IDs differ. If the bytes differ, compare the exact diff. Every difference must be explicitly covered by the recorded approval, otherwise send the resulting revision back for review and obtain an explicit decision. Metadata changes follow the same rule. Record the integrated permalink, hashes and comparison result in the same PR, linked to the decision comment, and link the governing baseline from the index or issue only after verification. A branch link locates the latest file.

The approval route for accountable humans, affected domains, substitution and escalation is pending in [Core #1077](https://github.com/A11yDevs/acessilia/issues/1077). The minimum agreement is required before human acceptance of the pilot. Review recommendations, merges, silence, Project transitions and shared credentials do not establish the accountable human's decision. Documentation approval, permission to publish, implementation authorization, default enablement and product release acceptance have separate authority.

## Material revisions

A change to scope, architecture, public contracts, operational authority, acceptance criteria, material dependencies, rollout or rollback guarantees, or significant risk requires a new review and human decision. Record the diff against the accepted revision, affected domains and decisions, and the implementation evidence or authorization that would need revalidation. The preceding accepted revision remains the governing reference until an authorized replacement is accepted and its integration verified.

Routine progress and new evidence go in the issue or PR. The rule for editorial changes after acceptance is pending under #1077. Preserve original decisions, alternatives and material historical dispositions in Git and linked records. When a mutable issue is an essential source, preserve its source text once in a reviewed Git snapshot and cite the exact commit and path. Record its origin, exact content hash and extraction boundaries. A checksum verifies recovered bytes.

### Pilot exercise for R1 and R2

1. After the minimum governance agreement and separate publication authorization, use the documentation PR to record an actual human decision on R1 and verify the integrated bytes. Link its decision and immutable document from the index or tracking issue.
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
| AEP-0001 | Provisional, unreserved | Proposed | Client SDK and durable Toolbox operation integration | `A11yDevs/acessilia:docs/aep/AEP-0001-client-sdk.md` (proposed) | [Core #639](https://github.com/A11yDevs/acessilia/issues/639) | None |

The proposed integration AEP for #735 follows the pilot. Its identifier is not allocated here.
