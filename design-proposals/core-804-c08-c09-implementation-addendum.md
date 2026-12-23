# Core-804 C-08 & C-09 Implementation Addendum

**Status:** R6 In Review — ratification of this exact revision is the maintainer’s decision. Supersedes R5 merged in PR #1159, R4 merged in PR #1152, R3 merged in PR #1151, R2 merged in PR #1150, and R1 submitted in PR #1149, closed without merge. R6 preserves the R5 C-09 decisions D1–D5 and incorporates the maintainer-selected B input contract.
**Author:** Acessilia Architect
**Original authorship:** 2026-12-08
**R6 base:** Core develop `f507c3c3dd735449fc1a7826eb1cafefc3e47a2a`; carried-forward Toolbox baseline `a0481dd4d0acad240ae9aa617b694326660a052a` (not revalidated for R6).
**R6 date:** 2026-12-11.
**Publication provenance:** authored locally on 2026-12-08; R1 was published in closed, unmerged PR #1149. Original local source: `/Users/akira/.orca/bots/acessilia-architect/design-proposals/core-804-c08-c09-implementation-addendum.md`.
**Scope:** Implementation-ready specifications for C-08 (`pdf.render@3` + `math.recognize@2`) and C-09 (`document.math.mark_inline@1`) of the accepted F2/F3 design tranche for issue #804.

---

## 1. Status, Scope, and Evidence

### 1.1 Accepted Design Baseline

- **Parent issue:** #804 — "Migrate supported document computation to the Toolbox and retire local paths" (milestone 0.3.0)
- **Accepted F2/F3 design:** decisions `D-F2-1`…`D-F2-5`, `D-F3-1`…`D-F3-6` ratified; `D-F3-2` (Option A: publish `math.recognize@2`), `D-F3-3` (Option A, applied to deployed state by preserving `pdf.render@2` and adding versioned `pdf.render@3`/`artifact/image@3`), `D-F3-4` (Option A for 0.3.0: migrate Docstruct computation, keep VLM gateway in Core).
- **Design document:** `core-804-f2-f3-toolbox-contracts-and-integration.md` (accepted revision including updated Section 9), located at `/Users/akira/.orca/bots/acessilia-architect/design-proposals/core-804-f2-f3-toolbox-contracts-and-integration.md`. R6 retains the R5 alignment with **Sections 2.6** (`pdf.render`/`math.recognize`), **2.7** (`document.math.mark_inline@1`), and **3 point 4** (stale correlation rule), preserving the deployed `pdf.render@2` surface and updating only the C-09 production input channel and related acceptance criteria.

### 1.2 SHAs and Issues Used as Evidence

