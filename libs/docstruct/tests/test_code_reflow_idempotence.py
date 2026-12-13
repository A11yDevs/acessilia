"""``normalize_code_text`` is idempotent and leaves structured source alone (#998).

Before #998 every code block went through an aggressive cleanup: runs of
whitespace inside a line collapsed, TABs became one space, blank lines
collapsed and a whitespace-only block became empty. That changed code
semantics -- spacing inside string literals and comments, Python or Makefile
indentation, table alignment -- and the re-flow heuristic could fire on a
single long line of otherwise structured source and drop its indentation.

The normalization is now conservative: line endings are canonicalized, and
only a block flattened beyond doubt is re-flowed (``_looks_flattened``). The
function stays idempotent (Core #993): repeating the pass until the text is
stable is what makes it a fixed point.
"""

from __future__ import annotations

import pytest

from docstruct.text.code_reflow import _normalize_once, normalize_code_text

JAVA = "public class A { private int x; public void m() { if (x > 0) { x--; } else { x++; } } }"
LONG = "public static void main(String[] args) { " + "System.out.println(\"value\"); " * 8 + "}"

CORPUS = {
    "flattened-java": JAVA,
    "flattened-java-trailing-newline": JAVA + "\n",
    "flattened-java-leading-newline": "\n" + JAVA,
    "review-counterexample": "public class A { int x; }\n",
    "crlf": "public class A {\r\n\tint x;\r\n}\r\n",
    "tab-linearized-python": "def f(x):\n\treturn x\t+ 1\n",
    "blank-line-runs": "  int a = 1;  \n\n\n  int b = 2;\n\n",
    "long-line": LONG,
    "long-line-trailing-newline": LONG + "\n",
    "string-literal": 'public class S { String s = "a { b ; c }"; }\n',
    "spaced-literal": 'print("a  b")\n',
    "plain-text": "just some words\n",
    "whitespace-only": "\t\t",
    "empty": "",
}


@pytest.mark.parametrize("text", list(CORPUS.values()), ids=list(CORPUS))
def test_normalization_is_a_fixed_point(text: str) -> None:
    once = normalize_code_text(text)
    assert normalize_code_text(once) == once


@pytest.mark.parametrize("text", list(CORPUS.values()), ids=list(CORPUS))
def test_one_more_pass_changes_nothing(text: str) -> None:
    normalized = normalize_code_text(text)
    assert _normalize_once(normalized) == normalized


def test_the_review_counterexample_is_reflowed_in_one_call() -> None:
    assert normalize_code_text("public class A { int x; }\n") == "public class A {\n    int x;\n}"
