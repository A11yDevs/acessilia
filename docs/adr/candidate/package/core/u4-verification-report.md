# U4-Core Contract-Oracle Verification Report (Candidate — Non-Normative)

> **Status: U4 CONTRACT-ORACLE VERIFICATION ONLY (NOT DURABILITY PROOF)**
>
> - **Pinned Baselines:** Core `f5fab9d21ed0ebe6b302b711409fcaf6ae605a99` (`A11yDevs/acessilia`) ↔ Toolbox `47be63e17b362210f15d1ff90801e816a8723891` (`A11yDevs/acessilia-toolbox`).
> - **Inputs Verified:** U3 candidate package (`acessilia-0.3.0-u3-candidate`, `30/30` `SHA256SUMS.txt` verified, `9/9` U2 `SOURCE-SHA256SUMS.txt` verified) and the Core U2 interoperability map (`docs/architecture/u2-interop-map/`).
> - **Scope Boundary:** All 37 Core vectors (`22 PUB-*` + `15 FUT-*`), 6 Draft 2020-12 candidate schemas, `openapi.candidate.yaml`, 11 HTTP fixture bundles (`31` cases), and `5 U4-*` cases were verified strictly as **contract oracles**. No production runtime, persistence engine, definitive contract publication, ADR acceptance, issue mutation, or G07/G08 release gate approval is claimed here.
> - **Machine-Readable Results:** [u4-verification-results.candidate.json](u4-verification-results.candidate.json).

## 1. Architect Conditions and Approved Directives Applied to Core Candidate Map

