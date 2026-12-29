"""What a ``math.recognize@2`` reading records on a formula (RV-02, #1131).

``_first_agreeing_candidate`` deliberately accepts a lower-ranked candidate
when the top one disagrees with the text layer, while the equation number the
provider separated is one document-level value that describes its top
candidate. Recording must not let that value replace the accepted reading.
"""

from __future__ import annotations

from pddl_support import build_element

from acessilia_core.pipeline.enrichment.formula_recording import (
    _first_agreeing_candidate,
    _record_formula_recognition,
    _TextLayerGate,
)
from acessilia_sdk.toolbox.clients.math import (
    MathRecognition,
    RecognitionCandidate,
    RecognitionProvenance,
)


def _recognition(equation_number: dict[str, str]) -> MathRecognition:
    return MathRecognition(
        outcome="recognized",
        candidates=(),
        equation_number=equation_number,
        provenance=RecognitionProvenance(
            capability="math.recognize",
            capability_version=2,
            provider="rapid-latex-ocr",
            provider_version="1.0",
            docstruct_version="0.5.7",
            cache_hit=False,
            recognition_mode="remote_ocr",
        ),
    )


def _record(element, gate, latex, confidence, rank, recognition):
    return _record_formula_recognition(
        element,
        latex=latex,
        method="math.recognize",
        confidence=confidence,
        rank=rank,
        original_text=element.text or "",
        gate=gate,
        page_number=1,
        recognition=recognition,
    )


def test_a_lower_ranked_reading_is_not_replaced_by_the_top_candidates_number() -> None:
    """The gate accepts rank 2, so the document-level equation number -- the
    top candidate's stripped reading and label -- describes no accepted
    reading: the formula keeps ``y+1`` and records no label."""
    element = build_element("f-1", "formula", text="y+1")
    gate = _TextLayerGate("y+1", agreement_min=0.75)
    candidates = (
        RecognitionCandidate(latex="x", confidence=0.9, text_layer_agreement=0.1),
        RecognitionCandidate(latex="y+1", confidence=0.5, text_layer_agreement=1.0),
    )

    latex, confidence, rank = _first_agreeing_candidate(candidates, gate, "math.recognize")
    assert (latex, rank) == ("y+1", 2)
    assert _record(
        element,
        gate,
        latex,
        confidence,
        rank,
        _recognition({"label": "7", "stripped_latex": "x"}),
    )

    assert element.text == "y+1"
    assert "equation_number" not in element.metadata
    assert element.metadata["formula_recognition"]["rank"] == 2


def test_the_top_ranked_reading_keeps_its_separated_number() -> None:
    """Rank 1 is the candidate the equation number describes, so it is still
    applied: the text is the stripped reading and the label is recorded."""
    element = build_element("f-1", "formula", text="x = 1 (7)")
    gate = _TextLayerGate("x = 1", agreement_min=0.75)
    candidates = (
        RecognitionCandidate(latex="x = 1", confidence=0.9, text_layer_agreement=1.0),
    )

    latex, confidence, rank = _first_agreeing_candidate(candidates, gate, "math.recognize")
    assert _record(
        element,
        gate,
        latex,
        confidence,
        rank,
        _recognition({"label": "7", "stripped_latex": "x = 1"}),
    )

    assert element.text == "x = 1"
    assert element.metadata["equation_number"] == "7"


def test_a_lower_ranked_reading_equal_to_the_stripped_one_keeps_the_number() -> None:
    """The number describes the accepted reading when its stripped form is
    exactly that reading, whatever the rank: nothing is overwritten then."""
    element = build_element("f-1", "formula", text="x = 1")
    gate = _TextLayerGate("x = 1", agreement_min=0.75)
    candidates = (
        RecognitionCandidate(latex="q", confidence=0.9, text_layer_agreement=0.1),
        RecognitionCandidate(latex="x = 1", confidence=0.5, text_layer_agreement=1.0),
    )

    latex, confidence, rank = _first_agreeing_candidate(candidates, gate, "math.recognize")
    assert _record(
        element,
        gate,
        latex,
        confidence,
        rank,
        _recognition({"label": "7", "stripped_latex": "x = 1"}),
    )

    assert element.text == "x = 1"
    assert element.metadata["equation_number"] == "7"


def test_a_reading_that_lost_a_word_is_refused_and_the_next_one_gets_its_turn() -> None:
    """Slide 36 of case 006 (#1274): enough symbols agree, the words do not."""
    text = "% elemento = n × massa molar do elemento massa molar do composto × 100%"
    element = build_element("f-1", "formula", text=text)
    gate = _TextLayerGate(text, agreement_min=0.75)
    wrong = RecognitionCandidate(
        latex=(
            r"\%elemento=\frac{n\times\max\max\max do elemento}"
            r"{\max\max\max do control\%}\times100\%"
        ),
        confidence=None,
        text_layer_agreement=0.822,
    )

    assert _first_agreeing_candidate((wrong,), gate, "math.recognize") == ("", None, 1)
    assert not _record(element, gate, "", None, 1, _recognition({}))
    assert gate.lost_words == {"math.recognize": ("composto", "massa", "molar")}
    assert element.text == text
    assert element.metadata["formula_recognition"] == {
        "method": "text-layer", "rejected": {"math.recognize": 0.822},
        "lost_words": {"math.recognize": ["composto", "massa", "molar"]},
    }

    right = RecognitionCandidate(
        latex=(
            r"\%\,\text{elemento}=\frac{n\times\text{massa molar do elemento}}"
            r"{\text{massa molar do composto}}\times100\%"
        ),
        confidence=None,
        text_layer_agreement=1.0,
    )
    latex, _, rank = _first_agreeing_candidate((wrong, right), gate, "math.recognize")
    assert (latex, rank) == (right.latex, 2)
