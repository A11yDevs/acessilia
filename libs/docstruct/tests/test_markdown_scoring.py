import pytest

from docstruct.evaluation.holdout import evaluate_candidate, partition
from docstruct.evaluation.markdown import score_markdown_page

TABLE = "<table><tr><td>1</td></tr></table>"


def test_identical_pages_score_full():
    md = f"# T\n\nText\n\n{TABLE}\n\n$$\nx^2\n$$\n"
    page = score_markdown_page("p1", md, md)
    assert page.text_ed == 0.0
    assert page.reading_order == pytest.approx(100.0)
    assert page.teds == pytest.approx(100.0)
    assert page.cdm == pytest.approx(100.0)
    assert page.overall() == pytest.approx(100.0)


def test_components_absent_on_either_side_are_not_scorable():
    page = score_markdown_page("p1", f"Text\n\n{TABLE}", "Text\n\n$$x$$")
    assert page.teds is None
    assert page.cdm is None


def test_tables_and_formulas_pair_by_order():
    other = "<table><tr><td>2</td></tr></table>"
    page = score_markdown_page("p1", f"{TABLE}\n\n{TABLE}", f"{TABLE}\n\n{other}")
    assert 50.0 < page.teds < 100.0


@pytest.mark.parametrize("component, element", [("teds", TABLE), ("cdm", "$$x$$")])
@pytest.mark.parametrize("predicted_count, reference_count, expected", [
    (0, 1, 0.0), (1, 2, 50.0), (2, 1, 50.0),
])
def test_unmatched_elements_count_as_zero(
    component, element, predicted_count, reference_count, expected
):
    prediction = "\n\n".join([element] * predicted_count)
    reference = "\n\n".join([element] * reference_count)
    page = score_markdown_page("p1", prediction, reference, penalize_unmatched=True)

    assert getattr(page, component) == expected


@pytest.mark.parametrize("metric, specificity, element", [
    ("teds", "table_specificity", TABLE),
    ("cdm", "formula_specificity", "$$x$$"),
])
def test_false_positives_have_separate_scores(metric, specificity, element):
    baseline = score_markdown_page("p1", element, "", penalize_unmatched=True)
    candidate = score_markdown_page("p1", "", "", penalize_unmatched=True)

    assert getattr(baseline, metric) is None
    assert getattr(candidate, metric) is None
    assert getattr(baseline, specificity) == 0.0
    assert getattr(candidate, specificity) == 100.0


def test_sparse_tables_cannot_hide_total_extraction_loss():
    positive = score_markdown_page("table", TABLE, TABLE, penalize_unmatched=True)
    negative = score_markdown_page("text", "text", "text", penalize_unmatched=True)
    missed = score_markdown_page("table", "", TABLE, penalize_unmatched=True)
    base, candidate = {}, {}
    for subset in ("tune", "hold"):
        doc = next(str(i) for i in range(20) if partition(f"{i}_page_1") == subset)
        for page in range(1, 501):
            window = f"{doc}_page_{page}"
            base[window] = {
                "text": 90.0,
                "reading_order": 90.0,
                "teds": positive.teds if page == 1 else negative.teds,
            }
            candidate[window] = {"text": 91.0, "reading_order": 90.0,
                                 "teds": missed.teds if page == 1 else negative.teds}

    verdict = evaluate_candidate(base, candidate)

    assert not verdict.accepted
    assert verdict.metric_deltas["tune_teds"] == verdict.metric_deltas["hold_teds"] == -100.0


def test_table_false_positive_regression_can_block_without_contributing_to_overall():
    base, candidate = {}, {}
    for subset in ("tune", "hold"):
        doc = next(str(i) for i in range(20) if partition(f"{i}_page_1") == subset)
        window = f"{doc}_page_1"
        base[window] = {"text": 90.0, "reading_order": 90.0, "table_specificity": 100.0}
        candidate[window] = {"text": 91.0, "reading_order": 90.0, "table_specificity": 0.0}

    verdict = evaluate_candidate(base, candidate, regression_metrics=("table_specificity",))

    assert not verdict.accepted
    assert verdict.tune_delta == pytest.approx(0.5)
    assert verdict.metric_deltas["tune_table_specificity"] == -100.0
