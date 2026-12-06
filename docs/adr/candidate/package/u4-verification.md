# U4-Toolbox Contract-Oracle Verification Report

> **Scope & Evidence Class: CONTRACT ORACLES ONLY — NOT RUNTIME DURABILITY PROOF.**
>
> This report records U4 verification of the revised Toolbox candidate operational REST
> contract (`operations.v1-candidate`) against baseline
> `A11yDevs/acessilia-toolbox@47be63e17b362210f15d1ff90801e816a8723891`.
> It validates Draft 2020-12 JSON Schemas, OpenAPI 3.1.0 local `$ref` bindings, baseline
> `47be63e1` Pydantic compatibility (`ExecutionResponse`, `OperationCancelResponse`,
> `ErrorResponse`), baseline `schemas/latex@1.json` non-relaxation, ADR-0040 `observe` default,
> and semantic contract-oracle invariants across all 11 HTTP fixture bundles (48 cases).
>
> Real API/worker/persistence restarts, fencing under concurrency, admission atomicity,
> physical slot accounting, and G07/G08 qualification require runtime implementation and remain
> outside U4.

## Inconsistencies Found in U1/U3 Inputs and Corrected in U4-Toolbox

1. **Proof of absence (`rest-operational-contract.md` Sec. 8, `openapi.candidate.yaml`, `submit-uncertain-admission.json`, `submit-proven-refusal.json`, `error-discrimination.json`, `query-unavailable-inconclusive.json`):**
   - U1 Section 8.1 treated an authoritative `404` within the retention horizon as standalone proof of non-admission. **Fixed:** an authoritative `404` within `earliest_retained_at` is strictly an **authoritative empty snapshot at read time** (`U4-ABS-01` added for in-flight original submit race).
   - U1/U3 `error-discrimination.json` (`auth-invalid-api-key-401`) and `submit-command-conflict.json` set `client_epistemic_state_after: "proven_refused_pre_admission"` on `401` and conflict cases. **Fixed:** `401` and `400` never prove absence of an operation (`lookup_unavailable_inconclusive` / `attempt_refused_conflict`); pre-admission refusal proves only that **this HTTP attempt** did not write (`U4-ABS-02` added for later attempt refusal not settling an earlier uncertain attempt).
2. **Unique identity per authority + immutable `task_id` + auth first (`rest-operational-contract.md` Sec. 2/6, `openapi.candidate.yaml`, `submit-command-conflict.json`, `query-unavailable-inconclusive.json`, `cancel-requested-vs-terminal.json`, `error-discrimination.json`):**
   - U1 allowed composite `(task_id, operation_id)` keying where a second task could receive `202` for an already-owned `operation_id`. **Fixed:** `operation_id` is unique per `authority_id` with an immutable bound `task_id`; cross-task submit/query/result/cancel returns byte-identical non-disclosing `404 operation_not_found` (`U4-SCOPE-01` across all 4 routes). Added explicit auth-first `401` fixtures covering query, cancel, and submit replay.
3. **Compatible `:cancel` projection (`schemas/operation-cancel-response.candidate.schema.json`, `openapi.candidate.yaml`, `cancel-requested-vs-terminal.json`):**
   - U1/U3 mixed `"cancel_requested"` inside `OperationCancelResponse.state` alongside `"queued"`/`"reconciling"` AND emitted extra durable fields (`contract_version`, `authority_id`, `terminal`, `physical_execution`) that failed baseline `OperationCancelResponse` (`extra="forbid"`). **Fixed:** separated versioned durable profile (`X-Acessilia-Operations-Profile: operations.v1-candidate`, strictly orthogonal `state in [queued, running, reconciling, finished, failed, cancelled]` + `cancel_requested: boolean`) from unversioned legacy projection (`LegacyOperationCancelResponse` matching baseline `OperationCancelResponse`, zero new labels like `queued`/`reconciling`, zero extra fields; `U4-LEGACY-01` added).
4. **Legacy `400` preserved; `409 operation_conflict` versioned-only (`openapi.candidate.yaml`, `submit-command-conflict.json`):**
   - U1 `:execute` omitted `400`/`401`/`404` responses and blurred legacy vs versioned conflict codes. **Fixed:** legacy unversioned `:execute` preserves `400 invalid_input` (`legacy-sync-execute-conflict-preserves-400-invalid-input` added); `409 operation_conflict` is strictly scoped to the versioned durable profile.
