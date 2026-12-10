"""Isolated characterization tests for the manifest need detectors (#612).

Each detector under ``acessilia_core.manifest.detectors`` is pure: it inspects
elements (and optional geometry or fusion evidence) and returns
``NeedCandidate`` records without mutating the manifest. These tests pin each
detector's output, evidence shape and edge cases on its own, plus the
materialization step and the ``inspect_document_needs`` facade.
"""

from __future__ import annotations

import pytest

from acessilia_core.manifest import builder
from acessilia_core.manifest.detectors import (
    MAX_ID_SUFFIX,
    VLM_JUDGE_METHODS,
    NeedCandidate,
    detect_counted_page_needs,
    detect_fusion_needs,
    detect_legacy_unicode_needs,
    detect_page_fusion_needs,
    detect_page_layout_needs,
    detect_reading_order_need,
    detect_tail_join_need,
    detect_text_and_formula_normalizations,
    materialize_needs,
    needs_vlm_judge,
    obligation_suffix,
    pages_for_vlm_judge,
)
from acessilia_core.manifest.detectors.layout import (
    LayoutRepairEvidence,
    PageLayoutEvidence,
    ReadingOrderEvidence,
    TailJoinEvidence,
)
from acessilia_core.manifest.models import BoundingBox, ManifestElement, Provenance


def _element(
    element_id: str,
    element_type: str = "paragraph",
    *,
    text: str | None = None,
    page_number: int | None = 1,
    reading_order: int = 1,
    bbox: tuple[float, float, float, float] | None = None,
    metadata: dict | None = None,
) -> ManifestElement:
    provenance = []
    if bbox is not None:
        left, top, right, bottom = bbox
        provenance.append(
            Provenance(
                page_number=page_number or 1,
                bbox=BoundingBox(
                    left=left,
                    top=top,
                    right=right,
                    bottom=bottom,
                    coord_origin="TOPLEFT",
                ),
            )
        )
    return ManifestElement(
        id=element_id,
        type=element_type,
        raw_label=element_type,
        reading_order=reading_order,
        hierarchy_level=1,
        text=text,
        page_number=page_number,
        provenance=provenance,
        metadata=metadata or {},
    )


# ---------------------------------------------------------------------------
# 1. Text and formula normalization
# ---------------------------------------------------------------------------


def test_detect_text_and_formula_normalizations_emits_prose_only_and_skips_formulas() -> None:
    formula = _element("el-f", "formula", text=r"\( x + 1 \)")
    prose = _element("el-p", "paragraph", text="ef\ufb01cient\u00a0text")
    clean = _element("el-c", "paragraph", text="Already clean text.")
    code = _element("el-code", "code", text="ef\ufb01cient\u00a0code")

    candidates = detect_text_and_formula_normalizations([formula, prose, clean, code])

    assert [c.kind for c in candidates] == ["normalize-text"]
    # Equal reading_order uses the id tie-breaker, independently of input order.
    assert candidates[0].targets == [clean, prose]
    reordered = detect_text_and_formula_normalizations([formula, clean, prose, code])
    assert reordered[0].targets == candidates[0].targets
    assert candidates[0].evidence == {
        "scope": "page",
        "page_number": 1,
        "elements": 2,
    }


# ---------------------------------------------------------------------------
# 2. Legacy Unicode repair
# ---------------------------------------------------------------------------


def _repair_evidence(**overrides: int) -> dict[str, int]:
    evidence = {
        "elements_with_signal": 0,
        "combining_runs": 0,
        "combining_marks": 0,
        "dotless": 0,
        "spacing_diacritics": 0,
        "spacing_word_internal": 0,
        "replacement_characters": 0,
    }
    evidence.update(overrides)
    return evidence


