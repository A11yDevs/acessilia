# Correlated observation contract for PL-02 (#632)

[Brazilian Portuguese](correlated-observation-contract.pt-br.md)

Status: candidate boundary, `correlated-observation:1.0.0` and `1.1.0`
([versions](#envelope-versions)). This is an additive
Core contract, coordinated under #632. It does not change a Toolbox endpoint,
the operational wire contract, the historical manifest/plan/checkpoint schemas
or an ADR's status. The first slice consumes the existing synchronous or
retained-result path for `math.recognize@1`.

## Envelope versions

| Envelope | Capability | Contract of a result | Validator (version `1`) |
| --- | --- | --- | --- |
| `1.0.0` | results of `math.recognize@1` only | `urn:a11y-devs:schema:latex:1.0.0`, version `1.0.0` | `acessilia_sdk.toolbox.results.LatexResult` |
| `1.1.0` | `math.recognize@2` only, in every outcome | `urn:a11y-devs:schema:math-recognition-result:2.0.0`, version `2.0.0` | `acessilia_sdk.toolbox.clients.math.recognition_payload` |

The contract identity of `1.1.0` is the `$id` the Toolbox publishes for
`artifact/math-recognition-result@2`. The reader refuses any other combination of
envelope, capability version and contract, also for a result by reference, and
`compare_result_deliveries` refuses it too. The two versions never describe the
same delivery. Version `1.0.0` keeps its schema, fixtures and hashes, and its
outcomes without a result are still read for any capability. A producer wraps
every outcome of `math.recognize@2` in `1.1.0`.

## Ownership and validation

The authoritative model is `acessilia_core.observations.models`; the generated
JSON Schemas are `schemas/correlated_observation.schema.json` (`1.0.0`) and
`schemas/correlated_observation.v1.1.schema.json` (`1.1.0`). Regenerate them with
`python scripts/generate_observation_schema.py`; `--check` detects drift.
The envelope identifies itself explicitly with `$schema` and `schema_version`.
Missing or unsupported identity/version is rejected, without shape-based
contract guessing. The schema uses JSON Schema 2020-12.

Use `read_correlated_observation(payload)` as the complete boundary reader.
JSON Schema alone checks the envelope structure; it does not select and execute
payload readers, verify artifact-reference equality or prove context/authority.
Direct model construction alone is also insufficient for those checks.

In `1.0.0`, the result selector explicitly binds the published
`urn:a11y-devs:schema:latex:1.0.0`, version `1.0.0`, to
`acessilia_sdk.toolbox.results.LatexResult`, validator version `1`, for
`math.recognize@1`. Validator version `1` identifies this local dispatch rule,
not the installed SDK package release. The SDK's existing published result and
reference readers are reused; no SDK implementation or generator changes.
Payload extensions retain the existing SDK reader's forward compatibility and
are preserved. The Core envelope and its typed binding/evidence objects are
closed. Unknown envelope fields, incompatible selectors, unsafe type coercions,
non-JSON/non-finite values and contradictory evidence are refused.

| Field | Producer and meaning |
| --- | --- |
| `task_id` | Core request scope; no new server task echo is required. |
| `call` | Core supplies stable `call_id`, target, manifest identity/revision, relevant context/input fingerprints, capability ID/version and immutable command fingerprint. The reader generates none of them. |
| `operation` | Original operation/authority binding from the existing journal, optional negotiated profile and diagnostic HTTP `attempt_id`. The expected authority is not fabricated as an observed server echo. |
| `outcome` | Discriminated `result`, `failure`, `cancelled` or `inconclusive`; only available code, evidence and provenance are recorded. These are Core delivery categories, not new Toolbox lifecycle states. |
| `outcome.contract` | Explicit payload contract and validator identities/versions for the supported result. |
| `outcome.payload/reference/digest/provenance` | Actual received content/metadata only, preserving absence. A reference is checked with the existing reference reader; its artifact ID/digest and any supplied outer artifact digest must agree. Bytes are not fetched or hashed here. A reference-only result still requires retrieval/content validation before logical acceptance. |
| `outcome.evidence` | Only observed state/terminal/physical execution/authority echo. Missing signals do not become defaults or proof of authenticity. |
| `plan_binding` | Optional plan/step authorization context, never a consumption or deduplication key. Complete plan validation remains with the Core. |

`operation_wait_timeout`, `operation_result_expired`,
`operation_outcome_uncertain` and `operation_not_found` cannot be relabelled as
terminal failure/success/cancellation. `operation_cancelled` is distinct.
The published `provider_output_invalid` and `provider_timeout` codes retain
their failure classification instead of certifying a successful result.
Cancellation acknowledgement with a nonterminal signal cannot become a
`cancelled` outcome. Physical execution may still be `possibly_active` for a
terminal outcome; the contract does not assert that computation has drained.

## Delivery, replay and new consumption

The public API is in `acessilia_core.observations`:

- `read_correlated_observation` validates the envelope and applicable readers.
- `validate_new_consumption_binding` compares the expected task, operation,
  authority and complete `CallBinding` for **new** consumption. The caller
  supplies the current authorized values; the function reads no external state.
- `compare_result_deliveries` compares two `result` outcomes for the same
  correlated call and returns `redelivery` or `conflict`. A different call or
  operational binding raises `ObservationBindingMismatch`. Non-results are
  explicitly refused as result comparisons; their progress is not a conflict.

The reader raises `ObservationContractError` on invalid input. Comparisons do
not persist decisions, allocate IDs, make HTTP calls, mutate records or apply
effects. Observations should be re-read on deserialization. Models are frozen
at the field level; JSON payloads are not a deep immutable persistence format.

Authentication and access scope must be checked by the caller before consulting
a logical decision. PL-02 then looks up that decision: identical replay of a
committed decision returns that decision without mutation, even when the
current revision advanced. **Do not run current-context validation before that
historical replay decision.** For new consumption, #640 validates current
logical authorization, operation/result binding, plan/step and target/context,
then commits conditionally through its agreed recoverable protocol.

For the same original call, new HTTP attempt IDs, replacement plan/step and
updated physical diagnostics do not change result identity. Changed content,
reference, provenance or contract does. This comparison does not invent a
logical consumption key or prove that a decision was committed. One operation
can serve multiple distinct authorized consumptions; callers must not globally
deduplicate by `operation_id` or `plan_id`.

#639 supplies correlation and delivery through the existing journal and
synchronous/retained-result path. #640 owns logical consumption identity,
replay/conflict/obsolescence decisions and durable decision/effect/progress.
No journal, persistence protocol or stable-slot generator is introduced here.
No provenance, provider version, digest, endpoint or wire state is invented.

## Fixtures, versioning and limits

The synthetic versioned corpus and its independent oracles are in
`libs/core/tests/fixtures/correlated-observation/v1`, and that of `1.1.0` in
`v1.1` beside it. It demonstrates correct
reader selection, scope/binding refusal, contradictory signals, redelivery,
conflict, stale context for new consumption, cancellation and uncertainty
without logical mutation. It is not a real provider response or a historical
checkpoint. The existing #1089 `core640/v1` fixtures remain unchanged.

Changed acceptance rules or incompatible fields require an explicit new
contract identity/version and fixtures; do not silently rewrite v1 or historical
hashes. Supported payload contracts/readers must be explicitly coordinated
before expanding this first-slice selector. No adapters for unsupported
historical windows are inferred.

There is no HTTP interoperability run, provider qualification, cancellation
execution, storage/crash recovery or logical commitment proof here. Candidate
status remains; G07/G08 and release readiness are not declared. SQLite-first,
ADR-0040 `observe` and default-off verification/durable operation settings are
unchanged; UUIDv7, watermarks and unlimited retention are not introduced.
