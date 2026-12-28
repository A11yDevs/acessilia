# Toolbox × core capability matrix

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](toolbox_capability_matrix.pt-br.md)

> This is the single source of truth for the contract between the core
> (`A11yDevs/acessilia`) and the capability gateway (`A11yDevs/acessilia-toolbox`).
> It is verified mechanically by `scripts/check_capability_contract.py` and by
> `tests/test_toolbox_contract_drift.py`.

## Why this exists

The core reaches the Toolbox by hard-coding capability and provider ids that are
declared in another repository. Nothing verified that both sides still agreed, so
renaming a capability on the Toolbox side produced a client that could only fail
at runtime — the failure surfaced as a `ToolboxCapabilityError` on a customer
document, not as a broken build.

The matrix below is the *contract*. The Toolbox publishes its side as
`contract/toolbox-contract.json`, in its repository and on every release; CI
checks the SDK registry against the file published on the matching Toolbox
branch. The checker also runs against a live Toolbox (`--url`) or against
`tests/fixtures/toolbox-contract.json`, a copy of the published file refreshed
with `scripts/capture_toolbox_contract.py --ref <immutable-toolbox-sha>`, where
the placeholder is the reviewed 40-character commit SHA. Live captures use an
explicit `--out` outside `tests/fixtures` and never replace generation inputs.

## Required capability entry points

A capability is only *actionable* in the core when all four links exist. A
missing link identifies an integration gap; it does not prove the capability is
dead. For Dr.DocBench capabilities, investigate the evidence → obligation →
`problem.pddl` → method → handler → verifiable-effect path, rather than dropping
a capability because it is not currently activated.

| Link | Artifact | Location |
|---|---|---|
| Registry entry | `ToolboxCapability` (id, version, provider setting, output schema) | `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py` |
| Client | `ToolboxCapabilityClient` subclass calling the registered id, built in the core with `make_toolbox_client` | `libs/sdk/src/acessilia_sdk/toolbox/clients/*.py` |
| Provider default | `PROVIDER_DEFAULTS`, read by `TOOLBOX_*_PROVIDER` in `Settings` | `libs/sdk/src/acessilia_sdk/toolbox/capabilities.py` |
| Manifest | `capabilities/*.yaml` | `acessilia-toolbox` |
| Provider registration | `providers-config.yaml` entry with an adapter | `acessilia-toolbox` |

For planning-driven work there are further links: the obligation/method entry in
`DEFAULT_METHOD_COSTS` (`libs/core/src/acessilia_core/manifest/builder.py`), a handler in
`METHOD_HANDLERS` (`libs/core/src/acessilia_core/pipeline/handlers/registry.py`), and real evidence that causes the
compiler to emit the required facts in `problem.pddl`.

## Matrix

Legend for **Call path**: how the core reaches the capability.