def test_detect_legacy_unicode_respects_modes_and_table_ast() -> None:
    """#1118 C-03: the ``document.text.repair_unicode@1`` capability's
    ``mode="detect"`` reports only batch-level ``document_evidence`` (no
    per-element signal flags), so the detector targets every eligible,
    non-empty element in the batch and gates emission on that evidence alone
    (Coordinator decision). This is a coarser, batch-level parity limitation
    versus the retired per-element local detector."""
    decomposed = _element("el-1", "paragraph", text="Bras\u0131\u0301lia")
    replacement_only = _element("el-2", "paragraph", text="broken\ufffdword")
    table = _element(
        "el-3",
        "table",
        text=None,
        metadata={
            "table_ast": {
                "caption": "Ca\u0301lculo",
                "headers": [["A"]],
                "rows": [["1"]],
            }
        },
    )
    batch = [decomposed, replacement_only, table]
    signalled = _repair_evidence(elements_with_signal=3, dotless=2, replacement_characters=1)

    assert detect_legacy_unicode_needs(batch, legacy_unicode_repair="off") == []
    assert (
        detect_legacy_unicode_needs(
            batch, legacy_unicode_repair="bogus", unicode_repair_evidence=signalled
        )
        == []
    )
    # Fail-closed: no evidence (capability unavailable, disabled or refused)
    # never falls back to a local docstruct computation.
    assert detect_legacy_unicode_needs(batch, legacy_unicode_repair="detect") == []
    assert detect_legacy_unicode_needs(batch, legacy_unicode_repair="repair") == []

    detected = detect_legacy_unicode_needs(
        batch, legacy_unicode_repair="detect", unicode_repair_evidence=signalled
    )
    assert len(detected) == 1
    assert detected[0].kind == "repair-legacy-unicode"
    assert detected[0].emit_obligation is False
    assert [e.id for e in detected[0].targets] == ["el-1", "el-2", "el-3"]
    assert detected[0].evidence["elements"] == 3
    assert detected[0].evidence["elements_with_signal"] == 3
    assert detected[0].evidence["replacement_characters"] == 1
    assert detected[0].evidence["dotless"] == 2
    assert set(detected[0].evidence) == {
        "elements",
        "elements_with_signal",
        "combining_runs",
        "combining_marks",
        "dotless",
        "spacing_diacritics",
        "spacing_word_internal",
        "replacement_characters",
    }

    repaired = detect_legacy_unicode_needs(
        batch, legacy_unicode_repair="repair", unicode_repair_evidence=signalled
    )
    assert len(repaired) == 1
    assert repaired[0].emit_obligation is True
    assert [e.id for e in repaired[0].targets] == ["el-1", "el-2", "el-3"]


def test_detect_legacy_unicode_replacement_only_batch_emits_no_repair_obligation() -> None:
    """A batch with only ``replacement_characters`` signal (no combining run,
    dotless or spacing-diacritic rule) is report-only: ``detect`` still
    surfaces it, but ``repair`` creates no obligation and so no edits."""
    replacement_only = _element("el-1", "paragraph", text="broken\ufffdword")
    batch = [replacement_only]
    evidence = _repair_evidence(elements_with_signal=1, replacement_characters=1)

    detected = detect_legacy_unicode_needs(
        batch, legacy_unicode_repair="detect", unicode_repair_evidence=evidence
    )
    assert len(detected) == 1
    assert detected[0].emit_obligation is False

    repaired = detect_legacy_unicode_needs(
        batch, legacy_unicode_repair="repair", unicode_repair_evidence=evidence
    )
    assert repaired == []


def test_detect_legacy_unicode_mixed_batch_with_only_replacement_signal_skips_repair() -> None:
    """A mixed batch (clean + replacement-only elements) behaves the same as
    the single-element case: ``elements_with_signal`` alone is not enough for
    ``repair`` to emit an obligation, only the three repairable rule counters
    are (#1118, Coordinator decision (a))."""
    clean = _element("el-1", "paragraph", text="Texto limpo, sem defeitos.")
    replacement_only = _element("el-2", "paragraph", text="broken\ufffdword")
    batch = [clean, replacement_only]
    evidence = _repair_evidence(elements_with_signal=1, replacement_characters=1)

    detected = detect_legacy_unicode_needs(
        batch, legacy_unicode_repair="detect", unicode_repair_evidence=evidence
    )
    assert len(detected) == 1
    assert [e.id for e in detected[0].targets] == ["el-1", "el-2"]

    assert (
        detect_legacy_unicode_needs(
            batch, legacy_unicode_repair="repair", unicode_repair_evidence=evidence
        )
        == []
    )


