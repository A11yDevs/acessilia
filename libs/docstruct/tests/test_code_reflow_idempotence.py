"""``normalize_code_text`` is idempotent, and equals the old double pass (Core #993).

Before the Core retired ``pandoc-code``, a code block was normalized twice:
by the planned method, then by the payload builder. One pass was not
idempotent (a leading or trailing line break hid a flattened block from the
first pass), so the delivered text was the double pass. The function now
repeats its pass until the text is stable; these tests pin that it is a
fixed point and that it reproduces the double pass the Core delivered.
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
def test_normalization_equals_the_double_pass_the_core_delivered(text: str) -> None:
    assert normalize_code_text(text) == _normalize_once(_normalize_once(text))


def test_the_review_counterexample_is_reflowed_in_one_call() -> None:
    assert normalize_code_text("public class A { int x; }\n") == "public class A {\n    int x;\n}"
