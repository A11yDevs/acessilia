# docstruct Algorithms — Fusion, Audit, Classification and Re-inference

This document explains how the deterministic algorithms behind the `docstruct`
library work and how the Acessilia agents invoke them. It is the companion to
[`libs/docstruct/README.md`](../libs/docstruct/README.md) (public API) and
[`pddl_pipeline.md`](pddl_pipeline.md) (PDDL orchestration).

> Also available in **Brazilian Portuguese**: [Portuguese version](docstruct_algorithms.pt-br.md)

## Scope

The `docstruct` library (`libs/docstruct/`) is a **pure** document-structure
processing core: no function touches the network, the filesystem, subprocesses,
settings, the logger, or dynamic i18n. It is the single source of truth for the
algorithms described here. The backend (`backend/`) provides the I/O, settings
and i18n bridges, and the Agno agents expose the algorithms as tools.

```
backend (Agno agents, PDDL, I/O, settings, i18n)
   │  depends on
   ▼
docstruct (pure algorithms)
```

---

## 1. Multi-provider fusion (Tree Differ)

### 1.1 Goal

Two structure-extraction providers (by default **Docling** and **MinerU**)
produce independent block lists for the same document. Each provider is good at
different things: Docling is strong on reading order and headings; MinerU is
strong on text quality and formula extraction. Fusion combines them into a
single, higher-quality block sequence.

### 1.2 Pipeline (`libs/core/src/acessilia_core/pipeline/fusion.py`)