| Correction / Condition | Where Applied | Verification Summary |
| --- | --- | --- |
| **`FUT-JRN-01` (uncertain commit + early query + later capacity/credential refusal)** | [interop-vectors.md](interop-vectors.md), [future-durable-async-scenarios.candidate.json](fixtures/future-durable-async-scenarios.candidate.json) | Added explicit cases for early authoritative empty query (`404`) while original submit is in flight (`U4-ABS-01`), later capacity (`503`) / credential (`401`) refusal after prior or uncertain admission (`U4-ABS-02` — never settles prior attempt or authorizes a new `operation_id`), and exact original-attempt-only proven pre-admission refusal. |
| **Unique identity per authority + immutable `task_id`** | [contract-inventory.md](contract-inventory.md), [interop-vectors.md](interop-vectors.md), [published-error-and-cancellation-vectors.candidate.json](fixtures/published-error-and-cancellation-vectors.candidate.json), [operation-identity-and-journal-vectors.candidate.json](fixtures/operation-identity-and-journal-vectors.candidate.json), [future-durable-async-scenarios.candidate.json](fixtures/future-durable-async-scenarios.candidate.json) | Scoped identity uniqueness explicitly to `(authority_id, immutable_task_id, operation_id)`; clarified that `X-Acessilia-Task-Id` under a shared deployment key is a lookup scope, not per-tenant auth. |
| **Prior auth (`401` before lookup/scope/hashing/mutation)** | [contract-inventory.md](contract-inventory.md), [interop-vectors.md](interop-vectors.md), `PUB-ERR-05`, `FUT-JRN-01` | Verified both baseline 401 shapes (`authorization_failed` and FastAPI missing-header `detail`) map to `ToolboxAuthenticationError`; enforced zero unauthenticated disclosure of `authority_id`, existence, or horizon. |
| **Core durable commitment (`decision`/`effect`/`progress`)** | [contract-inventory.md](contract-inventory.md), [pending-decisions.md](pending-decisions.md), `PUB-JRN-01..02`, `PUB-LOG-03..04`, `FUT-JRN-02`, `FUT-LOG-02` | Required stable `logical_consumption_id` plus single atomic transaction or provably recoverable commitment of `(decision, effect, progress)`; write failure never confirms acceptance or releases successor steps; read failure never mints a new UUID. |
| **`#908` conditional intersection only** | [README.md](README.md), [contract-inventory.md](contract-inventory.md), [interop-vectors.md](interop-vectors.md), [pending-decisions.md](pending-decisions.md), [contract-validator-boundary-vectors.candidate.json](fixtures/contract-validator-boundary-vectors.candidate.json) | Explicitly scoped Core `#908` to combinations writing/resuming the changed Core logical planning-manifest identity or enforcing outer checkpoint `phase` (`IC-08`); Toolbox operational envelopes never import Core logical authority. |
| **Three-way failure classification (`wait_timeout` vs `retained_terminal_failure` vs `query_failure`)** | [contract-inventory.md](contract-inventory.md), [interop-vectors.md](interop-vectors.md), [pending-decisions.md](pending-decisions.md), `PUB-ERR-03`, `FUT-AUTH-03`, `FUT-LOG-03` | Strictly separated non-terminal wait/poll timeout, authoritative retained terminal failure (`terminal: true`), and failed/non-authoritative lookup (`operation_authority_unavailable`, `authoritative_read: false`, `authority_mismatch`, `401`) without cross-authority failover. |
| **`no-recognition` without relaxing `latex@1`** | [contract-inventory.md](contract-inventory.md), [pending-decisions.md](pending-decisions.md), `PUB-ERR-02`, `FUT-LOG-01`, `FUT-LOG-03` | Verified `tests/fixtures/toolbox-schemas/latex@1.json` rejects `{"latex": ""}` and `{"formulas": []}` (`relax_latex_v1_allowed: false`); semantic no-recognition remains pending approved typed outcome or versioned schema evolution. |
| **Rollback during marker-only window (`T_result < now < T_marker`)** | [interop-vectors.md](interop-vectors.md), [pending-decisions.md](pending-decisions.md), `FUT-AUTH-04`, `FUT-EXP-01` | Added explicit `marker_only_window_rollback_t_result_lt_now_lt_t_marker` scenario requiring marker-window preservation (`410 operation_result_expired`, preserved terminal state, conflict detection), drain past `T_marker`, or explicit refusal without memory-only fallback or re-execution. |
| **Legacy `400` vs versioned `409` conflict compatibility** | [contract-inventory.md](contract-inventory.md), [interop-vectors.md](interop-vectors.md), [pending-decisions.md](pending-decisions.md), `PUB-ID-02`, `PUB-ERR-04`, `FUT-AUTH-01` | Preserved legacy sync `:execute` `400 invalid_input` (`ToolboxInvalidInput`) and isolated versioned candidate durable `:submit` `409 operation_conflict` (distinct from `409 operation_cancelled`) with zero unversioned legacy breakage. |
| **Preserve `ADR-0019`, `ADR-0035`, `ADR-0040`** | All candidate docs and fixtures | Kept all accepted ADRs untouched; preserved `ADR-0019` identifier separation, `ADR-0035` terminal arbitration/slot retention, and `ADR-0040` decision B (`502 provider_output_invalid` ahead of availability, `observe` default, sanitized messages). |

## 2. U3 Candidate Package and Schema/HTTP Verification Summary

| Check | Result | Notes |
| --- | --- | --- |
| `SHA256SUMS.txt` integrity | `30 / 30` OK | Zero digest mismatches. |
| `SOURCE-SHA256SUMS.txt` (U2 provenance) | `9 / 9` OK | Original U2 inputs match pinned digests before U4 corrections. |
| Draft 2020-12 candidate JSON Schemas | `6 / 6` valid | Checked with `Draft202012Validator.check_schema()`. |
| `openapi.candidate.yaml` (OpenAPI 3.1.0) | Loaded & cross-checked | All 31 HTTP cases map to declared routes/statuses; 2 semantic findings recorded below (`U3-INC-01`, `U3-INC-02`). |
| HTTP fixture bundles (`fixtures/http/*.json`) | `11 / 11` bundles valid | `31` unique `case_id`s (`0` duplicates); `30` response bodies schema-validated + `1` transport-loss case. |
| `artifact/latex@1` strict nonempty check | Verified | Valid fixture `document` payloads pass Draft-07 `latex@1.json`; `{"latex": ""}` and `{"formulas": []}` fail strictly. |
| Core U2 structural & cross-reference integrity | `37 / 37` unique vectors | Fixed broken `FUT-LOG-01..FUT-LOG-04` typo in [README.md](README.md) -> `FUT-LOG-01..FUT-LOG-03`. |