# ---------------------------------------------------------------------------
# 3. Reading order (XY-Cut)
# ---------------------------------------------------------------------------


def test_detect_reading_order_need_flags_swapped_columns_and_skips_slide_headings() -> None:
    # Right column appears before left column in reading_order.
    slide_heading = _element(
        "el-slide",
        "heading",
        text="Slide 1 of 1",
        reading_order=1,
        bbox=(400, 20, 550, 50),
        metadata={"slide_role": "slide_heading"},
    )
    right_col = _element(
        "el-right", "paragraph", text="Right column", reading_order=2, bbox=(350, 100, 560, 220)
    )
    left_col = _element(
        "el-left", "paragraph", text="Left column", reading_order=3, bbox=(40, 100, 250, 220)
    )
    page_sizes = {1: (600.0, 800.0)}
    swapped = ReadingOrderEvidence(changed=True, ordered_ids=("el-left", "el-right"))

    candidate = detect_reading_order_need(
        1,
        [slide_heading, right_col, left_col],
        page_sizes=page_sizes,
        evidence=swapped,
    )
    assert candidate is not None
    assert candidate.kind == "refine-reading-order"
    # The slide heading is never positioned, so it is never reordered.
    assert [e.id for e in candidate.targets] == ["el-right", "el-left"]
    assert candidate.evidence == {
        "page_number": 1,
        "order_before": ["el-right", "el-left"],
        "order_after": ["el-left", "el-right"],
    }

    # The capability found no change -> no need emitted.
    unchanged = ReadingOrderEvidence(changed=False, ordered_ids=("el-right", "el-left"))
    assert (
        detect_reading_order_need(
            1, [right_col, left_col], page_sizes=page_sizes, evidence=unchanged
        )
        is None
    )


def test_detect_reading_order_need_drops_evidence_for_another_id_set() -> None:
    """A permutation of ids this page no longer has no longer describes it."""
    right_col = _element(
        "el-right", "paragraph", text="Right column", reading_order=1, bbox=(350, 100, 560, 220)
    )
    left_col = _element(
        "el-left", "paragraph", text="Left column", reading_order=2, bbox=(40, 100, 250, 220)
    )
    stale = ReadingOrderEvidence(changed=True, ordered_ids=("el-left", "el-gone"))

    assert (
        detect_reading_order_need(
            1,
            [right_col, left_col],
            page_sizes={1: (600.0, 800.0)},
            evidence=stale,
        )
        is None
    )


def test_detect_reading_order_need_without_evidence_emits_nothing() -> None:
    right_col = _element(
        "el-right", "paragraph", text="Right column", reading_order=1, bbox=(350, 100, 560, 220)
    )
    left_col = _element(
        "el-left", "paragraph", text="Left column", reading_order=2, bbox=(40, 100, 250, 220)
    )

    assert (
        detect_reading_order_need(
            1, [right_col, left_col], page_sizes={1: (600.0, 800.0)}, evidence=None
        )
        is None
    )


# ---------------------------------------------------------------------------
# 4. Verse / record chunking
# ---------------------------------------------------------------------------


def test_detect_counted_page_needs_reads_the_capability_counts() -> None:
    el = _element("el-rec", "paragraph", text="Entry 1 1")

    [verse] = detect_counted_page_needs(
        [el], verse_chunks={"el-rec": 3}, line_numbers={}
    )
    assert verse.kind == "chunk-verse"
    assert verse.targets == [el]
    assert verse.evidence == {"chunks": 3}

    prose = _element("el-prose", "paragraph", text="A single normal paragraph.")
    assert (
        detect_counted_page_needs([prose], verse_chunks={}, line_numbers={}) == []
    )


def test_detect_counted_page_needs_ignores_another_pages_blocks() -> None:
    el = _element("el-rec", "paragraph", text="Entry 1 1")

    assert (
        detect_counted_page_needs(
            [el], verse_chunks={"el-other": 4}, line_numbers={"el-other": 2}
        )
        == []
    )


# ---------------------------------------------------------------------------
# 5. Marginal line numbers
# ---------------------------------------------------------------------------


