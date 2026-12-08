"""Dual fusion with a repetition loop, after ``rep-guard`` was retired (#986, #988 review).

The fusion guards its merged blocks with the two providers' page texts as
references, so a loop present in a provider's own text is justified by that
text and never cut: only a loop the merge creates is. Such a loop is
simulated at the one boundary that can produce it, the output of
``merge_blocks``; everything else is real: the guard with its references, the
page routing, the detector, the planning and the delivery through the fake
Toolbox. The manifest of a structured document is the primary (or routed)
extraction, not the guarded merge.

The tests check what reaches the document, with page routing on and off:

- the guard's cut is recorded as ``guard-repetition-detected`` evidence and no
  obligation is planned, so ``rep-guard`` never runs and the job does not
  fail on a page whose loop exists only in the merge;
- a repetition a reference justifies is delivered whole, never cut to one
  copy as the retired ``rep-guard`` did without references.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from tests.differential import build_cases
from tests.differential.runner import run_case
from tests.test_differential_resume import _case

E = build_cases.element
PROSE = build_cases.PROSE


def _spec(text: str, routes: bool) -> dict:
    return {
        "description": "A two-page dual extraction whose merge repeats a block's tokens.",
        "environment": {"FUSION_MODE": "dual", "FUSION_APPLY_PAGE_ROUTES": str(routes).lower()},
        "elements": [
            E("p1", "paragraph", PROSE * 2, 60, 170, 1),
            E("p2", "paragraph", text, 180, 200, 2),
            E("p3", "paragraph", PROSE * 2, 60, 170, 3, page=2),
        ],
        "secondary": [
            E("s1", "paragraph", PROSE * 2, 60, 170, 1),
            E("s2", "paragraph", text, 180, 200, 2),
            E("s3", "paragraph", PROSE * 2, 60, 170, 3, page=2),
        ],
    }


def _run_with_merge(tmp_path, name: str, text: str, merged_text: str, routes: bool):
    """Run the case with ``merge_blocks`` returning ``merged_text`` for the
    block holding ``text``; record the fusion detector's guard evidence."""
    from acessilia_core.manifest.detectors import fusion as fusion_detector
    from docstruct.fusion import payload as fusion_payload

    merge = fusion_payload.merge_blocks

    def merging(*args, **kwargs):
        merged, stats = merge(*args, **kwargs)
        return [merged_text if text in block else block for block in merged], stats

    detect = fusion_detector.detect_page_fusion_needs
    evidence = []

    def detecting(*args, **kwargs):
        candidates = detect(*args, **kwargs)
        evidence.extend(item for item in candidates if item.kind == "guard-repetition")
        return candidates

    with (
        patch.object(fusion_payload, "merge_blocks", merging),
        patch.object(fusion_detector, "detect_page_fusion_needs", detecting),
    ):
        result = run_case(_case(tmp_path, name, _spec(text, routes)))
    return result, evidence


@pytest.mark.parametrize("routes", [True, False], ids=["page-routes", "no-page-routes"])
def test_a_loop_only_the_merge_has_is_recorded_and_the_job_delivers(tmp_path, routes) -> None:
    text = "The cart starts here and stops."
    looped = "The cart starts here and " + "5 " * 10 + "stops."

    result, evidence = _run_with_merge(tmp_path, "merge-loop", text, looped, routes)

    [guard] = evidence
    assert guard.evidence["tokens_cut"] == 9
    assert guard.emit_obligation is False
    assert result["unhandled"] == []
    assert result["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    delivered = json.dumps(result["canonical"], ensure_ascii=False)
    assert text in delivered and "5 5" not in delivered


@pytest.mark.parametrize("routes", [True, False], ids=["page-routes", "no-page-routes"])
def test_a_repetition_a_reference_justifies_is_delivered_whole(tmp_path, routes) -> None:
    text = "ha " * 6 + "riso"
    over_merged = "ha " * 9 + "riso"

    result, evidence = _run_with_merge(tmp_path, "legit-run", text, over_merged, routes)

    [guard] = evidence
    # The guard keeps the six a reference shows and cuts only the merge's three.
    assert guard.evidence["tokens_cut"] == 3
    assert result["canonical"]["metadata"]["pddl_unsatisfied_obligations"] == []
    delivered = json.dumps(result["canonical"], ensure_ascii=False)
    assert "ha " * 5 + "ha riso" in delivered