## 3. Inconsistencies Found and Disposition

### 3.1 Fixed in Core Candidate Map & Fixtures (This Branch)

- **`U2-FIX-01`:** Corrected non-existent `FUT-LOG-04` reference in [README.md](README.md) to `FUT-LOG-01..FUT-LOG-03`.
- **`U2-FIX-02`..`U2-FIX-10`:** Applied all Architect conditions summarized in Section 1 across the 4 Markdown specifications and 5 `*.candidate.json` fixture files.

### 3.2 Upstream U3/U1 Package Findings (Read-Only Input — Reported for Toolbox/U3 Reconciliation)

| Finding ID | U3 Artifact Location | Contract-Oracle Finding |
| --- | --- | --- |
| `U3-INC-01` | `openapi.candidate.yaml` (`POST /v1/capabilities/{capability_id}:execute`, response `504`) | Conflates non-terminal sync wait timeout with terminal `provider_timeout` under one `(504, provider_timeout)` code; violates 3-way separation (`wait_timeout` vs `retained_terminal_failure` vs `query_failure`). |
| `U3-INC-02` | `openapi.candidate.yaml` (`POST /v1/capabilities/{capability_id}:execute`, `responses`) | Delta view omits explicit `401` (prior auth) and `400` (legacy sync conflict/invalid input) response entries, relying only on prose inheritance. |
| `U3-INC-03` | `fixtures/http/error-discrimination.json#auth-invalid-api-key-401` | Labels `GET /v1/operations/{id}` returning `401` with `prior_operational_state: "any"` as `client_epistemic_state_after: "proven_refused_pre_admission"`. Under `FUT-JRN-01`, a `401` on `GET` or after prior/uncertain admission NEVER settles an earlier attempt or proves non-admission; it must be `lookup_unavailable_inconclusive` / unauthenticated refusal. |
| `U3-INC-04` | `u4-bindings.candidate.json` (`additional_required_u4_cases[id=U4-SCOPE-01].related`) | References `PUB-ERR-06` (ADR-0035 cancel/publication race) instead of `PUB-ERR-05` (prior auth and cross-task scope non-disclosure). |

## 4. Core `f5fab9d2` Execution Results (22 `PUB-*` Vectors)

> Known baseline gaps in Core `f5fab9d2` are reported explicitly as `EXPECTED_BASELINE_GAP_CONFIRMED` and are **never** silently marked compliant.