| Capability | Client | Core provider default | Toolbox provider | Call path |
|---|---|---|---|---|
| `document.structure.extract` | `acessilia_sdk/toolbox/clients/structure.py` | `TOOLBOX_PROVIDER=docling` | `docling`, `mineru`; the Toolbox also has `nougat` and `teleocr`, which the Core refuses before the first plan | `ToolboxManifestExtractor` → PDDL extraction; with `FUSION_MODE=dual`, also compares the secondary provider and passes page evidence to the manifest builder |
| `document.layout.analyze` | `acessilia_sdk/toolbox/clients/layout.py` | `TOOLBOX_LAYOUT_PROVIDER=docling-layout` | `docling-layout`, `mineru-layout` | no core caller since the legacy pipeline was removed; the SDK client and its E2E tests remain |
| `document.ocr` | `acessilia_sdk/toolbox/clients/ocr.py` | `TOOLBOX_OCR_PROVIDER=docling-ocr` | `docling-ocr`, `mineru-ocr` | no core caller; the SDK client stays, with its unit and E2E tests, available to scripts |
| `math.recognize` | `acessilia_sdk/toolbox/clients/math.py` | version 2: `TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER=pp-formulanet` | version 2: `rapid-latex-ocr`, `pp-formulanet`; version 1: `pp-formulanet`, `docling-math`, `rapid-latex-ocr` | version 2 is the one the core calls (#1131): `toolbox_math_tools.py` → `_enrich_formula_latex`, in the plan's `formula-recognizer` step (formula crops the extractor left without LaTeX). The vision model is the fallback when the image is refused, the capability is unavailable or no candidate agrees with the text layer; an explicit `legitimate_absence` has no fallback. A job of the [commitment pilot](logical-commitment-pilot.md) has no fallback at all: it is refused before any call is reserved when the Toolbox does not serve the selected provider at version 2. Version 1 and `TOOLBOX_MATH_RECOGNIZE_PROVIDER` (`pp-formulanet`) remain only for callers that request version 1 directly |
| `math.convert` | `acessilia_sdk/toolbox/clients/math.py` | `TOOLBOX_MATH_PROVIDER=math-speech` | `math-speech` | version 2 (`bare_latex` and `named_operators` absorbed on `latex-to-mathml`, #1112): `toolbox_math_tools.py` → canonical builder (formula MathML), PDDL `mathml` handler and causal pilot |
| `math.verbalize` | `acessilia_sdk/toolbox/clients/math.py` | `TOOLBOX_MATH_PROVIDER=math-speech` | `math-speech` | version 2 (`bare_latex` and `named_operators` including pt-BR speech absorbed, #1112): `toolbox_math_tools.py` → canonical builder (formula alt text), PDDL `latex-verbalizer` handler and causal pilot |
| `document.math.mark_inline` | `acessilia_sdk/toolbox/clients/inline_math.py` | `TOOLBOX_INLINE_MATH_PROVIDER=docstruct-math` | `docstruct-math` | contract 1 (#1132, C-09): the inline math detection and splice of prose and table cells, previously run in the Core with `docstruct`. `manifest/toolbox_inline_math.py` projects the closed request (the PDF by execute-envelope reference, `pages`, `policy`, `elements` with TOPLEFT placements and Core-computed fingerprints, `overlay_candidates`) and verifies the answer (binding versions, `span_source_digest`, per-item fingerprints, totals); `pipeline/enrichment/inline_math.py` keeps target discovery, the policy, the stale marks and the atomic adoption, and a `spans_unavailable` answer or the capability's catalogue/binding absence is the documented degradation, while an outage, a timeout or a missing source artifact propagates to the executor's failure policy (contract, authority and cancellation errors fail the method). A document past the request bounds (200 pages, 2000 elements, 2000 overlays) is sent in several requests, each with the overlays on its own pages. `inline-math-marker` and `table-enrichment` declare it as an optional call |
| `pdf.split` | `acessilia_sdk/toolbox/clients/pdf.py` | `TOOLBOX_PDF_PROVIDER=pymupdf-pdf` | `pymupdf-pdf` | no core caller; the PDDL engine reads pages through `pdf.render` |
| `pdf.render` | `acessilia_sdk/toolbox/clients/pdf.py` | `TOOLBOX_PDF_PROVIDER=pymupdf-pdf` | `pymupdf-pdf` | version 2 (clip, `max_side`, PNG/JPEG, PNG by reference): PDDL methods `vision-page-inspection`, `pymupdf-region` (region crop) and `vlm-pairwise-judge` (bounded page), and the picture enrichment before planning; no local rendering in the orchestrator |
| `media.inspect` | `acessilia_sdk/toolbox/clients/media_inspect.py` | `TOOLBOX_MEDIA_INSPECT_PROVIDER=pure-media-inspect` | `pure-media-inspect` | `libs/core/src/acessilia_core/toolbox/media_inspect.py` (Toolbox only; no local fallback, ADR-0003), skipped when `TOOLBOX_MEDIA_INSPECT_ENABLED=false` |
| `document.export.pdf_ua` | `acessilia_sdk/toolbox/clients/pdf_ua.py` | `TOOLBOX_PDF_UA_PROVIDER=pandoc-pdf-ua` | `pandoc-pdf-ua` (sidecar `pdf-ua-render`) | `libs/core/src/acessilia_core/export/canonical_export.py`: takes the canonical document at `@2` (Toolbox only, PDF downloaded and verified from `/v1/artifacts`; no local fallback, ADR-0003), skipped when `TOOLBOX_PDF_UA_ENABLED=false` |
| `pdf.validate.pdf_ua` | `acessilia_sdk/toolbox/clients/pdf_validate.py` | `TOOLBOX_PDF_VALIDATE_PROVIDER=verapdf` | `verapdf` (sidecar `verapdf-validate`) | `libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py`: the worker audits the exported PDF/UA (PDF/UA-1), summarizes it in the result e-mail and packages the report; a failure does not fail the job; skipped when `TOOLBOX_PDF_VALIDATE_ENABLED=false`. Every deployment must run `verapdf-validate`: without it, the job page, every result e-mail and Telegram say that the PDF/UA was delivered without the audit |
| `document.export.docx` | `acessilia_sdk/toolbox/clients/docx.py` | `TOOLBOX_DOCX_PROVIDER=pandoc-docx` | `pandoc-docx` (route `/render/docx` of sidecar `pdf-ua-render`) | `libs/core/src/acessilia_core/export/canonical_export.py`: takes the canonical document at `@2` (Toolbox only, DOCX downloaded and verified from `/v1/artifacts`; no local fallback, ADR-0003), skipped when `TOOLBOX_DOCX_ENABLED=false` |
| `document.canonical.prepare` | `acessilia_sdk/toolbox/clients/canonical_prepare.py` | `TOOLBOX_CANONICAL_PREPARE_PROVIDER=docstruct-canonical` | `docstruct-canonical` | `libs/core/src/acessilia_core/pipeline/assembly.py`: the pages and the canonical document, in every job. Toolbox only; no local fallback (ADR-0003). Its failure fails the job, so `/ready` requires the provider. The Core accepts only the versions in `SUPPORTED_ASSEMBLY_VERSIONS` (provider 1.0.0, composition `canonical-prepare/1.0.0` with Docstruct 0.6.4, 0.6.5 or 0.6.6, and `canonical-prepare/1.1.0` with 0.6.6, 0.6.7 or 0.6.8) |
| `document.export.canonical` | `acessilia_sdk/toolbox/clients/canonical_export.py` | `TOOLBOX_CANONICAL_EXPORT_PROVIDER=docstruct-export` | `docstruct-export` | `libs/core/src/acessilia_core/export/canonical_export.py`: TXT and HTML, always exported. Toolbox only, the file is downloaded and verified from `/v1/artifacts`; no local fallback (ADR-0003). Its failure fails the job, except an HTML too large to request, which is left out with a warning, so `/ready` requires the provider. The Core accepts only the versions in `SUPPORTED_EXPORT_VERSIONS` (provider 1.0.0, composition `canonical-export/1.1.0`, Docstruct 0.6.4, 0.6.5, 0.6.6, 0.6.7 or 0.6.8) |
| `artifact.store` / `artifact.retrieve` | `acessilia_sdk/toolbox/clients/artifact.py` (REST `/v1/artifacts`) | — | `minio`, `filesystem` | upload before extraction |
| `dataset.*` (8 capabilities) | `acessilia_sdk/toolbox/clients/dataset.py` (REST `/v1/datasets`) | — | `dataset-github`, `dataset-huggingface` | `scripts/bench/toolbox.py` (benchmark harness, Dr.DocBench) |
| `document.ocr.page` | `acessilia_sdk/toolbox/clients/page_ocr.py` | `TOOLBOX_PAGE_OCR_PROVIDER=qwen3-vl-8b` | `qwen3-vl-8b` (acessilia-toolbox#50) | published; no PDDL method calls it yet |
| `document.adjudicate.page` | `acessilia_sdk/toolbox/clients/adjudicate.py` | `TOOLBOX_ADJUDICATE_PROVIDER=qwen3-vl-8b` | `qwen3-vl-8b` (acessilia-toolbox#50) | `vlm-pairwise-judge` on `adjudicate-page`; thresholds to re-validate on the 8B model |
| `document.adjudicate.region` | `acessilia_sdk/toolbox/clients/adjudicate.py` | `TOOLBOX_ADJUDICATE_PROVIDER=qwen3-vl-8b` | `qwen3-vl-8b` (acessilia-toolbox#50) | published; no PDDL method calls it yet (`rescue-omitted` restores the primary provider's blocks deterministically, #236) |
| `table.recognize` | `acessilia_sdk/toolbox/clients/table.py` | `TOOLBOX_TABLE_PROVIDER=qwen3-vl-8b` | `qwen3-vl-8b` (acessilia-toolbox#50) | published; no PDDL method calls it (`table-specialist`, which had no handler, was retired, #1138) |
| `image.page.orient` | `acessilia_sdk/toolbox/clients/orientation.py` | `TOOLBOX_ORIENTATION_PROVIDER=rapidocr-orient` | `rapidocr-orient` | contract-valid; PDDL trigger and production effect validation pending |
| `document.text.normalize` | `acessilia_sdk/toolbox/clients/text_normalization.py` | `TOOLBOX_TEXT_NORMALIZE_PROVIDER=docstruct-text` | `docstruct-text` | `norm-fix`: contract 1, bounded batches and atomic acceptance per obligation; no local fallback (#929) |
| `document.text.repair_unicode` | `acessilia_sdk/toolbox/clients/unicode_repair.py` | `TOOLBOX_UNICODE_REPAIR_PROVIDER=docstruct-text` | `docstruct-text` | `unicode-repair`: contract 1, one bounded batch call per obligation (`mode="repair"`, negation-overlay host-finding over the whole manifest), plus one `mode="detect"` call the builder/rescue make to feed the detector its batch-level `document_evidence`; no local docstruct fallback (#1118). Raw dict request/response (no generated typed model: nested elements/overlays/results, like `document.fusion.candidate`) |
| `document.structure.arrange` | `acessilia_sdk/toolbox/clients/structure_arrange.py` | `TOOLBOX_STRUCTURE_ARRANGE_PROVIDER=docstruct-arrange` | `docstruct-arrange` | contract 1, one journaled call between the extraction and the obligations (`manifest/toolbox_structure_arrange.py`): page routing, usable ids, equation numbers, reading order, slides, and the heading gaps of the final document. The Core checks the digests, the references and the facts before adopting the answer, and has no local fallback: a failure ends the job naming this capability (#804, [bootstrap facts](architecture/bootstrap-facts-f1a.md)). Raw dict request/response |
| `document.structure.repair` | `acessilia_sdk/toolbox/clients/structure_repair.py` | `TOOLBOX_STRUCTURE_REPAIR_PROVIDER=docstruct-structure` | `docstruct-structure` | contract 1, one capability per `D-F2-1` Option A covering six pure operations (`repair_headings`, `extract_line_numbers`, `chunk_verse`, `join_tail`, `xycut_order`, `detect_heading_gaps`). Detection (`dry_run=True`) feeds the manifest's four layout detectors through `manifest/toolbox_layout_detection.py`; the plan-method handlers `deterministic-heading-repair`, `line-number-extractor`, `verse-chunker`, `tailjoin`/`tailjoin-positioned` and `xycut-order` apply the answer with `dry_run=False` and keep every manifest mutation, id, provenance and message. The methods are declared in the availability gate, so a Toolbox without the capability rules them out; no local docstruct fallback (#1119). `detect_heading_gaps` feeds the manifest's heading-gap needs through `manifest/heading_gaps.py` when an element is restored after the manifest was built (the manifest itself takes the facts of `document.structure.arrange@1`, #804) (`D-F2-1` Option A), so no local heading-gap computation is left. Raw dict request/response (no generated typed model: a discriminated union per operation) |
| `document.fusion.candidate` | `acessilia_sdk/toolbox/clients/fusion_candidate.py` | `TOOLBOX_FUSION_CANDIDATE_PROVIDER=docstruct-fusion` | `docstruct-fusion` | The only producer of a dual-provider fusion (`FUSION_MODE=dual`, #804): `ToolboxManifestExtractor` asks for the candidate, verifies it and records it as evidence, never adopting it (MG-02); `dual-provider-fusion` (`pipeline/handlers/fusion.py`) later adopts the recorded candidate, or asks for one when none was recorded. There is no local fallback: a missing capability, a failure, a cancellation or an answer outside the contract is a typed error (MG-07). `FUSION_CANDIDATE_TOOLBOX_ENABLED` no longer has any effect |
| `document.fusion.compare` | `acessilia_sdk/toolbox/clients/fusion_compare.py` | `TOOLBOX_FUSION_COMPARE_PROVIDER=docstruct-fusion` | `docstruct-fusion` | contract 1, one capability per `D-F2-3` covering four pure operations (`skeleton_order`, `table_select`, `rescue_omitted`, `judge_prefilter`). `pipeline/toolbox_fusion_compare.py` builds one request per whole-page batch (12 MiB, 2,000 pages, 2,000 elements per side), verifies the envelope, the binding digest/versions and every id, index, permutation and anchor, and hands the typed answer to the plan-method handlers `skeleton-order`, `table-smart-fusion`, `rescue-omitted` and `vlm-pairwise-judge`, which keep every manifest mutation, generated id, splice, renumbering, derived need and message (the capability never adopts). The four methods are declared in the availability gate, so a Toolbox without the capability rules them out and the obligation escalates to review or is replanned; no local docstruct comparison replaces it, and a refused call never becomes an empty recommendation or a confirmation. Each call is correlated in the operational journal (`history.db`) and its applied state is a durable row per atomic decision in `attempt_capability_records`, written through the shared helper after the method completes and deleted with the job record (#1130). A wait timeout or a pending recovery leaves the journal row unresolved and writes no durable decision; a transport-split retry (413) keeps one record for the whole unit. Raw dict request/response (no generated typed model: a discriminated union per operation) |
| `document.visual.context` | `acessilia_sdk/toolbox/clients/visual_context.py` | `TOOLBOX_VISUAL_CONTEXT_PROVIDER=docstruct-visual` | `docstruct-visual` | contract 1, three pure operations: `check_formula_reading` (the equation number of a formula the vision model read, separated, and its agreement with the text layer; `pipeline/enrichment/formula_check.py`, #1305), `analyze_ownership` (the semantic role of every non-picture element and the raw text around and inside each picture) and `deduplicate_description` (sentences that only re-transcribe adjacent text removed, `collapse_repetition=false`; only a salvaged vision answer sends `true`, from `agents/salvage.py`, #1305). `manifest/visual_context_wire.py` projects the closed request (elements with their flags and provenance box, every page) and verifies the answer; `manifest/toolbox_visual_context.py` sends it in page-boundary batches within the published bounds (2,000 pages, 20,000 elements, 8 MiB) and records each decision. `pipeline/enrichment/pictures.py` adopts atomically: the ownership metadata, the cleared context of a slide or injected picture and every failure policy stay in the Core; the `picture-description` method declares the capability as a requirement, so a Toolbox without it rules the method out and the obligation escalates to review. Each call is correlated in the operational journal and its applied state is a durable row in `attempt_capability_records`; a transient failure leaves a content-free marker that keeps the run out of the cache (#1135) |
| `document.table.normalize` | `acessilia_sdk/toolbox/clients/table_normalize.py` | `TOOLBOX_TABLE_NORMALIZE_PROVIDER=docstruct-tables` | `docstruct-tables` | contract 1, four pure operations (`assess_garble`, `backfill_from_text`, `normalize_structured`, `compare_reread`), all consumed by the Core since C-10. `manifest/table_normalize_wire.py` projects the tables into the published closed schema and `manifest/toolbox_table_normalize.py` records each answer: `assess_garble` decides which structured tables are read again (once per method run), `backfill_from_text` fills a table from its own text before any crop, `normalize_structured` normalizes both a model reading (`structured_rows`) and the `pandoc-table` AST (`verify_linearizable=true`, reading `linearizable` **and** `error_reason`, so a table over the published limits is refused as a limit and never as "not linearizable"), and `compare_reread` measures a new reading against the misread table while the Core keeps the thresholds and the precedence. `table-enrichment` and `pandoc-table` declare the capability as a requirement (#1135) |
| `audio.synthesize` | `acessilia_sdk/toolbox/clients/audio.py` | `TOOLBOX_AUDIO_PROVIDER=piper-tts` | `piper-tts`, `edge-tts` | `libs/core/src/acessilia_core/export/exporters/audio_exporter.py` (Toolbox only, MP3 downloaded and verified from `/v1/artifacts`; no local fallback, ADR-0003/#643) |
| `accessibility.mark` | **absent** | — | `pure-accessibility` | pending: evidence-driven client and obligation/method/handler |
| `chem.convert` | **absent** | — | `pure-chem` | pending: evidence-driven client and obligation/method/handler |
| `chem.recognize` | **absent** | — | `docling-chem` | pending: evidence-driven client and obligation/method/handler |
| `code.normalize` | **absent** | — | `pure-code` | not planned: the payload builder normalizes every code block, and the retired `pandoc-code` was redundant (#993); `code.normalize@1` runs a different algorithm |
| `text.postprocess` | **absent** | — | `pure-text` | pending: evidence-driven client and obligation/method/handler |
| `music.omr` | **absent** | — | `homr`, `audiveris` | pending: evidence-driven client and obligation/method/handler |
| `document.text.guard_repetition` | **absent** | — | `docstruct-repetition` | pending: tracked separately (#992), out of scope for #1117/C-01 |
| `cache.get` / `cache.put` | — (internal) | — | `valkey` | Toolbox-internal cache; not a public capability |

## Confirmed drift (as of the review)

Measured against the running staging Toolbox with
`python scripts/check_capability_contract.py --snapshot tests/fixtures/toolbox-contract.json`:

1. The published generic REST API exposes
   `POST /v1/capabilities/{capability_id}:execute`, with per-capability schemas
   available from `GET /v1/capabilities/{capability_id}`. The live OpenAPI is
   `https://www.acessilia3.inf.ufg.br/toolbox/v1/openapi.json` (UI:
   `/toolbox/v1/docs`). This does not define capability-specific routes.
2. Resolved by acessilia-toolbox#50: `document.ocr.page`,
   `document.adjudicate.page` and `document.adjudicate.region` are published by
   the `qwen3-vl-8b` provider, and the SDK defaults point at it (they named
   `qwen3-vl-page` and `qwen3-vl-judge`, from the experiments' 32B profile).
3. `KNOWN_DRIFT` is empty against the Toolbox develop catalogue; staging still
   runs an image older than #50 until it is redeployed.
4. Seven capabilities have no core client at all (see the matrix).

The orientation contract drift was resolved: the client posted to
`document.orientation.detect` with provider `rapidocr-orientation`, neither of
which the Toolbox knows, while the Toolbox exposes `image.page.orient`
implemented by `rapidocr-orient`. The client and the default now match the
catalogue. Its missing production trigger is a PDDL modeling/integration gap,
not grounds to retire the Dr.DocBench capability.

The known drift is pinned in `tests/test_toolbox_contract_drift.py`; any *new*
drift fails the suite, and fixing a finding requires removing it from the pinned
list.

## PDDL actionability (measured against the live Toolbox)

### State before the fix

Running the PDDL pipeline locally against the homologation Toolbox with
`PDDL_EXECUTE_DRY_RUN=false` failed on the first obligation:

```
obligations: 7  kinds: {preserve-code-semantics: 6, describe-image: 1}
plan steps: 9
  1 execute-obligation describe-image vision-description cost=20
REAL execution status: failed   failed_step: 1   replan_required: False
  step 1 vision-description status=failed msg='RuntimeError: No handler registered for vision-description'
```

`PddlAccessibilityOrchestrator._build_executor` registered 3 real handlers
(`mathml`, `latex-verbalizer`, `dual-provider-fusion`) plus a no-op fallback for
8 names, so 11 of the 24 methods in `DEFAULT_METHOD_COSTS` were registered and 20
were not. The admissible set is slightly smaller than the cost table: the
obligation tables (`OBLIGATION_BY_TYPE` plus `V23_OBLIGATION_BY_KIND`) admit 23
methods, of which 19 had no handler. Every plan step whose method was one of those
raised at execution time and nothing was retried or downgraded.

Worse, the no-op fallback returned `success=True, validated=True` with the message
*"Handler padrão (sem operação real)"*. Eight method names therefore marked
obligations **satisfied** while doing nothing at all — a silent lie that made the
test suite pass on `develop`.

`replan_required` stayed `False` for a different reason than "alternatives were
exhausted": `Executor` raises `EXE_NO_HANDLER_REGISTERED` when `handler is None`,
and that raise sits *outside* the `try/except` that computes `alternatives` and
sets the flag. The flag was therefore never evaluated for an unregistered method.

On top of that, `execute()` invoked the executor only inside
`if self.execute_dry_run:`, so `PDDL_EXECUTE_DRY_RUN=false` produced **no execution
at all** and `execution_report=None`. The dry-run default is what kept the pipeline
looking healthy; turning it off skipped execution entirely rather than exposing the
gap.

### State after the fix

> Historical snapshot of that fix. The current local methods are
> `LOCAL_METHODS` in `planning/toolbox_gate.py`; `latex-normalizer` was retired
> in core 0.3.37 (#804), `rep-guard` in core 0.3.39 (#986) and `pandoc-code` in
> core 0.3.42 (#993).

- **Every admissible method is accounted for.** Each one now resolves to a
  registered handler or is reported to the planner as unavailable;
  `libs/core/tests/test_pddl_actionability.py` fails on any method that is neither.
- **19 handlers registered** (was 3 real + 8 no-op): the 3 model-backed ones,
  the single-provider fallback, the
  14 deterministic handlers covering `vision-description`, `pandoc-table`,
  `pandoc-code`, `pymupdf-region`, `latex-normalizer`, `norm-fix`,
  `unicode-repair`, `rep-guard`,
  `line-number-extractor`, `verse-chunker`, `tailjoin`, `tailjoin-positioned`,
  `xycut-order`, and `deterministic-heading-repair`; `human-review` is the
  explicit terminal escalation handler.
  `single-provider` is the executable fallback after a rejected dual-provider
  attempt; a regression test proves the PDDL replan selects it and records its
  extraction artifact.
- **The silent no-op is gone.** A handler that claims success must set
  `validated=True` on real work.
- **`human-review` has its own semantics.** It is the terminal escalation every
  obligation lists last. It reports `success=False` with an explicit escalation
  message rather than marking an obligation satisfied that no automated method
  performed.
- **The planner is told what is unavailable.** `_unavailable_methods(manifest)`
  restricts the set to methods the manifest actually declares (the compiler rejects
  unknown names), so `_validate_methods` fails early, at plan time, instead of
  letting an unexecutable step reach the executor.
- **`PDDL_EXECUTE_DRY_RUN` now selects the mode, not whether execution happens.**
- **`replan-required` is no longer terminal.** `execute()` replans up to
  `PDDL_MAX_REPLANS` (default 2) times, reusing the `(tried ?o ?m)` state the
  executor recorded, so a failed method moves to the next admissible one.
  Those are the replans after a failed step. The replans after a run that
  changed the obligations without failing (#832) have their own bound,
  `PDDL_MAX_DISCOVERY_REPLANS` (default 3).

### P2: evidence-driven v2.3 obligations

The manifest builder now derives v2.3 obligations from deterministic evidence:
text/formula normalization changes, a real reading-order reorder, eligible tail
joins, verse chunking and marginal line-number extraction. Dual-provider
obligations are emitted only when the extraction carries per-page fusion evidence;
text disagreement, dropped blocks, table-source decisions and repetition cuts are
not inferred from a single-provider manifest. The Toolbox's existing obligations
are preserved, and derived v2.3 obligations are deduplicated by kind and target.

The fusion pipeline now exports per-page decision counters and a repetition-cut
count (without copying provider text into the manifest). This evidence allows the
builder to distinguish an observed issue from a capability that merely exists in
the PDDL catalog. Seven methods still lack executable handlers and remain
excluded from plans until their required candidate data or Toolbox REST contracts
are available. This is an integration backlog, not a decision to discard those
Dr.DocBench capabilities. The specific REST/OpenAPI contracts for page OCR and
adjudication are pending from the service owner.

### Live evidence

Against the homologation Toolbox, `001.pdf`, `PDDL_EXECUTE_DRY_RUN=false`:

```
plan steps: 9
status: completed
  [0] start-job                          -> succeeded
  [1] execute-obligation vision-description -> succeeded
      "Descrição validada para 1 imagem(ns)"
```

Before the fix the same input produced `failed` with
`RuntimeError: No handler registered for vision-description`.

### Planner availability gate

Unavailable methods remain in the manifest's admissible-method list for
traceability, but the compiler does not emit `(available <method>)` for them.
The PDDL `execute-obligation` action requires `(available ?m)`, so Fast Downward
cannot select those methods. The internal planner applies the same projection
directly, and the runtime validates external plans against it before execution.
`tests/test_pddl_planning.py::test_fast_downward_respects_unavailable_methods`
regresses both the compiled availability facts and rejection of an invalid
external plan.

## Verdicts

Per-capability verdicts (integrate / keep as opt-in / retire) and their
justification are tracked in `docs/toolbox_capability_verdicts.md`.
