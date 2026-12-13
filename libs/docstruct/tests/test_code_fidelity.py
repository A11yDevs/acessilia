"""Code normalization keeps the source's meaning (#998).

``normalize_code_text`` used to collapse every run of whitespace inside a line
and every run of TABs, even inside a string literal or a comment, and to
collapse blank-line runs. For accessible teaching material the code must read
as the source, so these cases pin what is kept:

- the spacing inside string literals and comments;
- the leading indentation, TABs included, and the TABs of a tab-separated row
  or a Makefile recipe;
- the blank lines that are part of the structure;
- an empty or whitespace-only block, which stays empty (a block with no text is
  not the same as lost text; the manifest's ``code-requires-processing``
  observation is where an empty block is signalled, see the core's test).

Only OCR damage is still repaired: CRLF, a block flattened onto one line, and
the space runs of ordinary code.
"""

from __future__ import annotations

import pytest

from docstruct.text.code_reflow import normalize_code_text


def test_a_string_literal_keeps_its_spacing() -> None:
    assert normalize_code_text('print("a  b")') == 'print("a  b")'


def test_an_aligned_literal_keeps_its_padding() -> None:
    source = 'name = "x"    # a  comment with   spaces'
    assert normalize_code_text(source) == source


def test_a_comment_keeps_its_spacing() -> None:
    assert normalize_code_text("#  a  b\nx = 1") == "#  a  b\nx = 1"


def test_python_indentation_is_kept() -> None:
    source = "def f(x):\n    if x:\n        return 1\n    return 0"
    assert normalize_code_text(source) == source


def test_tab_indentation_is_kept() -> None:
    source = "def f(x):\n\tif x:\n\t\treturn 1\n\treturn 0"
    assert normalize_code_text(source) == source


def test_a_makefile_recipe_keeps_its_tab() -> None:
    source = "build:\n\tpython -m build\n"
    assert normalize_code_text(source) == "build:\n\tpython -m build"


def test_a_tab_separated_row_keeps_its_tabs() -> None:
    assert normalize_code_text("a\tb\tc") == "a\tb\tc"


def test_yaml_indentation_and_values_are_kept() -> None:
    source = "key:\n  nested:  value\n  other:\n    - item"
    assert normalize_code_text(source) == source


def test_blank_lines_between_statements_are_kept() -> None:
    source = "a = 1\n\n\ndef f():\n    return 2\n"
    assert normalize_code_text(source) == "a = 1\n\n\ndef f():\n    return 2"


def test_leading_and_trailing_blank_lines_are_dropped() -> None:
    assert normalize_code_text("\n\n  x = 1\n\n") == "  x = 1"


def test_alignment_inside_a_matrix_is_kept() -> None:
    source = "1   0   0\n0   1   0\n0   0   1"
    assert normalize_code_text(source) == source


@pytest.mark.parametrize("text", ["", "   ", "\t\t", "\n\n"], ids=["empty", "spaces", "tabs", "newlines"])
def test_an_empty_or_blank_block_stays_empty(text: str) -> None:
    assert normalize_code_text(text) == ""


def test_a_single_line_is_not_reflowed_without_braces() -> None:
    source = "public  static  int  x  =  1;"
    assert normalize_code_text(source) == source


def test_a_multi_line_block_is_never_reflowed() -> None:
    source = "if (a) {\n    b();\n}\n" + "x" * 200
    assert "\n" in normalize_code_text(source)


def test_a_long_line_inside_a_formatted_block_is_kept() -> None:
    source = (
        "public class A {\n"
        "    void m() {\n"
        '        log("' + "y" * 160 + '");\n'
        "    }\n"
        "}"
    )
    assert normalize_code_text(source) == source


def test_flattened_java_is_still_reflowed() -> None:
    assert normalize_code_text("public class A { int x; }") == "public class A {\n    int x;\n}"


def test_a_one_line_python_if_is_not_reflowed() -> None:
    source = "def f(x): if x: return 1"
    assert normalize_code_text(source) == source


def test_braces_inside_a_comment_are_no_reason_to_reflow() -> None:
    source = "int x = 1; // if (y) { z }"
    assert normalize_code_text(source) == source


def test_crlf_is_still_normalized() -> None:
    assert normalize_code_text("a = 1\r\nb = 2\r\n") == "a = 1\nb = 2"


def test_a_multi_line_literal_stays_verbatim() -> None:
    source = 'sql = """\nselect  a,   b\n  from t\n"""'
    assert normalize_code_text(source) == source
