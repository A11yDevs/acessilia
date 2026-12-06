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

- RV-03: corrected by default-off explicit activation, endpoint-absent caller
  regressions, and the dependency/rollout order above; the PR body must match.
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
