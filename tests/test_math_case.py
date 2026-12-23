"""Scorecard of the whole-document math case (scripts/bench/math_case.py).

The case files are synthetic and written per test, so the suite does not need
the acessilia-dataset clone; tests/test_math_case_e2e.py runs the real one.
"""

import json

import pytest

from acessilia_sdk.toolbox import provider_default
from scripts.bench import math_case
from scripts.bench.dataset_reference import EvaluationSelection
from scripts.bench.formula_chain import Crop, FormulaChain, Recognition, Speech, Step

ROWS = [
    {"id": "p1-d01", "page": "1", "kind": "display", "expected_latex": r"s(t) = \frac{1}{2} a t^2"},
    {"id": "p1-d02", "page": "1", "kind": "display", "expected_latex": r"v(t) = v_0 + a t \tag{1}"},
    {"id": "p2-d01", "page": "2", "kind": "display", "expected_latex": r"\lim_{h \to 0} f(h) = 12"},
    {"id": "p1-i01", "page": "1", "kind": "inline", "expected_latex": r"s_0 \in \mathbb{R}"},
    {"id": "p1-i02", "page": "1", "kind": "inline", "expected_latex": r"t^3"},
    {"id": "p2-t01", "page": "2", "kind": "table-header", "expected_latex": r"h \neq 0"},
    {"id": "p2-t02", "page": "2", "kind": "table-cell", "expected_latex": "-0{,}0833"},
]

EXPECTATIONS = {
    "text": {
        "must_match": [{"id": "not-equal", "pattern": "≠"}],
        "must_not_match": [
            {"id": "orphan-negation", "pattern": "(?<![=<>∈])\\u0338"},
        ],
    },
    "structure": {
        "headings": [{"page": 1, "text": "Calculus", "level": 1}, {"page": 2, "text": "Task", "level": 2}],
        "page_numbers": {"pages": [1, 2], "is_furniture": True},
        "auto_numbered_headings": False,
        "ordered_lists": [{"page": 2, "items": 2, "first_item_starts": "First"}],
        "tables": [{"page": 2, "rows": 2, "columns": 2}],
        "equation_numbers": [{"formula": "p1-d02", "number": "1"}],
    },
    "speech": {"formulas": [{"formula": "p2-d01", "any_of": ["limit"]}]},
}


def _block(id_, type_, page, **fields):
    return {"id": id_, "type": type_, "source_location": {"page_number": page}, **fields}


def _document(blocks, sections=None):
    return {"sections": sections or [{"id": "s1", "title": "Calculus", "level": 1, "blocks": blocks}]}


def _table(page, cells):
    return _block("t", "table", page, table_ast={
        "header": [{"cells": [{"text": cells[0][0]}, {"text": cells[0][1]}]}],
        "body": [{"cells": [{"text": c} for c in row]} for row in cells[1:]],
    })


GOOD = _document([], sections=[
    {"id": "s1", "title": "Calculus", "level": 1, "blocks": [
        _block("m1", "math", 1, text=r"$$s(t) = \frac{1}{2} a t^2$$", alt_text="s of t",
               metadata={"mathml": "<math/>", "formula_recognition": {"method": "math.recognize"}}),
        # The equation number comes as metadata instead of a \tag.
        _block("m2", "math", 1, text=r"v(t) = v_0 + a t", metadata={"equation_number": "1"}),
        _block("p1", "paragraph", 1, text=r"where $s_0 \in \mathbb{R}$ and $t^3$ hold"),
        # A lone digit that is not its page's number: a flattened numerator.
        _block("n1", "paragraph", 1, text="2"),
    ]},
    {"id": "s2", "title": "Task", "level": 2, "blocks": [
        _block("l1", "list", 2, ordered=True, items=["First item"]),
        _block("l2", "list", 2, ordered=True, items=["Second item"]),
        _table(2, [[r"$h \neq 0$", "value"], ["1", "−0,0833 (approx.)"]]),
        _block("m3", "math", 2, text=r"\lim_{h \to 0} f(h) = 12", alt_text="the limit of f"),
    ]},
])

# What a text-layer extraction delivers today.
FLAT = _document([
    _block("m1", "math", 1, text="s(t) = 1\n2\nat2"),
    _block("p1", "paragraph", 1, text="where s 0 ∈ R and t 3 hold"),
    _block("l1", "list", 2, ordered=False, items=["First item"]),
    _block("l2", "list", 2, ordered=False, items=["Second item"]),
    _table(2, [["h = 0", "value"], ["1", "0 , 0833"]]),
    _block("n2", "paragraph", 2, text="2"),
])


def test_a_faithful_document_passes_every_check():
    card = math_case.score_case(
        ROWS, EXPECTATIONS, GOOD, txt="h ≠ 0\nbody\n", pdf_text="Calculus\nTask\nh ≠ 0\n"
    )
    summary = card.summary()

    assert summary["display_found"] == 100.0
    # p1-d02 keeps its subscript but not the \tag: (100 + 50 + 100) / 3.
    assert summary["display_structure_recall"] == pytest.approx(83.3)
    assert summary["display_with_mathml"] == pytest.approx(33.3)
    assert summary["display_methods"] == {"math.recognize": 1, "extractor": 2}
    assert summary["inline_as_math"] == 100.0
    assert summary["table_math_cells"] == 100.0
    assert [c for c in (*card.text, *card.structure, *card.speech) if not c.passed] == []


