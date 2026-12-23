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
(the #804 review baseline). This revision (develop
`bfeff85f5f78ed5e32cb54f799ab39b152d280f4`, which merged #1104) integrates
the corrections [RV-01, RV-02, RV-03 and RV-06](#correlation-with-the-final-representation-rv-01-rv-02-rv-03-rv-06)
PR #1104's reviews required, after Toolbox's own staged producer
preparation in [Toolbox PR #264](https://github.com/A11yDevs/acessilia-toolbox/pull/264).
RV-04 and RV-05 were ACP-envelope format findings on a since-superseded PR
comment, not on this code, and are not this document's concern. A later
revision (based on develop `46c168ea11751d93d19922e6c916627672f6a25a`, which
merged #1152) integrates RV-07 and AR-01 from PR #1105's reviews
([issue #1107](https://github.com/A11yDevs/acessilia/issues/1107)): the
dual-routing drop is attributed to `pipeline/fusion.py::apply_page_routes`
where it happens, the count matches the four sites that actually gate the
facts, and the
[correlation section](#correlation-with-the-final-representation-rv-01-rv-02-rv-03-rv-06)
now states the failure mode and proportionality rule each correlated fact type
follows.

## Reference point (#1106, D1)

**Decision.** `reading_order` and `heading_gaps` describe the **final document,
after** page routing, the split into slides and the other layout passes. This is
D-F2-5, ratified by the maintainer on 2026-12-08 (cited as ratified in
[#1117](https://github.com/A11yDevs/acessilia/issues/1117) and applied to
[#1106](https://github.com/A11yDevs/acessilia/issues/1106) D1 in
[#1130](https://github.com/A11yDevs/acessilia/issues/1130)) and confirmed on
2026-12-23, recorded in
[#1237](https://github.com/A11yDevs/acessilia/pull/1237). The rejected
alternative was to describe the extracted document, before routing and layout.

**The Toolbox already uses this point.** Its private composition
([`operations/bootstrap_facts.py` at `694179ec`](https://github.com/A11yDevs/acessilia-toolbox/blob/694179ec6d21c927fbefc62f1e54a07bb4b646c2/src/acessilia_toolbox/operations/bootstrap_facts.py))
only accepts the `final-elements` stage, after routing and layout.

**Pending on the Core, before any activation.** The Core reader does not meet the
decided point: it receives the facts in the extraction envelope, before its own
routing and layout passes run. It must obtain them through a call made after
layout. Until then the current guards stay: facts are dropped when routing
replaces an element, reading order is refined locally in a presentation, and a
heading-gap fact must still match the manifest when it is projected
([correlation section](#correlation-with-the-final-representation-rv-01-rv-02-rv-03-rv-06)).
This decision neither publishes nor activates the facts.

## Inventory

| Symbol | File:line (reviewed baseline) | What it computes | Classification |
| --- | --- | --- | --- |
| `docstruct.fusion.payload.normalize_element_ids`, called from `_prepare_manifest_data` | `libs/core/src/acessilia_core/manifest/builder.py:318` (pre-change) | Fills a usable id on every element missing one and rebuilds each page's `element_ids` from the final elements. Structural identity. | Pure `docstruct` document computation, called directly by Core. ADR-0032 reserves this to the Toolbox. |
| `docstruct.geometry.order_reading_items`/`reading_role`, called from `_refine_reading_order` | `libs/core/src/acessilia_core/manifest/builder.py:482-508` (pre-change) | Orders elements by page, role (header/footer/body/group) and box position; renumbers `reading_order` from 1. Runs only when the caller requested `refine_reading_order=True` (an optional layout). | Pure `docstruct` document computation, called directly by Core. |
| `docstruct.sections.find_heading_gaps`, called from `_derive_heading_gap_needs` | `libs/core/src/acessilia_core/manifest/builder.py:601-645` (pre-change) | Finds every heading/title whose level breaks the `[1, 2, min(previous+1,6)]` hierarchy rule. | Pure `docstruct` document computation, called directly by Core. The *projection* of each gap into an `Observation`/`Obligation` (`heading-hierarchy-gap` / `repair-heading-hierarchy`, admissible methods, costs, rationale) is Core's own logical work and stays in Core either way. The computation itself is `document.structure.repair@1`'s `detect_heading_gaps` since the #1119 follow-on (`manifest/heading_gaps.py`). |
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
transitional fallback. This is the **current state of the Core code**, not the
target: facts carried by the extraction envelope describe the document before
routing and layout, so this placement does not meet the
[decided reference point](#reference-point-1106-d1). The shape is not a published
contract and no shipped Toolbox revision emits it.

### Consumer change

Four sites gate the facts: `builder.py` takes a consumer fork at three of
them, and `pipeline/fusion.py` drops the facts at the fourth, upstream of the
builder:

- `_prepare_manifest_data`: `structural_identity.ids_normalized == True` skips
  the `normalize_element_ids` call entirely (the data is used as-is).
- `_apply_layout_passes`/`_apply_reading_order_facts`: when `reading_order`
  facts are present, `refine_reading_order` was requested, *and* the layout
  is not a presentation, the given order is applied directly (reorder +
  renumber), without calling `order_reading_items`/`reading_role`. A
  facts/document id-set mismatch raises instead of silently reordering a
  subset or falling back -- Core must reject a result it cannot correlate
  to its input (ADR-0032). A presentation always refines locally instead,
  because `split_across_slides` runs first and the facts describe the
  pre-split document ([RV-01](#correlation-with-the-final-representation-rv-01-rv-02-rv-03-rv-06)).
- `_derive_heading_gap_needs`: when `heading_gaps` facts are present
  (including an empty list, which is itself a fact: no gap found) *and*
  every fact still correlates with the manifest's actual elements at
  projection time -- a known `title`/`heading` id at the level the fact
  reports -- they replace the capability call; the projection into
  `Observation`/`Obligation` is unchanged and shared by both paths, so the
  two can never drift in the shape of what they emit. A fact that fails
  that correlation falls back to `document.structure.repair@1`'s
  `detect_heading_gaps` for the whole block instead of projecting a
  dangling target
  ([RV-02](#correlation-with-the-final-representation-rv-01-rv-02-rv-03-rv-06)).
- `pipeline/fusion.py::apply_page_routes`, called by
  `ToolboxManifestExtractor._fuse_dual_extractions`: when routing actually
  replaces an element with one adopted from the secondary provider, the
  routing wrapper drops any `bootstrap_facts` the primary payload carried
  before returning, since those facts described the pre-routing document
  ([RV-01](#correlation-with-the-final-representation-rv-01-rv-02-rv-03-rv-06)).
  The guard lives in `apply_page_routes` and not in `_fuse_dual_extractions`
  because the routing wrapper is where `replaced` is known -- the rejection
  belongs where the mutation happens -- and because D4's 900-line module limit
  ([`pddl-orchestrator-inventory.md`](pddl-orchestrator-inventory.md), enforced
  by `tests/test_module_size.py`) had `toolbox_extractor.py` at exactly the
  limit when this guard landed, with an empty grandfather list that may only
  shrink, so the module could not take the additional lines.

## Guards (`libs/core/tests/test_manifest_bootstrap_facts_retirement.py`)

The RV-01/RV-02/RV-03 guards added for the
[correlation fixes above](#correlation-with-the-final-representation-rv-01-rv-02-rv-03-rv-06)
live beside these: the presentation, heading-gap-correlation and
full-manifest-parity tests in this same file, the dual-page-routing tests in
`libs/core/tests/test_toolbox_extractor_bootstrap_facts.py`, and the RV-06
rescue guard in `libs/core/tests/test_page_normalization.py`.

For each of the three facts: one test with facts absent proves the default
(or, for reading order, the existing optional) layout still calls the local
`docstruct` pass -- this is the only path any real deployment exercises
today, since no Toolbox response carries `bootstrap_facts` yet. A second
test with facts present monkeypatches the matching `docstruct` function to
raise on any call and proves the manifest still builds correctly from the
facts alone -- this proves that the builder can retire the local computation
when it is given the facts. Obtaining them at the
[decided reference point](#reference-point-1106-d1) still needs a change to
the Core reader. A third test for reading order proves a facts/document
mismatch is rejected rather than silently applied.

A fourth test proves the **cache/resume** boundary: reloading a manifest
checkpoint (`PddlAccessibilityOrchestrator._load_or_extract_manifest`, the
resumed branch) with all three `docstruct` functions monkeypatched to raise
still succeeds, because that path deserializes the checkpoint directly and
never calls `build_processing_manifest`. This locks in a property that
already held before this change; the guard exists so a future refactor
cannot reintroduce local recomputation on resume without failing a test.

## Correlation with the final representation (RV-01, RV-02, RV-03, RV-06)

Technical review [6225633444](https://github.com/A11yDevs/acessilia/pull/1104#pullrequestreview-6225633444)
and architectural review [6225762614](https://github.com/A11yDevs/acessilia/pull/1104#pullrequestreview-6225762614)
on PR #1104 found that a fact can describe the document the Toolbox
extracted while no longer describing the document Core actually builds,
once a later Core-side pass mutates it. ADR-0032's migration principle
("Correlate observations with the processed input/context and contract
versions; Core must reject stale results before applying them, even when
target ids match") applies to these facts the same way it applies to any
other Toolbox result. This section records how each finding is resolved, and
remains a staged, non-activated preparation: no Toolbox revision publishes
`bootstrap_facts` (this document's "Toolbox publication" gap, below, and
Toolbox's own staged [`operations.bootstrap_facts`](https://github.com/A11yDevs/acessilia-toolbox/pull/264)
is a private composition, not a public capability), and none of this changes
default behavior with facts absent.

- **RV-01 -- presentation.** A presentation always runs `split_across_slides`
  before any reading-order pass (`_apply_layout_passes`,
  `libs/core/src/acessilia_core/manifest/builder.py`); that split can rename
  a cross-slide element into several `{id}-part-N` parts, so Toolbox
  reading-order facts -- computed before that split ran -- can no longer be
  the final representation's order. `_apply_layout_passes` now applies
  `reading_order` facts only outside `presentation`; a presentation always
  refines locally, exactly as it does with facts absent, until presentation
  facts get their own contract (tracked as the existing "Presentation
  (slides)" gap below). Guarded by
  `test_reading_order_facts_are_not_applied_in_a_presentation_layout`.
- **RV-01 -- dual page routing.** `ToolboxManifestExtractor._fuse_dual_extractions`
  (`libs/core/src/acessilia_core/manifest/toolbox_extractor.py`) builds the
  extraction envelope from the payload `pipeline/fusion.py::apply_page_routes`
  returns, and that payload can carry elements adopted from the secondary
  provider for some pages; any `bootstrap_facts` the primary response
  carried described the primary-only document, before that adoption. When
  `apply_page_routes` actually replaces an element (`replaced` non-empty), the
  routing wrapper now drops `bootstrap_facts` from the payload it returns, so
  the envelope `_fuse_dual_extractions` assembles never offers the builder a
  fact describing a different document, falling back to local computation the
  same way an absent fact already does. No page actually replaced (a route
  with no matching secondary element, or routing disabled) keeps the facts,
  since the document they describe did not change. The drop lives in
  `apply_page_routes` rather than in `_fuse_dual_extractions` because the
  routing wrapper is the one place the adoption and its `replaced` map are
  known, and because D4's 900-line module limit
  ([`pddl-orchestrator-inventory.md`](pddl-orchestrator-inventory.md),
  `tests/test_module_size.py`) left `toolbox_extractor.py` at exactly 900
  lines when this guard landed: re-deriving the rejection in the consumer
  would buy nothing and would need room the module did not have. Guarded by
  `tests/test_toolbox_extractor_bootstrap_facts.py`.
- **RV-02 -- heading-gap target correlation.** Unlike the reading-order path,
  a heading-gap fact's projection into an `Observation`/`Obligation` happens
  after `ProcessingManifest.model_validate` already ran, past the model's
  own reference checks, so a dangling target would reach the manifest
  silently. `_derive_heading_gap_needs` now checks each fact
  (`manifest/heading_gaps.py::correlates`) against the manifest's actual
  elements at the point the facts are projected -- after any
  split/slide-restructuring pass -- and requires more than id membership:
  the target must still be a `title`/`heading` element at the level the fact
  reports (ADR-0032: correlate beyond the target id). Any fact that fails
  this asks the capability for the whole block instead. Guarded by
  `test_heading_gap_facts_naming_an_unknown_element_fall_back_to_the_capability`
  and `test_heading_gap_facts_with_a_level_mismatch_fall_back_to_the_capability`.
- **Failure mode per fact type (AR-01).** The two correlated facts check the
  same way and fail differently, in proportion to their blast radius.
  `_apply_reading_order_facts` raises on an id-set mismatch, because a
  wrongly applied order would silently corrupt the manifest's whole element
  sequence: nothing downstream compares the applied order against the
  document again, so Core has no way to detect it after the fact and must
  stop. `_derive_heading_gap_needs` falls back silently instead, because an
  unapplied heading-gap fact only forgoes an optimization that
  `document.structure.repair@1`'s `detect_heading_gaps` recomputes safely
  from the same elements, for the whole block and without a partial result. A third correlated fact
  type added under ADR-0032 follows the same rule: raise when applying a
  stale fact could corrupt the document, fall back only when the local
  computation is a safe and complete substitute for the fact itself.
- **RV-03 -- full-manifest parity.** The nine original guards each prove one
  fact's call is suppressed and one output slice, not that a facts-supplied
  manifest actually equals the locally computed one, which is what MG-01
  asks ("verify reported facts, stable identities and page scope").
  `test_facts_present_manifest_matches_the_capability_computed_manifest`
  compares element ids and order, page `element_ids`, observation and
  obligation ids and the summary between a facts-absent manifest and one
  built from facts equivalent to the local computation's own output, for
  both the default layout and `refine_reading_order=True`.
- **RV-06 -- rescue's post-splice recomputation (retired by the #1119 follow-on).**
  `pipeline/handlers/rescue.py`'s `_add_restored_needs` calls
  `_derive_processing_needs(manifest.elements, toolbox=config.toolbox)` with
  no `heading_gap_facts`: rescue restores a block a routed page lost, which
  the Toolbox never saw when it would have computed bootstrap-time facts, so
  any such fact is already stale the moment rescue adds that element.
  Passing the bootstrap-time facts through would be incorrect, not merely
  incomplete. The re-derivation now asks
  `document.structure.repair@1`'s `detect_heading_gaps` for the post-splice
  heading sequence instead of running `docstruct` locally, so heading-gap
  retirement covers this entry point too (MG-07.7). Locked in by
  `test_restoring_a_heading_recomputes_heading_gaps_through_the_capability_not_from_bootstrap_facts`
  in `libs/core/tests/test_page_normalization.py`.

## Not covered by this slice

- **Presentation (slides).** `manifest/slides.py`'s slide-structuring
  heuristics are characterized above but not migrated: they are far more
  entangled with Core's `ManifestElement` model and obligation-facing
  metadata than the other three facts, and a contract shape for them
  (per-slide title/visual classification, figure-label assignment, picture
  merge groups, cross-slide split offsets) needs its own design pass with
  the Toolbox team. Treat this as an open decision for a follow-up slice of
  #804, not as settled scope here.
- **Toolbox publication and Core activation.** Activation is blocked until the
  Core reader obtains the facts after layout, as the
  [reference point](#reference-point-1106-d1) requires. No capability contract change has shipped in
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
