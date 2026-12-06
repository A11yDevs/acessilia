# U3 consolidation after U4

**State** Final U3 candidate for review. No normative approval, runtime or definitive publication.

## Disposition of the four upstream findings

| Finding | Corrected candidate | Check |
| --- | --- | --- |
| U3-INC-01 | Toolbox OpenAPI `:execute` and typed fixtures separate non-terminal `504 operation_wait_timeout`, retained terminal `504 provider_timeout`, and inconclusive query `503 operation_authority_unavailable`. | Check code, terminal flag, case route and original-authority recovery. |
| U3-INC-02 | Toolbox OpenAPI `:execute` explicitly declares `400` and auth-first `401`. | Check legacy conflict stays `400 invalid_input`, durable conflict is versioned, and `401` has no authority or horizon headers. |
| U3-INC-03 | In the Toolbox fixture `auth-invalid-api-key-401`, a rejected GET is `lookup_unavailable_inconclusive`. | Check no proof of original admission or non-admission and no new operation ID. |
| U3-INC-04 | `u4-bindings.candidate.json` references `PUB-ERR-05` for `U4-SCOPE-01`. | Check the Core vector about auth and non-disclosure is present. `PUB-ERR-06` remains available for cancellation arbitration. |

## Consolidation and remaining decisions

The Toolbox U4 Git blobs are the canonical candidate for the wire contract, schemas and HTTP fixtures. The Core U4 blobs are the candidate for roles, interoperability, validators and logical observations. The revised U3 catalogue coordinates them. Each source is available locally at the exact commit and path in [provenance.json](provenance.json); the configured GitHub API returned 404 for both candidate commit objects, so the package uses local Git references. Result reports are preserved byte for byte. Corrected candidate copies have independent digests linked to their pinned origins. The initial U3 and both original workspaces were left intact.

## Architect focal recheck

| Point | Disposition in the candidate | Evidence checked |
| --- | --- | --- |
| A — Operational key | The unique key is `(authority_id, operation_id)` and `task_id` stays bound immutably. The full tuple only correlates and verifies scope. | Updated affected Core text and six fixture identity fields. The cross-task submit oracle preserves non-disclosing `404` and requires zero new admissions, zero original record mutations and zero additional provider calls. This is an expected behavior oracle. |
| B — Retained `503` | Apply typed context before generic availability. A verified terminal `503 provider_unavailable` stays `confirmed_terminal` and forbids automatic retry, failover and implicit polling. A `503 operation_authority_unavailable` with non-authoritative read remains inconclusive. | Compared the two response fixtures, the status flags, OpenAPI responses and the REST text. These checks do not assert production SDK behavior. |
| C — Effective `401` schema | Shared pre-profile auth preserves the strict legacy `detail` envelope and the strict typed `authorization_failed` envelope. | Resolved each endpoint response schema offline. Both envelopes passed on all five routes, and seven incompatible payloads per route were rejected. All 47 HTTP response examples and five compatibility alternatives were validated against their effective route schemas. One remaining fixture models transport loss without a response body. |

The original U4 reports describe their pinned evidence and are historical inputs. The corrected candidate does not change those reports or claim runtime conformance. A bare absence claim remains insufficient if an original attempt can commit later.

Review the [material decision register](decision-register.md) and the [ADR candidate](adr-durable-operations.candidate.md). In particular, preserve legacy cancel shape and unversioned conflict, keep `observe` as the ADR-0040 default, leave storage/workers and the representative configuration open, and keep enforce activation separate from publication. R1/AEP governance does not confer authority over the existing reconciled issues.

[Toolbox U4 evidence](u4-verification.md) records 48 HTTP oracle cases. [Core U4 evidence](core/u4-verification-report.md) records 37 vectors, 31 original HTTP cases and five additional oracle cases. Core records runtime gaps, including candidate durable error classification and journal and checkpoint persistence behavior. Counts describe different evidence sets and must not be added into a durability acceptance total. Package-local checks repeat schema, route/status, binding, and four-finding checks only. Runtime and G07/G08 remain outside this candidate.