def test_a_flattened_document_scores_the_losses():
    card = math_case.score_case(ROWS, EXPECTATIONS, FLAT, txt="h = 0\n̸\n2\n")
    summary = card.summary()
    failed = {c.id for c in (*card.text, *card.structure, *card.speech) if not c.passed}

    flat = card.display[0]
    assert flat["matched"] == "m1"
    assert flat["structure_recall"] == 0.0
    # Bag-of-token CDM still credits the letters; the structure recall does not.
    assert flat["cdm"] > 90
    assert summary["display_found"] == pytest.approx(33.3)
    assert summary["inline_as_math"] == 0.0
    assert summary["table_math_cells"] == 0.0
    assert failed == {
        "txt:not-equal", "txt:orphan-negation", "page-numbers:not-in-body",
        "heading:Task", "ordered-list:p2", "equation-number:p1-d02", "speech:p2-d01",
    }


def test_formulas_match_on_their_own_page_only():
    document = _document([_block("m", "math", 2, text=r"s(t) = \frac{1}{2} a t^2")])
    card = math_case.score_case(ROWS[:1], {}, document, txt="")

    assert card.display[0]["matched"] is None
    assert card.display[0]["cdm"] == 0.0


def test_one_block_is_never_matched_to_two_formulas():
    rows = [dict(ROWS[0], id="a"), dict(ROWS[0], id="b")]
    document = _document([_block("m", "math", 1, text=r"s(t) = \frac{1}{2} a t^2")])
    card = math_case.score_case(rows, {}, document, txt="")

    assert sorted(d["matched"] or "" for d in card.display) == ["", "m"]


def test_a_heading_on_another_page_does_not_count():
    document = _document([_block("h", "heading", 3, text="Task", level=2)], sections=[])
    card = math_case.score_case([], EXPECTATIONS, document, txt="")

    check = next(c for c in card.structure if c.id == "heading:Task")
    assert not check.passed
    assert check.detail == "not a heading"


def test_auto_numbered_headings_are_reported_from_the_pdf_text():
    card = math_case.score_case([], EXPECTATIONS, GOOD, txt="", pdf_text="1 Calculus\n1.1 Task\n")

    check = next(c for c in card.structure if c.id == "headings:not-auto-numbered")
    assert not check.passed
    assert "Calculus" in check.detail


def test_structure_recall_ignores_formulas_without_structure():
    assert math_case.structure_recall("x + 1", "x + 1") is None
    assert math_case.structure_recall(r"x^{2}", r"x^2 + y_1") == 50.0


def test_load_case_names_the_missing_clone(tmp_path):
    with pytest.raises(math_case.DatasetReferenceError, match="acessilia-dataset"):
        math_case.load_case(tmp_path)


def test_score_command_clears_previous_scorecards_when_retry_fails(tmp_path, capsys):
    case = tmp_path / "dataset" / "input" / "math-reference"
    case.mkdir(parents=True)
    with open(case / "ground_truth.csv", "w", encoding="utf-8", newline="") as fh:
        fh.write("id,manifest_id,page,kind,expected_latex,context,notes\n")
        fh.write('p1-d01,036,1,display,"x^2",,\n')
    (case / "expectations.json").write_text(json.dumps({"text": {}}), encoding="utf-8")
    canonical = tmp_path / "doc.json"
    canonical.write_text(json.dumps(_document([_block("m", "math", 1, text="x^2")])), encoding="utf-8")
    txt = tmp_path / "doc.txt"
    txt.write_text("x", encoding="utf-8")

    out = tmp_path / "out"
    args = [
        "--dataset", str(tmp_path / "dataset"), "score",
        "--canonical", str(canonical), "--txt", str(txt), "--out", str(out),
    ]
    code = math_case.main(args)

    assert code == 0
    assert "| Display CDM (mean) | 100.0 |" in capsys.readouterr().out
    report = json.loads((out / "scorecard.json").read_text(encoding="utf-8"))
    assert report["summary"]["display_formulas"] == 1
    assert (out / "scorecard.md").exists()
    metadata = json.loads((out / "run-metadata.json").read_text(encoding="utf-8"))
    assert metadata["runtime"]["python"]
    assert {"scorecard.json", "scorecard.md", "run-metadata.json"} <= set(metadata["artifacts"])
    assert metadata["artifact_storage"]["observability_export"] is False

    canonical.unlink()
    (out / "saved-output.txt").write_text("previous artifact", encoding="utf-8")
    assert math_case.main(args) == 1
    assert not (out / "scorecard.json").exists()
    assert not (out / "scorecard.md").exists()
    assert (out / "saved-output.txt").exists()
    metadata = json.loads((out / "run-metadata.json").read_text(encoding="utf-8"))
    assert metadata["status"] == "missing_artifact"
    assert metadata["stage"] == "artifact_read"


def test_structure_recall_sees_set_braces():
    # The CDM tokenizer drops every brace; the recall must still see \{ \}.
    assert math_case.structure_recall(r"h \in R : h \geq 0", r"\{h \in R : h \geq 0\}") == 50.0
    assert math_case.structure_recall(r"\{h \in R : h \geq 0\}", r"\{h \in R : h \geq 0\}") == 100.0


@pytest.mark.parametrize(
    "predicted, expected",
    [
        (r"\operatorname{l i m}_{h \to 0} f(h)", r"\lim_{h \to 0} f(h)"),
        (r"\operatorname*{l i m}_{h \to 0} f(h)", r"\lim_{h \to 0} f(h)"),
        (r"\operatorname{lim}_{h \to 0} f(h)", r"\lim_{h \to 0} f(h)"),
        (r"\operatorname{l\,i\,m}_{h \to 0} f(h)", r"\lim_{h \to 0} f(h)"),
        (r"\lim_{h \to 0} f(h)", r"\operatorname*{l i m}_{h \to 0} f(h)"),
        (r"\operatorname{s i n} x + \operatorname{c o s} x", r"\sin x + \cos x"),
        (r"\operatorname{sin}x", r"\sin x"),
        (r"\operatorname{l o g}_2 x + \operatorname{l n} x", r"\log_2 x + \ln x"),
        (r"\operatorname*{m a x}_{x \in A} f(x)", r"\max_{x \in A} f(x)"),
        # Portuguese operator aliases from docstruct.text.latex._FUNCTION_ALIASES.
        (r"\operatorname{s e n} x + \operatorname{t g} x", r"\sin x + \tan x"),
        (r"\sin x", r"\operatorname{sen} x"),
        ("\\operatorname*{m \u00e1 x}_{x \\in A} f(x)", r"\max_{x \in A} f(x)"),
    ],
)
def test_structure_recall_normalizes_operatorname_named_operators(predicted, expected):
    """#266: PP-FormulaNet's ``\\operatorname*?{l i m}`` (and sin/cos/log/... + pt-BR aliases)
    counts as the equivalent LaTeX operator command in structure recall."""
    assert math_case.structure_recall(predicted, expected) == 100.0