def test_detect_counted_page_needs_flags_marginal_line_numbers() -> None:
    el = _element("el-verse", "paragraph", text="word " * 30)

    [need] = detect_counted_page_needs(
        [el], verse_chunks={}, line_numbers={"el-verse": 4}
    )
    assert need.kind == "extract-line-numbers"
    assert need.targets == [el]
    assert need.evidence == {"count": 4}


def test_detect_counted_page_needs_emits_both_kinds_on_one_page() -> None:
    verse = _element("el-verse", "paragraph", text="Entry 1 1")
    numbered = _element("el-numbered", "paragraph", text="word " * 30)

    needs = detect_counted_page_needs(
        [verse, numbered],
        verse_chunks={"el-verse": 2},
        line_numbers={"el-numbered": 3},
    )

    assert [need.kind for need in needs] == ["chunk-verse", "extract-line-numbers"]
    assert [need.evidence for need in needs] == [{"chunks": 2}, {"count": 3}]


# ---------------------------------------------------------------------------
# 6. Tail-join blocks
# ---------------------------------------------------------------------------


def _tail_join_evidence(
    *, survivor: str = "el-2", removed: tuple[str, ...] = ("el-3",)
) -> TailJoinEvidence:
    return TailJoinEvidence(
        changed=True,
        position=None,
        survivor_id=survivor,
        removed_ids=removed,
        before_count=3,
        after_count=3 - len(removed),
    )


def test_detect_tail_join_need_joins_short_trailing_blocks() -> None:
    body = _element("el-1", "paragraph", text="A long body block", reading_order=1)
    tail_a = _element("el-2", "page_header", text="Running head", reading_order=2)
    tail_b = _element("el-3", "page_footer", text="42", reading_order=3)
    elements = [body, tail_a, tail_b]

    candidate = detect_tail_join_need(elements, evidence=_tail_join_evidence())
    assert candidate is not None
    assert candidate.kind == "join-tail-blocks"
    assert candidate.evidence == {
        "position": None,
        "before_count": 3,
        "after_count": 2,
    }
    assert len(candidate.targets) == 3 - candidate.evidence["after_count"] + 1
    assert [item.id for item in candidate.targets] == ["el-2", "el-3"]


def test_detect_tail_join_need_reports_the_page_number_position() -> None:
    body = _element("el-1", "paragraph", text="A long body block", reading_order=1)
    tail_a = _element("el-2", "page_header", text="Running head", reading_order=2)
    tail_b = _element("el-3", "page_footer", text="42", reading_order=3)

    candidate = detect_tail_join_need(
        [body, tail_a, tail_b],
        evidence=TailJoinEvidence(
            changed=True,
            position="bot",
            survivor_id="el-2",
            removed_ids=("el-3",),
            before_count=3,
            after_count=2,
        ),
    )

    assert candidate is not None
    assert candidate.evidence["position"] == "bot"


def test_detect_tail_join_need_drops_a_plan_naming_a_missing_element() -> None:
    body = _element("el-1", "paragraph", text="A long body block", reading_order=1)
    tail_a = _element("el-2", "page_header", text="Running head", reading_order=2)

    assert (
        detect_tail_join_need(
            [body, tail_a], evidence=_tail_join_evidence(removed=("el-gone",))
        )
        is None
    )
    assert (
        detect_tail_join_need(
            [body, tail_a], evidence=_tail_join_evidence(survivor="el-gone")
        )
        is None
    )


def test_detect_page_layout_needs_runs_all_page_detectors() -> None:
    right = _element("el-r", "paragraph", text="Right " * 15, reading_order=1, bbox=(350, 100, 560, 220))
    left = _element("el-l", "paragraph", text="Left " * 15, reading_order=2, bbox=(40, 100, 250, 220))
    header = _element("el-h", "page_header", text="Running head", reading_order=3)
    footer = _element("el-f", "page_footer", text="42", reading_order=4)

    candidates = detect_page_layout_needs(
        {1: [right, left, header, footer]},
        page_sizes={1: (600.0, 800.0)},
        evidence=LayoutRepairEvidence(
            pages={
                1: PageLayoutEvidence(
                    reading_order=ReadingOrderEvidence(
                        changed=True, ordered_ids=("el-l", "el-r")
                    ),
                    verse_chunks={"el-r": 2},
                    line_numbers={"el-l": 3},
                    tail_join=TailJoinEvidence(
                        changed=True,
                        position=None,
                        survivor_id="el-h",
                        removed_ids=("el-f",),
                        before_count=4,
                        after_count=3,
                    ),
                )
            }
        ),
    )
    kinds = [c.kind for c in candidates]
    assert kinds == [
        "refine-reading-order",
        "chunk-verse",
        "extract-line-numbers",
        "join-tail-blocks",
    ]