5. **Normalized fingerprint durable-only with `artifact_id` in both modes (`rest-operational-contract.md` Sec. 3, `cross-mode-and-mixed-version.json`):**
   - Explicitly restricted cross-mode normalized fingerprinting to the durable profile with immutable `artifact_id` in both `:submit` and identified durable `:execute`, explicitly excluding wait/sync-waiter parameters (`espera`), `attempt_id`/execution attempts (`attempt`), and `ownership_generation`/worker lease (`posse`). Added reverse `sync-to-async-replay-joins-same-authority` (`FUT-AUTH-01`).
6. **Rollback covering `T_result < now < T_marker` (`rest-operational-contract.md` Sec. 10.2, `expiry-result-and-marker.json`, `cross-mode-and-mixed-version.json`):**
   - U1 Section 10.2 guarded rollback only while active or within `T_result`, leaving `T_result < now < T_marker` exposed to payload resurrection by a rolled-back legacy executor. **Fixed:** rollback guard covers active, `T_result`, and `T_result < now < T_marker`, with new cases `sync-execute-replay-during-marker-only-window-returns-410-no-resurrection` and `rollback-during-marker-only-window-refuses-resurrection`.
7. **Wait timeout vs terminal failure vs query failure (`schemas/operation-error.candidate.schema.json`, `openapi.candidate.yaml`, `error-discrimination.json`):**
   - U1/U3 overloaded `(504, provider_timeout)` for both non-terminal sync wait timeout and retained terminal timeout. **Fixed:** introduced distinct `504 operation_wait_timeout` (`details.terminal=false`, `details.wait_timed_out=true`) vs retained terminal `504 provider_timeout` (`details.terminal=true`, `details.state="failed"`) vs query outage `503 operation_authority_unavailable` (`details.authoritative_read=false`).
8. **Routine schema/prose drift (`README.md` R-02):**
   - U1 `README.md` stated `execution_attempt_number >= 1` and `ownership_generation >= 1`, contradicting the schema (`minimum: 0`) and `queued` fixtures (`0`). **Fixed** to `>= 0` (`0` while queued, `>= 1` once acquired).
9. **Error discrimination completeness (`U4-ERR-01`):**
   - Added explicit `500 configuration_error` case (`configuration-error-500-distinct-from-invalid-output-and-outage`) and verified `schemas/latex@1.json` (`minLength: 1`, `additionalProperties: false`) and `OutputValidator().mode == "observe"` directly against baseline `47be63e1`.

## Reproducible Command

```sh
uv run python docs/proposals/durable-operations-rest/verify_u4_contract.py
```

- Validator environment: Python 3.12.13, `jsonschema 4.26.0`, `PyYAML 6.0.3`, `pydantic 2.13.5`, `acessilia-toolbox@47be63e1`.

## Global Contract-Oracle Checks (22/22 PASS)

| Check | Result | Evidence |
|---|---|---|
| `schemas-draft-2020-12` | PASS | 6 candidate Draft 2020-12 schemas valid |
| `cancel-schema-orthogonal-state` | PASS | `state` enum = `['cancelled', 'failed', 'finished', 'queued', 'reconciling', 'running']` (`cancel_requested` strictly orthogonal) |
| `error-schema-timeout-discrimination` | PASS | `operation_wait_timeout`, `provider_timeout`, `operation_authority_unavailable` all distinct |
| `openapi-local-refs-valid` | PASS | OpenAPI 3.1.0 parsed; 0 broken internal or local file `$ref`s |
| `openapi-legacy-cancel-no-new-labels` | PASS | `LegacyOperationCancelResponse` states = `['cancel_requested', 'cancelled', 'failed', 'finished', 'running']`, `additionalProperties=false` |
| `baseline-latex-v1-unrelaxed` | PASS | `schemas/latex@1.json` enforces `minLength=1`, `additionalProperties=false`; rejects `{"latex": ""}` |
| `baseline-adr0040-observe-default` | PASS | `OutputValidator()` default mode = `'observe'` |
| `baseline-cancel-model-guard` | PASS | Baseline `OperationCancelResponse` rejects `'reconciling'` and extra fields (`extra='forbid'`) |
| `bundle-envelope:*` (11 bundles) | PASS | All 11 bundles match `fixtures/index.json` counts and validate against `operation-fixture-bundle.candidate.schema.json` |
| `preserve-all-31-original-case-ids` | PASS | All 31 original U1/U3 `case_id`s preserved; 48 total cases |
| `non-disclosing-404-uniform-shape` | PASS | All 8 `operation_not_found` 404 cases share uniform non-disclosing structure (`code`, `message`, `details.{authority_id, earliest_retained_at}`) |
| `timeout-vs-terminal-vs-query-3way` | PASS | Distinct tuples: wait `(504, operation_wait_timeout, terminal=False)`, terminal `(504, provider_timeout, terminal=True)`, query `(503, operation_authority_unavailable, authoritative_read=False)` |