@pytest.mark.parametrize(
    "predicted, expected",
    [
        # Real p3-d04 LaTeX with \rightarrow instead of \to.
        (
            r"\operatorname{l i m}_{h \rightarrow 0} vm_2(h) = \operatorname{l i m}_{h \rightarrow 0} \frac{s(2 + h) - s(2)}{h} = 12.",
            r"\lim_{h \to 0} vm_2(h) = \lim_{h \to 0} \frac{s(2 + h) - s(2)}{h} = 12.",
        ),
        # Real p5-d02 LaTeX with \ldots instead of \cdots.
        (
            r"\frac{s(3 + h) - s(3)}{h} = \frac{\frac{1}{3 + h} - \frac{1}{3}}{h} = \ldots = -\frac{1}{(3 + h)3}.",
            r"\frac{s(3 + h) - s(3)}{h} = \frac{\frac{1}{3 + h} - \frac{1}{3}}{h} = \cdots = -\frac{1}{(3 + h)3}.",
        ),
        # Real p5-d03 LaTeX with \operatorname*, \rightarrow, \dots, and \dfrac.
        (
            r"v(t) = \operatorname*{l i m}_{h \rightarrow 0} \dfrac{s(t + h) - s(t)}{h} = \dots = \operatorname*{l i m}_{h \rightarrow 0} \dfrac{-1}{(t + h)t},",
            r"v(t) = \lim_{h \to 0} \frac{s(t + h) - s(t)}{h} = \cdots = \lim_{h \to 0} \frac{-1}{(t + h)t},",
        ),
        (r"h \ge -2 \text{ e } h \ne 0", r"h \geq -2 \text{ e } h \neq 0"),
        (r"\left(x \le 1\right)", r"\left(x \leq 1\right)"),
    ],
)
def test_structure_recall_equates_equivalent_commands(predicted, expected):
    """#266: equivalent LaTeX macros (\\rightarrow/\\to, \\ldots/\\dots/\\cdots,
    \\dfrac/\\tfrac/\\frac, \\ne/\\neq, \\ge/\\geq, \\le/\\leq) score 100%."""
    assert math_case.structure_recall(predicted, expected) == 100.0


def test_structure_recall_keeps_text_and_mathrm_distinct_and_preserves_command_prefixes():
    # \mathrm{e} vs \text{ e } is a content difference, not a macro synonym.
    assert math_case.structure_recall(r"\mathrm{e}", r"\text{ e }") == 0.0
    # \left must not be rewritten by \le -> \leq, nor \rightarrowtail by \rightarrow.
    assert math_case.structure_recall(r"\left(x\right)", r"\leq x") == 0.0
    assert math_case.structure_recall(r"a \rightarrowtail b", r"a \to b") == 0.0


def test_structure_recall_still_penalizes_flattened_named_operators():
    assert math_case.structure_recall("sin x", r"\sin x") == 0.0
    assert math_case.structure_recall("lim h -> 0", r"\lim_{h \to 0}") == 0.0


@pytest.mark.parametrize(
    "predicted, expected",
    [
        (r"\operatorname{D o m}(f) = \mathbb{R}", r"\mathrm{Dom}(f) = \mathbb{R}"),
        (r"\operatorname*{D o m}(f) = \mathbb{R}", r"\mathrm{Dom}(f) = \mathbb{R}"),
        (r"\mathrm{Dom}(f) = \mathbb{R}", r"\operatorname{D o m}(f) = \mathbb{R}"),
    ],
)
def test_structure_recall_equates_operatorname_and_mathrm(predicted, expected):
    """#266: custom ``\\operatorname{X}`` and ``\\mathrm{X}`` are equivalent."""
    assert math_case.structure_recall(predicted, expected) == 100.0


@pytest.mark.parametrize(
    "predicted, expected",
    [
        (r"v(t) = v_0 + a t \quad(1)", r"v(t) = v_0 + a t \tag{1}"),
        (r"v(t) = v_0 + a t \quad (2.1)", r"v(t) = v_0 + a t \tag{2.1}"),
        (r"v(t) = v_0 + a t \qquad(1)", r"v(t) = v_0 + a t \tag{1}"),
        (r"v(t) = v_0 + a t \qquad\text{(1)}", r"v(t) = v_0 + a t \tag{1}"),
        (r"v(t) = v_0 + a t \tag{1}", r"v(t) = v_0 + a t \quad(1)"),
        (r"$$v(t) = v_0 + a t \quad(1)$$", r"$$v(t) = v_0 + a t \tag{1}$$"),
    ],
)
def test_structure_recall_equates_trailing_quad_label_with_tag(predicted, expected):
    """#266: trailing ``\\quad(n)`` / ``\\qquad(n)`` counts as ``\\tag{n}``."""
    assert math_case.structure_recall(predicted, expected) == 100.0


