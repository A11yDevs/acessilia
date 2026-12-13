# ADR-0040: Classify invalid provider output before availability recovery

- Status: Accepted
- Date: 2026-12-01
- Owners: Toolbox and SDK/Core maintainers (joint PR review)
- Related: [Toolbox #117](https://github.com/A11yDevs/acessilia-toolbox/issues/117),
  [ADR-0006](0006-availability-and-failover.md),
  [ADR-0035](0035-cancellation-publication-boundary.md)
- Translation: [Brazilian Portuguese](0040-provider-output-validation.pt-br.md)

## Context

The Toolbox's capability manifest declares an output schema. Validation belongs
after provider-specific normalization, before publication/cache writes, and on
restored execution-cache documents. A sidecar can answer successfully with an
invalid document; retrying that same result as though an endpoint were offline
hides contract drift. HTTP 502 alone cannot distinguish these situations.

## Decision

The Toolbox owns output validation against its published schema and the existing
operational DTO invariants. Each schema selects its declared JSON Schema draft;
validation does not retrieve remote schemas. Missing/invalid schema configuration
is a configuration error, distinct from invalid provider output. Published
descriptor/external exemptions remain explicit; they are never called validated.

The deployment default is `observe`: record a sanitized failure and a counter,
preserving the result. `enforce` raises HTTP 502 with `provider_output_invalid`
before any artifact or cache write. Cached documents use the same rule; enforce
refuses an invalid entry explicitly without rerunning the provider, mutating or
deleting the old entry. Existing no-cache, storage-availability, cancellation and
immutable-artifact ownership rules remain. Tests enforce except explicit rollout
cases; consumers still validate their received contract.

The SDK checks `provider_output_invalid` before generic status mappings and raises
`ToolboxProviderOutputInvalid`, a `ToolboxContractViolation`. It is not an
availability/timeout exception. There is no automatic retry on the same endpoint,
endpoint failover, artifact resend or direct-input resend for this error. A Core
strategy may explicitly decide a different action; this ADR adds no such strategy.
The SDK does not include arbitrary response details in this exception's message.

Every dual-provider path in the SDK and the Core excludes this exception from its
generic per-provider-failure classification, so it never gains an implicit retry,
failover, resend, degraded result or alternative-method replan merely by matching
a broader isinstance check: the SDK's `extract_dual_payloads`
(`_extract_with_fallback`, `_collect_outcomes`, `DualFusionUnavailable`), the
Core's `ToolboxManifestExtractor` (`_provider_failure`, `_handle_secondary_failure`),
its `dual-provider-fusion` method handler and the obligation executor
(`ExecutorAgent._run_obligation_handler`) all re-raise it before any such
decision, the same way each already does for `ToolboxOperationCancelled`
(ADR-0035, #1003). It stays a type distinct from that cancellation: both are
excluded from implicit recovery, but only the cancellation is an intentionally
terminal outcome; `ToolboxProviderOutputInvalid` is a contract violation a
future, explicitly reviewed Core strategy may still choose to act on.

`ocr-result@1` retains four-coordinate boxes. Unplaceable OCR text remains intact
in the provider; no coordinates are invented and no text is dropped. Observe
reports that existing degraded output; enforce rejects the whole nonconforming
result. Accepting unplaceable items as valid output requires a separately reviewed
versioned contract, not a relaxation of version 1 hidden in this validation work.

## Rollout and verification

Merge the SDK classification and coordinated Toolbox guard before enabling
enforce in a deployment. Keep observe until representative valid and degraded
provider outputs have been assessed; an empty counter after a restart is not
evidence. The Toolbox's authenticated process-local counter export supports that
assessment without payload, request-id, filename or schema-path metric labels.

Tests cover normalized fresh output, restored schema/semantic cache failures,
by-reference publication, no writes on enforce refusal, sanitized diagnostics,
and HTTP-to-SDK classification with exact attempt/failover counts. Availability
tests still exercise ordinary recovery. No capability version, catalogue entry,
dependency direction, local executor or operational service is added here.
