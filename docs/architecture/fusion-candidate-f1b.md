# Fusion candidate F1b: Core-side preparatory consumer (#804)

This document records the Core-side half of the F1b slice of
[#804](https://github.com/A11yDevs/acessilia/issues/804) ("Mono/dual fusion").
**F1b is not complete**: the Toolbox publication is an internal Python
composition, not a public capability, so no real cross-process call exists and
the Core's local fusion, comparison and normalizers are **not retired**. This
slice prepares and guards the consumer so the switch is a bounded change once a
maintainer-authorized capability is published.

> **Status, 2026-12-23 (#804, 12D).** This is the record of the preparatory
> slice. Since then the capability was published (#1117) and the Core's local
> fusion was removed: with `FUSION_MODE=dual`, `document.fusion.candidate@1` is
> the only producer, `FUSION_CANDIDATE_TOOLBOX_ENABLED` has no effect, and every
> "local fallback" below is history. A missing capability, a failure, a
> cancellation or an invalid answer is a typed error. The exchange types moved
> from `pipeline/fusion.py` to `manifest/toolbox_fusion_candidate_exchange.py`.

## Baselines

| Item | Revision |
| --- | --- |
| Core base and HEAD | `7b0a188a1d68e6b7b5505c788aeb1c34621bdefa` (`origin/develop`, no newer commit at the start) |
| Toolbox F1b delivery | Toolbox PR #266, merged at `27919d2b7178442fe04b4fb8df1f1887a52767fc` (also Toolbox `develop` at review) |
| Core F1a precedent | Core PR #1104, merged at `bfeff85f5f78ed5e32cb54f799ab39b152d280f4` |

Toolbox PR #266's own contract document says its module exposes "two internal
Python entry points" and that "No REST, MCP, provider, capability, executor, or
public output schema is registered or changed." Toolbox `develop` has no
`capabilities/fusion*.yaml` and `contract/toolbox-contract.json` has no fusion
entry. Core is a separate deployment and ADR-0032 requires cross-process work
to use a published provider contract. This slice therefore does not invent a
transport or a public contract.

## Contract consumed

The reader mirrors PR #266 rather than extending it:

- contract `fusion-candidate@1`, composition revision `fusion-candidate/1.0.0`,
  Docstruct `0.6.0`, as delivered in F1b (see
  [Current compatibility](#current-compatibility) for the versions in force);
- the single supported opaque strategy name `"default"`; Core never sees or
  chooses an individual `FusionPolicy` field;
- `mode` `"mono"` or `"dual"`, candidate `status` `"single-source"` or
  `"fused"`;
- published identities: `binding.request_fingerprint`, `binding.sources_digest`,
  `binding.candidate_digest`, `binding.versions`, per-source provider and
  content digest;
- typed failures with the contract's codes:
  `fusion_candidate_invalid`, `fusion_candidate_source_corrupt`,
  `fusion_candidate_source_missing`, `fusion_candidate_source_incompatible`,
  `fusion_candidate_strategy_unsupported` and
  `fusion_candidate_binding_mismatch`;
- the same bounded limits (8 MiB request, 16 MiB result, depth 32, 20,000
  elements, 2,000 pages per source).

`acessilia_core.manifest.toolbox_fusion_candidate` parses a result, verifies
its inner digests and shape, and `verify_fusion_candidate` additionally binds it
to a request, its sources and an independently retained result digest. Warm
verification never recomputes fusion.

## Current compatibility

The rest of this document records the F1b slice; this section is kept current.

| Core | Composition | Candidate from Docstruct 0.6.3 | Candidate from Docstruct 0.6.4 | Candidate from Docstruct 0.6.5 | Candidate from Docstruct 0.6.6 | Candidate from Docstruct 0.6.7 | Candidate from Docstruct 0.6.8 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Before #1247 | `fusion-candidate/1.0.1` | accepted | refused | refused | refused | refused | refused |
| From #1247 | `fusion-candidate/1.0.1` | accepted | accepted | refused | refused | refused | refused |
| From 0.3.78 | `fusion-candidate/1.0.1` | accepted | accepted | accepted | refused | refused | refused |
| From 0.3.83 | `fusion-candidate/1.0.1` | accepted | accepted | accepted | accepted | refused | refused |
| From 0.3.86 | `fusion-candidate/1.0.1` | accepted | accepted | accepted | accepted | accepted | refused |
| From 0.3.87 | `fusion-candidate/1.0.1` | accepted | accepted | accepted | accepted | accepted | accepted |

- **Recovery.** A retained candidate is verified and adopted without another
  execution, whichever accepted version produced it. Its fingerprints and
  producer version are kept in the evidence.
- **Evidence that cannot be written.** The candidate and its reuse record are one
  unit. If either cannot be stored, the extraction ends with
  `FusionEvidenceNotStored` before any manifest names the candidate. The planned
  step does the same when the candidate, the fused payload or the adoption cannot
  be stored, before it changes the manifest. The error is a
  `ToolboxRecoveryRequired`: the job suspends with its input, checkpoints and
  journal kept, and no other method, provider or local fusion takes over. A
  recovery of the bootstrap, which needs a verified authority, reads the same
  operations back from the Toolbox and submits nothing. As with every
  suspension, no job resumes by itself (see
  [automatic recovery](../f9-automatic-recovery.md)).
- **Limit of the planned step (G04).** Without a retained candidate, the planned
  step extracts again with both providers, and only its fusion call is journaled.
  Those two extractions have no correlation to recover, so an automatic recovery
  suspends there.
- **Provenance.** The versions in the answer's `provenance.model_versions` must
  match `binding.versions`. A disagreement is refused before anything is stored.
- **Deployment.** The Core that accepts a Docstruct version must be running before
  the Toolbox moves to it: #1247 for 0.6.4, 0.3.78 for 0.6.5,
  0.3.83 for 0.6.6, 0.3.86 for 0.6.7, 0.3.87 for 0.6.8. Merging the pull requests does not ensure that.
- **Rollback of the Toolbox** to 0.6.3, 0.6.4, 0.6.5, 0.6.6 or 0.6.7 needs nothing from the Core.
- **Rollback of the Core** below #1247 strands every job that retains a 0.6.4
  candidate: the older reader refuses it, even if the Toolbox went back too. Roll
  the Toolbox back first, finish or cancel the pending dual-provider jobs, and only
  then roll the Core back. The same holds below 0.3.78 for a 0.6.5 candidate,
  below 0.3.83 for a 0.6.6 one, below 0.3.86 for a 0.6.7 one and below 0.3.87 for a
  0.6.8 one.
  Nothing checks this before the rollback yet ([#1295](https://github.com/A11yDevs/acessilia/issues/1295)). A job that the older reader refuses must be
  processed again from its source.

## Candidate, primary result and adoption

The three MG-02 concepts stay distinct:

- **Primary/routed result** — produced and owned by the existing bootstrap
  path. It stays authoritative. The candidate seam never replaces it.
- **Candidate** — produced by the injected Toolbox seam and stored as
  identity/evidence plus a retained record. Bootstrap does **not** adopt it.
- **Adoption** — only the planned `dual-provider-fusion` handler consumes a
  verified candidate, once per obligation, and writes a separate
  `fusion-adoption` artifact. The candidate evidence says what the Toolbox
  produced; the adoption says which obligation consumed which verified
  candidate and payload.

## Integration points

| File | Role |
| --- | --- |
| `libs/core/src/acessilia_core/manifest/toolbox_fusion_candidate.py` | Strict parser, verifier, typed failures and publishable evidence. No adoption, routing or fusion computation. |
| `libs/core/src/acessilia_core/manifest/toolbox_fusion_candidate_records.py` | Candidate/reuse records and producer orchestration. The candidate record retains the exact request and result text so the planned handler can recheck the trusted digest without recomputing fusion. |
| `libs/core/src/acessilia_core/pipeline/fusion.py` | `FusionCandidateInvocation`, `FusionCandidateExchange`, `FusionCandidateProvider`, `consume_fusion_candidate` and `fusion_payload_from_candidate`. The provider is injected; no transport is defined. |
| `libs/core/src/acessilia_core/manifest/toolbox_extractor.py` | Optional `fusion_candidate_provider`. When a provider is present and returns an exchange, the candidate is verified and preferred; otherwise the local producer runs as the explicit transitional fallback. The local path's record shape is unchanged. |
| `libs/core/src/acessilia_core/pipeline/handlers/fusion.py` | Planned consumption through the candidate-aware reuse path. Local fallback only when no candidate was ever recorded; a recorded-but-unusable candidate is refused. |
| `libs/core/src/acessilia_core/pipeline/handlers/fusion_candidates.py` | Candidate record verification and the distinct adoption artifact. Kept separate to respect the module-size limit and make the candidate/adoption split explicit. |

### Fail-closed behavior

- A present candidate that is missing, corrupt, tampered, stale, for another
  source, or has an inconsistent digest raises a typed failure. It does not
  silently run local fusion.
- Cancellation and authority refusals keep the existing propagations; the
  candidate path adds no retry, alternate provider or local fallback.
- A deployment with no candidate producer preserves today's behavior: the
  local producer runs and its reuse record keeps its historic shape. That is
  the documented transitional fallback, not a second implementation of the
  candidate semantics.

### Contract-forced choices

1. The consumer payload keeps the shape the existing fusion consumers read
   (`status: "succeeded"`, `provider: "<primary>+<secondary>"`, `document`,
   `fusion_stats`, `fusion_evidence`). The contract's own candidate status is
   preserved separately in the evidence, so candidate and adoption remain
   distinguishable.
2. The reader requires the published composition version
   (`fusion-candidate/1.0.1`) and one of a closed set of Docstruct versions
   (`0.6.3`, `0.6.4`, `0.6.5`, `0.6.6`, `0.6.7`, `0.6.8`), and records the one it received. The set lets the Core
   and the Toolbox be deployed separately. Another revision needs a consumer
   update; silently accepting another runtime would weaken the contract.
3. The request's `document_id`/`revision` are caller-supplied context. The
   preparatory provider seam is test-injected; production supplies no such
   context until the authorized binding defines it.

## Method catalog, aliases and retirement

No public capability exists yet, so this slice makes **no** catalog change:

- `dual-provider-fusion` keeps its existing `document.structure.extract`
  requirements;
- `single-provider` is unchanged;
- `table-smart-fusion`, `skeleton-order`, `rescue-omitted` and the judge's
  prefilter were transitional at this slice; #1130 (C-05) has since moved them
  onto the published `document.fusion.compare@1`, and `agreement-rule` was
  retired with them (`D-F2-3`). This section records the state at F1b;
- no alias was retired at this slice.

A test (`test_catalog_does_not_advertise_an_unpublished_fusion_capability`)
keeps the catalog from claiming a capability the Toolbox does not publish. The
catalog activation and the retirement of local fusion, comparison and
normalizers belong to the public-binding change.

## Differential evidence

`libs/core/tests/test_toolbox_fusion_candidate_contract.py` compares the
current local producer (`docstruct.fusion.payload.fuse_extraction_payloads`,
Docstruct 0.6.1 in the Core workspace) with the five dual `expected_candidate`
values published by Toolbox PR #266 (Docstruct 0.6.0). Document, stats and
per-page evidence match exactly for:

- `dual-two-page-auto-pick`;
- `dual-partial-overlap-degrades-per-page`;
- `dual-repetition-primary-only`;
- `dual-repetition-secondary-only`;
- `dual-repetition-both`.

The three repetition cases characterize today's behavior, including the #992
self-reference limitation; matching them does not establish correctness. The
comparison is fixture evidence, not live-provider or cross-process evidence.

The negative cases mutate the published result (text, status, mode, provider,
stats, and a malformed secondary digest) and expect a binding refusal both
with the original trusted digest and with a digest recomputed from the
altered bytes. The copied `tampered-secondary-digest` case uses a
61-character value, so it is refused by digest syntax before it reaches the
source-digest binding check; a Core-side `test_well_formed_tampered_secondary_digest_is_refused`
exercises that binding path separately with a well-formed but wrong
64-character digest, without touching the byte-identical Toolbox copy.
Additional tests cover corrupt sources, missing/incompatible sources, an
unsupported strategy, stale versions, duplicate JSON keys, non-finite
numbers, depth and element limits, trusted-digest mismatch, an empty dual
candidate (accepted, matching the composition's own verifier), strict
source validation (a coerced numeric-string field is refused, matching the
contract's `strict=True`), and the `Mapping` input form (bound by the same
byte/depth limits as bytes and text).

`test_independent_envelope_construction_is_verified` builds one of the
published cases' wire envelope with `toolbox_fingerprint_reference`, a
literal copy of `acessilia_toolbox.core.fingerprint`'s own
`canonical_json`/`fingerprint_bytes` kept apart from
`toolbox_fusion_candidate.py`. Every other positive/negative test builds its
envelope with `toolbox_fusion_candidate`'s own `canonical_json`/`digest`; a
wrong encoding or fingerprint formula there would make every one of those
tests pass while rejecting every real candidate. This one test does not
depend on that implementation to build its input.

## Consumer guards

`libs/core/tests/test_toolbox_fusion_candidate_consumer.py` injects the only
preparatory producer (a fixture exchange) and proves:

- a present candidate suppresses the local fusion entirely;
- bootstrap returns the primary elements, never the fused candidate;
- the planned handler adopts a verified candidate and writes distinct
  adoption evidence;
- a present-but-corrupt candidate, a candidate for another source, and a
  candidate record without a reuse record all fail closed without calling the
  local producer, by propagating `FusionCandidateBindingError` rather than
  becoming an ordinary failed `MethodResult`;
- a mono candidate is refused for a dual invocation, and a mismatched
  request strategy is refused, even when the candidate's own sources match;
- a provider error and a typed cancellation propagate without invoking the
  local producer;
- warm reuse verifies without recomputing fusion.

`FusionCandidateBindingError` propagating out of the handler is, by itself,
not enough: `ExecutorAgent._run_obligation_handler` only withholds the
ordinary alternative-method replan for a short list of known refusal types
(`ToolboxAuthorityMismatch`, `ToolboxAuthoritySubstituted`,
`ToolboxAuthorityUnconfirmed`, `ToolboxOperationCancelled`,
`ToolboxProviderOutputInvalid`). `FusionCandidateBindingError` is added to
that list for the same ADR-0040 reasoning Toolbox output-contract failures
already get; `tests/test_dual_provider_fusion.py::test_pddl_does_not_replan_a_refused_dual_fusion_to_single_provider`
is parametrized to cover it end to end through the real executor.

## Remaining gaps and decisions

- **Public binding**: a maintainer-authorized minimal Toolbox capability (and
  its transport/contract registration) is required before production can
  produce a candidate. Until then the candidate seam has no production
  producer and the local fusion remains the supported path.
- **Supported combinations and rollback**: #804 lists fusion granularity,
  supported combinations and rollback/exit criteria as open decisions. This
  slice exercises dual `docling`+`mineru` fixtures only; it does not select a
  provider pair, deployment transition or rollback policy.
- **Retirement**: local fusion, `table-smart-fusion`, `agreement-rule`, the
  `pipeline/secondary.py` pairing/normalizers and the SDK `operations/fusion`
  composition remained at this slice. They are retired only after every
  consumer switches and the predecessor handles in-flight work, per MG-06/MG-07.
  Since then #1130 retired `agreement-rule` (out of the catalogue, into
  `LEGACY_V23_METHODS` for `adjudicate-page`), removed the local comparison of
  the four consumers and the `pipeline/secondary.py` box pairing; the local
  fusion and the SDK composition remain.
- **Live qualification**: no real provider, network call, cache store or
  interruption experiment is claimed. The Core differential uses Docstruct
  0.6.1 against the Toolbox's 0.6.0 fixtures.
- **F1b status**: this is a preparatory consumer, not F1b completion, and not
  release acceptance.