def test_structure_recall_does_not_turn_non_label_quad_or_bare_parens_into_tag():
    # Mid-expression \quad is spacing, not an equation tag.
    assert math_case.structure_recall(r"x = 1 \quad y = 2", r"x = 1 \tag{2}") == 0.0
    # Non-numeric parenthesized expression after \quad is not an equation tag.
    assert math_case.structure_recall(r"x = 1 \quad (a + b)", r"x = 1 \tag{1}") == 0.0
    # Trailing operator before \quad(1) is refused by split_equation_number too.
    assert math_case.structure_recall(r"x = 1 + \quad(1)", r"x = 1 + \tag{1}") == 0.0
    # \qquad\mathrm{(1)} is not accepted by split_equation_number, so scorer matches it.
    assert math_case.structure_recall(r"x = 1 \qquad\mathrm{(1)}", r"x = 1 \tag{1}") == 0.0
    # Line break \\ followed by literal quad(1) is not \quad(1).
    assert math_case.structure_recall(r"x = 1 \\quad(1)", r"x = 1 \tag{1}") == 0.0
    # Bare (1) without LaTeX markup does not get free credit for \tag{1}.
    assert math_case.structure_recall(r"v(t) = v_0 + a t (1)", r"v(t) = v_0 + a t \tag{1}") == 50.0


def test_pp_formulanet_equivalences_match_vision_structure_recall_without_changing_cdm():
    """#266 acceptance: PP-FormulaNet spellings score the same structure recall
    as vision spellings while CDM stays untouched for bench comparability."""
    rows = [
        {"id": "f1", "page": "1", "kind": "display", "expected_latex": r"\lim_{h \to 0} \frac{f(h)}{h} \tag{1}"},
        {"id": "f2", "page": "1", "kind": "display", "expected_latex": r"\mathrm{Dom}(f) = \{x \in \mathbb{R} : x \geq 0\}"},
    ]
    pp_doc = _document([
        _block("m1", "math", 1, text=r"\operatorname*{l i m}_{h \to 0} \frac{f(h)}{h} \quad(1)"),
        _block("m2", "math", 1, text=r"\operatorname{D o m}(f) = \{x \in \mathbb{R} : x \geq 0\}"),
    ])
    vision_doc = _document([
        _block("m1", "math", 1, text=r"\lim_{h \to 0} \frac{f(h)}{h} \tag{1}"),
        _block("m2", "math", 1, text=r"\mathrm{Dom}(f) = \{x \in \mathbb{R} : x \geq 0\}"),
    ])

    pp_card = math_case.score_case(rows, {}, pp_doc, txt="")
    vision_card = math_case.score_case(rows, {}, vision_doc, txt="")

    assert pp_card.summary()["display_structure_recall"] == 100.0
    assert pp_card.summary()["display_structure_recall"] == vision_card.summary()["display_structure_recall"]
    # CDM keeps raw tokenization so it remains comparable with the bench harness.
    assert pp_card.display[0]["cdm"] < vision_card.display[0]["cdm"]


def test_display_delimiters_in_a_table_cell_count_as_math():
    for cell in (r"$$h \neq 0$$", r"\[h \neq 0\]"):
        document = _document([_table(2, [[cell, "v"], ["1", "2"]])])
        card = math_case.score_case([ROWS[5]], {}, document, txt="")

        assert card.tables[0]["as_math"], cell


def test_a_formula_inside_a_list_item_does_not_split_the_list():
    document = _document([
        _block("l1", "list", 2, ordered=True, items=["First item, whose formula is"]),
        _block("m", "math", 2, text=r"\frac{a}{b}"),
        _block("l2", "list", 2, ordered=True, items=["Second item"]),
        _block("p", "paragraph", 2, text="After the list."),
        _block("l3", "list", 2, ordered=True, items=["Another list"]),
    ])
    card = math_case.score_case([], {"structure": EXPECTATIONS["structure"]}, document, txt="")

    check = next(c for c in card.structure if c.id == "ordered-list:p2")
    assert check.passed, check.detail


def test_the_scorecard_says_which_outputs_it_scored():
    txt_only = math_case.score_case([], EXPECTATIONS, GOOD, txt="h ≠ 0\n")
    both = math_case.score_case([], EXPECTATIONS, GOOD, txt="h ≠ 0\n", pdf_text="h ≠ 0\n")

    assert txt_only.summary()["outputs"] == ["txt"]
    assert both.summary()["outputs"] == ["txt", "pdf_ua"]
    assert "| Outputs scored | txt, pdf_ua |" in both.to_markdown()


@pytest.mark.parametrize("continuation", ["paragraph", "table"])
def test_numbered_list_continues_across_item_content(continuation):
    document = _document([
        _block("l1", "list", 2, ordered=True, items=["First item"]),
        _block("content", continuation, 2, text="Content of the first item"),
        _block("l2", "list", 2, ordered=True, start=2, items=["Second item"]),
    ])
    card = math_case.score_case([], {"structure": EXPECTATIONS["structure"]}, document, txt="")
    check = next(c for c in card.structure if c.id == "ordered-list:p2")
    assert check.passed, check.detail


@pytest.mark.parametrize("next_fields", [
    {"ordered": True},
    {"ordered": True, "start": 3},
    {"ordered": False, "start": 2},
    {"ordered": True, "start": 2, "numbering": "lower-alpha"},
])
def test_list_content_does_not_join_an_unrelated_list(next_fields):
    blocks = [
        _block("l1", "list", 2, ordered=True, items=["First item"]),
        _block("p", "paragraph", 2, text="After the list"),
        _block("l2", "list", 2, items=["Unrelated item"], **next_fields),
    ]
    assert len(math_case._list_runs(blocks, 2)) == 2


def test_page_selection_filters_rows_and_their_expectation_dependencies():
    card = math_case.score_case(
        ROWS,
        EXPECTATIONS,
        GOOD,
        txt="",
        selection=EvaluationSelection(pages=(1,)),
    )

    assert {item["id"] for item in card.display} == {"p1-d01", "p1-d02"}
    assert {item["id"] for item in card.inline} == {"p1-i01", "p1-i02"}
    assert card.speech == []  # the only lexical rule is attached to page 2
    assert "p2-d01" not in card.criteria_ids
    assert any(item["id"] == "speech:p2-d01" for item in card.not_evaluated)


