# Bootstrap facts: structural identity, order and heading gaps (#804, F1a)

This slice of [#804](https://github.com/A11yDevs/acessilia/issues/804) MG-01
characterizes the bootstrap builder's local document computation and
prepares Core's consumer side for a Toolbox capability that is not published
yet. **The migration is not complete.** This document, the guards it
describes and the `acessilia_core.manifest.toolbox_bootstrap_facts` module
are the Core-side half of F1a; the Toolbox counterpart (extending
`document.structure.extract@1`, or a successor, to emit the facts below) is
tracked separately and is a blocked dependency of this slice's acceptance.
Reviewed baselines: Core `4aad66cf6d316625e0d5eacc3c9854b5a650777e` (develop,
includes merged #1102/#1103), Toolbox `9043b0b30f192339277468e410389829af01526c`
(the #804 review baseline).

## Inventory

| Symbol | File:line (reviewed baseline) | What it computes | Classification |
| --- | --- | --- | --- |
| `docstruct.fusion.payload.normalize_element_ids`, called from `_prepare_manifest_data` | `libs/core/src/acessilia_core/manifest/builder.py:318` (pre-change) | Fills a usable id on every element missing one and rebuilds each page's `element_ids` from the final elements. Structural identity. | Pure `docstruct` document computation, called directly by Core. ADR-0032 reserves this to the Toolbox. |
| `docstruct.geometry.order_reading_items`/`reading_role`, called from `_refine_reading_order` | `libs/core/src/acessilia_core/manifest/builder.py:482-508` (pre-change) | Orders elements by page, role (header/footer/body/group) and box position; renumbers `reading_order` from 1. Runs only when the caller requested `refine_reading_order=True` (an optional layout). | Pure `docstruct` document computation, called directly by Core. |
| `docstruct.sections.find_heading_gaps`, called from `_derive_heading_gap_needs` | `libs/core/src/acessilia_core/manifest/builder.py:601-645` (pre-change) | Finds every heading/title whose level breaks the `[1, 2, min(previous+1,6)]` hierarchy rule. | Pure `docstruct` document computation, called directly by Core. The *projection* of each gap into an `Observation`/`Obligation` (`heading-hierarchy-gap` / `repair-heading-hierarchy`, admissible methods, costs, rationale) is Core's own logical work and stays in Core either way. |
| `split_across_slides`/`structure_as_slides`, `acessilia_core/manifest/slides.py` (750+ lines), called from `_apply_layout_passes` when `presentation=True` | `libs/core/src/acessilia_core/manifest/builder.py:383-407` | Slide title detection, per-slide H2 insertion, visual-slide classification, figure-label folding/absorption and picture merging. Uses `docstruct.geometry`/`docstruct.fusion.similarity` primitives (pure boxes/areas), but the slide-structuring *decisions* (thresholds, title/label heuristics) are Core-authored and operate directly on `ManifestElement`/`ProcessingManifest`, writing metadata (`figure_labels`, `slide_role`, `merged_picture_ids`) later obligations and prompts consume. | Document computation that belongs in the Toolbox per the architecture, but far more entangled with Core's typed model and obligation-facing metadata than the other three. **Out of scope for this facts version** -- see "Not covered" below. |
| `_check_page_limit`/`_check_page_limit_before_extraction` (`pipeline/orchestrator.py`) | n/a | Compares the extracted/inspected page count against the configured admission limit. | Confirmed Core admission policy, no document computation. Not touched. |
| Extraction call itself (`ToolboxManifestExtractor.extract`, `manifest/toolbox_extractor.py`) | n/a | Calls the Toolbox's `document.structure.extract` capability (mono or dual-provider) and routes/fuses pages. | Bootstrap operation, stays in Core per #1068 ("initial extraction is a bootstrap operation"). Not touched; F1b/F2 own the fusion semantics. |
| Resume (`_load_or_extract_manifest`, `pipeline/orchestrator.py:445`) | n/a | On a resumed run with a manifest checkpoint, deserializes the persisted `ProcessingManifest` directly (`ProcessingManifest.model_validate(manifest_state["manifest"])`). Does not call `build_processing_manifest` or any of the three functions above. | Already correctly isolated; guarded by a new regression test (below) so this property cannot silently regress. |

## Contract shape Core now reads

`acessilia_core.manifest.toolbox_bootstrap_facts` defines `BootstrapFacts`
and parses an optional `bootstrap_facts` key in the extraction envelope (a
sibling of `document`/`provenance`, the same placement `fusion_evidence`,
`fusion_stats` and `secondary_extraction` already use):

```json
{
  "bootstrap_facts": {
    "version": 1,
    "structural_identity": {"ids_normalized": true, "algorithm_version": "docstruct-<version>"},
    "reading_order": {"element_ids": ["element-...", "..."], "algorithm_version": "docstruct-<version>"},
    "heading_gaps": [{"element_id": "element-...", "previous_level": 1, "current_level": 3}]
  }
}
```

Each field is independent and optional. `read_bootstrap_facts` never raises:
a missing, version-mismatched or malformed block parses to the same `None`
as an absent one, and the builder keeps today's local computation as the
transitional fallback. This is the **minimal, explicit shape Core derives
from what it needs**, proposed for the Toolbox team's publication; it is not
itself a published contract and no shipped Toolbox revision emits it.

### Consumer change

`builder.py` now takes this fork at each of the three sites:

- `_prepare_manifest_data`: `structural_identity.ids_normalized == True` skips
  the `normalize_element_ids` call entirely (the data is used as-is).
- `_apply_layout_passes`/`_apply_reading_order_facts`: when `reading_order`
  facts are present *and* `refine_reading_order` was requested, the given
  order is applied directly (reorder + renumber), without calling
  `order_reading_items`/`reading_role`. A facts/document id-set mismatch
  raises instead of silently reordering a subset or falling back -- Core
  must reject a result it cannot correlate to its input (ADR-0032).
- `_derive_heading_gap_needs`: when `heading_gaps` facts are present
  (including an empty list, which is itself a fact: no gap found), they
  replace the `find_heading_gaps` call; the projection into
  `Observation`/`Obligation` is unchanged and shared by both paths, so the
  two can never drift in the shape of what they emit.

## Guards (`libs/core/tests/test_manifest_bootstrap_facts_retirement.py`)

For each of the three facts: one test with facts absent proves the default
(or, for reading order, the existing optional) layout still calls the local
`docstruct` pass -- this is the only path any real deployment exercises
today, since no Toolbox response carries `bootstrap_facts` yet. A second
test with facts present monkeypatches the matching `docstruct` function to
raise on any call and proves the manifest still builds correctly from the
facts alone -- this is the forward-looking proof that, once the Toolbox
publishes the contract above, the local computation is retired without a
code change here. A third test for reading order proves a facts/document
mismatch is rejected rather than silently applied.

A fourth test proves the **cache/resume** boundary: reloading a manifest
checkpoint (`PddlAccessibilityOrchestrator._load_or_extract_manifest`, the
resumed branch) with all three `docstruct` functions monkeypatched to raise
still succeeds, because that path deserializes the checkpoint directly and
never calls `build_processing_manifest`. This locks in a property that
already held before this change; the guard exists so a future refactor
cannot reintroduce local recomputation on resume without failing a test.

## Not covered by this slice

- **Presentation (slides).** `manifest/slides.py`'s slide-structuring
  heuristics are characterized above but not migrated: they are far more
  entangled with Core's `ManifestElement` model and obligation-facing
  metadata than the other three facts, and a contract shape for them
  (per-slide title/visual classification, figure-label assignment, picture
  merge groups, cross-slide split offsets) needs its own design pass with
  the Toolbox team. Treat this as an open decision for a follow-up slice of
  #804, not as settled scope here.
- **Toolbox publication.** No capability contract change has shipped in
  `acessilia-toolbox` for any of the three facts in this document. Until one
  does, every real run takes the facts-absent path exercised by this suite's
  first guard in each pair. This PR does not claim F1a complete; it is the
  Core-side consumer, contract design and guard infrastructure, blocked on
  that publication for end-to-end acceptance (fact/identity parity on real
  Toolbox responses, approved intentional differences, and demonstrating
  retirement against the live capability rather than a test double).
- **Admitted pages, logical identity, projection and obligations.** Confirmed
  unchanged and out of scope: `_check_page_limit`, the manifest/source/
  extractor envelope assembly and the `Observation`/`Obligation` projection
  all remain Core-owned, per #735/#1068's bootstrap boundary.
