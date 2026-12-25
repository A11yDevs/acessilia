# Inventory: structural contracts and operational boundaries (#470, phase 1)

You can also read this documentation in **Brazilian Portuguese**: [português brasileiro](operational-boundaries-inventory.pt-br.md)

[#470](https://github.com/A11yDevs/acessilia/issues/470) proposes to make
docstruct the portable structural core of the ecosystem, and to let the SDK
offer deterministic operations and workflows, not only transport. Its phase 1
asks for a diagnosis before any decision. This page records what the code and
the ADRs already settle, and what is still open. It was measured on develop at
8d7465e4 (the Toolbox at the refs in its section below), with an AST scan that includes imports inside functions.
[ADR-0017](../adr/0017-operational-sdk-and-agentic-core.md) takes its
decisions from here. Phase 5 measures what changed, in the
[evaluation](core-sdk-docstruct-evaluation.md).

## What is already decided and enforced

Much of #470 restates [ADR-0002](../adr/0002-component-responsibilities.md),
which is accepted:

| #470 principle | Where it already holds |
|---|---|
| P1, portability (standard library only, guarded optional accelerators) | ADR-0002 table and compliance; `libs/docstruct/tests/test_purity.py` checks that `pyproject.toml` declares no runtime dependency, that every other import is a listed accelerator behind `except ImportError`, and that every module imports in an interpreter that refuses anything outside the standard library. The only accelerator is `rapidfuzz`, in `evaluation/metrics/text_ed.py`. #470's alternative A is therefore already in place. |
| P2, shared structural contracts | [ADR-0007](../adr/0007-manifest-model-and-mathml-conversion.md) and #203: `docstruct.manifest` is the normative document model. The core's and the Toolbox's Pydantic models stay only as the 1.1.0 wire models, checked against `docstruct.manifest.field_specs` in contract tests. |
| P3, independence from infrastructure | **Partly.** The ADR-0002 table states the rule. `test_purity.py` checks dependencies and imports, but it allows the whole standard library: a module that reads `os.environ` or a file when it is imported still passes, as the review of #471 reproduced. **Covered by phase 2 of #470, for ADR-0017's four (network, environment, files, processes):** `test_infrastructure.py` refuses, statically, the standard library modules, built-ins and `sys` attributes it lists, and fails an import that opens a file, reads the environment, creates a socket, starts a process, prints or configures logging. The clock, randomness and threads are not in the rule. |
| Direction of dependencies, no cycles | ADR-0002 already allows **SDK → docstruct**, and offers "in-process access to docstruct's pure algorithms" through the SDK. The SDK's `test_purity.py` keeps its dependencies "within `httpx`, Babel and docstruct". |
| P7, one implementation per structural algorithm | ADR-0002 and #203; `tests/test_docstruct_bridges.py` fails on a new copy of a bridged algorithm. |
| Toolbox does not import the core or the SDK | The Toolbox's `tests/unit/test_architecture.py`. Outside it, `acessilia_sdk` and `backend` appear only in one cross-project test (`tests/cross_project/test_core_storage_outage.py`). |

## What differs between the ADRs and the code

- **The SDK does not use docstruct, and its isolated CI job forbids it.**
  ADR-0002 allows the dependency, but `libs/sdk/pyproject.toml` declares only
  `httpx`. The `SDK alone` job refuses `docstruct` together with `backend`,
  the Toolbox, Agno and FastAPI. If the SDK composes docstruct algorithms
  (#470, P5), the dependency and that job change. **Closed by phase 3 of
  #470:** the formula operation composes `best_effort_clip` and
  `ranked_latex_candidates`, the SDK declares docstruct, and `SDK alone`
  installs it.
- **The Toolbox and the core agree on docstruct by convention only.** Each
  branch of the Toolbox pins the docstruct release wheel by SHA-256, and the
  pins match the core's branches:

  | Branch | Core (`libs/docstruct`) | Toolbox (`pyproject.toml`) |
  |---|---|---|
  | `main` | 0.4.0 (cac215df) | `docstruct-v0.4.0` (e77869be) |
  | `develop` | 0.5.0 (b6ca0ecf) | `docstruct-v0.5.0` (77c7df7c), since acessilia-toolbox db866c60 (2026-11-02) |

  So there is no gap today. But nothing checked that a docstruct release and
  the Toolbox's pin move together, or that the two still agree on the shared
  models: this is #470's P8 risk. **The pin half is checked since phase 2 of
  #470:** `scripts/check_docstruct_pin.py` reads the pin on the paired Toolbox
  branch, checks it against the published release and its wheel's SHA-256,
  and reports a Toolbox behind the newest release for the core's version. It
  warns in pull requests and fails the scheduled monitoring. **The models
  half has shared cases since docstruct 0.5.5:** `docstruct.manifest_cases`
  holds a valid example, changes that break one rule each, and changes that
  must stay valid. The core's contract test and the SDK's manifest reader run
  them against their own models. **The Toolbox does not run them yet:** its
  contract test will adopt them when it pins docstruct 0.5.5, after that
  release is published, and until then the models half stays open.
- **docstruct had no isolated install job.** `test_purity.py` refuses
  non-standard imports in a subprocess, but no CI job installed docstruct alone
  in a clean environment, as `SDK alone` does for the SDK. **Closed by phase 2
  of #470:** the `docstruct alone` job installs it from its wheel, with pytest,
  and runs its suite with no core, SDK, Toolbox or optional accelerator
  (`rapidfuzz`) importable.
- **docstruct's independence from infrastructure was not tested.** See P3
  above. An isolated install job would not catch it either: it needs a test
  that a module does not read the environment or files, open sockets or start
  subprocesses. **Closed by phase 2 of #470**, for what `libs/docstruct/tests/test_infrastructure.py` lists (see P3).

## Structural algorithms: core and docstruct

At `8d7465e4`, 19 module-level functions (`ast.FunctionDef` /
`ast.AsyncFunctionDef` in `tree.body`) shared a name between the core and
docstruct, of which 15 were adapters that call docstruct. After #470 and #612
(#621 removed the five thin wrappers `refine_reading_order`, `_pair_block`,
`_letterhead_groups`, `_recover_empty_lettered_list_items` and
`_implicit_product_variables` in favor of direct docstruct imports; #623/#631
added the `apply_page_routes` and `fuse_extraction_payloads` adapters in
`pipeline/fusion.py`), 14 module-level functions share a name between
`libs/core/src` and `libs/docstruct/src`. 12 are adapters that call docstruct,
so nothing is duplicated there:
- `pipeline/canonical_builder.py` (`_enrich_math_blocks`,
  `build_canonical_document`, `sanitize_canonical_document`),
  `pipeline/validators.py` (`audit_canonical_document`,
  `validate_canonical_document`, `validate_export_profile`,
  `validate_output_text`) and `pipeline/table_ast.py`
  (`linearize_table_for_text`);
- `pipeline/fusion.py`: none left. `fuse_extraction_payloads` went when every
  fusion moved to `document.fusion.candidate@1`, and `apply_page_routes` when
  the routing moved to `document.structure.arrange@1` (#804);
- `is_unstructured_page_placeholder` in the manifest builder;
- `wrap_latex` in `formula_tools.py`.

The rest, with the duplicates already on record:

| Core | docstruct | Finding |
|---|---|---|
| `_table_ast_from_rows` (orchestrator) | `docstruct.tables.ast.table_ast_from_rows` | Near-duplicate with different behaviour: `{"body": []}` against `None` for no rows. Recorded in the orchestrator inventory; merging it is a behaviour decision. **Resolved:** the core uses docstruct's (#470, phase 4); the blank-row contract is pinned in `libs/docstruct/tests/test_table_ast_from_rows.py`, and the core's integration in `libs/core/tests/test_table_ast_from_rows_integration.py`. |
| `_block_kind` (orchestrator) | `docstruct.fusion.convert.classify_kind` | Near-duplicate with different behaviour. Recorded in the orchestrator inventory. |
| `_area` (`libs/core/src/acessilia_core/manifest/slides.py`) | `docstruct.fusion.similarity.area` | The same computation, for a box that is present. **Resolved:** `slides.py` used docstruct's (#470, phase 4) and moved to the Toolbox (#804). |
| `_overlaps`, `_union_area` (`slides.py`) | none | Pure box geometry. **Moved** to `docstruct.geometry.boxes` as `boxes_overlap` and `union_area` (docstruct 0.5.6, #470, phase 4). (docstruct's `_overlaps` compares text spans, not boxes.) |
| `decide` (`planning/toolbox_gate.py`) | `docstruct.fusion.adjudication.decide` | Same name only; unrelated. |
| `_bbox` (`pipeline/elements.py`) | `docstruct.manifest_cases._bbox` | Same name only; `_bbox` in `manifest_cases` is a test-fixture constructor. |
| callout clustering (Toolbox normalization builder) | `docstruct.regions.grouping` | Known deviation of ADR-0002 ([acessilia-toolbox#72](https://github.com/A11yDevs/acessilia-toolbox/issues/72)). |

## Deterministic operations in the core

Under #470's P4, these are mechanisms the core runs with explicit parameters,
next to the policy that decides when and on what. They are candidates for SDK
operations, with the decision part staying in the core:

| Operation | Today | Mechanism (SDK candidate) | Decision (stays in the core) |
|---|---|---|---|
| Formula chain | `_formula_recognition_crop`, `toolbox_math_tools`, the formula enrichment. **The mechanism was an SDK operation** since #470 phase 3, `acessilia_sdk.operations.formula`; that module was removed (#639), and the core's crop calls `pdf.render@3` (the box as `raw_clip`) and its math tools call `math.recognize@2`, `math.convert` and `math.verbalize` through the clients, and the core's own `FormulaCrop` (`pipeline/formula_crop.py`) is the result type the enrichment reads | render a region, then `math.recognize`, `math.convert` and `math.verbalize` in sequence | which formulas, the text-layer agreement gate, the vision fallback, the breaker |
| Page judge | `_render_page_png`, `_judge_page`, `_judge_one_page` (in `libs/core/src/acessilia_core/pipeline/judge.py` since step 6 of #402). **The mechanism was an SDK operation** since #470 phase 4, `acessilia_sdk.operations.page_judge` (#605); that module was removed (#639), and the core's judge calls `pdf.render` and `document.adjudicate.page` through the atomic clients | render a page, then `document.adjudicate.page`, read `pB` | which pages, the render size (144 dpi, longest side at most 1600 pixels), the threshold, whether to swap |
| Dual-provider extraction | `extract_fused` and its client factory (`libs/core/src/acessilia_core/pipeline/fusion.py`). **The mechanism was an SDK operation** since #612; the dual extraction moved to the core (`pipeline/dual_extraction.py`) when the SDK's operations were removed (#639) | two `document.structure.extract` calls (artifact reuse with upload fallback) and one `document.fusion.candidate@1` call for the fusion (#804) | which providers, the artifact/upload policy, logging and the client lifecycle |
| Media inspection | `libs/core/src/acessilia_core/toolbox/media_inspect.py` | `media.inspect` | what a slide deck or a page limit means for the job |
| PDF/UA audit | `libs/core/src/acessilia_core/toolbox/pdf_ua_audit.py` | `pdf.validate.pdf_ua` | what a failed audit does to the job |
| Text spans | `libs/core/src/acessilia_core/toolbox/text_spans.py` | already `ToolboxPdfClient.text_spans_by_page` (#455) | which pages, the per-document cache |
| Pandoc export | `libs/core/src/acessilia_core/export/canonical_export.py` | `document.export.pdf_ua@2`, `document.export.docx@2` | which profile, which formats, how many renders to recover refused math |
| Assembly of the canonical document | `libs/core/src/acessilia_core/pipeline/assembly.py` | `document.canonical.prepare` | which elements, which formula conversions still hold, the sentences it may add, the accepted runtime versions |
| Canonical export (TXT, HTML) | `libs/core/src/acessilia_core/export/canonical_export.py` | `document.export.canonical` | which format, the export gate before the call, the accepted runtime versions |

**Phase 4 outcome (#470).** Two of these are SDK operations, and the core
calls their steps: the formula chain (#504, #507, #509) and the page judge
(#605, #607). Each was a fixed sequence of mechanical steps that the core
used to run itself. The other four are not operations, and stay as they are.
The last column repeats each row's decision from the table above, which stays
in the core, then the plumbing that comes with it:

| Row | The mechanism is already | What stays in the core |
|---|---|---|
| Media inspection | one client method, `ToolboxMediaInspectClient.inspect` (one `media.inspect` call), which also refuses an answer without a document object | **Decision:** what a slide deck or a page limit means for the job. **Plumbing:** whether the step runs (`media_inspect_enabled`), the remote cache choice, the check that the source file exists, the check of a client the caller passes in, the localized log |
| PDF/UA audit | one client method, `ToolboxPdfValidateClient.validate` (one `pdf.validate.pdf_ua` call) | **Decision:** what a failed audit does to the job. **Plumbing:** whether the audit runs (`pdf_validate_enabled`), the remote cache choice, the client's lifetime, the localized log, and `summarize_audit`, the localized e-mail lines of the verdict and the failed rules |
| Text spans | one client method, `ToolboxPdfClient.text_spans_by_page` (#455), which batches the pages into `document.text.spans` calls of at most `TEXT_SPANS_MAX_PAGES` | **Decision:** which pages, the per-document cache |
| Pandoc export | one client method per format, the export clients' `export`; the AST and the search for the refused formulas run in the Toolbox (AEP-0002, task 12A-3) | **Decision:** which profile, which formats, and how many renders a rejected PDF/UA may spend to show its math as literal text, a degradation policy (P6). **Plumbing:** whether a format is enabled, the client's lifetime, writing the file |

An SDK operation for any of them would wrap one client method. It would take
nothing out of the core, and moving what the core keeps would put a decision
or a localized presentation in the SDK, which ADR-0017 rules out.

## Open, for ADR-0017 and its follow-ups

- ~~Which of these operations become SDK operations, and in which order.~~
  Settled by phase 4 of #470: the formula chain and the page judge (see the
  outcome above).
- What docstruct's stable public API is.
- How a docstruct change reaches the Toolbox, and how the two are checked
  against each other.
- Whether the SDK should execute an operational plan contract. #470 lists the
  risk that the SDK becomes a second orchestrator.
