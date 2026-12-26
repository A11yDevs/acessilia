# Changelog

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](CHANGELOG.pt-br.md)

The SDK is a public API for scripts and benchmarks (#402). Changes that a caller
can see are recorded here, newest first.

## Unreleased

- **Added** `ToolboxCanonicalExportClient`, `ToolboxDocxClient` and `ToolboxPdfUaClient`
  take `object_markers`, the words of the markers around each picture, table and formula
  (#1305). A Toolbox without the option refuses the request. The development version
  is 0.9.1, so that a Core that uses the option can require it.
- **Changed** The four exports refuse an answer whose `provenance.input_fingerprints` does
  not name the bytes that were sent, before the download (#1305). `source` names only the
  document, not the options.
- **Changed** The default provider of `audio.synthesize` is `piper-tts` (ADR-0045);
  it was `edge-tts`. `ToolboxAudioClient.synthesize` takes no `voice` to use the
  provider's default one.
- **Changed** `read_normalization` also accepts `docstruct-text` 1.1.1 with
  Docstruct 0.6.8, whose `norm_fix` is the one of 0.6.7 (#1307).
- **Changed** `read_normalization` also accepts `docstruct-text` 1.1.1 with
  Docstruct 0.6.7, whose `norm_fix` is the one of 0.6.6 (#1307).
- **Changed** `read_normalization` also accepts `docstruct-text` 1.1.1 with
  Docstruct 0.6.6, whose `norm_fix` is the one of 0.6.5 (#1302).
- **Changed** `read_normalization` also accepts `docstruct-text` 1.1.1 with
  Docstruct 0.6.5, whose `norm_fix` is the one of 0.6.4 (#1282).
- **Removed** `acessilia_sdk.operations` (`formula`, `page_judge` and `fusion`,
  with `Step`, `FormulaCrop` and the other result types) and the execution behind
  the `formula` and `judge` commands (#639, #804). The SDK composes no document
  operation any more. The two commands call no Toolbox, name on standard error
  the capabilities to call instead and exit with status 3; their names leave in
  the next major version. `formula_document` and `judge_document` leave
  `acessilia_sdk.cli`. The atomic clients do not change, and the README's
  "Deprecated commands" maps each removed name to its calls.
- **Breaking** `ToolboxDocxClient` and `ToolboxPdfUaClient` call version 2 of
  their capabilities (AEP-0002, task 12A-3). `export` takes the canonical
  document with its `revision` and `lang`, not a Pandoc AST, and the PDF/UA one
  takes `max_attempts`, the renders the Toolbox may spend on refused formulas
  (0 to 8). A request above `MAX_REQUEST_BYTES` (16 MiB) raises
  `ToolboxUploadTooLarge` without a call. A Toolbox without version 2 is refused.
- **Removed** `acessilia_sdk.toolbox.clients.pandoc_export`, with
  `PandocExportClient` and `pandoc_payload`.
- **Added** `ToolboxCanonicalPrepareClient` for `document.canonical.prepare@1`
  (AEP-0002, task 12B): it sends accepted elements, pages assembled before or
  plain text, and refuses an answer of another capability, provider or contract,
  or one whose source or digests do not match. The runtime versions stay in the
  envelope for the caller to accept. `toolbox_canonical_prepare_provider`
  defaults to `docstruct-canonical`, and
  `toolbox_canonical_prepare_timeout_seconds` to 60.
- **Added** `ToolboxCanonicalExportClient` for `document.export.canonical@1`
  (AEP-0002, task 12A-2): it sends a canonical document with the profile its
  caller authorizes, refuses
  an answer of another capability or provider, or one that does not name the
  same source, revision, digest, format and profile, and downloads the verified TXT or HTML. The
  receipt is not downloaded, and the runtime versions stay in the envelope's
  `provenance` for the caller to accept. `toolbox_canonical_export_provider`
  defaults to `docstruct-export`, and `toolbox_canonical_export_timeout_seconds`
  is the client's own timeout. `document_digest` computes `source.digest`.
  A request above `MAX_REQUEST_BYTES` (96 MiB, the capability's limit) raises
  `ToolboxUploadTooLarge` without a call.
- **Added** `download_artifact(size_bytes=...)` refuses a file whose length is
  not the declared one, before it replaces the destination.
- **Added** `SplitInfo.deprecated` in the dataset results, an optional field the
  Toolbox now publishes.
- **Added** `endpoint_serves`: whether one endpoint publishes the given
  capabilities and providers and has its artifact storage available, read from
  its catalogue and from the `storage` check of `/v1/ready`.

## 0.8.0 (2026-12-24)

- **Added** `ToolboxStructureArrangeClient` for `document.structure.arrange@1` (#804), with the `toolbox_structure_arrange_provider` setting (default `docstruct-arrange`), and `ToolboxError.capability`, which a caller of several capabilities may set to say which one failed.
- **Added** `grant_recovery`, `recovery_permission`, `may_submit` and the `RecoveryPermission` protocol in `acessilia_sdk.toolbox.recovery` (#1068). The owner of an automatic recovery may put in it a permission that says which calls may be submitted. Without one, a recovery refuses every submission, as before.
- **Added** `ToolboxProviderExecutionFailed`, a subclass of `ToolboxError` for `502 provider_execution_failed`: the provider was reached and failed on this input. As before, it is neither retried nor failed over, and `except ToolboxError` still catches it. Code that compares `type(exc) is ToolboxError` must include it.
- **Changed** The default provider of `math.recognize@2` (`toolbox_math_recognize_v2_provider`) is `pp-formulanet` instead of `rapid-latex-ocr` (#1068, D5). It needs a Toolbox that binds `pp-formulanet` to version 2 (A11yDevs/acessilia-toolbox#339); an older one refuses the request. A caller that sets the provider is not affected.
- **Fixed** `read_normalization` accepts the runtimes the Toolbox publishes for
  `document.text.normalize@1`: `docstruct-text` 1.1.1 with Docstruct 0.6.3 or
  0.6.4, besides 1.0.0 with 0.5.8. `SUPPORTED_RUNTIMES` lists the accepted pairs
  and any other one is still refused. `NormalizationProvenance.provider_version`
  is the version received, and a different `model_versions.provider` is refused. `PROVIDER_VERSION` and `DOCSTRUCT_VERSION` keep their
  values and now name only the first supported runtime.
- **Fixed** `make_client` passes `toolbox_math_recognize_v2_provider` from
  `ToolboxClientConfig.providers` to `ToolboxMathClient`, which ignored it and
  always asked for the default. A configuration that already names a provider
  there now calls it: one that does not serve `math.recognize@2` fails with the
  Toolbox's typed error, and no other provider is tried. A missing or empty key
  keeps the default (`pp-formulanet`), an explicit `recognize_v2_provider`
  still wins, and `toolbox_math_recognize_provider` selects only version 1.
- **Added** `ToolboxDurableClient.confirm_provider` and `toolbox.catalog.published_providers` (#1068): whether the primary endpoint serves one version of a capability with a provider, read from the catalogue. `/v1/providers` names no version, so a snapshot cannot tell.
- **Added** `ToolboxDurableClient.submission_authority` (#1068): the authority of the primary endpoint when it accepts durable submissions of a capability, confirmed without admitting anything, and `ToolboxAuthorityUnconfirmed` otherwise.
- **Added** `ToolboxAudioClient` for `audio.synthesize@1` (#643): it uploads the text, forwards the voice and the language, and downloads the verified MP3 artifact the Toolbox stores. The `toolbox_audio_provider` setting defaults to `edge-tts`, and `toolbox_audio_timeout_seconds` is the client's own timeout.
- **Breaking** `acessilia_sdk.operations.fusion.extract_dual_fused` is a deprecated alias over `document.fusion.candidate@1` (#1136, D-F3-5): the `policy` keyword is removed and a keyword-only `candidate` (`ToolboxFusionCandidateClient`) is required; a call passing `policy=` or omitting `candidate` raises `TypeError`. The candidate runs its `default` strategy; a caller that needs a `FusionPolicy` calls `extract_dual_payloads` and fuses the two payloads itself. It emits `DeprecationWarning` when awaited and is removed when no first-party caller remains and at least one SDK minor release has shipped carrying the deprecation, or at the next SDK major, whichever comes first.
- **Changed** The formula chain calls `math.recognize@2` and `pdf.render@3`
  (#1131, C-08). `recognize_formula` sends the region by artifact reference --
  the render's own artifact -- instead of uploading a temporary crop, reads the
  published `artifact/math-recognition-result@2` document (`outcome`,
  `candidates`, `equation_number`, `provenance`) and ranks nothing locally:
  `FormulaCandidates` is replaced by `FormulaRecognition`. `crop_formula_region`
  sends the box as `raw_clip` with `clip_min_side` and `clip_policy`, so the
  Toolbox applies the best-effort crop; `FormulaCrop` keeps the artifact and the
  bytes. `ToolboxPdfClient.render` gains `pdf.render@3`'s parameters
  (`shrink_to`, `raw_clip`, `clip_min_side`, `clip_policy`) and calls version 3
  only when one of them is given, so every existing caller keeps calling
  `pdf.render@2`; `RenderedPage` reports `applied`, `no_op_reason` and an
  `image` that is `None` when the render produced nothing. `ToolboxMathClient`
  gains `recognize_v2`/`recognize_v2_result` on their own provider key
  (`toolbox_math_recognize_v2_provider`, default `rapid-latex-ocr`).
- **Removed** `plan_downscale` from `acessilia_sdk.toolbox.clients.pdf`: it
  read PNG/JPEG dimensions with `docstruct.imaging` to plan a `max_side`, which
  the Toolbox now decides for `shrink_to`. `validate_shrink_to` is its pure
  replacement -- no image is decoded and no imaging library is imported -- and
  `raster_suffix` labels the upload from its first bytes.
- **Added** Several contract versions of one capability id in the SDK registry
  (`pdf.render@2`/`@3`, `math.recognize@1`/`@2`): every client names the version
  it was written against, the version-agnostic helpers keep the id's default
  entry, and `ToolboxPdfClient`/`ToolboxMathClient` call their version
  explicitly. A `Requirement` names the version it calls too, so
  `missing_requirements` checks that published revision instead of the id's
  default one.

- **Changed** 413 `payload_too_large` now raises `ToolboxUploadTooLarge`, the
  same type as the 413 `upload_too_large` deployment cap, deliberately: both
  refuse the extent of the request, neither is retried or failed over, and the
  raised message names which ceiling answered. The code reports a capability's
  own tighter input ceiling, published by the Toolbox in
  A11yDevs/acessilia-toolbox#311; classifying it keeps the mapping fixture in
  step with that release. No new public error, no change to the existing
  `upload_too_large` semantics, and the SDK contract fixture now pins the pair.
- **Deprecated** the `formula` and `judge` commands of `python -m acessilia_sdk`
  (#639, #804). They will be removed in the next major version. Each prints one
  line on standard error, also shown in its help and when its arguments are
  invalid, naming the capabilities to call with the Python clients instead: `pdf.render@3`, `math.recognize@2`, `math.convert` and
  `math.verbalize` for `formula`; `pdf.render@2` and `document.adjudicate.page`
  for `judge`. The JSON on standard output and the exit codes do not change, and
  both still run their composition in the SDK. That composition leaves
  after a minor version has shipped this notice and before gate G04 of the Core
  0.3.0 release, which may come before the major version; the README's "Deprecated commands" states both steps.
- **Deprecated** `acessilia_sdk.operations.formula`: `crop_formula_region`,
  `recognize_formula`, `convert_formula`, `verbalize_formula`, `speak_formula`
  and `formula_chain` emit a `DeprecationWarning` when awaited, and otherwise
  behave as before. Call `ToolboxPdfClient.render` (the box as `raw_clip`),
  `ToolboxMathClient.recognize_v2_result`, `convert` and `verbalize` instead;
  no composite capability replaces them. The module imports no docstruct any
  more: its box type is structural and its origin rule is local, pinned
  against docstruct's own comparison by a test. The `formula` command
  does not emit this warning; its own deprecation is above. The alias is removed when no first-party caller
  remains and at least one SDK minor release has shipped carrying the
  deprecation, or at the next SDK major, whichever comes first; `FormulaCrop`
  and `Step` then move to their own modules. The README states the known
  consumers (#1136, D-F3-5).
- **Added** `conversion_text` and `verbalization_text` in
  `acessilia_sdk.toolbox.clients.math`: the readers of a `math.convert` answer
  (by direction) and of a `math.verbalize` answer, moved out of the formula
  operations so the core and the alias read them the same way.
- **Deprecated** `acessilia_sdk.operations.page_judge`: `render_judge_page`,
  `judge_page` and `page_judgement` emit a `DeprecationWarning` when awaited,
  and otherwise behave as before. Call `ToolboxPdfClient.render` and
  `ToolboxAdjudicateClient.judge_page` instead; no composite capability replaces
  them. The `judge` command does not emit this warning; its own deprecation is
  above. The alias is
  removed when no first-party caller remains and at least one SDK minor release
  has shipped carrying the deprecation, or at the next SDK major, whichever comes
  first. The README states the known consumers (#1136, D-F3-5).
- **Changed** Caller-facing text raised or printed by `acessilia_sdk.toolbox.catalog`,
  `acessilia_sdk.toolbox.client` and `acessilia_sdk.cli` now resolves through
  `acessilia_sdk.i18n` (pt-BR and en catalogs under
  `acessilia_sdk/toolbox/locales/`) instead of hand-written strings, per the
  maintainer's language-policy decision for #1120. Each module keeps its own
  previous default: `catalog`'s messages, previously hardcoded Portuguese
  (including the shared `capability_unavailable_reason` helper introduced by
  #1114), still default to `pt_BR` — unchanged, since Core's
  `test_toolbox_availability_gate.py` depends on that exact wording; `client`'s
  and `cli`'s messages default to `en_US`, matching every one of their
  messages but two: `client`'s `health()` timeout and connection-failure
  messages were themselves hardcoded Portuguese before this change (no caller
  matched on that text) and are now English by default, with the previous
  Portuguese wording moved to the `pt_BR` translation. Both languages are now
  available for every converted message, selected per task with
  `acessilia_sdk.i18n.context.set_request_locale(...)`. No exception type,
  raising condition or return shape changed; only the message text moves
  into the catalogs.
- **Changed** `TOOLBOX_CAPABILITIES` now binds `math.convert` and
  `math.verbalize` to `contract_version=2` (reusing `mathml@1` and
  `verbalized@1`), consuming the Toolbox's in-process `bare_latex` and
  `named_operators` preparation (Lot 2a/2b). A Toolbox that only publishes `@1`
  is rejected fail-closed by the `#848` availability gate and failover checks,
  while coexisting `@1` and `@2` remain accepted (#1112).
- **Added** `ToolboxFusionCandidateClient` (`acessilia_sdk.toolbox.clients`)
  for the published `document.fusion.candidate@1` capability, along with the
  `toolbox_fusion_candidate_provider` provider default (`docstruct-fusion`) and
  result binding (`fusion-candidate-result@1`). The client only transports the
  request/response JSON envelope; parsing, verification, and any adoption
  decision stay in the Core (#1117, #804 F1b).
- **Changed** `CatalogSnapshot.capabilities` (`acessilia_sdk.toolbox.catalog`)
  now tracks every version a Toolbox publishes per capability as a
  `frozenset[int]` instead of collapsing them to the highest one. The new
  public `capability_unavailable_reason` helper backs both
  `missing_requirements` and `_require_published` with version membership
  checks, so a Toolbox publishing `@1` and `@2` side by side no longer
  rejects a client that still requires `@1`. `catalog_document` (the
  `python -m acessilia_sdk ... catalog` command) now prints each
  capability's versions as a sorted list instead of a single integer; this
  is an unversioned inspection-output change, not a public contract (#1114).
- **Changed** 409 `operation_cancelled` now raises `ToolboxOperationCancelled`,
  a direct `ToolboxError` outside the unavailability and contract-violation
  families and excluded from `FAILOVER_ERRORS`: it is never retried or failed
  over. `acessilia_sdk.operations.fusion.extract_dual_fused` propagates it
  unchanged from either provider instead of degrading to the surviving one or
  raising `DualFusionUnavailable`, and cancels the still-running sibling
  extraction rather than leaving it to finish in the background (#1003).
- **Changed** The remaining published Toolbox error codes now have typed SDK
  errors: 404 `dataset_not_found`, `split_not_found`, `item_not_found` and
  `operation_not_found` raise their own `Toolbox*NotFound` classes instead of
  falling back to `ToolboxArtifactNotFound`; 409 `provider_not_bound` raises
  `ToolboxProviderNotBound` (a `ToolboxCapabilityError`); 413
  `upload_too_large` raises `ToolboxUploadTooLarge`. None is retried or failed
  over, and bare/legacy 404s keep `ToolboxArtifactNotFound`. A shared
  `ToolboxResourceNotFound` base keeps artifact/id fallback treating any typed
  resource 404 as not-found. The `(status, code)` mapping is pinned by a
  generation-annotated Toolbox taxonomy fixture, and CI compares it with the
  published Toolbox source; 502 `dataset_provider_error` remains a
  `ToolboxProviderUnavailable` so retry/failover is preserved.
- **Fixed** `pdf.render@2` clip metadata and `document.text.spans@1` span
  numbers now reject integers outside the finite-float range, plus NaN and
  infinity in spans, with `ToolboxContractViolation`; no `OverflowError`
  escapes (#1016).
- **Changed** An HTTP 404 carrying `capability_not_found` now raises
  `ToolboxCapabilityNotFound`, and one carrying `provider_not_found` raises
  `ToolboxProviderNotFound`; both subclass `ToolboxCapabilityError`. The legacy
  400 responses with those codes map to the same types. A 404 without them,
  including `artifact_not_found`, keeps `ToolboxArtifactNotFound`. Neither
  typed configuration error is retried. Capability execution does not fail over
  on them; artifact download advances to the next compatible endpoint, as
  ADR-0014 defines for 404, and a mixed all-endpoint failure keeps each typed
  cause (#949).
- **Fixed** `plan_downscale` declines any positive integer before converting it
  to a float, so an integer beyond the float range no longer raises
  `OverflowError`; non-positive and non-finite scales keep the documented
  `ValueError` (#864).
- **Fixed (0.7.1 review)** Direct `NormalizationBatch` construction now validates
  canonical payload/target agreement, strict DTOs, limits and uniqueness once,
  before any HTTP attempt. Caller lists are snapshotted; retries reuse the same
  validated immutable bytes (#950).
- **Added (0.7.1)** `ToolboxTextNormalizeClient` for the published
  `document.text.normalize@1` contract, generated strict target/result models,
  immutable request batches (256 targets / 1 MiB serialized UTF-8), shared
  provider fingerprint vectors and provenance/count/order/flag validation.
  `toolbox.text_normalization` exports the protocol helpers and DTOs; provider
  configuration remains explicit. No local normalization fallback (#929).

- **Changed** `ToolboxUnavailable` now chooses a message that fits its causes
  instead of always claiming unavailability. When at least one cause is not
  exclusively a timeout or an unavailable instance (for example a
  `ToolboxContractViolation`, the bare `ToolboxError` of an unmapped HTTP 500,
  or a capability/catalog rejection), the message is
  `No Toolbox provider completed the request (...)`. The wording is generic
  across capabilities and does not assert that the provider executed the
  request; the typed causes keep that distinction. `causes` still lists every
  failure and its order, and the default wording for timeout/network causes is
  unchanged (#700).
- **Docs** `extract_dual_fused` now states that every `ToolboxError` degrades,
  a contract violation included, and that the core extractor classifies a
  contract violation the same way in dual mode while its permanent document
  rejections still fail the job from the primary (#699).
- **Changed** `DualFusionUnavailable` now builds its default message from
  `failures`, appending `provider: ExceptionType` for each entry (for example
  `No provider available for extraction (docling: ToolboxContractViolation;
  mineru: ToolboxProviderUnavailable)`). The `No provider available for
  extraction` prefix is kept, so callers matching it keep working, and an
  explicit `message` is still honoured. A provider that answered outside the
  envelope is no longer misdescribed as unavailable, though the kept prefix
  still says so -- the parenthetical names the real failure type (#672).

## 0.7.0 (2026-11-24)

- **Added** `plan_downscale` in `acessilia_sdk.toolbox.clients.pdf`: the pure
  decision `downscale_image` makes before it touches the Toolbox. It validates
  `scale`, reads the PNG/JPEG header dimensions and returns the render's
  `max_side` with the file suffix, or `None` when the image would not shrink.
  `downscale_image` now uses it, and the Core's vision payload skips
  unshrinkable images from the same rule instead of repeating it (#636).

## 0.6.0 (2026-11-22)

- **Added** `resolve_findings` in `acessilia_sdk.i18n.translation`: formats
  structured `(msgid, kwargs)` findings through a caller-supplied locale
  lookup, so validation results can be localized without reconstructing
  arguments from formatted strings (#656).

## 0.5.0 (2026-11-22)

- **Added** `client_timeout_keys()` in `acessilia_sdk.toolbox.clients`: the
  `timeout_key` of every exported client that has its own timeout, for a
  caller building a `ToolboxClientConfig` from its settings (#656).

## 0.4.0 (2026-11-22)

- **Added** `acessilia_sdk.i18n.translation` with `compile_catalog`,
  `catalog_for`, `gettext` and `ngettext`: in-memory `.po` compilation, the
  default-locale/English fallback and gettext/plural lookup. The owner supplies
  the catalog directory and locale policy (#712).
- **Added** `acessilia_sdk.i18n.context` with the per-task locale override
  (`request_locale`, `set_request_locale`, `reset_request_locale`); the core
  keeps the server-side policy and composes the two (#712).
- **Added** `acessilia_sdk.i18n.negotiation` with candidate expansion, shell
  hints and Babel-backed negotiation (`negotiate_locale`,
  `negotiate_server_locale`); the caller supplies the available locales and
  default, so the SDK imposes no application policy (#712). The SDK now
  depends on Babel for this generic infrastructure.
- **Added** `acessilia_sdk.i18n` with `parse_locales` and `normalize_locale`,
  the generic locale-list parser and normalizer shared by the core and the
  service. The core keeps its catalogs and policies; the rest of the
  infrastructure moved in the same release (#712).
- **Fixed** `extract_dual_fused` rejects a `document.structure.extract` answer
  whose `status` is not `succeeded`, even when it carries a `document` object;
  it is recorded as a `ToolboxContractViolation` without a `Step`, matching the
  transport contract (#698).
- **Fixed** `acessilia_sdk.runtime.run_sync` also closes the coroutine when
  `asyncio.run` fails before an event loop takes ownership -- for example a
  custom event loop policy whose `new_event_loop` raises, or resource
  exhaustion -- so the no-loop path no longer leaks it into a later
  `RuntimeWarning: coroutine ... was never awaited` (#668). The docstring now
  covers both paths.
- **Fixed** `extract_dual_fused` treats a `document.structure.extract` answer
  outside the envelope (not a JSON object, or without its `document` object) as
  a `ToolboxContractViolation` recorded in `failures`, without emitting a
  `Step`, instead of a successful step with an invalid payload; on the artifact
  path the violation does not trigger an upload retry. This keeps
  `DualFusionUnavailable` from raising with an empty `failures` map (#635).
- **Fixed** `acessilia_sdk.runtime.run_sync` now closes the coroutine when the
  worker setup fails -- copying the context, creating the executor or
  submitting the work -- instead of leaving it unawaited and later emitting
  `RuntimeWarning: coroutine ... was never awaited` (#634). Its docstring now
  documents that, inside a running event loop, it blocks that loop until the
  worker thread finishes.
- **Changed** `acessilia_sdk.runtime.run_sync` now copies the caller's
  `contextvars` context into its worker thread when called inside a running
  event loop, so `operation_context` and request-scoped variables propagate
  across the sync/async boundary (#612).
- **Added** `check_renderable` and `downscale_image` in
  `acessilia_sdk.toolbox.clients.pdf` (#612): pre-validation of source media
  types against `RENDER_MEDIA_TYPES` and PNG/JPEG downscaling composing
  `docstruct.imaging.image_dimensions` with `ToolboxPdfClient.render`.
- **Added** `acessilia_sdk.operations.fusion` (`extract_dual_fused`,
  `DualFusionResult`, `DualFusionUnavailable`, ADR-0017, #612): parallel
  dual-provider `document.structure.extract` with `artifact_id` reuse and
  upload fallback on `ToolboxArtifactNotFound`, composed with
  `docstruct.fusion.payload.fuse_extraction_payloads`; when both providers fail
  with `ToolboxError`, raises `DualFusionUnavailable` (subclass of
  `ToolboxProviderUnavailable`) preserving `failures` and `artifact_fallbacks`.
  Tightened the `acessilia-docstruct` dependency floor to `>=0.5.8,<0.6`.

- **Added** the `judge` subcommand to `python -m acessilia_sdk` and its
  `judge_document` helper in `acessilia_sdk.cli` (ADR-0017, #614): renders a
  page with `page_judgement`, sends two candidate transcriptions (inline or
  from UTF-8 files) to `document.adjudicate.page`, optionally saves the
  rendered PNG (`--page-output`), and prints the judgement and step provenance
  as JSON without applying a decision threshold.

- **Fixed** a `502` the Toolbox answers with `code: "provider_execution_failed"`
  (the provider was reached and failed on the document) raising
  `ToolboxProviderUnavailable`. It now raises a plain `ToolboxError`, as a `500`
  does, so it is neither retried nor failed over to another endpoint. A `502`
  without that code, from a gateway that cannot reach the Toolbox, still raises
  `ToolboxProviderUnavailable` (#608).

- **Added** the page judge, the SDK's second operation (ADR-0017, #470 phase 4):
  `acessilia_sdk.operations.page_judge`. `render_judge_page` renders a whole
  page for the judge (`pdf.render`, 144 dpi, longest side 1600 px);
  `judge_page` asks `document.adjudicate.page` which of two transcriptions the
  page holds and reads `pB` (as `page_judgement_probability` does), `pB_ab`,
  `pA_ba` and `model`; `page_judgement` runs both, forwarding `dpi`,
  `max_side`, `prompt` and `use_remote_cache` to its steps. An answer without
  a valid `pB` is a judgement whose `p_b` is `None`. Typed errors are raised
  unchanged.

- **Added** generated dataset REST records and array readers, plus additive typed client methods preserving pagination, nulls, artifact paths and raw sync compatibility (#213).

- **Fixed** typed structure and MinerU layout readers now run docstruct's
  canonical document validation after wire validation. Duplicate element IDs,
  missing parent/page references and other canonical findings raise
  `ToolboxContractViolation` (#585).

- **Added** typed layout and structure readers that reuse docstruct canonical documents and geometry, retain producer metadata and validate both published layout variants (#213).

- **Fixed** `ToolboxMathClient.recognize_result` now reports malformed response
  envelopes/documents as `ToolboxContractViolation` and preserves extension
  fields from complete single-expression records. Legacy formula lists keep
  their existing normalization behavior (#583).
- **Fixed** generated result serialization recursively converts model-valued
  extensions, including nested arrays/maps, to JSON-compatible values (#583).

- **Added** generated bindings for nine selected Toolbox execute documents, additive typed client accessors and render metadata, with bounded schema checks and no new runtime dependencies (#213).


- **Added** operation identifiers and cancellation (ADR-0019): `operation_context`
  and `operation_attempt` attach `task_id`, a stable `operation_id` and a fresh
  `attempt_id` to Toolbox capability and artifact headers, without reading
  settings. `ToolboxOperationClient.cancel` asks every configured endpoint to
  stop an operation, sharing one short timeout, and returns
  `OperationCancelResult` (`cancel_requested`, `cancelled`, `finished`, `failed`
  or `not_found`) instead of raising. `not_found` only when all endpoints
  answered 404; an inconclusive endpoint makes it `failed`. A failed cancel is
  for the caller to record (#409).
- **Added** `convert_formula` and `verbalize_formula` in
  `acessilia_sdk.operations.formula`, one step per capability (`math.convert`,
  in either direction, and `math.verbalize`), each returning a `FormulaText`
  (the text, `""` when the answer has none, and its `Step`). `speak_formula`
  now runs the two; its result is unchanged for answers inside the contract. A caller that handles the two
  capabilities apart, like the core, calls the steps (#470, phase 3).
- **Changed** an answer of `math.convert` or `math.verbalize` outside the
  contract (no document object, or a value that is not a string, `null`
  included) raises `ToolboxContractViolation` in these steps and in
  `speak_formula`, instead of passing for a formula without that text. An
  answer whose document lacks the key is still `""`. `convert_formula` refuses
  a `direction` other than `latex-to-mathml` and `mathml-to-latex` with
  `ValueError`.

- **Added** `acessilia_sdk.operations.formula`, the SDK's first operation
  (ADR-0017, #470 phase 3): `crop_formula_region` renders a formula's box at
  200 dpi with `pdf.render` (a box that cannot be used, or a crop thinner than
  4 units, is no crop, never the whole page); `recognize_formula` sends the
  crop to `math.recognize` and ranks the LaTeX candidates; `speak_formula`
  converts LaTeX to MathML and verbalizes it; `formula_chain` runs the three
  for one formula. Each step reports its capability, provider and parameters,
  and raises the typed errors unchanged. The command line gains `formula`,
  which runs the chain and prints every step as JSON.
- **Changed** the SDK now depends on `acessilia-docstruct` (`>=0.5,<0.6`), for
  `best_effort_clip` and `ranked_latex_candidates`. docstruct is not on a
  package index: install `./libs/docstruct`, or its release wheel, before the
  SDK. Inside the repository, uv resolves it from its path.

- **Changed** `ToolboxEndpoint` now rejects, at construction, a base URL whose
  port is not a number or is outside 0–65535, and any URL `httpx` cannot parse,
  with `ValueError`. A misconfigured `TOOLBOX_BASE_URL` is then reported by the
  availability gate as an unavailable Toolbox instead of surfacing later as
  `httpx.InvalidURL`; the command line's own port check is gone because
  `parse_endpoints` now covers it (#438).
- **Documented** the public API: what each module lists in `__all__`
  (ADR-0018). A name outside it is internal and may change in any release. The
  README's table summarizes it, now including `ToolboxPdfValidateClient`, and
  `tests/test_public_api.py` checks it against `__all__`. No code changed.
- **Added** `page_judgement_probability(document)` in
  `acessilia_sdk.toolbox.clients.adjudicate`: the `pB` of a
  `document.adjudicate.page` answer as a float in [0, 1], or `None` when it is
  missing, not a number, NaN or out of range. The core's reading moved here
  (#402).
- **Added** `RENDER_MEDIA_TYPES` in `acessilia_sdk.toolbox.clients.pdf`: the inputs
  `pdf.render@2` opens (PDF, PNG, JPEG), for a caller to check before it sends
  a file. `render` itself does not check it, as before (#402).
- **Added** `ToolboxPdfClient.text_spans_by_page(file_path, artifact_id, *, pages,
  use_remote_cache)`: the `text-spans@1` page of each requested page, by page
  number. It asks each page once, in order, in calls of at most
  `TEXT_SPANS_MAX_PAGES` pages, and makes no call for no pages; every answer is
  checked as `text_spans` checks it. The core's batching moved here (#402).

## 0.3.0 (2026-11-11)

- **Added** `run`, `upload` to the command line. `run CAPABILITY` calls any
  `execute` capability of the registry through
  `POST /v1/capabilities/{id}:execute`, with the registry's provider and
  contract version unless `--provider` says otherwise, an input given as
  `--file` or `--artifact`, and optional `--language`, `--parameters` (a JSON
  object) and `--no-cache`; it prints the response envelope. `upload FILE`
  stores a file and prints its artifact id. `dataset list | describe | splits
  | items | item | artifact | sample | sync` reach the eight `dataset.*`
  routes through `ToolboxDatasetClient`, so every `rest` capability of the
  registry has a command; `run` refuses a `rest` capability before any
  request and names that command, and refuses a capability outside the
  registry. Every command reports each endpoint it fails over from on
  standard error (#402).
- **Changed** `--timeout` without a value: `catalog` keeps its 10 s; `run`,
  `upload` and `download` use the clients' default, since a capability can run
  for minutes. Before this release `download` also defaulted to 10 s.
- **Added** a command line, `python -m acessilia_sdk` (`acessilia_sdk.cli`):
  `catalog` prints the first endpoint's catalogue as JSON, and `download`
  fetches a stored artifact, checked against its digest and written
  atomically, trying the endpoints in order. Configuration comes only from
  arguments (`--endpoint`, `--api-key-file`, `--timeout`); exit status 1 for
  a Toolbox or file-system failure, 2 for invalid arguments (#402).
- **Added** `recognized_formulas(document)` (`acessilia_sdk.toolbox.clients.math`):
  the formulas of a `math.recognize@1` document as one list, whichever of its
  two shapes the provider answers with (`artifact/latex@1` from the chip
  models, a `formulas` list from `docling-math`). It moved unchanged from the
  core's `toolbox_math_tools`, which keeps what to do with the result (#402).
- **Added** `artifact_endpoint_urls(*clients)` and `one_artifact_endpoint(*clients)`
  (`acessilia_sdk.toolbox.artifacts`): the URLs a set of clients may address,
  and whether an artifact id can be shared among them (at most one URL;
  ADR-0006, ADR-0013). They were private helpers of the core's extractor,
  which keeps the decision to upload or send the file (#402).
- **Added** `ToolboxDatasetClient.list_all_items(dataset_id, split, *,
  revision, limit, page_size)`: every item of a split, or the first `limit`,
  read page by page on one client (`MAX_PAGE_SIZE = 1000`, the Toolbox's cap);
  a failed page raises its typed error rather than returning a partial list.
  The benchmark harness pages with it (#402).
- **Added** `read_catalog` takes an optional `api_key`, used when the endpoint
  has no key of its own, as the capability clients do. The core's
  availability gate passes its clients' key with their primary endpoint
  (#402).
- **Added** `read_catalog(endpoint, *, timeout_seconds)`
  (`acessilia_sdk.toolbox.catalog`): reads one endpoint's catalogue on a
  short-lived HTTP client, with the caller's per-request timeout and no
  retries. The core's availability gate uses it instead of building its own
  client (#402).
- **Added** `ArtifactReference` (`acessilia_sdk.toolbox.reference`), the
  published `artifact/reference@1`, generated from the Toolbox's schema;
  `parse_reference`, which also checks `digest == artifact_id`; and
  `ToolboxArtifactClient.upload_reference`. `upload()` and `ArtifactRef.parse`
  are unchanged (#185).
- **Changed** The registry's `output_schema` and `idempotent` are generated
  from the Toolbox's published contract by the core's
  `scripts/generate_sdk_bindings.py` (#213); the allowed ids, versions,
  transports, provider keys and labels stay hand-written in `_selected(...)`.
  `TOOLBOX_CAPABILITIES` is unchanged, field by field.
- **Changed** Retries and failover apply only to capabilities the registry
  marks `idempotent` (ADR-0006, #406). After a timeout or an unavailable
  instance, a call to `dataset.sample` gets one attempt on the first endpoint
  and raises that attempt's error; it was re-sent before, to the same and to
  another endpoint. Idempotent capabilities keep their retries, backoff and
  failover.
- **Changed** `ToolboxCapability` has a required keyword field `idempotent`,
  the manifest's `execution.idempotent` at `contract_version`. Every registry
  entry sets it; only `dataset.sample` is `False` (#406). A caller that builds
  its own `ToolboxCapability` must pass it.

## 0.2.0 (2026-11-09)

- **Added** `ToolboxClientConfig` and `make_client` (`acessilia_sdk.toolbox.config`,
  also exported from `acessilia_sdk.toolbox`). A caller builds every client
  setting as an explicit value and gets a configured client, with no core
  install. The core's `make_toolbox_client` now delegates to it; the clients it
  builds are unchanged (#402, step 1).
- **Added** a test that fails if any SDK module reads the process environment
  (`os.environ`, `os.getenv`, through any name `os` is imported as), as
  ADR-0002 requires.
- `acessilia_sdk.__version__` reports 0.2.0, and a test keeps it equal to the
  version in `pyproject.toml`.

## 0.1.0

The first version, before this changelog: the capability registry, the
transport, the per-capability clients, endpoints and failover, artifacts, the
catalogue, the VLM gateway helpers and `run_sync`.
