# acessilia-docstruct

Pure document-structure processing core for Acessilia.

> Also available in **Brazilian Portuguese**: [Portuguese version](README.pt-br.md)

## Principles

- **Pure algorithms**: no network, caller files, subprocess, settings, logger, or dynamic i18n. The schema accessor reads only its fixed bundled package resource (ADR 0023). Zero runtime dependencies (`dependencies = []`); validation engines are injected.
- **Single dependency direction**: `backend → docstruct` or `acessilia-toolbox → docstruct`. The library never imports from `backend/` or `acessilia_toolbox/`.
- **i18n = msgids**: functions that produce messages return `(msgid, args)`; the consumer translates.
- **Deterministic or injected IDs**: no `uuid4` inside the lib.

## Public API

The table lists each module's **highlights**, not its full `__all__`: the names
a reader most likely needs, rather than every exported name. A **symbol list**
is the leading comma-separated run of backticked names at the start of a cell or
of a `;`-separated group; the surrounding prose is descriptive. Every
unqualified name in a symbol list is exported by the module in the first column,
and a cross-module name in that list is written with its full module path (for
example `docstruct.text.paragraphs.PAGE_HEADING`). For a module that predates
`__all__`, its public namespace, excluding modules and imported plumbing, is the
export list. The legacy compatibility row is checked against the modules it
names. `tests/test_docstruct_readme_sync.py` guards these rules, plus every
`docstruct.*` reference in a row, so a row cannot keep a name its module no
longer exports.