def test_page_selection_unknown_to_reference_is_an_error():
    with pytest.raises(math_case.DatasetReferenceError, match="absent from the reference"):
        math_case.score_case(
            ROWS, EXPECTATIONS, GOOD, txt="",
            selection=EvaluationSelection(pages=(3,)),
        )


def test_object_and_task_selection_report_only_executed_criterion_ids():
    object_card = math_case.score_case(
        ROWS, EXPECTATIONS, GOOD, txt="",
        selection=EvaluationSelection(object_ids=("p1-d01",)),
    )
    assert object_card.criteria_ids == ["p1-d01", "speech-presence:p1-d01"]
    assert {item["id"] for item in object_card.display} == {"p1-d01"}

    speech_card = math_case.score_case(
        ROWS, EXPECTATIONS, GOOD, txt="",
        selection=EvaluationSelection(tasks=("math_formula_speech",)),
    )
    assert [check.id for check in speech_card.speech] == ["speech:p2-d01"]
    assert speech_card.criteria_ids == ["speech-presence:p1-d01", "speech-presence:p1-d02", "speech-presence:p2-d01", "speech:p2-d01"]
    assert speech_card.summary()["speech_presence"] == {
        "passed": 2,
        "total": 3,
        "criterion_ids": ["speech-presence:p1-d01", "speech-presence:p1-d02", "speech-presence:p2-d01"],
        "unit": "display formulas with a non-empty spoken form",
        "status": "evaluated",
    }
    assert speech_card.summary()["speech_lexical_checks"]["total"] == 1
    assert speech_card.summary()["speech_lexical_checks"]["eligible_formulas_in_selection"] == 3
    assert speech_card.summary()["text_checks"] == "not evaluated"


@pytest.mark.parametrize("boundary,page", [("heading", 2), ("paragraph", 3)])
def test_numbered_list_continuation_stops_at_a_heading_or_page(boundary, page):
    blocks = [
        _block("l1", "list", 2, ordered=True, items=["First item"]),
        _block("boundary", boundary, page, text="New section or page"),
        _block("l2", "list", 2, ordered=True, start=2, items=["Second item"]),
    ]
    assert len(math_case._list_runs(blocks, 2)) == 2


def test_explicit_continuation_follows_multiple_legacy_item_blocks():
    blocks = [
        _block("l1", "list", 2, ordered=True, items=["First"]),
        _block("l2", "list", 2, ordered=True, items=["Second"]),
        _block("t", "table", 2),
        _block("l3", "list", 2, ordered=True, start=3, items=["Third"]),
    ]
    assert math_case._list_runs(blocks, 2) == [
        {"ordered": True, "items": ["First", "Second", "Third"]}
    ]


@pytest.mark.parametrize("second_start", [None, 1])
def test_adjacent_lists_with_different_parents_do_not_hide_a_restart(second_start):
    second = _block("l2", "list", 2, ordered=True, items=["C"],
                    metadata={"parent_id": "second-list"})
    if second_start is not None:
        second["start"] = second_start
    blocks = [
        _block("l1", "list", 2, ordered=True, items=["A", "B"],
               metadata={"parent_id": "first-list"}),
        second,
    ]
    assert [run["items"] for run in math_case._list_runs(blocks, 2)] == [["A", "B"], ["C"]]


@pytest.mark.parametrize("content", [None, "math", "paragraph", "table"])
def test_explicit_continuation_can_change_source_parent(content):
    blocks = [_block("l1", "list", 2, ordered=True, items=["A"],
                     metadata={"parent_id": "first-list"})]
    if content:
        blocks.append(_block("content", content, 2))
    blocks.append(_block("l2", "list", 2, ordered=True, start=2, items=["B"],
                         metadata={"parent_id": "second-list"}))
    assert [run["items"] for run in math_case._list_runs(blocks, 2)] == [["A", "B"]]


@pytest.mark.parametrize("boundary", ["code", "image", "note", "warning", "details", "quote", "unknown"])
def test_non_item_content_ends_a_list_run(boundary):
    blocks = [
        _block("l1", "list", 2, ordered=True, items=["A"]),
        _block("boundary", boundary, 2),
        _block("l2", "list", 2, ordered=True, start=2, items=["B"]),
    ]
    assert [run["items"] for run in math_case._list_runs(blocks, 2)] == [["A"], ["B"]]


# ── compare ──


def _math(text, *, method="math.recognize", mathml="<math/>", alt="x", page=1):
    return {
        "type": "math", "text": text, "alt_text": alt,
        "source_location": {"page_number": page},
        "metadata": {"mathml": mathml, "formula_recognition": {"method": method, "text_agreement": 1.0}},
    }


def _doc(*blocks, warnings=()):
    return {"sections": [{"blocks": list(blocks)}], "technical_warnings": list(warnings)}


def _picture(alt, *, by_vision=True):
    metadata = {"vision_description_complete": True, "vision_confidence": 0.9} if by_vision else {}
    return {"type": "image", "alt_text": alt, "metadata": metadata, "source_location": {"page_number": 1}}


def _compared_table(rows, *, text="", review=None):
    metadata = {"table_review": review} if review else {}
    return {"type": "table", "rows": rows, "text": text, "metadata": metadata,
            "source_location": {"page_number": 5}}


PARAGRAPH = {"type": "paragraph", "text": "Let $x^2$ be the area.", "source_location": {"page_number": 1}}


def _names(items):
    return [name for _, name, _, _ in items]


