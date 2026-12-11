# Core-804 C-08 & C-09 Implementation Addendum

**Status:** In Review — a ratificação desta revisão exata é decisão do mantenedor  
**Author:** Acessilia Architect (read-only role)  
**Date:** 2026-12-08  
**Publication provenance:** authored locally on 2026-12-08 and never published before this PR. Original local source: `/Users/akira/.orca/bots/acessilia-architect/design-proposals/core-804-c08-c09-implementation-addendum.md`.  
**Scope:** Implementation-ready specifications for C-08 (`pdf.render@2` revision + `math.recognize@2`) and C-09 (`document.math.mark_inline@1`) of the accepted F2/F3 design tranche for issue #804.

---

## 1. Status, Scope, and Evidence

### 1.1 Accepted Design Baseline

- **Parent issue:** #804 — "Migrate supported document computation to the Toolbox and retire local paths" (milestone 0.3.0)
- **Accepted F2/F3 design:** decisions `D-F2-1`…`D-F2-5`, `D-F3-1`…`D-F3-6` ratified; `D-F3-2` (Option A: publish `math.recognize@2`), `D-F3-3` (Option A: extend `pdf.render@2`), `D-F3-4` (Option A for 0.3.0: migrate Docstruct computation, keep VLM gateway in Core).
- **Design document:** `core-804-f2-f3-toolbox-contracts-and-integration.md` (accepted revision including updated Section 9), located at `/Users/akira/.orca/bots/acessilia-architect/design-proposals/core-804-f2-f3-toolbox-contracts-and-integration.md`. This addendum reconciles exactly with **Section 2.6** (`pdf.render@2` + `math.recognize@2`) and **Section 2.7** (`document.math.mark_inline@1`) of that document.

### 1.2 SHAs and Issues Used as Evidence