| Artifact | Reference | SHA / State |
|----------|-----------|-------------|
| Core develop (R6 base) | `A11yDevs/acessilia` | `f507c3c3dd735449fc1a7826eb1cafefc3e47a2a` (confirmed remote develop at R6 authoring) |
| Toolbox develop (carried-forward baseline) | `A11yDevs/acessilia-toolbox` | `a0481dd4d0acad240ae9aa617b694326660a052a` (inherited; not revalidated for R6) |
| Original authorship snapshots | Core / Toolbox | `603b141b` / `6d972c7b`, historical snapshots from 2026-12-08, not current develop state |
| Design document (authoritative for contracts) | `core-804-f2-f3-toolbox-contracts-and-integration.md` | Accepted revision with Section 9 update (2026-12-08) |
| C-08 tracking issue (F3-B) | #1131 | Tracking reference supplied for this publication; live issue state is not asserted here |
| C-09 tracking issue (F3-C) | #1132 | Tracking reference supplied for this publication; live issue state is not asserted here |
| #1082 cancellation semantics | Core #1082 | Closed by merged PR #1134; cancellation gate satisfied |
| #982 invalidation keys | Core #982 | Tracking reference; current issue state not asserted here |
| #118 `legitimate_absence` | Toolbox #118 | Tracking reference; proposed `math.recognize@2` outcome taxonomy |
| #170 `table.recognize@2` | Toolbox #170 | Tracking reference; alignment with `math.recognize@2` evidence model |
| #285 docstruct pin alignment | Toolbox #285 | Tracking reference for `docstruct >= 0.6.2` `bare_latex` fix; current issue state not asserted here |
| F3-A `math.convert@2`/`math.verbalize@2` | C-07 | **MERGED** (Toolbox #280, Core #1112/#1126) |
| F2-A `document.text.repair_unicode@1` | C-03 | Phase 1 **MERGED** (#284), phase 2 in flight (#1118) |
| F1b `document.fusion.candidate@1` | C-01 | **MERGED** (#273, Core #1122) |
| ADR-0032 (Toolbox runtime placement) | Accepted | Governs cache identity, provenance, provider versioning |
| ADR-0035 (Cancellation) | Accepted | Fail-closed, no fallback on `OperationCancelledError` |
| ADR-0036 (Formula conversion invalidation) | Accepted | Selective `mathml`/`verbalization` invalidation boundary |
| ADR-0040 (Provider output validation) | Accepted | `ProviderOutputInvalidError` 502 taxonomy |
| `pymupdf-pdf` provider | Toolbox internal | Reused for `pdf.render@2` and `document.math.mark_inline@1` per ADR-0032 |

### 1.3 C-08 and C-09 in the Migration Map

| Slice | Capability | Operations | Precedent |
|-------|------------|------------|-----------|
| **C-08** (F3-B) | `pdf.render@3` (`pymupdf-pdf >=1.25`; `@2` stays unchanged) | `shrink_to` (mutually exclusive with `max_side`/`clip`), `raw_clip` + `clip_min_side` + `clip_policy: "best_effort"` (mutually exclusive with `shrink_to`) | Published `pdf.render@2` and `artifact/image@2` remain intact; new `artifact/image@3` is by-reference and additive |
| **C-08** (F3-B) | `math.recognize@2` | Single recognition call with ranked candidates, `equation_number` stripping, `region_target` context, provenance with `cache_hit`/`provider`/`recognition_mode` | `math.recognize@1` (legacy), `recognition_evidence.py` (#265/#279) |
| **C-09** (F3-C) | `document.math.mark_inline@1` | Primary PDF via execute-envelope `artifact_id`; `pages`, `policy`, `elements[]`, `overlay_candidates[]` as operation parameters; `spans_by_page` + `coord_origin` retained only for test fixtures | `inline-math-marker` handler, `table-enrichment` cell marking |

### 1.4 Dependencies and Sequencing (per MG-05, Section 4/9 of design document)

- **#1082 (cancellation):** the prerequisite is closed by PR #1134. New C-08/C-09 Core handlers must preserve terminal cancellation and must not trigger fallback.
- **#982 (invalidation keys)** — Alignment required for `formula_recognition`, `equation_number`, visual ownership keys with C-08/C-09 delta contracts.
- **C-07 / #1112 (F3-A math @2)** — **MERGED** (`math.convert@2`, `math.verbalize@2` with `@1` legacy passthrough).
- **C-03 (F2-A unicode repair)** — Phase 1 **MERGED** (#284), phase 2 in flight (#1118); provides `docstruct-text` provider pattern precedent.
- **C-01 (F1b fusion candidate)** — **MERGED** (#1122).
- **F3/F4 shared-adapter boundary** — `payload.py`, `formula_conversions.py`, `canonical_builder.py` require **single integration owner** per PR; F3 publishes evidence contracts, F4 consumes them for canonical assembly. No unilateral rewrite by F3.
- **Sequencing order:** cancellation gate satisfied (#1082/#1134) → C-08 Toolbox → C-09 Toolbox → C-08 Core → C-09 Core → F3/F4 adapter agreement.

---

## 2. C-08 Phase 1: additive `pdf.render@3` while preserving `pdf.render@2`

`pdf.render@2` remains unchanged: input `artifact/binary@1` for PDF, PNG and JPEG; by-reference output `artifact/image@2`; parameters and result fields retain their published meanings. R2 introduced a separate `pdf.render@3` because the new execution status and binding cannot be added to the strict `artifact/image@2` contract without changing its identity; R3 specifies the new operation semantics below.

### 2.1 Manifest Version and Provider

- **Capability ID/version:** `pdf.render@3`.
- **Input:** `artifact/binary@1`, with `application/pdf`, `image/png`, `image/jpeg`; the existing upload and artifact-reference paths remain available.
- **Output:** `artifact/image@3`, `image/png`, by-reference when a render artifact exists.
- **Provider:** `pymupdf-pdf >=1.25.0`; the current production `@2` remains available with its `1.24+` provider range.
- **Transport/limits:** `in_process`; timeout hint 60 seconds; the 32 MiB maximum effective binary payload is enforced before cache lookup and provider execution; over-limit input returns HTTP 413 `payload_too_large` (R3, ratification requested).
- **Compatibility rationale:** all published `image@2` fields and semantics are retained in the applied `image@3` branch. Existing clients keep using `pdf.render@2`; clients opting into the new scale/clip result use explicit capability version 3.

### 2.2 Request Parameters (preserve the Toolbox execute envelope)

The request continues to use the Toolbox capability execution envelope: binary input is `artifact/binary@1`, while operation parameters are passed separately. Do not introduce the PDF-only inline `contract`/`data_base64` envelope. Parameter object (`additionalProperties: false`):

```json
{
  "type": "object",
  "properties": {
    "page_number": {"type": "integer", "minimum": 1, "default": 1},
    "dpi": {"type": "integer", "minimum": 1, "maximum": 600, "default": 150},
    "max_side": {"type": "integer", "minimum": 16, "maximum": 10000},
    "clip": {"type": "object", "description": "Published page-unit clip; may coexist with max_side."},
    "shrink_to": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1},
    "raw_clip": {"type": "object", "required": ["left", "top", "right", "bottom", "coord_origin"]},
    "clip_min_side": {"type": "number", "minimum": 1, "default": 4, "description": "Minimum side length in page units."},
    "clip_policy": {"enum": ["best_effort"], "default": "best_effort"}
  },
  "not": {"anyOf": [
    {"required": ["shrink_to", "raw_clip"]},
    {"required": ["shrink_to", "max_side"]},
    {"required": ["shrink_to", "clip"]},
    {"required": ["raw_clip", "max_side"]},
    {"required": ["raw_clip", "clip"]}
  ]}
}
```

The published `max_side` + `clip` combination remains valid; none of the optional transform groups is mandatory. `shrink_to` is a maximum output scale, with `effective_scale = min(dpi / 72, shrink_to)`. If `effective_scale == dpi / 72`, no reduction occurred: return `applied=false`, `no_op_reason="already_within_scale"`, and no artifact; otherwise render at `scale=shrink_to` and return `applied=true`. Output `scale` remains pixels per page unit.

`clip_min_side` is in page units (default 4, minimum 1). `raw_clip` uses finite `left`, `top`, `right`, `bottom` values and an explicit `coord_origin`; omitted `clip_policy` resolves to `best_effort`. Apply the policy in this order: normalize corner order, convert the input origin to canonical top-left, intersect with page bounds, expand each side symmetrically around the resulting center to the minimum side, then clamp to page bounds. If the full page is smaller than the minimum in a dimension, use that full page dimension; a result below the minimum due to page bounds remains valid. A non-finite input, empty intersection, or zero-area result returns only `InvalidInputError(400, "invalid_input", reason="unusable_clip")`; it never falls back to the full page or to a no-op. Other invalid parameter combinations return `InvalidInputError` (400).

### 2.3 Result Schema: `artifact/image@3`

`artifact/image@3` preserves every field of `artifact/image@2` and adds `applied`, conditional `no_op_reason`, optional `clip_used`, and `binding`. It is a versioned additive extension: no field or meaning in the `image@2` schema changes. The output remains by-reference.

- **Applied branch:** contains all existing image metadata (`artifact_id`, `media_type`, `size_bytes`, `page_number`, `page_count`, `page_width`, `page_height`, `clip`, `scale`, `dpi`, `width_px`, `height_px`, `source_media_type`, `source_filename`) and `applied: true`; `clip_used` is present only for `raw_clip`. `clip` retains its published meaning: actual rendered region in page units with top-left origin. `scale` retains pixels per page unit. `clip_used` has `left`, `top`, `right`, `bottom`, and the input `coord_origin`, and records the accepted rectangle in the input coordinate frame. `binding` contains `request_fingerprint`, `input_digest`, and `versions`.
- **No-op branch:** applies when `effective_scale == dpi / 72`; return `applied: false`, `no_op_reason: "already_within_scale"`, and `binding`, with no `artifact_id` or image metadata because no render was produced. Callers must not retrieve an image on this branch. No other no-op reason is valid.
- **`raw_clip` failure:** non-finite coordinates, empty page intersection, or zero area after intersection returns only `InvalidInputError(400, "invalid_input", reason="unusable_clip")`; it never returns a no-op and never renders the whole page. `unusable_clip` is an error reason, not a `no_op_reason` enum member.

### 2.4 DTO Shapes and Provider Registration

```python
# src/acessilia_toolbox/operations/pdf_render.py
class PdfRenderV3Request(OperationalDTO):
    # parameters above; binary input remains artifact/binary@1

class PdfRenderV3Result(OperationalDTO):
    # discriminated applied/no-op image@3 branches

# src/acessilia_toolbox/providers/pymupdf_pdf.py
# retain the existing adapter; implement the v3 transform and result branches
```

Registration: publish manifest version 3 with provider `pymupdf-pdf >=1.25.0` and `pre_cache_validation: true`; validate the 32 MiB effective binary limit before cache lookup and provider execution. Over-limit payload returns HTTP 413 `payload_too_large`. Leave version 2 and `artifact/image@2` unchanged. Update `providers-config.yaml` provider version and retain `pdf.render` in its flat capability list. Re-derive `deploy/providers-config.{default,music,nougat}.yaml` with `scripts/derive_providers_config.py`, regenerate `contract/toolbox-contract.json` with `scripts/export_contract.py`, and update `EXPECTED_EXECUTION_FLAGS` for `("pdf.render", 3)`.

The Core SDK keeps its strict v2 client and adds an explicit v3 client/result type. The v3 client retrieves the PNG only when `applied=true`; `applied=false` returns status without image bytes.

### 2.5 Test Matrix

| Test category | Cases | Precedent |
|---|---|---|
| Compatibility | v2 contract, raster inputs and `max_side` + `clip` stay unchanged | Existing published behavior |
| `shrink_to` | valid reduction; scale already within bound → no artifact, `applied=false`; invalid bounds → 400 | New |
| `raw_clip` | valid adjusted clip → image@3; unusable clip → 400 only; no full-page fallback | DQ-2 |
| `raw_clip` geometry | finite input/origin conversion, reversed corners, no intersection, zero area, center expansion, clamp, smaller-than-minimum page | R3 contract |
| `clip_used` | coordinates and origin match the accepted rectangle in the input frame | R3 contract |
| Payload limit | 32 MiB accepted; above limit → 413 `payload_too_large` before cache/provider | R3 contract |
| Mutual exclusion | new mode with `max_side` or `clip`; `shrink_to` with `raw_clip`; missing raw-clip companions → 400 | New |
| Result version | image@3 includes unchanged image@2 fields when applied; no-op branch omits artifact fields; v2 schema remains exact | New |
| Binding/cache | repeated request binds same fingerprint and versions; relevant provider/runtime version change alters binding | ADR-0032 |
| Generated contract | manifest, contract export, derived provider configs and SDK binding agree | Existing generated-file checks |

## 3. C-08 Phase 1: `math.recognize@2` by artifact reference

### 3.1 Manifest Version, Provider and Timeout

- Capability `math.recognize@2`; `@1` remains unchanged with its existing three providers and 300-second hint.
- `@2` default provider: `rapid-latex-ocr` per DQ-3. Core selects it through the new version-specific key `toolbox_math_recognize_v2_provider` (default `rapid-latex-ocr`) and passes that provider explicitly; the existing `toolbox_math_recognize_provider` remains the `@1` setting. This avoids changing the `@1` default. The provider registry’s flat `capabilities` list remains registration, not Core selection policy.
  - *Superseded on 2026-12-23:* the `@2` default is `pp-formulanet`, chosen by the D5 provider comparison (#1068) after the Toolbox bound it to `@2` (A11yDevs/acessilia-toolbox#339). The separate key is unchanged.
- Provider descriptor stays at configured version `0.1`; the adapter obtains `provider_version` from `/version` and falls back to the descriptor only if the endpoint supplies no verified value. Do not hard-code `1.0.0`.
- Timeout hint and Rapid provider timeout are both 60 seconds.

### 3.2 Request: image artifact, optional region context

The request input is the rendered image artifact by reference, ordinarily the `artifact_id` returned by `pdf.render@3`. Do not put image bytes in `data_base64` in the 0.3.0 path. Inline upload is outside this contract unless a separate requirement is approved. `region_target` remains optional and, when supplied, carries `document_id`, `revision`, `page`, `bbox`, `scale`, and `input_digest`; optional `text_layer_hint` and `separate_equation_number` remain operation parameters.

The Core SDK v2 recognition call passes `artifact_id` and the optional context parameters. It does not download and re-upload the rendered image.

### 3.3 Result: `artifact/math-recognition-result@2`

```json
{
  "contract": "math-recognition@2",
  "outcome": "recognized | legitimate_absence",
  "target": {"document_id": "...", "revision": "...", "page": 1, "bbox": [10,20,200,80], "media_type": "image/png", "scale": 2.0, "input_digest": "sha256:..."},
  "candidates": [{"latex": "x + y", "confidence": 0.94, "text_layer_agreement": true}],
  "equation_number": {"label": "(1)", "stripped_latex": "x + y"},
  "provenance": {"capability": "math.recognize", "capability_version": 2, "provider": "rapid-latex-ocr", "provider_version": "<reported-or-descriptor-fallback>", "docstruct_version": "0.6.0", "cache_hit": false, "recognition_mode": "remote_ocr"}
}
```

- `target` is emitted only when `region_target` was supplied; it is not required otherwise and is never fabricated.
- `recognized` requires at least one ranked candidate. `legitimate_absence` requires an explicit sidecar signal, returns `candidates: []`, and sets both `equation_number.label` and `equation_number.stripped_latex` to empty strings. It does not require a top candidate.
- The adapter maps only explicit sidecar `outcome: "legitimate_absence"` to this success result. Empty/missing `latex` without that signal is invalid provider output (502 per ADR-0040), not inferred absence. The sidecar response contract must include an explicit outcome for no formula.
- The provider writes `recognition_mode: "remote_ocr"`; the shared cache layer writes `cache_only`. Core records `crop_only` and `vlm_fallback` in Core execution evidence, not in the Toolbox provider result. The Toolbox result enum is only `remote_ocr`/`cache_only`.
- Malformed output is `ProviderOutputInvalidError` (502); provider unavailable is 503; cancellation is terminal 409 `operation_cancelled` and never triggers VLM fallback. VLM decision/fallback remains in Core per D-F3-4.

### 3.4 DTO, Provider Configuration and Generated Artifacts

```python
# src/acessilia_toolbox/operations/math_recognize.py
class MathRecognitionV2Request(OperationalDTO):
    image: ArtifactReference  # no inline base64 in the 0.3.0 path
    region_target: RegionTarget | None = None
    text_layer_hint: str | None = None
    separate_equation_number: bool = True

class MathRecognitionV2Result(OperationalDTO):
    # conditional target, explicit outcome, candidates and provenance
```

Keep provider descriptor `rapid-latex-ocr` version `0.1`, transport `http`, endpoint and timeout 60 seconds; use its verified `/version` response for provenance. Add the v2 provider-selection key to Core config and pass it only for `math.recognize@2`. The current provider registry remains flat by capability; v1's three providers and existing key are unchanged. Export the v2 manifest/schema and regenerate the shared Toolbox contract after the preceding PR-A merges.

### 3.5 Test Matrix

| Test category | Cases | Precedent |
|---|---|---|
| By-reference input | consume pdf.render artifact ID without download/re-upload; invalid/missing reference rejected | Current Core SDK artifact path |
| Outcomes | explicit recognized; explicit legitimate_absence with empty candidates and empty equation number; empty LaTeX without outcome → 502 | Toolbox #118 / ADR-0040 |
| Optional target | echo target only when sent; no fabricated document/revision/page/bbox | New |
| Provider identity | reported `/version` wins; descriptor is fallback; no hard-coded version | Current rapid adapter |
| Versioned selection | v2 key chooses Rapid while v1 key/providers/default remain unchanged | New |
| Modes | remote_ocr provider, cache_only cache, crop_only/vlm_fallback Core evidence | DN-06 / D-F3-4 |
| Timeout/cancellation | 60-second timeout; OperationCancelledError remains terminal | ADR-0035 |

## 4. C-08 Phase 2: Core & SDK Migration

### 4.1 Exact Files to Modify (Core `acessilia`)

| File | Change |
|------|--------|
| `libs/sdk/src/acessilia_sdk/toolbox/clients/pdf.py` | Preserve the v2 client; add a v3 client for `shrink_to`/`raw_clip`, handling the `applied=false` branch without fetching an artifact. Retire `plan_downscale` from the migrated formula path; add pure `validate_shrink_to`. |
| `libs/core/src/acessilia_core/pipeline/handlers/formula_recognition.py` | Migrate the formula-recognition handler to `math.recognize@2`; preserve fail-closed cancellation and consume versioned provider selection and Core-level mode evidence. |
| `libs/core/src/acessilia_core/pipeline/enrichment/formulas.py` | Move the `latex_text_agreement`/candidate-ranking computation required by F3 into the Toolbox result; do not invent a table-level formula-recognition target (none is present in current `pipeline/handlers/tables.py`). |
| `libs/core/src/acessilia_core/pipeline/handlers/inline_math.py` | Update to consume `math.recognize@2` provenance for `inline_math_renewed` tracking. |
| `libs/core/src/acessilia_core/manifest/builder.py` | Update `invalidate_derived_results` to include `#982` keys: `formula_recognition`, `equation_number`, visual ownership when recognition result applied. |
| `libs/core/src/acessilia_core/pipeline/payload.py` | Add `formula_recognition` and `equation_number` to derived-results invalidation map (shared with F4 — **single integration owner**). |
| `tests/fixtures/docstruct_import_allowlist.json` | Remove `docstruct.text.recognition.*`, `docstruct.text.latex_text_agreement`, `docstruct.text.equation_split` entries **only after** local call sites are gone. |
| `docs/architecture/docstruct-import-inventory.md` / `.pt-br.md` | Update rows for removed imports. |

### 4.2 Gate Requirement and Fail-Closed Behavior

- **Gate:** `ToolboxGate.require_capability("math.recognize", 2)` and `ToolboxGate.require_capability("pdf.render", 3)` before the corresponding handler executes; existing v2 callers retain the `pdf.render@2` client.
- **Fail-closed:** If capability unavailable, returns `ProviderExecutionError` (502), times out, or `OperationCancelledError` (409, `operation_cancelled`), the handler returns `MethodResult(success=False, validated=False, message=<localized failure>)` and **does not** fall back to local recognition, ranked candidates, or VLM.
- **#1082 enforcement:** The cancellation fix is merged in #1134; preserve terminal `ToolboxOperationCancelled` propagation in new code and do not trigger fallback.

### 4.3 Removed Core/SDK Logic (Per Design Section 2.6)

| Removed Logic | Location | Replacement |
|---------------|----------|-------------|
| `plan_downscale` (reads PNG/JPEG/TIFF bytes via `docstruct.imaging`) | `libs/sdk/src/acessilia_sdk/toolbox/clients/pdf.py` | Pure `validate_shrink_to(shrink_to)` in SDK; Toolbox computes `max_side` from page dimensions |
| `best_effort_clip` (formula-crop composition only) | `libs/sdk/src/acessilia_sdk/operations/formula.py` | Toolbox `pdf.render@3` executes `docstruct.geometry.boxes.best_effort_clip`; direct Core `pipeline/enrichment/common.py` and `pipeline/toolbox.py` uses for unrelated crop eligibility remain out of C-08 scope |
| `ranked_latex_candidates` (local formula operation) | `libs/sdk/src/acessilia_sdk/operations/formula.py` | Toolbox `math.recognize@2` returns ranked `candidates[]` with `confidence` |
| `latex_text_agreement` (enrichment comparison) | `libs/core/src/acessilia_core/pipeline/enrichment/formulas.py` | Toolbox `math.recognize@2` returns `text_layer_agreement` per candidate |
| Equation splitting (`split_equations`, `preserve_equation_number`) | `libs/sdk/src/acessilia_sdk/operations/formula.py`; text-layer agreement in `libs/core/src/acessilia_core/pipeline/enrichment/formulas.py` | Provider returns `equation_number` with `stripped_latex` |

### 4.4 Provenance and Cache Identity

- **Binding versions** include `docstruct`, selected provider (`rapid-latex-ocr` by default), and provider version. `recognition_mode` and `cache_hit` are provenance, not version identifiers.
- **Cache key** for `math.recognize@2`: `request_fingerprint` + selected provider/version + `docstruct` version. The cache layer reports `cache_only` on a cache-only response; it does not change the input identity.
- **Core correlation:** Before mutating manifest, correlate `region_target.input_digest` with `content_revision(element)` (per `handlers/text_normalization.py` pattern). If stale, reject observation without partial mutation.

### 4.5 Impact on Formula and Table Handlers (#982 Invalidation Keys)

| Handler | Invalidation Keys Added (per `#982`) |
|---------|--------------------------------------|
| `formula_recognizer` | `formula_recognition`, `equation_number` |
| `table-enrichment` (cell formulas) | `formula_recognition`, `equation_number`, visual ownership |
| `inline-math-marker` | `inline_math_renewed` (new), visual ownership |

**Rule:** Every successful `math.recognize@2` application calls `invalidate_derived_results(element_ids, keys=["formula_recognition", "equation_number", ...])` before `record_derived`.

---

## 5. C-09 Phase 1: `document.math.mark_inline@1` Toolbox Capability

### 5.1 Manifest Version and Provider

- **Capability ID:** `document.math.mark_inline`
- **Version:** `1`
- **Provider:** `docstruct-math` (new in-process provider, distinct from `docstruct-text`, `docstruct-structure`, `docstruct-fusion`)
- **Provider version:** `1.0.0` (initial)
- **Transport:** `in_process`
- **Timeout hint:** `30` seconds (pure CPU, spans + font analysis)
- **Payload limit:** 12 MiB

**Rationale for new provider:** Per ADR-0032, inline math marking uses `docstruct.text.inline_math` + `pymupdf-pdf` for span extraction from the PDF bytes resolved by the standard execute-envelope artifact reference. Distinct provider isolates cache identity and version provenance. Reuses `pymupdf-pdf` internally per ADR-0032 (no new sidecar, no raw spans traffic).

### 5.2 Request: PDF Artifact by Reference and Operation Parameters

Production uses the standard Toolbox execute envelope: Core passes the already-stored PDF as the primary `artifact_id` input by reference. The execute `parameters` map carries `pages`, `policy`, `elements`, and `overlay_candidates`; `source_artifact_id` is not a capability parameter. The Toolbox executor resolves the reference to bytes, filename, and media type before invoking the operation; the provider receives those values and never reads `ArtifactStore` directly.

The parameter schema below cannot express a `oneOf` across the execute envelope and the separate parameters map. Pre-cache validation requires the production combination of a binary `artifact_id` input plus `pages`, and rejects fixture fields on the production route. `spans_by_page` with `coord_origin="TOPLEFT"` remains only as a provider/operation test fixture, with each page value matching the published `text-spans@1` page object minus redundant `page_number`.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:a11y-devs:schema:inline-math-request:1.0.0",
  "type": "object",
  "additionalProperties": false,
  "required": ["contract", "policy", "elements", "overlay_candidates"],
  "properties": {
    "contract": { "const": "inline-math@1", "type": "string" },
    "pages": {
      "type": "array",
      "items": { "type": "integer", "minimum": 1 },
      "description": "Execute parameter: 1-indexed page numbers to process. Required when the generic execute envelope supplies the production PDF artifact_id."
    },
    "coord_origin": { "const": "TOPLEFT", "type": "string" },
    "spans_by_page": {
      "type": "object",
      "additionalProperties": false,
      "patternProperties": {
        "^[1-9]\\d*$": {
          "type": "object",
          "additionalProperties": false,
          "required": ["width", "height", "rotation", "lines"],
          "properties": {
            "width": { "type": "number", "minimum": 0 },
            "height": { "type": "number", "minimum": 0 },
            "rotation": { "type": "integer", "enum": [0, 90, 180, 270] },
            "lines": {
              "type": "array",
              "items": {
                 "type": "object",
                 "additionalProperties": false,
                 "required": ["bbox", "spans"],
                 "properties": {
                   "bbox": { "type": "array", "items": { "type": "number" }, "minItems": 4, "maxItems": 4 },
                   "spans": {
                     "type": "array",
                     "minItems": 1,
                     "items": {
                       "type": "object",
                       "additionalProperties": false,
                       "required": ["text", "font", "size", "flags", "bbox", "origin"],
                       "properties": {
                         "text": { "type": "string", "minLength": 1 },
                         "font": { "type": "string" },
                         "size": { "type": "number", "minimum": 0 },
                         "flags": { "type": "integer", "minimum": 0 },
                         "bbox": { "type": "array", "items": { "type": "number" }, "minItems": 4, "maxItems": 4 },
                         "origin": { "type": "array", "items": { "type": "number" }, "minItems": 2, "maxItems": 2 }
                       }
                     }
                   }
                 }
               }
             }
           }
         }
       },
       "description": "For fixtures/offline tests only, keyed by page_number (string). Each value is the exact urn:a11y-devs:schema:text-spans:1.0.0 page object (minus the redundant page_number field). NOT for production use."
    },
    "policy": {
      "enum": ["off", "fonts"],
      "default": "fonts",
      "description": "'off' = no inline math marking (preserves existing text). 'fonts' = detect math by font characteristics (italic, symbol fonts, etc.)."
    },
    "elements": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["id", "type", "placements", "input_fingerprint"],
        "properties": {
          "id": { "type": "string", "minLength": 1, "maxLength": 256 },
          "type": { "enum": ["paragraph", "heading", "table", "list_item", "caption", "footnote", "other"] },
          "input_fingerprint": { "type": "string", "pattern": "^sha256:[0-9a-f]{64}$" },
          "text": { "type": ["string", "null"] },
          "table_ast": { "type": ["object", "null"] },
          "placements": {
            "type": "array",
            "items": {
              "type": "object",
              "additionalProperties": false,
              "required": ["page_number", "bbox"],
              "properties": {
                "page_number": { "type": "integer", "minimum": 1 },
                "bbox": { "type": "array", "items": { "type": "number" }, "minItems": 4, "maxItems": 4 }
              }
            }
          }
        }
      }
    },
    "overlay_candidates": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["id", "page_number", "bbox", "text", "input_fingerprint"],
        "properties": {
          "id": { "type": "string" },
          "page_number": { "type": "integer", "minimum": 1 },
          "bbox": { "type": "array", "items": { "type": "number" }, "minItems": 4, "maxItems": 4 },
          "text": { "type": "string" },
          "input_fingerprint": { "type": "string", "pattern": "^sha256:[0-9a-f]{64}$" }
        }
      },
      "description": "Candidate overlay elements (e.g., from picture-description or formula regions) that may host inline math. Capability claims overlays with outcome='inline-math'."
    }
  }
}
```

### 5.3 Result Schema: `artifact/inline-math-result@1`

Per the accepted design (Section 2.7):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:a11y-devs:schema:inline-math-result:1.0.0",
  "type": "object",
  "additionalProperties": false,
  "required": ["contract", "binding", "status", "stats", "results", "claimed_overlays"],
  "properties": {
    "contract": { "const": "inline-math@1", "type": "string" },
    "binding": {
      "type": "object",
      "additionalProperties": false,
      "required": ["request_fingerprint", "versions"],
      "properties": {
        "request_fingerprint": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string" },
        "versions": {
          "type": "object",
          "additionalProperties": { "type": "string" },
          "required": ["docstruct", "docstruct_math", "pymupdf", "span_source_digest"],
          "properties": {
            "docstruct": { "type": "string" },
            "docstruct_math": { "type": "string" },
            "pymupdf": { "type": "string" },
            "span_source_digest": { "type": "string", "pattern": "^sha256:[0-9a-f]{64}$" }
          }
        }
      }
    },
    "status": { "enum": ["marked", "spans_unavailable"] },
    "stats": {
      "type": "object",
      "additionalProperties": false,
      "required": ["elements", "marked", "unmatched"],
      "properties": {
        "elements": { "type": "integer", "minimum": 0 },
        "marked": { "type": "integer", "minimum": 0 },
        "unmatched": { "type": "integer", "minimum": 0 }
      }
    },
    "results": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["id", "input_fingerprint", "changed", "matched_runs", "unmatched_runs"],
        "properties": {
          "id": { "type": "string" },
          "input_fingerprint": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string", "description": "Core-computed per-element fingerprint echoed verbatim from the request." },
          "changed": { "type": "boolean" },
          "text": { "type": ["string", "null"] },
          "table_ast": { "type": ["object", "null"] },
          "matched_runs": { "type": "integer", "minimum": 0 },
          "unmatched_runs": { "type": "integer", "minimum": 0 }
        }
      }
    },
    "claimed_overlays": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["overlay_id", "host_id", "outcome", "input_fingerprint"],
        "properties": {
          "overlay_id": { "type": "string" },
          "host_id": { "type": "string" },
          "outcome": { "const": "inline-math", "type": "string" },
          "input_fingerprint": { "type": "string", "pattern": "^sha256:[0-9a-f]{64}$", "description": "Core-computed per-overlay fingerprint echoed verbatim from the request." }
        }
      },
      "description": "Overlays claimed as inline math hosts. Core uses this to mark overlay elements as resolved."
    }
  }
}
```

**Fingerprint canonicalization and stale-result handling (R5):** Core computes each fingerprint before sending the request and the Toolbox echoes it verbatim; the Toolbox does not recompute consumer identity. For an element, hash the canonical JSON serialization `json.dumps({"text": e.text, "table_ast": e.metadata.get("table_ast"), "placements": e.placements}, ensure_ascii=True, sort_keys=True, default=str)`; for an overlay, hash `json.dumps({"text": o.text, "bbox": o.bbox, "page_number": o.page_number, "coord_origin": o.coord_origin}, ensure_ascii=True, sort_keys=True, default=str)`. Encode each as `sha256:<64 lowercase hex digits>`. Core recomputes from the current manifest before applying a result. A stale element or overlay claim is skipped without mutation; fresh sibling results still apply. The element's own `text`, `table_ast`, `matched_runs`, and `unmatched_runs` apply atomically as one unit.

For production requests, `span_source_digest` is the canonical digest of the PDF bytes and therefore equals the generic `artifact_id` digest. Content-addressed identity means the same artifact ID cannot name different bytes. For test fixtures, `span_source_digest` is the digest of the canonical submitted `spans_by_page` payload.

**Key invariants from design (Section 2.7):**

| Invariant | Specification |
|-----------|---------------|
| **Source of spans** | Production PDF is the generic execute-envelope `artifact_id` input by reference, with `pages` in execute parameters. Test-only fixtures use `spans_by_page`+`coord_origin="TOPLEFT"`; the fixture page value uses the published `text-spans@1` page shape minus redundant `page_number`. |
| **`policy: "off"`** | Returns `status="marked"`, `stats.marked=0`, `results` with `changed=false`, no spans processed. Preserves existing text. |
| **`policy: "fonts"`** | Detects inline math by font characteristics (italic, symbol fonts, math unicode ranges). Core passes `policy` from document/profile config. |
| **`spans_unavailable` status** | Returned only after the source was read successfully and the requested pages contain no usable text spans (e.g., scanned image, vector-only page). An unresolved artifact reference or provider/extraction failure is never `spans_unavailable`; see Error taxonomy. |
| **`claimed_overlays`** | Overlay candidates that the capability identifies as inline math hosts. Core uses `outcome="inline-math"` to mark them resolved (prevents duplicate claiming by `formula-recognizer`). |
| **Table cell marking** | `elements` with `type="table"` and `table_ast` receive inline math marks inside cells via `placements` → cell bbox mapping. |
| **Reuses `pymupdf-pdf` internally** | The execute layer resolves the PDF reference to bytes; Toolbox uses its registered `pymupdf-pdf` provider for span extraction. The inline-math provider does not access the artifact store, and no raw spans cross the boundary (ADR-0032). |
| **Error taxonomy** | Reuses: `InvalidInputError` (400), `UnsupportedMediaTypeError` (415), `ArtifactNotFoundError` (404, `artifact_not_found`), `ProviderOutputInvalidError` (502), `ProviderUnavailableError` (503), `ProviderTimeoutError` (504), `OperationCancelledError` (409, `operation_cancelled`). |
| **Cache identity** | Key includes `request_fingerprint`, `docstruct`, `docstruct_math`, `pymupdf`, and `span_source_digest`; version values remain opaque per the shared helper contract. |

### 5.4 DTO Shapes and Provider Registration

```python
# src/acessilia_toolbox/operations/inline_math.py
class InlineMathParameters(OperationalDTO):
    contract: Literal["inline-math@1"]
    pages: Optional[list[int]] = None
    coord_origin: Optional[Literal["TOPLEFT"]] = None  # required with fixture input
    spans_by_page: Optional[dict[str, TextSpansPage]] = None  # text-spans@1 page object minus page_number
    policy: Literal["off", "fonts"] = "fonts"
    elements: list[ElementWithPlacements]
    overlay_candidates: list[OverlayCandidate]

class InlineMathResult(OperationalDTO):
    contract: Literal["inline-math@1"]
    binding: Binding
    status: Literal["marked", "spans_unavailable"]
    stats: InlineMathStats
    results: list[ElementResult]
    claimed_overlays: list[ClaimedOverlay]

# src/acessilia_toolbox/providers/docstruct_math.py
class DocstructMathProvider(ProviderAdapter):
    implemented_version = "1.0.0"
    capabilities = ["document.math.mark_inline"]

    def versions(self) -> dict[str, str]:
        import docstruct
        import fitz  # pymupdf
        return {
            "docstruct": docstruct.__version__,
            # docstruct.text.inline_math has no independent __version__;
            # the distribution version (0.6.0 at the R6 baseline) identifies it.
            "docstruct_math": docstruct.__version__,
            "pymupdf": fitz.__version__,
            "runtime": __version__,
        }

# Each result binding adds `span_source_digest`: the canonical PDF content digest
# for production, or the digest of the canonical `spans_by_page` fixture payload.
```

**Registration updates:**

1. **`providers-config.yaml`**: add provider `docstruct-math` @ `1.0.0` with capability `document.math.mark_inline@1`.
2. **`deploy/providers-config.{default,music,nougat}.yaml`**: re-derived.
3. **`contract/toolbox-contract.json`**: re-derived.
4. **`EXPECTED_EXECUTION_FLAGS`**: add `("document.math.mark_inline", 1): (True, True, True)`.

### 5.5 Test Matrix

| Test Category | Cases | Precedent |
|---------------|-------|-----------|
| **`policy="fonts"`** | Elements with math-like fonts → `changed=true`, `matched_runs>0`, `claimed_overlays` populated | New |
| **`policy="off"`** | Any elements → `changed=false`, `stats.marked=0`, no spans processed | New |
| **`spans_unavailable`** | Valid source read and extraction, but requested pages contain no usable text spans → HTTP 200, `stats.marked=0` | New |
| **Table cell marking** | `type="table"` with `table_ast` + `placements` → inline math marks inside cell bboxes | New |
| **Overlay claiming** | `overlay_candidates` overlapping math runs → `claimed_overlays` with `outcome="inline-math"` and echoed fingerprint | New |
| **Execute-envelope artifact path** | A canonical `sha256:<64 lowercase hex>` PDF `artifact_id` plus `pages` is resolved by the execute layer to bytes before provider invocation; the provider is called with those bytes and operation parameters. A valid-format missing reference returns HTTP 404 `artifact_not_found` without invoking the provider. | R6 decision |
| **Content identity and digest** | Identical PDF bytes yield the same content ID and `span_source_digest`; distinct PDF bytes yield distinct IDs and digests and distinct cache identity. Same ID with different content is not a valid case. | R6 decision; D3 |
| **`spans_by_page` fixture path** | Test-only fixture conforms to the `text-spans@1` page shape with `coord_origin=TOPLEFT`; capture from the real extraction path and byte-for-byte result parity with the artifact-reference path are required for the same PDF. | D1 acceptance; R6 clarified |
| **Element/overlay fingerprints** | Echo unchanged; stale element or overlay rejected per item while fresh siblings apply | D3 acceptance |
| **Span-source digest** | Identical PDF bytes and canonical artifact ID yield the same `span_source_digest`; distinct bytes have distinct IDs, digests, and cache identity | R6 decision; D3 |
| **Footnote** | `elements[].type="footnote"` validates and is accepted | D2 |
| **Error taxonomy** | Missing artifact → 404 `artifact_not_found`; invalid output → 502; provider unavailable → 503; timeout → 504; cancellation → 409 `operation_cancelled`; none become `spans_unavailable` | D4 acceptance |
| **DTO round-trip** | Request/result serialize/deserialize with `extra="forbid"` | PR #284 |
| **Schema freshness** | JSON schemas match `OperationalDTO` models | `test_schema_files.py` |

---

## 6. C-09 Phase 2: Core Migration

### 6.1 Exact Files to Modify (Core `acessilia`)

| File | Change |
|------|--------|
| `libs/core/src/acessilia_core/pipeline/handlers/inline_math.py` | Migrate `_handle_inline_math_marker_method` to call `document.math.mark_inline@1`. Pass the source PDF's canonical `artifact_id` through the standard execute envelope; pass `pages`, `policy` from `inline_math_policy` config (`off`/`fonts`), `elements` with `placements`, and `overlay_candidates` from `picture-description`/`formula-recognizer` as execute parameters. Handle `status="spans_unavailable"` gracefully (no marking, no error). |
| `libs/core/src/acessilia_core/pipeline/enrichment/inline_math.py` | Move the six listed Docstruct operations behind `document.math.mark_inline@1`; table cells are `elements` with `type="table"`, `table_ast` and placements. |
| `libs/core/src/acessilia_core/manifest/builder.py` | Update `invalidate_derived_results` for `inline_math_renewed` (new key per `#982` alignment). Add `inline_math_stale` cleanup logic when capability returns `changed=true`. |
| `libs/core/src/acessilia_core/pipeline/payload.py` | Add `inline_math_renewed` to derived-results invalidation map (shared with F4 — **single integration owner**). Preserve `record_derived` call after successful marking. |
| `libs/core/src/acessilia_core/pipeline/handlers/tables.py` | Update the existing `_mark_table_inline_math`/`inline_math_detection_status` consumer to call the migrated enrichment; no nonexistent `table_enrichment.py` file. |
| `tests/fixtures/docstruct_import_allowlist.json` | Remove `docstruct.text.inline_math.*`, `holds_point`, `is_detached_overlay`, `assign_runs_to_cells`, `top_left_box`, `split_inline_math` entries **only after** local call sites gone. |
| `docs/architecture/docstruct-import-inventory.md` / `.pt-br.md` | Update rows for removed imports. |

### 6.2 Gate Requirement and Fail-Closed Behavior

- **Gate:** `ToolboxGate.require_capability("document.math.mark_inline", 1)` before handler executes.
- **Fail-closed:** If capability unavailable, returns error, times out, or `OperationCancelledError`, handler returns `MethodResult(success=False, validated=False, message=<localized failure>)` and **does not** fall back to local `docstruct.text.inline_math` marking.
- **`spans_unavailable` handling:** Only the genuine no-usable-spans result after a successful source read is a graceful skip: log a warning and return `MethodResult(success=True, validated=True, message="Inline math marking skipped: spans unavailable")` with no mutations. `ArtifactNotFoundError` (404, `artifact_not_found`), `ProviderOutputInvalidError` (502), `ProviderUnavailableError` (503), `ProviderTimeoutError` (504), and `OperationCancelledError` (409, `operation_cancelled`) are operational failures; propagate them as `MethodResult(success=False, ...)` under the fail-closed rule. Never map them to `spans_unavailable`.

### 6.3 Preservation of Policy, `inline_math_renewed`, Stale Cleanup, ADR-0036 Boundary

| Aspect | Preservation / Migration Detail |
|--------|--------------------------------|
| **`inline_math_policy`** | Core reads from document/profile config (`off` | `fonts`). Passed verbatim to capability. `off` = no marking, preserves backward compatibility for profiles that disable it. |
| **`inline_math_renewed`** | New derived-result key (per `#982`). When capability returns `changed=true` for an element, Core calls `invalidate_derived_results(element_ids, keys=["inline_math_renewed"])` then `record_derived(element_ids, "inline_math_renewed", provenance)`. |
| **Stale cleanup** | Core computes request `elements[].input_fingerprint` as `sha256(json.dumps({"text": e.text, "table_ast": e.metadata.get("table_ast"), "placements": e.placements}, ensure_ascii=True, sort_keys=True, default=str))` with `sha256:` prefix; it computes `overlay_candidates[].input_fingerprint` from `{"text": o.text, "bbox": o.bbox, "page_number": o.page_number, "coord_origin": o.coord_origin}` using the same canonical JSON serialization. Toolbox echoes each fingerprint unchanged. Core recomputes against current state before applying; validation and application are atomic per element and per overlay claim, not per response. Skip a stale item without mutation while allowing fresh siblings in that response to apply. On successful apply, clear any prior `inline_math_stale` flag on the element/table. |
| **Durable capability observability** | Record C-09 decisions through the maintainer-ratified Option B `RunPorts.capability_records` helper (table `attempt_capability_records`); use the mapping specified in §6.5. |
| **`record_derived`** | Called after successful mutation with capability's `binding` (provenance). Matches `handlers/text_normalization.py` pattern. |
| **ADR-0036 boundary** | `inline_math_renewed` invalidation is **deterministic and outside the plan** (per ADR-0036). The capability does not dictate invalidation; Core owns the invalidation map in `payload.py` / `formula_conversions.py`. F3 publishes the evidence contract; F4 consumes it for canonical assembly. |
| **No VLM extraction** | Per `D-F3-4` Option A, VLM prompts/schemas remain in Core. This capability is purely Docstruct/font-based. No VLM calls. |

### 6.4 Allowlist Shrinkage and Import Inventory Updates

Following `#1111`/`#977` precedent:

1. **Remove from `docstruct_import_allowlist.json`** (only after local calls gone):
   - `docstruct.text.inline_math.detect_inline_math_by_page`
   - `docstruct.text.inline_math.splice_inline_math`
   - `docstruct.text.inline_math.assign_runs_to_cells`
   - `docstruct.text.inline_math.top_left_box`
   - `docstruct.text.inline_math.holds_point`
   - `docstruct.text.inline_math.is_detached_overlay`
   - `docstruct.text.inline_math.split_inline_math` (if exists)

2. **Update `docstruct-import-inventory.md`** rows to "Migrated to `document.math.mark_inline@1` via `docstruct-math` provider".

3. **Verify** `test_architecture_layers.py` passes with shrunken allowlist.

### 6.5 Durable capability-decision observability

C-09 is in scope for the ratified Option B helper `RunPorts.capability_records`, which persists durable decisions in `attempt_capability_records`. Use the shared vocabulary `adopted|rejected|not_applied|degraded|failed|cancelled`; do not create a capability-local parallel status vocabulary. Keep `versions` opaque as published. Map C-09 outcomes as follows:

| C-09 observation | `capability_records` status |
|-----------------|-----------------------------|
| `status="marked"` and a delta is applied | `adopted` |
| `status="marked"` with no change (including `policy="off"`), or stale element/overlay work skipped | `not_applied` |
| Valid source read with genuine `spans_unavailable` | `degraded` |
| Operational failure in §5.3 (404/502/503/504) | `failed` |
| `OperationCancelledError` (409, `operation_cancelled`) | `cancelled` |

The consumer computes identity before the capability call; response fingerprints are not identity inputs. Record `span_source_digest` alongside the capability versions in the result binding as required by §5.3.

---

## 7. Dependencies and Sequencing (Expanded)

### 7.1 Dependency Graph

```mermaid
graph TD
    CANCEL[#1082: closed by #1134] --> C08TB[C-08 Toolbox: pdf.render@3 + math.recognize@2]
    CANCEL --> C09TB[C-09 Toolbox: document.math.mark_inline@1]
    C08TB --> C08CORE[C-08 Core: formula/table handlers]
    C09TB --> C09CORE[C-09 Core: inline-math-marker + table-enrichment]
    CAPREC[Option B: RunPorts.capability_records] --> C09CORE
    C07[C-07 / #1112: math @2 MERGED] --> C08CORE
    C03[C-03 / #1118: unicode repair phase 2] -.-> C09TB
    C01[C-01: fusion candidate MERGED] -.-> C09CORE
    INVAL[#982: invalidation keys] --> C08CORE
    INVAL --> C09CORE
    F3F4[F3/F4 adapter agreement] --> C08CORE
    F3F4 --> C09CORE
    C08CORE --> F3F4
    C09CORE --> F3F4
```

### 7.2 Sequencing Rules

| Phase | Order | Rationale |
|-------|-------|-----------|
| **Prerequisite** | 1. #1082 cancellation fix (Core; merged in #1134) | The fail-closed prerequisite is satisfied; preserve terminal cancellation in new handlers. |
| **Toolbox Publication** | 2. C-08 PR-A `pdf.render@3`, then PR-B `math.recognize@2` | Both PRs touch globally derived provider/config or contract artifacts. Merge PR-A first; rebase PR-B and regenerate those artifacts from the post-PR-A base before publishing PR-B. |
| | 3. C-09 `document.math.mark_inline@1` | New `docstruct-math` provider; reuses `pymupdf-pdf` internally. |
| **Core Migration** | 4. C-08 Core (formula + table handlers) | Depends on `math.recognize@2` provenance fields (`cache_hit`, `recognition_mode`) for `#982` invalidation. |
| | 5. C-09 Core (inline-math-marker + table-enrichment) | Depends on C-08 for `formula_recognition`/`equation_number` invalidation alignment; `inline_math_renewed` key. |
| **Adapter Agreement** | 6. F3/F4 single integration owner for `payload.py`, `formula_conversions.py`, `canonical_builder.py` | F3 publishes evidence contracts; F4 consumes. No unilateral rewrite. |

### 7.3 Decided Options (Maintainer-Accepted per Design Document)

| ID | Decision | Accepted Option | Rationale |
|----|----------|-----------------|-----------|
| **D-F3-2** | `math.recognize` versioning | **Option A** — Publish `math.recognize@2` with new outcome taxonomy, ranked candidates, provenance; `@1` unchanged during transition | Avoids breaking `@1` clients; exact taxonomy for DN-06 and PL-02 |
| **D-F3-3** | `pdf.render` granularity | **Option A (R2 application)** — Preserve deployed `pdf.render@2`; add `pdf.render@3`/`artifact/image@3` with `shrink_to` + `raw_clip`/`best_effort` | Keeps v2 and image@2 consumers intact while adding versioned result metadata and eliminating migrated local composition |
| **D-F3-4** | VLM scope 0.3.0 | **Option A** — Migrate Docstruct computation to Toolbox (C-08/C-09/C-10); keep VLM gateway (prompts/schemas/retries) in Core | Fiel to `#804` MG-01 explicit text; avoids duplicating `#170`/`ADR-0030` work |
| **D-F3-5** | SDK operations destiny | **Option A** — Retire computational compositions in Core SDK; keep deprecated aliases with exit policy | No external consumer for composed chains; Core calls atomic capabilities directly |

**Technical decisions:** All four decisions are recorded as **RATIFIED** in the accepted design document. Ratification of this exact published addendum revision remains the maintainer’s decision.

### 7.4 Decided Questions (Maintainer-Accepted 2026-12-08)

| Q | Question | Decision | Effect on Addendum |
|---|----------|----------|-------------------|
| **DQ-1** | #1082 cancellation fix scope | PR #1134 closed #1082; three sites were changed and the fourth already guarded cancellation. | **RESOLVED** — the old four-site claim is corrected in the R1 revalidation record (§13.1); cancellation remains terminal in new handlers. |
| **DQ-2** | `pdf.render@3` unusable `raw_clip` behavior | Returns `InvalidInputError(400, "invalid_input", reason="unusable_clip")`; never a successful no-op without artifact | **RESOLVED** — Section 2.3 invariant, 2.5 test matrix, 8.2 R4, 10 updated to single behavior |
| **DQ-3** | `math.recognize@2` provider for 0.3.0 | `rapid-latex-ocr` as default with dedicated per-capability provider key; `recognition_mode` and `provider_version` distinguish real remote from cache/crop-only/fallback | **RESOLVED** — Section 3.1, 3.4, 3.5, 4.4, 8.2 R10 updated; provider key in configs |
| **DQ-4** | `spans_by_page` fixture format | The fixture page value uses the published `text-spans@1` page shape minus redundant `page_number`, with `coord_origin="TOPLEFT"`; capture from the real extraction path and byte-for-byte result parity for the same PDF remain required | **R6 clarified; implementation verification pending** |
| **DQ-5** | F3/F4 single integration owner | Single owner per PR; F3 does not edit `payload.py`, `formula_conversions.py`, `canonical_builder.py` before F4 assumes them | **RESOLVED** — Section 1.4, 6.3, 7.2, 8.1, 8.2 R6 updated with explicit rule |
| **DQ-6** | `inline_math_renewed` invalidation cascade | `formula_recognition` invalidation does not blanket-cascade to `inline_math_renewed`; only overlapping inline-math hosts invalidated via `#982` map; test proves overlap rule | **RESOLVED** — Section 4.5, 6.3, 7.2, 8.2 R7 updated with overlap-only rule |

---

## 8. PR Split Proposal and Material Risks

### 8.1 PR Split

| PR | Repository | Scope | Title Pattern |
|----|------------|-------|---------------|
| **PR-A** | `acessilia-toolbox` | C-08: additive, explicitly versioned `pdf.render@3` as a follow-up to deployed `pdf.render@2`; preserve the published v2 parameters and artifact/image@2 contract | `feat(operations): add pdf.render@3 as an additive revision to published pdf.render@2` |
| **PR-B** | `acessilia-toolbox` | C-08: `math.recognize@2` publication | `feat(operations): publish math.recognize@2 with legitimate_absence and provenance` |
| **PR-C** | `acessilia` | C-08 Core: formula recognition and SDK v3 client + v2 math client | `feat(core): consume pdf.render@3 and math.recognize@2; retire plan_downscale` |
| **PR-D** | `acessilia-toolbox` | C-09: `document.math.mark_inline@1` publication | `feat(operations): publish document.math.mark_inline@1 capability` |
| **PR-E** | `acessilia` | C-09 Core: inline-math-marker + table-enrichment migration | `feat(core): migrate inline-math-marker and table cell marking to document.math.mark_inline@1` |

**Ordering:** #1082/#1134 (cancellation gate satisfied) → PR-A → PR-B → PR-D → PR-C → PR-E → F3/F4 adapter agreement PR. PR-A and PR-B may be prepared in sequence only: PR-A must merge first; then rebase PR-B and rederive every generated provider config and `toolbox-contract.json` from the post-PR-A base. Never publish PR-B with artifacts derived from the pre-PR-A base. If combined into one PR, derive once from the combined source state.

### 8.2 Material Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| **R1: cancellation regression in new C-08/C-09 handlers** | Low | **P2** — A new path could leak cancellation to VLM fallback or silent degradation, violating ADR-0035 and MG-07 inv. 5 | #1082 is closed by #1134; preserve terminal cancellation and add focused propagation tests for each new handler. |
| **R2: `math.recognize@2` `legitimate_absence` not distinguished from error in Core** | Medium | **P1** — Formula handler treats empty candidates as failure, triggers fallback | Core handler must check `outcome` field explicitly; `legitimate_absence` → `MethodResult(success=True, validated=True, message="No formula in region")`, no fallback. |
| **R3: `pdf.render@3` `shrink_to` no-op behavior breaks callers expecting render** | Low | **P2** — Callers that relied on render side-effect (e.g., artifact creation) get original bytes | The v3 no-op branch returns no artifact; Core checks `applied` before retrieval. Use a render-producing request when an image artifact is required. |
| **R4: `raw_clip` best_effort unusable clip returns wrong error type** | Medium | **P2** — Core handler expects consistent error shape | Capability returns `InvalidInputError(400, "invalid_input", reason="unusable_clip")` as the single behavior; no `applied=false` no-op variant. Document in capability README and test. |
| **R5: `document.math.mark_inline@1` `spans_unavailable` silently skips marking** | Medium | **P2** — Inline math missing without error signal | Handler logs structured warning with the source `artifact_id`; metrics counter `inline_math_spans_unavailable`; no retry (spans won't appear later). |
| **R6: F3/F4 adapter conflict in `payload.py` / `canonical_builder.py`** | High | **P1** — Dual normalization, semantic conflict, merge conflicts | **Single integration owner per PR.** F3 publishes contracts; F4 consumes. F3 does not edit `payload.py`, `formula_conversions.py`, `canonical_builder.py` before F4 assumes them. Freeze refactors in shared files until agreement. |
| **R7: `#982` invalidation keys misaligned: blanket cascade to `inline_math_renewed`** | Medium | **P2** — Over-invalidation wastes recomputation | `formula_recognition` invalidation does not blanket-cascade to `inline_math_renewed`; only overlapping inline-math hosts invalidated via `#982` map; integration test proves overlap rule. |
| **R8: `docstruct` pin divergence (Toolbox 0.6.0 vs Core 0.6.2 via #285)** | Medium | **P2** — Cache serves pre-`bare_latex` fix outputs | Require `docstruct` in `reported_versions()` + cache invalidation test in **every** new provider (precedent: PR #277, #284). Align pin via #285 before C-02. |
| **R9: Equation number stripping loses semantic info for cross-references** | Low | **P3** — Downstream consumers expecting full LaTeX with `\tag` | `equation_number.stripped_latex` + `label` preserved in provenance; Core can reconstruct if needed. Document in capability. |
| **R10: `recognition_mode` attribution is assigned to the wrong layer** | Medium | **P2** — Provider claims could misstate cache or Core fallback behavior | Provider reports `remote_ocr`; cache layer reports `cache_only`; Core records `crop_only` and `vlm_fallback` as its own execution evidence. Require explicit sidecar outcome for `legitimate_absence`; never infer it from empty LaTeX. |

---

## 9. Maintainer Questions Resolved

All six DQ questions were **RESOLVED** by maintainer on 2026-12-08, as recorded in Section 7.4. R6 retains the R5 C-09 decisions D1–D5 (accepted 2026-12-11) and records the maintainer-selected B input contract; DQ-4's production capture and parity requirement remains pending implementation evidence.

| Q | Question | Decision | Status |
|---|----------|----------|--------|
| **DQ-1** | #1082 cancellation fix scope | PR #1134 closed #1082; three sites changed and the fourth already guarded cancellation. | **RESOLVED** |
| **DQ-2** | `pdf.render@3` unusable `raw_clip` behavior | `InvalidInputError(400, "invalid_input", reason="unusable_clip")` only; `unusable_clip` is not a `no_op_reason` value | **RESOLVED** |
| **DQ-3** | `math.recognize@2` provider for 0.3.0 | `rapid-latex-ocr` default through a separate v2 Core key; `/version` provides provider identity, with descriptor fallback. Mode ownership follows Section 3.3. | **RESOLVED** |
| **DQ-4** | `spans_by_page` fixture format | Use the published `text-spans@1` page object minus `page_number`, with `coord_origin="TOPLEFT"`; capture through the real extraction path and byte-for-byte parity for the same PDF must be verified | **R6 clarified; implementation verification pending** |
| **DQ-5** | F3/F4 single integration owner | Single owner per PR; F3 no edits to shared files before F4 assumes them | **RESOLVED** |
| **DQ-6** | `inline_math_renewed` invalidation cascade | No blanket cascade; overlap-only via `#982` map; test proves rule | **RESOLVED** |

---

## 10. Reconciliation with Accepted Design Document

**Source:** `/Users/akira/.orca/bots/acessilia-architect/design-proposals/core-804-f2-f3-toolbox-contracts-and-integration.md` (Sections 2.6, 2.7, and Section 9 update)

| Aspect | Design Document (Authoritative) | This Addendum | Status |
|--------|----------------------------------|---------------|--------|
| **`pdf.render@3` parameter compatibility** | `shrink_to` and `raw_clip` exclude each other and new transforms exclude existing `max_side`/`clip`; the published `max_side` + `clip` combination remains accepted | Parameter schema and provider validation preserve the full `pdf.render@2` request surface in v2 and document its v3-compatible baseline | ✅ R2 aligned |
| **`scale` no-op reason** | `applied: false, no_op_reason: "already_within_scale"` | Included in result schema | ✅ Aligned |
| **`raw_clip` best_effort unusable** | `InvalidInputError(400, "invalid_input", reason="unusable_clip")` only; never full page and never a no-op | Single 400 behavior per DQ-2 | ✅ Aligned (DQ-2) |
| **`plan_downscale` removal** | Retired from the migrated Core SDK path, replaced by pure `validate_shrink_to` | Specified in SDK migration (Section 4.1) | ✅ Aligned |
| **`math.recognize@2` outcome taxonomy** | `recognized` | `legitimate_absence` | Included; `candidates=[]` required for `legitimate_absence` | ✅ Aligned |
| **Equation number stripping** | `equation_number: {label, stripped_latex}` | Included in result schema | ✅ Aligned |
| **Provenance fields** | `cache_hit`, `provider`, `provider_version`, `recognition_mode`, `docstruct_version` | Toolbox result carries provider/cache-observed values; Core execution evidence carries `crop_only` and `vlm_fallback` | ✅ R2 aligned |
| **Closes #118** | `legitimate_absence` returns HTTP 200, not 502 | Explicit in invariants and test matrix | ✅ Aligned |
| **`document.math.mark_inline@1` source** | §2.7 specifies `source_artifact_id` + `pages` or a `spans_by_page` fixture via `oneOf` | Per the maintainer-selected B option, R6 uses the generic execute-envelope `artifact_id`; `pages` and context remain parameters; fixtures are test-only. This is a material delta from §2.7 and is submitted for exact-revision ratification; the design document is unchanged. | **R6 proposed; ratification pending** |
| **Policy `off`/`fonts`** | Preserved | Included in request schema and Core migration | ✅ Aligned |
| **`spans_unavailable` status** | Non-error degradation | Handler returns success with warning, no mutation | ✅ Aligned |
| **`claimed_overlays`** | `outcome: "inline-math"` | Included in result schema | ✅ Aligned |
| **Reuses `pymupdf-pdf` internally** | Per ADR-0032 | Provider `versions()` includes `pymupdf`; spans extracted internally | ✅ Aligned |
| **No VLM extraction** | Per D-F3-4 Option A | Explicitly stated in Core migration (Section 6.3) | ✅ Aligned |
| **ADR-0036 boundary** | `inline_math_renewed` invalidation deterministic, outside plan | Core owns invalidation map in `payload.py`; overlap-only per DQ-6 | ✅ Aligned (DQ-6) |
| **#1082 prerequisite** | Cancellation gate for C-08/C-09 Core | Closed by merged #1134; sequencing requires terminal propagation in new handlers | ✅ R2 aligned |
| **#982 invalidation keys** | `formula_recognition`, `equation_number`, visual ownership, `inline_math_renewed` | Mapped in Sections 4.5 and 6.3; overlap-only cascade per DQ-6 | ✅ Aligned (DQ-6) |
| **F3/F4 shared adapter** | Single integration owner for `payload.py`, `formula_conversions.py`, `canonical_builder.py` | Called out in PR split and risks (Section 8); F3 no edits before F4 per DQ-5 | ✅ Aligned (DQ-5) |

---

## 11. Remaining Unverified Statements

| Statement | Why Unverified | Status |
|-----------|----------------|--------|
| Core develop R6 base `f507c3c3dd735449fc1a7826eb1cafefc3e47a2a` | Confirmed as the current remote `develop` at R6 authoring; R5 is integrated in PR #1159. | **VERIFIED for R6 base** |
| Historical Core R5 base `3fd95991ba734dec00dab1c1c1ca32a1f05936b2` and R5 addendum SHA-256 `1b544c64a5223fd5ed87a45645056795126af3bec115c944629e13a9a1e79d55` | R5 was integrated by PR #1159 at commit `962ad1ad1248c15205579d9025e87f9e4b52b07b`; the byte hash was verified after integration. | **HISTORICAL R5 provenance** |
| Historical Core R2 baseline `ffd41d16c6c64a17fc577ea46f0311cad1a3cb8a` and carried-forward Toolbox baseline `a0481dd4d0acad240ae9aa617b694326660a052a` | R2 revalidation baselines; authoring snapshots `603b141b` and `6d972c7b` from 2026-12-08 are historical, not current develop. Toolbox baseline is inherited, not revalidated for R6. | **HISTORICAL / carried forward** |
| C-08 tracking issue is #1131, C-09 is #1132 | Tracking references for this document; live issue state not asserted. | **UNVERIFIED** |
| `docstruct.text.inline_math` module structure matches capability operations exactly | Assumed from design reference to `holds_point`, `is_detached_overlay`, `assign_runs_to_cells`, `top_left_box`, `splice_inline_math`, `detect_inline_math_by_page`. | **UNVERIFIED** |
| `spans_by_page` conforms to the published `text-spans@1` page shape | R6 retains the fixture shape without redundant `page_number` and requires `coord_origin="TOPLEFT"`; actual capture and byte-parity checks remain acceptance criteria for Toolbox implementation. | **Schema aligned; runtime parity pending** |
| `rapid-latex-ocr` is the provider for `math.recognize@2` in 0.3.0 | Maintainer accepted Rapid as the `@2` default, isolated from `@1` by a separate Core config key; current adapter `/version` is the provider-identity source, with descriptor fallback. | **RESOLVED per DQ-3 and R2 decision** |
| `docstruct.geometry.boxes.best_effort_clip` exists and has the specified behavior | Assumed from design reference; not verified in codebase. | **UNVERIFIED** |
| `docstruct` version in `reported_versions()` invalidates cache for all new providers | Pattern established in PR #277, #284; must be verified for `docstruct-math`, `docstruct-structure`, `pymupdf-pdf@1.25`, `rapid-latex-ocr`. | **UNVERIFIED** |
| `#1082` cancellation fix | Closed by merged Core PR #1134; the old four-site description was corrected by R1 revalidation to three changed sites because the fourth already guarded cancellation. | **RESOLVED; see §13.1** |
| `inline_math_renewed` is a new `#982` key (not existing) | Assumed from design Section 9 and C-09 scope; must confirm against `#982` current key list. | **UNVERIFIED** |

---

## 12. File Path and Section Summary

**Repository output:** `design-proposals/core-804-c08-c09-implementation-addendum.md`

**Section headings created:**

1. Status, Scope, and Evidence
2. C-08 Phase 1: additive `pdf.render@3` while preserving deployed `pdf.render@2`
   - 2.1 Manifest Version and Provider
   - 2.2 Request Parameters (`shrink_to`, `raw_clip`, preserve published v2 parameters)
   - 2.3 Result Schema (`applied`, `no_op_reason`, `clip_used`)
   - 2.4 DTO Shapes and Provider Registration
   - 2.5 Test Matrix
3. C-08 Phase 1: `math.recognize@2` Toolbox Capability
   - 3.1 Manifest Version and Provider
   - 3.2 Request Schema (`region_target`, `separate_equation_number`)
   - 3.3 Result Schema (`outcome`, ranked `candidates`, `equation_number`, enriched `provenance`)
   - 3.4 DTO Shapes and Provider Registration
   - 3.5 Test Matrix (including `legitimate_absence` for #118)
4. C-08 Phase 2: Core & SDK Migration
   - 4.1 Exact Files to Modify
   - 4.2 Gate Requirement and Fail-Closed Behavior
   - 4.3 Removed Core/SDK Logic (plan_downscale, best_effort_clip, ranked candidates, equation splitting)
   - 4.4 Provenance and Cache Identity
   - 4.5 Impact on Formula and Table Handlers (#982 Invalidation Keys)
5. C-09 Phase 1: `document.math.mark_inline@1` Toolbox Capability
   - 5.1 Manifest Version and Provider (new `docstruct-math`, reuses `pymupdf-pdf`)
   - 5.2 Request and execute input (primary PDF by reference; operation parameters; test-only `spans_by_page` fixture)
   - 5.3 Result Schema (`status`, `stats`, `results`, `claimed_overlays`)
   - 5.4 DTO Shapes and Provider Registration
   - 5.5 Test Matrix
6. C-09 Phase 2: Core Migration
   - 6.1 Exact Files to Modify
   - 6.2 Gate Requirement and Fail-Closed Behavior
   - 6.3 Preservation of Policy, `inline_math_renewed`, Stale Cleanup, ADR-0036 Boundary
   - 6.4 Allowlist Shrinkage and Import Inventory Updates
   - 6.5 Durable capability-decision observability (`RunPorts.capability_records`)
7. Dependencies and Sequencing (Expanded)
   - 7.1 Dependency Graph (Mermaid)
   - 7.2 Sequencing Rules
   - 7.3 Decided Options (D-F3-2, D-F3-3, D-F3-4, D-F3-5 — all ratified)
   - 7.4 Decided Questions (DQ-1 to DQ-6; DQ-4 implementation verification pending)
8. PR Split Proposal and Material Risks
   - 8.1 PR Split (5 PRs across 2 repos)
   - 8.2 Material Risks and Mitigations (10 risks, updated per decisions)
9. Maintainer Questions Resolved (6 decisions recorded)
10. Reconciliation with Accepted Design Document (exact delta table, updated per decisions)
11. Remaining Unverified Statements (R6 base and schema alignment verified; runtime fixture parity pending)
12. File Path and Section Summary (this section)
13. R1/R2 historical revalidation records
13.5 R3 Contract Additions (Q1, Q2, Q3; historical)
13.6 R4 Factual Correction (cancellation status; historical)
13.7 R5 C-09 Decisions D1–D5 (historical)
13.8 R6 C-09 execute-envelope input (this revision)

---

*This addendum is an architectural specification for implementation. It does not authorize code changes or merges. Historical SHA snapshots from authorship are identified as such and are not current state. Ratification of this exact R6 revision is the maintainer’s decision. The six questions in Section 9 are **RESOLVED** per maintainer decisions recorded in Section 7.4; C-09 decisions D1–D5 are retained, and the R6 input-contract delta is submitted for ratification.*

---

## 13. R1 Revalidation — historical record, superseded in R2

**Author:** Acessilia Architect (read-only role). **Revalidated against:** Core `A11yDevs/acessilia` develop `f897a92545306ca7c7c9843138f425343f197d98` (merges PR #1134) and Toolbox `A11yDevs/acessilia-toolbox` develop `8c452c2728e713fab55eed5b61cb3ce9a1445d6c` (merges PR #289, the Toolbox-side C-04 `document.structure.repair@1` publication). Both repositories were cloned read-only into a scratch worktree outside this bot's home and checked out at the exact SHAs above; `gh` (`issue view`, `pr view`, `issue list`) supplied issue/PR state. **Verdict: no decision ratified by the design document (D-F3-2…D-F3-5) is contradicted.** Everything below is drift in the addendum's own baseline, issue numbers, or exact file/line targets — none of it changes what C-08/C-09 are supposed to build, and the prerequisite gate is now clear. The ordering, PR split (§8.1) and acceptance criteria stated elsewhere in this addendum **remain correct for dispatch now**, conditioned on the file-path corrections in §13.2 being applied when PR-C/PR-E are actually scoped (the Toolbox-side PR-A/PR-B/PR-D are schema/contract work and are unaffected by this section).

### 13.1 Baseline and prerequisite — verified, drifted, resolved

| # | Statement in this addendum | Status | Corrected value / evidence |
|---|---|---|---|
| 1 | §1.2: Core develop baseline `603b141b` — **UNVERIFIED**, historical authorship snapshot (2026-12-08), not current; Toolbox develop baseline `6d972c7b` — **UNVERIFIED**, historical authorship snapshot (2026-12-08), not current | **OBSOLETE** | Current heads, directly verified: Core `f897a92545306ca7c7c9843138f425343f197d98`; Toolbox `8c452c2728e713fab55eed5b61cb3ce9a1445d6c`. |
| 2 | §1.2: earlier draft listed incorrect tracking references for C-08 and C-09 | **DRIFTED** | The old issue references were unrelated to this C-08/C-09 addendum and have been editorially corrected to **Core #1131** (C-08) and **Core #1132** (C-09), the tracking references specified for this publication. This correction does not assert live issue state. |
| 3 | §1.4 / §7.2 / §8.2 R1 / §9 DQ-1: "#1082 (cancellation) — **BLOCKING PREREQUISITE**... Four Core sites (`toolbox_math_tools.py`, `inline_math.py`, `text_normalization.py`, `causal_actions.py`) still catch `ToolboxOperationCancelled` under `except ToolboxError`. Must be fixed before activating F3 remote routes." | **RESOLVED — refined, not contradicted** | Issue #1082 is **CLOSED** (`2026-12-10T03:45:07Z`), fixed by merged PR #1134 ("Closes #1082"). PR #1134 itself confirms it changed **three** sites, not four: `libs/core/src/acessilia_core/toolbox/toolbox_math_tools.py` (`toolbox_recognize_formula`, `toolbox_convert_latex`, `toolbox_verbalize_latex`), `libs/core/src/acessilia_core/pipeline/enrichment/inline_math.py` (`_TextSpanReader.pages`), and `libs/core/src/acessilia_core/execution/causal_actions.py` (the `pdf.render@2` crop handler). `pipeline/handlers/text_normalization.py`'s `_handle_norm_fix_method` needed no change — it already guarded both exceptions together (added earlier by an unrelated commit, `f2412913`) and already carried its own cancellation-propagation test. **The blocking prerequisite for the C-08 and C-09 Core-migration phases (§4, §6) is now satisfied**; the Toolbox-publication phases (§2, §3, §5) never depended on it. |

### 13.2 File, path and symbol verification (§4.1, §4.3, §6.1) — drifted, with corrected values

None of these touch a ratified contract decision; they are exact-location errors in the "files to modify" tables, found by reading the current source.

| # | Addendum statement | Verified against current HEAD | Correction |
|---|---|---|---|
| 4 | §4.1: `libs/core/src/acessilia_core/pipeline/handlers/formula.py` — "Migrate `_handle_formula_recognizer_method` to call `math.recognize@2`. Remove local `ranked_latex_candidates`, `latex_text_agreement`, equation splitting logic." | `handlers/formula.py` exists but contains only the `mathml`/`latex-verbalizer` handlers (`math.convert@2`/`math.verbalize@2`, C-07, already merged) — no `_handle_formula_recognizer_method`, no `ranked_latex_candidates`/`latex_text_agreement` reference at all. | `_handle_formula_recognizer_method` lives in a **separate file**, `libs/core/src/acessilia_core/pipeline/handlers/formula_recognition.py:170` (not mentioned anywhere in this addendum). It is a thin plan-method wrapper that calls `_enrich_formula_latex` from `pipeline/enrichment/formulas.py`. Retarget §4.1's row to `formula_recognition.py` for the handler migration. |
| 5 | §4.1: `libs/core/src/acessilia_core/pipeline/handlers/table.py` — "Migrate table formula recognition (if any) to `math.recognize@2`." | `handlers/table.py` does not exist (the real file is `handlers/tables.py`, plural). A repo-wide grep for `math.recognize`/`recognize_formula`/`formula_recognizer` inside `pipeline/handlers/tables.py` and `pipeline/enrichment/tables.py` returns **no matches**. | There is no table-level formula-recognition call site today — the addendum's own "(if any)" hedge resolves to "none found." Drop this row, or replace it with an explicit statement that C-08's Core migration has no `tables.py` target (table cell formulas, if any exist downstream, are out of scope for C-08 and belong to C-10's `document.table.normalize@1` territory per the later addendum's §3.3). |
| 6 | §4.3: "`ranked_latex_candidates` (local ranking/agreement) \| Location: `handlers/formula.py`, `toolbox_math_tools.py`"; "`latex_text_agreement` (text layer comparison) \| Location: `handlers/formula.py`, `toolbox_math_tools.py`" | `ranked_latex_candidates` and `best_effort_clip` (the two symbols C-08 is supposed to retire "do Core/SDK" per design §1/§2.6) have **exactly one** production import site in the entire monorepo: `libs/sdk/src/acessilia_sdk/operations/formula.py:46-47` (`from docstruct.geometry.boxes import PageBox, best_effort_clip` / `from docstruct.text.latex import ranked_latex_candidates`). `toolbox_math_tools.py` only *mentions* `ranked_latex_candidates` in a docstring (line 65, describing what the Toolbox's ranked-candidates list correlates to) — it does not import or call it. `handlers/formula.py` has no reference to either symbol. `latex_text_agreement` is imported separately by `pipeline/enrichment/formulas.py:73,805` (a third file, also not listed). | **Material gap, not just a typo**: `libs/sdk/src/acessilia_sdk/operations/formula.py` — the file the independently-written `core-804-c06-c10-c11-implementation-addendum.md` §4.3 correctly names as C-11's `formula.py` blocker, citing the same lines 46-47 — is the actual home of the computation this addendum's §4.1/§4.3 attribute to `handlers/formula.py`/`toolbox_math_tools.py`. **Add `libs/sdk/src/acessilia_sdk/operations/formula.py` to §4.1's "Exact Files to Modify" table** (it is currently absent); correct §4.3's "Location" column for `ranked_latex_candidates`/`best_effort_clip` to point there instead of `handlers/formula.py`/`toolbox_math_tools.py`. `pipeline/enrichment/formulas.py`'s own `latex_text_agreement` usage (text-layer agreement scoring inside `_enrich_formula_latex`, distinct from the SDK crop/rank composition) is a second, independent call site this addendum should decide to migrate or explicitly keep local — not assumed resolved by fixing the SDK file alone. |
| 7 | §2.1: "Rationale for revision (not new capability): Per `D-F3-3` Option A, extending the existing `pdf.render` avoids capability proliferation..."; but §1.3's migration-map row and §8.1 PR-A's title ("publish `pdf.render@2` with scale and best_effort_clip") frame it as if `pdf.render@2` does not exist yet. | `pdf.render@2` **already exists and is already in production** at this Toolbox HEAD (`capabilities/pdf.render.v2.yaml`, history back to PR #57 — predates this whole F2/F3 tranche). Its current, documented parameters are exactly `page_number`, `dpi`, `max_side`, `clip` (per `docs/pdf-render.md`) — **not** "`@1`-era legacy parameters" as §2.2 calls them; they are `@2`'s own current parameters (version 1 has only `page_number`/`dpi`, no `max_side`/`clip` at all). The current result schema (`artifact/image@2`) already reports a field named `scale` (meaning *pixels per page unit*, i.e. `dpi / 72`) — a **name collision** with this addendum's proposed new **input** parameter `scale` (meaning a 0–1 target shrink factor, §2.2). | Not a contradiction of D-F3-3 (extending the existing v2 is still exactly the right call, and is what §2.1 already says) — but §1.3, §2.2's "legacy parameter" framing, and §8.1 PR-A's title should be corrected to describe this as a **further revision of the existing, already-shipped `pdf.render@2`** (adding `scale`/`raw_clip`/`clip_min_side`/`clip_policy` to its current `page_number`/`dpi`/`max_side`/`clip` parameter set), not a first-time "@1 → @2" migration. Flag the `scale` name collision between the new request field and the existing result field for whoever writes PR-A/PR-C — recommend the request-side parameter be renamed (e.g. `shrink_to`) or the collision be explicitly accepted and documented, a small implementation decision this addendum does not need the maintainer to make before dispatch, but the PR author must not miss. |
| 8 | §6.1: `libs/core/src/acessilia_core/pipeline/handlers/table_enrichment.py` — "Migrate `detect_inline_math_by_page`, `splice_inline_math`, `assign_runs_to_cells`, `top_left_box`, `holds_point`, `is_detached_overlay` to call capability..."; separately, same table: `libs/core/src/acessilia_core/enrichment/inline_math.py` — "Remove local `docstruct.text.inline_math` imports. Keep only delta application logic." | `handlers/table_enrichment.py` does not exist. `enrichment/inline_math.py` (missing the `pipeline/` segment) does not exist either. **Both rows resolve to the same single, correctly-named file**: `libs/core/src/acessilia_core/pipeline/enrichment/inline_math.py`, confirmed to import exactly the six listed `docstruct.text.inline_math`/`docstruct.geometry.boxes`/`docstruct.text.negation_overlay` symbols (lines 34-43) and use them at lines 279-568. Its consumer handler is `libs/core/src/acessilia_core/pipeline/handlers/tables.py` (not `table_enrichment.py`), which imports `_mark_table_inline_math`/`inline_math_detection_status` from that same file at lines 44-45 and calls `_mark_table_inline_math` at line 96 — independently corroborated by `core-804-c06-c10-c11-implementation-addendum.md` §3.6, which cites the identical lines for an unrelated purpose (C-10/C-09 handler-sharing risk). | **Collapse the two rows into one**: target file `pipeline/enrichment/inline_math.py` for the symbol migration, and add `pipeline/handlers/tables.py` (for the `_mark_table_inline_math`/`inline_math_detection_status` call sites) as the actual consumer-side file alongside the already-correctly-listed `pipeline/handlers/inline_math.py` (the separate `inline-math-marker` plan method, confirmed to import `inline_math_detection_status` at line 39/84 — this one was already right). |
| 9 | §2.4/§4.1: `validate_scale(scale: float) -> bool` (new pure SDK function, to replace `plan_downscale`) | `plan_downscale` still exists at `libs/sdk/src/acessilia_sdk/toolbox/clients/pdf.py:341`, unchanged. `validate_scale` does not exist anywhere in either repository yet. No `best_effort_clip` *helper* exists in `sdk/toolbox/clients/pdf.py` to remove (per #6, `best_effort_clip` itself — the raw `docstruct` function — is imported directly by `operations/formula.py`, by Core's `pipeline/enrichment/common.py:31,161,223`, and by `pipeline/toolbox.py:130,132`, none of which `sdk/toolbox/clients/pdf.py` touches). | **Verified, not drifted**: this confirms C-08's Core/SDK migration phase genuinely has not started (consistent with #1131 being open with no linked PR). Correction folded into #6 above: §4.1's "Remove `best_effort_clip` helper" instruction should be rewritten against `operations/formula.py`, and should also note (new, not previously listed) that Core's own `pipeline/enrichment/common.py` and `pipeline/toolbox.py` call `docstruct.geometry.boxes.best_effort_clip` directly for unrelated crop decisions — these two Core call sites are **outside C-08's scope** (they are not part of the formula/table recognition path this addendum covers) and must not be touched by a PR-C that is only retiring the SDK's formula-composition usage. |

### 13.3 R1 scope note — historical, superseded by R2

The R1 statement was written against older Core/Toolbox SHAs and did not account for the deployed `pdf.render@2` request/result contracts. R2 applies the maintainer-accepted decisions below: preserve v2, add an explicitly versioned v3 path for the new result, and keep `math.recognize@2` and `document.math.mark_inline@1` as proposed capabilities.

## 13.4 R2 Revalidation — historical develop baselines, superseded by R3

R2 was revalidated after confirming the complete refs: Core `develop` `ffd41d16c6c64a17fc577ea46f0311cad1a3cb8a` (includes #1144) and Toolbox `develop` `a0481dd4d0acad240ae9aa617b694326660a052a`. This section supersedes the R1 revalidation above and the R1 document in PR #1149, closed without merge.

| Area | Current observed contract | R2 consequence |
|---|---|---|
| `pdf.render@2` | `capabilities/pdf.render.v2.yaml`: input `artifact/binary@1`, media PDF/PNG/JPEG; output `artifact/image@2`, `by_reference: true`; provider `pymupdf-pdf >=1.24`. `schemas/image@2.json` keeps `artifact_id`, `clip`, `scale`, `dpi`, dimensions and source fields, with `additionalProperties: false`. | Keep v2 and image@2 unchanged. R2's added result fields use `pdf.render@3` + `artifact/image@3`, retaining by-reference output and all input media types. `clip` and output `scale` keep their published meanings; new input is `shrink_to`. |
| Core PDF consumer | Current SDK `libs/sdk/src/acessilia_sdk/toolbox/clients/pdf.py` reads `artifact_id`, validates `clip`, fetches the PNG by reference and parses `RenderedPageMetadata` for image@2. | Keep the v2 client; add a separate v3 result/client and skip artifact retrieval when `applied=false`. |
| Request compatibility | The current provider accepts the existing `max_side` and `clip` together; Core's client constructs both when requested. | New `shrink_to` and `raw_clip` conflict with old transforms, but old `max_side` + `clip` remains valid; no required transform group and no new PDF-only envelope. |
| `math.recognize@1` | Manifest currently lists `rapid-latex-ocr`, `docling-math`, `pp-formulanet`, timeout hint 300. Core's existing key is `toolbox_math_recognize_provider` (default `pp-formulanet`); SDK accepts `artifact_id`. | Preserve v1. R2 adds a separate v2 Core key `toolbox_math_recognize_v2_provider` defaulting to Rapid, passed explicitly only for v2. |
| Rapid provider | Toolbox config descriptor is version `0.1`, timeout 60. Adapter uses `version_policy="verified"`, calls `/version`, and obtains `provider_version` there with descriptor fallback; `/predict` currently consumes `latex`, optional `confidence` and `bbox`. | Keep descriptor at 0.1, timeout 60, use reported version, and require an explicit sidecar outcome for legitimate absence. Empty LaTeX without that outcome is invalid provider output. |
| Core C-08 target files | In current Core, formula handler is `pipeline/handlers/formula_recognition.py`; candidate composition is in `libs/sdk/src/acessilia_sdk/operations/formula.py`; text agreement is in `pipeline/enrichment/formulas.py`. There is no table-level formula-recognition target in `pipeline/handlers/tables.py`. | Retarget §4.1/§4.3; leave unrelated `best_effort_clip` eligibility checks in `pipeline/enrichment/common.py` and `pipeline/toolbox.py` out of C-08 scope. |
| Core C-09 target files | Inline-math computation is in `pipeline/enrichment/inline_math.py`; consumers are `pipeline/handlers/inline_math.py` and `pipeline/handlers/tables.py`. | Retarget §6.1; do not refer to nonexistent `table_enrichment.py` or `enrichment/inline_math.py` paths. |
| DQ-2 and PR ordering | DQ-2 chooses one 400 error for unusable `raw_clip`. Provider configs and `toolbox-contract.json` are generated from shared source files. | Remove every unusable-clip no-op alternative. PR-A precedes PR-B; after A merges, rebase B and regenerate global outputs from the new base. |

The published schemas and Core clients at the R2 base confirmed why the version split was required. The new `pdf.render@3`/`image@3` and `math.recognize@2` definitions remain design proposals; their implementation is future Toolbox/Core work. R2 was ratified through PR #1150. No code, ADR, AEP or Project was changed by that specification.

### 13.5 R3 Contract Additions (Q1, Q2, Q3; historical)

R3 supersedes the ratified R2 of PR #1150 and is based on Core develop integration commit `853963bd8453ce9d34a1557e268dc52f0406855e`. The inherited Toolbox baseline for the reviewed `pdf.render@2` surface is `a0481dd4d0acad240ae9aa617b694326660a052a`. The changes below add no capability or code; Q1, Q2(a), and Q2(d) make the R2 behavior explicit, while Q2(b), Q2(c), and Q3 add material contract semantics submitted for fresh human ratification.

| Question | R3 contract | Classification |
|---|---|---|
| Q1 `shrink_to` | `effective_scale = min(dpi / 72, shrink_to)`. If equal to `dpi / 72`, return `applied=false`, `no_op_reason="already_within_scale"`, and no artifact; otherwise render at `scale=shrink_to`, with `applied=true`. | Clarification consistent with R2 |
| Q2(a) minimum side units | `clip_min_side` is in page units, default 4, minimum 1. | Clarification consistent with R2 |
| Q2(b) `best_effort` | Normalize corner order; convert origin to top-left; intersect with page bounds; expand symmetrically around the resulting center to the minimum; clamp to page bounds. If the entire page is smaller than the minimum in one dimension, use that full dimension; a smaller result caused by page bounds is valid. | Material addition; ratification requested |
| Q2(c) unusable boundary | Non-finite coordinate, empty page intersection, or zero area after intersection returns `InvalidInputError(400, "invalid_input", reason="unusable_clip")`. No full-page fallback or no-op. | Material addition; ratification requested |
| Q2(d) `clip_used` | Object has `left`, `top`, `right`, `bottom`, and the input `coord_origin`; coordinates describe the accepted rectangle in the input frame. | Clarification consistent with R2 |
| Q3 binary payload limit | `pdf.render@3` validates the effective binary payload at 32 MiB before cache lookup and provider execution; over limit returns HTTP 413 `payload_too_large`. The global deployment upload cap remains an outer limit, not a replacement. | Material addition; ratification requested |

The R3 contract behavior changes are confined to `pdf.render@3` in Sections 2.1–2.5. Other textual changes only update revision/base provenance, the file-section index, and the historical R2 label. No other contract decisions changed. The exact R3 revision is submitted for maintainer ratification; no code, ADR, AEP or Project is changed.


### 13.6 R4 factual correction — cancellation status

R4 supersedes the R3 revision from PR #1151 and is based on Core develop integration commit `8ea0b30aac904670cf65994c709f8c92f6245702`. In Sections 3, 4 and 5, `OperationCancelledError` is corrected from HTTP 499 to HTTP 409 `operation_cancelled`, matching the published Toolbox contract and AEP-0001. The design document Section 0 taxonomy is aligned to the same status and code. Reference `#1003` remains because its acceptance criterion requires the contractual HTTP 409 plus `operation_cancelled` pair. These factual corrections do not change `pdf.render@3` or decisions Q1–Q3.

The exact R4 revision is submitted for maintainer ratification. No code, ADR, AEP or Project was changed.

## 13.7 R5 C-09 Decisions D1–D5

R5 is based on Core `develop` `3fd95991ba734dec00dab1c1c1ca32a1f05936b2` and supersedes the R4 revision merged by PR #1152. It incorporates the maintainer-accepted D1–D5 from `c09-decision-package.md` (2026-12-11), updating the C-09 request/result contract and Core migration guidance in Sections 5.2, 5.3, 6.3, 7.4, 9 and 11. D1 aligns fixture pages with the published `text-spans@1` shape and `coord_origin`; D2 adds `footnote`; D3 defines canonical per-element/per-overlay fingerprints, removes `binding.input_fingerprint`, and adds `span_source_digest`; D4 narrows `spans_unavailable` and records operational error handling; D5 references the ratified `capability_records` helper and status mapping. DQ-4's schema alignment is specified, while actual production fixture capture and parity remain implementation acceptance checks.

The exact R5 revision was merged in PR #1159 and is historical; R6 supersedes it. No code, ADR, AEP or Project was changed by R5.

## 13.8 R6 C-09 Execute-Envelope Input

R6 is based on Core `develop` `f507c3c3dd735449fc1a7826eb1cafefc3e47a2a` and supersedes R5, merged in PR #1159 at `962ad1ad1248c15205579d9025e87f9e4b52b07b` (ratified R5 addendum SHA-256 `1b544c64a5223fd5ed87a45645056795126af3bec115c944629e13a9a1e79d55`). Per the maintainer-selected option B, production sends the PDF as the generic execute-envelope `artifact_id`; `pages`, `policy`, `elements`, and `overlay_candidates` remain execute parameters. `source_artifact_id` and the cross-source `oneOf` are removed; `spans_by_page` remains a TOPLEFT-only fixture for tests. `versions()` reports `docstruct.__version__` for both `docstruct` and `docstruct_math`, without reading a submodule `__version__`.

R6 updates Sections 1.1–1.3, 5.1–5.5, 6.1, 7.4, 9–12, and this revision record: it aligns the production input with the generic reference channel, replaces the impossible same-ID/different-bytes test with content-address identity assertions, requires 404 `artifact_not_found` without provider invocation for missing references, and requires byte-for-byte fixture parity against the real extraction path for the same PDF. The accepted design document's Section 2.7 remains unchanged and still describes the R5 `source_artifact_id`/`oneOf` input; this is a material contract delta submitted for ratification in this exact R6 revision.

The exact R6 revision is submitted for human maintainer ratification. No code, design document, ADR, AEP or Project was changed.
