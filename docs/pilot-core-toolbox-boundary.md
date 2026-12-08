# Recoverable Core/SDK–Toolbox pilot boundary

Contract reference: `c5f75142383c1b9c0ce7a62aa76cb4a7fa34d298`.
Draft/Proposed, ADR-0040 `observe`; no merge, deployment or release gate is authorized here.

## Activation and supported input path

`TOOLBOX_VERIFY_AUTHORITY=false` is the service default, mapped explicitly into
`ToolboxConfig.verify_authority`. Both production callers (manifest extraction
and text normalization) use that setting. This corrects #1086's earlier
unconditional activation against an undeployed Toolbox identity surface.
Legacy calls do not probe identity or send the placeholder URL as
`X-Acessilia-Expected-Authority-Id`. Their URL correlation is not verified
operational identity and does not qualify them as recoverable pilot traffic.

Enable verification only for a qualified, coordinated pilot with Toolbox #259
deployed and its durable store enabled. The discovery endpoint is authenticated
`GET /v1/operations/authority`, not `/v1/health`. The store discloses an opaque
identity; build/version fields are diagnostic only. Core reserves the operation,
then persists the confirmed identity and submission intent in its existing
SQLite journal before SDK dispatch. Every verified attempt sends
`X-Acessilia-Expected-Authority-Id` and checks the response identity.

The journal persists the selected verification profile. Turning the deployment
setting off affects new legacy operations; it never downgrades a recovered
verified operation, its expected identity, or extraction's verified staging
rules. An unsubmitted legacy reservation may explicitly opt in; an admitted
legacy operation requires explicit reconciliation before changing profile.
Rows predating this profile column are conservatively protected against
silent downgrade, including on read before schema migration. URL/unknown rows
are not silently adopted as verified store identities.

The accepted extraction path is:

1. Stage input through `/v1/artifacts` without operation/task/attempt headers.
   This upload has no recoverable-operation guarantee; an uncertain upload may
   leave an unreferenced content-addressed artifact. #259 deliberately refuses
   identified uploads before admission.
2. Execute an identified capability against that immutable artifact reference
   on the same artifact deployment. The Core journal owns task/slot identity;
   the SDK creates attempt identifiers; Toolbox owns execution and outcomes.
3. Resume with the journal's original operation ID, expected store identity,
   and unchanged input/parameters. Retained inline replay is bounded by
   Toolbox's 64 KiB cap and configured retention; reference-only result replay
   is not implemented by this synchronous pilot.

With verification enabled, an absent/incompatible artifact store, upload
timeout/unavailability, or an independent secondary store cannot silently
switch extraction to direct file submission. These failures propagate.
Legacy unverified extraction retains its existing direct-input fallback.
Text normalization uses its existing bounded inline payload, with verified
identified execution when opted in. Calls without a durable Core registry
have no durable Core resumption guarantee even if an ephemeral context exists.

Do not enable verification to silently adopt legacy rows whose authority is a
URL or unknown. Such rows require explicit operational reconciliation; no
automatic rebinding is implemented.

## Authority-bound cancellation (RV-07)

Cancellation recovers the operation ID, original authority and profile from the
journal, including after restart and after the local waiter has ended. For a
verified operation, a missing/UNKNOWN binding is inconclusive. Authenticated
identity discovery may read configured endpoints to locate that **same**
authority, but only its matching endpoint receives a cancel POST. Both reads
and the POST carry the expected authority and fresh attempt IDs. A refusal or
uncertain POST ends that request; no independent authority receives a fallback
POST. Legacy, unverified callers retain their existing cancellation broadcast.

The actual POST response must confirm the original authority and operation ID.
Task correlation comes from the request context: its `X-Acessilia-Task-Id`,
the original bound authority, the requested operation ID, and the server's
immutable task-scope validation before mutation (wrong task returns a
non-disclosing 404). The strict candidate JSON does not contain `task_id`;
neither a body nor a header echo is required. Any disclosed echo that conflicts
with the request is rejected. Missing/UNKNOWN identity, mismatches, 401, 404,
timeouts and malformed answers produce an inconclusive `failed` cancel result;
they never establish `cancelled`, `finished` or `not_found`, and never erase or
rebind the original journal entry. Conflicting discovery header/body identities
are also refused. `cancel_requested` remains acknowledgement, not cancellation.
A committed `finished` journal state cannot be overwritten by a late cancel.

