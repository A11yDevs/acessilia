# Inventory: the core's docstruct imports (#735 phase 4, ADR-0028)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](docstruct-import-inventory.pt-br.md)

[ADR-0028](../adr/0028-operational-execution-in-the-toolbox.md) moves all
document computation out of the core's process. Its migration starts with
this inventory: every `docstruct.*` module the core
(`libs/core/src/acessilia_core`) and `backend/` import, classified as
contract, algorithm, validation, policy or operation. The review of the
classification closes which modules stay allowlisted, which is one of the
ADR's open decisions ([#758](https://github.com/A11yDevs/acessilia/issues/758)).

The classification is kept as data in
[`tests/fixtures/docstruct_import_allowlist.json`](../../tests/fixtures/docstruct_import_allowlist.json),
and `tests/test_architecture_layers.py` keeps the code, the data and this page
in step (see [The guard](#the-guard)).

## Summary

Measured on `develop` at `82424b34` with an AST scan that includes imports
inside functions and `import docstruct.x` statements (the guard's scan); the
numbers below are re-measured after #636 removed the core's last direct import
of `docstruct.imaging` (`toolbox/vision_payload` now asks the SDK for the
downscale plan).

- After [#804](https://github.com/A11yDevs/acessilia/issues/804) moved the page
  routing, the ids, the reading order and the slides to
  `document.structure.arrange@1`, every dual-provider fusion to
  `document.fusion.candidate@1`, AEP-0002 tasks 12A-2 and 12B moved TXT and HTML
  to `document.export.canonical@1` and the assembly of the document to
  `document.canonical.prepare@1`, task 12A-4 retired the benchmark Markdown of
  each job, task 12A-3 moved the Pandoc AST of DOCX and PDF/UA to
  `document.export.docx@2` and `document.export.pdf_ua@2`, and task 12B-3 moved
  the document of plain text to `document.canonical.prepare@1`, **26 files** import
  **21 docstruct modules**, and **20 files** import computation. The counts below
  are the earlier ones.
- 43 files import 50 docstruct modules.
- **37 files** import computation (algorithm or operation), measured after
  [#1138](https://github.com/A11yDevs/acessilia/issues/1138) retired the four
  agents without a pipeline caller, and after
  [#1119](https://github.com/A11yDevs/acessilia/issues/1119) moved the layout
  detections and the heading repair into `document.structure.repair@1`, and
  its follow-on moved the heading-gap detection there too
  (`manifest/detectors/layout`, `pipeline/handlers/text` and
  `manifest/builder` import no docstruct algorithm now). ADR-0028 counts 43
  at its revision.
- **6 files** import only contracts, validation or policy:
  - contract only: `export/catalog`, `manifest/document_adapter`,
    `manifest/models`, `manifest/toolbox_fusion_candidate`;
  - validation only: `pipeline/validators`;
  - policy only: `manifest/toolbox_extractor`.
- ADR-0028 counts 46 files at `46f2fe7e`. The same scan finds 50 there, with
  the same files as at `82424b34`: the difference is the counting, and no file
  has started importing docstruct since.

| Class | Modules | What it is | Target |
|---|---|---|---|
| contract | 2 | Interoperability models, messages and schemas | Importable anywhere, until the contracts ADR decides where they live |
| validation | 1 | Checks of a document against a schema or rules | Transitional, pinned: schema validation stays near the interoperability layer; the document audit becomes a capability |
| policy | 0 | Decision rules the core uses to coordinate | None left: the strategic part is in the core (ADR-0029); the algorithms' parameters stay with the Toolbox |
| operation | 4 | Compositions: canonical assembly, export rendering | A composite Toolbox capability, backing a planned action |
| algorithm | 14 | Structural algorithms over document content, and the types internal to them | An atomic Toolbox capability, migrated with the plan method or agent that uses it |

Every class but contract is pinned: each importer and each name it imports
is listed, and the list only shrinks.

## The classification rule

> Mixed modules are classified by their most operational responsibility. A
> module is not classified as contract or policy only because it holds some
> contract or policy symbols: while it also holds document algorithms, it
> stays pinned until the parts are physically separated.

Contract is the only unpinned class, so it is kept narrow: a module is a
contract when two components exchange it, not because it is a pure dataclass
or has no external dependency. The guard fixes the set of contract modules in
the test itself, so widening it is a reviewed change to the test.

## The classes

- **Contract.** Models, constants and messages two components exchange:
  - `docstruct.export.formats.FormatSpec`, the format identity records;
  - `docstruct.manifest`, the normative manifest model (ADR-0007). It is a
    **transitional** contract: it also checks invariants and adapts payloads,
    and it depends on `docstruct.geometry.boxes` (`OrientedBox`) and
    `docstruct.validation` (`Finding`). The contracts ADR separates the
    models and schemas from those algorithms and keeps one source of truth.
- **Validation.** `docstruct.validation`, **transitional** and pinned. It
  holds two different things:
  - `validate_against_schema` checks a document against an interoperability
    schema; it stays near the interoperability layer;
  - `audit_canonical_document` inspects the processed document's structure,
    semantics and accessibility; it becomes a Toolbox capability (for
    example `document.audit.*`).

  The whole module does not get a permanent allowlist.
- **Policy.** Decision rules. None is imported now:
  - `profiles.verbosity_for_mode`, the example ADR-0028 gives, is the core's own
    `acessilia_core.verbosity` since AEP-0002 task 12B-3;
  - `policy.FusionPolicy`, no longer imported since every fusion moved to the
    Toolbox (#804), which mixes workflow policy with the algorithms'
    parameters (see [Strategic policy and operational configuration](#strategic-policy-and-operational-configuration)).
- **Operation.** A composition of algorithms with one document-level result:
  - `canonical`, the canonical builder;
  - the eight `export.*` modules except `formats`. ADR-0028 classifies
    export rendering as computation behind a planned action;
  - `fusion.payload`, multi-provider fusion and page routing.
- **Algorithm.** Everything else: fusion, reading order, geometry, tables,
  text, math, Unicode repair, images and visual text, and the types internal
  to them. This includes three modules that hold some policy or types, by
  the rule above:
  - `docstruct.types`: `Region` carries processing data (`image_bytes`),
    next to `CanonicalBlock`, `BlockPairing`, `OrientationResult` and legacy
    document types. Only the genuinely shared types move to the contracts
    package later;
  - `docstruct.regions.classify`: `region_needs_vision` and
    `region_prompt_key` route a region, but `classify_region` computes over
    geometry, text density and confidence;
  - `docstruct.fusion.judge`: `should_judge` decides whether to ask the VLM
    judge, but `debias`, `p2_from_logprobs` and `decide_pair` normalize
    probabilities, correct bias and compare candidates.

  In each case the computation moves to the Toolbox. The core keeps the
  decision of when to ask for a capability, from the evidence the Toolbox
  returns.

## Strategic policy and operational configuration

`FusionPolicy` holds both kinds of setting:

| Kind | What it decides | Fields, for example |
|---|---|---|
| Workflow policy (core) | Which steps run and which evidence to ask for | `page_judge` (ask the VLM judge), `text_pick` (whose text to prefer), `upscale`, `orientation_reinfer` |
| Operational configuration (Toolbox) | How an algorithm runs | `align_tau`, `align_lambda`, `xycut_min_balance`, `tailjoin_k`, `rep_max_n`, the `pic_*` and `merge_*` calibration |

Moving the whole class into the core would make the core depend on the
Toolbox's internal parameters. The strategic policy belongs to the core
(ADR-0029); the algorithms' parameters stay with the Toolbox, behind the
capabilities. Until the class is split physically, with compatibility kept
during the migration, it stays pinned to its current importers.

## Mixed modules

By the classification rule, a module has one class: the most operational of
its parts. Some modules also carry vocabulary or types that are contracts in
nature; the contracts ADR decides whether those move to a contracts package:

- `docstruct.placeholders`: `UNSTRUCTURED_PAGE_FLAG` and
  `UNSTRUCTURED_PAGE_LABEL` are vocabulary; `has_meaningful_text`,
  `is_mostly_visual` and `is_placeholder_visual` are algorithms.
- `docstruct.geometry`: `OrientedBox` and `ReadingItem` are types (the core
  imports only `OrientedBox` since #804);
  `order_reading_items`, `reading_role`, `union` and `is_bottom_left` are
  algorithms.
- `docstruct.geometry.boxes`: `PageBox` is a type; the rest are algorithms.
- `docstruct.tables.ast`: `TABLE_SECTIONS` and the `MSG_TABLE_TEXT_*` messages
  are vocabulary; the AST builders and the linearization are algorithms.
- `docstruct.fusion.judge` and `docstruct.regions.classify`: see the
  algorithm class above.
- `docstruct.fusion.types` is **not** a contract: its docstring says it is
  internal to the fuser and not a stable public API.

## Where the computation is

The importers group by the part of the core that runs the computation. This
is the order the migration can follow, per plan method or agent (ADR-0028):

| Part of the core | Files | What moves |
|---|---|---|
| Operational agents (`agents/*`) | fusion, vision, prompt tools, output schemas | Fusion, reading order, repetition guard. They move with the agents classified as operational (#735, the agents row) |
| Plan-method handlers (`pipeline/handlers/*`) | text, content, formula, structure, order, rescue, unicode repair, inspection, fusion, judge | One capability per method, the per-method migration of ADR-0028 |
| Enrichment (`pipeline/enrichment/*`) | common, formulas, inline math, pictures, tables | Image clipping, formula and inline math, picture context, table recovery. These are also the semantic stages ADR-0029 plans |
| Delivered document | `pipeline/canonical_builder`, `pipeline/delivery`, `pipeline/elements`, `pipeline/formula_conversions`, `pipeline/obligations` | The assembly of a run's document is a `document.canonical.prepare@1` call since AEP-0002 task 12B. So is the document built from plain text, for scripts, since task 12B-3. Left: the joined text of the pages, and the document's variables during the plan |
| Accessible export (`export/*`) | exporters, Pandoc exporter, markers, catalog | The audit filter and the markers, applied before the export. TXT and HTML are `document.export.canonical@1` calls; DOCX and PDF/UA are `document.export.docx@2` and `document.export.pdf_ua@2` calls |
| Manifest construction (`manifest/*`) | builder, layout and text detectors | Formula fields and the unstructured-page marks while building the manifest; the page routing, ids, reading order, slides and heading gaps are one `document.structure.arrange@1` call since #804; the layout detections (XY-cut order, tail join, verse, marginal line numbers) and the heading repair are `document.structure.repair@1` calls since #1119 |
| Coordination and boundary | `pipeline/fusion`, `pipeline/secondary`, `pipeline/toolbox`, `pipeline/judge`, `manifest/toolbox_extractor` | Region clipping and the judge's threshold; the fusion is `document.fusion.candidate@1` and the page routing is part of `document.structure.arrange@1` |
| Compatibility shims | `pipeline/validators` | Translates the findings of `docstruct.validation`. `formula_tools` keeps no docstruct name since task 12E |

## Modules
| Module | Class | Names the core imports | Importers |
|---|---|---|---|
| `docstruct.export.formats` | contract | `FormatSpec` | `export/catalog` |
| `docstruct.manifest` | contract | `MSG_CHAR_RANGE_REVERSED`, `MSG_DUPLICATE_ELEMENT_IDS`, `MSG_DUPLICATE_PAGE_NUMBERS`, `MSG_ELEMENT_UNKNOWN_PAGE`, `MSG_PAGE_DUPLICATE_ELEMENT_IDS`, `MSG_PAGE_UNKNOWN_ELEMENTS`, `MSG_PARENT_CYCLE`, `MSG_PARENT_REF_MISMATCH`, `MSG_PROVENANCE_UNKNOWN_PAGE`, `MSG_SELF_PARENT`, `MSG_UNKNOWN_PARENT`, `StructuredDocument`, `document_invariant_findings`, `structured_document_from_payload`, `structured_document_to_payload` | `manifest/document_adapter`, `manifest/models` |
| `docstruct.validation` | validation | module, `audit_canonical_document`, `validate_against_schema` | `export/pandoc_exporter`, `pipeline/validators` |
| `docstruct.canonical` | operation | `sanitize_canonical_document` | `pipeline/canonical_builder` (`ToolboxMathEnricher` no longer derives from `MathEnricher`, since the Toolbox runs the enrichment) |
| `docstruct.export.filters` | operation | `strip_internal_audit_blocks` | `export/pandoc_exporter` |
| `docstruct.export.markers` | operation | `wrap_object_markers` | `export/markers` |
| `docstruct.export.page_text` | operation | `pages_text` | `pipeline/payload` |
| `docstruct.data_uri` | algorithm | `decode_data_uri` | `pipeline/enrichment/common` |
| `docstruct.fusion.repetition` | algorithm | `collapse` | `agents/vision_agent` |
| `docstruct.fusion.verse` | algorithm | `split_box_rows` | `pipeline/handlers/structure` (`manifest/detectors/layout` dropped `verse_blocks` when verse detection moved to `document.structure.repair@1`, #1119; `split_box_rows` stays with the Core's own manifest split; `agents/fusion_agent` was the last caller of `verse_blocks` and was retired, #1137) |
| `docstruct.geometry` | algorithm | `OrientedBox` | `manifest/detectors/types`, `pipeline/elements` (`pipeline/secondary` dropped `OrientedBox` with its box pairing, #1130) |
| `docstruct.geometry.boxes` | algorithm | `PageBox`, `best_effort_clip` | `pipeline/enrichment/common`, `pipeline/toolbox` (`pipeline/enrichment/inline_math` dropped `holds_point` when inline math marking moved to `document.math.mark_inline@1`, #1132; `pipeline/handlers/unicode_repair` dropped `downward_edges` when its negation-overlay host-finding moved to `document.text.repair_unicode@1`, #1118) |
| `docstruct.placeholders` | algorithm | `UNSTRUCTURED_PAGE_FLAG`, `UNSTRUCTURED_PAGE_LABEL`, `has_meaningful_text`, `is_mostly_visual`, `is_placeholder_visual`, `is_unstructured_page_placeholder` | `manifest/builder`, `pipeline/enrichment/pictures`, `pipeline/handlers/content` |
| `docstruct.tables.ast` | algorithm | `raw_rows_from_table_ast` | `manifest/detectors/text`, `pipeline/handlers/content` (`pipeline/table_ast` went with AEP-0002 task 12B-3; `pipeline/enrichment/inline_math` dropped `TABLE_SECTIONS` when inline math marking moved to `document.math.mark_inline@1`, #1132; `pipeline/enrichment/tables` dropped `raw_rows_from_table_ast`, `table_ast_column_count` and `table_ast_from_rows` when the table enrichment moved to `document.table.normalize@1`, #1135; `pipeline/handlers/unicode_repair` dropped `TABLE_SECTIONS` when table-cell repair moved to `document.text.repair_unicode@1`, #1118; `pipeline/handlers/fusion` dropped `analyze_table_complexity` when `table_select` moved to `document.fusion.compare@1`, #1130; `pipeline/handlers/content` dropped `linearize_table_for_text` when the pandoc validation moved to `document.table.normalize@1`, #1135) |
| `docstruct.tables.structured` | algorithm | `table_ast_has_structured_content` | `pipeline/elements` (`agents/output_schemas` dropped `table_ast_from_structured_rows` with `DataOutput.table_ast()` when the reading normalization moved to `document.table.normalize@1`, #1135) |
| `docstruct.text.equations` | algorithm | `preserve_equation_number`, `split_equation_number` | `manifest/builder`, `pipeline/enrichment/formulas` (`pipeline/enrichment/formulas` keeps both: `math.recognize@2` separates the equation number in the recognition path and reports it in the recognition document, while `preserve_equation_number` keeps a source label that wins over the recognized one and the vision fallback's own comparison still splits the reading before agreeing with the text layer, #1131) |
| `docstruct.text.implicit_products` | algorithm | `implicit_product_variables`, `mark_implicit_products` | `pipeline/formula_conversions` |
| `docstruct.text.latex` | algorithm | `bare_latex`, `has_latex_markup`, `latex_text_agreement` | `manifest/builder`, `pipeline/enrichment/formulas`, `pipeline/handlers/inspection`, `pipeline/obligations` (`manifest/detectors/text` dropped `normalize_latex` when `normalize-formula-detected` was removed, #1111; `pipeline/formula_conversions` dropped `bare_latex` when `math.convert@2`/`math.verbalize@2` absorbed wire preparation, #1112; `pipeline/handlers/unicode_repair` dropped `has_latex_markup` when its negation-overlay host check moved to `document.text.repair_unicode@1`, #1118; `agents/fusion_agent` was the last caller of `normalize_latex` and was retired, #1137; `pipeline/enrichment/formulas` dropped the recognition's use of `latex_text_agreement` when `math.recognize@2` scored each candidate against the text-layer hint itself, and keeps it for the vision fallback's own comparison, #1131) |
| `docstruct.text.negation_overlay` | algorithm | `is_detached_overlay` | `pipeline/enrichment/inline_math` (target discovery: the detached slashes sent to `document.math.mark_inline@1` as overlay candidates, #1132); `pipeline/handlers/unicode_repair` dropped `compose_in_grid`/`compose_in_text`/`is_detached_overlay` when negation-overlay resolution moved to `document.text.repair_unicode@1`, #1118 |
| `docstruct.text.math_spans` | algorithm | `block_prose`, `inline_math_sources` | `pipeline/formula_conversions` |
| `docstruct.visual_text` | algorithm | `bound_surrounding_items`, `is_document_artifact`, `is_scene_artifact` | `agents/prompt_tools`, `pipeline/enrichment/pictures` (`pipeline/enrichment/pictures` dropped `TextOwnership`, `analyze_visual_text_ownership`, `collect_picture_context` and `deduplicate_picture_description` when the ownership, the picture context and the deduplication moved to `document.visual.context@1`, #1135) |

## What stays in 0.3.0, and why

AEP-0002 task 12E went through every use left. Those without a function went
away. On 2026-12-25 the maintainer accepted that the others stay in the Core in
0.3.0, each with its reason. The kinds are:

- **decision**: a predicate the Core reads to choose what to ask, or to accept a step;
- **request** and **answer**: preparing a call, or reading what came back;
- **check**: the validation of the document before the export;
- **computation**: content is computed or changed here, and no current
  capability does it for this case. These are accepted as an exception for 0.3.0
  and are the first to move when a capability covers them.

The list is a ceiling, not a permission: a new use fails the guard.

| Function | Used by | Kind | Why it stays |
|---|---|---|---|
| `canonical.sanitize_canonical_document` | `export/pandoc_exporter`, through `pipeline/canonical_builder` | request | Normalizes the document before the Core's check and the export request. The Toolbox applies the same rule and it is idempotent. |
| `export.filters.strip_internal_audit_blocks` | `export/pandoc_exporter` | check | Gives the profile check the blocks the format will have. The file comes from the Toolbox, which filters again. |
| `export.markers.wrap_object_markers` | `export/markers` | computation | Encloses the objects in the markers the job asked for, before the export request. |
| `export.page_text.pages_text` | `pipeline/payload` | answer | Joins the text of the assembled pages for the cache entry and for the refusal of an empty document. No delivered file is read from it. |
| `data_uri.decode_data_uri` | `pipeline/enrichment/common` | request | Decodes the image an extraction embedded, to send it to the vision model. |
| `fusion.repetition.collapse` | `agents/vision_agent` | computation | Cuts the repetition of a model answer that was truncated, when the Core salvages it. The Toolbox has `document.text.guard_repetition@1`, but it is deprecated. |
| `fusion.verse.split_box_rows` | `pipeline/handlers/structure` | computation | Divides the box of an element the Core splits in the manifest, in proportion to its lines. |
| `geometry.OrientedBox` | `manifest/detectors/types`, `pipeline/elements` | request | Turns a box into page fractions, the unit the requests and the comparisons use. |
| `geometry.boxes.PageBox` | `pipeline/toolbox` | request | The type of a box, in an annotation only. |
| `geometry.boxes.best_effort_clip` | `pipeline/enrichment/common`, `pipeline/toolbox` | request | Says whether a box can be sent to `pdf.render` and with which origin. The Toolbox cuts. |
| `placeholders.UNSTRUCTURED_PAGE_FLAG` | `manifest/builder` | decision | Marks a page without structure in the manifest. |
| `placeholders.UNSTRUCTURED_PAGE_LABEL` | `manifest/builder` | decision | The label of the same mark. |
| `placeholders.is_unstructured_page_placeholder` | `manifest/builder` | decision | Reads that mark, to plan a page inspection. |
| `placeholders.is_mostly_visual` | `pipeline/enrichment/pictures` | decision | Chooses which elements to describe when the document has no picture. |
| `placeholders.is_placeholder_visual` | `pipeline/enrichment/pictures` | decision | The same choice, for each element. |
| `placeholders.has_meaningful_text` | `pipeline/handlers/content` | decision | Whether a picture is already described, so the step is accepted. |
| `tables.ast.raw_rows_from_table_ast` | `manifest/detectors/text`, `pipeline/handlers/content` | decision | Reads a table's cells to find text to repair and to see that the table is not blank. |
| `tables.structured.table_ast_has_structured_content` | `pipeline/elements` | decision | Whether a table still needs a reading. |
| `text.equations.preserve_equation_number` | `manifest/builder`, `pipeline/enrichment/formulas` | computation | Moves the number of an equation from its text to its metadata; the source's label wins. |
| `text.equations.split_equation_number` | `pipeline/enrichment/formulas` | computation | Leaves the number out of the comparison with the text layer. |
| `text.implicit_products.implicit_product_variables` | `pipeline/formula_conversions` | computation | The letters used as variables, needed during the plan, before the assembly gives the document's. |
| `text.implicit_products.mark_implicit_products` | `pipeline/formula_conversions` | computation | Marks the products in the LaTeX sent to `math.convert` and `math.verbalize`, and tells which conversions are stale (ADR-0036). |
| `text.latex.bare_latex` | `pipeline/enrichment/formulas`, `pipeline/handlers/inspection`, `pipeline/obligations` | answer | Strips the delimiters of a model's formula, and shows whether a formula has any content. |
| `text.latex.has_latex_markup` | `manifest/builder` | decision | Whether a formula already is LaTeX, or has to be recognized. |
| `text.latex.latex_text_agreement` | `pipeline/enrichment/formulas` | computation | Scores the vision model's formula against the text layer. `math.recognize@2` scores its own candidates only. |
| `text.math_spans.block_prose` | `pipeline/formula_conversions` | decision | The texts of a table that may hold a formula. |
| `text.math_spans.inline_math_sources` | `pipeline/formula_conversions` | decision | Whether an element carries a formula inside a sentence. |
| `text.negation_overlay.is_detached_overlay` | `pipeline/enrichment/inline_math` | decision | Finds the loose negation slashes to send to `document.math.mark_inline@1`. |
| `validation.validate_against_schema` | `export/pandoc_exporter` | check | The schema check before the export (ADR-0026). |
| `validation.audit_canonical_document` | `pipeline/validators` | check | The audit that refuses a document before any file (ADR-0026). |
| `validation.validate_canonical_document` | `pipeline/validators` | check | The check of the document's structure. |
| `validation.validate_export_profile` | `pipeline/validators` | check | The check of the blocks a format accepts. |
| `validation.validate_output_text` | `pipeline/validators` | check | The check of a text output. |
| `validation.MSG_INCONSISTENT_CODE_INDENT` | `pipeline/validators` | check | The finding behind a warning to the reader. |
| `validation.MSG_TABLE_AST_WIDTH_INCONSISTENT` | `pipeline/validators` | check | The finding behind a warning to the reader. |
| `visual_text.bound_surrounding_items` | `agents/prompt_tools` | request | Limits the page text that goes in a prompt. |
| `visual_text.is_document_artifact` | `pipeline/enrichment/pictures` | decision | Reads the `media.inspect` answer: a document page, or not. |
| `visual_text.is_scene_artifact` | `pipeline/enrichment/pictures` | decision | The same, for a photo. |

### When each computation leaves

The maintainer owns these exceptions, and [#1305](https://github.com/A11yDevs/acessilia/issues/1305)
tracks them. A **computation** without a condition here fails the guard.

| Function | Leaves when |
|---|---|
| `export.markers.wrap_object_markers` | The Toolbox's assembly or export takes the job's choice of markers. |
| `fusion.repetition.collapse` | A Toolbox operation cuts the repetition of a salvaged answer, or the salvage is retired. The existing capability is deprecated: whether it returns is decided first. |
| `fusion.verse.split_box_rows` | A Toolbox structure operation splits the element and returns the boxes. |
| `text.equations.preserve_equation_number` | The extraction returns the number apart from the formula. |
| `text.equations.split_equation_number` | The same, or the comparison with the text layer leaves. |
| `text.implicit_products.implicit_product_variables` | `math.convert` and `math.verbalize` take the document's variables. |
| `text.implicit_products.mark_implicit_products` | `math.convert` and `math.verbalize` mark the products themselves. |
| `text.latex.latex_text_agreement` | A Toolbox operation scores a formula it did not recognize, or the vision reading of formulas is retired. |

## The SDK, for information

The SDK imports two docstruct modules, one of them computational -- the "5" in
#735's indicators, now at one:

- `docstruct.manifest` (contract), in `toolbox/results/layout`;
- `docstruct.imaging`, in `toolbox/clients/pdf`.

`operations/fusion` and `operations/formula` also imported docstruct until #1136
and were removed with the `operations` package (#639). The core's `extract_fused`
runs the two extractions with its own `extract_dual_payloads` and asks
`document.fusion.candidate@1` for the fusion (#804): the Core has no local fusion.

Its operations move with the operational runtime to the Toolbox (#735
phase 1, ADR-0028). The SDK's own `tests/test_purity.py` guards its
dependencies, so this page does not pin them.

## The guard

The tests in `tests/test_architecture_layers.py` read the fixture:

- **Classified and pinned.** Every docstruct module the core or `backend/`
  imports must be in the fixture. A contract module may be imported by any
  file. Every other module lists the files that import it and the names each
  file imports. For `import docstruct.x as m`, the names are the `m.attr` the
  file reads, and `*` marks any other use of `m`. A new file, or a new name in
  an existing import, fails: it calls a Toolbox capability instead.
- **Only shrinks.** A module, file or name no longer imported fails until it
  is removed, so each migration removes its lines from the fixture, and a
  module's last importer removes its row from this page.
- **Closed classes.** The classes are the five above, and the set of
  contract modules is fixed in the test: reclassifying a computational module
  as contract changes the test, not only the fixture.
- **The guard's own cases.** Synthetic tests check a new name in an existing
  import, a new importer, an unclassified module, obsolete pins and the
  resolution of module aliases.
- **In step with this page.** The module rows in the table above, in both
  languages, must be the fixture's modules.
- **A reason for each use.** Every pinned name must have its row in "What stays in
  0.3.0, and why", in both languages, and no row may outlive its pin.

### Dynamic access: `*`

A module that reads its docstruct module dynamically, with `getattr(module,
name)`, is pinned as `*`, which does not restrict the attributes it reads. No
module does so since AEP-0002 task 12B-3, and the guard refuses a new `*` like
any other new pin.

### Between commits

The tests compare the code with the fixture, so a pull request that changes
both together would still pass them. The `docstruct allowlist` workflow
([#764](https://github.com/A11yDevs/acessilia/issues/764)) also compares the
fixture with the base branch's (`scripts/check_docstruct_allowlist.py`). It
fails when a pull request adds a module, an importer or a name, or
reclassifies a module as contract. Replacing a `*` with names, removals and
moves between pinned classes pass. It fails closed: a base ref that does not
resolve, or a base fixture that cannot be read, fails the check. Only a base
commit that provably has no fixture has nothing to compare.

The same check compares `tests/fixtures/preparation_docstruct_pending.json`, the
Docstruct calls the Core still makes before its first plan (#804). A new
`(caller, function)` pair fails it, even when another one leaves.

### Exceptions

A new pin is an architectural decision, not a review shortcut. The
`architecture-exception` label turns the check's failure into a warning; it
does not replace the architectural review. A pull request that uses it:

- links the ADR or decision issue that authorizes the exception;
- names the modules, files and names it adds;
- says whether the exception is temporary or permanent, why, and when it is
  removed if temporary;
- is approved by a maintainer responsible for the architecture.

CODEOWNERS or an automated check of the approval may enforce this later.

## Indicators

The baseline of this inventory, for #735 to follow as the migration
progresses:

| Indicator | Baseline (`82424b34`) | Target |
|---|---|---|
| docstruct modules imported directly | 57 | only the contract modules |
| Files importing computation (algorithm or operation) | 45 | 0 |
| Pinned `*` exceptions | 2 | 0 |
| Imports outside the allowlist | 0 | 0 |
| New exceptions without an architectural decision | 0 | 0 |

## How a migration shrinks the allowlist

Each migration, per plan method or agent (ADR-0028):

1. provides an equivalent Toolbox capability;
2. replaces the local computation with a call through the core SDK;
3. keeps the contracts and the functional equivalence;
4. adds a differential regression test;
5. removes the obsolete files and names from the fixture, and a module's row
   from this page when its last importer goes;
6. re-measures the summary above, which follows the code; the indicators keep
   their `82424b34` baseline.

A capability follows the semantics of the plan methods and agents. Not every
utility function becomes a remote call: low-level algorithms are composed
inside the Toolbox runtime, which keeps latency down and the PDDL planning
simple.

## Still open

The classification itself was settled in the review of #760. These remain:

- **Physical splits.** When `docstruct.validation` (schema validation and
  document audit), `FusionPolicy` (workflow policy and operational
  configuration), `docstruct.fusion.judge` and `docstruct.regions.classify`
  are split, and in which pull requests.
- **Vocabulary and the manifest.** Which types and vocabulary of the mixed
  modules and of `docstruct.manifest` go to the contracts package that the
  contracts ADR evaluates.
- **Shims.** Are the two compatibility shims removed with their last
  caller, or earlier?
