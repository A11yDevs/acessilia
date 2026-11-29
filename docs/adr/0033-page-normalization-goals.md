# 0033. Plan prose normalization as page cohorts

Brazilian Portuguese: [português brasileiro](0033-page-normalization-goals.pt-br.md).

- **Status:** Accepted
- **Date:** 2026-11-28
- **Owner:** Core; SDK and Toolbox contracts unchanged
- **Issues:** [#948](https://github.com/A11yDevs/acessilia/issues/948), #804, #640
- **Builds on:** [ADR-0029](0029-symbolic-core-every-step-planned.md), [ADR-0031](0031-job-goals-and-plan-selection.md), [ADR-0032](0032-toolbox-runtime-library-placement.md)

## Context

Core 0.3.34 predicts normalization locally and creates one `normalize-text`
goal per changed element. Although the remote method supports batches, the
default detector's plans dispatch separate actions and RPCs. Local prediction
also executes the algorithm before the plan. [Qualification](../architecture/normalization-granularity.md)
compares actual detector-generated plans, not just a manually assembled batch.

## Decision

Starting with Core **0.3.35**, derive one ordinary `normalize-text` obligation
for each page's supplied nonempty paragraphs, headings, titles, list items and
captions. Eligibility is observed type/text/page information; only the Toolbox
assesses and normalizes content. A clean result is a successful observation.
Unknown page numbers form one cohort. No texts are concatenated.

The semantic unit is the **page cohort at discovery**, with targets ordered by
`(reading_order, id)`. The bounded id suffix describes creation membership;
the id is an immutable logical identity, not a binding to current coverage.
Restored elements create a new cohort over the uncovered part of that supplied
subset only. They never reopen or join an earlier committed cohort. The technical partition is separate: SDK count/byte limits
can require several RPCs for one obligation.

The planner selects the cohort as a goal. The executor handles only selected
obligations and their dependency closure. These are ordinary obligations, not
new `DocumentStep` registrations: the existing shared-target rule supplies the
union of document-step prerequisites, including prerequisites that can mutate
input. No future action is prefetched across a predecessor. Before replanning,
remove inapplicable targets from open normalization cohorts and remove empty
cohorts, paired observations and dangling edges. Pruning synchronizes both
target lists and the observation count without renaming a selected goal. Closed
history keeps existing targets even after reclassification; structural removal
prunes nonexistent references and drops an empty cohort/observation.

One cohort is one acceptance/failure boundary. The existing handler snapshots
its input, validates every batch and rechecks context before applying any
result. A later-batch failure applies no prefix. One invalid/oversized target
refuses the entire cohort before dispatch; an invalid observation or definitive later-batch failure leaves every target
unchanged. Counts/messages distinguish nonempty assessed targets from changes;
`norm_fixed` remains set only on changed elements. Normalization remains a non-critical refinement. Technical
retries retain immutable original input and journal identities; they do not
normalize an accepted result a second time. Even clean pages require the
normalization provider. Unavailability follows existing non-critical failure
policy: human-review/degradation warning and non-cacheable delivery, without
local fallback or availability-based omission of goals.

Coverage deduplication considers targets across open cohorts and the exact text
revision recorded after acceptance, including clean results. The paired
`normalize-text-detected` observation stores hashes of attempted input and
assessed output; these are coordination evidence, not RPC fingerprints or a
local prediction. The observation kind now means assessment eligibility, not a
proven textual defect. `norm_fixed` alone cannot establish coverage. Rediscovery
over [B, C] after accepted [A, B] assesses C only; a genuinely changed B gets a
fresh cohort id without reopening history. A failed cohort covers its attempted
input until that input changes. Legacy closed cohorts without revision evidence
retain conservative coverage, preventing a second pass over unproven output.

This versions the default goal granularity, not the manifest wire schema or
capability. Old `normalize-text` obligations already allow multiple targets.
Accepted old manifests/plans retain their ids, dependencies, target sets and
committed results; no blanket invalidation or automatic merging is introduced.
Replanning applies current declarations while preserving justified closed
history. Existing provider/configuration identity rejection still restarts
from source when required. The PDDL bundle/hash and SDK remain unchanged.

## Alternatives and consequences

| Alternative | Decision |
|---|---|
| Per-element remote assessment | Removes prediction but retains one action/RPC/journal slot per element. |
| Coalesce already-planned executor invocations | Retains smaller goals but requires durable group membership and observations across independent checkpoints, per-goal acceptance and changing prerequisites. Avoid adding that execution protocol now. |
| One whole-document obligation | Minimizes actions but enlarges memory and failure/selection scope across all pages. |
| Page cohorts | Chosen: reuse existing multi-target acceptance, constrain selection and failure to one page/discovery cohort, and remove local prediction. |

Dense pages substantially reduce RPCs, planning overhead and journal rows.
Mixed/clean pages send more text than local prediction did; a clean page now
costs a remote assessment. This is an explicit cost of remote ownership, not a
claim of universal latency improvement. Page size is not a memory ceiling:
snapshots and observations scale with cohort content even when RPCs are bounded.
Measured costs and limits are recorded in the qualification report.

The legacy fusion wrapper's local algorithm remains separate #804 debt.
Retention remains #956/#958, compatibility policy #955, and transferring causal
composition into PDDL #934. No per-edge policy, prefetch service or second
planning language is introduced.
