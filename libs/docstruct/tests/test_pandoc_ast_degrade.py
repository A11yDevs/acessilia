"""Per-formula degradation helpers in ``docstruct.export.pandoc_ast`` (#258)."""
from __future__ import annotations

import json
from copy import deepcopy

import pytest

from docstruct.export.pandoc_ast import (
    FORMULA_ALT_CLASS,
    _contains_math,
    _math_nodes,
    build_pandoc_ast,
    count_math_nodes,
    degrade_math_to_text,
    unconverted_math_indices,
)

MATHML = '<math xmlns="http://www.w3.org/1998/Math/MathML"><mi>x</mi></math>'


def _collect_math_latex(node: object) -> list[str]:
    if isinstance(node, list):
        found: list[str] = []
        for item in node:
            found.extend(_collect_math_latex(item))
        return found
    if isinstance(node, dict):
        if node.get("t") == "Math":
            content = node.get("c")
            return [str(content[1])] if isinstance(content, list) and len(content) > 1 else [""]
        if "c" in node:
            return _collect_math_latex(node["c"])
        if "blocks" in node:
            return _collect_math_latex(node["blocks"])
    return []


def _collect_formula_spans(node: object) -> list[dict]:
    if isinstance(node, list):
        found: list[dict] = []
        for item in node:
            found.extend(_collect_formula_spans(item))
        return found
    if isinstance(node, dict):
        if node.get("t") == "Span":
            attrs = node["c"][0]
            if len(attrs) > 1 and FORMULA_ALT_CLASS in (attrs[1] or []):
                return [node]
        if "c" in node:
            return _collect_formula_spans(node["c"])
        if "blocks" in node:
            return _collect_formula_spans(node["blocks"])
    return []


def _multi_formula_document() -> dict:
    """Document exercising every block visitor that emits Math inlines."""
    return {
        "title": "Physics",
        "language": "en-US",
        "sections": [
            {
                "id": "sec-1",
                "title": "Equations",
                "level": 1,
                "blocks": [
                    {
                        "id": "m-1",
                        "type": "math",
                        "text": "E = mc^2",
                        "alt_text": "Formula: E equals m c squared",
                        "metadata": {"mathml": MATHML},
                    },
                    {
                        "id": "p-1",
                        "type": "paragraph",
                        "text": r"Inline $a + b$ and $\chemfig{H-O-H}$ in prose.",
                        "metadata": {
                            "inline_math": [
                                {
                                    "source": "a + b",
                                    "latex": "a + b",
                                    "mathml": MATHML,
                                    "speech": "a plus b",
                                },
                                {
                                    "source": r"\chemfig{H-O-H}",
                                    "latex": r"\chemfig{H-O-H}",
                                    "speech": "water",
                                },
                            ]
                        },
                    },
                    {
                        "id": "l-1",
                        "type": "list",
                        "items": [r"Item $k + 1$", r"Bad $\badlist{1}$"],
                        "metadata": {
                            "inline_math": [
                                {"source": "k + 1", "latex": "k + 1", "mathml": MATHML},
                                {"source": r"\badlist{1}", "latex": r"\badlist{1}"},
                            ]
                        },
                    },
                    {
                        "id": "q-1",
                        "type": "quote",
                        "text": r"Quoted $\badquote{q}$",
                        "metadata": {
                            "inline_math": [
                                {"source": r"\badquote{q}", "latex": r"\badquote{q}"},
                            ]
                        },
                    },
                    {
                        "id": "d-1",
                        "type": "details",
                        "text": "Details $d_1$",
                        "metadata": {
                            "inline_math": [
                                {"source": "d_1", "latex": "d_1", "mathml": MATHML},
                            ]
                        },
                    },
                    {
                        "id": "n-1",
                        "type": "note",
                        "text": r"Note $\badnote{n}$",
                        "metadata": {
                            "inline_math": [
                                {"source": r"\badnote{n}", "latex": r"\badnote{n}"},
                            ]
                        },
                    },
                    {
                        "id": "w-1",
                        "type": "warning",
                        "text": "Warning $w_1$",
                        "metadata": {
                            "inline_math": [
                                {"source": "w_1", "latex": "w_1", "mathml": MATHML},
                            ]
                        },
                    },
                    {
                        "id": "t-1",
                        "type": "table",
                        "table_ast": {
                            "caption": "Table with $x^2$",
                            "header": [{"cells": [{"text": "Var $y$", "scope": "col"}]}],
                            "body": [{"cells": [{"text": r"Bad $\ce{H2O}$"}]}],
                        },
                        "metadata": {
                            "inline_math": [
                                {"source": "x^2", "latex": "x^2", "mathml": MATHML},
                                {"source": "y", "latex": "y", "mathml": MATHML},
                                {"source": r"\ce{H2O}", "latex": r"\ce{H2O}"},
                            ]
                        },
                    },
                    {
                        "id": "m-2",
                        "type": "math",
                        "text": r"\frac{1}{2}",
                        "alt_text": "Formula: one half",
                        "metadata": {"mathml": MATHML},
                    },
                ],
                "children": [],
            }
        ],
    }