def test_identical_outputs_agree() -> None:
    document = _doc(PARAGRAPH, _math("x=1"), _picture("A chart."), _compared_table([["a", "b"]]))

    comparison = math_case.compare_documents(document, json.loads(json.dumps(document)))

    assert (comparison.formulas, comparison.differences, comparison.vision) == (1, [], [])


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"mathml": "<math><mi>y</mi></math>"}, "mathml"),
        ({"alt": "y"}, "alt_text"),
        ({"method": "math.recognize#2"}, "method"),
        ({"method": "vision"}, "method"),
    ],
)
def test_a_formula_field_that_changed_is_a_difference(change, field) -> None:
    comparison = math_case.compare_documents(_doc(_math("x=1")), _doc(_math("x=1", **change)))

    assert [(where, name) for where, name, _, _ in comparison.differences] == [("formula 1 (p. 1)", field)]


def test_a_formula_a_vision_model_read_differently_is_listed_apart_with_what_follows() -> None:
    base = _doc(_math("x=1", method="vision"))
    candidate = _doc(_math("x = 1", method="vision", mathml="<math><mi>x</mi></math>", alt="y"))

    comparison = math_case.compare_documents(base, candidate)

    assert comparison.differences == []
    assert set(_names(comparison.vision)) == {"text", "mathml", "alt_text"}


def test_the_same_vision_reading_with_a_different_mathml_is_a_difference() -> None:
    """The chain converted the same LaTeX differently: that is the core's, not the model's."""
    base = _doc(_math("x=1", method="vision"))
    candidate = _doc(_math("x=1", method="vision", mathml="<math><mi>y</mi></math>"))

    comparison = math_case.compare_documents(base, candidate)

    assert _names(comparison.differences) == ["mathml"]
    assert comparison.vision == []


def test_a_description_is_the_model_s_only_when_the_picture_stage_says_so() -> None:
    described = math_case.compare_documents(_doc(_picture("A chart.")), _doc(_picture("A bar chart.")))
    fallback = math_case.compare_documents(
        _doc(_picture("Figure 1", by_vision=False)), _doc(_picture("Figure 2", by_vision=False))
    )

    assert (described.differences, _names(described.vision)) == ([], ["alt_text"])
    assert (_names(fallback.differences), fallback.vision) == (["alt_text"], [])


def test_a_table_read_again_from_its_image_is_vision_written() -> None:
    reviewed = math_case.compare_documents(
        _doc(_compared_table([["a", "b"]], review={"outcome": "replaced"})),
        _doc(_compared_table([["a b"]], review={"outcome": "kept"})),
    )
    extracted = math_case.compare_documents(_doc(_compared_table([["a", "b"]])), _doc(_compared_table([["a b"]])))

    assert (reviewed.differences, set(_names(reviewed.vision))) == ([], {"shape", "cells"})
    assert set(_names(extracted.differences)) == {"shape", "cells"}


def test_a_table_s_text_and_shape_are_compared() -> None:
    text = math_case.compare_documents(_doc(_compared_table([["a"]], text="Table A")), _doc(_compared_table([["a"]], text="Table B")))
    shape = math_case.compare_documents(
        _doc(_compared_table([["a", "b"], ["c", "d"]])), _doc(_compared_table([["a"], ["b"], ["c"], ["d"]]))
    )

    assert _names(text.differences) == ["text"]
    assert _names(shape.differences) == ["shape"]


def test_structure_inline_math_and_warnings_are_compared() -> None:
    base = _doc(PARAGRAPH, _math("x=1"), warnings=["w"])
    candidate = _doc({**PARAGRAPH, "text": "Let $x^3$ be the area."}, warnings=[])

    names = set(_names(math_case.compare_documents(base, candidate).differences))

    assert {"blocks", "technical_warnings", "inline math", "text"} <= names


def test_a_structure_change_counts_even_when_a_vision_answer_caused_it() -> None:
    """A formula the model took for a picture changes the structure: inspect it, it fails."""
    base = _doc(_math("x=1", method="vision"))
    candidate = _doc(_picture("A drawing."))

    assert "blocks" in _names(math_case.compare_documents(base, candidate).differences)


def test_compare_exits_on_differences_only_and_writes_its_report(tmp_path, capsys) -> None:
    def write(name, document):
        path = tmp_path / name
        path.write_text(json.dumps(document), encoding="utf-8")
        return str(path)

    base = write("base.json", _doc(_math("x=1"), _picture("A chart.")))
    vision_only = write("vision.json", _doc(_math("x=1"), _picture("A bar chart.")))
    other = write("other.json", _doc(_math("x=1", mathml=""), _picture("A chart.")))

    assert math_case.main(["compare", base, vision_only, "--out", str(tmp_path / "v")]) == 0
    assert math_case.main(["compare", base, other, "--out", str(tmp_path / "d")]) == 1
    report = json.loads((tmp_path / "d" / "comparison.json").read_text(encoding="utf-8"))
    assert report["gate"]["kind"] == "parity"
    assert report["differences"][0]["field"] == "mathml"
    markdown = (tmp_path / "v" / "comparison.md").read_text(encoding="utf-8")
    assert "gate: parity" in markdown
    assert "differences: **0**" in markdown
    assert "## Vision-written differences" in markdown and "| block 2 (image, p. 1) | alt_text |" in markdown
    assert "differences: **1**" in capsys.readouterr().out


# ── formulas (atomic capabilities) ──


