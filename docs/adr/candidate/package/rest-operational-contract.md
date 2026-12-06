# Candidate Specification: Durable Operational REST Contract

> **Status: CANDIDATE PROPOSAL (U4-REVISED) — NOT PUBLISHED, NOT RATIFIED, NOT IMPLEMENTED.**
>
> Baseline: `A11yDevs/acessilia-toolbox@47be63e17b362210f15d1ff90801e816a8723891`.
> Scope: Candidate Toolbox operational REST contract for [Toolbox #255](https://github.com/A11yDevs/acessilia-toolbox/issues/255)
> and [Core #632 (CT-04)](https://github.com/A11yDevs/acessilia/issues/632), incorporating all
> 6 Architect review conditions and approved operational directions (`DO-01`..`DO-08`).
> Preserves accepted [ADR-0019](https://github.com/A11yDevs/acessilia/blob/f5fab9d21ed0ebe6b302b711409fcaf6ae605a99/docs/adr/0019-operation-identifiers-and-cancellation.md),
> [ADR-0035](https://github.com/A11yDevs/acessilia/blob/f5fab9d21ed0ebe6b302b711409fcaf6ae605a99/docs/adr/0035-cancellation-publication-boundary.md),
> and [ADR-0040](https://github.com/A11yDevs/acessilia/blob/f5fab9d21ed0ebe6b302b711409fcaf6ae605a99/docs/adr/0040-provider-output-validation.md) (Decision B, `observe` default).
> Does **not** choose a persistence engine, implement a runtime, accept an ADR, or publish final OpenAPI/schemas.

---

## 1. Scope, Boundaries, and Non-Goals

This proposal defines the candidate REST operational contract (`operations.v1-candidate`) for a
durable asynchronous and identified synchronous operational lifecycle in Acessilia Toolbox,
targeting one representative document-processing slice (`math.recognize@1` as preliminary
preferred candidate; final capability/provider selection and `no-recognition` wire schema remain
pending in `M-08`/`M-09`).

### Ownership Boundaries

- **Toolbox** owns operational admission, the sealed immutable command, execution attempts,
  worker ownership and fencing generations, technical retry eligibility, durable
  cancellation and terminal arbitration, recoverable typed results, retention windows, and
  this public REST contract.
- **Client SDK ([Core #639])** owns HTTP bindings, per-request `attempt_id` generation,
  bounded polling, recovery after ambiguous responses, and typed error mapping without
  inventing new identities or silently failing over across independent authorities.
- **Core ([Core #640])** owns goals, plans, logical state, target/context revisions,
  journaled pre-submission correlation, observation validation, idempotent logical
  application, and explicit replanning. Toolbox never receives workflow authority.

### Explicit Exclusions and Non-Negotiable Guardrails

- **No persistence engine selected (DO-01):** No database, store implementation, or message
  broker is selected here.
- **DO-02 without HA:** Multi-host high availability (HA), automatic multi-host/multi-region
  failover, disaster recovery (DR), permanent volume-loss survival, and distributed
  exactly-once execution are explicitly out of scope.
- **Zero silent fallback to process-local memory:** For capabilities configured with a durable
  operational authority, neither `:submit`, identified `:execute`, `:cancel`, nor `GET` may
  silently fall back to the legacy in-memory `OperationRegistry` or request-owned executor
  when the durable authority is unavailable, misconfigured, or in an unsupported transition
  (DO-04, OP-05).
- **Published baseline preserved:** Legacy calls without `X-Acessilia-Operation-Id`,
  non-durable capabilities, unversioned legacy sync `:execute` conflict responses (`400 invalid_input`),
  unversioned legacy `:cancel` projections, `artifact/latex@1` strict validation (`minLength: 1`),
  and ADR-0040 `observe` default all retain their published baseline contracts.

---

## 2. Authentication, Trust Boundary, and Scope (CT-04)

| Mechanism | Role | Actual Trust Guarantee |
|---|---|---|
| `Authorization: Bearer <TOOLBOX_API_KEY>` | Deployment-level authentication | Checked **strictly BEFORE** any lookup, replay, task-scope matching, command fingerprinting, cancellation, or payload preparation on every operational route (`submit`, `query`, `result`, `cancel`, `execute`). |
| `X-Acessilia-Task-Id` | Immutable logical task scope | Required whenever `X-Acessilia-Operation-Id` is present and on every `query`, `result`, and `cancel` call. Bound **immutably** to `(authority_id, operation_id)` at admission. |

### Normative Identity, Scope, and Auth Rules

1. **Authentication runs strictly prior to query, replay, and cancel:**
   - Every operational route (`POST :submit`, `POST :execute`, `GET /v1/operations/{id}`,
     `GET /v1/operations/{id}/result`, `POST /v1/operations/{id}:cancel`) MUST verify
     `Authorization: Bearer <TOOLBOX_API_KEY>` before consulting operational storage,
     evaluating `task_id` scope, computing a command fingerprint, or mutating cancellation.
   - An unauthenticated or invalid-key `401` response MUST NOT disclose whether `operation_id`
     exists, which `task_id` owns it, or what state it is in, and **NEVER proves absence** of
     the operation.
2. **Unique `operation_id` per `authority_id` with immutable `task_id`:**
   - Within one `authority_id`, `operation_id` uniquely identifies **at most one** operation
     record, keyed by `(authority_id, operation_id)`.
   - Its owning `task_id` is **immutable** once bound at admission and cannot be reassigned or
     forked into a second operation under the same `operation_id`.
   - Any `GET /v1/operations/{id}`, `GET /v1/operations/{id}/result`,
     `POST /v1/operations/{id}:cancel`, or `POST :submit` / identified `POST :execute` replay
     carrying a different `X-Acessilia-Task-Id` for an already-retained `operation_id` MUST
     return **non-disclosing `404 operation_not_found`** (byte-identical in structure to an
     unknown-ID `404`), with zero mutation, zero disclosure of the owning task/state, and
     **never** admitting a second operation under that `operation_id`.
3. **Not multi-tenant or per-user authentication:**
   - `TOOLBOX_API_KEY` is a single deployment-shared secret. This contract does **not** claim
     per-user authorization or cryptographic tenant isolation; task scoping relies on callers
     within the trusted Core-to-Toolbox deployment boundary sending their own `task_id`.
4. **Baseline `401` asymmetry (`R-06`):**
   - At baseline `47be63e1` (`src/acessilia_toolbox/api/auth.py`), an omitted `Authorization`
     header returns `401` with `{"detail": "Missing or invalid token"}` whereas an invalid
     key returns `401` with `{"code": "authorization_failed", "message": "Invalid API key"}`.
   - Harmonizing both variants to `ErrorResponse` (`code: "authorization_failed"`) on
     operational endpoints is tracked under `R-06`/`M-04`; baseline fixtures document both.

---

## 3. Identity Separation and Durable Command Fingerprint Model

A core invariant of Toolbox #255 and ADR-0019 is strict separation of logical, transport,
execution, ownership, and authority identities.

| Identity | Wire Location / Format | Owner | Lifecycle / Mutability | In Command Fingerprint? | Purpose |
|---|---|---|---|---|---|
| `authority_id` | Response header `X-Acessilia-Authority-Id` and body field `authority_id` (opaque stable deployment ID) | Toolbox deployment | Stable across API/worker/persistence restarts for one durable operational store | Scopes unique record key `(authority_id, operation_id)` | Distinguishes the operational authority from HTTP endpoints, artifact backends, and caches (CT-04); prevents silent cross-authority failover |
| `operation_id` | Header `X-Acessilia-Operation-Id` (submit/execute) or path `{operation_id}` (query/result/cancel); `^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$` | Core | Unique per `authority_id`; immutable across all HTTP retries, cross-mode replays, and operational attempts of one logical invocation | Record key (not hashed inside command body) | Stable identity of one logical remote operation |
| `task_id` | Header `X-Acessilia-Task-Id` (`^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$`) | Core | **Immutable** once bound to `(authority_id, operation_id)` at admission | Bound scope attribute on record | Task ownership scope and non-disclosure boundary |
| `attempt_id` | Header `X-Acessilia-Attempt-Id`; `^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$` | Client SDK | Fresh UUID per HTTP request (including retries, polls, and cancels) | **NO** | Correlates one HTTP transport attempt only (ADR-0019 preserved unchanged) |
| `execution_attempt_id` / `execution_attempt_number` | Response body (`attempt.execution_attempt_id`, `attempt.execution_attempt_number >= 0`: `0` while queued, `>= 1` once acquired) | Toolbox | Incremented/minted ONLY when Toolbox starts a new provider execution attempt (never on HTTP retry or result redelivery) | **NO** | Separates provider re-execution from HTTP retries and cached result redelivery |
| `ownership_generation` | Response body (`attempt.ownership_generation >= 0`: `0` while queued, `>= 1` once acquired; monotonic integer per operation) | Toolbox | Strictly incremented on every atomic conditional worker acquisition | **NO** | Fencing token rejecting stale worker renewals, accounting mutations, and late terminal commits (DO-06) |
| `worker_id` | Internal / optional sanitized diagnostic opaque token (never a high-cardinality metric label) | Toolbox | Ephemeral per worker process instance | **NO** | Distinguishes worker instances during ownership acquisition and drain accounting |
| `command_fingerprint` | Private internal canonical SHA-256 digest (never exposes raw input bytes) | Toolbox | Computed and sealed once before admission commit; immutable thereafter | **IS** the sealed command digest | Detects identical replay vs conflicting command without mutating the admitted record |

### Sealed Normalized Command Fingerprint (Durable Profile ONLY)

1. **Scoped strictly to the durable profile:**
   - The normalized cross-mode command fingerprint applies **ONLY** within the durable
     operational profile for durable-enabled capabilities (`M-05`).
   - Legacy non-durable `:execute` and `artifact.store` calls keep their baseline
     `docs/operation-identity.md` rules completely unchanged (including distinguishing routes
     and treating `upload` and `artifact_id` as distinct).
2. **Immutable `artifact_id` required in BOTH modes (`:submit` and identified durable `:execute`):**
   - Cross-mode replay equivalence (`:submit` <-> identified durable `:execute`) requires an
     immutable content-addressed `artifact_id` (`sha256:<64-hex>`, with bare 64-hex
     canonicalized to `sha256:<64-hex>`) in **both** modes.
   - Raw multipart uploads are **not** declared equivalent to `artifact_id` references and are
     deferred on `:submit` (`M-01`/`M-05`).
3. **Included in the sealed canonical command:**
   - Normalized logical command route (`"capability.invoke"`, shared strictly between durable
     `:submit` and identified durable `:execute`).
   - Resolved capability binding (`capability_id`, resolved `capability_version`, and
     `manifest.binding_data()`).
   - Resolved semantic provider binding (provider `id`, `version`, immutable configuration
     digest; defaults resolved **before** sealing and pinned across retries/restarts).
   - Canonical immutable input `artifact_id` (`sha256:<64-hex>`).
   - Effective parameters (parsed under strict REST parameter JSON policy: unique keys, finite
     numbers, UTF-8, max depth 64; canonicalized with sorted keys).
   - Effective `language` and `no_cache` (including defaults `language = "pt-BR"`, `no_cache = false`).
4. **Explicitly EXCLUDED from `command_fingerprint`:**
   - **Wait / synchronous wait parameters (`espera`):** sync waiter timeout/deadline/budget,
     wait hints, and client polling intervals.
   - **Transport & operational attempt metadata (`attempt`):** `X-Acessilia-Attempt-Id`
     (`attempt_id`), `execution_attempt_id`, `execution_attempt_number`.
   - **Ownership / fencing / worker metadata (`posse`):** `ownership_generation`, `worker_id`,
     `lease_expires_at`.
   - Transport mode (`:submit` vs `:execute`), `X-Acessilia-Operations-Profile`,
     `X-Acessilia-Expected-Authority-Id`, timestamps, and Core planning manifests/goals/obligations.

---

## 4. Common Operational Authority and Versioned Profile Separation (DO-04)

For any capability enabled for durable operations (preliminary candidate: `math.recognize@1`):

1. **Single authoritative record:** Both `POST /v1/capabilities/{capability_id}:submit` (async)
   and identified `POST /v1/capabilities/{capability_id}:execute` (sync, carrying
   `X-Acessilia-Operation-Id` + `X-Acessilia-Task-Id`) read and write the **same** durable
   operational record uniquely keyed by `(authority_id, operation_id)` with immutable `task_id`.
2. **Bidirectional cross-mode replay (with `artifact_id` in both modes):**
   - **Async -> Sync:** An operation admitted via `:submit` can be joined by an identified
     durable `:execute` carrying the same `(task_id, operation_id)` and canonical command
     (`artifact_id`), returning baseline `200 ExecutionResponse` on `finished` (or the
     authoritative terminal error / `504 operation_wait_timeout` if sync wait elapses) without
     re-executing the provider.
   - **Sync -> Async:** An operation admitted via identified durable `:execute` (with
     `artifact_id`) can be observed via `GET /v1/operations/{id}`, `GET /v1/operations/{id}/result`,
     `POST /v1/operations/{id}:cancel`, or an identical `POST :submit` replay (`200 OK`,
     `deduplicated: true`) without spawning a second provider execution.
3. **Versioned profile negotiation (`X-Acessilia-Operations-Profile: operations.v1-candidate`):**
   - **Legacy unversioned routes (`:execute` and `:cancel` without `X-Acessilia-Operations-Profile`):**
     - `:execute` command conflict preserves baseline **`400 invalid_input`**!
     - `:cancel` returns strict baseline **`LegacyOperationCancelResponse`**
       (`{operation_id, state in [running, cancel_requested, cancelled, finished, failed], cancel_requested}`,
       `extra="forbid"`, **zero** new state labels like `queued`/`reconciling`, **zero** extra fields)!
   - **Versioned durable profile (`X-Acessilia-Operations-Profile: operations.v1-candidate`, and implicitly on new durable endpoints `:submit`, `GET /v1/operations/{id}`, `GET /v1/operations/{id}/result`):**
     - Command conflict returns **`409 operation_conflict`** (`M-03`) without mutating the retained record.
     - `:cancel` returns versioned **`OperationCancelResponse`** with strictly orthogonal
       `state in [queued, running, reconciling, finished, failed, cancelled]` + `cancel_requested: boolean` + `terminal: boolean`.
4. **Zero silent memory fallback:** If the durable authority is unavailable, misconfigured, or
   in an unsupported rollout/rollback transition, BOTH `:submit` and identified `:execute` (and
   `GET` / `:cancel`) MUST fail explicitly (`503 operation_authority_unavailable` or
   `500 configuration_error`) and MUST NEVER fall back to the legacy process-local in-memory
   `OperationRegistry` or request-owned execution.
5. **No silent cross-authority failover (DO-02 without HA):** Clients MAY retry transport
   failures against replicas backed by the **same** `authority_id`, but MUST NEVER silently
   fail over an identified operation to an independent `authority_id` or an unupgraded
   memory-only replica. Sending `X-Acessilia-Expected-Authority-Id` enforces explicit
   `409 authority_mismatch` rejection if routed to a different authority.

---

## 5. State Model: Operational States vs Client Epistemic States

### 5.1 Authoritative Operational Dimensions (Server-Owned)

| Dimension | Wire Field | Allowed Values | Normative Meaning |
|---|---|---|---|
| **Lifecycle state** | `state` | `queued`, `running`, `reconciling`, `finished`, `failed`, `cancelled` | Authoritative operational phase/outcome. Terminal set: `{finished, failed, cancelled}`. Non-terminal set: `{queued, running, reconciling}`. **Strictly orthogonal to `cancel_requested`.** |
| **Cancellation condition** | `cancel_requested` | `boolean` (`true` / `false`) | Persisted orthogonally to `state`. Survives restarts, lease expiry, and reconciliation. `true` suppresses new worker acquisitions/retries, but is **not** proof that physical provider computation stopped or that cancellation won terminal arbitration. |
| **Result availability** | `result_availability` | `pending`, `available`, `withheld_cancelled`, `none_failed`, `expired` | Whether the typed output payload is retrievable at `GET /v1/operations/{id}/result`. Transitioning `available -> expired` NEVER mutates `state` (`finished` remains `finished` through `T_marker`). |
| **Physical drain status** (optional diagnostic) | `physical_execution` | `idle`, `active`, `possibly_active`, `drained` | Reflects DO-03 physical/possibly-active accounting. `possibly_active` indicates an expired lease or acknowledged cancel whose upstream call has not confirmed termination; capacity remains charged until `drained`. |

### 5.2 Compatible `:cancel` Projection Table (Legacy SDK vs Versioned Durable Profile)

| Internal Durable `(state, cancel_requested)` | Versioned Profile `:cancel` (`operations.v1-candidate`) | Legacy Unversioned `:cancel` (`OperationCancelResponse`, `extra="forbid"`) | Notes |
|---|---|---|---|
| `queued` -> arbitrated `cancelled` (`cancel_requested=true`) | `state: "cancelled"`, `cancel_requested: true`, `terminal: true` | `state: "cancelled"`, `cancel_requested: true` | Immediate terminal arbitration without worker lease; zero new labels to legacy SDK |
| `running`, `cancel_requested=true` (non-terminal) | `state: "running"`, `cancel_requested: true`, `terminal: false` | `state: "cancel_requested"`, `cancel_requested: true` | Non-terminal acknowledgement; physical slot stays accounted (DO-03, ADR-0035) |
| `reconciling`, `cancel_requested=true` (non-terminal) | `state: "reconciling"`, `cancel_requested: true`, `terminal: false` | `state: "cancel_requested"`, `cancel_requested: true` | **Legacy SDK NEVER receives `"reconciling"` or extra fields!** |
| `queued`, `cancel_requested=true` (edge case if non-terminal) | `state: "queued"`, `cancel_requested: true`, `terminal: false` | `state: "cancel_requested"`, `cancel_requested: true` | **Legacy SDK NEVER receives `"queued"` or extra fields!** |
| `cancelled`, `cancel_requested=true` (terminal) | `state: "cancelled"`, `cancel_requested: true`, `terminal: true` | `state: "cancelled"`, `cancel_requested: true` | Idempotent terminal confirmation |
| `finished`, `cancel_requested=false` (committed first) | `state: "finished"`, `cancel_requested: false`, `terminal: true` | `state: "finished"`, `cancel_requested: false` | ADR-0035: committed `finished` survives later cancel |
| `failed`, `cancel_requested=false` (committed first) | `state: "failed"`, `cancel_requested: false`, `terminal: true` | `state: "failed"`, `cancel_requested: false` | ADR-0035: committed `failed` survives later cancel |

### 5.3 Client Epistemic (Knowledge) States — Distinct from Operational States

**Invariant:** `admission_uncertain`, `lookup_unavailable_inconclusive`, and
`attempt_refused_pre_admission` are **caller knowledge states**, NEVER operational states in
the Toolbox record.

| Client Epistemic State | How Entered | What Is Known About the Operation | Permitted Client Action | Forbidden Client Action |
|---|---|---|---|---|
| `pre_submit` | Core journal persisted `(task_id, operation_id, command_ref, authority_id)` before first HTTP request | Not yet sent | Send `submit` (or identified `execute`) with fresh `attempt_id` | Submitting without recoverable Core journal correlation |
| `attempt_refused_pre_admission` | Authoritative Toolbox returned a structured pre-admission refusal (`admission_committed: false`, `refusal_stage: "pre_admission"`) for **THIS HTTP attempt** | **THIS HTTP attempt** did not write. **Only** proves non-admission of the *operation* if THIS was the sole initial attempt and no earlier uncertain attempt could still commit. | If no prior uncertain attempt exists, fix input or wait for capacity per Core policy; if an earlier attempt was `admission_uncertain`, **stay `admission_uncertain`** and keep reconciling the original `operation_id`! | Treating refusal of a retry attempt (or any `400`/`401`) as proof of absence of an earlier uncertain or admitted operation |
| `attempt_refused_conflict` | `409 operation_conflict` (versioned profile) or `400 invalid_input` (legacy `:execute`) for a conflicting command against an existing retained record | Existing operation IS retained under a different sealed command; THIS conflicting attempt was rejected without mutating it | Do not mutate or retry conflicting payload under this `operation_id`; Core decides whether a new `operation_id` is authorized for different work | Treating conflict as absence or modifying the retained operation |
| `admission_uncertain` | Network drop, client timeout, proxy `502`/`504`, `503` without `admission_committed: false`, OR an authoritative `404` empty snapshot while the original attempt may still commit | Original submission **may or may not** have committed (or may still commit late) | Preserve original `(authority_id, task_id, operation_id)`, mint fresh `attempt_id`, reconcile via `GET /v1/operations/{id}` or bounded identical replay on the same `authority_id` | Minting a new `operation_id`; treating `404`/`400`/`401`/later-attempt refusal as proof of absence; failing over to another authority |
| `confirmed_admitted` | `202 Accepted` / `200 OK` replay / authoritative `200` `GET /v1/operations/{id}` / `504 operation_wait_timeout` (`terminal: false`) | Record durably persisted on `authority_id` | Bounded polling via `GET /v1/operations/{id}`, fetch `/result` when `finished`, or call `:cancel` | Re-executing with a different command under same `operation_id`; treating `operation_wait_timeout` as terminal failure |
| `lookup_unavailable_inconclusive` | `GET /v1/operations/{id}` or `/result` failed with `503 operation_authority_unavailable` (`authoritative_read: false`), read timeout, transport error, `401`, `400`, `409 authority_mismatch`, wrong-authority `404`, or empty-snapshot `404` without settlement proof | Operational state **unknown** | Retry bounded read against same `authority_id` with fresh `attempt_id` (or fix auth/headers); if budget exhausted, return explicit unresolved outcome to Core | Treating `503`/`401`/`400`/unsettled `404` as proof of absence; minting new `operation_id`; blind re-submission |
| `confirmed_terminal` | Authoritative response reported `state in {finished, failed, cancelled}` (`terminal: true`) | Authoritative terminal outcome committed | Retrieve result (if `finished` & `available`), propagate typed outcome (`409 operation_cancelled`, `502 provider_output_invalid`, retained `504 provider_timeout`, etc.) to Core | Automatic retry/failover on `cancelled`, `provider_output_invalid`, or `operation_outcome_uncertain` |
| `expired_or_forgotten` | `410 operation_result_expired` (`T_result < now < T_marker`), or post-horizon `404` (`submitted_at < earliest_retained_at`) | Result or marker no longer retrievable; historical execution may have occurred | Surface explicit expiry to Core workflow for explicit decision | **Automatic re-execution** or payload resurrection under either original or fresh `operation_id` (DO-05) |

---

## 6. Endpoint Contracts: Events, Transitions, Responses, and Errors

All operational endpoints enforce `Authorization: Bearer <TOOLBOX_API_KEY>` **before** lookup,
replay, task-scope checks, or cancellation (unless `TOOLBOX_ALLOW_UNAUTHENTICATED=1` in local
dev). All authenticated durable operational responses include `X-Acessilia-Authority-Id`.

### 6.1 Submit — `POST /v1/capabilities/{capability_id}:submit`

Required headers: `X-Acessilia-Task-Id`, `X-Acessilia-Operation-Id`.
Recommended header: `X-Acessilia-Attempt-Id` (fresh per HTTP attempt).
Optional headers: `X-Acessilia-Expected-Authority-Id`, `X-Acessilia-Operations-Profile` (`:submit` implicitly uses `operations.v1-candidate`).
Input body: JSON `OperationSubmitRequest` requiring immutable `artifact_id` (`M-01`/`M-05`).

**Post-persistence confirmation invariant:** `202 Accepted` MUST NOT be emitted until (a) the
sealed canonical command and initial `queued` state are durably committed under DO-02, AND
(b) the referenced immutable input artifact is verified present and protected against collection.

| Event / Scenario | Prior State | Transition | HTTP | Code / Schema | Semantics |
|---|---|---|---|---|---|
| Missing or invalid API key | Any | None | `401` | `authorization_failed` (see `R-06` baseline note) | Checked **first**; zero disclosure; **NEVER proves absence** |
| Missing/malformed headers or invalid parameters JSON | Any | None | `400` | `invalid_input` (`admission_committed: false`, `refusal_stage: "pre_admission"`) | Refuses **THIS attempt** only; **NEVER proves absence** of an earlier uncertain/admitted operation |
| Unknown capability/version, provider, or input `artifact_id`; unsupported media type | Any | None | `404` / `415` | `capability_not_found` / `provider_not_found` / `artifact_not_found` / `unsupported_media_type` | Refuses **THIS attempt** before admission; does NOT settle an earlier uncertain attempt |
| Provider not bound or `Expected-Authority-Id` mismatch | Any | None | `409` | `provider_not_bound` / `authority_mismatch` | Refuses **THIS attempt** before admission |
| Durable authority misconfigured | Any | None | `500` | `configuration_error` | Explicit failure; **zero silent memory fallback** |
| Authority unavailable or capacity exhausted **strictly before** commit attempt | Any | None | `503` | `operation_authority_unavailable` (`admission_committed: false`, `refusal_stage: "pre_admission"`) + `Retry-After` | Proves **THIS attempt** did not write; **NEVER settles an earlier uncertain attempt**; zero memory fallback |
| Fresh valid submission durably committed | Absent | `None -> queued` | `202` | `OperationSubmitResponse` (`state: "queued"`, `deduplicated: false`, `execution_attempt_number: 0`, `ownership_generation: 0`, `Location`) | Confirmed post-persistence admission |
| Commit uncertainty (timeout/disconnect/store error during commit, proxy `502`/`503`/`504`) | Unknown | Unknown | `503`/`504`/drop | `operation_authority_unavailable` (`admission_committed: "unknown"`) or transport loss | `admission_uncertain`; preserve `(authority_id, task_id, operation_id)`, mint fresh `attempt_id`, reconcile |
| Identical replay (active or terminal within `T_marker`, including `T_result < now < T_marker`) | Retained (same `task_id` & fingerprint) | None | `200` | `OperationSubmitResponse` (`deduplicated: true`, current `state`, `cancel_requested`, `result_availability`) | Idempotent observation; zero extra provider execution; never resurrects expired result |
| Conflicting command (same `task_id` + `operation_id`, different fingerprint) | Retained | None (original untouched) | `409` | `operation_conflict` (`reason: "command_fingerprint_mismatch"`, versioned durable profile `M-03`) | Refuses conflicting attempt without mutating original record |
| `operation_id` already owned by a **different** immutable `task_id` | Retained under other `task_id` | None | `404` | `operation_not_found` (non-disclosing) | Unique `operation_id` per `authority_id`; **NEVER** creates a second operation or discloses owner |

### 6.2 Query — `GET /v1/operations/{operation_id}`

Required headers: `X-Acessilia-Task-Id`. Recommended: `X-Acessilia-Attempt-Id`. Optional: `X-Acessilia-Expected-Authority-Id`.
Control-plane reads MUST NOT compete for provider execution slots.

- `401` (`authorization_failed` — checked **first**): zero disclosure, **never proves absence**.
- `400` (`invalid_input` — malformed headers/ID): rejects THIS query only, **never proves absence**.
- `409` (`authority_mismatch`): wrong authority, not absence.
- `200 OK` (`OperationStatusResponse`): authoritative snapshot separating `state` (`queued | running | reconciling | finished | failed | cancelled`), orthogonal `cancel_requested`, `result_availability` (`pending | available | withheld_cancelled | none_failed | expired`), `physical_execution`, `attempt`, `retention`, and sanitized `error`. During `T_result < now < T_marker`, `state` **stays `finished`** while `result_availability` is `"expired"`.
- `404` (`operation_not_found`, `details: {authority_id, earliest_retained_at}`): unknown ID, wrong `task_id` (non-disclosing), or purged past `T_marker`. **Even within the retention window, an authoritative `404` is ONLY an empty snapshot at read time (Section 8.1)!**
- `500` (`configuration_error`): misconfigured durable authority; zero memory fallback.
- `503` (`operation_authority_unavailable`, `details: {authority_id, authoritative_read: false}`): `lookup_unavailable_inconclusive`; strictly distinct from `504 operation_wait_timeout` and terminal `504 provider_timeout`; zero memory fallback.

### 6.3 Result — `GET /v1/operations/{operation_id}/result`

- `401` / `400` / `404` / `409 authority_mismatch` / `500 configuration_error` / `503 operation_authority_unavailable`: same auth-first, non-disclosing, and non-proof rules as Query.
- `409 operation_not_ready`: operation is non-terminal (`queued`, `running`, `reconciling`). Distinct from `409 operation_cancelled`.
- `200 OK` (`OperationResultResponse`): terminal `finished` within `T_result`; pure read (zero provider calls); returns persisted typed output (preserving strict `artifact/latex@1` non-empty invariant) and provenance.
- `410 operation_result_expired`: terminal `finished` with `T_result < now < T_marker` (`details: {operation_id, authority_id, state: "finished", result_expired_at, marker_expires_at}`). **NEVER authorizes automatic re-execution or payload resurrection.**
- `409 operation_cancelled`: winning cancellation (ADR-0035, Core #1003). Never retry/failover/fallback; already-started artifact/cache writes are not rolled back.
- `502 provider_output_invalid`: invalid provider output under ADR-0040 `enforce` (Decision B). Never auto-retry/failover/resend/fallback. Distinct from `409 operation_cancelled`, `500 configuration_error`, and `503`.
- `409 operation_outcome_uncertain`: unresolved/non-repeatable uncertainty (`M-11`). Not proof of non-execution; never blind retry.
- `504 provider_timeout` / `502 provider_execution_failed` / `503 provider_unavailable` (with `details.terminal: true`, `details.state: "failed"`): **retained terminal failures**, strictly distinct from non-terminal sync wait timeout (`504 operation_wait_timeout`) and transient lookup outage (`503 operation_authority_unavailable`).

### 6.4 Cancel — `POST /v1/operations/{operation_id}:cancel`

- Auth (`401`) checked **strictly BEFORE** lookup, task-scope check, or cancellation mutation.
- Persists `cancel_requested = true` orthogonally without requiring a worker lease; survives API restart, worker loss, lease expiry, and persistence restart with intact media.
- `queued` -> atomic conditional commit `queued -> cancelled` (`terminal: true`).
- `running` / `reconciling` -> persists `cancel_requested = true` (non-terminal; suppresses new acquisitions/retries; physical capacity stays accounted per DO-03 until drain; no rollback of already-started writes per ADR-0035).
- Already terminal (`finished` / `failed` / `cancelled`) -> leaves committed terminal outcome intact (ADR-0035).
- **Compatible projection (Section 5.2):**
  - Unversioned legacy SDK callers (no `X-Acessilia-Operations-Profile`) receive strictly `LegacyOperationCancelResponse` (`{operation_id, state in [running, cancel_requested, cancelled, finished, failed], cancel_requested}`, `extra="forbid"`, **ZERO** `queued`/`reconciling` labels, **ZERO** extra fields).
  - Versioned durable profile callers (`X-Acessilia-Operations-Profile: operations.v1-candidate`) receive `OperationCancelResponse` (`state in [queued, running, reconciling, finished, failed, cancelled]`, orthogonal `cancel_requested: boolean`, `terminal: boolean`, `authority_id`, `physical_execution`).

### 6.5 Identified Synchronous Execution — `POST /v1/capabilities/{capability_id}:execute` (DO-04)

For a durable-enabled capability when `X-Acessilia-Operation-Id` + `X-Acessilia-Task-Id` are present:

- Auth (`401`) runs strictly first; `operation_id` is unique per `authority_id` with immutable `task_id` (wrong `task_id` -> non-disclosing `404 operation_not_found`).
- Uses normalized cross-mode command fingerprint ONLY in the durable profile with immutable `artifact_id` in both modes (excluding wait/attempt/ownership).
- On terminal `finished` within `T_result`: returns baseline `200 ExecutionResponse` + additive `X-Acessilia-Authority-Id`.
- On command conflict:
  - **Without `X-Acessilia-Operations-Profile` (legacy):** preserves baseline **`400 invalid_input`**!
  - **With `X-Acessilia-Operations-Profile: operations.v1-candidate`:** returns **`409 operation_conflict`** (`M-03`)!
- On sync wait budget expiry while the durable operation remains non-terminal (`queued`/`running`/`reconciling`):
  - Returns **`504 operation_wait_timeout`** (`details: {operation_id, authority_id, state, terminal: false, wait_timed_out: true}`), **strictly distinct** from retained terminal failure (`504 provider_timeout`, `details.terminal: true`, `details.state: "failed"`) and from query outage (`503 operation_authority_unavailable`, `details.authoritative_read: false`)! The operation stays admitted and active; caller polls `GET /v1/operations/{operation_id}` using the SAME `operation_id`.
- On replay during `T_result < now < T_marker`: returns **`410 operation_result_expired`** — NEVER re-executes or resurrects the expired payload!
- On durable authority outage or unsupported rollout/rollback transition: returns **`503 operation_authority_unavailable`** (or `500 configuration_error`) — **ZERO silent fallback to process-local memory!**

---

## 7. Error Discrimination Matrix (ADR-0035, ADR-0040, Core #1003)

Consumers MUST classify errors by the `(HTTP status, error.code)` pair and structured `details` flags (`terminal`, `authoritative_read`, `admission_committed`, `wait_timed_out`) — never by HTTP status alone or free-text `message`.

| HTTP | `error.code` | Category | Distinct From | Auto HTTP Retry? | Auto Re-exec / Failover / Fallback? | Basis |
|---|---|---|---|---|---|---|
| `409` | `operation_cancelled` | Intentional terminal logical cancellation | `provider_output_invalid`, `operation_conflict`, `operation_not_ready`, `provider_unavailable` | **NO** | **FORBIDDEN** | ADR-0019, ADR-0035, Core #1003 |
| `502` | `provider_output_invalid` | Provider output contract violation (`enforce` mode; `observe` stays default) | `operation_cancelled`, `configuration_error`, `provider_execution_failed`, `provider_unavailable`, semantic `no-recognition` (`M-08`) | **NO** | **FORBIDDEN** (ADR-0040 Decision B) | ADR-0040 |
| `500` | `configuration_error` | Authority/runtime/validation misconfiguration | `provider_output_invalid`, `operation_authority_unavailable` | **NO** | **FORBIDDEN** (zero memory fallback) | DO-04, ADR-0040 |
| `504` | `operation_wait_timeout` | **Non-terminal** sync waiter timeout on `:execute` (`details.terminal: false`, `wait_timed_out: true`) | **Retained terminal `504 provider_timeout`** (`terminal: true`) and **query `503 operation_authority_unavailable`** | Poll `GET /v1/operations/{id}` with same `operation_id` | **FORBIDDEN** to mint new `operation_id` | DO-04, U4 |
| `504` | `provider_timeout` | **Retained terminal** timeout failure (`details.terminal: true`, `state: "failed"`) | Non-terminal `504 operation_wait_timeout` and query `503` | **NO** | Core workflow decision only | DO-06, U4 |
| `503` | `operation_authority_unavailable` | Durable authority outage / query failure (`authoritative_read: false`) / pre-admission refusal (`admission_committed: false`) / rollback refusal | `404`, `504 operation_wait_timeout`, terminal `503 provider_unavailable` | Bounded read/reconcile on **same `authority_id`** only | **FORBIDDEN** (zero memory fallback, zero cross-authority failover) | DO-02, DO-04 |
| `503` | `provider_unavailable` | Terminal provider unavailability (`terminal: true`) or pre-admission capacity | Query outage `operation_authority_unavailable`, `operation_cancelled`, `provider_output_invalid` | **NO** for a retained terminal outcome. Evaluate only a verified pre-admission refusal under Section 8.2 | **NO** for retained terminal failure. No implicit retry, failover or polling. | DO-06 |
| `502` | `provider_execution_failed` | Provider reached and failed terminally (`terminal: true`) | `provider_output_invalid`, `503` | **NO** | Core workflow decision only | Baseline `transport.py` |
| `409` / `400` | `operation_conflict` (versioned) / `invalid_input` (legacy `:execute`) | Command conflict on retained `(authority_id, operation_id)` | `operation_cancelled`, malformed request `400` | **NO** | **FORBIDDEN** (original record untouched) | Invariant 2, `M-03` |
| `409` | `operation_not_ready` | `/result` called while non-terminal | `operation_cancelled`, failure | Poll `GET /v1/operations/{id}` | **NO** | `M-04` |
| `409` | `operation_outcome_uncertain` | Unresolved / non-repeatable terminal uncertainty (`terminal: true`, `state: "failed"`) | Proven non-execution, `503`, `operation_cancelled` | **NO** | **FORBIDDEN** | Invariant 11, `M-11` |
| `409` | `authority_mismatch` | Target endpoint has a different `authority_id` | `404` | Route to original `authority_id` | **FORBIDDEN** on wrong authority | CT-04, DO-04 |
| `410` | `operation_result_expired` | Terminal `finished` payload purged during `T_result < now < T_marker` | `404`, `failed` (`state` remains `finished`) | **NO** | **FORBIDDEN** (no auto-reexecution / no resurrection) | DO-05 |
| `401` | `authorization_failed` (or baseline missing-header `401`) | Auth failure checked **before** query/replay/cancel | Does **NOT** prove absence | **NO** | **NO** | CT-04, `R-06` |
| `400` | `invalid_input` | Malformed request/headers/parameters | Does **NOT** prove absence of operation | **NO** | **NO** | ADR-0019 |
| `404` | `operation_not_found` | Empty snapshot (unknown, wrong `task_id`, or purged past `T_marker`) | **NOT standalone proof of absence** (Section 8.1) | Reconcile / check settlement | **FORBIDDEN** without settlement proof | ADR-0019, DO-05, U4 |

---

## 8. Contractual Proof Rules: Absence, Empty Snapshots, and Refusals

### 8.1 Authoritative `404` Within Retention Window = Empty Snapshot Only (NOT Standalone Proof of Absence)

An HTTP `404` NEVER proves by itself that an operation was never admitted or cannot still
commit, for five distinct reasons:

1. **In-flight original submission race:** Even when an authoritative `GET /v1/operations/{id}`
   hits the exact `authority_id` with the exact `task_id` strictly within `earliest_retained_at`,
   the response proves ONLY an **authoritative empty snapshot at the moment of read**. If the
   original submission attempt (whose response was lost or timed out) is still in flight in a
   proxy, network buffer, or API handler, it MAY still commit **after** the `404` read!
2. **Wrong operational authority:** Different `authority_id` or unupgraded memory-only replica.
3. **Wrong task scope:** Non-disclosing `404` because `operation_id` belongs to a different
   immutable `task_id`.
4. **Post-horizon expiry:** `submitted_at < earliest_retained_at` (marker purged after `T_marker`).
5. **Non-authoritative / proxy `404`:** Proxy or unmounted route response.

**Normative Rule:** An authoritative `404 operation_not_found` within the retention window
(`authority_id` matches, `task_id` matches, `submitted_at >= earliest_retained_at`, healthy
authoritative read) establishes **ONLY an authoritative empty snapshot**. It does **NOT**
authorize minting a fresh `operation_id` or declaring non-admission unless the original
submission attempt is **independently proven settled without commit and incapable of committing
later**. Until then, the caller preserves `(authority_id, task_id, operation_id)` and keeps
admission uncertain / reconciles under the original identity.

### 8.2 Refusal of THIS Attempt Does NOT Prove Absence of the Operation; `401` and `400` Never Prove Absence

1. **Per-attempt scope of pre-admission refusals:** A structured `503` (or `404` artifact/capability,
   `409 provider_not_bound`, `415`) carrying verified `details.authority_id`,
   `details.admission_committed === false`, and `details.refusal_stage === "pre_admission"`
   proves **ONLY that THIS specific HTTP attempt did not write to the operational store**.
   - If THIS attempt was the **sole initial submission** (no earlier attempt was ever sent or
     left in `admission_uncertain`), then no admission occurred.
   - If an **earlier attempt** for the same `operation_id` is in `admission_uncertain` (or was
     already admitted), a pre-admission refusal on a **later attempt** does **NOT** settle the
     earlier attempt and does **NOT** prove absence of the operation!
2. **`401` and `400` NEVER prove absence of an operation:**
   - `401` fails during authentication **before** operational storage is consulted.
   - `400` rejects a malformed request/header/parameter **before** admission or lookup.
   - Neither `401` nor `400` on `GET`, `:cancel`, `:submit`, or `:execute` ever establishes
     absence of an existing or uncertain operation.
3. **Uncertain availability without a verified outcome.** Apply the typed status/code and
   endpoint context in Section 7 before any availability fallback. On authorized `GET /result`
   at the bound authority, a verified `503 provider_unavailable` with `terminal: true` and
   `state: "failed"` is a retained outcome (`confirmed_terminal`). The consumer does not
   implicitly retry, fail over, or poll that operation again. A lookup `503
   operation_authority_unavailable` with `authoritative_read: false` is
   `lookup_unavailable_inconclusive`. A submission with lost transport or unverifiable
   availability and no verified refusal or terminal outcome remains `admission_uncertain`.
   Inconclusive reads permit only bounded reconciliation under the original authority and
   identity. An HTTP status alone proves neither admission nor failure.

---

## 9. Retention, Expiry, and Late-ID Policy (DO-05)

### 9.1 Three Independent Bounded Windows

| Window | Symbolic Bound (`M-09`) | What Is Protected | Behavior at Expiry |
|---|---|---|---|
| **Result recovery window** | `T_result` (`result_expires_at`) | Full typed `OperationResultResponse` (inline or verified output artifact refs + provenance) | Payload purged; `result_availability` transitions `available -> expired`; **`state` remains `finished`**; `GET /result` and sync `:execute` replay return `410 operation_result_expired` |
| **Identity / outcome marker window** | `T_marker >= T_result` (`marker_expires_at`) | `(authority_id, operation_id)`, immutable `task_id`, `command_fingerprint`, terminal `state`, `cancel_requested`, sanitized failure/cancel disposition | While `T_result < now < T_marker`, replays return `200`/`410` and conflicts return `409`/`400` without re-execution or payload resurrection. Past `T_marker`, record is eligible for purge and `earliest_retained_at` advances |
| **Live artifact protection window** | `T_artifact >= T_result` | Input artifact protected throughout non-terminal lifecycle; output artifacts protected at least through `T_result` | Artifacts are not collected while protected; cancellation never deletes shared content (ADR-0035) |

### 9.2 Retention Pressure & Post-Window Late-ID Policy (`M-06`)

- Under retention pressure, the durable authority refuses new admissions (`503` pre-admission
  refusal of that attempt) before breaking promised `T_result` or `T_marker` retention for
  already-admitted operations, and never falls back to transient-only success delivery.
- Post-window late-ID policy (`M-06`) remains pending between bounded horizon + client
  prohibition (Option A/B) and server-verifiable admission epoch/token (Option C). No perpetual
  UUID memory is claimed. **In every option, expiry (`410` or post-horizon `404`) NEVER
  authorizes automatic re-execution.**

---

## 10. Fault Model (DO-02 without HA), Rollback (`T_result < now < T_marker`), and `math.recognize@1`

### 10.1 Supported Fault Model (DO-02 — Explicitly WITHOUT HA)

| Fault Class | Contracted Status | Required Behavior |
|---|---|---|
| Independent API process restart | **Mandatory** | Confirmed admissions, sealed commands, `cancel_requested`, `ownership_generation`, and retained outcomes/markers survive; zero memory-only replay dependence. |
| Worker process crash / loss during provider call | **Mandatory** | Record moves `running -> reconciling` on lease expiry; `physical_execution` remains `possibly_active`; replacement respects physical budget and repeatability/cancellation guards. |
| Persistence-service restart with intact media | **Mandatory** | All confirmed records and metadata survive per declared acknowledgement/durability config (`M-09`). |
| Temporary persistence unavailability | **Mandatory** | Explicit `503 operation_authority_unavailable`; zero premature confirmation, zero silent memory fallback, zero blind redispatch. |
| Host reboot / temporary host loss with preserved volume | **Pending (`M-09`)** | Requires explicit durability/fsync tier and qualification beyond process restarts. |
| **Multi-host HA, automatic cross-authority failover, DR, permanent volume loss, distributed exactly-once** | **Explicitly Excluded** | Out of scope for DO-02 / Toolbox #255; never promised by this contract. |

### 10.2 Mixed-Version and Rollback Behavior Covering `T_result < now < T_marker` (`M-10`)

Rollback and mixed-version transitions MUST protect **ALL THREE** lifecycle windows — not just
active operations and `T_result`:

1. **Active non-terminal operations** (`queued`, `running`, `reconciling`),
2. **Retained-result terminal operations** (`now <= T_result`), **AND**
3. **Marker-only terminal operations (`T_result < now < T_marker`)** where the result payload
   expired (`result_availability == "expired"`) while the identity/outcome marker is still
   active (`state == "finished"`).

**Normative Rollback Invariant:** During rollout or rollback while any durable operation
remains active, within `T_result`, OR within **`T_result < now < T_marker`**:
- Either **drain** through the full marker retention horizon (`T_marker`), OR keep a
  **compatible recovery authority** serving `state: "finished"` / `result_availability: "expired"`
  and `410 operation_result_expired`, OR **explicitly refuse** unsupported transitions
  (`503 operation_authority_unavailable` with `reason: "unsupported_authority_transition"` or
  `409 authority_mismatch`).
- **STRICTLY FORBIDDEN:** Routing identified durable calls to a rolled-back or legacy
  process-local executor that ignores the durable marker store and **resurrects an expired
  payload** by re-executing an operation during `T_result < now < T_marker`, or silently
  falling back to in-memory execution.

### 10.3 Preliminary Representative Slice: `math.recognize@1` & Explicit `no-recognition` (`M-08`)

- `capabilities/math.recognize.yaml` declares `deterministic: false`, `idempotent: true`,
  `cacheable: true`, `input.schema: artifact/image@1`, `output.schema: artifact/latex@1`.
- **Preserve `artifact/latex@1` strictly (NEVER relax):** `schemas/latex@1.json` requires
  non-empty `latex` (`minLength: 1`) and `additionalProperties: false`. Under ADR-0040
  `enforce`, an empty `latex: ""` payload MUST fail with `502 provider_output_invalid`
  (Decision B: no automatic retry, failover, resend, or fallback).
- **Preserve `observe` as default:** `TOOLBOX_OUTPUT_VALIDATION` defaults to `"observe"`.
  Activating `enforce` is a separate decision from enabling durable operations.
- **Explicit semantic `no-recognition` (`M-08`):** Legitimate no-recognition (an image
  containing no recognizable mathematical formula) MUST be represented as an **explicit
  semantic outcome** (e.g., a typed semantic result envelope with `recognition_status: "no_match"`
  or a versioned `artifact/latex@2` schema), **never** by relaxing `artifact/latex@1` to allow
  empty `latex: ""` and **never** by conflating it with `502 provider_output_invalid` or
  `409 operation_cancelled`.

---

## 11. Complete Scenario Acceptance Matrix (U4 Contract Oracles)

All 11 scenario bundles (48 HTTP cases) are verified in U4 strictly as **CONTRACT ORACLES**
(structural, schema, baseline compatibility, and semantic-invariant checks — **not** runtime
durability proof, which belongs to subsequent G07/G08 qualification).

| # | Scenario | Candidate Fixture Bundle | Cases | Key Architect / U4 Checks |
|---|---|---|---|---|
| S-01 | Confirmed admission post-persistence | `submit-admitted-post-persist.json` | 1 | Post-persist `202`, `artifact_id`, `exec=0/gen=0`, DO-02 without HA |
| S-02 | Identical repeat submission | `submit-identical-replay.json` | 2 | Bare SHA-256 canonicalization, `attempt_id` excluded, `deduplicated: true` |
| S-03 | Command conflict & cross-task collision | `submit-command-conflict.json` | 4 | Versioned `409 operation_conflict`, **legacy `:execute` `400 invalid_input` preserved**, **cross-task collision non-disclosing `404`** (`U4-SCOPE-01`) |
| S-04 | Per-attempt pre-admission refusal | `submit-proven-refusal.json` | 4 | Per-attempt scope (`admission_committed: false`); **`U4-ABS-02` later refusal never settles earlier uncertain attempt**; `400` never proves absence |
| S-05 | Uncertain admission & empty-snapshot `404` | `submit-uncertain-admission.json` | 4 | Transport drop, API restart, **authoritative `404` within horizon = empty snapshot only**, **`U4-ABS-01` in-flight submit race** |
| S-06 | Lifecycle, fencing, and result recovery | `query-and-result-lifecycle.json` | 3 | `reconciling` + `possibly_active`, `409 operation_not_ready`, gen-2 `200` valid `latex@1` |
| S-07 | Unavailable query & non-proof rules | `query-unavailable-inconclusive.json` | 5 | `503` query outage, wrong-task `404` on query & result (`U4-SCOPE-01`), wrong-authority `404`, **`400` query never proves absence** |
| S-08 | Result expiry (`T_result`) vs marker (`T_marker`) | `expiry-result-and-marker.json` | 4 | `state: "finished"` + `expired`, `410`, post-marker `404`, **sync `:execute` replay during `T_result < now < T_marker` returns `410` (no resurrection)** |
| S-09 | Cancellation projection & ADR-0035 races | `cancel-requested-vs-terminal.json` | 7 | Versioned orthogonal `state` + `cancel_requested`, **legacy `:cancel` projection hides `reconciling`/`queued` (`U4-LEGACY-01`)**, `409 operation_cancelled`, `finished` preserved, cross-task `404` (`U4-SCOPE-01`) |
| S-10 | Error, timeout & auth discrimination | `error-discrimination.json` | 9 | `502 provider_output_invalid` (`latex@1` unrelaxed, `observe` default), `503` terminal, `409` uncertain, **auth `401` prior to query/cancel/replay (never proves absence)**, **`504 operation_wait_timeout` vs terminal `504 provider_timeout` vs query `503`**, **`500 configuration_error`** (`U4-ERR-01`) |
| S-11 | Cross-mode authority, mismatch & rollback | `cross-mode-and-mixed-version.json` | 5 | Bidirectional async->sync AND sync->async (`FUT-AUTH-01`, `artifact_id` both modes, wait/attempt/ownership excluded), `409 authority_mismatch`, zero memory fallback, **rollback during `T_result < now < T_marker` refuses payload resurrection** |