def test_detect_page_layout_needs_without_evidence_emits_nothing() -> None:
    """No Toolbox evidence means no layout need: the Core computes none itself."""
    right = _element("el-r", "paragraph", text="Right " * 15, reading_order=1, bbox=(350, 100, 560, 220))
    left = _element("el-l", "paragraph", text="Left " * 15, reading_order=2, bbox=(40, 100, 250, 220))

    assert (
        detect_page_layout_needs(
            {1: [right, left]}, page_sizes={1: (600.0, 800.0)}, evidence=None
        )
        == []
    )


# ---------------------------------------------------------------------------
# 7. Dual-provider fusion and VLM judge
# ---------------------------------------------------------------------------


def test_detect_page_fusion_needs_covers_judge_rescue_table_and_repetition() -> None:
    para = _element("el-1", "paragraph", text="Hello")
    table = _element("el-2", "table", text=None)
    stats = {
        "route": "mineru",
        "route_reason": "structure_ambiguous",
        "provider_divergence": True,
        "dropped-mineru": 2,
        "table_divergence": True,
        "repetition_tokens_cut": 120,
    }

    with_judge = detect_page_fusion_needs([para, table], stats, 1, judge=True)
    by_kind = {c.kind: c for c in with_judge}
    assert set(by_kind) == {
        "adjudicate-page",
        "rescue-omitted-block",
        "select-table-source",
        "guard-repetition",
    }
    assert by_kind["adjudicate-page"].methods == VLM_JUDGE_METHODS
    assert by_kind["select-table-source"].targets == [table]
    assert by_kind["guard-repetition"].evidence == {"page_number": 1, "tokens_cut": 120}
    # Evidence only (#986): the fusion already cut the loop.
    assert not by_kind["guard-repetition"].emit_obligation

    without_judge = detect_page_fusion_needs([para, table], stats, 1, judge=False)
    adjudicate = next(c for c in without_judge if c.kind == "adjudicate-page")
    assert adjudicate.methods == ["human-review"]


@pytest.mark.parametrize(
    ("route", "unilateral", "rescued"),
    [("mineru", 1, True), ("docling", 1, False), ("mineru", 0, False)],
    ids=["routed-with-primary-only-blocks", "kept-primary", "routed-without-them"],
)
def test_a_page_routed_to_the_secondary_that_lost_primary_blocks_asks_for_the_rescue(
    route, unilateral, rescued
) -> None:
    """#887: the differ counts a block only the primary had as
    ``unilateral-docling``, never as dropped; on a page routed to the
    secondary that block is gone, so the rescue is asked for."""
    para = _element("el-1", "paragraph", text="Hello")
    stats = {"route": route, "route_reason": "secondary_structure_superset", "unilateral-docling": unilateral}

    kinds = {candidate.kind for candidate in detect_page_fusion_needs([para], stats, 3, judge=False)}

    assert ("rescue-omitted-block" in kinds) is rescued