def test_formulas_command_evaluates_display_formulas_via_the_atomic_capabilities(
    tmp_path, monkeypatch, capsys
) -> None:
    from acessilia_sdk.toolbox.clients.math import (
        MathRecognition,
        RecognitionCandidate,
        RecognitionProvenance,
    )
    from scripts.bench import toolbox

    case = tmp_path / "dataset" / "input" / "math-reference"
    case.mkdir(parents=True)
    pdf = case / math_case.CASE_PDF
    pdf.write_bytes(b"%PDF-1.7\n")
    with open(case / "ground_truth.csv", "w", encoding="utf-8", newline="") as fh:
        fh.write("id,manifest_id,page,kind,expected_latex,context,notes\n")
        fh.write('p1-d01,036,1,display,"s(t) = \\frac{1}{2} a t^2",,\n')
        fh.write('p2-d01,036,2,display,"x + 1",,\n')
    (case / "expectations.json").write_text(
        json.dumps({"speech": {"formulas": [{"formula": "p1-d01", "any_of": ["half"]}]}}),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        toolbox,
        "extract_structure",
        lambda path, provider=None: {
            "document": {
                "elements": [
                    {"id": "t1", "type": "paragraph", "text": "Ignore prose", "reading_order": 0},
                    {
                        "id": "f1",
                        "type": "formula",
                        "text": "s(t) = 1/2 at2",
                        "reading_order": 1,
                        "provenance": [
                            {
                                "page_number": 1,
                                "bbox": {
                                    "left": 10, "top": 20, "right": 110, "bottom": 60,
                                    "coord_origin": "TOPLEFT",
                                },
                            }
                        ],
                    },
                    {
                        "id": "f2",
                        "type": "formula",
                        "text": "$x + 1$",
                        "reading_order": 2,
                        "provenance": [{"page_number": 2}],
                    },
                ]
            }
        },
    )

    seen_calls: list[tuple[int, object, str | None, str | None, str]] = []

    def fake_chain(
        source, *, page_number, box, language="pt-BR", recognize_provider=None, transform_provider=None, **_kwargs
    ):
        seen_calls.append((page_number, box, recognize_provider, transform_provider, language))
        if box is None:
            return FormulaChain(Crop(None, page_number, reason="no usable box"), None, "", None)
        crop = Crop(
            b"\x89PNG", page_number, (10.0, 20.0, 110.0, 60.0),
            step=Step("pdf.render", "pymupdf-pdf", {"page_number": page_number}),
        )
        recognition = Recognition(
            MathRecognition(
                outcome="recognized",
                candidates=(
                    RecognitionCandidate(r"s(t) = \frac{1}{2} a t^2", 0.95, None),
                ),
                equation_number={"label": "", "stripped_latex": ""},
                provenance=RecognitionProvenance(
                    capability="math.recognize",
                    capability_version=2,
                    provider=recognize_provider or "rapid-latex-ocr",
                    provider_version="0.1",
                    docstruct_version="0.6.2",
                    cache_hit=False,
                    recognition_mode="remote_ocr",
                ),
            ),
            step=Step(
                "math.recognize",
                recognize_provider or "rapid-latex-ocr",
                {"language": language},
            ),
        )
        speech = Speech(
            "<math><mfrac/></math>",
            "s of t equals half a t squared",
            (
                Step("math.convert", transform_provider or "math-speech", {"direction": "latex-to-mathml"}),
                Step("math.verbalize", transform_provider or "math-speech", {"language": language}),
            ),
        )
        return FormulaChain(crop, recognition, r"s(t) = \frac{1}{2} a t^2", speech)

    monkeypatch.setattr(toolbox, "run_formula_chain", fake_chain)

    out_dir = tmp_path / "out"
    code = math_case.main([
        "--dataset", str(tmp_path / "dataset"),
        "formulas",
        "--recognize-provider", "rapid-latex-ocr",
        "--transform-provider", "math-speech",
        "--language", "en",
        "--out", str(out_dir),
    ])

    assert code == 0
    assert len(seen_calls) == 2
    assert seen_calls[0][0] == 1 and seen_calls[0][1] is not None
    assert seen_calls[0][2:] == ("rapid-latex-ocr", "math-speech", "en")
    assert seen_calls[1][0] == 2 and seen_calls[1][1] is None

    output = capsys.readouterr().out
    assert "| Outputs scored | formula_chain |" in output
    assert "| Display formulas found | 100.0% |" in output
    assert "| Display CDM (mean) | 100.0 |" in output
    report = json.loads((out_dir / "scorecard.json").read_text(encoding="utf-8"))
    config = json.loads((out_dir / "run-metadata.json").read_text(encoding="utf-8"))
    assert config["configuration"]["recognize_provider"] == "rapid-latex-ocr"
    assert report["summary"]["display_with_mathml"] == 50.0
    assert report["summary"]["display_with_speech"] == 50.0
    assert report["summary"]["display_methods"] == {"math.recognize": 1, "extractor": 1}
    assert report["summary"]["speech_checks"] == "1/1"
    canonical = json.loads((out_dir / "canonical.json").read_text(encoding="utf-8"))
    assert [
        step["capability"]
        for step in canonical["sections"][0]["blocks"][0]["metadata"]["formula_recognition"]["steps"]
    ] == ["pdf.render", "math.recognize", "math.convert", "math.verbalize"]


@pytest.mark.parametrize(
    ("option", "variable", "expected"),
    [
        ("from-option", "from-variable", "from-option"),
        (None, "from-variable", "from-variable"),
        (None, None, provider_default("toolbox_math_recognize_v2_provider")),
    ],
    ids=["option", "variable", "default"],
)
def test_formulas_command_records_the_provider_it_used(
    tmp_path, monkeypatch, option, variable, expected
) -> None:
    monkeypatch.delenv("TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER", raising=False)
    if variable is not None:
        monkeypatch.setenv("TOOLBOX_MATH_RECOGNIZE_V2_PROVIDER", variable)
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")
    monkeypatch.setattr(math_case, "resolve_case", lambda *_args, **_kwargs: ([], {}, {}))
    monkeypatch.setattr(
        math_case, "run_formula_evaluation", lambda *_args, **_kwargs: {"sections": []}
    )
    out = tmp_path / "out"
    override = ["--recognize-provider", option] if option else []

    math_case.main(["formulas", "--pdf", str(pdf), "--out", str(out), *override])

    metadata = json.loads((out / "run-metadata.json").read_text(encoding="utf-8"))
    assert metadata["configuration"]["recognize_provider"] == expected


