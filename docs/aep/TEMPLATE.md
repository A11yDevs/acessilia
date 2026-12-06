# AEP-<id> — <initiative title>

- **Identifier** <ID and reservation reference, or provisional if unreserved>
- **Canonical repository and path** `<owner/repository>:<path>`
- **Tracking issues** <issue links>
- **Target release or horizon** <release or TBD>
- **Owner and affected domains** <delivery owners and affected domains, with autonomous human owner and affected Core/Toolbox areas; backup contacts are organizational references only>
- **Decision record location** <Core index or tracking issue that links to the documentation PR decision>
- **Evidence cutoff and source revisions** <date, time, commit SHAs and other source identities>

Use the [Core AEP index](README.md) for reservation (including Withdrawn), AEP status and the accepted baseline link. Record Draft or In Review and the outcome of each formal revision in its review context or documentation PR. The human decision comment in the PR identifies the exact accepted content, accountable human and authority, affected scopes and relevant cross-domain communication, outcome, reviewed commit SHA, permanent file link, Markdown SHA-256, conditions and effect on the previous baseline. An agent recommendation or shared login is not that decision. Follow the [human governance model](README.md#human-governance-until-100-1077): each maintainer decides within their area without internal approval by others; communicate cross-domain effects and seek alignment when needed. Backup references confer no formal delegation. Preserve independent technical review, risk-proportionate architectural assessment, technical gates and human merge. Reassess the model while preparing 1.0.0; AEP adoption is not a release gate. Keep the document's own commit, file hash and changing review state in external records. Follow the index guide for verification of the integrated file after merge or squash. When adapting this template in another repository, update the link to the published Core index.

## Objective, scope and exclusions

Describe the problem and intended outcome. Define the consumers, configurations or domains in scope and the work excluded or deferred.

## Applicable constraints and intended architecture

Link the governing constitutions, accepted ADRs and published contracts. Describe the intended boundaries, authority and direction of dependencies. Distinguish current behavior from the target and identify any unresolved normative conflict.

| Decision | Disposition | Authority or next decision |
| --- | --- | --- |
| <stable decision ID and concise statement> | Approved / Pending / Historical | <decision reference or accountable owner and condition> |

Record relevant alternatives and their trade-offs when they inform a material decision. Link existing reasoning and retain deferred or rejected alternatives with their disposition.

## Deliverables and technical dependencies

| Deliverable | Owner and tracking issue | Prerequisite deliverable | Evidence that the prerequisite is satisfied |
| --- | --- | --- | --- |
| <observable delivery> | <owner/link> | <contract, fixture, behavior or decision> | <required evidence> |

## Acceptance and evidence

Define what must be observed for each deliverable. Identify supported combinations and negative cases when relevant. Distinguish fixtures/component regressions, focal real HTTP and integrated homologation; give exact exercised revisions and limits of each claim. Distinguish this initiative's acceptance from shared qualification and release acceptance.

| Criterion | Verification and expected result | Existing evidence or evidence still required |
| --- | --- | --- |
| <criterion or gate reference> | <observable result or oracle> | <permalink and revision, or pending> |

## Transition, rollback and risks

Describe compatibility, migration order, pending work during transition, supported recovery or rollback, relevant failure modes and mitigations. Identify limits still needing approval. Omit details that belong to other owners and link the authoritative source.

## Traceability and revisions

| Original ID or decision | Source | Disposition and destination |
| --- | --- | --- |
| <ID> | <verifiable reference> | <preserved, referred, superseded by an approved decision, pending or historical> |

Prefix internal references with the artifact name or stable decision ID. Record evidence gaps explicitly. For a mutable essential source, link a recoverable Git snapshot and state its scope and origin. For approval, rejection, deferral or supersession of a revision, use the documentation PR and link the prior governing baseline there. Keep the normative content here and the decision in its primary record.