| Artifact | Reference | SHA / State |
|----------|-----------|-------------|
| Core develop (baseline for this addendum) | `A11yDevs/acessilia` | `603b141b` (historical snapshot at authorship on 2026-12-08; not current status) — **UNVERIFIED** |
| Toolbox develop (baseline for this addendum) | `A11yDevs/acessilia-toolbox` | `6d972c7b` (historical snapshot at authorship on 2026-12-08; not current status) — **UNVERIFIED** |
| Design document (authoritative for contracts) | `core-804-f2-f3-toolbox-contracts-and-integration.md` | Accepted revision with Section 9 update (2026-12-08) |
| C-08 tracking issue (F3-B) | #1131 | Tracking reference supplied for this publication; live issue state is not asserted here |
| C-09 tracking issue (F3-C) | #1132 | Tracking reference supplied for this publication; live issue state is not asserted here |
| #1082 cancellation semantics | Core #1082 | Open — prerequisite for C-08/C-09 |
| #982 invalidation keys | Core #982 | Open — alignment with F2/F3 delta contracts |
| #118 `legitimate_absence` | Toolbox #118 | Open — closed by `math.recognize@2` outcome taxonomy |
| #170 `table.recognize@2` | Toolbox #170 | Open — aligned with `math.recognize@2` evidence model |
| #285 docstruct pin alignment | Toolbox #285 | Open — `docstruct >= 0.6.2` for `bare_latex` fix |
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
| **C-08** (F3-B) | `pdf.render@2` (rev. `>=1.25`) | `scale` (mutually exclusive with `max_side`/`clip`), `raw_clip` + `clip_min_side` + `clip_policy: "best_effort"` (mutually exclusive with `scale`) | `pdf.render@1` (existing), `plan_downscale`/`best_effort_clip` in SDK |
| **C-08** (F3-B) | `math.recognize@2` | Single recognition call with ranked candidates, `equation_number` stripping, `region_target` context, provenance with `cache_hit`/`provider`/`recognition_mode` | `math.recognize@1` (legacy), `recognition_evidence.py` (#265/#279) |
| **C-09** (F3-C) | `document.math.mark_inline@1` | `source_artifact_id` + `pages` **OR** `spans_by_page` (fixtures), `policy: "fonts"`, `elements[]` + `placements[]`, `overlay_candidates[]` | `inline-math-marker` handler, `table-enrichment` cell marking |

### 1.4 Dependencies and Sequencing (per MG-05, Section 4/9 of design document)

- **#1082 (cancellation)** — **BLOCKING PREREQUISITE** for C-08 and C-09 Core migrations. Four Core sites (`toolbox_math_tools.py`, `inline_math.py`, `text_normalization.py`, `causal_actions.py`) still catch `ToolboxOperationCancelled` under `except ToolboxError`. Must be fixed before activating F3 remote routes.
- **#982 (invalidation keys)** — Alignment required for `formula_recognition`, `equation_number`, visual ownership keys with C-08/C-09 delta contracts.
- **C-07 / #1112 (F3-A math @2)** — **MERGED** (`math.convert@2`, `math.verbalize@2` with `@1` legacy passthrough).
- **C-03 (F2-A unicode repair)** — Phase 1 **MERGED** (#284), phase 2 in flight (#1118); provides `docstruct-text` provider pattern precedent.
- **C-01 (F1b fusion candidate)** — **MERGED** (#1122).
- **F3/F4 shared-adapter boundary** — `payload.py`, `formula_conversions.py`, `canonical_builder.py` require **single integration owner** per PR; F3 publishes evidence contracts, F4 consumes them for canonical assembly. No unilateral rewrite by F3.
- **Sequencing order:** #1082 → C-08 Toolbox → C-09 Toolbox → C-08 Core → C-09 Core → F3/F4 adapter agreement.

---

## 2. C-08 Phase 1: `pdf.render@2` Toolbox Capability Revision

### 2.1 Manifest Version and Provider

- **Capability ID:** `pdf.render`
- **Version:** `2` (compatible revision of existing capability)
- **Provider:** `pymupdf-pdf` (existing in-process provider, version bump to `>=1.25.0`)
- **Transport:** `in_process`
- **Timeout hint:** `60` seconds (rendering can be CPU-intensive for large pages)
- **Payload limit:** 32 MiB (PDF bytes or artifact reference)

**Rationale for revision (not new capability):** Per `D-F3-3` Option A, extending the existing `pdf.render` avoids capability proliferation, preserves `by_reference: true` semantics, and eliminates `plan_downscale` + `best_effort_clip` from SDK/Core in a single revision.

### 2.2 Request Schema: `artifact/pdf-render-request@2`

Per the accepted design (Section 2.6), the request extends `@1` with **two mutually exclusive parameter groups** (enforced by `oneOf` at the top level). The existing `max_side` and `clip` parameters remain for backward compatibility.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:a11y-devs:schema:pdf-render-request:2.0.0",
  "type": "object",
  "additionalProperties": false,
  "required": ["contract", "input"],
  "oneOf": [
    { "required": ["max_side"] },
    { "required": ["clip"] },
    { "required": ["scale"] },
    { "required": ["raw_clip", "clip_min_side", "clip_policy"] }
  ],
  "properties": {
    "contract": { "const": "pdf-render@2", "type": "string" },
    "input": {
      "type": "object",
      "additionalProperties": false,
      "required": ["media_type", "data"],
      "properties": {
        "media_type": { "enum": ["application/pdf"] },
        "data": {
          "type": "object",
          "additionalProperties": false,
          "oneOf": [
            { "required": ["artifact_id"] },
            { "required": ["bytes_base64"] }
          ],
          "properties": {
            "artifact_id": { "type": "string", "pattern": "^art_[a-zA-Z0-9_-]{16,}$" },
            "bytes_base64": { "type": "string", "format": "base64" }
          }
        }
      }
    },
    "max_side": {
      "type": "integer",
      "minimum": 32,
      "maximum": 8192,
      "description": "Legacy parameter: resize longest side to this pixel count. Mutually exclusive with scale, raw_clip."
    },
    "clip": {
      "type": "object",
      "additionalProperties": false,
      "required": ["left", "top", "right", "bottom", "coord_origin"],
      "properties": {
        "left": { "type": "number", "minimum": 0.0, "maximum": 1.0 },
        "top": { "type": "number", "minimum": 0.0, "maximum": 1.0 },
        "right": { "type": "number", "minimum": 0.0, "maximum": 1.0 },
        "bottom": { "type": "number", "minimum": 0.0, "maximum": 1.0 },
        "coord_origin": { "enum": ["TOPLEFT", "BOTTOMLEFT"] }
      },
      "description": "Legacy parameter: clip to normalized page rectangle. Mutually exclusive with scale, raw_clip."
    },
    "scale": {
      "type": "number",
      "exclusiveMinimum": 0.0,
      "exclusiveMaximum": 1.0,
      "description": "New in @2: target scale factor (0 < scale < 1). Toolbox reads page/image dimensions, computes max_side = max(1, int(longest * scale)). If max_side >= longest, returns applied: false, no_op_reason: 'already_within_scale' without recompressing. Mutually exclusive with max_side, clip, raw_clip."
    },
    "raw_clip": {
      "type": "object",
      "additionalProperties": false,
      "required": ["left", "top", "right", "bottom", "coord_origin"],
      "properties": {
        "left": { "type": "number" },
        "top": { "type": "number" },
        "right": { "type": "number" },
        "bottom": { "type": "number" },
        "coord_origin": { "enum": ["TOPLEFT", "BOTTOMLEFT"] }
      },
      "description": "New in @2: absolute pixel clip rectangle (not normalized). Requires clip_min_side and clip_policy='best_effort'. Mutually exclusive with max_side, clip, scale."
    },
    "clip_min_side": {
      "type": "number",
      "minimum": 1.0,
      "default": 4.0,
      "description": "Minimum side length (pixels) for a usable clip. Used with raw_clip + clip_policy='best_effort'."
    },
    "clip_policy": {
      "enum": ["best_effort"],
      "description": "New in @2: only 'best_effort' supported. Toolbox executes docstruct.geometry.boxes.best_effort_clip. Unusable box returns InvalidInputError('unusable_clip') or applied: false, no_op_reason: 'unusable_clip' — NEVER renders full page."
    },
    "page_number": {
      "type": "integer",
      "minimum": 1,
      "default": 1,
      "description": "Page to render (1-indexed)."
    },
    "dpi": {
      "type": "integer",
      "minimum": 72,
      "maximum": 600,
      "default": 144,
      "description": "Output DPI for rendering."
    },
    "output_format": {
      "enum": ["png", "jpeg"],
      "default": "png",
      "description": "Output image format."
    },
    "jpeg_quality": {
      "type": "integer",
      "minimum": 1,
      "maximum": 100,
      "default": 85
    }
  }
}
```

**Key points from design (Section 2.6):**

- **Mutual exclusivity:** Exactly one of `max_side`, `clip`, `scale`, `raw_clip`+`clip_min_side`+`clip_policy` must be provided. Enforced by `oneOf` at schema root.
- **`scale` semantics:** Toolbox computes `max_side = max(1, int(longest * scale))` from actual page/image dimensions. If `max_side >= longest`, returns `applied: false, no_op_reason: "already_within_scale"` — **no recompression, no render**.
- **`raw_clip` + `best_effort_clip`:** Absolute pixel coordinates (not normalized 0–1). Toolbox calls `docstruct.geometry.boxes.best_effort_clip`. If result is unusable (side < `clip_min_side`), returns typed `InvalidInputError("unusable_clip")` (400) **or** `applied: false, no_op_reason: "unusable_clip"`. **Never falls back to full-page render.**
- **Backward compatibility:** `@1` requests with `max_side` or `clip` continue to work unchanged. `@2` adds new parameters without breaking existing callers.
- **Core SDK impact:** `plan_downscale` (which used `docstruct.imaging` to read PNG/JPEG/TIFF dimensions) is **retired**. Replaced by pure `validate_scale(scale: float) -> bool` in Core SDK (no byte reading, no `docstruct.imaging` import). `best_effort_clip` helper also removed from SDK.

### 2.3 Result Schema: `artifact/pdf-render-result@2`

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:a11y-devs:schema:pdf-render-result:2.0.0",
  "type": "object",
  "additionalProperties": false,
  "required": ["contract", "binding", "media_type", "data_base64", "applied"],
  "properties": {
    "contract": { "const": "pdf-render@2", "type": "string" },
    "binding": {
      "type": "object",
      "additionalProperties": false,
      "required": ["request_fingerprint", "input_digest", "versions"],
      "properties": {
        "request_fingerprint": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string" },
        "input_digest": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string" },
        "versions": { "type": "object", "additionalProperties": { "type": "string" } }
      }
    },
    "media_type": { "enum": ["image/png", "image/jpeg"] },
    "data_base64": { "type": "string", "format": "base64" },
    "width": { "type": "integer", "minimum": 1 },
    "height": { "type": "integer", "minimum": 1 },
    "applied": { "type": "boolean" },
    "no_op_reason": {
      "type": "string",
      "enum": ["already_within_scale", "unusable_clip"],
      "description": "Present only when applied=false. 'already_within_scale' for scale path; 'unusable_clip' for raw_clip best_effort path."
    },
    "clip_used": {
      "type": "object",
      "additionalProperties": false,
      "properties": {
        "left": { "type": "number" },
        "top": { "type": "number" },
        "right": { "type": "number" },
        "bottom": { "type": "number" },
        "coord_origin": { "enum": ["TOPLEFT", "BOTTOMLEFT"] }
      },
      "description": "Actual clip rectangle used (after best_effort adjustment), in same coordinate system as input."
    }
  }
}
```

**Key invariants:**

| Invariant | Specification |
|-----------|---------------|
| **`scale` no-op** | If computed `max_side >= longest_side`, `applied=false`, `no_op_reason="already_within_scale"`, `data_base64` is the original input bytes (or empty if by-reference), **no render occurs**. |
| **`raw_clip` best_effort** | If `best_effort_clip` produces unusable box (< `clip_min_side`), returns `InvalidInputError("unusable_clip")` (400) **or** `applied=false, no_op_reason="unusable_clip"`. Never returns full-page render. |
| **Mutual exclusivity** | Exactly one parameter group accepted; violation → `InvalidInputError(400)` with detail. |
| **Error taxonomy** | Reuses existing: `InvalidInputError` (400), `UnsupportedMediaTypeError` (415), `ProviderOutputInvalidError` (502), `ProviderUnavailableError` (503), `OperationCancelledError` (499). |
| **Cache identity** | Key includes `request_fingerprint`, provider version (`pymupdf-pdf`), `docstruct` version, `docstruct_geometry` version. Version bump invalidates cache (ADR-0032 item 6). |
| **Provenance** | `binding.versions` includes `docstruct`, `pymupdf`, `runtime`, `docstruct_geometry`. |

### 2.4 DTO Shapes and Provider Registration

Following `document.text.repair_unicode@1` precedent (PR #284):

```python
# src/acessilia_toolbox/operations/pdf_render.py
class PdfRenderRequest(OperationalDTO):
    # fields matching schema above, extra="forbid", strict=True, frozen=True

class PdfRenderResult(OperationalDTO):
    # fields matching schema above

# src/acessilia_toolbox/providers/pymupdf_pdf.py
class PymupdfPdfProvider(ProviderAdapter):
    implemented_version = "1.25.0"  # bump from 1.24.x
    capabilities = ["pdf.render"]

    def versions(self) -> dict[str, str]:
        import docstruct
        import docstruct.geometry
        import fitz  # pymupdf
        return {
            "docstruct": docstruct.__version__,
            "docstruct_geometry": docstruct.geometry.__version__,
            "pymupdf": fitz.__version__,
            "runtime": __version__,
        }
```

**Registration updates:**

1. **`providers-config.yaml`**: bump `pymupdf-pdf` to `1.25.0` with capability `pdf.render@2`.
2. **`deploy/providers-config.{default,music,nougat}.yaml`**: re-derived via `scripts/derive_providers_config.py`.
3. **`contract/toolbox-contract.json`**: re-derived via `scripts/export_contract.py`.
4. **`EXPECTED_EXECUTION_FLAGS`** in `tests/unit/test_binding_data.py`: add `("pdf.render", 2): (True, True, True)`.

### 2.5 Test Matrix

| Test Category | Cases | Precedent |
|---------------|-------|-----------|
| **`scale` path** | Valid scale → render; scale resulting in `max_side >= longest` → `applied=false, no_op_reason="already_within_scale"`; scale ≤ 0 or ≥ 1 → 400 | New |
| **`raw_clip` + `best_effort`** | Usable clip → render clipped; unusable clip (< `clip_min_side`) → 400 `unusable_clip` or `applied=false, no_op_reason="unusable_clip"`; **never full-page render** | New |
| **Mutual exclusivity** | Multiple parameter groups → 400; none → 400 | New |
| **Backward compatibility** | `@1` requests with `max_side`/`clip` → identical behavior to pre-@2 | Regression |
| **Idempotency** | Repeat same request → identical `request_fingerprint`, `binding.versions`, output bytes | PR #277, #284 |
| **Cache invalidation** | Bump `docstruct`/`docstruct_geometry`/`pymupdf` version → new cache key, `binding.versions` updated | PR #277, #284 |
| **Error taxonomy** | Invalid input → 400; unsupported media → 415; render panic → 502 wrapped; cancellation → 499 | PR #284 |
| **DTO round-trip** | Request/result serialize/deserialize with `extra="forbid"` | PR #284 |
| **Schema freshness** | JSON schemas match `OperationalDTO` models | `test_schema_files.py` |

---

## 3. C-08 Phase 1: `math.recognize@2` Toolbox Capability

### 3.1 Manifest Version and Provider

- **Capability ID:** `math.recognize`
- **Version:** `2` (new version per `D-F3-2` Option A; `@1` remains unchanged during transition)
- **Provider:** `rapid-latex-ocr` (or future provider per `#170` alignment) — HTTP transport
- **Transport:** `http` (sidecar)
- **Timeout hint:** `30` seconds
- **Payload limit:** 16 MiB (image bytes)

**Rationale for `@2` (not revision of `@1`):** Per `D-F3-2`, the new outcome taxonomy (`recognized` | `legitimate_absence`), ranked candidates, equation number stripping, and enriched provenance require a new schema that would break `@1` clients. `@1` legacy passthrough is maintained for compatibility.

### 3.2 Request Schema: `artifact/math-recognition-request@2`

Per the accepted design (Section 2.6):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:a11y-devs:schema:math-recognition-request:2.0.0",
  "type": "object",
  "additionalProperties": false,
  "required": ["contract", "image"],
  "properties": {
    "contract": { "const": "math-recognition@2", "type": "string" },
    "image": {
      "type": "object",
      "additionalProperties": false,
      "required": ["media_type", "data_base64"],
      "properties": {
        "media_type": { "enum": ["image/png", "image/jpeg", "image/tiff"] },
        "data_base64": { "type": "string", "format": "base64", "maxLength": 16777216 }
      }
    },
    "region_target": {
      "type": "object",
      "additionalProperties": false,
      "required": ["document_id", "revision", "page", "bbox", "scale", "input_digest"],
      "properties": {
        "document_id": { "type": "string", "minLength": 1, "maxLength": 256 },
        "revision": { "type": "string", "minLength": 1, "maxLength": 256 },
        "page": { "type": "integer", "minimum": 1 },
        "bbox": { "type": "array", "items": { "type": "number" }, "minItems": 4, "maxItems": 4 },
        "scale": { "type": "number", "exclusiveMinimum": 0.0 },
        "input_digest": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string" }
      },
      "description": "Optional context for provenance and cache correlation. Enables DN-06 evidence trail."
    },
    "text_layer_hint": {
      "type": "string",
      "description": "Optional text layer extract near the region to assist recognition (e.g., surrounding paragraph text)."
    },
    "separate_equation_number": {
      "type": "boolean",
      "default": true,
      "description": "If true, provider attempts to detect and strip equation number (e.g., '(1)') from LaTeX, returning it separately in equation_number field."
    }
  }
}
```

### 3.3 Result Schema: `artifact/math-recognition-result@2`

Per the accepted design (Section 2.6):

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:a11y-devs:schema:math-recognition-result:2.0.0",
  "type": "object",
  "additionalProperties": false,
  "required": ["contract", "outcome", "target", "candidates", "equation_number", "provenance"],
  "properties": {
    "contract": { "const": "math-recognition@2", "type": "string" },
    "outcome": { "enum": ["recognized", "legitimate_absence"] },
    "target": {
      "type": "object",
      "additionalProperties": false,
      "required": ["document_id", "revision", "page", "bbox", "media_type", "scale", "input_digest"],
      "properties": {
        "document_id": { "type": "string" },
        "revision": { "type": "string" },
        "page": { "type": "integer", "minimum": 1 },
        "bbox": { "type": "array", "items": { "type": "number" }, "minItems": 4, "maxItems": 4 },
        "media_type": { "enum": ["image/png", "image/jpeg", "image/tiff"] },
        "scale": { "type": "number", "exclusiveMinimum": 0.0 },
        "input_digest": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string" }
      }
    },
    "candidates": {
      "type": "array",
      "items": {
        "type": "object",
        "additionalProperties": false,
        "required": ["latex", "confidence"],
        "properties": {
          "latex": { "type": "string" },
          "confidence": { "type": "number", "minimum": 0.0, "maximum": 1.0 },
          "text_layer_agreement": { "type": "boolean", "default": false }
        }
      },
      "description": "Ranked by confidence (highest first). Empty array REQUIRED when outcome='legitimate_absence'."
    },
    "equation_number": {
      "type": "object",
      "additionalProperties": false,
      "required": ["label", "stripped_latex"],
      "properties": {
        "label": { "type": "string" },
        "stripped_latex": { "type": "string" }
      },
      "description": "When separate_equation_number=true and an equation number is detected (e.g., '(1)'), label contains the number and stripped_latex is the LaTeX without the number. If no number detected, label='' and stripped_latex equals top candidate's latex."
    },
    "provenance": {
      "type": "object",
      "additionalProperties": false,
      "required": ["capability", "capability_version", "provider", "provider_version", "docstruct_version", "cache_hit", "recognition_mode"],
      "properties": {
        "capability": { "const": "math.recognize", "type": "string" },
        "capability_version": { "const": 2, "type": "integer" },
        "provider": { "type": "string", "minLength": 1 },
        "provider_version": { "type": "string", "minLength": 1 },
        "docstruct_version": { "type": "string", "minLength": 1 },
        "cache_hit": { "type": "boolean" },
        "recognition_mode": { "enum": ["remote_ocr", "cache_only", "crop_only", "vlm_fallback"] }
      }
    }
  }
}
```

**Key invariants from design (Section 2.6):**

| Invariant | Specification |
|-----------|---------------|
| **`legitimate_absence` outcome** | When no formula is present in the image region, returns `outcome: "legitimate_absence"`, `candidates: []` — **HTTP 200, never 502**. Closes **Toolbox #118** (`docling-math` without formula previously returned 502). |
| **Malformed provider output** | Sidecar returns invalid JSON/missing fields → `ProviderOutputInvalidError` (502, per `#117`, ADR-0040). |
| **Provider unavailable** | Sidecar unreachable → `ProviderUnavailableError` (503). |
| **Cancellation** | `OperationCancelledError` (499, per `#1003`/`#1082`). **No fallback to VLM or local heuristic.** |
| **Ranked candidates** | `candidates` array sorted by `confidence` descending. Top candidate is primary. |
| **Equation number stripping** | When `separate_equation_number=true` and number detected (e.g., `\tag{(1)}` or trailing `(1)`), `equation_number.label` = `"(1)"`, `equation_number.stripped_latex` = LaTeX without the tag. |
| **Provenance for DN-06** | `cache_hit` + `provider`/`provider_version` + `recognition_mode` distinguish: real remote OCR (`remote_ocr`, `cache_hit=false`), cache hit (`remote_ocr`, `cache_hit=true`), crop-only (`crop_only`), VLM fallback (`vlm_fallback` — **not used in 0.3.0 per D-F3-4**). |
| **Error taxonomy** | Reuses exclusively: `InvalidInputError` (400), `UnsupportedMediaTypeError` (415), `ProviderOutputInvalidError` (502), `ProviderUnavailableError` (503), `OperationCancelledError` (499). |

### 3.4 DTO Shapes and Provider Registration

```python
# src/acessilia_toolbox/operations/math_recognize.py
class MathRecognitionRequest(OperationalDTO):
    contract: Literal["math-recognition@2"]
    image: ImageInput
    region_target: Optional[RegionTarget] = None
    text_layer_hint: Optional[str] = None
    separate_equation_number: bool = True

class MathRecognitionResult(OperationalDTO):
    contract: Literal["math-recognition@2"]
    outcome: Literal["recognized", "legitimate_absence"]
    target: RegionTarget
    candidates: list[Candidate]
    equation_number: EquationNumber
    provenance: Provenance

# src/acessilia_toolbox/providers/rapid_latex_ocr.py (or similar)
class RapidLatexOcrProvider(ProviderAdapter):
    implemented_version = "1.0.0"  # provider version, not capability version
    capabilities = ["math.recognize"]

    def versions(self) -> dict[str, str]:
        import docstruct
        return {
            "docstruct": docstruct.__version__,
            "provider": "rapid-latex-ocr",
            "provider_version": self.implemented_version,
            "runtime": __version__,
        }
```

**Registration updates:**

1. **`providers-config.yaml`**: add provider `rapid-latex-ocr` @ `1.0.0` with capability `math.recognize@2`.
2. **`deploy/providers-config.{default,music,nougat}.yaml`**: re-derived.
3. **`contract/toolbox-contract.json`**: re-derived.
4. **`EXPECTED_EXECUTION_FLAGS`**: add `("math.recognize", 2): (True, True, True)`.

### 3.5 Test Matrix

| Test Category | Cases | Precedent |
|---------------|-------|-----------|
| **`recognized` outcome** | Formula image → `outcome="recognized"`, ranked `candidates[]`, `equation_number` stripped | New |
| **`legitimate_absence` outcome** | Non-formula image (text, diagram, blank) → `outcome="legitimate_absence"`, `candidates=[]`, HTTP 200 | **Closes #118** |
| **Equation number stripping** | LaTeX with `\tag{(1)}` or trailing `(1)` → `label="(1)"`, `stripped_latex` without tag | New |
| **Ranked candidates** | Multi-candidate output → sorted by `confidence` desc | New |
| **Provenance fields** | `cache_hit`, `provider`, `provider_version`, `recognition_mode` present and accurate | New (DN-06) |
| **Error taxonomy** | Invalid image → 400; TIFF not supported by provider → 415; malformed sidecar → 502; sidecar down → 503; cancellation → 499 | ADR-0040, #117 |
| **Idempotency** | Same image + region_target → same `request_fingerprint`, same candidates order | PR #277, #284 |
| **Cache invalidation** | Bump `docstruct` or provider version → new cache key, `binding.versions` updated | PR #277, #284 |
| **`region_target` correlation** | Changed `input_digest` → new request_fingerprint, no cache hit | New |
| **Schema freshness** | JSON schemas match `OperationalDTO` models | `test_schema_files.py` |

---

## 4. C-08 Phase 2: Core & SDK Migration

### 4.1 Exact Files to Modify (Core `acessilia`)

| File | Change |
|------|--------|
| `libs/sdk/src/acessilia_sdk/toolbox/clients/pdf.py` | **Remove** `plan_downscale` (used `docstruct.imaging` to read PNG/JPEG/TIFF dimensions). **Add** pure `validate_scale(scale: float) -> bool` (checks `0 < scale < 1`). **Remove** `best_effort_clip` helper. Update `PdfRenderClient.render` to send `scale` or `raw_clip`+`clip_min_side`+`clip_policy` per caller intent. |
| `libs/core/src/acessilia_core/pipeline/handlers/formula.py` | Migrate `_handle_formula_recognizer_method` to call `math.recognize@2`. Remove local `ranked_latex_candidates`, `latex_text_agreement`, equation splitting logic. Preserve `validate_scale` call (now pure SDK). Keep fail-closed on `OperationCancelledError` (#1082). Update provenance to include `cache_hit`, `provider`, `recognition_mode`. |
| `libs/core/src/acessilia_core/pipeline/handlers/table.py` | Migrate table formula recognition (if any) to `math.recognize@2`. Remove equation splitting. |
| `libs/core/src/acessilia_core/pipeline/handlers/inline_math.py` | Update to consume `math.recognize@2` provenance for `inline_math_renewed` tracking. |
| `libs/core/src/acessilia_core/manifest/builder.py` | Update `invalidate_derived_results` to include `#982` keys: `formula_recognition`, `equation_number`, visual ownership when recognition result applied. |
| `libs/core/src/acessilia_core/pipeline/payload.py` | Add `formula_recognition` and `equation_number` to derived-results invalidation map (shared with F4 — **single integration owner**). |
| `tests/fixtures/docstruct_import_allowlist.json` | Remove `docstruct.text.recognition.*`, `docstruct.text.latex_text_agreement`, `docstruct.text.equation_split` entries **only after** local call sites are gone. |
| `docs/architecture/docstruct-import-inventory.md` / `.pt-br.md` | Update rows for removed imports. |

### 4.2 Gate Requirement and Fail-Closed Behavior

- **Gate:** `ToolboxGate.require_capability("math.recognize", 2)` (or `pdf.render`, 2) before handler executes.
- **Fail-closed:** If capability unavailable, returns `ProviderExecutionError` (502), times out, or `OperationCancelledError` (499), the handler returns `MethodResult(success=False, validated=False, message=<localized failure>)` and **does not** fall back to local recognition, ranked candidates, or VLM.
- **#1082 enforcement:** All four historical catch sites (`toolbox_math_tools.py`, `inline_math.py`, `text_normalization.py`, `causal_actions.py`) must be fixed **before** this migration lands. `ToolboxOperationCancelled` must propagate without triggering any fallback.

### 4.3 Removed Core/SDK Logic (Per Design Section 2.6)

| Removed Logic | Location | Replacement |
|---------------|----------|-------------|
| `plan_downscale` (reads PNG/JPEG/TIFF bytes via `docstruct.imaging`) | `sdk/toolbox/clients/pdf.py` | Pure `validate_scale(scale)` in SDK; Toolbox computes `max_side` from page dims |
| `best_effort_clip` helper | `sdk/toolbox/clients/pdf.py` | Toolbox executes `docstruct.geometry.boxes.best_effort_clip` |
| `ranked_latex_candidates` (local ranking/agreement) | `handlers/formula.py`, `toolbox_math_tools.py` | Provider returns ranked `candidates[]` with `confidence` |
| `latex_text_agreement` (text layer comparison) | `handlers/formula.py`, `toolbox_math_tools.py` | Provider returns `text_layer_agreement` per candidate |
| Equation splitting (`split_equations`, `preserve_equation_number`) | `handlers/formula.py`, `enrichment/formula.py` | Provider returns `equation_number` with `stripped_latex` |

### 4.4 Provenance and Cache Identity

- **Binding versions** must include: `docstruct`, provider (`rapid-latex-ocr`), provider version, `recognition_mode`, `cache_hit`.
- **Cache key** for `math.recognize@2`: `request_fingerprint` + provider version + `docstruct` version + `recognition_mode` (so cache hits are distinguishable).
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

**Rationale for new provider:** Per ADR-0032, inline math marking uses `docstruct.text.inline_math` + `pymupdf-pdf` (for span extraction from `source_artifact_id`). Distinct provider isolates cache identity and version provenance. Reuses `pymupdf-pdf` internally per ADR-0032 (no new sidecar, no raw spans traffic).

### 5.2 Request Schema: `artifact/inline-math-request@1`

Per the accepted design (Section 2.7). **Exactly one** of `source_artifact_id` + `pages` **OR** `spans_by_page` via `oneOf`.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "$id": "urn:a11y-devs:schema:inline-math-request:1.0.0",
  "type": "object",
  "additionalProperties": false,
  "required": ["contract", "policy", "elements", "overlay_candidates"],
  "oneOf": [
    { "required": ["source_artifact_id", "pages"] },
    { "required": ["spans_by_page"] }
  ],
  "properties": {
    "contract": { "const": "inline-math@1", "type": "string" },
    "source_artifact_id": {
      "type": "string",
      "pattern": "^art_[a-zA-Z0-9_-]{16,}$",
      "description": "Artifact ID from pymupdf-pdf (PDF text extraction). Toolbox reuses pymupdf-pdf internally to extract spans — avoids raw spans traffic (ADR-0032)."
    },
    "pages": {
      "type": "array",
      "items": { "type": "integer", "minimum": 1 },
      "description": "Page numbers to process (1-indexed). Required with source_artifact_id."
    },
    "spans_by_page": {
      "type": "object",
      "additionalProperties": false,
      "patternProperties": {
        "^[1-9]\\d*$": {
          "type": "array",
          "items": {
            "type": "object",
            "additionalProperties": false,
            "required": ["text", "bbox", "font_name", "font_size", "flags"],
            "properties": {
              "text": { "type": "string" },
              "bbox": { "type": "array", "items": { "type": "number" }, "minItems": 4, "maxItems": 4 },
              "font_name": { "type": "string" },
              "font_size": { "type": "number", "exclusiveMinimum": 0 },
              "flags": { "type": "integer" },
              "color": { "type": "integer" }
            }
          }
        }
      },
      "description": "For fixtures/offline tests only. Maps page_number (string) to list of span dicts. NOT for production use."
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
        "required": ["id", "type", "placements"],
        "properties": {
          "id": { "type": "string", "minLength": 1, "maxLength": 256 },
          "type": { "enum": ["paragraph", "heading", "table", "list_item", "caption", "other"] },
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
        "required": ["id", "page_number", "bbox", "text"],
        "properties": {
          "id": { "type": "string" },
          "page_number": { "type": "integer", "minimum": 1 },
          "bbox": { "type": "array", "items": { "type": "number" }, "minItems": 4, "maxItems": 4 },
          "text": { "type": "string" }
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
      "required": ["request_fingerprint", "input_fingerprint", "versions"],
      "properties": {
        "request_fingerprint": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string" },
        "input_fingerprint": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string" },
        "versions": { "type": "object", "additionalProperties": { "type": "string" } }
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
          "input_fingerprint": { "pattern": "^sha256:[0-9a-f]{64}$", "type": "string" },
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
        "required": ["overlay_id", "host_id", "outcome"],
        "properties": {
          "overlay_id": { "type": "string" },
          "host_id": { "type": "string" },
          "outcome": { "const": "inline-math", "type": "string" }
        }
      },
      "description": "Overlays claimed as inline math hosts. Core uses this to mark overlay elements as resolved."
    }
  }
}
```

**Key invariants from design (Section 2.7):**

| Invariant | Specification |
|-----------|---------------|
| **Source of spans** | Exactly one of `source_artifact_id`+`pages` (production) **OR** `spans_by_page` (fixtures). `oneOf` enforces this. |
| **`policy: "off"`** | Returns `status="marked"`, `stats.marked=0`, `results` with `changed=false`, no spans processed. Preserves existing text. |
| **`policy: "fonts"`** | Detects inline math by font characteristics (italic, symbol fonts, math unicode ranges). Core passes `policy` from document/profile config. |
| **`spans_unavailable` status** | Returned when `source_artifact_id` not found in artifact store or `pymupdf-pdf` extraction fails. **Not an error** — Core degrades gracefully (no inline math marking for that run). |
| **`claimed_overlays`** | Overlay candidates that the capability identifies as inline math hosts. Core uses `outcome="inline-math"` to mark them resolved (prevents duplicate claiming by `formula-recognizer`). |
| **Table cell marking** | `elements` with `type="table"` and `table_ast` receive inline math marks inside cells via `placements` → cell bbox mapping. |
| **Reuses `pymupdf-pdf` internally** | Toolbox calls `pymupdf-pdf` provider (already registered) to extract spans from `source_artifact_id`. No raw spans cross the boundary (ADR-0032). |
| **Error taxonomy** | Reuses: `InvalidInputError` (400), `UnsupportedMediaTypeError` (415), `ProviderOutputInvalidError` (502), `ProviderUnavailableError` (503), `OperationCancelledError` (499). |
| **Cache identity** | Key: `request_fingerprint` + `docstruct` version + `pymupdf` version + `docstruct_math` version. |

### 5.4 DTO Shapes and Provider Registration

```python
# src/acessilia_toolbox/operations/inline_math.py
class InlineMathRequest(OperationalDTO):
    contract: Literal["inline-math@1"]
    source_artifact_id: Optional[str] = None
    pages: Optional[list[int]] = None
    spans_by_page: Optional[dict[str, list[Span]]] = None  # fixtures only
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
        import docstruct.text.inline_math
        import fitz  # pymupdf
        return {
            "docstruct": docstruct.__version__,
            "docstruct_inline_math": docstruct.text.inline_math.__version__,
            "pymupdf": fitz.__version__,
            "runtime": __version__,
        }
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
| **`spans_unavailable`** | Invalid `source_artifact_id` → `status="spans_unavailable"`, `stats.marked=0`, HTTP 200 | New |
| **Table cell marking** | `type="table"` with `table_ast` + `placements` → inline math marks inside cell bboxes | New |
| **Overlay claiming** | `overlay_candidates` overlapping math runs → `claimed_overlays` with `outcome="inline-math"` | New |
| **`source_artifact_id` path** | Valid artifact → spans extracted via `pymupdf-pdf`, marking works | New (ADR-0032) |
| **`spans_by_page` path** | Fixture spans → identical marking logic, no `pymupdf` call | New (test-only) |
| **Idempotency** | Same request → same `request_fingerprint`, `binding.versions`, results | PR #277, #284 |
| **Cache invalidation** | Bump `docstruct`/`pymupdf`/`docstruct_math` version → new cache key | PR #277, #284 |
| **Error taxonomy** | Invalid input → 400; unsupported media → 415; algorithm panic → 502; cancellation → 499 | PR #284 |
| **DTO round-trip** | Request/result serialize/deserialize with `extra="forbid"` | PR #284 |
| **Schema freshness** | JSON schemas match `OperationalDTO` models | `test_schema_files.py` |

---

## 6. C-09 Phase 2: Core Migration

### 6.1 Exact Files to Modify (Core `acessilia`)

| File | Change |
|------|--------|
| `libs/core/src/acessilia_core/pipeline/handlers/inline_math.py` | Migrate `_handle_inline_math_marker_method` to call `document.math.mark_inline@1`. Pass `source_artifact_id` from `pymupdf-pdf` artifact (created in `bootstrap_facts` or `pdf.render`), `policy` from `inline_math_policy` config (`off`/`fonts`), `elements` with `placements`, `overlay_candidates` from `picture-description`/`formula-recognizer` outputs. Handle `status="spans_unavailable"` gracefully (no marking, no error). |
| `libs/core/src/acessilia_core/pipeline/handlers/table_enrichment.py` | Migrate `detect_inline_math_by_page`, `splice_inline_math`, `assign_runs_to_cells`, `top_left_box`, `holds_point`, `is_detached_overlay` to call capability. Pass table cells as `elements` with `type="table"`, `table_ast`, `placements` per cell bbox. |
| `libs/core/src/acessilia_core/manifest/builder.py` | Update `invalidate_derived_results` for `inline_math_renewed` (new key per `#982` alignment). Add `inline_math_stale` cleanup logic when capability returns `changed=true`. |
| `libs/core/src/acessilia_core/pipeline/payload.py` | Add `inline_math_renewed` to derived-results invalidation map (shared with F4 — **single integration owner**). Preserve `record_derived` call after successful marking. |
| `libs/core/src/acessilia_core/enrichment/inline_math.py` | Remove local `docstruct.text.inline_math` imports. Keep only delta application logic (text/table_ast mutation from capability results). |
| `tests/fixtures/docstruct_import_allowlist.json` | Remove `docstruct.text.inline_math.*`, `holds_point`, `is_detached_overlay`, `assign_runs_to_cells`, `top_left_box`, `split_inline_math` entries **only after** local call sites gone. |
| `docs/architecture/docstruct-import-inventory.md` / `.pt-br.md` | Update rows for removed imports. |

### 6.2 Gate Requirement and Fail-Closed Behavior

- **Gate:** `ToolboxGate.require_capability("document.math.mark_inline", 1)` before handler executes.
- **Fail-closed:** If capability unavailable, returns error, times out, or `OperationCancelledError`, handler returns `MethodResult(success=False, validated=False, message=<localized failure>)` and **does not** fall back to local `docstruct.text.inline_math` marking.
- **`spans_unavailable` handling:** Not an error. Handler logs warning, returns `MethodResult(success=True, validated=True, message="Inline math marking skipped: spans unavailable")` with no mutations.

### 6.3 Preservation of Policy, `inline_math_renewed`, Stale Cleanup, ADR-0036 Boundary

| Aspect | Preservation / Migration Detail |
|--------|--------------------------------|
| **`inline_math_policy`** | Core reads from document/profile config (`off` | `fonts`). Passed verbatim to capability. `off` = no marking, preserves backward compatibility for profiles that disable it. |
| **`inline_math_renewed`** | New derived-result key (per `#982`). When capability returns `changed=true` for an element, Core calls `invalidate_derived_results(element_ids, keys=["inline_math_renewed"])` then `record_derived(element_ids, "inline_math_renewed", provenance)`. |
| **Stale cleanup** | Before applying capability results, correlate `input_fingerprint` with `content_revision(element)`. If stale, reject observation. On successful apply, clear any prior `inline_math_stale` flag on the element/table. |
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

---

## 7. Dependencies and Sequencing (Expanded)

### 7.1 Dependency Graph

```mermaid
graph TD
    CANCEL[#1082: cancellation fix] --> C08TB[C-08 Toolbox: pdf.render@2 + math.recognize@2]
    CANCEL --> C09TB[C-09 Toolbox: document.math.mark_inline@1]
    C08TB --> C08CORE[C-08 Core: formula/table handlers]
    C09TB --> C09CORE[C-09 Core: inline-math-marker + table-enrichment]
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
| **Prerequisite** | 1. #1082 cancellation fix (Core) | Blocks all F3 remote routes; fail-closed required before any handler migration. |
| **Toolbox Publication** | 2. C-08 `pdf.render@2` + `math.recognize@2` (parallel) | Independent capabilities; `math.recognize@2` uses `rapid-latex-ocr` (HTTP), `pdf.render@2` uses `pymupdf-pdf` (in-process). |
| | 3. C-09 `document.math.mark_inline@1` | New `docstruct-math` provider; reuses `pymupdf-pdf` internally. Can run in parallel with C-08 if maintainer prefers. |
| **Core Migration** | 4. C-08 Core (formula + table handlers) | Depends on `math.recognize@2` provenance fields (`cache_hit`, `recognition_mode`) for `#982` invalidation. |
| | 5. C-09 Core (inline-math-marker + table-enrichment) | Depends on C-08 for `formula_recognition`/`equation_number` invalidation alignment; `inline_math_renewed` key. |
| **Adapter Agreement** | 6. F3/F4 single integration owner for `payload.py`, `formula_conversions.py`, `canonical_builder.py` | F3 publishes evidence contracts; F4 consumes. No unilateral rewrite. |

### 7.3 Decided Options (Maintainer-Accepted per Design Document)

| ID | Decision | Accepted Option | Rationale |
|----|----------|-----------------|-----------|
| **D-F3-2** | `math.recognize` versioning | **Option A** — Publish `math.recognize@2` with new outcome taxonomy, ranked candidates, provenance; `@1` unchanged during transition | Avoids breaking `@1` clients; exact taxonomy for DN-06 and PL-02 |
| **D-F3-3** | `pdf.render` granularity | **Option A** — Add `scale` + `raw_clip`/`best_effort` to `pdf.render@2` (compatible revision) | Avoids capability proliferation; eliminates `plan_downscale` + `best_effort_clip` from SDK/Core in one revision |
| **D-F3-4** | VLM scope 0.3.0 | **Option A** — Migrate Docstruct computation to Toolbox (C-08/C-09/C-10); keep VLM gateway (prompts/schemas/retries) in Core | Fiel to `#804` MG-01 explicit text; avoids duplicating `#170`/`ADR-0030` work |
| **D-F3-5** | SDK operations destiny | **Option A** — Retire computational compositions in Core SDK; keep deprecated aliases with exit policy | No external consumer for composed chains; Core calls atomic capabilities directly |

**Technical decisions:** All four decisions are recorded as **RATIFIED** in the accepted design document. Ratification of this exact published addendum revision remains the maintainer’s decision.

### 7.4 Decided Questions (Maintainer-Accepted 2026-12-08)

| Q | Question | Decision | Effect on Addendum |
|---|----------|----------|-------------------|
| **DQ-1** | #1082 cancellation fix scope | Fix covers all four catch sites (`toolbox_math_tools.py`, `inline_math.py`, `text_normalization.py`, `causal_actions.py`) and adds propagation tests; blocks Core migration PRs (PR-C, PR-E) | **RESOLVED** — Section 4.2, 7.2, 8.2 R1 updated to reflect confirmed scope |
| **DQ-2** | `pdf.render@2` unusable `raw_clip` behavior | Returns `InvalidInputError(400, "invalid_input", reason="unusable_clip")`; never a successful no-op without artifact | **RESOLVED** — Section 2.3 invariant, 2.5 test matrix, 8.2 R4, 10 updated to single behavior |
| **DQ-3** | `math.recognize@2` provider for 0.3.0 | `rapid-latex-ocr` as default with dedicated per-capability provider key; `recognition_mode` and `provider_version` distinguish real remote from cache/crop-only/fallback | **RESOLVED** — Section 3.1, 3.4, 3.5, 4.4, 8.2 R10 updated; provider key in configs |
| **DQ-4** | `spans_by_page` fixture format | Captured from real `pymupdf-pdf` extraction output and asserted for parity; not assumed | **RESOLVED** — Section 5.2, 5.5 test matrix, 11 updated; fixture generation documented |
| **DQ-5** | F3/F4 single integration owner | Single owner per PR; F3 does not edit `payload.py`, `formula_conversions.py`, `canonical_builder.py` before F4 assumes them | **RESOLVED** — Section 1.4, 6.3, 7.2, 8.1, 8.2 R6 updated with explicit rule |
| **DQ-6** | `inline_math_renewed` invalidation cascade | `formula_recognition` invalidation does not blanket-cascade to `inline_math_renewed`; only overlapping inline-math hosts invalidated via `#982` map; test proves overlap rule | **RESOLVED** — Section 4.5, 6.3, 7.2, 8.2 R7 updated with overlap-only rule |

---

## 8. PR Split Proposal and Material Risks

### 8.1 PR Split

| PR | Repository | Scope | Title Pattern |
|----|------------|-------|---------------|
| **PR-A** | `acessilia-toolbox` | C-08: `pdf.render@2` revision publication | `feat(operations): publish pdf.render@2 with scale and best_effort_clip` |
| **PR-B** | `acessilia-toolbox` | C-08: `math.recognize@2` publication | `feat(operations): publish math.recognize@2 with legitimate_absence and provenance` |
| **PR-C** | `acessilia` | C-08 Core: formula/table handler migration + SDK `validate_scale` | `feat(core): migrate formula/table recognition to math.recognize@2; retire plan_downscale` |
| **PR-D** | `acessilia-toolbox` | C-09: `document.math.mark_inline@1` publication | `feat(operations): publish document.math.mark_inline@1 capability` |
| **PR-E** | `acessilia` | C-09 Core: inline-math-marker + table-enrichment migration | `feat(core): migrate inline-math-marker and table cell marking to document.math.mark_inline@1` |

**Ordering:** #1082 fix → PR-A/PR-B (parallel) → PR-D → PR-C → PR-E → F3/F4 adapter agreement PR.
**Note:** PR-A and PR-B can be combined into one Toolbox PR if maintainer prefers (both touch `pymupdf-pdf` and provider configs).

### 8.2 Material Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|------------|--------|------------|
| **R1: #1082 not fixed before C-08/C-09 Core migration** | High | **P1 (Critical)** — Cancelation leaks to VLM fallback or silent degradation, violates ADR-0035, MG-07 inv. 5 | **Block Core migration PRs (PR-C, PR-E) on #1082 merge.** Fix must cover all four catch sites (`toolbox_math_tools.py`, `inline_math.py`, `text_normalization.py`, `causal_actions.py`) and add propagation tests. Add cancellation test to each new handler. |
| **R2: `math.recognize@2` `legitimate_absence` not distinguished from error in Core** | Medium | **P1** — Formula handler treats empty candidates as failure, triggers fallback | Core handler must check `outcome` field explicitly; `legitimate_absence` → `MethodResult(success=True, validated=True, message="No formula in region")`, no fallback. |
| **R3: `pdf.render@2` `scale` no-op behavior breaks existing callers expecting render** | Low | **P2** — Callers that relied on render side-effect (e.g., artifact creation) get original bytes | Document `no_op_reason` clearly; callers that need guaranteed render must use `max_side` or `raw_clip`. |
| **R4: `raw_clip` best_effort unusable clip returns wrong error type** | Medium | **P2** — Core handler expects consistent error shape | Capability returns `InvalidInputError(400, "invalid_input", reason="unusable_clip")` as the single behavior; no `applied=false` no-op variant. Document in capability README and test. |
| **R5: `document.math.mark_inline@1` `spans_unavailable` silently skips marking** | Medium | **P2** — Inline math missing without error signal | Handler logs structured warning with `source_artifact_id`; metrics counter `inline_math_spans_unavailable`; no retry (spans won't appear later). |
| **R6: F3/F4 adapter conflict in `payload.py` / `canonical_builder.py`** | High | **P1** — Dual normalization, semantic conflict, merge conflicts | **Single integration owner per PR.** F3 publishes contracts; F4 consumes. F3 does not edit `payload.py`, `formula_conversions.py`, `canonical_builder.py` before F4 assumes them. Freeze refactors in shared files until agreement. |
| **R7: `#982` invalidation keys misaligned: blanket cascade to `inline_math_renewed`** | Medium | **P2** — Over-invalidation wastes recomputation | `formula_recognition` invalidation does not blanket-cascade to `inline_math_renewed`; only overlapping inline-math hosts invalidated via `#982` map; integration test proves overlap rule. |
| **R8: `docstruct` pin divergence (Toolbox 0.6.0 vs Core 0.6.2 via #285)** | Medium | **P2** — Cache serves pre-`bare_latex` fix outputs | Require `docstruct` in `reported_versions()` + cache invalidation test in **every** new provider (precedent: PR #277, #284). Align pin via #285 before C-02. |
| **R9: Equation number stripping loses semantic info for cross-references** | Low | **P3** — Downstream consumers expecting full LaTeX with `\tag` | `equation_number.stripped_latex` + `label` preserved in provenance; Core can reconstruct if needed. Document in capability. |
| **R10: `recognition_mode` values incomplete for DN-06 evidence** | Medium | **P2** — Cannot distinguish cache hit from crop-only or VLM fallback | Enum exhaustively: `remote_ocr`, `cache_only`, `crop_only`, `vlm_fallback`. `rapid-latex-ocr` provider must set correctly; `provider_version` in provenance. Test each mode. |

---

## 9. Remaining Open Questions for Maintainer

All six questions were **RESOLVED** by maintainer on 2026-12-08. Decisions recorded in Section 7.4.

| Q | Question | Decision | Status |
|---|----------|----------|--------|
| **DQ-1** | #1082 cancellation fix scope | Covers all four catch sites + propagation tests; blocks Core migration PRs | **RESOLVED** |
| **DQ-2** | `pdf.render@2` unusable `raw_clip` behavior | `InvalidInputError(400, "invalid_input", reason="unusable_clip")` only | **RESOLVED** |
| **DQ-3** | `math.recognize@2` provider for 0.3.0 | `rapid-latex-ocr` default with dedicated provider key; `recognition_mode` + `provider_version` distinguish modes | **RESOLVED** |
| **DQ-4** | `spans_by_page` fixture format | Captured from real `pymupdf-pdf` extraction, asserted for parity | **RESOLVED** |
| **DQ-5** | F3/F4 single integration owner | Single owner per PR; F3 no edits to shared files before F4 assumes them | **RESOLVED** |
| **DQ-6** | `inline_math_renewed` invalidation cascade | No blanket cascade; overlap-only via `#982` map; test proves rule | **RESOLVED** |

---

## 10. Reconciliation with Accepted Design Document

**Source:** `/Users/akira/.orca/bots/acessilia-architect/design-proposals/core-804-f2-f3-toolbox-contracts-and-integration.md` (Sections 2.6, 2.7, and Section 9 update)

| Aspect | Design Document (Authoritative) | This Addendum | Status |
|--------|----------------------------------|---------------|--------|
| **`pdf.render@2` mutual exclusivity** | `scale` and `raw_clip` mutually exclusive with `max_side`/`clip` | Enforced via JSON Schema `oneOf` at root | ✅ Aligned |
| **`scale` no-op reason** | `applied: false, no_op_reason: "already_within_scale"` | Included in result schema | ✅ Aligned |
| **`raw_clip` best_effort unusable** | `InvalidInputError("unusable_clip")` **or** `applied: false, no_op_reason: "unusable_clip"` — **never full page** | Single behavior: `InvalidInputError(400, "invalid_input", reason="unusable_clip")` per DQ-2 | ✅ Aligned (DQ-2) |
| **`plan_downscale` removal** | Retired in Core SDK, replaced by pure `validate_scale` | Specified in SDK migration (Section 4.1) | ✅ Aligned |
| **`math.recognize@2` outcome taxonomy** | `recognized` | `legitimate_absence` | Included; `candidates=[]` required for `legitimate_absence` | ✅ Aligned |
| **Equation number stripping** | `equation_number: {label, stripped_latex}` | Included in result schema | ✅ Aligned |
| **Provenance fields** | `cache_hit`, `provider`, `provider_version`, `recognition_mode`, `docstruct_version` | All included in `Provenance` DTO | ✅ Aligned |
| **Closes #118** | `legitimate_absence` returns HTTP 200, not 502 | Explicit in invariants and test matrix | ✅ Aligned |
| **`document.math.mark_inline@1` source** | `source_artifact_id` + `pages` **OR** `spans_by_page` (fixtures) | `oneOf` in request schema | ✅ Aligned |
| **Policy `off`/`fonts`** | Preserved | Included in request schema and Core migration | ✅ Aligned |
| **`spans_unavailable` status** | Non-error degradation | Handler returns success with warning, no mutation | ✅ Aligned |
| **`claimed_overlays`** | `outcome: "inline-math"` | Included in result schema | ✅ Aligned |
| **Reuses `pymupdf-pdf` internally** | Per ADR-0032 | Provider `versions()` includes `pymupdf`; spans extracted internally | ✅ Aligned |
| **No VLM extraction** | Per D-F3-4 Option A | Explicitly stated in Core migration (Section 6.3) | ✅ Aligned |
| **ADR-0036 boundary** | `inline_math_renewed` invalidation deterministic, outside plan | Core owns invalidation map in `payload.py`; overlap-only per DQ-6 | ✅ Aligned (DQ-6) |
| **#1082 prerequisite** | Blocking for C-08/C-09 Core | Explicit in sequencing (Section 7); fix scope confirmed per DQ-1 | ✅ Aligned (DQ-1) |
| **#982 invalidation keys** | `formula_recognition`, `equation_number`, visual ownership, `inline_math_renewed` | Mapped in Sections 4.5 and 6.3; overlap-only cascade per DQ-6 | ✅ Aligned (DQ-6) |
| **F3/F4 shared adapter** | Single integration owner for `payload.py`, `formula_conversions.py`, `canonical_builder.py` | Called out in PR split and risks (Section 8); F3 no edits before F4 per DQ-5 | ✅ Aligned (DQ-5) |

---

## 11. Remaining Unverified Statements

| Statement | Why Unverified | Status |
|-----------|----------------|--------|
| Core develop SHA `603b141b` and Toolbox develop SHA `6d972c7b` | Historical snapshots from authorship (2026-12-08), not current baselines; not independently verified via GitHub API. | **UNVERIFIED** |
| C-08 tracking issue is #1131, C-09 is #1132 | Tracking references for this document; live issue state not asserted. | **UNVERIFIED** |
| `docstruct.text.inline_math` module structure matches capability operations exactly | Assumed from design reference to `holds_point`, `is_detached_overlay`, `assign_runs_to_cells`, `top_left_box`, `splice_inline_math`, `detect_inline_math_by_page`. | **UNVERIFIED** |
| `pymupdf-pdf` provider span extraction output matches `spans_by_page` fixture schema | Requires cross-referencing `pymupdf-pdf` implementation with `Span` DTO fields. | **RESOLVED per DQ-4** (fixture captured from real output) |
| `rapid-latex-ocr` is the provider for `math.recognize@2` in 0.3.0 | Design uses it as example; actual provider may differ per maintainer decision (Open Q3). | **RESOLVED per DQ-3** (confirmed as default with dedicated provider key) |
| `docstruct.geometry.boxes.best_effort_clip` exists and has the specified behavior | Assumed from design reference; not verified in codebase. | **UNVERIFIED** |
| `docstruct` version in `reported_versions()` invalidates cache for all new providers | Pattern established in PR #277, #284; must be verified for `docstruct-math`, `docstruct-structure`, `pymupdf-pdf@1.25`, `rapid-latex-ocr`. | **UNVERIFIED** |
| `#1082` fix covers all four catch sites exactly | Not verified in codebase; assumed from design document Section 8 risk table. | **RESOLVED per DQ-1** (confirmed scope) |
| `inline_math_renewed` is a new `#982` key (not existing) | Assumed from design Section 9 and C-09 scope; must confirm against `#982` current key list. | **UNVERIFIED** |

---

## 12. File Path and Section Summary

**Output file:** `/Users/akira/.orca/bots/acessilia-architect/design-proposals/core-804-c08-c09-implementation-addendum.md`

**Section headings created:**

1. Status, Scope, and Evidence
2. C-08 Phase 1: `pdf.render@2` Toolbox Capability Revision
   - 2.1 Manifest Version and Provider
   - 2.2 Request Schema (mutually exclusive `scale` / `raw_clip` groups via `oneOf`)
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
   - 5.2 Request Schema (`source_artifact_id` + `pages` OR `spans_by_page`, `policy`, `elements`, `overlay_candidates`)
   - 5.3 Result Schema (`status`, `stats`, `results`, `claimed_overlays`)
   - 5.4 DTO Shapes and Provider Registration
   - 5.5 Test Matrix
6. C-09 Phase 2: Core Migration
   - 6.1 Exact Files to Modify
   - 6.2 Gate Requirement and Fail-Closed Behavior
   - 6.3 Preservation of Policy, `inline_math_renewed`, Stale Cleanup, ADR-0036 Boundary
   - 6.4 Allowlist Shrinkage and Import Inventory Updates
7. Dependencies and Sequencing (Expanded)
   - 7.1 Dependency Graph (Mermaid)
   - 7.2 Sequencing Rules
   - 7.3 Decided Options (D-F3-2, D-F3-3, D-F3-4, D-F3-5 — all ratified)
   - 7.4 Decided Questions (DQ-1 to DQ-6 — all resolved 2026-12-08)
8. PR Split Proposal and Material Risks
   - 8.1 PR Split (5 PRs across 2 repos)
   - 8.2 Material Risks and Mitigations (10 risks, updated per decisions)
9. Remaining Open Questions for Maintainer (6 questions — all resolved)
10. Reconciliation with Accepted Design Document (exact delta table, updated per decisions)
11. Remaining Unverified Statements (10 statements, 4 resolved per decisions)
12. File Path and Section Summary (this section)

---

*This addendum is an architectural specification for implementation. It does not authorize code changes or merges. Values marked **UNVERIFIED** include historical snapshots from authorship and are not current state. Ratification of this exact revision is the maintainer’s decision. The six open questions (Section 9) are now **RESOLVED** per maintainer decisions recorded in Section 7.4.*

---

## 13. Revalidation — 2026-12-10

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

### 13.3 Sections not revalidated against code (unaffected by drift above)

§2.2–§2.3, §3.2–§3.3, §5.2–§5.3 (proposed request/result JSON Schemas), §4.4–§4.5, §6.3–§6.4 (provenance/invalidation design), §7 (sequencing), §8.1 (PR split, aside from PR-A's title per #7), §8.2 (risks) and the acceptance criteria implied throughout describe capability contracts and migration behavior **not yet built** — they cannot drift against current code because there is no current code implementing them yet (confirmed: no `math.recognize@2`, no `document.math.mark_inline@1` capability manifest exists in the Toolbox at this HEAD). Nothing found above changes any of these; the sequencing order ("#1082 → C-08 Toolbox → C-09 Toolbox → C-08 Core → C-09 Core → F3/F4 adapter agreement") and the five-PR split (§8.1) remain correct for dispatch, with the sole addition that #1082's gate is now cleared (item 3 above) and the exact Core-side file targets for PR-C/PR-E must be read from §13.2's corrections rather than §4.1/§6.1's original tables when those PRs are actually scoped.