`extract_fused()` orchestrates the two providers and asks the Toolbox's
`document.fusion.candidate@1` for the fusion (#804), which runs the pure
`docstruct.fusion.merge_blocks()`. Steps 3 to 6 happen in the Toolbox:

1. Extract with the **primary** provider (default `docling`).
2. Extract with the **secondary** provider (default `mineru`), in parallel.
3. Convert each provider's payload into canonical blocks (with bbox).
4. Group blocks by page.
5. For each page, call `merge_blocks(D, M, policy)` where `D` = Docling blocks
   and `M` = MinerU blocks.
6. Serialize the merged blocks into markdown.

**Fallback:** if the secondary provider fails, `extract_fused` silently uses
only the primary. The `dual-provider-fusion` PDDL handler treats this as a
**failure** (see [§5](#5-how-the-agents-invoke-the-algorithms)) because the
planned dual semantics was not actually executed.

### 1.3 The Tree Differ (`docstruct.fusion.differ.merge_blocks`)

`merge_blocks(D, M, policy)` is the port of the Tree Differ v2 from PR #98
(Dr.DocBench). It runs in stages:

#### Stage A — Pre-processing (noise reduction)

- **Formula demotion** (`formula_text`): formulas without a math operator are
  demoted to plain text.
- **Region suppression** (`suppress_regions`): Docling text that falls inside a
  MinerU table/figure is suppressed (unless the page has almost no text).
- **Decor-tail** (`decor_tail`): headers/footers and page numbers are split off
  and moved to the end of the page.
- **Junk filter** (`junk_filter`): blocks that look like junk (e.g. stray
  tokens) are dropped.
- **Line fusing** (`fuse_lines`): consecutive line runs are merged.
- **Paragraph re-fusion** (`merge_paragraphs`): split paragraphs are grouped
  back together.

#### Stage B — Hungarian alignment

The core matching step. Build a cost matrix where each cell is:

```
cost(i, j) = (1 - λ) * (1 - sim(text_i, text_j)) + λ * (1 - IoU(box_i, box_j))
```

- `sim(text)` is a text similarity (token overlap).
- `IoU(box)` is the intersection-over-union of the two bounding boxes.
- `λ = policy.align_lambda` (default `0.5`) weights text vs geometry.

A pure **Kuhn–Munkres** (Hungarian) assignment (`_hungarian.py`, O(n³), no
scipy) finds the minimum-cost one-to-one matching. Pairs whose cost exceeds
`policy.align_tau` (default `0.6`) are left **unmatched**.

#### Stage C — Reading-order skeleton

The reading order follows provider B (**MinerU**). For each MinerU block:

- if it matched a Docling block, the text is chosen by `_pick_text` (see below);
- if it is unilateral (no match), its own text is kept.

#### Stage D — Inserting unilateral Docling blocks

Docling blocks that did not match are inserted next to their **geometric
nearest neighbor** in the MinerU skeleton (above or below depending on the
vertical center). Short text blocks (`len < min_len`) are dropped, and blocks
that "swallow" several MinerU blocks are dropped too (`pick_guard`).

#### Stage E — Text selection (`_pick_text`)

For a matched pair, the text is chosen by `policy.text_pick`:

- `docling` → always Docling;
- `mineru` → always MinerU;
- `auto` (default) → MinerU wins in the body, unless it truncated the text or
  has worse OCR quality; Docling wins when it is significantly longer or when
  MinerU swallowed columns.

#### Stage F — Optional XY-cut reordering (`policy.order_xycut`)

The MinerU skeleton is kept by default. With `order_xycut="multicol"` the fused
page is reordered by a recursive **XY-cut** (`docstruct.fusion.xycut`): the page
is split at vertical gutters (columns read left to right), full-width blocks
(titles, wide tables) act as section breaks, and each region is read top to
bottom. The gate only acts on pages whose boxes form at least
`xycut_min_columns` (default 2) top-level columns; With `xycut_min_balance > 0` (e.g. 0.7) it also requires the narrowest column to be at least that fraction of the widest one, so a main column next to a narrow sidebar is left alone. single-column pages keep the
skeleton order, because there the GT order often departs from a pure top-down
reading (figures, captions, sidebars). `order_xycut="always"` reorders every
page and exists for comparison only.

The step only changes the sequence of the blocks that survived the previous
stages; nothing is added, dropped or rewritten. Blocks without a usable box
travel with the boxed block before them. Header/footer/page-number blocks stay
in the decor tail. Counters: `xycut-applied`, `xycut-moved`,
`xycut-columns:<n>`, `xycut-skipped:<reason>`. Default: `off` (also in the
`drbench_v12`/`drbench_v13` presets).

See [XY-cut reading order for multi-column pages](reading_order_xycut.md) for the motivation, the
experiment and the limitations.

### 1.4 `FusionPolicy`

`FusionPolicy` is a frozen dataclass. Its defaults are the **production**
policy: the deterministic capabilities with evidence of gain (or that fix a
defect) are on, and anything that consumes a model is off.

| Capability | Default | Evidence |
|---|---|---|
| `verse_chunk` 300 / `verse_kind` records | on | deterministic; keeps real verse whole |
| `line_numbers`, `table_eq`, `norm_text`, `hf_end` | on | deterministic, low risk |
| `tailjoin` end / 50 / 3 / `hdr` | on | the `tj3` rule: Δtune +1.47, Δhold +0.79 |
| `rep_guard`, `blank_pages` | on | fixes degenerate generation loops |
| `upscale`, `orientation` | on | largest isolated gain of the Tele line (Δtune +1.59, Δhold +2.91) |
| `page_judge` | **off** | consumes a model; enable when the Toolbox exposes `document.adjudicate.page` |

The benchmark-tuned presets (`drbench_v12`, `drbench_v13`, `drbench_v14`,
`drbench_v15`, `drbench_best_method`) are named classmethods, never defaults,
because they were overfitted to the dev split (gap dev→test ≈ 8 points).

Rejected experiments (word_vote, dedup_blocks, medoid, block judge, header move,
dots tables, DeepSeek arbiter, logistic selector, prompt ensemble, threshold
retuning) are **not** in the defaults: they showed Δtune ≤ 0 and Δhold ≤ 0.

### 1.5 Deterministic post-processing (Dr.DocBench PR #125)

Beyond the Tree Differ, the library exposes the deterministic policies that the
benchmark work produced, all as pure functions:

| Module | What it does |
|---|---|
| `fusion.verse` | chunk verse/record blocks so the evaluator can re-group them |
| `fusion.line_numbers` | pull marginal verse line numbers into their own blocks |
| `fusion.flood` | drop short blocks when a provider floods the page |
| `fusion.tailjoin` | join trailing short blocks (the `tj3` rule) |
| `fusion.repetition` | cut degenerate generation loops, detect blank pages |
| `fusion.page_select` | whole-page fusion and the GT-free low-agreement swap |
| `fusion.judge` | the pairwise VLM judge rule |
| `fusion.adjudication` | the adjudicator protocol and its safety filters |
| `fusion.oracle` | per-block oracle and headroom (sizing before spending GPU) |
| `fusion.hf_end` | the ground-truth header/footer-at-end convention |
| `fusion.table_specialist` | the generate-compare-adjudicate table medoid |
| `text.normalize`, `text.norm_fix`, `text.latex` | text normalization primitives |
| `text.unicode_repair` | conservative NFC, dotless-i and spacing repair for legacy TeX PDFs (prose, headers and table cells); with document-level evidence, also the crase (`` ` a`` → `à`) and split ligatures (`fi ca` → `fica`) |
| `text.math_spans` | splits prose into text and inline `$…$` / `\(…\)` math pieces (Pandoc's `tex_math_dollars` rule; `R$ 10,00` stays text) |
| `text.inline_math` | finds inline math in a PDF text layer from its math fonts (`CMMI`, `CMSY`, `MSBM`…) and script baselines, rebuilds its LaTeX, and splices it into the extracted text as `$…$` where both character sequences align (ADR 0011) |
| `text.negation_overlay` | gives a detached `≠` slash (U+0338 extracted as its own element) back to the relation it negates, from its position; only when the choice is unambiguous |
| `imaging.policy` | pure upscale/orientation decisions (no PIL/cv2) |
| `docstruct.fusion.verse` | chunk verse/record blocks so the evaluator can re-group them |
| `docstruct.fusion.line_numbers` | pull marginal verse line numbers into their own blocks |
| `docstruct.fusion.flood` | drop short blocks when a provider floods the page |
| `docstruct.fusion.tailjoin` | join trailing short blocks (the `tj3` rule) |
| `docstruct.fusion.repetition` | cut degenerate generation loops, detect blank pages |
| `docstruct.fusion.page_select` | whole-page fusion and the GT-free low-agreement swap |
| `docstruct.fusion.judge` | the pairwise VLM judge rule |
| `docstruct.fusion.adjudication` | the adjudicator protocol and its safety filters |
| `docstruct.fusion.oracle` | per-block oracle and headroom (sizing before spending GPU) |
| `docstruct.fusion.hf_end` | the ground-truth header/footer-at-end convention |
| `docstruct.fusion.table_specialist` | the generate-compare-adjudicate table medoid |
| `docstruct.text.normalize` | the shared comparison normalizer |
| `docstruct.text.norm_fix` | deterministic text cleanups (ligatures, hyphen, NBSP) |
| `docstruct.text.unicode_repair` | conservative NFC, dotless-i, spacing, crase and split-ligature repair for legacy TeX PDFs |
| `docstruct.text.negation_overlay` | reattaches a detached negation slash to its relation by position (unambiguous cases only) |
| `docstruct.text.latex` | LaTeX normalization |
| `docstruct.text.math_spans` | inline math spans in prose |
| `docstruct.text.equations` | display equation labels (`\tag{1}`, `\quad(1)`, `(1)`) split into `metadata.equation_number` and restored per export |
| `docstruct.text.inline_math` | inline math from text-layer fonts and baselines |
| `docstruct.imaging.policy` | pure upscale/orientation decisions (no PIL/cv2) |
| `docstruct.evaluation.holdout` | the tune/holdout split and the acceptance criteria |

---

## 2. Canonical-document audit

### 2.1 Goal

Validate a canonical document and collect structured findings so downstream
renderers and consumers can trust its structure.

### 2.2 `validate_canonical_document`

Checks the structural invariants of a canonical document:

- required fields (`schema_version`, `id`, `title`, `language`, `sections`);
- duplicate block ids;
- heading hierarchy (exactly one H1, no skipped levels, first heading is H1);
- prompt leaks and stray markdown in paragraph text;
- code indentation consistency;
- table structure (rows, columns, cells, `table_ast`);
- broken internal links.

### 2.3 `audit_canonical_document`

Runs the base validation plus an accessibility audit, and groups findings by
severity:

| Severity | Meaning |
|---|---|
| `BLOCKER` | Structural failures (base validation errors, missing sections). |
| `WARNING` | Accessibility findings (images without alt-text, tables without explicit headers). |

Findings are returned as `(msgid, kwargs)` tuples — the canonical msgid is the
single source of truth; the backend resolves it through its i18n catalog.

---

## 3. Region classification

### 3.1 Goal

Classify a page region into a processing category so the pipeline knows how to
handle it (vision, OCR, table linearization, formula verbalization, or ignore).

### 3.2 `classify_region`

`docstruct.regions.classify.classify_region(region)` maps a `Region` to a
category:

| Region type | Possible classifications |
|---|---|
| `image` | `embedded_image` (high confidence + bytes), `unknown` (large), `ignore` |
| `table` | `table` (has text or large), `ignore` |
| `formula` | `formula` (large), `ignore` |
| `text` | `text_clean`, `text_scanned`, `code_block`, `list_block`, `unknown`, `ignore` |
| `unknown` | `unknown` (large), `ignore` |

Docling regions come pre-classified and are mapped through
`DOCLING_CLASSIFICATION`.

### 3.3 `region_needs_vision`

Returns `True` for categories that require a vision/LLM pass:
`text_scanned`, `embedded_image`, `unknown`, `table`, `formula`.

### 3.4 `needs_reinfer`

`needs_reinfer` classifies the region and reports whether it needs
re-inference (vision or orientation correction). This is the deterministic
gate that decides whether an LLM pass is required.

---

## 4. The `FusionAgent` (Agno tool envelope) — retired (#1137)

`FusionAgent` used to expose these algorithms as Agno tools, following the
`InformationalStructuralAgent` pattern: each capability had a pure
`process_*` method (unit-testable without Agno) plus a thin JSON tool
envelope. Once the C-04 and C-05 migrations (#1119, #1130) moved its callers
onto `docstruct` and the toolbox capabilities directly, the wrapper had no
remaining call site and was retired.

| Tool | Deterministic core | Purpose |
|---|---|---|
| `fuse_providers` | `process_fuse_providers` → `extract_fused` | Merge two toolbox providers. |
| `audit_document` | `process_audit_document` → `audit_canonical_document` | Audit a canonical document. |
| `classify_block` | `process_classify_block` → `classify_region` | Classify a region. |
| `needs_reinfer` | `process_needs_reinfer` → `classify_region` + `region_needs_vision` | Decide if a region needs re-inference. |

**Design note (historical):** the tool envelopes intentionally did **not**
serialize `image_bytes` — they reconstructed a `Region` with
`image_bytes=None`. Binary payloads should not cross tool-call boundaries.
For future multimodal decisions over a tool-call boundary, pass a persistent
reference (`artifact_id` / `image_ref` / `crop_path` / object-storage URI)
instead of raw bytes.

---

## 5. How the agents invoke the algorithms

### 5.1 PDDL-driven fusion (`dual-provider-fusion`)

The PDDL planner can select the `dual-provider-fusion` method for an
obligation. The flow is:

```
PDDL plan
   │  selects dual-provider-fusion
   ▼
ExecutorAgent (Agno Workflow)
   │  calls the registered handler
   ▼
_handle_dual_provider_fusion_method (libs/core/src/acessilia_core/pipeline/handlers/fusion.py)
   │  calls extract_fused()
   ▼
acessilia_core.pipeline.fusion.extract_fused
   │  extracts with docling + mineru (parallel)
   ▼
Toolbox document.fusion.candidate@1: docstruct.fusion.merge_blocks (Tree Differ)
   │  returns fused markdown blocks
   ▼
handler persists payload to data_dir/artifacts/fusion/<obligation_id>.json
   │  returns MethodResult(artifacts=[fusion_artifact])
   ▼
ExecutorAgent incorporates the artifact into the manifest
   and associates its id with the executed attempt (provenance)
```

The handler is **strict**: if only one provider participated (the single
provider fallback inside `extract_fused`), the planned `dual-provider-fusion`
action is treated as a **failure**, recording `(tried ...)` and allowing
replanning to a single-provider method. This keeps the planned semantics
aligned with what actually executed.

### 5.2 Direct tool invocation (historical)

Before `FusionAgent` was retired (#1137), its tools could also be invoked
directly (e.g. by an LLM agent or by the AgentOS runtime) to fuse, audit,
classify, or decide re-inference without going through the PDDL planner.

---

## 6. Display-equation numbers

`docstruct.text.equations` separates a trailing `\tag{1}`, `\quad(1)` or
unambiguous `(1)` from a display formula. The core applies this when building
the processing manifest and when accepting OCR or vision recognition. The
canonical builder applies the same rule to structured math blocks.

The expression stays in `text`; the original identifier stays in
`metadata.equation_number`. A valid existing identifier takes precedence over
recognition output. Converters and verbalizers receive the expression without
its label, and recognition agreement compares expressions without the label.

PDF/UA's Pandoc AST and benchmark Markdown restore an explicit `\tag{1}`.
DOCX uses `\qquad\text{(1)}` instead, because Pandoc's Word math converter
does not accept a standalone `\tag`. HTML shows the number beside the formula
and includes it in the `<math>` element's accessible label; the visible number
(`.equation-number`, right of the formula) is hidden from assistive technology
to avoid announcing that label twice. TXT and its audio consumers retain the
number in the spoken representation. When PDF/UA falls back to formulas as
text, the label shows as `(1)`, not as `\tag{1}`. Repeated rendering does not
duplicate a label: `\qquad\text{(1)}` is read back like the other forms.

A formula whose label was its only LaTeX command (`x=y\tag{1}`) keeps
`metadata.latex_markup`, so recognition still treats it as LaTeX the extractor
delivered.

This is conservative suffix recognition, not arbitrary TeX parsing. It does
not create missing numbers, renumber equations, or resolve references into
hyperlinks. Parentheses that could complete an operation, such as `x = (1)`
or `x = y + (1)`, remain part of the expression. A bare `(1)` is a label only
after a relation (`=`, `<`, `>`, `\neq`, `\le`, `\approx`, `\sim`, `\propto`,
`\to`, `\in` and the like); an expression ending on one keeps it. Unseparated
`f(1)` also stays unchanged. Identifiers are limited to digits with optional dotted components
and letter suffixes or an appendix prefix, such as `1`, `2.3`, `4a` and `A.1`.

## 7. A table AST built from rows

### 7.1 The grid is the contract

A table reaches export as a canonical table AST: sections (`header`, `body`,
`footer`), each a list of rows, each row a list of cells, each cell a `text`.
The AST is what preserves the grid assistive technology depends on — which
cell belongs to which column and row, including merged cells (`rowspan`,
`colspan`) and header cells (`scope`). A blank cell is still a grid position:
removing it shifts the rest of its row. For the same reason, a row whose cells
are all blank is still a row: removing it shifts every row after it.

`docstruct.tables.ast.table_ast_from_rows(rows, *, caption=None)` is the single
implementation that turns rows into a body-only AST, for the shape extractors
report (rows of cell text). It:

- strips each cell's text, so a caller that already sanitized the cells (the
  canonical builder) gets the same result — stripping is idempotent;
- keeps a cell whose text is blank, because it still occupies a column;
- keeps a row whose cells are all blank, because it still occupies a row;
- leaves out a row with no cell at all, which occupies no position;
- returns `None` when no row with a cell remains, leaving the caller to decide
  whether to reject or keep the block;
- adds `caption` only when it is not blank.

A blank first row is never promoted to a legacy header: a header with no text
would announce empty labels, so `split_header_and_body` keeps that row in the
body, where it remains a grid position like any other blank row.

The builder preserves the grid; whether the grid carries usable content is a
separate question. `table_ast_has_structured_content` requires at least one
non-empty cell (and rejects the localized placeholder), so a table with a
structurally valid but all-blank grid is selected for re-reading and fails
validation instead of being treated as done (#601).

`normalize_table_ast` reads `rows` with the same function, so a table AST built
from rows is the same whichever path reads it. The canonical document builder
(`docstruct.canonical`) calls it when a table block carries `rows` but no
`table_ast`; the core's payload builder and table backfill call it too (#470,
#600). No module keeps a second copy.

### 7.2 Why blank rows are kept (#601)

The canonical builder kept a private `_table_ast_from_rows` that agreed with
the public function everywhere except blank rows: it kept them and returned
`{"body": []}` when no row was left, while the public function dropped them and
returned `None`. The same rows therefore produced two grids depending on the
path. #601 resolved the duplicate by keeping the canonical reading:

- blank rows are part of the table, because that is what the exporters did
  before the split and what preserves the grid;
- the private copy is gone; the canonical path uses the public function;
- the public function now returns `None` only when no row with a cell remains,
  so a table block built from `rows` is never given an empty-body AST (the
  canonical schema requires at least one body row).

The alternative — dropping blank rows everywhere — was rejected because it
would change the grid of exported tables that have empty rows, a visible
behavior change with no accessibility benefit.

### 7.3 How it is verified

- `libs/docstruct/tests/test_table_ast_from_rows.py` checks the contract above,
  including the randomized differential over the frozen reference, that
  `normalize_table_ast` and the canonical builder return the same AST as the
  public function for the same rows, that a blank first row is not promoted to
  a legacy header, that the exporters agree on it, and that
  `docstruct.canonical` keeps no private builder.
- `libs/core/tests/test_table_ast_from_rows_integration.py` checks only the
  core's integrations (#841): canonical parity at the core's
  `build_canonical_document` wrapper, the backfill rows against the frozen
  reference, the whitespace-only table the payload builder passes, and the
  agreement between enrichment selection and validation.
- Export characterization: the export snapshots' table is defined by
  `table_ast`, not built from rows, so its TXT/HTML/Markdown/Pandoc bytes are
  unchanged. The strict-gate acceptance corpus
  (`tests/fixtures/export_schema_gate`) has a rows-only table
  (`numeric-table-rows`), but no table with blank rows, so all 68
  TXT/HTML/DOCX/PDF/UA baseline outcomes are unchanged;
  `libs/core/tests/test_export_schema_gate.py` continues to compare them.

### 7.4 Benchmark Markdown keeps the parsed table sections (#838)

`docstruct.export.markdown.render_table` keeps provider HTML verbatim; for a
canonical AST it serializes each section as it is: `header` becomes `<thead>`,
`body` becomes `<tbody>` and `footer` becomes `<tfoot>`. It does not call
`split_header_and_body`, so a canonical table with only body rows stays
body-only in benchmark Markdown. The accessible exporters do call it and may
promote a non-blank first body row to a legacy column header when the table has
no explicit header, at least two body rows, no row-header column and no explicit
row scope on the first row.

The divergence is intentional. Benchmark Markdown is a prediction format scored
against the parsed structure, not a delivered accessible artifact; promoting a
header would change the prediction and therefore the score. HTML, TXT, DOCX
and PDF/UA are the accessible outputs, and they share the legacy inference.
`libs/docstruct/tests/test_markdown_export.py` pins both sides of the
divergence, so it cannot change silently. The user-facing summary is in
[bench.md](bench.md).

## 8. Related documentation

- [libs/docstruct/README.md](../libs/docstruct/README.md) — public API.
- [pddl_pipeline.md](pddl_pipeline.md) — PDDL orchestration and the
  `dual-provider-fusion` method.
- [architecture.md](architecture.md) — system architecture.
- [patterns.md](patterns.md) — design patterns (pattern 10: deterministic
  fusion agent).
- [drbench.md](drbench.md) — the Dr.DocBench benchmark that motivated the
  Tree Differ.
