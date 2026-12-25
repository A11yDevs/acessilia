"""What the conservative LaTeX helpers strip and keep (#203, stage 2).

``bare_latex`` strips one pair of outer delimiters and collapses whitespace,
but never rewrites the math, unlike ``normalize_latex``.
"""

from __future__ import annotations

import pytest

from docstruct.text.latex import bare_latex, ensure_math_delimiters

NORMALIZE = [
    ("", ""),
    ("   ", ""),
    ("$$", ""),
    ("$$$$", ""),
    ("$ $", ""),
    ("$$ $ $$", ""),
    ("x", "x"),
    ("$$x^2$$", "x^2"),
    ("  $$ x ^ { 2 }\n+  1 $$  ", "x ^ { 2 } + 1"),
    ("$a+b$", "a+b"),
    (r"\[ \alpha \]", r"\alpha"),
    (r"\( a \)", "a"),
    ("$$$a$$$", "$a$"),
    ("$x$ and $y$", "x$ and $y"),
    ("α ^ { 2 }", "α ^ { 2 }"),
    (r"\frac{1}{2}", r"\frac{1}{2}"),
    ("$", ""),
]


@pytest.mark.parametrize(("latex", "expected"), NORMALIZE)
def test_bare_latex_is_conservative(latex: str, expected: str) -> None:
    assert bare_latex(latex) == expected


@pytest.mark.parametrize(
    ("latex", "expected"),
    [
        ("", ""),
        ("   ", ""),
        ("x", "$x$"),
        ("  x + 1 ", "$x + 1$"),
        ("$x$", "$x$"),
        ("$$x$$", "$$x$$"),
        (r"\[x\]", r"\[x\]"),
        # Only $...$ and \[...\] count as delimited; \(...\) is wrapped again.
        (r"\(x\)", r"$\(x\)$"),
        ("$x", "$$x$"),
    ],
)
def test_ensure_math_delimiters(latex: str, expected: str) -> None:
    assert ensure_math_delimiters(latex) == expected