def test_run_formula_evaluation_handles_provenance_shapes_and_page_coercion(
    tmp_path, monkeypatch
) -> None:
    from scripts.bench import toolbox

    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")
    box = {"left": 10, "top": 20, "right": 110, "bottom": 60, "coord_origin": "TOPLEFT"}
    monkeypatch.setattr(
        toolbox,
        "extract_structure",
        lambda path, provider=None: {
            "document": {
                "elements": [
                    {
                        "id": "f-dict",
                        "type": "formula",
                        "text": "$a$",
                        "reading_order": 0,
                        "provenance": {"page_number": "2", "bbox": box},
                    },
                    {
                        "id": "f-float",
                        "type": "formula",
                        "text": "$b$",
                        "reading_order": 1,
                        "provenance": [None, {"page_number": 3.0, "bbox": box}],
                    },
                    {
                        "id": "f-bad-page",
                        "type": "formula",
                        "text": "$c$",
                        "reading_order": 2,
                        "provenance": [{"page_number": "abc", "bbox": box}],
                    },
                ]
            }
        },
    )
    seen_pages: list[int] = []

    def fake_chain(source, *, page_number, box, **_kwargs):
        seen_pages.append(page_number)
        return FormulaChain(Crop(None, page_number, reason="stub"), None, "", None)

    monkeypatch.setattr(toolbox, "run_formula_chain", fake_chain)

    document = math_case.run_formula_evaluation(pdf)

    assert seen_pages == [2, 3, 0]
    blocks = document["sections"][0]["blocks"]
    assert blocks[0]["source_location"] == {"page_number": 2}
    assert blocks[1]["source_location"] == {"page_number": 3}
    assert blocks[2]["source_location"] == {}
    assert any("unusable page_number 'abc'" in w for w in document.get("technical_warnings", []))


def test_run_formula_evaluation_degrades_on_invalid_input_and_stops_after_outage(
    tmp_path, monkeypatch
) -> None:
    from acessilia_sdk.toolbox.errors import (
        ToolboxInvalidInput,
        ToolboxProviderUnavailable,
    )
    from scripts.bench import toolbox

    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7\n")
    box = {"left": 10, "top": 20, "right": 110, "bottom": 60, "coord_origin": "TOPLEFT"}
    monkeypatch.setattr(
        toolbox,
        "extract_structure",
        lambda path, provider=None: {
            "document": {
                "elements": [
                    {"id": "f1", "type": "formula", "text": "$a$", "reading_order": 0,
                     "provenance": [{"page_number": 1, "bbox": box}]},
                    {"id": "f2", "type": "formula", "text": "$b$", "reading_order": 1,
                     "provenance": [{"page_number": 1, "bbox": box}]},
                    {"id": "f3", "type": "formula", "text": "$c$", "reading_order": 2,
                     "provenance": [{"page_number": 2, "bbox": box}]},
                    {"id": "f4", "type": "formula", "text": "$d$", "reading_order": 3,
                     "provenance": [{"page_number": 2, "bbox": box}]},
                ]
            }
        },
    )

    calls = 0

    def fake_chain(source, *, page_number, box, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ToolboxInvalidInput("bad crop")
        if calls == 2:
            return FormulaChain(Crop(b"\x89PNG", page_number, (10.0, 20.0, 110.0, 60.0)), None, "b_rec", None)
        raise ToolboxProviderUnavailable("down")

    monkeypatch.setattr(toolbox, "run_formula_chain", fake_chain)

    document = math_case.run_formula_evaluation(pdf)

    # f1 invalid input does not stop f2; f3 outage skips f4.
    assert calls == 3
    blocks = document["sections"][0]["blocks"]
    assert blocks[0]["text"] == "a"
    assert "ToolboxInvalidInput" in blocks[0]["metadata"]["formula_recognition"]["error"]
    assert blocks[1]["text"] == "b_rec"
    assert blocks[1]["metadata"]["formula_recognition"]["method"] == "math.recognize"
    assert blocks[2]["text"] == "c"
    assert "ToolboxProviderUnavailable" in blocks[2]["metadata"]["formula_recognition"]["error"]
    assert blocks[3]["text"] == "d"
    assert blocks[3]["metadata"]["formula_recognition"]["skipped_after_outage"] == "ToolboxProviderUnavailable"
    assert len(document.get("technical_warnings", [])) == 2


def test_formulas_command_reports_structure_extraction_failure_typed(
    tmp_path, monkeypatch, capsys
) -> None:
    from acessilia_sdk.toolbox.errors import ToolboxProviderUnavailable
    from scripts.bench import toolbox

    case = tmp_path / "dataset" / "input" / "math-reference"
    case.mkdir(parents=True)
    (case / math_case.CASE_PDF).write_bytes(b"%PDF-1.7\n")
    (case / "ground_truth.csv").write_text(
        "id,manifest_id,page,kind,expected_latex,context,notes\n", encoding="utf-8"
    )
    (case / "expectations.json").write_text("{}", encoding="utf-8")

    def fail_extract(path, provider=None):
        raise ToolboxProviderUnavailable("unreachable")

    monkeypatch.setattr(toolbox, "extract_structure", fail_extract)

    code = math_case.main(["--dataset", str(tmp_path / "dataset"), "formulas", "--out", str(tmp_path / "out")])

    assert code == 1
    assert capsys.readouterr().err.startswith("error: ToolboxProviderUnavailable: ")
    metadata = json.loads((tmp_path / "out" / "run-metadata.json").read_text())
    assert metadata["status"] == "execution_failure"
    assert metadata["error_type"] == "ToolboxProviderUnavailable"