def _captions(caption: str | None) -> list:
    """The Pandoc caption of one table, for each target."""
    table = {"body": [{"cells": [{"text": "a"}]}], **({} if caption is None else {"caption": caption})}
    document = {
        "schema_version": "1.0.0", "id": "d", "title": "T", "language": "en",
        "sections": [{
            "id": "s", "title": "S", "level": 1, "children": [],
            "blocks": [{"id": "t", "type": "table", "table_ast": table}],
        }],
    }
    trees = [build_pandoc_ast(document, target_format=target) for target in ("docx", "pdf_ua")]
    return [block["c"][1] for tree in trees for block in tree["blocks"] if block["t"] == "Table"]


def test_the_table_caption_is_in_the_blocks_that_the_writers_print():
    """Pandoc's DOCX and LaTeX writers do not print a caption that is only the short one (#1302)."""
    words = [{"t": "Str", "c": "Rainfall"}, {"t": "Space"}, {"t": "Str", "c": "2026"}]
    assert _captions("Rainfall 2026") == [[None, [{"t": "Plain", "c": words}]]] * 2


@pytest.mark.parametrize("caption", [None, "", "  "])
def test_a_table_without_a_caption_gets_none(caption):
    assert _captions(caption) == [[None, []]] * 2


def test_math_nodes_walks_preorder_and_treats_math_as_terminal():
    first = {"t": "Math", "c": ["InlineMath", "x", []]}
    nested = {"t": "Math", "c": ["InlineMath", "y", []]}
    tree = {"t": "Para", "c": [first, {"t": "Span", "c": [nested]}]}

    assert list(_math_nodes(tree)) == [first, nested]
    assert _contains_math(tree) is True
    assert _contains_math({"t": "Str", "c": "x"}) is False


@pytest.mark.parametrize(
    "node",
    [None, 1, "text", {"t": "Str", "c": "not a list"}, {"c": None}],
)
def test_math_nodes_ignores_malformed_nodes(node):
    assert list(_math_nodes(node)) == []
    assert _contains_math(node) is False


def test_count_math_nodes_covers_all_block_types():
    ast = build_pandoc_ast(_multi_formula_document(), target_format="pdf_ua")

    assert count_math_nodes(ast) == 13
    assert _collect_math_latex(ast) == [
        "E = mc^2",
        "a + b",
        r"\chemfig{H-O-H}",
        "k + 1",
        r"\badlist{1}",
        r"\badquote{q}",
        "d_1",
        r"\badnote{n}",
        "w_1",
        "x^2",
        "y",
        r"\ce{H2O}",
        r"\frac{1}{2}",
    ]