The SDK requests `X-Acessilia-Operations-Profile: operations.v1-candidate` for
cancellation evidence, requiring its contract version and coherent terminal flag.
The SDK preserves all six lifecycle states (`queued`, `running`, `reconciling`,
`finished`, `failed`, `cancelled`), `terminal`, orthogonal `cancel_requested`,
and `physical_execution` as distinct result dimensions. Its `legacy_state`
projection maps an acknowledged non-terminal state to `cancel_requested` for
the existing job aggregator; terminal outcomes retain their committed state.
Logical terminal results without correlated
`physical_execution=idle|drained` retain conservative unresolved accounting;
`active`, `possibly_active`, or missing physical evidence never release that
reservation. A validated `finished` result stays logically finished in the
cancel result, even while physical accounting remains unresolved. The journal
retains conservative `unresolved`/`cancel_requested` accounting rather than
using lifecycle state or intent alone as physical termination evidence. A
verified retained `failed` outcome can also reconcile with idle/drained evidence;
an inconclusive cancellation has no terminal flag and never clears a reservation.
Terminal reconciliation persists the journal before releasing the in-memory
reservation.

**Serialized Toolbox dependency, pending:** after the current Toolbox developer
finishes, its cancel route/store must enforce canonical
`X-Acessilia-Expected-Authority-Id` **before** mutating `cancel_requested`,
including a store replacement between discovery and POST. The route must also
authenticate and validate immutable task scope before mutation and return the
existing candidate schema, without adding `task_id` to its strict JSON.
Physical reconciliation requires the candidate profile's physical evidence.
Client-side preflight/response checks cannot prevent or undo a wrong-store mutation by a
server lacking the pre-mutation guard. The A-to-B guard regression uses a
simulated server; actual serialized Toolbox HTTP qualification remains pending.

## Integration and rollout order

Toolbox stack: #257 → #258 → #259. #258 and #259 originally had no CI because
the PR trigger excluded their stacked base branches. CI now accepts every PR
base while retaining its existing jobs, assertions and skip rejection.

Core #1084 HEAD `7f75e23a5a34ae85d41f95ce0dbeeee34ef0854d` is an actual Git
ancestor of #1086's reconciled line (`git merge-base --is-ancestor` succeeds).
#1086 includes the journal foundation and supersedes #1084; integrate #1086
once rather than merging/cherry-picking the overlapping implementation twice.
#1085 is also superseded; do not integrate its separate overlapping branch.
The PRs remain open Drafts pending separate review and authorization.

Safe rollout after authorization: deploy #257/#258/#259 code first, preserving
the durable-store opt-out for existing legacy traffic; then deploy #1086 with
verification off. Qualify SQLite >= 3.51.3 in both actual processes and exercise
the authenticated identity surface. In a coordinated maintenance/pilot switch,
enable Toolbox's durable store and Core's verification together for that
traffic. Do not route legacy identified uploads to the durable pilot during
the transition. Production activation must follow the available identity
surface, never precede it. This document does not perform that rollout.

## Reviewer disposition and limits

- RV-03: default-off explicit activation, endpoint-absent caller regressions,
  persisted profile continuity, and the dependency/rollout order above; the PR
  body must distinguish code existence from a qualified deployed Toolbox.
- RV-07: the focal Core/SDK correction adds journal-bound cancellation and
  conservative response/physical evidence validation; the serialized Toolbox
  dependency above remains pending, with no new gate declaration.
- RV-04: remains a documented availability limitation. Verified routing probes
  the first configured endpoint and refuses on mismatch/unconfirmed identity;
  it does not search a secondary for the journal's expected authority. Configure
  the actual bound endpoint first; the artifact pilot requires one deployment.
  No dispatch to a different authority is allowed to mask this limitation.
- RV-05: discovery's real authenticated `409` with a different positive identity
  header is classified as substitution; other failures remain unconfirmed.
- RV-06: SDK debug logs now include probe outcome, confirmed identity and the
  diagnostic fingerprint. The fingerprint never decides authority continuity.

The focal HTTP check lives in Toolbox's
`tests/cross_project/test_core_durable_boundary.py`, using separate fresh Core
processes, the actual journal/SDK, TCP REST, and a real qualified SQLite library.
It observes intent independently at HTTP ingress, checks immutable input,
inline replay without provider reexecution, timeout/resume and physical slot
retention, plus real server-enforced substitution refusal. It is not the full
F0–F11 matrix. Host reboot/power loss, real provider qualification, an async
dispatcher, reference-only replay, and release/default activation remain
unqualified. No new runtime service or infrastructure is introduced.