| Vector ID | Status on Core `f5fab9d2` | Validator / Oracle | Key Evidence |
| --- | --- | --- | --- |
| `PUB-ERR-01` | `PASS` | `transport.raise_for_error` + `FAILOVER_ERRORS` | `(409, operation_cancelled)` -> `ToolboxOperationCancelled`, `in_failover_errors=False`, distinct from availability/contract families. |
| `PUB-ERR-02` | `PASS` | `transport.raise_for_error` + ADR-0040 check | `(502, provider_output_invalid)` -> `ToolboxProviderOutputInvalid(ToolboxContractViolation)`, `in_failover_errors=False`, raw `detail` excluded. |
| `PUB-ERR-03` | `PASS_WITH_DURABLE_CLASSIFICATION_GAP` | `transport.raise_for_error` + `FAILOVER_ERRORS` | Baseline `503`/`504`/generic `502`/`502 provider_execution_failed`/`500 configuration_error` pass published rules. **Durable gap (`#639`):** baseline collapses `503 operation_authority_unavailable` (query outage) and terminal `503 provider_unavailable` into `ToolboxProviderUnavailable` (`FAILOVER_ERRORS`), and `504` wait-timeout/terminal into `ToolboxTimeout` (`FAILOVER_ERRORS`). |
| `PUB-ERR-04` | `PASS` | `transport.raise_for_error` | `(409, provider_not_bound)` -> `ToolboxProviderNotBound`; `(404, operation_cancelled)` -> `ToolboxArtifactNotFound`; candidate durable `409` codes map to bare `ToolboxError` (never `ToolboxOperationCancelled`, never `FAILOVER_ERRORS`). |
| `PUB-ERR-05` | `PASS` | `transport.raise_for_error` | Both 401 variants (`authorization_failed` and FastAPI `Missing or invalid token`) -> `ToolboxAuthenticationError`; `404 operation_not_found` -> `ToolboxOperationNotFound`; `400 invalid_input` -> `ToolboxInvalidInput`. |
| `PUB-ERR-06` | `PASS` | ADR-0035 oracle + `cancel-requested-vs-terminal.json` | Cancel-wins `409 operation_cancelled`, success-first preserves `finished`, `cancel_requested` stays `terminal=false`. |
| `PUB-API-01` | `PASS` | `backend/api/routes/jobs.py`, `download.py` | Public `/api/v1` models and `require_job_access` intact; zero Toolbox `/v1/operations/` exposure. |
| `PUB-ID-01` | `PASS` | `operation_context`/`operation_attempt`/`operation_headers` | `task_id` and `operation_id` immutable; fresh `attempt_id` generated per attempt; canonical JSON key-order equivalent. |
| `PUB-ID-02` | `PASS_WITH_VERSIONED_409_SDK_NOTE` | `transport.raise_for_error` | Legacy `400 invalid_input` -> `ToolboxInvalidInput`; versioned candidate `409 operation_conflict` -> bare `ToolboxError` (not cancellation, not failover) pending `#639`. |
| `PUB-ID-03` | `PASS` | `operation_headers` | `operation_id` preserved across retry with fresh `attempt_id`. |
| `PUB-ID-04` | `PASS` | ADR-0019 pre-handoff oracle + `submit-proven-refusal.json` | Pre-admission `503` explicitly carries `admission_committed=false` + `refusal_stage=pre_admission` (original attempt only). |
| `PUB-JRN-01` | `EXPECTED_BASELINE_GAP_CONFIRMED` | `backend.services.operation_journal.record` | Injected `sqlite3.OperationalError` swallowed with warning instead of blocking submission (`#639`/`#640`). |
| `PUB-JRN-02` | `EXPECTED_BASELINE_GAP_CONFIRMED` | `operation_journal.operation_id` + `OperationRegistry.begin` | Injected `sqlite3.OperationalError` returns `None` and `begin()` mints fresh UUID (`#639`/`#640`). |
| `PUB-JRN-03` | `EXPECTED_BASELINE_GAP_CONFIRMED` | `OperationRegistry.begin` + `acessilia_core.ports.OperationKind` | Active-slot re-entry silently mints second UUID; `OperationKind` lacks `math.recognize` slot (`#639`/`#640`). |
| `PUB-VAL-01` | `PASS` | `Draft202012Validator` + `read_manifest` | Core schema accepts `deferred_reason: "outside-plan"` and `null`; Toolbox `structured-document@1.json` and SDK `read_manifest` reject both; conditional `#908` `$id` collision confirmed. |
| `PUB-VAL-02` | `PASS` | `Draft202012Validator` + `read_manifest` + `ProcessingManifest` | Clean shared structural subset passes Toolbox schema, SDK `read_manifest`, and Core Pydantic model cleanly. |
| `PUB-VAL-03` | `EXPECTED_BASELINE_GAP_CONFIRMED` | `backend.services.job_checkpoint.load` | `load(task_id, "plan")` accepted `plan.json` declaring outer `phase="manifest"` because payload `sha256` matched (conditional `#908` `IC-08` gap). |
| `PUB-VAL-04` | `PASS` | Schema sync + `tests/fixtures/toolbox-snapshot.json` | `accessible_document.schema.json` byte-identical (`f2758a1d...`); pinned snapshot `b1ac9178` has 37 capabilities. |
| `PUB-LOG-01` | `PASS` | `execution.binding.validate_binding` + `json_sha256` | Real historical `job-goals-core-0.3.26.json` preserves canonical digest `cc9387f6...`; `validate_binding` accepts matching plan and raises `ValueError` on mismatched `manifest_sha256`. |
| `PUB-LOG-02` | `CONTRACT_ORACLE_VERIFIED_RUNTIME_PENDING_640` | `PL-01`/`PL-02` boundary oracle | Obsolete target-type and input-context rejection contract defined; runtime enforcement belongs to Core `#640`. |
| `PUB-LOG-03` | `EXPECTED_BASELINE_GAP_CONFIRMED` | `RunCheckpoints.save` + `PL-02` oracle | `RunCheckpoints.save` warns on write errors instead of enforcing atomic/provably recoverable commitment without releasing successors (`#640`). |
| `PUB-LOG-04` | `CONTRACT_ORACLE_VERIFIED_RUNTIME_PENDING_640` | `PL-02` boundary oracle | Multi-consumption per `operation_id` and conflict preservation without overwrite defined; runtime ledger belongs to Core `#640`. |