def test_degrade_math_to_text_selective_preserves_other_formulas_and_alt_spans():
    ast = build_pandoc_ast(_multi_formula_document(), target_format="pdf_ua")
    snapshot = deepcopy(ast)

    degraded = degrade_math_to_text(ast, indices={2, 4, 5, 7, 11})

    # Original AST is untouched.
    assert ast == snapshot
    # Only the targeted indices were degraded across prose, list, callouts, and table.
    assert _collect_math_latex(degraded) == [
        "E = mc^2",
        "a + b",
        "k + 1",
        "d_1",
        "w_1",
        "x^2",
        "y",
        r"\frac{1}{2}",
    ]
    # Surviving formulas keep their FORMULA_ALT_CLASS spans; degraded ones unwrap.
    spans = _collect_formula_spans(degraded)
    alt_values = [dict(span["c"][0][2])["alt"] for span in spans]
    assert alt_values == [
        "Formula: E equals m c squared",
        "a plus b",
        "Formula: one half",
    ]
    blocks_json = json.dumps(degraded["blocks"])
    assert "chemfig" in blocks_json
    assert "water" not in blocks_json
    assert "badlist" in blocks_json
    assert "badquote" in blocks_json
    assert "badnote" in blocks_json
    assert "H2O" in blocks_json


def test_degrade_math_to_text_empty_indices_keeps_ast_equal():
    ast = build_pandoc_ast(_multi_formula_document(), target_format="pdf_ua")

    assert degrade_math_to_text(ast, indices=set()) == ast


def test_degrade_math_to_text_all_indices_matches_full_degradation():
    ast = build_pandoc_ast(_multi_formula_document(), target_format="pdf_ua")
    total = count_math_nodes(ast)

    assert degrade_math_to_text(ast, indices=range(total)) == degrade_math_to_text(ast)


def test_unconverted_math_indices_tracks_every_block_visitor():
    ast = build_pandoc_ast(_multi_formula_document(), target_format="pdf_ua")

    assert unconverted_math_indices(ast, target_format="pdf_ua") == frozenset({2, 4, 5, 7, 11})


def test_unconverted_math_indices_requires_target_format():
    ast = build_pandoc_ast(_multi_formula_document(), target_format="pdf_ua")

    with pytest.raises(TypeError):
        unconverted_math_indices(ast)  # type: ignore[call-arg]


def test_unconverted_math_indices_empty_when_no_formula_has_mathml():
    doc = {
        "title": "Unenriched",
        "language": "en-US",
        "sections": [
            {
                "id": "s1",
                "title": "Math",
                "level": 1,
                "blocks": [
                    {"id": "m1", "type": "math", "text": "x=1"},
                    {"id": "m2", "type": "math", "text": "y=2"},
                ],
                "children": [],
            }
        ],
    }
    ast = build_pandoc_ast(doc, target_format="pdf_ua")

    assert unconverted_math_indices(ast, target_format="pdf_ua") == frozenset()


def test_unconverted_math_indices_empty_when_all_formulas_have_mathml():
    doc = {
        "title": "All converted",
        "language": "en-US",
        "sections": [
            {
                "id": "s1",
                "title": "Math",
                "level": 1,
                "blocks": [
                    {"id": "m1", "type": "math", "text": "x=1", "metadata": {"mathml": MATHML}},
                    {"id": "m2", "type": "math", "text": "y=2", "metadata": {"mathml": MATHML}},
                ],
                "children": [],
            }
        ],
    }
    ast = build_pandoc_ast(doc, target_format="pdf_ua")

    assert unconverted_math_indices(ast, target_format="pdf_ua") == frozenset()


def test_unconverted_math_indices_empty_when_ast_drifted_from_source():
    ast = build_pandoc_ast(_multi_formula_document(), target_format="pdf_ua")
    tampered = {**ast, "blocks": ast["blocks"][:1]}

    assert unconverted_math_indices(tampered, target_format="pdf_ua") == frozenset()
