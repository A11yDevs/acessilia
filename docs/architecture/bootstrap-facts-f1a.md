# Bootstrap facts: structural identity, order and heading gaps (#804, F1a)

Between the extraction and the obligations the Core computes nothing about the
document. It asks `document.structure.arrange@1` once and builds the manifest
from the answer. This page records the reference point of the facts, what moved,
and what the Core keeps.

An earlier revision of this page described a preparation: a reader of optional
`bootstrap_facts` in the extraction envelope, with a local computation behind
it. No Toolbox ever published those facts, and the envelope describes the
document before routing and layout, so the reader and its guards were removed
with the local computation (findings RV-01 to RV-03 of
[#1104](https://github.com/A11yDevs/acessilia/pull/1104) no longer have a place
to happen).

## Reference point (#1106, D1)

`reading_order` and `heading_gaps` describe the **final document, after** page
routing, the split into slides and the other layout passes. This is D-F2-5,
ratified by the maintainer on 2026-12-08 (cited as ratified in
[#1117](https://github.com/A11yDevs/acessilia/issues/1117)) and confirmed on
2026-12-23, recorded in [#1237](https://github.com/A11yDevs/acessilia/pull/1237).
The arrangement returns the final document and its facts together, so there is no
later pass that could make them stale.

## The call

`manifest/toolbox_structure_arrange.py` makes it inside the `manifest` phase,
called by `InformationalStructuralAgent.process` after the extraction.

| Sent | From |
| --- | --- |
| The extracted pages and elements, as received | the extraction |
| The secondary provider's pages and elements, and the router's page evidence | the dual extraction, when `FUSION_APPLY_PAGE_ROUTES` is on |
| `refine_reading_order` | always true in a run |
| The slide options, the file stem and the two slide headings, translated for the run's locale | the run's configuration, in a presentation only |

What used to run in the Core and now runs behind the capability:

| Removed from the Core | What it did |
| --- | --- |
| `pipeline/fusion.py::apply_page_routes` | took the routed pages from the secondary provider |
| `normalize_element_ids` in `manifest/builder.py` | gave every element a usable id |
| `_refine_reading_order` in `manifest/builder.py` | ordered and renumbered the elements |
| `manifest/slides.py` | structured a presentation slide by slide |
| `manifest/toolbox_bootstrap_facts.py` | read the facts that never came |

`detect_heading_gaps` of `document.structure.repair@1` is no longer asked while
the manifest is built. It still answers for a document that changed since, when
the rescue of a lost block restores an element (RV-06).

## What the Core keeps

- **The decisions.** The options above, the routes (the router's evidence is
  computed with the fusion), and every observation, obligation and method.
- **The verification.** Before anything is adopted or written, the answer must
  name the contract and the composition this Core was checked against, carry the
  digest of the request and of its own document, satisfy the manifest model, and
  hold together: references, page membership, counts, reading order, heading
  gaps and page routing. A gap must carry the levels of its heading and of the
  heading before it. The routing must be the one the request decided: the pages
  whose `stats.route` is `mineru` and where the secondary has elements, with
  their mark, the primary elements they replaced, and the secondary's elements
  in the document. Anything else is `ToolboxProviderOutputInvalid`.
- **The secondary extraction's file.** `secondary-<sha>.json` keeps its format.
  The answer's replaced primary elements must be the ones the Core sent.
- **The equation number of a formula the vision model reads,** which
  `document.visual.context@1` separates since #1305.

## The closed list before the first plan

`acessilia_core.planning.preparation` holds the only capabilities a run may
execute before its first plan, and `tests/test_preparation_guard.py` runs the
whole pipeline up to that point to check it:

| Capability | Allowed requests |
| --- | --- |
| `media.inspect`, `document.fusion.candidate`, `document.structure.arrange` | any of version 1 |
| `document.structure.extract` | only the source, language, provider, version and cache option; `docling` or `mineru` as the provider; no provider parameters, which could ask for recognition |
| `document.structure.repair` | `dry_run: true`, for `chunk_verse`, `extract_line_numbers`, `join_tail` and `xycut_order` |
| `document.text.repair_unicode` | `mode: detect` |
| `document.visual.context` | `operation: analyze_ownership` |

`nougat`, `teleocr` and `mineru-hyb` transcribe the page with a model, so they
need a plan. The Core refuses them when it runs, before it sends anything
(`EXTRACTION_PROVIDERS` in `acessilia_core/config.py`), whoever built its
`CoreConfig`. The service applies the same list to `TOOLBOX_PROVIDER` and
`FUSION_SECONDARY_PROVIDER` and does not start with another provider. The OCR of a
scanned page by `docling` or `mineru` is allowed: without it there is no original
text.

**Accepted exception: formulas in MinerU.** Its `basic` tier recognizes formulas
while it runs, and the Toolbox has no switch for that step. The maintainer decided
to keep the provider (A11yDevs/acessilia-toolbox#354), so for MinerU the rule is
about what comes back. The Toolbox returns a block-level formula as a region
without its LaTeX, and recognizing it takes a plan. A formula inside a sentence
keeps its LaTeX: without it the sentence would lose part of the original, and it
has no region of its own to be recognized later. Docling has no such exception:
the Toolbox asks it not to recognize. The exception ends when MinerU can run
without recognizing formulas, or when a formula inside a sentence has a region of
its own to be recognized after the plan. It is reviewed at every change of the
MinerU version.

Every request must name version 1 of its contract. Another version, a new
operation, or a value of another type (`dry_run: 1`) is refused until the list is
reviewed.

A durable submission (`:submit`) follows the same rules as a call. Reads,
uploading the source and cancelling an operation execute nothing and are
allowed; any other request fails. A model call fails.

A Docstruct call in the Core, the SDK or the service fails too, unless its module
only holds a contract or the call is in
`tests/fixtures/preparation_docstruct_pending.json`. The caller is the nearest
frame of the product, past any library frame. A function handed to a thread or to
the event loop has no such frame: it is reported as `<offloaded>`, which is never
a pending call. The pending list names each caller and the task that removes it,
and only shrinks: `scripts/check_docstruct_allowlist.py` compares its
`(caller, function)` pairs with the base branch's.

Detecting is not adopting. A `dry_run` uses the engine that repairs, and its
answer is evidence of a need. Applying a correction takes a plan.

The rule for a new entry: before the plan only what obtains or represents the
original content is allowed. Recognizing, describing, correcting or judging
content takes a plan.

### What the guard does not prove

- It is a test, not a barrier at run time.
- It checks what the Core sends, not the options a provider runs with. The
  Toolbox merges each provider's own configuration into a request without
  parameters, so Docling's `do_formula_enrichment`, `pipeline` and `vlm_engine`
  could turn recognition on there, and MinerU's `formula_enable` could return the
  LaTeX of block-level formulas. The Toolbox's
  published configuration (`providers-config.yaml`) sets none of them for the
  extraction. Whether a deployment keeps it so is an operational check. The Core
  must not learn those options: qualifying a provider's profile for this phase
  belongs to the Toolbox.
- It covers a new job, a job with the service's journal and checkpoints, its
  recovery and its resume, on a fake Toolbox. No capability of this phase is
  submitted durably today; the guard is checked with the SDK's durable client.
- It does not see a Docstruct function run in another process.

## Failure and resume

There is no local fallback (ADR-0032, MG-07). A refused, cancelled, unavailable
or invalid call ends the job with a typed error that names
`document.structure.arrange`.

The call has one journal row per distinct request: the slot derives from the
request's digest. The same request finds its operation again. A request that
changed, because the slide options did, is another operation, which an automatic
recovery does not admit:

| The job stops | What the resume does |
| --- | --- |
| before the call | a resume by the user calls it; an automatic recovery suspends with `journal_correlation_unavailable`, because it never admits new work |
| during the call | the row stays `unresolved`; an automatic recovery reads the retained result or suspends |
| after the answer, before the checkpoint | an automatic recovery reads the retained result; nothing runs again |
| after the `manifest` checkpoint | the saved manifest is used as it is, without a call |

The first row is a change. An automatic recovery that found only the extraction
in the journal used to rebuild the manifest locally and suspend later, at the
first call it could not recover. It now suspends before the manifest.

A checkpoint written before this change stays valid. The capability's default
provider gives the same manifest, so `run_identity.IMPLICIT_PROVIDERS` leaves it
out of the identities; any other provider takes part in them.

## Declared differences

- An extraction whose element ids are integers is refused as invalid input. The
  Core used to turn them into strings.
- A presentation whose file name is only an extension (`.pdf`) and whose first
  slide has no title gets that name as its title, instead of an empty one.

## Guards

- `libs/core/tests/test_structure_arrange_consumer.py`: the request, one call,
  each invalid answer, failure without a local arrangement, the secondary file
  and the journal.
- `libs/core/tests/test_structure_arrange_identity.py` and
  `tests/test_structure_arrange_journal.py`: the stored identities and the
  journal's rows.
- `libs/core/tests/test_structure_arrange_stand_in.py`: the suite's stand-in
  against answers recorded from the Toolbox.
- `libs/core/tests/test_manifest_characterization.py`,
  `test_manifest_slides_characterization.py` and `tests/test_slides.py`: the
  whole manifest.
- `tests/test_preparation_guard.py`: the closed list.
- `tests/test_core_process_recovery.py`, `tests/test_automatic_recovery.py` and
  `tests/test_differential_resume.py`: a killed, recovered and resumed job.