## Per-Case HTTP Contract-Oracle Results (48/48 PASS)

| # | Bundle | Case ID | Route & Method | Status | Result |
|---:|---|---|---|---:|---|
| 1 | `submit-admitted-post-persist` | `submit-fresh-math-recognize-202` | `POST /v1/capabilities/{capability_id}:submit` | `202` | PASS |
| 2 | `submit-identical-replay` | `replay-while-running-new-http-attempt` | `POST /v1/capabilities/{capability_id}:submit` | `200` | PASS |
| 3 | `submit-identical-replay` | `replay-after-terminal-finished` | `POST /v1/capabilities/{capability_id}:submit` | `200` | PASS |
| 4 | `submit-command-conflict` | `conflict-different-input-artifact` | `POST /v1/capabilities/{capability_id}:submit` | `409` | PASS |
| 5 | `submit-command-conflict` | `conflict-different-provider-binding` | `POST /v1/capabilities/{capability_id}:submit` | `409` | PASS |
| 6 | `submit-command-conflict` | `legacy-sync-execute-conflict-preserves-400-invalid-input` | `POST /v1/capabilities/{capability_id}:execute` | `400` | PASS |
| 7 | `submit-command-conflict` | `submit-cross-task-operation-id-collision-404-non-disclosing` | `POST /v1/capabilities/{capability_id}:submit` | `404` | PASS |
| 8 | `submit-proven-refusal` | `refusal-pre-admission-capacity-exhausted` | `POST /v1/capabilities/{capability_id}:submit` | `503` | PASS |
| 9 | `submit-proven-refusal` | `refusal-invalid-parameters-400` | `POST /v1/capabilities/{capability_id}:submit` | `400` | PASS |
| 10 | `submit-proven-refusal` | `refusal-missing-input-artifact-404` | `POST /v1/capabilities/{capability_id}:submit` | `404` | PASS |
| 11 | `submit-proven-refusal` | `refusal-later-attempt-503-does-not-settle-earlier-uncertain-attempt` | `POST /v1/capabilities/{capability_id}:submit` | `503` | PASS |
| 12 | `submit-uncertain-admission` | `submit-response-lost-enters-admission-uncertain` | `POST /v1/capabilities/{capability_id}:submit` | `TRANSPORT_LOSS` | PASS |
| 13 | `submit-uncertain-admission` | `reconcile-after-api-restart-finds-committed-record` | `GET /v1/operations/{operation_id}` | `200` | PASS |
| 14 | `submit-uncertain-admission` | `reconcile-authoritative-absence-within-horizon` | `GET /v1/operations/{operation_id}` | `404` | PASS |
| 15 | `submit-uncertain-admission` | `reconcile-404-while-original-submit-in-flight-late-commit-detectable` | `GET /v1/operations/{operation_id}` | `404` | PASS |
| 16 | `query-and-result-lifecycle` | `query-reconciling-after-worker-lease-expiry` | `GET /v1/operations/{operation_id}` | `200` | PASS |
| 17 | `query-and-result-lifecycle` | `result-before-terminal-returns-409-not-ready` | `GET /v1/operations/{operation_id}/result` | `409` | PASS |
| 18 | `query-and-result-lifecycle` | `result-recoverable-after-generation-2-commits` | `GET /v1/operations/{operation_id}/result` | `200` | PASS |
| 19 | `query-unavailable-inconclusive` | `query-persistence-outage-503-inconclusive` | `GET /v1/operations/{operation_id}` | `503` | PASS |
| 20 | `query-unavailable-inconclusive` | `query-wrong-task-scope-404-non-disclosing` | `GET /v1/operations/{operation_id}` | `404` | PASS |
| 21 | `query-unavailable-inconclusive` | `query-wrong-authority-404-not-proof` | `GET /v1/operations/{operation_id}` | `404` | PASS |
| 22 | `query-unavailable-inconclusive` | `query-400-malformed-task-header-not-absence-proof` | `GET /v1/operations/{operation_id}` | `400` | PASS |
| 23 | `query-unavailable-inconclusive` | `result-wrong-task-scope-404-non-disclosing` | `GET /v1/operations/{operation_id}/result` | `404` | PASS |
| 24 | `expiry-result-and-marker` | `status-preserves-finished-after-result-expiry` | `GET /v1/operations/{operation_id}` | `200` | PASS |
| 25 | `expiry-result-and-marker` | `result-endpoint-returns-410-after-result-expiry` | `GET /v1/operations/{operation_id}/result` | `410` | PASS |
| 26 | `expiry-result-and-marker` | `post-marker-expiry-404-outside-horizon-not-absence-proof` | `GET /v1/operations/{operation_id}` | `404` | PASS |
| 27 | `expiry-result-and-marker` | `sync-execute-replay-during-marker-only-window-returns-410-no-resurrection` | `POST /v1/capabilities/{capability_id}:execute` | `410` | PASS |
| 28 | `cancel-requested-vs-terminal` | `cancel-before-acquisition-immediate-terminal` | `POST /v1/operations/{operation_id}:cancel` | `200` | PASS |
| 29 | `cancel-requested-vs-terminal` | `cancel-while-running-acknowledged-non-terminal` | `POST /v1/operations/{operation_id}:cancel` | `200` | PASS |
| 30 | `cancel-requested-vs-terminal` | `cancel-while-reconciling-legacy-projection-hides-new-label` | `POST /v1/operations/{operation_id}:cancel` | `200` | PASS |
| 31 | `cancel-requested-vs-terminal` | `cancel-while-reconciling-versioned-orthogonal-state` | `POST /v1/operations/{operation_id}:cancel` | `200` | PASS |
| 32 | `cancel-requested-vs-terminal` | `cancel-wins-race-result-returns-409-operation-cancelled` | `GET /v1/operations/{operation_id}/result` | `409` | PASS |
| 33 | `cancel-requested-vs-terminal` | `cancel-after-finished-committed-preserves-finished` | `POST /v1/operations/{operation_id}:cancel` | `200` | PASS |
| 34 | `cancel-requested-vs-terminal` | `cancel-wrong-task-scope-404-non-disclosing` | `POST /v1/operations/{operation_id}:cancel` | `404` | PASS |
| 35 | `error-discrimination` | `terminal-provider-output-invalid-502-adr-0040` | `GET /v1/operations/{operation_id}/result` | `502` | PASS |
| 36 | `error-discrimination` | `terminal-provider-unavailable-503-after-budget-exhausted` | `GET /v1/operations/{operation_id}/result` | `503` | PASS |
| 37 | `error-discrimination` | `terminal-outcome-uncertain-409-non-repeatable` | `GET /v1/operations/{operation_id}/result` | `409` | PASS |
| 38 | `error-discrimination` | `auth-invalid-api-key-401` | `GET /v1/operations/{operation_id}` | `401` | PASS |
| 39 | `error-discrimination` | `auth-missing-header-401-before-cancel-no-disclosure` | `POST /v1/operations/{operation_id}:cancel` | `401` | PASS |
| 40 | `error-discrimination` | `auth-invalid-key-401-before-replay-submit-not-absence-proof` | `POST /v1/capabilities/{capability_id}:submit` | `401` | PASS |
| 41 | `error-discrimination` | `sync-wait-timeout-504-non-terminal-distinct-from-terminal-and-query` | `POST /v1/capabilities/{capability_id}:execute` | `504` | PASS |
| 42 | `error-discrimination` | `terminal-provider-timeout-504-retained-failure` | `GET /v1/operations/{operation_id}/result` | `504` | PASS |
| 43 | `error-discrimination` | `configuration-error-500-distinct-from-invalid-output-and-outage` | `POST /v1/capabilities/{capability_id}:submit` | `500` | PASS |
| 44 | `cross-mode-and-mixed-version` | `async-to-sync-replay-joins-same-authority` | `POST /v1/capabilities/{capability_id}:execute` | `200` | PASS |
| 45 | `cross-mode-and-mixed-version` | `sync-to-async-replay-joins-same-authority` | `POST /v1/capabilities/{capability_id}:submit` | `200` | PASS |
| 46 | `cross-mode-and-mixed-version` | `authority-mismatch-refuses-cross-authority-execution` | `POST /v1/capabilities/{capability_id}:submit` | `409` | PASS |
| 47 | `cross-mode-and-mixed-version` | `sync-execute-refuses-explicitly-when-durable-authority-down-no-memory-fallback` | `POST /v1/capabilities/{capability_id}:execute` | `503` | PASS |
| 48 | `cross-mode-and-mixed-version` | `rollback-during-marker-only-window-refuses-resurrection` | `POST /v1/capabilities/{capability_id}:execute` | `503` | PASS |

## Outstanding Decisions & Deferred Qualification

- All material decisions (`M-01`..`M-11`, including concrete `no-recognition` semantic wire shape under `M-08`, retention/budget numeric values and host-reboot tier under `M-09`, and post-window late-ID enforcement under `M-06`) remain pending Maintainer/Architect ratification under DO-08.
- Runtime persistence choice (DO-01), runtime implementation, definitive publication (`docs/openapi.json`, `schemas/`, `contract/`), ADR ratification, and real G07/G08 durability qualification remain separate subsequent steps.
