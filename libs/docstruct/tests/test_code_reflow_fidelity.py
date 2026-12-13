"""The code normalization keeps what a source block means (#998).

The block reaches the payload as the extractor read it, except for line
endings and for OCR-flattened code, which is re-flowed. These tests pin the
whitespace that is significant to a reader or to the language: indentation,
TABs, alignment, blank lines, and the exact text of string literals and
comments. They also pin the other half of the issue: a block that merely has
one long line is not re-flowed.
"""

from __future__ import annotations

import ast

import pytest

from docstruct.text.code_reflow import normalize_code_text

PRESERVED = {
    "string-literal-spacing": 'print("a  b")\n',
    "comment-spacing": "x = 1  # keeps  two spaces\n",
    "python-indentation": "def f(x):\n    if x:\n        return x\n",
    "tab-indentation": "def f(x):\n\tif x:\n\t\treturn x\n",
    "makefile-recipe": "all:\n\t@echo hi\n",
    "tabs-between-tokens": "value =\tfirst\t+\tsecond\n",
    "blank-line-runs": "a = 1\n\n\n\ndef f():\n    pass\n",
    "leading-blank-lines": "\n\ncode = 1\n",
    "trailing-newline": "code = 1\n",
    "matrix-alignment": "M = [[1,  2],\n     [10, 20]]\n",
    "yaml-alignment": "a:\n  b:  1\n",
    "whitespace-only": "\t\t",
    "plain-text": "just some words\n",
}


@pytest.mark.parametrize("text", list(PRESERVED.values()), ids=list(PRESERVED))
def test_structured_source_is_delivered_as_it_came(text: str) -> None:
    assert normalize_code_text(text) == text


def test_line_endings_are_canonicalized() -> None:
    assert normalize_code_text("a = 1\r\nb = 2\r") == "a = 1\nb = 2\n"


def test_an_empty_block_stays_empty() -> None:
    assert normalize_code_text("") == ""


def test_flattened_java_is_still_reflowed() -> None:
    flat = "public class A { private int x; public void m() { if (x > 0) { x--; } } }"

    out = normalize_code_text(flat)

    assert out.splitlines()[0] == "public class A {"
    assert "    private int x;" in out.splitlines()
    assert out.splitlines()[-1] == "}" or "}" in out


def test_reflow_keeps_a_string_literal_verbatim() -> None:
    flat = 'public class S { String s = "a  { b ; c }"; }'

    out = normalize_code_text(flat)

    assert '"a  { b ; c }"' in out


def test_reflow_keeps_a_line_comment_verbatim() -> None:
    flat = "public class A { int x = 1; } // keeps  two  spaces, a } and a ;"

    out = normalize_code_text(flat)

    assert "// keeps  two  spaces, a } and a ;" in out
    assert out.splitlines()[0] == "public class A {"


def test_reflow_keeps_a_block_comment_verbatim_and_ignores_its_marks() -> None:
    flat = "public class A { void m() { int x = 1; /* keeps  } ; */ x++; } }"

    out = normalize_code_text(flat)

    assert "/* keeps  } ; */ x++;" in out
    assert out.splitlines()[-1] == "}"


def test_a_multiline_block_with_one_long_line_is_not_reflowed() -> None:
    """A Python ``if`` with a long condition is structured source: re-flowing
    it would drop every indentation."""
    source = (
        "def f():\n"
        "    if a and b and c and d and e and f and g and h and i and j and k and l and m"
        " and n and o and p and q and r and s and t and u and v and w:\n"
        "        return compute(x)\n"
    )

    assert normalize_code_text(source) == source


def test_well_formatted_c_is_not_reflowed() -> None:
    source = "int main(void) {\n    int x = 1; /* comment */\n    return x;\n}\n"

    assert normalize_code_text(source) == source


def test_a_single_line_without_the_marks_of_flattened_java_is_not_reflowed() -> None:
    assert normalize_code_text("total = a + b") == "total = a + b"


@pytest.mark.parametrize(("source", "expected"), [
    ('public\tclass A { String s = "a\tb"; }',
     'public class A {\n    String s = "a\tb";\n}'),
    ("public class A { char c = '\t'; /* a\tb\t */ int x; }",
     "public class A {\n    char c = '\t';\n    /* a\tb\t */ int x;\n}"),
    ("public class A { int x; } // a\tb\t ",
     "public class A {\n    int x;\n}\n// a\tb\t "),
    ('public class A { String s = "a\\\"\tb"; }',
     'public class A {\n    String s = "a\\\"\tb";\n}'),
    ('public class A { String s = """a\tb"""; }',
     'public class A {\n    String s = """a\tb""";\n}'),
])
def test_reflow_preserves_literal_and_comment_tabs(source: str, expected: str) -> None:
    assert normalize_code_text(source) == expected
    assert normalize_code_text(expected) == expected


AMBIGUOUS_PYTHON = [
    "if True:  # public { ; } " + "x" * 100 + "\n"
    + "\tprint('inside')  # " + "y" * 108 + "\n",
    'message = "public class A { int x; } ' + "x" * 150 + '"\n',
    "# public class A { int x; } " + "x" * 150 + "\n",
    'message = """public class A { int x; }\n' + "x" * 150 + '"""\n',
    "class A:\n\tvalue = {'x': ';'}  # public " + "x" * 300 + "\n",
    'public = {"x": ";"}; private = {}\n',
]


@pytest.mark.parametrize("source", AMBIGUOUS_PYTHON)
def test_java_markers_in_python_do_not_trigger_reflow(source: str) -> None:
    expected_tree = ast.dump(ast.parse(source))

    out = normalize_code_text(source)

    assert out == source
    assert ast.dump(ast.parse(out)) == expected_tree


@pytest.mark.parametrize("source", [
    'public class A { String s = "};" }',
    "public class A { /* }; */ }",
    "public class A { // };\n}",
])
def test_reflow_requires_structural_marks_outside_protected_spans(source: str) -> None:
    assert normalize_code_text(source) == source