| Module | Symbols |
|---|---|
| `docstruct.types` | `BBox`, `CanonicalBlock`, `Region`, `BlockPairing`, `OrientationResult`, `DocumentIdFactory`, `BlockIdFactory` — the two injected `id_factory` hooks: `DocumentIdFactory` takes no arguments, `BlockIdFactory` takes the block index |
| Legacy compatibility exports in `docstruct.types` and `docstruct` | `CanonicalDocument`, `CanonicalSection` — deprecated since 0.5.3; retained with unchanged behavior (see migration below) |
| `docstruct.geometry` | `content_fingerprint`, `overlaps_clean`, `merge_bboxes`, `union`, `intersection_area` |
| `docstruct.geometry.boxes` | `OrientedBox`, `PageBox`, `is_bottom_left`, `downward_edges`, `best_effort_clip`, `holds_point`, `boxes_overlap`, `union_area`, `expand_box`, `spans_horizontally`, `boxes_side_by_side`, `box_distance`, `box_contains_center` — boxes that keep their coordinate origin (`TOPLEFT`, `BOTTOMLEFT`, `UNKNOWN`), with top-down, page-fraction and spatial helpers `OrientedBox.top_left(height)` validates finite, positive-area boxes in one page frame without guessing UNKNOWN origins; BOTTOMLEFT requires a positive finite page height. |
| `docstruct.placeholders` | `is_unstructured_page_placeholder`, `UNSTRUCTURED_PAGE_LABEL`, `UNSTRUCTURED_PAGE_FLAG` — the placeholder element that stands for a page extracted without structure; `is_placeholder_text`, `is_ocr_noise`, `has_meaningful_text`, `is_placeholder_visual`, `is_mostly_visual` — which extracted text counts as content |
| `docstruct.visual_text` | `VisualTextRole`, `TextOwnership`, `PictureTextContext`, `MAX_CONTEXT_ITEM_CHARS`, `MAX_CONTEXT_TOTAL_CHARS`, `MAX_CONTEXT_ITEMS`, `SCENE_TEXT_TRANSCRIBED_SHARE`, `analyze_visual_text_ownership`, `collect_picture_context`, `bound_surrounding_items`, `deduplicate_picture_description`, `scene_text_residue`, `is_scene_text_covered`, `is_scene_text_fragment`, `is_scene_text_garbage`, `is_document_artifact`, `is_document_page_picture`, `is_scene_artifact`, `is_confirmed_logo_description`, `is_prose_sentence`, `is_caption_text` — semantic ownership of text associated with visual regions; scene text stays with its image (what the description does not convey is carried in its alt text, never as a document block); document-page versus scene classification by artifact nature; bounded surrounding picture context; and conservative deduplication (#398, #653) |
| `docstruct.data_uri` | `decode_data_uri` — the bytes of an image inline as a base64 `data:` URI, for the media types and size the caller accepts; a remote URL is never fetched |
| `docstruct.blocks.callouts` | `dedupe_callout_titles` — a callout split across blocks keeps its title on the first block only; `callout_titles` — each callout's title, read from its title element |
| `docstruct.regions.grouping` | `find_callout_groups`, `CalloutItem`, `CalloutGroup`, `CalloutGroupingOptions` — non-merging page-local groups in reading order; titles are injected via `known_titles`, geometry/title thresholds are configurable, lists require a strong opening title and provider groups are preserved (Toolbox #72) Non-finite options are rejected; unusable boxes provide no grouping geometry. |
| `docstruct.regions.letterhead` | `letterhead_groups`, `is_beside`, `is_logo_sized`, `PlacedItem` — a logo and the page header lines beside it, grouped per page (two logos join only through a shared line) |
| `docstruct.blocks.lists` | `list_start`, `list_numbering`, `marker_numbering`, `item_label` — list numbering; `recover_empty_lettered_list_items` — empty `a) b)` items filled from one sibling paragraph; `merge_list_blocks` — consecutive items of one source list as one list |
| `docstruct.geometry.reading_order` | `refine_reading_order` — column-aware reading order refinement with marginal isolation and 2-/3-column gutter partitioning; `order_reading_items`, `ReadingItem`, `reading_role` — the processing manifest's reading order (groups first, headers and footers isolated, 2–3 columns between full-width banners), on boxes that keep their origin |
| `docstruct.manifest` | `StructuredDocument`, `DocumentElement`, `PageDescriptor`, `Provenance`, `BoundingBox`, `field_specs`, `validate_structured_document`, payload adapters — the processing manifest's document part: normative types and invariants that wire schemas are checked against |
| `docstruct.manifest_cases` | `example_document`, `BROKEN`, `SUPPORTED`, `document_findings` — the shared contract cases of the manifest's document part: a valid example, changes that break one rule each, and changes that must stay valid, which the core and the SDK run against their own models (the Toolbox adopts them with its pin of 0.5.5) |
| `docstruct.policy` | `FusionPolicy` (+ presets: `drbench_v12`, `drbench_v13`) |
| `docstruct.fusion` | `merge_blocks`, `block_to_diff`, `DiffBlock`, `ProviderBlocks`, `quality`, `is_junk`, `is_legitimate_text`, `MIN_LEGITIMATE_QUALITY`, `skeleton_reading_order`, `DEFAULT_MIN_SKELETON_MATCH`, `fuse_extraction_payloads`, `normalize_element_ids`, `route_pages`, `apply_page_routes`, `PageRouteResult` |
| `docstruct.fusion.payload` | `fuse_extraction_payloads`, `normalize_element_ids`, `route_pages`, `apply_page_routes`, `PageRouteResult`, `element_to_canonical_block`, `group_payload_by_page`, `page_similarity`, `structure_signature`, `page_content_signature`, `page_scales`, `scaled_box`, `adopt_elements`, `TEXT_KINDS`, `STRUCTURAL_TYPES` — pure multi-provider payload fusion and deterministic page routing (optional `rapidfuzz` accelerator with pure-Python fallback); `route_pages` returns annotated `page_evidence`, while `apply_page_routes` keeps its historical `(payload, replaced)` tuple and does not annotate the caller's list; `route_pages` also gives primary elements without a usable id a deterministic, page-scoped `element-p{page}-{position}`; `normalize_element_ids` exposes the same id normalization for payloads the routing never touches (#679) |
| `docstruct.fusion.noise` | `decor_role`, `split_decor` — page furniture of extraction blocks; `element_role` — a document element's role, from its metadata or its type; `is_legitimate_text`, `MIN_LEGITIMATE_QUALITY` — legitimate prose vs OCR residue; `is_decorated_page_number`, `is_bare_page_number`, `is_page_number_in_margin`, `select_page_numbers`, `PAGE_NUMBER_MARGIN`, `PAGE_NUMBER_MAX_LEN` — which numbers are page numbers, shared with the core's payload |
| `docstruct.fusion.skeleton` | `skeleton_reading_order`, `DEFAULT_MIN_SKELETON_MATCH` — reading-order reconstruction from matched positions in a reference block skeleton |
| `docstruct.fusion.xycut` | `xycut_order`, `count_columns`, `column_balance`, `reorder` — optional XY-cut reading order (`FusionPolicy.order_xycut`) |
| `docstruct.fusion.verse` | `record_like`, `verse_lines`, `chunk_verse`, `split_box_rows`, `verse_blocks` |
| `docstruct.fusion.line_numbers` | `line_number_chain`, `extract_line_numbers` |
| `docstruct.fusion.flood` | `flood_guard` |
| `docstruct.fusion.tailjoin` | `is_page_number`, `join_tail`, `page_number_position`, `tailjoin3`, `FurnitureBlock` — `page_number_position` reads `DiffBlock`s or any read-only view of `role`, `md` and `box`, like the core's payload |
| `docstruct.fusion.similarity` | `area`, `iou`, `sim`, `ordered_box`, `pair_block`, `swallows`, `is_duplicate` — box overlap and text similarity between blocks, and which candidate block pairs with a block |
| `docstruct.fusion.repetition` | `collapse`, `guard_page`, `is_blank_page`, `strip_comment` |
| `docstruct.fusion.page_select` | `fuse`, `select_by_agreement`, `swap_low_agreement_pages`, `ratio` |
| `docstruct.fusion.judge` | `debias`, `decide_pair`, `p2_from_logprobs`, `should_judge` |
| `docstruct.fusion.adjudication` | `decide_v0`, `decide_v1`, `decide`, `filter_decision` |
| `docstruct.fusion.oracle` | `oracle_page`, `best_score`, `summarize` |
| `docstruct.fusion.hf_end` | `move_hf_to_end`, `move_body_hf_to_tail` |
| `docstruct.fusion.table_specialist` | `extract_table`, `norm_table`, `select_table`, `select_greedy` |
| `docstruct.text.negation_overlay` | `negates`, `is_detached_overlay`, `compose_negation`, `locate_in_text`, `locate_in_grid`, `table_grid`, `compose_in_text`, `compose_in_grid` — give a detached negation slash (U+0338) back to the relation it negates, only when the choice is unambiguous |
| `docstruct.text.inline_math` | `detect_inline_math`, `detect_inline_math_by_page`, `span_lines_on_page`, `top_left_box`, `assign_runs_to_cells`, `splice_inline_math` — inline math found in a PDF text layer from its fonts and baselines (ADR 0011), placed on an element's boxes page by page and written into its text as `$…$` |
| `docstruct.text.named_operators` | `normalize_named_operators`, `speak_named_operators` — a recognized named operator keeps one identifier for MathML (`\operatorname{D o m}` → `\operatorname{Dom}`) and its pt-BR speech form (`\mathop{\text{domínio}}`), so it is applied, not read as a product of letters (#546) |
| `docstruct.text.latex` | `bare_latex`, `ensure_math_delimiters`, `has_latex_markup`, `latex_text_agreement`, `strip_latex_delimiters`, `normalize_latex`, `wrap_latex` — canonical LaTeX formula normalization and standardization; `ranked_latex_candidates` — a recognizer's candidates, delimiters stripped, by decreasing confidence |
| `docstruct.text.equations` | `split_equation_number`, `preserve_equation_number`, `equation_number`, `numbered_latex`, `numbered_speech` — display equation labels kept in `metadata.equation_number` and restored by each exporter |
| `docstruct.text.normalize` | `norm` — deterministic text cleanups |
| `docstruct.text.norm_fix` | `norm_fix` — post-normalization repairs |
| `docstruct.adapters.mineru` | `clean_mineru_text`, `format_mineru_block_text`, `extract_mineru_blocks` — MinerU `middle_json` parsing, spacing, de-hyphenation, and formula/table formatting |
| `docstruct.tables.ast` | `TABLE_SECTIONS`, `table_ast_from_rows`, `table_ast_from_docling_grid`, `analyze_table_complexity`, `raw_rows_from_table_ast`, `table_ast_column_count`, `TableAST`, `TableComplexityMetrics`, `TableASTError` |
| `docstruct.tables.structured` | `StructuredTableCell`, `rows_look_like_placeholder`, `table_ast_has_structured_content`, `normalize_strict_table_ast`, `table_ast_from_structured_rows` — strict metadata table-AST validation, placeholder checks and canonical table-AST construction from structured rows; `table_ast_has_structured_content` requires at least one non-empty cell, so an all-blank grid is read again |
| `docstruct.tables.text_rows` | `rows_from_visual_table_text`, `rows_from_pipe_table`, `rows_from_delimited_lines`, `looks_like_markdown_separator`, `score_rows` — rows of a table read from its plain text (pipes, tabs, `;` or `,`) |
| `docstruct.text` | `sanitize_text`, `merge_broken_paragraphs`, `normalize_code_text`, `classify_text_block`; `docstruct.text.paragraphs.PAGE_HEADING` — the page header `merge_broken_paragraphs` never joins across |
| `docstruct.sections` | `HeadingGap`, `find_heading_gaps`, `repair_heading_levels`, `explicit_section_title`, `section_body_blocks`, `section_title_alias` — heading-hierarchy gap detection/repair and legacy section-title helpers |
| `docstruct.imaging.headers` | `image_dimensions` — PNG/JPEG header dimensions from raw bytes (standard library `struct` only, no PIL/cv2) |
| `docstruct.imaging.policy` | `upscale_factor`, `decide_orientation` (no PIL/cv2) |
| `docstruct.evaluation.holdout` | `partition`, `score`, `evaluate_candidate` |
| `docstruct.evaluation.metrics` | `text_ed`, `reading_order_score`, `teds_score`, `cdm_score`, `overall_score`, `PageScores` — local document-parsing metrics |
| `docstruct.evaluation.markdown` | `score_markdown_page` — one predicted markdown page against its ground truth |
| `docstruct.export.markdown` | `document_to_markdown`, `render_table`, `bare_latex` (from `docstruct.text.latex`) — canonical document → benchmark markdown (HTML tables, `$$` math) |
| `docstruct.export.page_text` | `blocks_text`, `pages_text` — the PDDL payload's plain text, page by page (the caller names an image without alt text) |
| `docstruct.export.walk` | `walk`, `Visitor`, `SectionContext`, `BlockContext`, `BLOCK_TYPES`, callback type aliases — ordered section traversal with consumer-owned selection and rendering |
| `docstruct.export.formats` | `FormatSpec`, `Execution` — immutable format identity; no catalogue, rendering or I/O; consumers own delivery and execution policy (ADR 0025) |
| `docstruct.profiles` | `OUTPUT_PROFILES`, `filter_blocks_for_profile`, `normalize_profile` |
| `docstruct.schemas` | `accessible_document_schema` — a fresh dictionary from the bundled accessible-document JSON Schema |
| `docstruct.validation` | `validate_canonical_document`, `validate_output_text`, `Finding`; `validate_against_schema`, `SchemaValidator` — opt-in schema validation with an injected engine |

Planned modules (phases 2–3): `blocks/`, `regions/`, `tables/`, `math/`, `render/`, `validation.py`.

## Modules

### Legacy canonical dataclasses (deprecated since 0.5.3)

`CanonicalDocument` and `CanonicalSection` remain importable from
`docstruct.types` and the `docstruct` package root. Their docstrings and
informational `__deprecated__` class attributes mark them as deprecated; imports
and construction stay silent. Constructors, fields, defaults, `blocks()`,
`asdict` output and pickles keep their existing behavior. The 0.5.x line retains
both names; a removal needs a separate breaking-version decision and consumer
migration ([ADR 0024](../../docs/adr/0024-legacy-canonical-type-deprecation.md)).

New code builds the serialized canonical tree as dictionaries:

```python
from docstruct.canonical import build_canonical_document
from docstruct.schemas import accessible_document_schema

document = build_canonical_document("# Title\n\nBody.\n\n## Child\n\nChild text.")
schema = accessible_document_schema()
child = document["sections"][0]["children"][0]
```

The packaged schema defines that tree. The legacy dataclasses omit document
schema/id/language fields and nested section children; converting one with
`asdict` does not produce a schema-conforming canonical document. Build from the
original text or structured payload when migrating. `CanonicalBlock`, `BBox`
and the other algorithm value objects remain active.

### Canonical schema (`docstruct.schemas`, `docstruct.validation`)

Added in 0.5.2 for [#371, E1.2a](https://github.com/A11yDevs/acessilia/issues/371)
([ADR 0023](../../docs/adr/0023-packaged-canonical-schema.md)). The normative
schema is `src/docstruct/schemas/accessible_document.schema.json`, included in
the installed wheel. Its bytes, draft and identifier are unchanged. The root
`schemas/accessible_document.schema.json` is a generated compatibility copy.

```python
from jsonschema import validate  # installed by the consumer; dev-only here
from docstruct.schemas import accessible_document_schema
from docstruct.validation import validate_against_schema

schema = accessible_document_schema()  # independent of the working directory
validate_against_schema(document, validate)
```

The injected callable receives `(document, schema)`, returns `None` on success
and raises on failure. Exceptions propagate unchanged; other return values
raise `TypeError`, so boolean failures or error iterators cannot be discarded.
The original document is passed through and must be treated as read-only. Each
call loads a fresh schema dictionary, so a consumer cannot poison later loads.
No validation engine is imported at runtime by docstruct.

Regenerate/check the root copy from the repository's locked environment:

```bash
uv run python scripts/sync_accessible_document_schema.py
uv run python scripts/sync_accessible_document_schema.py --check
```

The core checks copy parity and builder output, including children. CI also
validates the schema from the installed wheel outside the checkout. Core 0.2.0
uses this API as a strict export gate with its injected engine (E1.2b,
[ADR 0026](../../docs/adr/0026-strict-canonical-export-gate.md)). Pure serializers
retain their fallback behavior and existing export snapshots stay unchanged.

**Documented exclusion: `block.children`** ([#1106](https://github.com/A11yDevs/acessilia/issues/1106),
D2; maintainer decision of 2026-12-23, recorded in
[#1237](https://github.com/A11yDevs/acessilia/pull/1237)).

- **What is not checked:** the schema declares a block's `children` as an array
  with no constraint on its items, so the export gate accepts any value there.
  Passing the gate is not evidence that nested blocks are valid.
- **Scope:** this field only. A section's `children` are validated as sections.
- **Reason:** constraining the items now could reject documents that are
  exported today.
- **Exit condition:** the 0.4.0 release constrains the items, with a
  compatibility plan. The 0.3.0 release only documents the exclusion; the schema
  does not change.

### Export walker (`docstruct.export.walk`)

Added in 0.5.1 for [#371, E1.6](https://github.com/A11yDevs/acessilia/issues/371).
TXT, HTML, Pandoc AST and Markdown now use this walker in production (E1.7),
following review of the contract in PR #570
([ADR 0022](../../docs/adr/0022-export-walker-contract.md)). Existing exporter
APIs and output remain unchanged. Each format registers its eleven callbacks
and explicit fallback, reusing rendering helpers where policies agree.

| Serializer | Selection retained in E1.7 |
|---|---|
| TXT | First legacy title omitted; current profile filter; custom formula labels apply only at root depth, as before |
| HTML | First legacy title omitted; global profile/link filter between collection and rendering; TOC, table numbering and ID allocation scoped to each document |
| Pandoc AST | First legacy title omitted; no profile filter inside the serializer; DOCX and PDF/UA target behavior retained |
| Markdown | Every heading whose stripped text matches the section title omitted; no profile filter |

Existing single-section/block helpers used by core adapters delegate to the same
visitors. The installed library remains pure with no runtime dependencies.

```python
from docstruct.export.walk import Visitor, walk

visitor = Visitor[str](
    default=lambda block, ctx: block.get("text", ""),
    enter_section=lambda ctx: ctx.data.get("title") or None,
)
parts = list(walk(document, visitor, select=lambda block, ctx: not ctx.is_legacy_title))
```

`walk(document, visitor, select=None)` lazily visits each section in input order:
entry hook, selected blocks, children, exit hook. Document-level metadata is
left to the caller. Selection defaults to all blocks, including legacy titles;
it never prunes children or suppresses section hooks. It applies no profile,
validation or label policy.

`Visitor` requires a callable `default` fallback and accepts optional callbacks
named for the eleven `BLOCK_TYPES`, plus `enter_section` and `leave_section`.
Unknown block types and unset callbacks use `default`. Block callbacks receive
`(block, BlockContext)`; section hooks receive `SectionContext`. Each callback
emits one value, or `None` to emit nothing; empty strings, lists and other falsey
values are retained. The caller aggregates results. Consumer exceptions propagate.

Contexts expose the original section mapping, zero-based sibling-index `path`,
root-relative `depth` (root = 0), and original unfiltered block `index`.
`legacy_title`, `title_alias` and `is_legacy_title` are lazy views of the existing
section helpers, not automatic omission rules. Context fields are frozen, but
the mappings are shared: callbacks and selectors must treat them as read-only.
The walker neither copies nor mutates the document.

### LaTeX Normalization (`docstruct.text.latex`)

Canonical routines for standardizing and cleaning mathematical formulas:
- `strip_latex_delimiters(text)`: Removes enclosing inline (`$...$`, `\(...\)`) and display (`$$...$$`, `\[...\]`) delimiters.
- `normalize_latex(text)`: Standardizes Unicode symbols to ASCII equivalents (e.g., Greek characters, exponents, operators), canonicalizes common macros (such as `\bm` to `\mathbf`, `\bold` to `\mathbf`), and collapses redundant whitespace.
- `wrap_latex(text, display=True)`: Wraps raw LaTeX expressions in standard delimiters (`$$...$$` by default, `$...$` with `display=False`).
- `bare_latex(text)`: Conservative normalization: strips one pair of outer delimiters and collapses whitespace, without rewriting the expression.
- `ensure_math_delimiters(text)`: Wraps text in `$...$` unless it is already delimited by `$` or `\[...\]`.
- `has_latex_markup(text)`: Whether a formula's text is LaTeX (math delimiters, a command, or `^`/`_` applied to a group such as `x^{2}`) or only math characters, as a PDF text layer gives them (`s(t) = s0 + v0t + 1 2 at2`). Bare scripts (`2^8`, `v_0`) and braces alone are not markup: text layers and set notation carry them too.
- `latex_text_agreement(latex, text)`: F1 (0–1) between the letters, digits and math symbols of a LaTeX formula (commands rendered as their glyphs, `\alpha` → α) and of text-layer text, ignoring structure. Unicode scripts and ligatures are folded (`x²` reads as `x2`, like `x^2`), and Portuguese function names match their LaTeX command (`sen x` ↔ `\sin x`, `tg` ↔ `\tan`). It tells a recognition of the same formula from a misread; a single changed symbol barely moves it. `None` means no evidence either way.

### Named Operators (`docstruct.text.named_operators`)

A recognizer may print an operator's name with spaces between its letters (`\operatorname{D o m}`). MathJax keeps the spaces and writes one `<mi>` per letter, so MathCAT reads a product of letters and treats the parenthesis after the last one as multiplication (#546). The module covers the names whose meaning is unambiguous:
- `normalize_named_operators(latex)`: Rewrites a recognized name in its canonical spelling (`\operatorname{D o m}`, `\operatorname{D\,o\,m}`, `\operatorname{dom}` → `\operatorname{Dom}`), so MathML carries one identifier and speech applies the operator ("Dom de"). Spaces and LaTeX spacing commands between the letters are ignored for the lookup. Unknown names are left untouched.
- `speak_named_operators(latex)`: Writes a recognized name in its pt-BR speech form (`\mathop{\text{domínio}}`), so MathCAT says "domínio de". The engine still produces all the speech; this is not a second verbalizer.

The document's text is never rewritten: only the LaTeX sent for MathML and speech goes through these functions. The operator list is conservative (`Dom` only); a name outside it is never given an invented meaning. A bare `Dom(...)`, without `\operatorname`, is also left alone: the letters may be a product. The pt-BR speech form relies on MathCAT applying an `<mtext>` head to its argument, as the pinned engine does; the `math.verbalize` golden file catches an upgrade that changes it.

### MinerU Adapter (`docstruct.adapters.mineru`)

Lightweight parser for MinerU `middle_json` output:
- `clean_mineru_text(lines_or_pieces)`: Preserves line spacing and automatically re-assembles words broken at end of line (e.g., `["impor-", "tant"]` -> `"important"`).
- `format_mineru_block_text(block)`: Formats formulas and tables into canonical text representations (display math wrapped with `$$...$$`, inline math with `$...$`, tables with markdown/HTML).
- `extract_mineru_blocks(middle_json)`: Extracts flattened lists of layout blocks with normalized geometry and content.

### Table AST & Complexity (`docstruct.tables.ast`)

Pure grid analysis and AST conversion:
- `table_ast_from_rows(rows, *, caption=None)`: Builds a canonical body-only `TableAST` from rows of cell text. A blank cell and a row of blank cells stay, because they are grid positions; a row with no cell and an empty table are left out (`None`) (#601). The canonical builder uses this single implementation.
- `table_ast_from_docling_grid(grid_or_cells, caption=None)`: Builds a canonical `TableAST` from Docling grid cells (`start_row_offset_idx`, `start_col_offset_idx`, row and column spans).
- `analyze_table_complexity(table_ast_or_cells)`: Evaluates table complexity returning `TableComplexityMetrics` (`has_spans`, `max_rowspan`, `max_colspan`, `spanned_cell_count`, `is_complex`).

### Reading Order Refinement (`docstruct.geometry.reading_order`)

Topological page reading order optimization:
- `refine_reading_order(blocks)`: Partitions blocks per page, isolates running headers and footers to top and bottom margins, and reconstructs reading flow for multi-column pages (2-column and 3-column gutters separated by full-width banners).

### Fusion (`docstruct.fusion`)

Port of the Tree Differ v2 from PR #98 (Dr.DocBench) as a pure library:

- `merge_blocks(D, M, policy)` — block-level merge of two providers with
  Hungarian text+bbox alignment; provider B (MinerU) provides the reading
  order skeleton; unmatched A blocks are inserted next to their geometric
  nearest neighbor.
- `_hungarian.py` — pure Kuhn-Munkres O(n³) implementation (replaces scipy;
  zero dependencies).
- `noise.py` — decor-tail, running heads, junk filter, region suppression,
  paragraph re-fusion, line-run fusing.
- `FusionPolicy` — frozen dataclass. The defaults are the **production**
  policy: the deterministic capabilities with evidence of gain (or that fix a
  defect) are on, and anything that consumes a model is off. Benchmark presets
  (`drbench_v12`, `drbench_v13`, `drbench_v14`, `drbench_v15`,
  `drbench_best_method`) are named classmethods, never defaults (they were
  overfitted to the dev split).
- `fusion/verse.py`, `fusion/line_numbers.py`, `fusion/flood.py`,
  `fusion/tailjoin.py`, `fusion/repetition.py`, `fusion/page_select.py`,
  `fusion/judge.py`, `fusion/adjudication.py`, `fusion/oracle.py`,
  `fusion/hf_end.py`, `fusion/table_specialist.py` — the deterministic
  Dr.DocBench PR #125 policies, ported as pure functions.
- `text/normalize.py`, `text/norm_fix.py` — text normalization primitives.
- `imaging/policy.py` — pure upscale/orientation decisions (no PIL/cv2).

### Production defaults

| Capability | Default | Why |
|---|---|---|
| `verse_chunk` 300, `verse_kind` records | on | deterministic; keeps real verse whole |
| `line_numbers`, `table_eq`, `norm_text`, `hf_end` | on | deterministic, low risk |
| `tailjoin` end / 50 / 3 / `hdr` | on | the `tj3` rule: Δtune +1.47, Δhold +0.79 |
| `rep_guard`, `blank_pages` | on | fixes degenerate generation loops |
| `upscale`, `orientation` | on | largest isolated gain of the Tele line (Δtune +1.59, Δhold +2.91) |
| `page_judge` | **off** | consumes a model; enable when the Toolbox exposes `document.adjudicate.page` |

Rejected experiments (word_vote, dedup_blocks, medoid, block judge, header
move, dots tables, DeepSeek arbiter, logistic selector, prompt ensemble,
threshold retuning) are **not** in the defaults: they showed Δtune ≤ 0 and
Δhold ≤ 0.

### Dr.DocBench presets

| Preset | Composition | Status |
|---|---|---|
| `drbench_v12` | differ-v12 (calibrated on dev) | named, never default |
| `drbench_v13` | v12 + pic-need-text + formula-text | named, never default |
| `drbench_v14` | v13 + line-numbers + table-eq + verse-chunk 300 | named, never default |
| `drbench_v15` | v14 + page judge + tailjoin `end/50/3/hdr` + rep-guard + hf-end + upscale + orientation | **best within the paper's method** (EvalAI 70.37) |
| `drbench_best_method` | v15 + judge2 thresholds + page swap + blank pages + norm-text | dev best (87.33); **EvalAI 71.01**, the best submission (dev→test gap 16.3 pts) |

`drbench_best_method` exists to make the loop's best method reproducible for
future performance work. It must never become a default: the TEDS gain did not
transfer (dev +5.9 → test +0.2), and the real test gain came from reading order
with the MinerU hybrid-VLM source.

## Development

```bash
pip install -e "libs/docstruct[dev]"
pytest libs/docstruct/tests
```

`tests/test_purity.py` imports every module in an interpreter that refuses `backend`, `acessilia_toolbox` and `acessilia_sdk`, so a change that imports them fails even when they are installed (as they are in the core's CI). `tests/test_infrastructure.py` keeps docstruct off the network, the environment, files and processes (ADR-0017): it refuses the standard library modules, built-ins and `sys` attributes it lists, and fails an import that uses them. The clock, randomness and threads are outside that rule.

## Releases

The Toolbox and other repositories consume a published artifact, not this
directory. `.github/workflows/docstruct-release.yml` publishes a wheel and an
sdist on a GitHub Release when a tag matching the version is pushed:

1. Bump `version` in `libs/docstruct/pyproject.toml` (semantic versioning: a
   change in a public function's behaviour or signature is a major bump while
   the version is below 1.0, a minor one after).
2. Merge, then tag the merged commit:
   `git tag docstruct-v0.2.0 && git push origin docstruct-v0.2.0`.

The workflow refuses a tag that differs from the package version, runs this
suite with only docstruct installed, builds reproducibly from the commit
(`SOURCE_DATE_EPOCH`), imports every module from the installed wheel and
attaches the files with their SHA-256. The release notes carry the pin to copy:

```
acessilia-docstruct @ https://github.com/A11yDevs/acessilia/releases/download/docstruct-v<version>/acessilia_docstruct-<version>-py3-none-any.whl#sha256=<hash>
```

pip verifies the `#sha256=` fragment on download, also when the consumer
installs without a lock file.

### After the release

Check the run and the published files before anyone depends on them:

```bash
gh run list --workflow docstruct-release.yml --limit 1   # then: gh run watch <id>
gh release view docstruct-v<version>                     # the notes carry the pin
gh release download docstruct-v<version> -D /tmp/docstruct-rel
(cd /tmp/docstruct-rel && sha256sum -c SHA256SUMS)       # macOS: shasum -a 256 -c
```

The release is created by the last step, so a failed run publishes nothing. To
retry, delete the tag (`git push --delete origin docstruct-v<version>` and
`git tag -d docstruct-v<version>`), fix it in a PR and tag the new merge commit.
A published version is never replaced: a fix ships as a new version.

### Updating consumers

Publishing does not change any consumer. Each one moves to the new version in
its own PR, replacing the URL and the `#sha256=` with the ones in the release
notes. For the Toolbox, see
[Updating docstruct](https://github.com/A11yDevs/acessilia-toolbox/blob/develop/docs/dev-workflow.md#6-updating-docstruct) in its development workflow.
The core installs this directory from its own checkout (editable in
development, `pip install ./libs/docstruct` in CI and in its image), so it always
runs the code of the same commit and needs no update.