## 5. Future Scenarios (`15 FUT-*`) and Additional `U4-*` Cases (Contract Oracles Only)

All `15 / 15` `FUT-*` scenarios (`FUT-AUTH-01..04`, `FUT-JRN-01..03`, `FUT-ID-01..03`, `FUT-EXP-01`, `FUT-FLT-01`, `FUT-LOG-01..03`) and all `5 / 5` additional U4 cases (`U4-ABS-01`, `U4-ABS-02`, `U4-SCOPE-01`, `U4-LEGACY-01`, `U4-ERR-01`) passed structural, cross-reference, and Architect-condition contract-oracle verification with status `CONTRACT_ORACLE_PASS_RUNTIME_PENDING`.

**Explicit non-proof statement:** Contract-oracle verification validates schema shapes, semantic invariants, and baseline compatibility only. Real worker/API/persistence-service restarts (`DO-02`), physical concurrency and lease fencing, admission atomicity, `T_result`/`T_marker` expiry and rollback runtime behavior, Core checkpoint fault injection, and real cold-path `math.recognize@1` + complementary replan execution require subsequent implementation and integrated qualification under `Toolbox #255`, `Core #639`, `Core #640`, and `Core #735` (G07/G08).

## 6. Corrected Core Candidate Fixture Provenance (SHA-256)

| File | SHA-256 |
| --- | --- |
| [contract-validator-boundary-vectors.candidate.json](fixtures/contract-validator-boundary-vectors.candidate.json) | `951890e8df0ce218df2f37bf6832008da2f4c7c428e95c518869f680adaa38e5` |
| [future-durable-async-scenarios.candidate.json](fixtures/future-durable-async-scenarios.candidate.json) | `d54a8d7fa5570c52e4a4d3698a22c0e48a41ae3931878d455ae07698dd7eb102` |
| [logical-consumption-and-obsolescence-vectors.candidate.json](fixtures/logical-consumption-and-obsolescence-vectors.candidate.json) | `596bb0b04ad5714b4ae7a076729577e92c24f89540d0c519e0c43d8f4a249a20` |
| [operation-identity-and-journal-vectors.candidate.json](fixtures/operation-identity-and-journal-vectors.candidate.json) | `fff024b5c4063617f3e9af555b387946b4ab9a4f9824a6931f97e1e4eca867a3` |
| [published-error-and-cancellation-vectors.candidate.json](fixtures/published-error-and-cancellation-vectors.candidate.json) | `36d003888120ad44bf956237821c81b35025ff291891b6042466380d723948db` |
