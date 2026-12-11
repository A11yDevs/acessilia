"""Scorecard of a whole-document math case (acessilia-dataset ``math-reference``).

    python -m scripts.bench.math_case score    --canonical doc.json --txt doc.txt [--pdf-ua doc.pdf_ua.pdf]
    python -m scripts.bench.math_case run      [--pdf input.pdf] [--out var/bench/math-reference/<run>]
    python -m scripts.bench.math_case formulas [--pdf input.pdf] [--out var/bench/math-reference/<run>]
    python -m scripts.bench.math_case compare  base/canonical.json candidate/canonical.json [--out DIR]

``score`` reads a job's canonical document and plain-text output; ``run``
processes the reference PDF through the core first (it needs a running
Toolbox and model provider) and then scores it; ``formulas`` evaluates the
PDF's display formulas directly via the SDK's ``acessilia_sdk.operations.formula``
chain (no core or agent stack needed). The ground truth is
``input/math-reference/{ground_truth.csv,expectations.json}`` of the dataset
clone at ``$ACESSILIA_TEST_DATASET_DIR`` (default ``tests/dataset``).

The scorecard measures what a reader of the accessible output gets:

- display formulas, matched to the ground truth on the same page: CDM, the
  recall of structural tokens (``\\frac``, ``^``, ``_``, ``\\lim``...), which
  flattened text-layer formulas lose and bag-of-token CDM barely penalizes,
  and whether each one has MathML and a spoken form;
- inline expressions and table cells delivered as math (``$...$``);
- text, structure and speech checks from ``expectations.json``.

Like the rest of the harness, the numbers track deltas between runs; they are
not an official evaluation.

``compare`` checks that two outputs of the same document agree, field by field,
for a change that should not alter them (a refactoring, ADR-0017's parity of
the formula chain): every formula's LaTeX, MathML, spoken form, recognition
method and text layer, the inline expressions, the block structure and the
technical warnings. What a vision model wrote may differ between any two runs,
so those differences are listed apart: the LaTeX of a formula it read (and
what the core derives from that LaTeX, when the LaTeX differs), a description
the picture stage marks as the model's, and a table the data agent read again
from its image. Everything else is a difference, and the command exits with 1:
the recognition method, a fallback alt text, the block structure and the
technical warnings count even when a vision model's answer caused them.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator

from docstruct.evaluation.metrics import cdm_score
from docstruct.evaluation.metrics.cdm import _tokens
from docstruct.text.equations import _SPACED, split_equation_number
from docstruct.text.latex import (
    _FUNCTION_ALIASES,
    _FUNCTION_NAMES,
    _OPERATORNAME_RE,
    bare_latex,
)

REPO = Path(__file__).resolve().parents[2]
CASE_DIR = Path("input") / "math-reference"
CASE_PDF = "velocidade-instantanea.pdf"

#: CDM a predicted span needs to count as the expected inline expression or
#: table cell. Inline expressions are short, so anything lower is usually a
#: different expression sharing a few letters.
MATCH_CDM = 80.0

#: Standard LaTeX named operators, built from ``docstruct.text.latex._FUNCTION_NAMES``
#: so the scorer stays in step with the library (#266).
_NAMED_OPERATORS = frozenset(_FUNCTION_NAMES)

#: Tokens that carry 2-D or symbolic structure. Text-layer extraction keeps
#: the letters and digits of a formula but drops these, so their recall is
#: what separates real LaTeX from a flattened formula.
STRUCTURE_TOKENS = frozenset({
    "^", "_", "\\frac", "\\dfrac", "\\tfrac", "\\to", "\\mathbb", "\\neq", "\\ne",
    "\\geq", "\\ge", "\\leq", "\\le", "\\in", "\\cup", "\\infty", "\\cdot", "\\cdots",
    "\\tag", "\\mathrm", "\\text", "\\quad", "\\lbrace", "\\rbrace",
    *(f"\\{name}" for name in _NAMED_OPERATORS),
})

#: Set braces as commands. The CDM tokenizer turns every brace, escaped ones
#: included, into a token boundary, so ``\{``/``\}`` would never reach the
#: recall; their command spellings survive it.
_SET_BRACES = (("\\{", "\\lbrace "), ("\\}", "\\rbrace "))

#: Equivalent LaTeX macro spellings folded to a canonical structural token
#: before counting structure recall (#266): commands that render and speak the
#: same (e.g. ``\rightarrow``/``\to``, ``\ldots``/``\dots``/``\cdots``,
#: ``\dfrac``/``\tfrac``/``\frac``, ``\ne``/``\neq``, ``\ge``/``\geq``, ``\le``/``\leq``).
_EQUIVALENT_COMMANDS: dict[str, str] = {
    r"\rightarrow": r"\to",
    r"\ldots": r"\cdots",
    r"\dots": r"\cdots",
    r"\dfrac": r"\frac",
    r"\tfrac": r"\frac",
    r"\ne": r"\neq",
    r"\ge": r"\geq",
    r"\le": r"\leq",
}

#: Whole LaTeX control words, so macro folding never rewrites a prefix like
#: ``\left`` via ``\le`` or ``\rightarrowtail`` via ``\rightarrow``.
_COMMAND_RE = re.compile(r"\\[A-Za-z]+")

#: Spaces and LaTeX spacing commands stripped inside ``\operatorname{...}``
#: before matching against ``_NAMED_OPERATORS`` and ``_FUNCTION_ALIASES``.
_OPERATOR_SPACE_RE = re.compile(r"(?:\\[,;:! ]|\s)+")

#: A math span in a text: ``$$...$$``, ``\[...\]``, ``$...$`` or ``\(...\)``.
#: Display delimiters count too, because a cell or a paragraph that carries
#: a whole formula as display math still delivers it as math.
_MATH_SPAN = re.compile(
    r"\$\$(.+?)\$\$|\\\[(.+?)\\\]|(?<!\$)\$(?!\$)(.+?)(?<!\$)\$(?!\$)|\\\((.+?)\\\)", re.S
)


@dataclass
class Check:
    id: str
    passed: bool
    detail: str = ""


@dataclass
class Scorecard:
    display: list[dict[str, Any]] = field(default_factory=list)
    inline: list[dict[str, Any]] = field(default_factory=list)
    tables: list[dict[str, Any]] = field(default_factory=list)
    text: list[Check] = field(default_factory=list)
    structure: list[Check] = field(default_factory=list)
    speech: list[Check] = field(default_factory=list)
    #: Outputs the text checks ran on. With the PDF/UA the text checks double
    #: and the structure checks gain the auto-numbering one, so two scorecards
    #: compare only when they scored the same outputs.
    outputs: list[str] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        def mean(values: list[float]) -> float | None:
            return round(sum(values) / len(values), 1) if values else None

        def share(flags: list[bool]) -> float | None:
            return round(100.0 * sum(flags) / len(flags), 1) if flags else None

        def passed(checks: list[Check]) -> str:
            return f"{sum(c.passed for c in checks)}/{len(checks)}"

        return {
            "outputs": list(self.outputs),
            "display_formulas": len(self.display),
            "display_found": share([d["matched"] is not None for d in self.display]),
            "display_cdm": mean([d["cdm"] for d in self.display]),
            "display_structure_recall": mean(
                [d["structure_recall"] for d in self.display if d["structure_recall"] is not None]
            ),
            "display_with_mathml": share([d["mathml"] for d in self.display]),
            "display_with_speech": share([d["speech"] for d in self.display]),
            "display_methods": dict(Counter(d["method"] for d in self.display if d["method"])),
            "inline_as_math": share([i["as_math"] for i in self.inline]),
            "table_math_cells": share([t["passed"] for t in self.tables]),
            "text_checks": passed(self.text),
            "structure_checks": passed(self.structure),
            "speech_checks": passed(self.speech),
        }

    def to_dict(self) -> dict[str, Any]:
        def checks(items: list[Check]) -> list[dict[str, Any]]:
            return [c.__dict__ for c in items]

        return {
            "summary": self.summary(),
            "display": self.display,
            "inline": self.inline,
            "tables": self.tables,
            "text": checks(self.text),
            "structure": checks(self.structure),
            "speech": checks(self.speech),
        }

    def to_markdown(self) -> str:
        s = self.summary()
        rows = [
            ("Outputs scored", ", ".join(s["outputs"]) or "—"),
            ("Display formulas found", _pct(s["display_found"])),
            ("Display CDM (mean)", _num(s["display_cdm"])),
            ("Display structure-token recall (mean)", _num(s["display_structure_recall"])),
            ("Display with MathML", _pct(s["display_with_mathml"])),
            ("Display with spoken form", _pct(s["display_with_speech"])),
            ("Display LaTeX source", ", ".join(f"{k}: {v}" for k, v in sorted(s["display_methods"].items())) or "—"),
            ("Inline expressions as math", _pct(s["inline_as_math"])),
            ("Table headers/cells correct", _pct(s["table_math_cells"])),
            ("Text checks", s["text_checks"]),
            ("Structure checks", s["structure_checks"]),
            ("Speech checks", s["speech_checks"]),
        ]
        lines = ["| Metric | Value |", "|---|---|", *(f"| {k} | {v} |" for k, v in rows)]
        failed = [c for c in (*self.text, *self.structure, *self.speech) if not c.passed]
        if failed:
            lines += ["", "Failed checks:", ""]
            lines += [f"- `{c.id}`" + (f": {c.detail}" if c.detail else "") for c in failed]
        return "\n".join(lines) + "\n"


def _pct(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}%"


def _num(value: float | None) -> str:
    return "—" if value is None else f"{value:.1f}"


# ── Ground truth ────────────────────────────────────────────────────


def dataset_dir() -> Path:
    return Path(os.environ.get("ACESSILIA_TEST_DATASET_DIR") or REPO / "tests" / "dataset")


def load_case(root: Path) -> tuple[list[dict[str, str]], dict[str, Any]]:
    """The formula rows and the expectations of the case under ``root``."""
    case = root / CASE_DIR
    if not (case / "ground_truth.csv").exists():
        raise FileNotFoundError(
            f"{case / 'ground_truth.csv'} not found: clone A11yDevs/acessilia-dataset "
            "into tests/dataset or set ACESSILIA_TEST_DATASET_DIR"
        )
    with open(case / "ground_truth.csv", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    expectations = json.loads((case / "expectations.json").read_text(encoding="utf-8"))
    return rows, expectations


# ── Canonical document ──────────────────────────────────────────────


def iter_blocks(document: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """Every block of the canonical document, in reading order."""

    def walk_blocks(blocks: list[Any]) -> Iterator[dict[str, Any]]:
        for block in blocks:
            if not isinstance(block, dict):
                continue
            yield block
            yield from walk_blocks(block.get("children") or [])
            yield from walk_blocks([i for i in block.get("items") or [] if isinstance(i, dict)])

    def walk_sections(sections: list[Any]) -> Iterator[dict[str, Any]]:
        for section in sections:
            if not isinstance(section, dict):
                continue
            yield from walk_blocks(section.get("blocks") or [])
            yield from walk_sections(section.get("children") or [])

    yield from walk_sections(document.get("sections") or [])


def _page(block: dict[str, Any]) -> int | None:
    page = (block.get("source_location") or {}).get("page_number")
    return page if isinstance(page, int) else None


def _block_texts(block: dict[str, Any]) -> list[str]:
    texts = [block.get("text") or ""]
    texts += [i for i in block.get("items") or [] if isinstance(i, str)]
    return [t for t in texts if t]


def _table_cells(block: dict[str, Any]) -> list[str]:
    ast = block.get("table_ast")
    if isinstance(ast, dict):
        return [
            str(cell.get("text") or "")
            for part in ("header", "body", "footer")
            for row in ast.get(part) or []
            for cell in row.get("cells") or []
        ]
    return [str(cell) for row in block.get("rows") or [] for cell in row]


def _table_shape(block: dict[str, Any]) -> tuple[int, int]:
    ast = block.get("table_ast")
    if isinstance(ast, dict):
        rows = [row for part in ("header", "body", "footer") for row in ast.get(part) or []]
        widths = [sum(int(c.get("colspan") or 1) for c in row.get("cells") or []) for row in rows]
    else:
        rows = block.get("rows") or []
        widths = [len(row) for row in rows]
    return len(rows), max(widths, default=0)


def _inline_spans(text: str) -> list[str]:
    return [bare_latex(next(g for g in groups if g)) for groups in _MATH_SPAN.findall(text)]


# ── Scoring ─────────────────────────────────────────────────────────


def _normalize_structure_latex(latex: str) -> str:
    """Normalize equivalent LaTeX spellings before counting structural tokens (#266).

    - trailing spaced equation labels recognized by ``docstruct.text.equations``
      (``\\quad(n)``, ``\\qquad(n)``, ``\\qquad\\text{(n)}``) -> ``\\tag{n}``;
    - ``\\operatorname*?{l i m}`` (spaces / thin spaces ignored, including
      pt-BR aliases from ``docstruct.text.latex._FUNCTION_ALIASES`` such as
      ``sen`` -> ``sin`` and ``tg`` -> ``tan``) -> ``\\lim`` (and likewise for
      the other standard ``_NAMED_OPERATORS``);
    - any other ``\\operatorname*?{X}`` -> ``\\mathrm{X}``;
    - equivalent macro spellings in ``_EQUIVALENT_COMMANDS`` (``\\rightarrow``
      -> ``\\to``, ``\\ldots``/``\\dots`` -> ``\\cdots``, ``\\dfrac``/``\\tfrac``
      -> ``\\frac``, ``\\ne`` -> ``\\neq``, ``\\ge`` -> ``\\geq``, ``\\le`` ->
      ``\\leq``);
    - escaped set braces ``\\{`` / ``\\}`` -> ``\\lbrace`` / ``\\rbrace``.

    Applied to ``structure_recall`` only; CDM keeps the raw tokens so bench
    scores remain comparable across runs.
    """
    latex = bare_latex(latex)

    if _SPACED.search(latex):
        expression, number = split_equation_number(latex)
        if number is not None:
            latex = f"{expression} \\tag{{{number}}}"

    def replace_operatorname(match: re.Match[str]) -> str:
        body = match.group(1)
        stripped = _OPERATOR_SPACE_RE.sub("", body)
        name = _FUNCTION_ALIASES.get(stripped, stripped)
        if name in _NAMED_OPERATORS:
            return f"\\{name} "
        return f"\\mathrm{{{body}}}"

    latex = _OPERATORNAME_RE.sub(replace_operatorname, latex)
    latex = _COMMAND_RE.sub(
        lambda m: f"{_EQUIVALENT_COMMANDS[m.group(0)]} "
        if m.group(0) in _EQUIVALENT_COMMANDS
        else m.group(0),
        latex,
    )
    for brace, command in _SET_BRACES:
        latex = latex.replace(brace, command)
    return latex


def structure_recall(predicted: str, expected: str) -> float | None:
    """Share of the expected structural tokens the prediction keeps (0-100)."""

    def structural(latex: str) -> Counter[str]:
        return Counter(t for t in _tokens(_normalize_structure_latex(latex)) if t in STRUCTURE_TOKENS)

    wanted = structural(expected)
    if not wanted:
        return None
    got = structural(predicted)
    return round(100.0 * sum((wanted & got).values()) / sum(wanted.values()), 1)


def _plain(latex: str) -> str:
    """A LaTeX table value as the plain text a cell would show."""
    text = latex.replace("{,}", ",").replace("\\neq", "≠").replace("\\ne", "≠")
    text = re.sub(r"[{}\s]", "", text)
    return text.replace("-", "−")


def _plain_cell(text: str) -> str:
    return re.sub(r"\s", "", text).replace("-", "−")


def _match_display(rows: list[dict[str, str]], blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Greedy best-CDM pairing of ground-truth display formulas with math blocks.

    A formula is matched on its own page when the block carries one, so an
    extractor that splits or merges formulas loses only those, not the
    alignment of every formula after them.
    """
    candidates = [b for b in blocks if b.get("type") == "math"]
    pairs: list[tuple[float, int, int]] = []
    for gi, row in enumerate(rows):
        for bi, block in enumerate(candidates):
            page = _page(block)
            if page is not None and page != int(row["page"]):
                continue
            score = cdm_score(bare_latex(block.get("text") or ""), row["expected_latex"]) or 0.0
            pairs.append((score, gi, bi))
    used_gt: dict[int, int] = {}
    used_blocks: set[int] = set()
    for score, gi, bi in sorted(pairs, key=lambda p: -p[0]):
        if score <= 0 or gi in used_gt or bi in used_blocks:
            continue
        used_gt[gi] = bi
        used_blocks.add(bi)

    results = []
    for gi, row in enumerate(rows):
        block = candidates[used_gt[gi]] if gi in used_gt else None
        predicted = bare_latex(block.get("text") or "") if block else ""
        metadata = (block or {}).get("metadata") or {}
        recognition = metadata.get("formula_recognition") or {}
        results.append({
            "id": row["id"],
            "page": int(row["page"]),
            "matched": block.get("id") if block else None,
            "predicted": predicted,
            "cdm": round(cdm_score(predicted, row["expected_latex"]) or 0.0, 1),
            "structure_recall": structure_recall(predicted, row["expected_latex"]),
            "mathml": bool(metadata.get("mathml")),
            "speech": bool((block or {}).get("alt_text")),
            "alt_text": (block or {}).get("alt_text") or "",
            "method": (recognition.get("method") or "extractor") if block else None,
            "equation_number": metadata.get("equation_number"),
        })
    return results


def _score_inline(rows: list[dict[str, str]], blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Whether each inline expression reaches the output as a math span on its page."""
    spans: dict[int | None, list[str]] = {}
    for block in blocks:
        if block.get("type") in {"paragraph", "list", "note", "warning", "quote", "details"}:
            for text in _block_texts(block):
                spans.setdefault(_page(block), []).extend(_inline_spans(text))
    results = []
    for row in rows:
        pool = spans.get(int(row["page"]), []) + spans.get(None, [])
        best = max((cdm_score(s, row["expected_latex"]) or 0.0 for s in pool), default=0.0)
        results.append({"id": row["id"], "page": int(row["page"]), "as_math": best >= MATCH_CDM})
    return results


def _score_tables(rows: list[dict[str, str]], blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Whether each table header/cell is in a table on its page, as math or as equal text."""
    results = []
    for row in rows:
        cells = [
            cell
            for block in blocks
            if block.get("type") == "table" and _page(block) in (int(row["page"]), None)
            for cell in _table_cells(block)
        ]
        expected = row["expected_latex"]
        as_math = any(
            (cdm_score(s, expected) or 0.0) >= MATCH_CDM for cell in cells for s in _inline_spans(cell)
        )
        as_text = any(_plain(expected) in _plain_cell(cell) for cell in cells)
        results.append({
            "id": row["id"], "page": int(row["page"]), "as_math": as_math, "as_text": as_text,
            "passed": as_math or as_text,
        })
    return results


def _text_checks(expectations: dict[str, Any], targets: dict[str, str]) -> list[Check]:
    checks = []
    for target, text in targets.items():
        for spec in expectations.get("must_match", []):
            found = re.search(spec["pattern"], text) is not None
            checks.append(Check(f"{target}:{spec['id']}", found, "" if found else "missing"))
        for spec in expectations.get("must_not_match", []):
            hit = re.search(spec["pattern"], text)
            checks.append(Check(
                f"{target}:{spec['id']}", hit is None, f"found {hit.group(0)!r}" if hit else ""
            ))
    return checks


def _structure_checks(
    expectations: dict[str, Any],
    document: dict[str, Any],
    blocks: list[dict[str, Any]],
    display: list[dict[str, Any]],
    pdf_text: str | None,
) -> list[Check]:
    checks = []

    # (text, level, page); the page is None when the document does not say.
    headings: list[tuple[str, int, int | None]] = []

    def collect(sections: list[Any]) -> None:
        for section in sections:
            if isinstance(section, dict):
                headings.append((
                    str(section.get("title") or "").strip(),
                    int(section.get("level") or 1),
                    _page(section),
                ))
                collect(section.get("children") or [])

    collect(document.get("sections") or [])
    headings += [
        (str(b.get("text") or "").strip(), int(b.get("level") or 1), _page(b))
        for b in blocks if b.get("type") == "heading"
    ]
    for spec in expectations.get("headings", []):
        found = [
            (level, page) for text, level, page in headings
            if text == spec["text"] and (page is None or spec.get("page") in (None, page))
        ]
        ok = any(level == spec["level"] for level, _ in found)
        checks.append(Check(
            f"heading:{spec['text']}", ok,
            "" if ok else (f"found at level {[lv for lv, _ in found]}" if found else "not a heading"),
        ))

    if expectations.get("auto_numbered_headings") is False and pdf_text is not None:
        numbered = [
            text for text, _, _ in headings
            if text and re.search(rf"(?m)^\s*\d+(\.\d+)*\s+{re.escape(text)}\s*$", pdf_text)
        ]
        checks.append(Check(
            "headings:not-auto-numbered", not numbered,
            f"numbered: {numbered}" if numbered else "",
        ))

    # A lone digit line in the text also comes from flattened fractions and
    # table values, so page numbers are checked on the blocks: a page number
    # left in the body is a block of page N whose whole text is N.
    furniture = expectations.get("page_numbers") or {}
    if furniture.get("is_furniture"):
        leaked = sorted({
            page for b in blocks
            if (page := _page(b)) in furniture.get("pages", [])
            and b.get("type") not in {"math", "table"}
            and str(b.get("text") or "").strip() == str(page)
        })
        checks.append(Check(
            "page-numbers:not-in-body", not leaked,
            f"pages {leaked}" if leaked else "",
        ))

    for spec in expectations.get("ordered_lists", []):
        runs = _list_runs(blocks, spec["page"])
        hit = [run for run in runs if run["items"] and run["items"][0].strip().startswith(spec["first_item_starts"])]
        run = hit[0] if hit else None
        ok = run is not None and run["ordered"] and len(run["items"]) == spec["items"]
        detail = "" if ok else (
            "list not found" if run is None
            else f"{len(run['items'])} items, ordered={run['ordered']}"
        )
        checks.append(Check(f"ordered-list:p{spec['page']}", ok, detail))

    for spec in expectations.get("tables", []):
        shapes = [_table_shape(b) for b in blocks if b.get("type") == "table" and _page(b) == spec["page"]]
        ok = (spec["rows"], spec["columns"]) in shapes
        checks.append(Check(
            f"table:p{spec['page']}", ok,
            "" if ok else (f"shapes {shapes}" if shapes else "no table on the page"),
        ))

    by_id = {d["id"]: d for d in display}
    for spec in expectations.get("equation_numbers", []):
        entry = by_id.get(spec["formula"])
        number = str(entry.get("equation_number") or "") if entry else ""
        tagged = bool(entry) and re.search(
            rf"\\tag\s*\{{\s*{re.escape(spec['number'])}\s*\}}", entry["predicted"]
        ) is not None
        ok = number == spec["number"] or tagged
        checks.append(Check(
            f"equation-number:{spec['formula']}", ok,
            "" if ok else ("formula not found" if not entry or entry["matched"] is None else "number lost"),
        ))
    return checks


def _list_runs(blocks: list[dict[str, Any]], page: int) -> list[dict[str, Any]]:
    """List runs, including explicitly numbered continuations after content.

    Extraction can split a list around an item's formula, paragraph or table,
    and give the next run a different parent. Across prose or tables, only an
    explicit matching next number and style establish continuation. A heading
    or page boundary always ends a run. Explicit restarts and changes of source
    parent without matching continuation numbering start separate runs.
    Legacy blocks without parent metadata retain adjacency-based grouping.
    """
    runs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    interrupted = False
    expected_start = 1
    numbering = "decimal"
    previous_parent = None
    for block in blocks:
        kind = block.get("type")
        if _page(block) != page or kind == "heading":
            current = None
            interrupted = False
            continue
        if kind == "list":
            ordered = bool(block.get("ordered"))
            style = block.get("numbering", "decimal")
            start = block.get("start", 1)
            parent = (block.get("metadata") or {}).get("parent_id")
            explicit_continuation = (
                current is not None and current["ordered"] and ordered
                and style == numbering and "start" in block and start == expected_start
            )
            new_run = current is None or (
                interrupted and not explicit_continuation
            ) or (
                current["ordered"] != ordered or style != numbering
            ) or (
                "start" in block and start != expected_start
            ) or (
                parent != previous_parent and not explicit_continuation
            )
            if new_run:
                current = {"ordered": ordered, "items": []}
                runs.append(current)
            items = [str(i) for i in block.get("items") or [] if isinstance(i, str)]
            current["items"].extend(items)
            if new_run or "start" in block:
                expected_start = start
            expected_start += len(items)
            previous_parent = parent
            numbering = style
            interrupted = False
        elif kind in {"paragraph", "table"}:
            interrupted = True
        elif kind != "math":
            current = None
            interrupted = False
    return runs


def _speech_checks(expectations: dict[str, Any], display: list[dict[str, Any]]) -> list[Check]:
    by_id = {d["id"]: d for d in display}
    checks = []
    for spec in expectations.get("formulas", []):
        alt = (by_id.get(spec["formula"]) or {}).get("alt_text", "").casefold()
        ok = any(word.casefold() in alt for word in spec["any_of"])
        checks.append(Check(
            f"speech:{spec['formula']}", ok, "" if ok else ("no spoken form" if not alt else alt[:80]),
        ))
    return checks


def score_case(
    rows: list[dict[str, str]],
    expectations: dict[str, Any],
    document: dict[str, Any],
    txt: str,
    pdf_text: str | None = None,
) -> Scorecard:
    blocks = list(iter_blocks(document))
    by_kind: dict[str, list[dict[str, str]]] = {}
    for row in rows:
        by_kind.setdefault(row["kind"], []).append(row)

    card = Scorecard()
    card.display = _match_display(by_kind.get("display", []), blocks)
    card.inline = _score_inline(by_kind.get("inline", []), blocks)
    card.tables = _score_tables(by_kind.get("table-header", []) + by_kind.get("table-cell", []), blocks)
    targets = {"txt": txt}
    if pdf_text is not None:
        targets["pdf_ua"] = pdf_text
    card.outputs = list(targets)
    card.text = _text_checks(expectations.get("text", {}), targets)
    card.structure = _structure_checks(
        expectations.get("structure", {}), document, blocks, card.display, pdf_text
    )
    card.speech = _speech_checks(expectations.get("speech", {}), card.display)
    return card


def pdf_text(path: Path) -> str:
    """Text of a PDF in reading order, as ``pdftotext`` (poppler) extracts it."""
    if shutil.which("pdftotext") is None:
        raise RuntimeError("pdftotext (poppler-utils) is required to score a PDF/UA output")
    return subprocess.run(
        ["pdftotext", "-enc", "UTF-8", str(path), "-"],
        check=True, capture_output=True, text=True,
    ).stdout


# ── Commands ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class _FormulaBox:
    """Bounding box passed to ``acessilia_sdk.operations.formula.formula_chain``."""

    left: float
    top: float
    right: float
    bottom: float
    coord_origin: str | None = None


def _formula_box(bbox: Any) -> _FormulaBox | None:
    if not isinstance(bbox, dict):
        return None
    try:
        return _FormulaBox(
            left=float(bbox["left"]),
            top=float(bbox["top"]),
            right=float(bbox["right"]),
            bottom=float(bbox["bottom"]),
            coord_origin=bbox.get("coord_origin"),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _first_provenance(element: dict[str, Any]) -> dict[str, Any]:
    raw = element.get("provenance")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, dict):
                return entry
    return {}


def _parse_page_number(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 1 else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value >= 1 else None
    if isinstance(value, str):
        try:
            parsed = int(value.strip())
        except ValueError:
            return None
        return parsed if parsed >= 1 else None
    return None


def run_formula_evaluation(
    pdf: Path,
    *,
    provider: str | None = None,
    recognize_provider: str | None = None,
    transform_provider: str | None = None,
    language: str = "pt-BR",
) -> dict[str, Any]:
    """Evaluate a PDF's display formulas via the SDK's ``formula_chain`` operation.

    Extracts layout elements with ``document.structure.extract`` and runs
    ``acessilia_sdk.operations.formula.formula_chain`` on every ``formula``
    element, without importing ``acessilia_core`` or ``backend``.

    A rejected formula (``ToolboxInvalidInput``) degrades that formula to the
    extractor text and records the error; any other ``ToolboxError`` stops
    further ``formula_chain`` calls for the rest of the document so partial
    results and ``technical_warnings`` are still written.
    """
    from acessilia_sdk.toolbox.errors import ToolboxError, ToolboxInvalidInput
    from scripts.bench import toolbox

    extracted = toolbox.extract_structure(pdf, provider=provider)
    doc = extracted.get("document", extracted)
    elements = sorted(
        doc.get("elements") or [], key=lambda element: element.get("reading_order") or 0
    )
    blocks: list[dict[str, Any]] = []
    warnings: list[str] = []
    outage: str | None = None
    for index, element in enumerate(elements, start=1):
        if str(element.get("type", "")).lower() != "formula":
            continue
        provenance = _first_provenance(element)
        raw_page = provenance.get("page_number")
        if raw_page is None:
            raw_page = element.get("page_number")
        parsed_page = _parse_page_number(raw_page)
        if raw_page is not None and parsed_page is None:
            warnings.append(f"formula {index}: unusable page_number {raw_page!r}")
        page_number = parsed_page or 0
        box = _formula_box(provenance.get("bbox"))
        fallback_latex = bare_latex(str(element.get("text") or ""))
        if outage is not None:
            blocks.append({
                "id": element.get("id") or f"formula-{index}",
                "type": "math",
                "text": fallback_latex,
                "alt_text": "",
                "source_location": {"page_number": page_number} if page_number >= 1 else {},
                "metadata": {
                    "mathml": "",
                    "formula_recognition": {
                        "method": "extractor",
                        "skipped_after_outage": outage,
                        "steps": [],
                    },
                },
            })
            continue
        try:
            chain = toolbox.run_formula_chain(
                pdf,
                page_number=page_number,
                box=box,
                language=language,
                recognize_provider=recognize_provider,
                transform_provider=transform_provider,
            )
        except ToolboxInvalidInput as exc:
            error_text = f"{type(exc).__name__}: {exc}"
            warnings.append(f"formula {index} (p. {page_number}): {error_text}")
            blocks.append({
                "id": element.get("id") or f"formula-{index}",
                "type": "math",
                "text": fallback_latex,
                "alt_text": "",
                "source_location": {"page_number": page_number} if page_number >= 1 else {},
                "metadata": {
                    "mathml": "",
                    "formula_recognition": {
                        "method": "extractor",
                        "error": error_text,
                        "steps": [],
                    },
                },
            })
            continue
        except ToolboxError as exc:
            error_text = f"{type(exc).__name__}: {exc}"
            outage = type(exc).__name__
            warnings.append(f"formula {index} (p. {page_number}): {error_text}")
            blocks.append({
                "id": element.get("id") or f"formula-{index}",
                "type": "math",
                "text": fallback_latex,
                "alt_text": "",
                "source_location": {"page_number": page_number} if page_number >= 1 else {},
                "metadata": {
                    "mathml": "",
                    "formula_recognition": {
                        "method": "extractor",
                        "error": error_text,
                        "steps": [],
                    },
                },
            })
            continue
        latex = chain.latex or fallback_latex
        method = "math.recognize" if chain.latex else "extractor"
        blocks.append({
            "id": element.get("id") or f"formula-{index}",
            "type": "math",
            "text": latex,
            "alt_text": chain.speech.verbalization if chain.speech is not None else "",
            "source_location": {"page_number": page_number} if page_number >= 1 else {},
            "metadata": {
                "mathml": chain.speech.mathml if chain.speech is not None else "",
                "formula_recognition": {
                    "method": method,
                    "crop_reason": chain.crop.reason,
                    "steps": [asdict(step) for step in chain.steps],
                },
            },
        })
    result: dict[str, Any] = {"sections": [{"id": "s1", "title": "", "level": 1, "blocks": blocks}]}
    if warnings:
        result["technical_warnings"] = warnings
    return result


async def _process(pdf: Path, out: Path, *, pdf_ua: bool) -> tuple[Path, Path, Path | None]:
    """Run the core on ``pdf`` and write the canonical document, TXT and PDF/UA."""
    from acessilia_core.export.exporters.pdf_exporter import export_pdf_ua
    from acessilia_core.export.exporters.txt_exporter import export_txt
    from backend.config.core_config import core_config_from_settings
    from backend.service import process

    config = core_config_from_settings()
    canonical = await process(pdf, config=config)
    out.mkdir(parents=True, exist_ok=True)
    canonical_path = out / "canonical.json"
    canonical_path.write_text(json.dumps(canonical, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path = out / f"{pdf.stem}.txt"
    export_txt(canonical, txt_path, pdf.name)
    pdf_ua_path = None
    if pdf_ua:
        pdf_ua_path = out / f"{pdf.stem}.pdf_ua.pdf"
        export_pdf_ua(
            canonical, pdf_ua_path, pdf.name, export=config.export, toolbox=config.toolbox
        )
    return canonical_path, txt_path, pdf_ua_path


# ── Comparing two outputs ───────────────────────────────────────────

#: The fields of a formula block that ``compare`` checks.
FORMULA_FIELDS = ("text", "mathml", "alt_text", "method", "text_agreement", "text_layer", "equation_number")
PARITY_GATE_PROTOCOL = {
    "id": "scripts.bench.math_case.parity",
    "kind": "parity",
    "version": 1,
    "vision_differences_in_gate": False,
}
#: Fields the core derives from a formula's LaTeX: for a formula a vision model
#: read, they may differ only when the LaTeX itself differs.
DERIVED_FORMULA_FIELDS = frozenset({"mathml", "alt_text", "text_agreement", "equation_number"})
#: Metadata the picture stage records on a description a vision model wrote.
VISION_DESCRIPTION_KEYS = ("vision_description_complete", "vision_confidence")


def _described_by_vision(block: dict[str, Any]) -> bool:
    metadata = block.get("metadata") or {}
    return any(key in metadata for key in VISION_DESCRIPTION_KEYS)


def _formula_view(block: dict[str, Any]) -> dict[str, Any]:
    metadata = block.get("metadata") or {}
    recognition = metadata.get("formula_recognition") or {}
    return {
        "page": _page(block),
        "text": block.get("text"),
        "mathml": metadata.get("mathml"),
        "alt_text": block.get("alt_text"),
        "method": recognition.get("method"),
        "text_agreement": recognition.get("text_agreement"),
        "text_layer": metadata.get("formula_text_layer"),
        "equation_number": metadata.get("equation_number"),
    }


@dataclass
class Comparison:
    """How a candidate output differs from a base output of the same document."""

    formulas: int = 0
    #: Differences that must not happen, as ``(where, field, base, candidate)``.
    differences: list[tuple[str, str, Any, Any]] = field(default_factory=list)
    #: Differences in what a vision model wrote, which any two runs may show.
    vision: list[tuple[str, str, Any, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        def rows(items):
            return [dict(zip(("where", "field", "base", "candidate"), item)) for item in items]

        return {
            "gate": PARITY_GATE_PROTOCOL,
            "formulas": self.formulas,
            "differences": rows(self.differences),
            "vision": rows(self.vision),
        }

    def to_markdown(self) -> str:
        lines = [
            "# Math case: base vs candidate",
            "",
            "- gate: parity of Core-controlled fields; vision-written differences are diagnostic",
            f"- formulas compared: {self.formulas}",
            f"- differences: **{len(self.differences)}**",
            f"- vision-written differences (may vary between runs): {len(self.vision)}",
        ]
        for title, items in (("Differences", self.differences), ("Vision-written differences", self.vision)):
            if items:
                lines += ["", f"## {title}", "", "| Where | Field | Base | Candidate |", "|---|---|---|---|"]
                lines += [
                    f"| {where} | {name} | {_cell(base)} | {_cell(candidate)} |"
                    for where, name, base, candidate in items
                ]
        return "\n".join(lines) + "\n"


def _cell(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    text = text.replace("|", "\\|").replace("\n", " ")
    return f"`{text[:120]}`" + ("…" if len(text) > 120 else "")


def compare_documents(base: dict[str, Any], candidate: dict[str, Any]) -> Comparison:
    """Field-by-field agreement of two canonical documents of the same source."""
    result = Comparison()
    base_blocks, candidate_blocks = list(iter_blocks(base)), list(iter_blocks(candidate))

    def note(where: str, name: str, old: Any, new: Any, *, vision: bool = False) -> None:
        if old != new:
            (result.vision if vision else result.differences).append((where, name, old, new))

    note("document", "blocks", [(b.get("type"), _page(b)) for b in base_blocks],
         [(b.get("type"), _page(b)) for b in candidate_blocks])
    note("document", "technical_warnings", base.get("technical_warnings") or [],
         candidate.get("technical_warnings") or [])

    base_math = [b for b in base_blocks if b.get("type") == "math"]
    candidate_math = [b for b in candidate_blocks if b.get("type") == "math"]
    result.formulas = max(len(base_math), len(candidate_math))
    for index in range(result.formulas):
        old = _formula_view(base_math[index]) if index < len(base_math) else {}
        new = _formula_view(candidate_math[index]) if index < len(candidate_math) else {}
        where = f"formula {index + 1} (p. {old.get('page', new.get('page'))})"
        # What a vision model read (on either side) may differ in any run: its
        # LaTeX, and what the core derives from that LaTeX when it differs.
        # The method and the text layer are the core's and the extractor's.
        by_vision = "vision" in (old.get("method"), new.get("method"))
        read_differently = by_vision and old.get("text") != new.get("text")
        for name in FORMULA_FIELDS:
            vision = by_vision if name == "text" else (
                read_differently and name in DERIVED_FORMULA_FIELDS
            )
            note(where, name, old.get(name), new.get(name), vision=vision)

    for index, (old, new) in enumerate(zip(base_blocks, candidate_blocks), start=1):
        where = f"block {index} ({old.get('type')}, p. {_page(old)})"
        if old.get("type") == "math":
            continue
        if old.get("type") == "image":
            # A description is the model's only when the picture stage says so;
            # a fallback alt text is the core's.
            described = any(_described_by_vision(b) for b in (old, new))
            note(where, "alt_text", old.get("alt_text"), new.get("alt_text"), vision=described)
            continue
        if old.get("type") == "table":
            # A table the data agent read again from its image (table_review)
            # holds what a vision model wrote, on whichever side it was.
            reviewed = any("table_review" in (b.get("metadata") or {}) for b in (old, new))
            note(where, "shape", _table_shape(old), _table_shape(new), vision=reviewed)
            note(where, "cells", _table_cells(old), _table_cells(new), vision=reviewed)
        note(where, "inline math", [s for x in _block_texts(old) for s in _inline_spans(x)],
             [s for x in _block_texts(new) for s in _inline_spans(x)])
        note(where, "text", _block_texts(old), _block_texts(new))
    return result


def _write(card: Scorecard, out: Path | None) -> None:
    print(card.to_markdown(), end="")
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / "scorecard.json").write_text(
            json.dumps(card.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        (out / "scorecard.md").write_text(card.to_markdown(), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.bench.math_case", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--dataset", type=Path, help="acessilia-dataset clone (default: $ACESSILIA_TEST_DATASET_DIR or tests/dataset)")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("score", help="score a job's outputs")
    p.add_argument("--canonical", type=Path, required=True, help="canonical document JSON")
    p.add_argument("--txt", type=Path, required=True, help="plain-text output")
    p.add_argument("--pdf-ua", type=Path, help="PDF/UA output (needs pdftotext)")
    p.add_argument("--out", type=Path, help="also write scorecard.json and scorecard.md here")
    p = sub.add_parser("run", help="process the reference PDF, then score it")
    p.add_argument("--pdf", type=Path, help="input PDF (default: the dataset's copy)")
    p.add_argument("--out", type=Path, default=REPO / "var" / "bench" / "math-reference" / "latest")
    p.add_argument("--no-pdf-ua", action="store_true", help="skip the PDF/UA export")
    p = sub.add_parser(
        "formulas",
        help="evaluate display formulas via the SDK formula_chain operation (no core)",
    )
    p.add_argument("--pdf", type=Path, help="input PDF (default: the dataset's copy)")
    p.add_argument("--provider", help="Toolbox structure provider override")
    p.add_argument("--recognize-provider", help="math.recognize provider override")
    p.add_argument("--transform-provider", help="math.convert and math.verbalize provider override")
    p.add_argument("--language", default="pt-BR", help="recognition and speech language")
    p.add_argument("--out", type=Path, default=REPO / "var" / "bench" / "math-reference" / "formulas")
    p = sub.add_parser("compare", help="field-by-field agreement of two outputs; exit 1 on a difference")
    p.add_argument("base", type=Path, help="canonical document JSON of the base run")
    p.add_argument("candidate", type=Path, help="canonical document JSON of the candidate run")
    p.add_argument("--out", type=Path, help="also write comparison.json and comparison.md here")
    args = parser.parse_args(argv)

    if args.command == "compare":
        comparison = compare_documents(
            json.loads(args.base.read_text(encoding="utf-8")),
            json.loads(args.candidate.read_text(encoding="utf-8")),
        )
        print(comparison.to_markdown(), end="")
        if args.out is not None:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "comparison.json").write_text(
                json.dumps(comparison.to_dict(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            (args.out / "comparison.md").write_text(comparison.to_markdown(), encoding="utf-8")
        return 1 if comparison.differences else 0

    root = args.dataset or dataset_dir()
    rows, expectations = load_case(root)

    if args.command == "formulas":
        from acessilia_sdk.toolbox.errors import ToolboxError

        pdf = args.pdf or root / CASE_DIR / CASE_PDF
        try:
            document = run_formula_evaluation(
                pdf,
                provider=args.provider,
                recognize_provider=args.recognize_provider,
                transform_provider=args.transform_provider,
                language=args.language,
            )
        except ToolboxError as exc:
            print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
            return 1
        if args.out is not None:
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "canonical.json").write_text(
                json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        display_rows = [row for row in rows if row["kind"] == "display"]
        card = score_case(
            display_rows,
            {"speech": expectations.get("speech", {})},
            document,
            txt="",
        )
        card.outputs = ["formula_chain"]
        _write(card, args.out)
        return 0

    if args.command == "run":
        import asyncio

        pdf = args.pdf or root / CASE_DIR / CASE_PDF
        canonical_path, txt_path, pdf_ua_path = asyncio.run(
            _process(pdf, args.out, pdf_ua=not args.no_pdf_ua)
        )
    else:
        canonical_path, txt_path, pdf_ua_path = args.canonical, args.txt, args.pdf_ua

    document = json.loads(canonical_path.read_text(encoding="utf-8"))
    card = score_case(
        rows, expectations, document,
        txt_path.read_text(encoding="utf-8"),
        pdf_text(pdf_ua_path) if pdf_ua_path else None,
    )
    _write(card, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
