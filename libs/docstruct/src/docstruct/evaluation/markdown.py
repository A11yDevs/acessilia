"""Score one predicted markdown page against its ground truth.

Both sides use the benchmark markdown that ``docstruct.export.markdown``
emits: blocks separated by blank lines, tables as HTML ``<table>`` and display
formulas as ``$$...$$``. Port of ``scripts/drbench/eval_run.py`` (tag
drbench-2026-snapshot).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from docstruct.evaluation.metrics import (
    PageScores,
    cdm_score,
    reading_order_score,
    teds_score,
    text_ed,
)
from docstruct.export.markdown import bare_latex

TABLE_RE = re.compile(r"<table.*?</table>", re.DOTALL | re.IGNORECASE)
DISPLAY_FORMULA_RE = re.compile(r"\$\$(.+?)\$\$", re.DOTALL)


@dataclass
class MarkdownPageScores(PageScores):
    """Specificity on pages without the corresponding reference element."""

    table_specificity: float | None = None
    formula_specificity: float | None = None


def score_markdown_page(
    item_id: str, pred_md: str, gt_md: str, *, penalize_unmatched: bool = False
) -> MarkdownPageScores:
    """Text, reading order, TEDS and CDM of one page.

    Tables and formulas are paired by order of appearance; a component is
    non-scorable (``None``) when either side has none of that element, unless
    ``penalize_unmatched`` is set. With that policy unmatched elements on
    reference-positive pages contribute zero. On reference-negative pages,
    specificity is 100 for no predicted elements and zero otherwise.
    """
    pred_tables, gt_tables = _tables(pred_md), _tables(gt_md)
    pred_formulas, gt_formulas = _formulas(pred_md), _formulas(gt_md)
    return MarkdownPageScores(
        item_id=item_id,
        text_ed=text_ed(pred_md, gt_md),
        reading_order=reading_order_score(_blocks(pred_md), _blocks(gt_md)),
        teds=_pairwise_mean(pred_tables, gt_tables, teds_score, penalize_unmatched),
        cdm=_pairwise_mean(pred_formulas, gt_formulas, cdm_score, penalize_unmatched),
        table_specificity=_specificity(pred_tables) if penalize_unmatched and not gt_tables else None,
        formula_specificity=(
            _specificity(pred_formulas) if penalize_unmatched and not gt_formulas else None
        ),
    )


def _blocks(md: str) -> list[str]:
    return [b for b in md.split("\n\n") if b.strip()]


def _tables(md: str) -> list[str]:
    return [m.group(0) for m in TABLE_RE.finditer(md)]


def _formulas(md: str) -> list[str]:
    return [bare_latex(m.group(1)) for m in DISPLAY_FORMULA_RE.finditer(md)]


def _specificity(preds: list[str]) -> float:
    return 0.0 if preds else 100.0


def _pairwise_mean(
    preds: list[str],
    gts: list[str],
    metric: Callable[[str, str], float | None],
    penalize_unmatched: bool,
) -> float | None:
    if not gts:
        return None
    valid = [v for v in (metric(p, g) for p, g in zip(preds, gts)) if v is not None]
    unmatched = abs(len(preds) - len(gts)) if penalize_unmatched else 0
    denominator = len(valid) + unmatched
    return sum(valid) / denominator if denominator else None


__all__ = ["MarkdownPageScores", "score_markdown_page"]