def test_detect_fusion_needs_emits_single_document_fuse_providers_and_respects_budget() -> None:
    p1 = _element("el-1", "paragraph", text="Page 1", page_number=1)
    p2 = _element("el-2", "paragraph", text="Page 2", page_number=2)
    evidence = {
        "pages": [
            {
                "page_number": 1,
                "stats": {
                    "route": "mineru",
                    "route_reason": "both_table->mineru",
                    "provider_divergence": True,
                    "similarity": 0.80,
                },
            },
            {
                "page_number": 2,
                "stats": {
                    "route": "mineru",
                    "route_reason": "both_table->mineru",
                    "provider_divergence": True,
                    "similarity": 0.40,
                },
            },
        ]
    }
    assert needs_vlm_judge(evidence["pages"][0]["stats"]) is True
    entries = [
        (1, evidence["pages"][0]["stats"], [p1]),
        (2, evidence["pages"][1]["stats"], [p2]),
    ]
    assert pages_for_vlm_judge(entries, 1) == {2}

    candidates = detect_fusion_needs(
        [p1, p2],
        {1: [p1], 2: [p2]},
        fusion_evidence=evidence,
        fusion_judge_max_pages=1,
    )
    adjudicates = [c for c in candidates if c.kind == "adjudicate-page"]
    fuses = [c for c in candidates if c.kind == "fuse-providers"]
    assert len(adjudicates) == 1
    assert adjudicates[0].evidence["page_number"] == 2
    assert len(fuses) == 1
    assert fuses[0].evidence == {"pages": [1, 2]}
    assert [e.id for e in fuses[0].targets] == ["el-1", "el-2"]


def test_detect_fusion_needs_ignores_evidence_pages_without_an_integer_number() -> None:
    p1 = _element("el-1", "paragraph", text="Page 1", page_number=1)

    assert detect_fusion_needs(
        [p1],
        {1: [p1]},
        fusion_evidence={
            "pages": [
                {
                    "page_number": 1.0,
                    "stats": {"provider_divergence": True, "similarity": 0.4},
                }
            ]
        },
    ) == []


def test_detect_fusion_needs_aggregate_stats_fallback() -> None:
    p1 = _element("el-1", "paragraph", text="Some text")
    stats = {"text_divergence": True, "provider_divergence": True}

    candidates = detect_fusion_needs(
        [p1],
        {1: [p1]},
        fusion_evidence=None,
        fusion_stats=stats,
        fusion_judge_max_pages=1,
    )
    kinds = [c.kind for c in candidates]
    assert kinds == ["adjudicate-page", "fuse-providers"]


# ---------------------------------------------------------------------------
# 8. Materialization & facade parity
# ---------------------------------------------------------------------------


def test_materialize_needs_deduplicates_filters_skeleton_order_and_hashes_long_ids() -> None:
    el1 = _element("element-000001", "paragraph", text="A")
    el2 = _element("element-000002", "paragraph", text="B")
    nameless = ManifestElement.model_construct(
        id="", type="paragraph", raw_label="paragraph", reading_order=3, text="C"
    )
    candidates = [
        NeedCandidate("refine-reading-order", [el1, el2, el1, nameless], {"page_number": 1}),
        NeedCandidate("refine-reading-order", [el1, el2], {"page_number": 1}),
        NeedCandidate("repair-legacy-unicode", [el1], {"elements": 1}, emit_obligation=False),
    ]

    obs_no_sec, obls_no_sec = materialize_needs(
        candidates,
        obligation_specs=builder.V23_OBLIGATION_BY_KIND,
        method_costs=builder.DEFAULT_METHOD_COSTS,
        secondary_extraction_available=False,
    )
    assert len(obs_no_sec) == 2
    assert len(obls_no_sec) == 1
    assert obls_no_sec[0].target_ids == ["element-000001", "element-000002"]
    assert "skeleton-order" not in obls_no_sec[0].admissible_methods

    _, obls_with_sec = materialize_needs(
        candidates,
        obligation_specs=builder.V23_OBLIGATION_BY_KIND,
        method_costs=builder.DEFAULT_METHOD_COSTS,
        secondary_extraction_available=True,
    )
    assert "skeleton-order" in obls_with_sec[0].admissible_methods

    long_ids = [f"element-{i:06d}" for i in range(40)]
    suffix = obligation_suffix(long_ids)
    assert len(suffix) <= MAX_ID_SUFFIX
    assert suffix.startswith("40-targets-")


def test_builder_inspect_document_needs_materializes_with_default_catalog() -> None:
    formula = _element("el-1", "formula", text=r"\( x^2 \)")
    prose = _element("el-2", "paragraph", text="Plain text.")
    # Delimited formulas emit neither observation nor obligation (#804, #1111).
    assert builder.inspect_document_needs([formula]) == ([], [])
    obs, obls = builder.inspect_document_needs([formula, prose])
    assert [o.kind for o in obs] == ["normalize-text-detected"]
    assert [o.kind for o in obls] == ["normalize-text"]
